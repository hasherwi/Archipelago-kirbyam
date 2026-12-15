"""Moonlight Mansion 2-07's Spray Paint #11 chest is in the lower compartment behind Room 2-05."""

from copy import deepcopy
from typing import Any, cast

import pytest

from BaseClasses import CollectionState
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..data import data, format_region_label, load_json_data
from ..tools import enumerate_minor_chests as extractor

KEY = "MINOR_CHEST_SPRAY_PAINT_11"
UPPER_LEFT = "REGION_MOONLIGHT_MANSION/ROOM_2_07_UPPER_LEFT"
UPPER_RIGHT = "REGION_MOONLIGHT_MANSION/ROOM_2_07_UPPER_RIGHT"
LOWER = "REGION_MOONLIGHT_MANSION/ROOM_2_07_LOWER"
ROOM_2_05 = "REGION_MOONLIGHT_MANSION/ROOM_2_05"


def test_spray_paint_11_native_identity_and_lower_compartment() -> None:
    chest = data.locations[KEY]
    assert chest.location_id == 3960510
    assert chest.label == "Moonlight Mansion Room 07 - Small Chest"
    assert chest.source_rom_offset == 0x008BD1B0
    assert chest.parent_region == LOWER
    assert [region.name for region in data.regions.values() if KEY in region.locations] == [LOWER]

    locations = cast(dict[str, Any], load_json_data("locations.json"))
    assert locations[KEY]["label"] == "Moonlight Mansion Room 07 - Small Chest"
    assert locations[KEY]["parent_region"] == LOWER
    assert locations[KEY]["source_rom_offset"] == "0x008BD1B0"

    recovery = cast(dict[str, Any], load_json_data("chest_recovery.json"))
    records = [row for row in recovery["records"] if row["location_key"] == KEY]
    assert len(records) == 1
    native = records[0]
    assert (native["source"], native["flag"], native["position"], native["rooms"]) == (
        "0x008BD1B0", 16, [200, 136], [709],
    )

    inventory = cast(dict[str, Any], load_json_data("ability_source_inventory.json"))
    room_709 = {
        row["template_address"]: (row["native_name"], row["position_pixels"])
        for row in inventory["placements"]
        if row["native_room"] == 709
    }
    # Lower corridor (y=136) holds the Room 2-05 door, two 1-Ups, and the Spray Paint #11 chest.
    assert room_709["0x088BD144"] == ("OBJ_DOOR", [24, 136])
    assert room_709["0x088BD1B0"] == ("OBJ_SMALL_CHEST", [200, 136])
    # Upper compartments (y=56) are separated by a solid floor and hold the 2-04 and 2-08 doors.
    assert room_709["0x088BD18C"] == ("OBJ_DOOR", [24, 56])
    assert room_709["0x088BD168"] == ("OBJ_DOOR", [232, 56])

    rooms = cast(dict[str, Any], load_json_data("regions/rooms.json"))
    assert KEY not in (rooms[UPPER_LEFT].get("locations") or {})
    assert KEY not in (rooms[UPPER_RIGHT].get("locations") or {})
    assert (rooms[LOWER].get("locations") or {})[KEY] is None
    assert LOWER not in rooms[UPPER_LEFT]["exits"]
    assert LOWER in rooms[ROOM_2_05]["exits"]

    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    sources = [entry for entry in manifest["entries"] if entry["rom_offset"] == "0x008BD1B0"]
    assert len(sources) == 1
    source = sources[0]
    assert (source["native_reward_id"], source["native_chest_flag_index"], source["candidate_native_room_ids"]) == (
        30, 16, [709],
    )
    assert source["candidate_ap_room_keys"] == [LOWER]
    assert source["room_sanity_ap_room_keys"] == [UPPER_LEFT]
    assert source["ap_room_mapping_evidence"] == "data/ability_source_inventory.json#room:709/template:0x088BD1B0"


@pytest.mark.parametrize("field,value", [
    ("native_reward_id", 29),
    ("native_chest_flag_index", 15),
    ("candidate_native_room_ids", [708]),
    ("candidate_doors_idx", [72]),
    ("candidate_ap_room_keys", [ROOM_2_05]),
])
def test_spray_paint_11_extractor_override_rejects_changed_identity(field: str, value: Any) -> None:
    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    source = deepcopy(next(entry for entry in manifest["entries"] if entry["rom_offset"] == "0x008BD1B0"))
    source["candidate_ap_room_keys"] = [UPPER_LEFT]
    source[field] = value
    rooms = cast(dict[str, Any], load_json_data("regions/rooms.json"))
    with pytest.raises(ValueError, match=f"identity mismatch: {field}="):
        extractor.apply_reviewed_chest_compartment(source, rooms)


@pytest.mark.parametrize("owners", [[], [UPPER_LEFT], [UPPER_LEFT, LOWER]])
def test_spray_paint_11_extractor_override_requires_unique_reviewed_owner(owners: list[str]) -> None:
    manifest = cast(dict[str, Any], load_json_data("minor_chest_manifest.json"))
    source = deepcopy(next(entry for entry in manifest["entries"] if entry["rom_offset"] == "0x008BD1B0"))
    source["candidate_ap_room_keys"] = [UPPER_LEFT]
    rooms = {room: {"locations": {KEY: None} if room in owners else {}} for room in (UPPER_LEFT, LOWER)}
    with pytest.raises(ValueError, match="must uniquely own"):
        extractor.apply_reviewed_chest_compartment(source, rooms)


@pytest.mark.parametrize("room_sanity", [0, 1])
@pytest.mark.parametrize("ability_gating", [0, 1])
def test_upper_left_access_does_not_put_spray_paint_11_in_logic(room_sanity: int, ability_gating: int) -> None:
    mw = setup_multiworld(KirbyAmWorld, seed=207, options={
        "random_starting_mirror": 0,
        "room_sanity": room_sanity,
        "ability_gating": ability_gating,
        "area_keys": 1,
        "ability_randomization_mode": 0,
        "ability_randomization_statues": 0,
    })
    world = mw.worlds[1]
    chest = mw.get_location(data.locations[KEY].label, 1)

    def state_with(names: list[str]) -> CollectionState:
        state = CollectionState(mw)
        for item in mw.precollected_items[1]:
            state.collect(item, True)
        for name in names:
            state.collect(world.create_item(name), True)
        state.sweep_for_advancements(locations=[loc for loc in mw.get_locations(1) if not loc.address])
        return state

    # Reported inventory: Moonlight Mansion access and non-metal abilities reach 2-07 Upper-Left
    # via Room 2-04, but cannot cross Room 2-01's metal blocks or enter via Olive Ocean 6-13.
    reported_inventory = [
        "Beam Ability",
        "Ice Ability",
        "Sword Ability",
        "Laser Ability",
        "Fighter Ability",
        "Mini Ability",
        "Moonlight Mansion - Area Key",
        "Cabbage Cavern - Area Key",
        "Mustard Mountain - Area Key",
        "Peppermint Palace - Area Key",
        "Cabbage Cavern Center - Hub Connection",
        "Moonlight Mansion Room 11 - Lever Wall",
    ]
    reported = state_with(reported_inventory)
    assert mw.get_region(format_region_label(UPPER_LEFT), 1).can_reach(reported)
    assert not mw.get_region(format_region_label(LOWER), 1).can_reach(reported)
    assert not chest.can_reach(reported)

    # Full pool without Olive Ocean access still reaches 2-07 Lower via Room 2-01's metal-block route.
    via_metal = state_with([item.name for item in mw.itempool if "Olive" not in item.name])
    assert mw.get_region(format_region_label(LOWER), 1).can_reach(via_metal)
    assert chest.can_reach(via_metal)

    # Full pool without metal-breaking abilities still reaches 2-07 Lower via the Olive Ocean 6-13 backdoor.
    metal_abilities = {
        "Burning Ability",
        "Hammer Ability",
        "Master Ability",
        "Missile Ability",
        "Smash Ability",
        "Stone Ability",
        "UFO Ability",
    }
    via_olive_backdoor = state_with([item.name for item in mw.itempool if item.name not in metal_abilities])
    assert mw.get_region(format_region_label(LOWER), 1).can_reach(via_olive_backdoor)
    assert chest.can_reach(via_olive_backdoor)

    # Removing both Olive Ocean access and metal-breaking abilities still reaches 2-07 Upper-Left,
    # but keeps 2-07 Lower and Spray Paint #11 out of logic when ability gating is enabled.
    if ability_gating:
        neither = state_with([
            item.name
            for item in mw.itempool
            if "Olive" not in item.name and item.name not in metal_abilities
        ])
        assert mw.get_region(format_region_label(UPPER_LEFT), 1).can_reach(neither)
        assert not mw.get_region(format_region_label(LOWER), 1).can_reach(neither)
        assert not chest.can_reach(neither)
