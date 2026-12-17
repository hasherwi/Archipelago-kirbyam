"""Verified native 146/148 compartments, independent of any future Phone gate."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, cast

import pytest

from BaseClasses import CollectionState
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..data import data, format_entrance_label, format_region_label, load_json_data
from ..tools import enumerate_minor_chests as extractor

PREFIX = "REGION_MOONLIGHT_MANSION/ROOM_2_"
ROOM_18 = PREFIX + "18"
BOTTOM_RIGHT = ROOM_18 + "_BOTTOM_RIGHT"
GOAL_MAIN = PREFIX + "GOAL_2"
GOAL_VISIT = GOAL_MAIN + "__ROOM_CHECK"
UPPER_LEFT = GOAL_MAIN + "_UPPER_LEFT"
CHALK = "MINOR_CHEST_SPRAY_PAINT_14"
MAIN_CHEST = "MINOR_CHEST_MOONLIGHT_MANSION_2_GOAL_2_OBJECT_01"
CENTRAL_CIRCLE = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"


def test_chalk_identity_and_unique_upper_left_owner() -> None:
    chest = data.locations[CHALK]
    assert chest.location_id == 3960513
    assert chest.label == "Moonlight Mansion Goal Room 2 - Small Chest #2"
    assert chest.source_rom_offset == 0x008BC114
    assert chest.parent_region == UPPER_LEFT
    assert [region.name for region in data.regions.values() if CHALK in region.locations] == [UPPER_LEFT]

    locations = cast(dict[str, Any], load_json_data("locations.json"))
    assert locations[CHALK]["parent_region"] == UPPER_LEFT
    assert locations[CHALK]["source_rom_offset"] == "0x008BC114"
    recovery = cast(dict[str, Any], load_json_data("chest_recovery.json"))
    records = [row for row in recovery["records"] if row["location_key"] == CHALK]
    assert len(records) == 1
    native = records[0]
    assert (native["source"], native["flag"], native["position"], native["rooms"]) == (
        "0x008BC114", 13, [112, 72], [148],
    )
    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    sources = [entry for entry in manifest["entries"] if entry["rom_offset"] == "0x008BC114"]
    assert len(sources) == 1
    source = sources[0]
    assert (source["native_reward_id"], source["native_chest_flag_index"], source["candidate_native_room_ids"]) == (
        33, 13, [148],
    )
    assert source["candidate_ap_room_keys"] == [chest.parent_region]
    assert source["room_sanity_ap_room_keys"] == [GOAL_MAIN]
    assert source["ap_room_mapping_evidence"] == (
        "dev-docs/phone-heave-ho-acceptance.md#qualified-retry-crossings-and-physical-collection"
    )
    summary = extractor.summarize_duplicate_room_sources(manifest["entries"])
    assert manifest["multi_chest_room_disambiguation"] == summary
    assert not any(row["room_key"] in {GOAL_MAIN, UPPER_LEFT} for row in summary)
    assert manifest["metadata"]["multi_chest_rooms_total"] == len(summary)
    assert manifest["metadata"]["multi_chest_rooms_exact_source_offsets_unique"] == sum(
        row["source_offsets_unique"] for row in summary
    )


@pytest.mark.parametrize("field,value", [
    ("native_reward_id", 32),
    ("native_chest_flag_index", 12),
    ("candidate_native_room_ids", [147]),
    ("candidate_doors_idx", [63]),
    ("candidate_ap_room_keys", [ROOM_18]),
])
def test_chalk_extractor_override_rejects_changed_identity(field: str, value: Any) -> None:
    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    source = deepcopy(next(entry for entry in manifest["entries"] if entry["rom_offset"] == "0x008BC114"))
    source["candidate_ap_room_keys"] = [GOAL_MAIN]
    source[field] = value
    rooms = cast(dict[str, Any], load_json_data("regions/rooms.json"))
    with pytest.raises(ValueError, match=f"identity mismatch: {field}="):
        extractor.apply_reviewed_chest_compartment(source, rooms)


@pytest.mark.parametrize("owners", [[], [GOAL_MAIN], [GOAL_MAIN, UPPER_LEFT]])
def test_chalk_extractor_override_requires_unique_reviewed_owner(owners: list[str]) -> None:
    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    source = deepcopy(next(entry for entry in manifest["entries"] if entry["rom_offset"] == "0x008BC114"))
    source["candidate_ap_room_keys"] = [GOAL_MAIN]
    rooms = {room: {"locations": {CHALK: None} if room in owners else {}}
             for room in (GOAL_MAIN, UPPER_LEFT)}
    with pytest.raises(ValueError, match="must uniquely own"):
        extractor.apply_reviewed_chest_compartment(source, rooms)


def test_manifest_regeneration_preserves_reviewed_compartment_and_other_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the extractor on synthetic templates/room props, never private ROM bytes."""
    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    entries = manifest["entries"]
    rom = bytearray(extractor.ROOM_PROPS_ROM_BASE + extractor.ROOM_PROPS_SIZE)
    for entry in entries:
        fragment = bytes.fromhex(entry["amr_packed_item_hex"])
        offset = int(entry["rom_offset"], 16) + extractor.AMR_OBJECT_TEMPLATE_FRAGMENT_OFFSET
        rom[offset:offset + len(fragment)] = fragment
    for slot in manifest["slot_resolution_summary"]:
        for native_room in slot["candidate_native_room_ids"]:
            offset = extractor.ROOM_PROPS_ROM_BASE + native_room * extractor.ROOM_PROPS_STRIDE
            object_index = extractor.resolve_amr_room_slot_object_list_idx(slot["amr_room_slot"])
            object_offset = offset + extractor.ROOM_PROPS_OBJECT_LIST_IDX_OFFSET
            rom[object_offset:object_offset + 2] = object_index.to_bytes(2, "little")
            assert len(slot["candidate_doors_idx"]) == 1
            doors_offset = offset + extractor.ROOM_PROPS_DOORS_IDX_OFFSET
            rom[doors_offset:doors_offset + 2] = slot["candidate_doors_idx"][0].to_bytes(2, "little")

    rom_path = tmp_path / "synthetic-templates.gba"
    rom_path.write_bytes(rom)
    amr_path = tmp_path / "items.json"
    amr_path.write_text(json.dumps({"SmallChest": {
        "item": [entry["amr_packed_item"] for entry in entries],
        "address": [int(entry["raw_address"], 16) for entry in entries],
        "room": [entry["amr_room_slot"] for entry in entries],
    }}))
    output_path = tmp_path / "manifest.json"
    rooms_path = Path(__file__).resolve().parents[1] / "data" / "regions" / "rooms.json"
    # Only this synthetic fixture's digest is accepted in this isolated unit test.
    monkeypatch.setattr(extractor, "AUTHORIZED_USA_ROM_SHA1", hashlib.sha1(rom).hexdigest())
    monkeypatch.setattr(sys, "argv", [
        "enumerate_minor_chests", "--rom", str(rom_path), "--amr-items", str(amr_path),
        "--rooms", str(rooms_path), "--output", str(output_path),
    ])
    assert extractor.main() == 0
    generated = json.loads(output_path.read_text())
    # Synthetic surrounding template bytes deliberately have different hashes.
    # Every other source field, including each reviewed/coarse AP owner, matches.
    for expected, actual in zip(entries, generated["entries"], strict=True):
        assert {key: value for key, value in actual.items() if key != "rom_slice_sha256"} == {
            key: value for key, value in expected.items() if key != "rom_slice_sha256"
        }
    for field in ("multi_chest_room_disambiguation", "slot_resolution_summary", "reward_path_summary"):
        assert generated[field] == manifest[field]
    for field in ("multi_chest_rooms_total", "multi_chest_rooms_exact_source_offsets_unique"):
        assert generated["metadata"][field] == manifest["metadata"][field]


def test_native_return_door_targets_room_18_bottom_right_only() -> None:
    rooms = cast(dict[str, Any], load_json_data("regions/rooms.json"))
    assert rooms[UPPER_LEFT] == {
        "locations": {CHALK: None},
        "exits": {BOTTOM_RIGHT: None},
    }
    assert data.regions[UPPER_LEFT].exits == [BOTTOM_RIGHT, GOAL_VISIT]
    assert not data.regions[UPPER_LEFT].exit_requirements
    assert not data.regions[UPPER_LEFT].location_requirements
    # The native return spawns at (13, 9), inside the bottom-right compartment.
    # It must not bypass the existing internal flight requirement to room 18.
    assert rooms[BOTTOM_RIGHT] == {
        "locations": {},
        "exits": {ROOM_18: "can_fly", UPPER_LEFT: None},
    }
    assert data.regions[BOTTOM_RIGHT].exit_requirements == {ROOM_18: "can_fly"}


def test_other_moonlight_checks_and_exits_are_unchanged() -> None:
    rooms = cast(dict[str, Any], load_json_data("regions/rooms.json"))
    assert rooms[GOAL_MAIN] == {
        "locations": {
            "room_sanity": {
                "included": True,
                "location_id": 3961055,
                "bit_index": 64,
                "additional_visit_compartments": [
                    UPPER_LEFT, GOAL_MAIN + "_UPPER_RIGHT", GOAL_MAIN + "_BOTTOM_RIGHT",
                ],
            },
            MAIN_CHEST: None,
            "GOAL_GAME_2_GOAL_2": {"all": ["can_fly", "can_break_floating_block"]},
        },
        "exits": {CENTRAL_CIRCLE: {"all": ["can_fly", "can_break_floating_block"]}},
    }
    assert data.locations[MAIN_CHEST].parent_region == GOAL_MAIN
    assert data.locations[MAIN_CHEST].source_rom_offset == 0x008BC018
    assert rooms[GOAL_MAIN + "_UPPER_RIGHT"] == {
        "locations": {}, "exits": {PREFIX + "20": None},
    }
    assert rooms[GOAL_MAIN + "_BOTTOM_RIGHT"] == {
        "locations": {}, "exits": {GOAL_MAIN: None},
    }
    assert rooms[ROOM_18] == {
        "locations": {
            "room_sanity": {
                "included": True,
                "location_id": 3961053,
                "bit_index": 62,
                "additional_visit_compartments": [BOTTOM_RIGHT, ROOM_18 + "_UPPER_LEFT"],
            },
        },
        "exits": {
            ROOM_18 + "_UPPER_LEFT": "can_climb",
            PREFIX + "17": None,
            PREFIX + "19": None,
            BOTTOM_RIGHT: None,
        },
    }
    assert rooms[ROOM_18 + "_UPPER_LEFT"] == {
        "locations": {}, "exits": {PREFIX + "16": None, ROOM_18: None},
    }


# The explicit Room16 timer patch admits Completely Random with either RoomSanity setting.
@pytest.mark.parametrize("room_sanity,ability_randomization_mode", [(0, 0), (1, 0), (0, 1), (1, 1), (0, 2), (1, 2)])
@pytest.mark.parametrize("ability_gating", [0, 1])
def test_built_regions_and_slot_data_keep_correct_compartments(
    room_sanity: int, ability_gating: int, ability_randomization_mode: int,
) -> None:
    multiworld = setup_multiworld(KirbyAmWorld, seed=1086, options={
        "room_sanity": room_sanity,
        "ability_gating": ability_gating,
        "ability_randomization_mode": ability_randomization_mode,
    })
    upper_left = multiworld.get_region(format_region_label(UPPER_LEFT), 1)
    main = multiworld.get_region(format_region_label(GOAL_MAIN), 1)
    chalk = multiworld.get_location(data.locations[CHALK].label, 1)
    assert chalk.parent_region is upper_left
    assert chalk.address == 3960513
    assert sum(location.address == chalk.address for location in multiworld.get_locations(1)) == 1
    assert multiworld.get_location(data.locations[MAIN_CHEST].label, 1).parent_region is main
    assert {location.address for location in main.locations} == {data.locations[MAIN_CHEST].location_id, 3960704}
    room_visit = multiworld.get_region(format_region_label(GOAL_VISIT), 1)
    assert {location.address for location in room_visit.locations} == ({3961055} if room_sanity else set())
    assert not room_visit.exits
    door = multiworld.get_entrance(format_entrance_label(UPPER_LEFT, BOTTOM_RIGHT), 1)
    assert door.connected_region is multiworld.get_region(format_region_label(BOTTOM_RIGHT), 1)
    assert door.access_rule(CollectionState(multiworld))
    assert {exit.connected_region.name for exit in upper_left.exits if exit.connected_region} == {
        format_region_label(BOTTOM_RIGHT),
        format_region_label(GOAL_VISIT),
        format_region_label("REGION_MOONLIGHT_MANSION/MAIN"),
        format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"),
    }
    with pytest.raises(KeyError):
        multiworld.get_entrance(format_entrance_label(UPPER_LEFT, ROOM_18), 1)
    slot_rooms = cast(dict[str, Any], multiworld.worlds[1].fill_slot_data()["rooms"])
    assert slot_rooms[UPPER_LEFT]["exits"] == [BOTTOM_RIGHT]


def test_return_reachability_does_not_skip_internal_room_18_edge() -> None:
    multiworld = setup_multiworld(KirbyAmWorld, seed=1086, options={"room_sanity": 1})
    # Isolate a start in the actual upper-left compartment. This checks graph
    # wiring, not whether the Heave-Ho block or a Phone route is traversable.
    multiworld.get_entrance("Start Game", 1).access_rule = lambda state: False
    multiworld.get_region("Menu", 1).connect(multiworld.get_region(format_region_label(UPPER_LEFT), 1), "Test Upper-Left Entry")
    internal = multiworld.get_entrance(format_entrance_label(BOTTOM_RIGHT, ROOM_18), 1)
    existing_rule = internal.access_rule
    internal.access_rule = lambda state: False
    state = CollectionState(multiworld)

    assert multiworld.get_location(data.locations[CHALK].label, 1).can_reach(state)
    assert multiworld.get_region(format_region_label(BOTTOM_RIGHT), 1).can_reach(state)
    assert not multiworld.get_region(format_region_label(ROOM_18), 1).can_reach(state)
    assert not multiworld.get_region(format_region_label(GOAL_MAIN), 1).can_reach(state)
    assert not multiworld.get_location(data.locations[MAIN_CHEST].label, 1).can_reach(state)

    # Preserve the existing solo-compatible policy, with no new Phone item gate.
    internal.access_rule = existing_rule
    assert multiworld.get_region(format_region_label(ROOM_18), 1).can_reach(CollectionState(multiworld))


@pytest.mark.parametrize("gating", [0, 1])
def test_room_17_music_chest_does_not_turn_swimming_into_an_ability_gate(tmp_path, monkeypatch, gating):
    from ..traversal import Node, Position, Route, SourcePolicy, attack_provider, reachable_positions
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    owner = PREFIX + "17"
    key = "MINOR_CHEST_MUSIC_NOTE_08"
    chest = data.locations[key]
    assert (chest.parent_region, chest.location_id, chest.source_rom_offset) == (owner, 3960521, 0x8BBAF8)
    rooms = load_json_data("regions/rooms.json")
    assert rooms[owner]["locations"][key] is None
    assert rooms["REGION_RAINBOW_ROUTE/ROOM_1_42_CUT"]["exits"][owner] == {
        "all": ["can_break_block", {"any": ["can_fly", "can_climb"]}]
    }

    options = dict(random_starting_mirror=0, advanced_logic=0, goal=1, area_keys=0, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=0, ability_randomization_passive_enemies=0,
                   ability_randomization_minibosses=1, room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 252, [options])
    expected = frozenset(decoded["locations"][1])
    assert 3960521 in expected
    for multiworld in (original, _rebuild_filled_archive(decoded, original)):
        world = multiworld.worlds[1]
        state, checked, goal = _swept_state(multiworld)
        assert (checked, goal) == (expected, True)
        assert state.can_reach_region(format_region_label(owner), 1)
        grant = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert grant.grant("SPARKY", lambda _: True).guaranteed == {"UFO"}
        location = multiworld.get_location(chest.label, 1)
        empty = CollectionState(multiworld)
        assert not empty.has("UFO Ability", 1)
        assert location.access_rule(empty)  # The location itself adds no copy requirement.

        # Movement retaining equipment is separate from an equipment-based attack.
        nodes = [Node("surface", 145), Node("pool", 145), Node("attack_only", 145)]
        routes = [
            Route("surface", "pool", required_equipment=frozenset({"UFO"}), water_state="swimming"),
            Route("pool", "attack_only", capability="peg", water_state="swimming"),
        ]
        result = reachable_positions(nodes, routes, [], [Position("surface", "UFO")], grant,
                                     frozenset({"UFO Ability"}), bool(gating), False)
        assert attack_provider("UFO", "swimming") != "UFO"
        assert any(pos.node == "pool" and pos.equipped == "UFO" for pos in result.positions)
        assert not result.reaches("attack_only")


@pytest.mark.parametrize("source_mode", [0, 1, 2])
@pytest.mark.parametrize("return_path", [False, True], ids=["upper-only", "via-room20"])
def test_normal_goal2_route_keeps_chalk_separate(source_mode, return_path):
    from .test_universal_tracker import reconstruct

    upper_right = GOAL_MAIN + "_UPPER_RIGHT"
    room19, room20 = PREFIX + "19", PREFIX + "20"
    goal_bottom_right = GOAL_MAIN + "_BOTTOM_RIGHT"
    original = setup_multiworld(KirbyAmWorld, seed=1086, options={
        "room_sanity": 1, "ability_gating": 1, "ability_randomization_mode": source_mode,
    })
    tracker = reconstruct(original.worlds[1].fill_slot_data())
    for multiworld in (original, tracker):
        source = ROOM_18 + "_UPPER_LEFT"
        source_label = format_region_label(source)
        room18_label = format_region_label(ROOM_18)
        room19_label = format_region_label(room19)
        upper_right_label = format_region_label(upper_right)
        goal_visit_label = format_region_label(GOAL_VISIT)
        room20_label = format_region_label(room20)
        goal_bottom_right_label = format_region_label(goal_bottom_right)
        goal_main_label = format_region_label(GOAL_MAIN)
        menu = multiworld.get_region("Menu", 1)
        # Isolate the native room/compartment sequence, without replacing its access rules.
        menu.connect(multiworld.get_region(source_label, 1), "Test Normal n146 upper arrival")
        segments = {
            "Menu": {source_label}, source_label: {room18_label}, room18_label: {room19_label},
            room19_label: {upper_right_label}, upper_right_label: {goal_visit_label},
        }
        if return_path:
            segments[upper_right_label].add(room20_label)
            segments.update({
                room20_label: {goal_bottom_right_label},
                goal_bottom_right_label: {goal_main_label},
                goal_main_label: set(),
            })
        for before, destinations in segments.items():
            for entrance in multiworld.get_region(before, 1).exits:
                if entrance.connected_region.name not in destinations:
                    entrance.access_rule = lambda _: False
        state = CollectionState(multiworld)
        entrance = multiworld.get_entrance(format_entrance_label(room19, upper_right), 1)
        assert not any(state.has(f"{ability} Ability", 1) for ability in ("Hammer", "Smash", "Stone", "Tornado"))
        assert entrance.can_reach(state)
        visit, = (loc for loc in multiworld.get_locations(1) if loc.address == 3961055)
        assert visit.parent_region.name == goal_visit_label and visit.can_reach(state)
        chalk, = (loc for loc in multiworld.get_locations(1) if loc.address == 3960513)
        goal_game, = (loc for loc in multiworld.get_locations(1) if loc.address == 3960704)
        assert chalk.parent_region.name == format_region_label(UPPER_LEFT) and not chalk.can_reach(state)
        assert goal_game.parent_region.name == goal_main_label and goal_game.can_reach(state) is return_path
        if return_path:
            water_return = multiworld.get_entrance(format_entrance_label(room20, goal_bottom_right), 1)
            water_return.access_rule = lambda _: False
            severed = CollectionState(multiworld)
            assert visit.can_reach(severed) and not goal_game.can_reach(severed)
        entrance.access_rule = lambda _: False
        assert not visit.can_reach(CollectionState(multiworld))


def test_isolated_normal_chalk_route_still_needs_phone_and_charge():
    from ..phone_traversal import EAST_HUB, ENTRANCE, PHONE, SOURCE_REGION
    from .test_universal_tracker import reconstruct

    original = setup_multiworld(KirbyAmWorld, seed=1086, options={
        "room_sanity": 1, "ability_gating": 0, "ability_randomization_mode": 0, "area_keys": 0,
    })
    tracker = reconstruct(original.worlds[1].fill_slot_data())
    recharge = "REGION_RAINBOW_ROUTE/ROOM_1_GOAL_1"
    source = PREFIX + "17"
    recharge_label = format_region_label(recharge)
    source_label = format_region_label(source)
    room18_label = format_region_label(ROOM_18)
    bottom_right_label = format_region_label(BOTTOM_RIGHT)
    upper_left_label = format_region_label(UPPER_LEFT)
    goal_visit_label = format_region_label(GOAL_VISIT)
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        menu = multiworld.get_region("Menu", 1)
        multiworld.get_entrance("Start Game", 1).access_rule = lambda _: False
        for region in (source_label, SOURCE_REGION):
            menu.connect(multiworld.get_region(region, 1), f"Test Chalk start {region}")
        charge_entry = menu.connect(multiworld.get_region(recharge_label, 1), "Test repeatable recharge")
        isolated = {
            source_label: {room18_label}, SOURCE_REGION: set(), recharge_label: set(),
            room18_label: {bottom_right_label}, bottom_right_label: {upper_left_label},
            upper_left_label: {goal_visit_label}, goal_visit_label: set(),
        }
        for before, destinations in isolated.items():
            for entrance in multiworld.get_region(before, 1).exits:
                if entrance.connected_region.name not in destinations:
                    entrance.access_rule = lambda _: False

        def state_with_phone(*, phone):
            state = CollectionState(multiworld)
            state.collect(world.create_item(EAST_HUB), prevent_sweep=True)
            if phone:
                state.collect(world.create_item(PHONE), prevent_sweep=True)
            return state

        gate = multiworld.get_entrance(ENTRANCE, 1)
        chalk = multiworld.get_location(data.locations[CHALK].label, 1)
        game, = (loc for loc in multiworld.get_locations(1) if loc.address == 3960704)
        assert not gate.can_reach(state_with_phone(phone=False))
        charged = state_with_phone(phone=True)
        assert gate.can_reach(charged) and chalk.can_reach(charged) and not game.can_reach(charged)
        charge_entry.access_rule = lambda _: False
        assert not gate.can_reach(state_with_phone(phone=True))
        assert not chalk.can_reach(state_with_phone(phone=True))
