"""End-to-end AP world generation contracts for the tutorial mirror reward."""
from collections import Counter

import pytest

from BaseClasses import CollectionState
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..options import OPTION_GROUPS, RandomStartingMirror
from ..starting_mirror import (
    STARTING_MIRROR_ENTRANCE,
    STARTING_MIRROR_ITEM,
    TUTORIAL_WORLD_MAP_NAME,
    starting_mirror_candidates,
)
from .support.integration_generation import generate_from_player_yamls

STEPS = ("generate_early", "create_regions", "create_items", "set_rules", "generate_basic")


def test_starting_mirror_defaults_and_eligible_routes():
    from ..data import data

    assert STARTING_MIRROR_ITEM == "Rainbow Route Room 01 - Hub Connection"
    assert KirbyAmWorld.item_name_to_id[STARTING_MIRROR_ITEM] == 3860416
    assert "HubConnections" in data.items[3860416].tags
    assert RandomStartingMirror.default == 1
    assert any(group.name == "Make the game more random" and RandomStartingMirror in group.options
               for group in OPTION_GROUPS)
    assert set(starting_mirror_candidates(True)) == {
        STARTING_MIRROR_ITEM,
        "Rainbow Route East - Hub Connection",
        "Rainbow Route South - Hub Connection",
        "Rainbow Route West - Hub Connection",
    }
    assert set(starting_mirror_candidates(False)) == set(starting_mirror_candidates(True)) | {
        "Moonlight Mansion - Hub Connection",
        "Peppermint Palace East - Hub Connection",
        "Cabbage Cavern East - Hub Connection",
        "Cabbage Cavern West - Hub Connection",
    }


@pytest.mark.parametrize("keys", [0, 1])
@pytest.mark.parametrize("selected", range(8))
def test_each_eligible_tutorial_reward_opens_route(monkeypatch, keys, selected):
    candidates = starting_mirror_candidates(bool(keys))
    if selected >= len(candidates):
        pytest.skip("Area Keys exclude destinations that also need a key")
    reward = tuple(candidates)[selected]
    original = KirbyAmWorld._place_tutorial_hub_connection

    def choose_for_target(world, locations):
        world._starting_mirror_tutorial_item = reward
        return original(world, locations)

    monkeypatch.setattr(KirbyAmWorld, "_place_tutorial_hub_connection", choose_for_target)
    multiworld = setup_multiworld([KirbyAmWorld], steps=STEPS, seed=520,
                                  options={"random_starting_mirror": 1, "area_keys": keys, "room_sanity": 0})
    world = multiworld.worlds[1]
    chest = multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    small_chest, = (loc for loc in multiworld.get_locations(1) if loc.address == 3960566)
    assert chest.locked and chest.item.name == reward and chest.item.advancement
    items = Counter(item.name for item in multiworld.itempool)
    assert not items[reward]
    assert items[STARTING_MIRROR_ITEM] == int(reward != STARTING_MIRROR_ITEM)
    assert reward not in {item.name for item in multiworld.precollected_items[1]}
    assert len(multiworld.itempool) == len(multiworld.get_unfilled_locations())
    state = CollectionState(multiworld)
    start = multiworld.get_entrance(STARTING_MIRROR_ENTRANCE, 1)
    chosen = multiworld.get_entrance(candidates[reward], 1)
    assert chest.can_reach(state) and not start.access_rule(state) and not chosen.access_rule(state)
    state.collect(chest.item, True, chest)
    assert chosen.can_reach(state)
    assert start.can_reach(state) == (reward == STARTING_MIRROR_ITEM)
    # Confirm that the lock fences an ordinary chest check, not merely the
    # RoomSanity checks (disabled in this profile) or a named edge.
    assert small_chest.can_reach(state) == (reward == STARTING_MIRROR_ITEM)
    if reward != STARTING_MIRROR_ITEM:
        state.collect(world.create_item(STARTING_MIRROR_ITEM), True)
    assert start.can_reach(state) and small_chest.can_reach(state)
    assert world.fill_slot_data()["tracker"]["starting_mirror_tutorial_item"] == reward


def test_option_off_preserves_unlocked_mirror_and_randomized_chest():
    multiworld = setup_multiworld([KirbyAmWorld], steps=STEPS, seed=520, options={"random_starting_mirror": 0})
    assert multiworld.get_entrance(STARTING_MIRROR_ENTRANCE, 1).can_reach(CollectionState(multiworld))
    assert multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, 1).item is None
    assert all(item.name != STARTING_MIRROR_ITEM for item in multiworld.itempool)


def test_board_only_object_preserves_the_native_central_list():
    import struct

    from ..kirby_ap_payload.patch_rom import (
        CENTRAL_NATIVE_PRELOAD,
        CENTRAL_NATIVE_TEMPLATE_COUNT,
        CENTRAL_NATIVE_TEMPLATES,
        CENTRAL_OBJECT_LIST_INFO,
        CENTRAL_TEMPLATE_SIZE,
        STARTING_MIRROR_OBJECT_MARKER,
        STARTING_MIRROR_OBJECT_SIZE,
        build_starting_mirror_object_writes,
    )

    rom = bytearray(CENTRAL_OBJECT_LIST_INFO + 12)
    struct.pack_into("<III", rom, CENTRAL_OBJECT_LIST_INFO,
                     0x08000000 + CENTRAL_NATIVE_TEMPLATES, 0x08000000 + CENTRAL_NATIVE_PRELOAD, 0x088B4CBC)
    for index in range(CENTRAL_NATIVE_TEMPLATE_COUNT):
        offset = CENTRAL_NATIVE_TEMPLATES + index * CENTRAL_TEMPLATE_SIZE
        rom[offset:offset + 4] = bytes((1, CENTRAL_TEMPLATE_SIZE, 0, index))
    rom[CENTRAL_NATIVE_PRELOAD:CENTRAL_NATIVE_PRELOAD + 5] = bytes((0x65, 0x8C, 0x8E, 0x98, 0xFF))
    address = 0x09004500
    reserved = STARTING_MIRROR_OBJECT_MARKER.ljust(STARTING_MIRROR_OBJECT_SIZE, b"\0")

    writes = build_starting_mirror_object_writes(rom, address, reserved)
    objects = writes[address - 0x08000000]
    length = CENTRAL_NATIVE_TEMPLATE_COUNT * CENTRAL_TEMPLATE_SIZE
    assert objects[:length] == rom[CENTRAL_NATIVE_TEMPLATES:CENTRAL_NATIVE_TEMPLATES + length]
    assert struct.unpack_from("<hh", objects, length + 6) == (312, 240)
    assert objects[length + 12] == 0x99
    end = length + CENTRAL_TEMPLATE_SIZE
    assert objects[end:end + 2] == b"\0\0"
    assert objects[-8:] == bytes((0x65, 0x8C, 0x8E, 0x98, 0x99, 0xFF, 0, 0))
    assert writes[CENTRAL_OBJECT_LIST_INFO] == struct.pack("<II", address, address + len(objects) - 8)

    rom[CENTRAL_OBJECT_LIST_INFO] ^= 1
    with pytest.raises(SystemExit, match="Unexpected Central Circle object-list pointers"):
        build_starting_mirror_object_writes(rom, address, reserved)


@pytest.mark.parametrize("keys", [0, 1])
def test_generated_archive_places_one_starting_route_without_precollect(monkeypatch, tmp_path, keys):
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    player = tmp_path / "player.yaml"
    player.write_text(
        "name: Starting Mirror\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        f"  random_starting_mirror: true\n  area_keys: {keys}\n  room_sanity: 0\n  shards: 2\n",
        encoding="utf-8",
    )
    import worlds.kirbyam.check_accessibility as check_accessibility

    audited = []
    validate = check_accessibility.validate_all_checks

    def capture(multiworld, players):
        audited.append(multiworld)
        return validate(multiworld, players)

    monkeypatch.setattr(check_accessibility, "validate_all_checks", capture)
    decoded = load_multidata_from_archive(
        generate_archive_from_fixture(player, tmp_path / "output", seed=520 + keys)
    )
    multiworld, = audited
    progression = CollectionState(multiworld)
    progression.sweep_for_advancements()
    assert progression.has(STARTING_MIRROR_ITEM, 1)
    small_chest, = (loc for loc in multiworld.get_locations(1) if loc.address == 3960566)
    assert small_chest.can_reach(progression)
    slot = decoded["slot_data"][1]
    assert slot["random_starting_mirror"]
    reward = slot["tracker"]["starting_mirror_tutorial_item"]
    assert reward in starting_mirror_candidates(bool(keys))
    reward_id = KirbyAmWorld.item_name_to_id[reward]
    locations = decoded["locations"][1]
    assert locations[3960209][:2] == (reward_id, 1)
    assert reward_id not in decoded["precollected_items"][1]
    assert sum(item[0] == reward_id for item in locations.values()) == 1
    assert sum(item[0] == KirbyAmWorld.item_name_to_id[STARTING_MIRROR_ITEM]
               for item in locations.values()) == 1


def _player_yaml(name, plan="", *, enabled=True):
    return (
        f"name: {name}\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        f"  random_starting_mirror: {int(enabled)}\n"
        "  area_keys: true\n  room_sanity: true\n  ability_gating: false\n" + plan
    )


def _owned_locations(multiworld, name, owner):
    return [(loc.player, loc.name) for loc in multiworld.get_filled_locations()
            if loc.item and loc.item.name == name and loc.item.player == owner]


@pytest.mark.parametrize("seed", [526, 515])
def test_real_from_pool_plando_does_not_duplicate_tutorial_reward(tmp_path, seed):
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n      force: true\n"
    )
    mw = generate_from_player_yamls(tmp_path, seed, _player_yaml("Plando Probe", plan))
    chest = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    assert chest.item.name != STARTING_MIRROR_ITEM
    assert chest.locked and chest.item.name in starting_mirror_candidates(True)
    assert _owned_locations(mw, STARTING_MIRROR_ITEM, 1) == [(1, "Rainbow Route - Central Circle")]
    assert not mw.get_unfilled_locations()
    assert mw.worlds[1].fill_slot_data()["tracker"]["starting_mirror_tutorial_item"] == chest.item.name


def test_tutorial_draw_preserves_all_active_from_pool_choices(tmp_path, monkeypatch):
    reserved = {STARTING_MIRROR_ITEM, "Rainbow Route East - Hub Connection"}
    checked_players = []
    original = KirbyAmWorld._reserve_tutorial_reward

    def inspect_draw(world, planned):
        if getattr(world, "_starting_mirror_placeholder", None) is not None:
            assert planned == reserved
            checked_players.append(world.player)
        original(world, planned)

    monkeypatch.setattr(KirbyAmWorld, "_reserve_tutorial_reward", inspect_draw)
    plan = (
        "  plando_items:\n"
        "    - items: ['Rainbow Route Room 01 - Hub Connection', 'Rainbow Route East - Hub Connection']\n"
        "      locations: [Rainbow Route - Central Circle]\n      world: Second\n      count: 1\n      force: true\n"
        "    - items: ['Rainbow Route West - Hub Connection']\n"
        "      locations: [Rainbow Route - Room 01]\n      world: Second\n      count: {min: 0, max: 0}\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("First", plan), _player_yaml("Second"))
    planned = mw.get_location("Rainbow Route - Central Circle", 2).item
    assert checked_players == [1]
    assert planned is not None and planned.player == 1 and planned.name in reserved
    assert _owned_locations(mw, planned.name, 1) == [(2, "Rainbow Route - Central Circle")]
    assert len(_owned_locations(mw, planned.name, 2)) == 1
    assert mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1).item.name not in reserved


def test_option_off_allows_ordinary_plando_to_tutorial_chest(tmp_path):
    plan = (
        "  plando_items:\n"
        "    - item: Rainbow Route East - Hub Connection\n"
        f"      location: {TUTORIAL_WORLD_MAP_NAME}\n      force: true\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Option Off", plan, enabled=False))
    assert mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1).item.name == "Rainbow Route East - Hub Connection"
    assert not _owned_locations(mw, STARTING_MIRROR_ITEM, 1)


def test_no_unreserved_tutorial_connection_fails_clearly():
    from Fill import parse_planned_blocks
    from Options import OptionError, PlandoItems

    multiworld = setup_multiworld([KirbyAmWorld], steps=STEPS[:-1], seed=520,
                                  options={"random_starting_mirror": 1, "area_keys": 1,
                                           "plando_items": PlandoItems.from_any([{
                                               "item": STARTING_MIRROR_ITEM, "location": "Rainbow Route - Central Circle",
                                           }]).value})
    multiworld.plando_item_blocks = parse_planned_blocks(multiworld)
    candidates = starting_mirror_candidates(True)
    multiworld.itempool[:] = [item for item in multiworld.itempool if item.name not in candidates]
    with pytest.raises(OptionError, match="Random Starting Mirror has no eligible Central Circle Hub Connection"):
        KirbyAmWorld.stage_generate_basic(multiworld)


def _non_local_connections(names):
    return "  non_local_items:\n" + "".join(f"    - {name}\n" for name in names)


def test_random_starting_mirror_rejects_wholly_non_local_choices(tmp_path):
    from Options import OptionError

    plan = _non_local_connections(starting_mirror_candidates(True))
    with pytest.raises(OptionError, match="Remove at least one eligible connection from non_local_items"):
        generate_from_player_yamls(tmp_path, 526, _player_yaml("First", plan), _player_yaml("Second"))


@pytest.mark.parametrize("defer_for_plando", [False, True])
def test_tutorial_draw_respects_non_local_items(tmp_path, defer_for_plando):
    local = "Rainbow Route West - Hub Connection"
    non_local = [name for name in starting_mirror_candidates(True) if name != local]
    plan = _non_local_connections(non_local)
    if defer_for_plando:
        plan += (
            "  plando_items:\n"
            f"    - item: {STARTING_MIRROR_ITEM}\n"
            "      location: Rainbow Route - Central Circle\n"
            "      world: Second\n"
            "      force: true\n"
        )
    multiworld = generate_from_player_yamls(
        tmp_path, 526, _player_yaml("First", plan), _player_yaml("Second"),
    )
    chest = multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    assert chest.locked and chest.item is not None
    assert (chest.item.name, chest.item.player) == (local, 1)
    assert chest.item_rule(chest.item)
    assert all(_owned_locations(multiworld, name, 1)[0][0] == 2 for name in non_local)


@pytest.mark.parametrize("defer_for_plando", [False, True])
def test_required_tutorial_connection_cannot_be_excluded(tmp_path, caplog, defer_for_plando):
    from BaseClasses import LocationProgressType

    options = f"  exclude_locations:\n    - {TUTORIAL_WORLD_MAP_NAME}\n"
    if defer_for_plando:
        options += (
            "  plando_items:\n"
            f"    - item: {STARTING_MIRROR_ITEM}\n"
            "      location: Rainbow Route - Central Circle\n      force: true\n"
        )
    multiworld = generate_from_player_yamls(tmp_path, 526, _player_yaml("Excluded Tutorial", options))
    chest = multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, 1)

    assert f"Unable to exclude location {TUTORIAL_WORLD_MAP_NAME}" in caplog.text
    assert chest.progress_type is LocationProgressType.DEFAULT
    assert chest.locked and chest.item.advancement
    assert chest.can_fill(CollectionState(multiworld), chest.item, check_access=False)
    if defer_for_plando:
        assert chest.item.name != STARTING_MIRROR_ITEM


def test_from_pool_plando_keeps_tutorial_reward_out_of_hub_item_link(tmp_path, caplog):
    links = (
        "  item_links:\n"
        "    - name: Shared Hubs\n"
        "      item_pool: [HubConnections]\n"
        "      replacement_item: null\n"
    )
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n      force: true\n"
    )
    locality = _non_local_connections(
        name for name in starting_mirror_candidates(True) if name != STARTING_MIRROR_ITEM
    )
    multiworld = generate_from_player_yamls(tmp_path, 526, _player_yaml("First", links + plan),
                                           _player_yaml("Second", links + locality))
    first = multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    second = multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, 2)
    planned = multiworld.get_location("Rainbow Route - Central Circle", 1)
    assert first.item is not None and first.item.player == 1
    assert first.item.name in starting_mirror_candidates(True) and first.item.name != STARTING_MIRROR_ITEM
    assert second.item is not None and second.item.name == STARTING_MIRROR_ITEM
    assert planned.item is not None and (planned.item.name, planned.item.player) == (STARTING_MIRROR_ITEM, 1)
    assert _owned_locations(multiworld, STARTING_MIRROR_ITEM, 1) == [(1, planned.name)]
    group, = multiworld.groups
    assert any(item.player == group and item.name in starting_mirror_candidates(True)
               for item in multiworld.itempool)
    assert not multiworld.get_unfilled_locations()
    assert multiworld.worlds[1].fill_slot_data()["tracker"]["starting_mirror_tutorial_item"] == first.item.name
    assert "Could not remove" not in caplog.text
    assert "Unable to place all items" not in caplog.text


@pytest.mark.parametrize("second_player", [False, True])
@pytest.mark.parametrize("exclude_planned", [False, True])
def test_hub_link_cannot_consume_the_forced_plando_copy(tmp_path, caplog, second_player, exclude_planned):
    from Options import OptionError

    links = (
        "  item_links:\n"
        "    - name: Shared Hubs\n"
        "      item_pool: [HubConnections]\n"
        "      replacement_item: null\n"
    )
    if exclude_planned:
        links += f"      exclude: ['{STARTING_MIRROR_ITEM}']\n"
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n      force: true\n"
    )
    players = [_player_yaml("First", links + plan)]
    if second_player:
        locality = _non_local_connections(
            name for name in starting_mirror_candidates(True) if name != "Rainbow Route East - Hub Connection"
        )
        players.append(_player_yaml("Second", links + locality))

    if not exclude_planned:
        with pytest.raises(OptionError, match=(
            r"First \(P1\): Item Link 'Shared Hubs' would take 'Rainbow Route Room 01 - Hub Connection'"
            r".*Add 'Rainbow Route Room 01 - Hub Connection' to the exclude list for Item Link 'Shared Hubs'"
        )):
            generate_from_player_yamls(tmp_path, 526, *players)
        return

    mw = generate_from_player_yamls(tmp_path, 526, *players)
    chest = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    assert chest.locked and chest.item.player == 1
    assert chest.item.name in starting_mirror_candidates(True) and chest.item.name != STARTING_MIRROR_ITEM
    assert _owned_locations(mw, STARTING_MIRROR_ITEM, 1) == [(1, "Rainbow Route - Central Circle")]
    group, = mw.groups
    assert not _owned_locations(mw, STARTING_MIRROR_ITEM, group)
    assert _owned_locations(mw, "Cabbage Cavern Center - Hub Connection", group)
    packed, = (tmp_path / "output").glob("*.zip")
    from .support.integration_generation import load_multidata_from_archive

    packed_locations = load_multidata_from_archive(packed)["locations"]
    plan_id = KirbyAmWorld.item_name_to_id[STARTING_MIRROR_ITEM]
    assert packed_locations[1][KirbyAmWorld.location_name_to_id["Rainbow Route - Central Circle"]][:2] == (plan_id, 1)
    assert sum(
        entry[:2] == (plan_id, 1) for locations in packed_locations.values() for entry in locations.values()
    ) == 1
    assert not mw.get_unfilled_locations()
    assert "Could not remove" not in caplog.text
    assert "Unable to place all items" not in caplog.text


def test_skip_if_solo_leaves_forced_pool_items_private(tmp_path):
    plan = (
        "  item_links:\n"
        "    - name: Shared Hubs\n"
        "      item_pool: [HubConnections]\n"
        "      replacement_item: null\n"
        "      skip_if_solo: true\n"
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n      force: true\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("First", plan))
    assert not mw.groups
    assert _owned_locations(mw, STARTING_MIRROR_ITEM, 1) == [(1, "Rainbow Route - Central Circle")]
    assert not mw.get_unfilled_locations()


@pytest.mark.parametrize("adds_planned_copy", [False, True])
def test_prior_item_link_replacement_can_change_later_group_pool(tmp_path, adds_planned_copy):
    from Options import OptionError

    def links(replacement):
        return (
            "  item_links:\n"
            "    - name: Early Hubs\n"
            "      item_pool: [Cabbage Cavern Center - Hub Connection, Carrot Castle - Hub Connection]\n"
            f"      replacement_item: {replacement}\n"
            "    - name: Later Hubs\n"
            f"      item_pool: [{STARTING_MIRROR_ITEM}, Mustard Mountain - Hub Connection]\n"
            "      replacement_item: null\n"
        )

    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n      force: true\n"
    )
    locality = _non_local_connections(
        name for name in starting_mirror_candidates(True) if name != STARTING_MIRROR_ITEM
    )
    players = (
        _player_yaml("First", links("null") + plan),
        _player_yaml("Second", links(STARTING_MIRROR_ITEM if adds_planned_copy else "null") + locality),
    )
    if adds_planned_copy:
        # Before linking, P2's only 1-01 is locked in the tutorial chest. The
        # first group replaces its shared copies with a fresh 1-01 for P2,
        # letting the second group consume P1's otherwise-private plan.
        with pytest.raises(OptionError, match=r"Item Link 'Later Hubs' would take 'Rainbow Route Room 01 - Hub Connection'"):
            generate_from_player_yamls(tmp_path, 526, *players)
    else:
        mw = generate_from_player_yamls(tmp_path, 526, *players)
        assert _owned_locations(mw, STARTING_MIRROR_ITEM, 1) == [(1, "Rainbow Route - Central Circle")]
        early, late = mw.groups
        assert _owned_locations(mw, "Cabbage Cavern Center - Hub Connection", early)
        assert _owned_locations(mw, "Mustard Mountain - Hub Connection", late)
        assert not mw.get_unfilled_locations()


@pytest.mark.parametrize("location_selector", ["Rainbow Route - Central Circle", "early_locations"])
def test_plando_can_choose_one_of_all_tutorial_hubs(tmp_path, caplog, location_selector):
    from .support.integration_generation import load_multidata_from_archive

    candidates = list(starting_mirror_candidates(True))
    plan = (
        "  plando_items:\n"
        f"    - items: {candidates!r}\n"
        f"      locations: [{location_selector}]\n      count: 1\n      force: true\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("All Alternatives", plan))
    planned = mw.get_location("Rainbow Route - Central Circle", 1).item
    chest = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    assert planned is not None and planned.name in candidates
    assert chest.item is not None and chest.item.name in candidates and chest.item.name != planned.name
    assert all(len(_owned_locations(mw, candidate, 1)) == 1 for candidate in candidates)
    assert not mw.get_unfilled_locations()
    packed, = (tmp_path / "output").glob("*.zip")
    slot = load_multidata_from_archive(packed)["slot_data"][1]
    assert slot["tracker"]["starting_mirror_tutorial_item"] == chest.item.name
    assert "Could not remove" not in caplog.text
    assert "Unable to place all items" not in caplog.text


@pytest.mark.parametrize("private_replacement", [True, False])
@pytest.mark.parametrize("warning_mode", ["", "      force: false\n", "      force: true\n"])
def test_linked_plando_uses_private_replacement_or_rejects_synthesis(
    tmp_path, caplog, private_replacement, warning_mode,
):
    from Options import OptionError

    def links(replacement):
        return (
            "  item_links:\n"
            "    - name: Early Hubs\n"
            "      item_pool: [Cabbage Cavern Center - Hub Connection, Carrot Castle - Hub Connection]\n"
            "      replacement_item: null\n"
            "    - name: Later Hubs\n"
            f"      item_pool: [{STARTING_MIRROR_ITEM}, Mustard Mountain - Hub Connection]\n"
            f"      replacement_item: {replacement}\n"
            "      link_replacement: false\n"
        )

    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        + warning_mode
    )
    locality = _non_local_connections(
        name for name in starting_mirror_candidates(True) if name != "Rainbow Route East - Hub Connection"
    )
    players = (
        _player_yaml("First", links(STARTING_MIRROR_ITEM if private_replacement else "null") + plan),
        _player_yaml("Second", links("null") + locality),
    )
    if not private_replacement:
        with pytest.raises(OptionError, match=r"Item Link 'Later Hubs'.*needed by from-pool plando"):
            generate_from_player_yamls(tmp_path, 526, *players)
        assert not list((tmp_path / "output").glob("*.zip"))
        return
    mw = generate_from_player_yamls(tmp_path, 526, *players)
    assert [(slot, name) for slot, name in _owned_locations(mw, STARTING_MIRROR_ITEM, 1)
            if slot in mw.player_ids] == [(1, "Rainbow Route - Central Circle")]
    _, later = mw.groups
    assert _owned_locations(mw, STARTING_MIRROR_ITEM, later)
    assert not mw.get_unfilled_locations()
    assert "Could not remove" not in caplog.text
    assert "Unable to place all items" not in caplog.text


def test_single_private_replacement_cannot_cover_two_from_pool_plans(tmp_path):
    from Options import OptionError

    setup = (
        "  item_links:\n"
        "    - name: Original Hub\n"
        f"      item_pool: ['{STARTING_MIRROR_ITEM}']\n"
        f"      replacement_item: {STARTING_MIRROR_ITEM}\n"
        "      link_replacement: false\n"
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
    )
    with pytest.raises(OptionError, match=r"Item Link 'Original Hub'.*needed by from-pool plando"):
        generate_from_player_yamls(tmp_path, 526, _player_yaml("First", setup), _player_yaml("Second", setup))
    assert not list((tmp_path / "output").glob("*.zip"))


def test_explicit_not_from_pool_hub_keeps_its_intentional_copy(tmp_path, caplog):
    assert STARTING_MIRROR_ITEM in starting_mirror_candidates(True)
    setup = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        "      force: true\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Room 01\n"
        "      from_pool: false\n"
        "      force: true\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Explicit Copy", setup))
    assert sorted(name for _, name in _owned_locations(mw, STARTING_MIRROR_ITEM, 1)) == [
        "Rainbow Route - Central Circle", "Rainbow Route - Room 01",
    ]
    assert "Could not remove" not in caplog.text


@pytest.mark.parametrize(("seed", "owner_gets_replacement"), [(526, True), (515, False)])
def test_partial_replacement_requires_an_actual_stock_draw(tmp_path, seed, owner_gets_replacement):
    from Options import OptionError

    def link(replacement):
        return (
            "  item_links:\n"
            "    - name: Original Hub\n"
            f"      item_pool: ['{STARTING_MIRROR_ITEM}']\n"
            f"      replacement_item: {replacement}\n"
            "      link_replacement: false\n"
        )

    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
    )
    locality = _non_local_connections(
        name for name in starting_mirror_candidates(True) if name != "Rainbow Route East - Hub Connection"
    )
    players = (
        _player_yaml("First", link(STARTING_MIRROR_ITEM) + plan),
        _player_yaml("Second", link("null") + locality),
    )
    if not owner_gets_replacement:
        with pytest.raises(OptionError, match=r"1 unexpected item.*after partial replacements"):
            generate_from_player_yamls(tmp_path, seed, *players)
        assert not list((tmp_path / "output").glob("*.zip"))
        return
    mw = generate_from_player_yamls(tmp_path, seed, *players)
    check = mw.get_location("Rainbow Route - Central Circle", 1)
    assert check.item is not None and (check.item.player, check.item.name) == (1, STARTING_MIRROR_ITEM)
    assert not mw.get_unfilled_locations()

def test_tutorial_alternatives_can_ignore_a_linked_candidate(tmp_path, caplog):
    candidates = list(starting_mirror_candidates(True))
    link = (
        "  item_links:\n"
        "    - name: Original Hub\n"
        f"      item_pool: ['{STARTING_MIRROR_ITEM}']\n"
        "      replacement_item: null\n"
    )
    plan = (
        "  plando_items:\n"
        f"    - items: {candidates!r}\n"
        "      locations: [Rainbow Route - Central Circle]\n      count: 1\n      force: true\n"
    )
    locality = _non_local_connections(name for name in candidates if name != "Rainbow Route East - Hub Connection")
    mw = generate_from_player_yamls(
        tmp_path, 3, _player_yaml("First", plan + link), _player_yaml("Second", link + locality),
    )
    tutorial = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    planned = mw.get_location("Rainbow Route - Central Circle", 1)
    pool = set(candidates) - {STARTING_MIRROR_ITEM}
    assert tutorial.item.name in pool
    assert planned.item.name in pool - {tutorial.item.name}
    assert tutorial.item.player == planned.item.player == 1
    link_slot, = mw.groups
    assert _owned_locations(mw, STARTING_MIRROR_ITEM, link_slot)
    assert not mw.get_unfilled_locations()
    assert "Could not remove" not in caplog.text
    assert "Unable to place all items" not in caplog.text


@pytest.mark.parametrize("seed", [515, 526])
def test_unplaced_off_pool_block_cannot_explain_a_synthesized_hub(tmp_path, seed):
    from Options import OptionError

    link = (
        "  item_links:\n"
        "    - name: Original Hub\n"
        f"      item_pool: ['{STARTING_MIRROR_ITEM}']\n"
        "      replacement_item: null\n"
        "      link_replacement: false\n"
    )
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        "      from_pool: false\n"
    )
    locality = _non_local_connections(
        name for name in starting_mirror_candidates(True) if name != "Rainbow Route East - Hub Connection"
    )
    with pytest.raises(OptionError, match=r"Item Link 'Original Hub'.*needed by from-pool plando"):
        generate_from_player_yamls(
            tmp_path, seed, _player_yaml("First", link + plan), _player_yaml("Second", link + locality),
        )
    assert not list((tmp_path / "output").glob("*.zip"))


def test_optional_off_pool_hub_with_distinct_target_keeps_its_proven_copy(tmp_path, caplog):
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        "      force: true\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Room 01\n"
        "      from_pool: false\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Explicit Copy", plan))
    assert sorted(name for _, name in _owned_locations(mw, STARTING_MIRROR_ITEM, 1)) == [
        "Rainbow Route - Central Circle", "Rainbow Route - Room 01",
    ]
    assert "Could not remove" not in caplog.text

def test_off_pool_hub_placed_in_another_game_still_has_kirby_provenance(tmp_path):
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        "      force: true\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Bottom Left Chest\n"
        "      world: Quest\n"
        "      from_pool: false\n"
    )
    mw = generate_from_player_yamls(
        tmp_path, 526, _player_yaml("Kirby", plan), "name: Quest\ngame: APQuest\nAPQuest: {}\n",
    )
    assert sorted(_owned_locations(mw, STARTING_MIRROR_ITEM, 1)) == [
        (1, "Rainbow Route - Central Circle"), (2, "Bottom Left Chest"),
    ]
    assert not mw.get_unfilled_locations()


@pytest.mark.parametrize(("items", "count", "deferred"), [
    (f"['{STARTING_MIRROR_ITEM}']", "{min: 0, max: 0}", False),
    (f"{{'{STARTING_MIRROR_ITEM}': 0}}", "false", False),
    (f"{{'{STARTING_MIRROR_ITEM}': 1}}", "{min: 0, max: 1}", True),
])
def test_raw_plando_defers_tutorial_only_for_possible_hub_rewards(tmp_path, monkeypatch, items, count, deferred):
    original = KirbyAmWorld._place_tutorial_hub_connection
    observed = []

    def inspect_initial_lock(world, locations):
        code = original(world, locations)
        observed.append(getattr(world, "_starting_mirror_placeholder", None) is not None)
        return code

    monkeypatch.setattr(KirbyAmWorld, "_place_tutorial_hub_connection", inspect_initial_lock)
    plan = (
        "  plando_items:\n"
        f"    - items: {items}\n"
        "      locations: [Rainbow Route - Central Circle]\n"
        f"      count: {count}\n      force: false\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Tutorial Probe", plan))
    assert observed == [deferred]
    chest = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    assert chest.locked and chest.item.name in starting_mirror_candidates(True)
    assert not mw.get_unfilled_locations()


def test_overlapping_optional_plando_cannot_exhaust_all_tutorial_hubs(tmp_path):
    candidates = list(starting_mirror_candidates(True))
    shared_check = "Rainbow Route - Central Circle"
    plan = "  plando_items:\n" + (
        f"    - items: {candidates!r}\n"
        f"      locations: [{shared_check}]\n      count: 1\n      force: false\n"
    ) * len(candidates)
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Shared Destinations", plan))
    chest = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    check = mw.get_location(shared_check, 1)
    assert chest.locked and check.locked
    assert {chest.item.name, check.item.name} <= set(candidates)
    assert chest.item.name != check.item.name
    assert all(len(_owned_locations(mw, name, 1)) == 1 for name in candidates)
    assert not mw.get_unfilled_locations()


def test_distinct_fixed_plando_can_still_exhaust_all_tutorial_hubs(tmp_path):
    from Options import OptionError

    candidates = list(starting_mirror_candidates(True))
    locations = ["Rainbow Route - Central Circle", "Rainbow Route - Room 01", "Rainbow Route Hub Room (East) - Big Chest", "Rainbow Route Room 02 - Small Chest"]
    plan = "  plando_items:\n" + "".join(
        f"    - item: {item}\n      location: {loc}\n      force: true\n"
        for item, loc in zip(candidates, locations, strict=True)
    )
    with pytest.raises(OptionError, match="no eligible Central Circle Hub Connection"):
        generate_from_player_yamls(tmp_path, 526, _player_yaml("No Spare Hub", plan))
    assert not list((tmp_path / "output").glob("*.zip"))


@pytest.mark.parametrize("routing", ["shared", "different_players", "dynamic"])
def test_deferral_bound_tracks_real_fixed_destinations_and_unknown_selectors(routing):
    from types import SimpleNamespace

    from BaseClasses import Location, PlandoItemBlock
    from ..starting_mirror import deferred_tutorial_candidates

    candidates = frozenset(starting_mirror_candidates(True))
    shared = Location(1, "Same check name", 1)
    blocks = []
    for player in range(1, len(candidates) + 1):
        dynamic = routing == "dynamic" and player == 1
        blocks.append(PlandoItemBlock(
            player=1, from_pool=True, force=False, items=sorted(candidates),
            locations=["early_locations" if dynamic else shared.name],
            resolved_locations=[Location(player, shared.name, 1) if routing == "different_players" else shared],
            count={"max": 1},
        ))
    world = SimpleNamespace(
        player=1, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(non_local_items=SimpleNamespace(value=set())),
        multiworld=SimpleNamespace(
            groups={}, plando_item_blocks={1: blocks},
            itempool=[SimpleNamespace(name=name, player=1) for name in candidates],
        ),
    )
    assert deferred_tutorial_candidates(world, candidates) == (candidates if routing == "shared" else frozenset())

def test_partial_overlap_cannot_exhaust_all_tutorial_hubs(tmp_path):
    candidates = list(starting_mirror_candidates(True))
    locations = ["Rainbow Route - Central Circle", "Rainbow Route - Room 01", "Rainbow Route Hub Room (East) - Big Chest", "Rainbow Route Room 02 - Small Chest"]
    plan = "  plando_items:\n" + "".join(
        f"    - item: {item}\n      locations: {targets!r}\n      count: 1\n      force: false\n"
        for item, targets in zip(candidates, [locations[:1]] * 3 + [locations[1:]], strict=True)
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Partial Overlap", plan))
    chest = mw.get_location(TUTORIAL_WORLD_MAP_NAME, 1)
    assert chest.locked and chest.item.name in candidates
    assert not mw.get_unfilled_locations()


def test_deferred_plando_does_not_precollect_moonlight_key_or_crash_area_key_plando(tmp_path):
    plan = (
        "  plando_items:\n"
        f"    - item: {STARTING_MIRROR_ITEM}\n"
        "      location: Rainbow Route - Central Circle\n"
        "      force: true\n"
        "    - item: Moonlight Mansion - Area Key\n"
        "      location: Rainbow Route - Room 01\n"
        "      force: true\n"
    )
    mw = generate_from_player_yamls(tmp_path, 526, _player_yaml("Deferred Area Key", plan))
    assert "Moonlight Mansion - Area Key" not in {item.name for item in mw.precollected_items[1]}
    assert mw.get_location("Rainbow Route - Room 01", 1).item.name == "Moonlight Mansion - Area Key"
    assert _owned_locations(mw, "Moonlight Mansion - Area Key", 1) == [(1, "Rainbow Route - Room 01")]
    assert not mw.get_unfilled_locations()
