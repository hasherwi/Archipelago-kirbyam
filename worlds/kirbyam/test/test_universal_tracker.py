"""Source-level reconstruction tests; optional upstream UT core integration."""
import io
import json
import logging
from collections import Counter
from unittest.mock import patch

import pytest
from BaseClasses import CollectionState
from NetUtils import NetworkItem
from test.general import setup_multiworld, gen_steps
from worlds.AutoWorld import call_all
from .. import KirbyAmWorld
from ..data import format_entrance_key, format_region_label
from ..options import KirbyAmOptions


def reconstruct(slot):
    mw = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    mw.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    mw.generation_is_fake = True
    with patch('worlds.kirbyam.build_enemy_copy_ability_policy', side_effect=AssertionError('rerolled')):
        for step in gen_steps:
            call_all(mw, step)
    return mw


def snapshot(mw, names):
    state = CollectionState(mw)
    for name in names:
        state.collect(mw.worlds[1].create_item(name), True)
    state.sweep_for_advancements(locations=[loc for loc in mw.get_locations() if loc.address is None])
    return ({loc.address for loc in mw.get_reachable_locations(state, 1) if loc.address is not None},
            mw.completion_condition[1](state))


@pytest.mark.parametrize('mode,rooms,keys,goal', [(0, 0, 1, 0), (1, 1, 1, 1), (2, 0, 0, 2), (1, 0, 0, 4),
                                                        (0, 1, 1, 5), (1, 0, 0, 5)])
def test_roundtrip_resolved_options_graph_inventory_and_progression(mode, rooms, keys, goal):
    original = setup_multiworld(KirbyAmWorld, seed=1054, options={
        'ability_randomization_mode': mode, 'room_sanity': rooms, 'area_keys': keys,
        'goal': goal, 'configured_area_boss': 'random', 'shards': 'random',
        'starting_kirby_color': 'random', 'advanced_logic': 1,
        'start_with_all_maps': 1, 'ability_gating': 1,
    })
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot["tracker"]["version"] == 3
    rebuilt = reconstruct(slot)
    a, b = original.worlds[1], rebuilt.worlds[1]
    for name in KirbyAmOptions.__annotations__:
        assert getattr(a.options, name).value == getattr(b.options, name).value
    assert a._enemy_copy_ability_policy == b._enemy_copy_ability_policy
    assert a._get_resolved_configured_area_boss_goal_key() == b._get_resolved_configured_area_boss_goal_key()
    assert (Counter(i.name for i in original.precollected_items[1])
            == Counter(i.name for i in rebuilt.precollected_items[1]))

    def topology(mw):
        return sorted((e.name, e.connected_region.name if e.connected_region else None)
                      for r in mw.regions for e in r.exits)
    assert topology(original) == topology(rebuilt)
    assert ({(loc.name, loc.address) for loc in original.get_locations()}
            == {(loc.name, loc.address) for loc in rebuilt.get_locations()})
    received = []
    assert snapshot(original, received) == snapshot(rebuilt, received)
    for item in original.itempool:
        if item.advancement:
            received.append(item.name)
            assert snapshot(original, received) == snapshot(rebuilt, received)


@pytest.mark.parametrize("version", [None, 1, 2, 99, True, 3.0, "3"])
def test_unsupported_tracker_versions_are_rejected(version):
    with pytest.raises(ValueError, match="Update the KirbyAM APWorld and generate a new seed"):
        KirbyAmWorld.interpret_slot_data({"tracker": {"version": version}})


@pytest.mark.parametrize("slot", [
    {}, {"tracker": None}, {"tracker": {"version": 3, "options": []}},
    {"tracker": {"version": 3, "options": {}}},
])
def test_missing_or_malformed_tracker_data_fails_explicitly(slot):
    with pytest.raises(ValueError, match="tracker|Tracker"):
        KirbyAmWorld.interpret_slot_data(slot)


@pytest.fixture(scope="module")
def generated_seed_slot():
    """Share serialized seed data, never the mutable slot or multiworld."""
    slots: dict[tuple, str] = {}

    def fresh(**options):
        key = tuple(sorted(options.items()))
        if key not in slots:
            world = setup_multiworld(KirbyAmWorld, seed=1054, options=options).worlds[1]
            slots[key] = json.dumps(world.fill_slot_data())
        return json.loads(slots[key])

    return fresh


@pytest.mark.parametrize(("seed_options", "path", "replacement", "error"), [
    ({"goal": "defeat_area_boss"}, ("tracker", "options", "goal"), 1, "goal"),
    ({"goal": "defeat_any_area_boss"}, ("tracker", "options", "goal"), True, "goal"),
    ({"goal": "defeat_area_boss_count", "required_area_bosses": 3},
     ("tracker", "options", "required_area_bosses"), 1, "required area boss count"),
    ({"goal": "defeat_area_boss_count", "required_area_bosses": 3},
     ("required_area_bosses",), "3", "required area boss count"),
    ({"goal": "defeat_area_boss", "configured_area_boss": "king_golem"},
     ("goal_configured_area_boss_key",), "BOSS_DEFEAT_5", "configured area boss"),
    ({"goal": "defeat_area_boss", "configured_area_boss": "king_golem"},
     ("tracker", "options", "configured_area_boss"), 5, "configured area boss"),
    ({"goal": "defeat_area_boss", "configured_area_boss": "king_golem"},
     ("configured_area_boss",), False, "configured area boss"),
])
def test_tracker_and_live_client_reject_disagreeing_goal_contract(generated_seed_slot, seed_options, path, replacement, error):
    from ..client import _current_seed_slot

    slot = generated_seed_slot(**seed_options)
    assert _current_seed_slot(slot)
    assert KirbyAmWorld.interpret_slot_data(slot) == slot
    parent = slot
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = replacement
    assert not _current_seed_slot(slot)
    with pytest.raises(ValueError, match=f"Invalid Kirby tracker {error}"):
        KirbyAmWorld.interpret_slot_data(slot)


@pytest.mark.parametrize(("field", "changed_nested"), [
    ("room_sanity", 0),
    ("area_keys", 0),
    ("ability_gating", 0),
    ("advanced_logic", 0),
    ("random_starting_mirror", 0),
    ("start_with_all_maps", 1),
    ("shards", 0),
    ("ability_randomization_mode", 1),
    ("ability_randomization_statues", 1),
    ("ability_randomization_boss_spawns", 0),
    ("ability_randomization_minibosses", 0),
    ("ability_randomization_passive_enemies", 0),
    ("ability_randomization_no_ability_weight", 56),
])
def test_tracker_and_live_client_reject_disagreeing_graph_options(generated_seed_slot, field, changed_nested):
    from ..client import _current_seed_slot

    slot = generated_seed_slot(room_sanity=1, area_keys=1, ability_gating=1, advanced_logic=1,
                               random_starting_mirror=1)
    assert _current_seed_slot(slot)
    assert KirbyAmWorld.interpret_slot_data(slot) == slot
    assert slot["tracker"]["options"][field] != changed_nested

    slot["tracker"]["options"][field] = changed_nested
    assert not _current_seed_slot(slot)
    with pytest.raises(ValueError, match=f"Invalid Kirby tracker {field}"):
        KirbyAmWorld.interpret_slot_data(slot)


@pytest.mark.parametrize(("field", "public", "nested"), [
    ("room_sanity", 1, 1),
    ("room_sanity", True, True),
    ("room_sanity", True, 1.0),
    ("ability_randomization_mode", True, 1),
    ("ability_randomization_mode", 99, 99),
    ("ability_randomization_no_ability_weight", 101, 101),
])
def test_tracker_and_live_client_reject_invalid_mirrored_types_and_values(generated_seed_slot, field, public, nested):
    from ..client import _current_seed_slot

    slot = generated_seed_slot()
    slot[field] = public
    slot["tracker"]["options"][field] = nested
    assert not _current_seed_slot(slot)
    with pytest.raises(ValueError, match=f"Invalid Kirby tracker {field}"):
        KirbyAmWorld.interpret_slot_data(slot)


@pytest.mark.parametrize("missing", ["public", "tracker"])
def test_schema2_archives_require_explicit_starting_mirror(missing):
    from ..client import _current_seed_slot

    slot = setup_multiworld(KirbyAmWorld, seed=1054, options={
        "random_starting_mirror": 0,
    }).worlds[1].fill_slot_data()
    assert _current_seed_slot(slot)
    assert reconstruct(slot).worlds[1].options.random_starting_mirror.value == 0
    target = slot if missing == "public" else slot["tracker"]["options"]
    del target["random_starting_mirror"]
    assert not _current_seed_slot(slot)
    with pytest.raises(ValueError, match="random_starting_mirror|Incomplete Kirby tracker options"):
        KirbyAmWorld.interpret_slot_data(slot)


def test_room_sanity_option_help_counts_additional_checks_not_always_active_landmarks():
    from ..options import RoomSanity

    def addresses(enabled):
        multiworld = setup_multiworld(KirbyAmWorld, seed=1054, options={"room_sanity": enabled})
        return {loc.address for loc in multiworld.get_locations() if loc.address is not None}

    off, on = addresses(0), addresses(1)
    assert off < on
    assert f"adds {len(on - off)} locations" in RoomSanity.__doc__


@pytest.mark.parametrize("mode", [1, 2])
def test_tracker_schema_distinguishes_fixed_copy_room_statues(mode):
    from ..traversal_data import graph_items
    from ..wheel_traversal import COPY_ROOM_REGION, RACE_ENTRANCE, wheel_graph

    original = setup_multiworld(KirbyAmWorld, seed=1054, options={
        "ability_randomization_mode": mode,
        "ability_randomization_statues": 1,
        "ability_gating": 1,
        "area_keys": 0,
    })
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot["tracker"]["version"] == 3
    legacy = json.loads(json.dumps(slot))
    legacy["tracker"]["version"] = 1
    with pytest.raises(ValueError, match="Update the KirbyAM APWorld and generate a new seed"):
        reconstruct(legacy)

    restored = reconstruct(slot)
    # JSON serializes the Shuffle swap tuples as lists; compare the exact slot representation.
    assert restored.worlds[1]._enemy_copy_ability_policy == slot["enemy_copy_ability_policy"]
    for mw in (original, restored):
        world = mw.worlds[1]
        state = CollectionState(mw)
        access = "Copy Ability Room"
        for item in (graph_items(wheel_graph(True)) - {access}) | {"Wheel Ability"}:
            state.collect(world.create_item(item), prevent_sweep=True)
        entrance = mw.get_entrance(RACE_ENTRANCE, 1)
        with patch.object(state, "can_reach_region", side_effect=lambda region, _p: region == COPY_ROOM_REGION):
            assert not entrance.access_rule(state)
            state.collect(world.create_item(access), prevent_sweep=True)
            assert entrance.access_rule(state)
            state.remove(world.create_item("Wheel Ability"))
            assert not entrance.access_rule(state)


def test_shuffled_statue_spoiler_names_copy_room_exception():
    world = setup_multiworld(KirbyAmWorld, seed=1054, options={
        "ability_randomization_mode": 1,
        "ability_randomization_statues": 1,
    }).worlds[1]
    spoiler = io.StringIO()
    world.write_spoiler(spoiler)
    text = spoiler.getvalue()
    assert "Enemy and World Statue Copy Ability Shuffle (Copy Ability Room excluded)" in text
    assert "Wheel Statue" in text


def test_upstream_ut_core_history_checks_and_reconnect():
    core_module = pytest.importorskip('worlds.tracker.TrackerCore', reason='install upstream UT to run its actual core')
    from worlds.tracker import DeferredEntranceMode
    original = setup_multiworld(KirbyAmWorld, seed=1054, options={'room_sanity': 1, 'ability_randomization_mode': 1})
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    mw = reconstruct(slot)
    starts = list(original.precollected_items[1])
    # This is UT's run_generator cleanup, not an invented starting-item grant.
    mw.precollected_items[1] = [i for i in mw.precollected_items[1] if i.code is None]
    core = core_module.TrackerCore(logging.getLogger(__name__), False, False)
    core.multiworld, core.player_id, core.slot = mw, 1, 1
    core.enforce_deferred_connections = DeferredEntranceMode.default
    core.hide_excluded = False
    core.output_format = 'Location'
    core.sorting_priorities = {group.value: n for n, group in enumerate(core_module.TrackerLogLineGroup)}
    missing = {loc.address for loc in mw.get_locations() if loc.address is not None}
    core.set_missing_locations(missing)
    history = [NetworkItem(i.code, -2, 0, i.classification) for i in starts]
    history += [NetworkItem(i.code, -1, 2, i.classification) for i in original.itempool if i.advancement]
    for end in (len(starts), len(history), len(history)):
        core.set_items_received(history[:end])
        result = core.updateTracker()
        received_names = [original.worlds[1].item_id_to_name[i.item] for i in history[len(starts):end]]
        expected, goal = snapshot(original, received_names)
        assert set(core.locations_available) == expected
        assert mw.completion_condition[1](result.state) == goal
        assert result.all_items == Counter(original.worlds[1].item_id_to_name[i.item] for i in history[:end])
    checked = next(iter(core.locations_available))
    core.set_missing_locations(missing - {checked})
    assert checked not in {mw.worlds[1].location_name_to_id[n] for n in core.updateTracker().in_logic_locations}
    core.disconnect()
    assert core.multiworld is None and core.player_id is None


@pytest.mark.parametrize("mode,rooms", [("shuffled", "false"), ("off", "true")])
def test_real_ut_yamlless_generation_and_spheres(tmp_path, monkeypatch, mode, rooms):
    """Real Generate/Main + upstream UT initialization/core; no sockets or GUI."""
    import sys
    import Generate
    import Main
    core_module = pytest.importorskip('worlds.tracker.TrackerCore')
    from worlds.tracker import DeferredEntranceMode
    players = tmp_path / 'players'
    players.mkdir()
    (players / 'player.yaml').write_text(f'''name: UT1054
game: Kirby & The Amazing Mirror
Kirby & The Amazing Mirror:
  ability_randomization_mode: {mode}
  configured_area_boss: random
  goal: random
  shards: random
  room_sanity: {rooms}
  area_keys: true
  ability_gating: {str(mode != "off").lower()}
  exclude_locations:
    - Rainbow Route Room 06 (Lower) - Small Chest
  start_inventory:
    Sword Ability: 2
    Progressive Cell Battery: 1
    Cell Phone Battery: 2
    Copy Ability Room: 1
    Moonlight Mansion - Hub Connection: 1
''')
    monkeypatch.setattr(sys, 'argv', ['Generate.py', '--player_files_path', str(players), '--seed', '1054'])
    args = Generate.mystery_argparse()
    args.weights_file_path = args.meta_file_path = None
    args.skip_output = True
    original = Main.main(*Generate.main(args))
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    core = core_module.TrackerCore(logging.getLogger(__name__), False, False)
    priorities = {group.value: n for n, group in enumerate(core_module.TrackerLogLineGroup)}
    monkeypatch.setattr(core, '_set_host_settings', lambda: (
        str(tmp_path / 'no-yaml'), 'Location', False, False,
        DeferredEntranceMode.default, False, priorities, 'location'))
    monkeypatch.setattr(core, 'cached_multiworlds', [])
    monkeypatch.setattr(core, 'cached_slot_data', [])
    core.set_slot_params(KirbyAmWorld.game, 1, 'UT1054', 0)
    core.initalize_tracker_core(KirbyAmWorld, slot)
    assert core.multiworld is not None, core.gen_error
    assert (core.get_current_world().options.exclude_locations.value
            == original.worlds[1].options.exclude_locations.value)
    missing = {loc.address for loc in original.get_locations() if loc.address is not None}
    history = [NetworkItem(i.code, -2, 0, i.classification) for i in original.precollected_items[1]]
    state = CollectionState(original)
    while missing:
        state.sweep_for_advancements(locations=[loc for loc in original.get_locations() if loc.address is None])
        expected = {loc.address for loc in original.get_reachable_locations(state, 1) if loc.address in missing}
        core.set_missing_locations(missing.copy())
        core.set_items_received(history.copy())
        result = core.updateTracker()
        assert set(core.locations_available) == expected
        assert original.completion_condition[1](state) == core.multiworld.completion_condition[1](result.state)
        if not expected:
            break
        for address in expected:
            location = next(loc for loc in original.get_locations() if loc.address == address)
            item = location.item
            state.collect(item, True)
            history.append(NetworkItem(item.code, address, 1, item.classification))
        missing -= expected
    assert original.completion_condition[1](state)
    # Reconnect invokes real initialization with cached slot data and full history.
    core.disconnect()
    core.set_slot_params(KirbyAmWorld.game, 1, 'UT1054', 0)
    core.initalize_tracker_core(KirbyAmWorld, slot)
    core.set_missing_locations(missing)
    core.set_items_received(history)
    result = core.updateTracker()
    assert slot['tracker']['precollected_items']['Sword Ability'] == 2
    assert slot['tracker']['precollected_items']['Progressive Cell Battery'] == 1
    assert result.all_items == Counter(original.worlds[1].item_id_to_name[i.item] for i in history)
    assert result.all_items['Cell Phone Battery'] >= 2
    assert core.multiworld.completion_condition[1](result.state)

    # UT's exclusion display switch must survive YAML-less initialization too.
    core.hide_excluded = True
    core.set_missing_locations({loc.address for loc in original.get_locations() if loc.address is not None})
    result = core.updateTracker()
    assert 'Rainbow Route Room 06 (Lower) - Small Chest' not in result.in_logic_locations
    core.hide_excluded = False
    result = core.updateTracker()
    assert 'Rainbow Route Room 06 (Lower) - Small Chest' in result.in_logic_locations


@pytest.mark.parametrize("key", ["enemy_copy_ability_policy", "goal_configured_area_boss_key",
                                 "starting_kirby_color", "starting_kirby_color_name", "inventory"])
def test_incomplete_resolved_payload_is_rejected(key):
    world = setup_multiworld(KirbyAmWorld, seed=1054).worlds[1]
    slot = json.loads(json.dumps(world.fill_slot_data()))
    if key == "inventory":
        del slot["tracker"]["precollected_items"]
    else:
        del slot[key]
    with pytest.raises(ValueError, match="Missing Kirby tracker"):
        reconstruct(slot)


@pytest.mark.parametrize('qualified', [False, True])
@pytest.mark.parametrize('starting_phone', [False, True])
def test_phone_profile_and_ownership_roundtrip(qualified, starting_phone):
    """Source graph parity for both Phone route profiles and inventory origins."""
    from ..phone_traversal import PHONE, ENTRANCE, validate_phone_profile
    original = setup_multiworld(KirbyAmWorld, seed=1054, options={
        'ability_randomization_mode': 0 if qualified else 1,
        'ability_gating': 0 if qualified else 1,
        'minimum_health': 6, 'maximum_health': 10,
        'enemy_health_multiplier': 100, 'room_sanity': 1,
    })
    if starting_phone:
        original.worlds[1].push_precollected(original.worlds[1].create_item(PHONE))
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot['starting_phone_access'] is starting_phone
    assert slot['starting_battery_capacity'] == int(starting_phone)
    rebuilt = reconstruct(slot)
    assert original.worlds[1]._phone_route_signature == rebuilt.worlds[1]._phone_route_signature
    states = []
    for mw in (original, rebuilt):
        world = mw.worlds[1]
        assert validate_phone_profile(world, require_policy=True) is qualified
        assert sum(item.name == PHONE for item in mw.precollected_items[1]) == int(starting_phone)
        state = CollectionState(mw)
        for item in original.itempool:
            if item.advancement and item.name != PHONE:
                state.collect(world.create_item(item.name), True)
        state.sweep_for_advancements()
        assert mw.get_entrance(ENTRANCE, 1).can_reach(state) is starting_phone
        if not starting_phone:
            state.collect(world.create_item(PHONE), True)
        assert state.count(PHONE, 1) == 1
        assert mw.get_entrance(ENTRANCE, 1).can_reach(state)
        states.append({loc.name for loc in mw.get_reachable_locations(state, 1)})
    assert states[0] == states[1]


def test_candy_linked_fuse_restores_separate_seed_intent_and_preserves_legacy_rule():
    from ..conditional_routes import CANDY_FUSE as candy912_fuse
    from ..data import data

    original = setup_multiworld(KirbyAmWorld, seed=912, options={
        "ability_randomization_mode": 2, "ability_randomization_no_ability_weight": 100,
        "ability_gating": 1, "room_sanity": 1,
    })
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot[candy912_fuse.SLOT_KEY] is True
    assert candy912_fuse.SLOT_KEY not in slot["enemy_copy_ability_policy"]
    linked = reconstruct(slot)
    legacy = reconstruct({key: value for key, value in slot.items() if key != candy912_fuse.SLOT_KEY})
    assert linked.worlds[1]._candy912_linked_west_fuse
    assert not legacy.worlds[1]._candy912_linked_west_fuse
    assert linked.worlds[1]._enemy_copy_ability_policy == legacy.worlds[1]._enemy_copy_ability_policy
    for mw, expected in ((linked, False), (legacy, True)):
        chest = mw.get_location(data.locations[candy912_fuse.LOCATION].label, 1)
        state = CollectionState(mw)
        with patch.object(state, "can_reach_region", return_value=False):
            assert chest.access_rule(state) is expected
    with pytest.raises(ValueError, match="linked fuse patch contract"):
        reconstruct({**slot, candy912_fuse.SLOT_KEY: 1})


@pytest.mark.parametrize("legacy", [False, True])
def test_beam_gate_matches_the_seed_not_the_current_catalog(legacy):
    from .test_beam538_crossover import EDGE, UPSTREAM

    original = setup_multiworld(KirbyAmWorld, seed=773, options={
        "ability_randomization_mode": 0, "ability_gating": 1, "area_keys": 0,
    })
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    if legacy:
        slot["ability_gateable_abilities"].remove("Beam")
    world = reconstruct(slot).worlds[1]
    state = CollectionState(world.multiworld)
    edge = world.multiworld.get_entrance(format_entrance_key(EDGE), 1)
    upstream_label = format_region_label(UPSTREAM)
    state.can_reach_region = lambda name, player: name == upstream_label
    assert edge.access_rule(state) is legacy
    state.collect(world.create_item("Beam Ability"), prevent_sweep=True)
    assert edge.access_rule(state)
    assert world.fill_slot_data()["ability_gateable_abilities"] == slot["ability_gateable_abilities"]
    # The prior supported schema-2 slot omitted Beam from the random pool too.
    pool = Counter(item.name for item in world.multiworld.itempool)
    assert pool["Beam Ability"] == (0 if legacy else 1)
    assert pool["Ice Ability"] == 1


@pytest.fixture(scope="module")
def starting_ownership_archive(tmp_path_factory):
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    directory = tmp_path_factory.mktemp("starting-ownership")
    player = directory / "player.yaml"
    player.write_text(
        "name: Kirby\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        "  ability_gating: true\n  random_starting_abilities: 2\n  area_keys: true\n  room_sanity: true\n"
        "  start_inventory:\n    Moonlight Mansion - Area Key: 1\n", encoding="utf-8",
    )
    result = load_multidata_from_archive(generate_archive_from_fixture(player, directory / "archive", seed=526))
    return json.loads(json.dumps(result["slot_data"][1])), set(result["locations"][1])


@pytest.mark.parametrize("change,diagnostic", [
    ("missing_key", "starting Area Keys"),
    ("extra_bit", "starting Area Keys"),
    ("invalid_key_count", "starting Area Keys"),
    ("missing_gates", "ability gate catalog"),
    ("unknown_gate", "ability gate catalog"),
    ("literal_not_list", "ability gate catalog"),
    ("empty_gates", "ability gate catalog"),
    ("duplicate_gate", "ability gate catalog"),
])
def test_live_and_tracker_agree_on_starting_seed_contract(starting_ownership_archive, change, diagnostic):
    from copy import deepcopy
    from ..area_keys import AREA_KEY_AREA_ID_BY_LABEL
    from ..client import _current_seed_slot

    original, ids = starting_ownership_archive
    assert _current_seed_slot(original, active_ids=ids)
    assert KirbyAmWorld.interpret_slot_data(original) == original
    slot = deepcopy(original)
    key = "Moonlight Mansion - Area Key"
    inventory = slot["tracker"]["precollected_items"]
    assert inventory[key] == 1
    if change == "missing_key":
        del inventory[key]
    elif change == "extra_bit":
        slot["starting_area_key_bitfield"] ^= 1 << AREA_KEY_AREA_ID_BY_LABEL[key]
    elif change == "invalid_key_count":
        inventory[key] = True
    elif change == "missing_gates":
        del slot["ability_gateable_abilities"]
    elif change == "unknown_gate":
        slot["ability_gateable_abilities"].append("Not a Kirby Ability")
    elif change == "literal_not_list":
        slot["ability_gateable_abilities"] = "Wheel"
    elif change == "empty_gates":
        slot["ability_gateable_abilities"] = []
    else:
        slot["ability_gateable_abilities"].append(slot["ability_gateable_abilities"][0])
    assert not _current_seed_slot(slot, active_ids=ids)
    with pytest.raises(ValueError, match=diagnostic):
        KirbyAmWorld.interpret_slot_data(slot)


def test_valid_starting_key_roundtrip_preserves_moonlight_checks(starting_ownership_archive):
    slot, _ = starting_ownership_archive
    world = reconstruct(slot)
    key = "Moonlight Mansion - Area Key"
    assert CollectionState(world).has(key, 1)
    received = ["Moonlight Mansion - Hub Connection"]
    keyless = CollectionState(world)
    keyless.remove(world.worlds[1].create_item(key))
    keyless.collect(world.worlds[1].create_item(received[0]), True)
    keyless.sweep_for_advancements(locations=[loc for loc in world.get_locations() if loc.address is None])
    without_key = {loc.address for loc in world.get_reachable_locations(keyless, 1) if loc.address is not None}
    assert without_key < snapshot(world, received)[0]
