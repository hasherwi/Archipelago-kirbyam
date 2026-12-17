"""Regression coverage for #1058, #1043, #1112, and Google Sheet playtest logic."""
from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest
from Fill import distribute_items_restrictive
from test.general import setup_multiworld

from .. import KirbyAmWorld, traversal_rules as rules
from ..data import data, load_json_data
from ..master_source import (
    CENTRAL_MASTER_PROFILES, CENTRAL_MASTER_SOURCE, CENTRAL_REGION, CENTRAL_RETURN_EVENT, CentralMasterProfile,
)
from ..peg_traversal import peg_witness_graphs
from ..phone_traversal import BATTERY, PHONE, phone_alternative_rule
from ..traversal import CAPABILITY_CONSUMED_ABILITIES, STANDARD_CARRY_LIMIT, compile_traversal_graph
from ..traversal_data import graph_items, is_advanced_witness, room_traversal_graph, room_traversal_targets
from .test_traversal import policy

STANDARD_CENTRAL_MASTER = (
    'bomb_402_candy_chest',
    'bomb_517_chocolate',
    'bomb_719_room13',
    'switch_310_mustard_map',
    'metal_141_left_forward',
    'metal_141_right_forward',
    'metal_141_left_reverse',
    'metal_205_to_209_top',
    'metal_216_chest',
    'metal_228_chest',
    'metal_707_to_712',
    'metal_708_forward',
    'metal_708_743_main',
    'metal_708_743_dead_end',
    'peg_204_62_4',
    'peg_411_4_3',
    'peg_401_28_30',
    'peg_513_4_7',
    'peg_527_18_13',
    'peg_527_56_16',
    'peg_605_12_24',
    'rope_143_23_14',
    'rope_227_20_12',
    'rope_228_11_21',
    'fuse_126',
    'fuse_827',
)

ADVANCED_CENTRAL_MASTER = (
    'metal_557_goal1_tomato',
    'metal_176_goal2_drink',
    'metal_537_beginning_notes',
    'metal_742_sparerib',
    'metal_742_lower_to_warp',
    'metal_229_left1up',
    'peg_510_7_7',
    'peg_149_35_18',
    'peg_221_41_12',
    'peg_816_26_3',
    'rope_217_6_5',
    'rope_316_35_5',
    'rope_553_26_7',
    'fuse_502',
    'fuse_323',
)

SHORT_CARRIER_METALS = (
    ('metal_141_left_forward', 'local_lower_hammer', 'Hammer'),
    ('metal_141_left_forward', 'local_lower_missile', 'Missile'),
    ('metal_141_left_forward', 'local_lower_ufo', 'UFO'),
    ('metal_141_right_forward', 'lower_carry_hammer', 'Hammer'),
    ('metal_141_right_forward', 'lower_carry_missile', 'Missile'),
    ('metal_141_right_forward', 'lower_carry_ufo', 'UFO'),
    ('metal_141_right_forward', 'local_snooter_throw', 'Throw'),
    ('metal_557_goal1_tomato', 'local_missile', 'Missile'),
    ('metal_557_goal1_tomato', 'local_ufo', 'UFO'),
    ('metal_557_goal1_tomato', 'short_sparky_throw', 'Throw'),
    ('metal_176_goal2_drink', 'local_missile', 'Missile'),
    ('metal_176_goal2_drink', 'local_smash', 'Smash'),
    ('metal_176_goal2_drink', 'local_ufo', 'UFO'),
    ('metal_537_beginning_notes', 'local_fixed_sparky_hammer', 'Hammer'),
    ('metal_707_to_712', 'local_doo_ufo', 'UFO'),
    ('metal_742_sparerib', 'clean_carry_hammer', 'Hammer'),
    ('metal_742_sparerib', 'clean_carry_missile', 'Missile'),
    ('metal_742_sparerib', 'clean_carry_smash', 'Smash'),
    ('metal_742_sparerib', 'clean_carry_ufo', 'UFO'),
    ('metal_742_lower_to_warp', 'clean_carry_hammer', 'Hammer'),
    ('metal_742_lower_to_warp', 'clean_carry_missile', 'Missile'),
    ('metal_742_lower_to_warp', 'clean_carry_smash', 'Smash'),
    ('metal_742_lower_to_warp', 'clean_carry_ufo', 'UFO'),
    ('metal_205_to_209_top', 'short_fixed_bonkers_missile', 'Missile'),
    ('metal_205_to_209_top', 'short_fixed_bonkers_smash', 'Smash'),
    ('metal_228_chest', 'bonkers_short_burning', 'Burning'),
    ('metal_228_chest', 'bonkers_short_missile', 'Missile'),
    ('metal_228_chest', 'bonkers_short_smash', 'Smash'),
    ('metal_228_chest', 'bonkers_short_ufo', 'UFO'),
    ('metal_229_left1up', 'bonkers_short_burning', 'Burning'),
    ('metal_229_left1up', 'bonkers_short_missile', 'Missile'),
    ('metal_229_left1up', 'bonkers_short_smash', 'Smash'),
    ('metal_229_left1up', 'bonkers_short_ufo', 'UFO'),
)

NO_STONE_METALS = (
    'metal_141_left_forward',
    'metal_141_right_forward',
    'metal_176_goal2_drink',
    'metal_216_chest',
    'metal_228_chest',
    'metal_229_left1up',
    'metal_557_goal1_tomato',
    'metal_707_to_712',
    'metal_708_743_dead_end',
    'metal_708_743_main',
    'metal_708_forward',
    'metal_742_lower_to_warp',
    'metal_742_sparerib',
)

NO_THROW_METALS = (
    'metal_141_left_forward',
    'metal_205_to_209_top',
    'metal_216_chest',
    'metal_228_chest',
    'metal_229_left1up',
    'metal_537_beginning_notes',
    'metal_707_to_712',
    'metal_708_743_dead_end',
    'metal_708_743_main',
    'metal_708_forward',
    'metal_742_lower_to_warp',
    'metal_742_sparerib',
)


def _row(category: str, target_id: str) -> dict[str, Any]:
    for cat in (category, 'block', 'switch', 'metal', 'peg', 'rope', 'fuse'):
        for row in room_traversal_targets(cat):
            if row['id'] == target_id:
                return row
    raise KeyError(target_id)


def _category_for_target(target_id: str) -> str:
    if target_id.startswith('bomb_'):
        return 'block'
    if target_id.startswith('switch_'):
        return 'switch'
    return target_id.split('_', 1)[0]


def _raw_target_dict(target_id: str) -> dict[str, Any]:
    rooms = load_json_data('regions/rooms.json')

    def walk(node: Any) -> dict[str, Any] | None:
        if isinstance(node, dict):
            for entry in node.get('traversal', {}).get('targets', []):
                if entry['id'] == target_id:
                    assert isinstance(entry, dict)
                    return entry
            for child in node.values():
                found = walk(child)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for child in node:
                found = walk(child)
                if found is not None:
                    return found
        return None

    found = walk(rooms)
    assert found is not None, target_id
    return deepcopy(found)


def _fake_goal_world(goal_reachable: bool = True, *, goal_key: str = 'GOAL_GAME_1_GOAL_1') -> tuple[Any, Any, bool]:
    location = SimpleNamespace(
        key=goal_key,
        parent_region=SimpleNamespace(name='Goal Room'),
        can_reach=lambda state: state.goal_reachable,
    )
    indirect: list[tuple[object, object]] = []
    world = SimpleNamespace(
        player=1,
        multiworld=SimpleNamespace(
            get_locations=lambda player: (location,),
            register_indirect_condition=lambda region, entrance: indirect.append((region, entrance)),
        ),
    )
    return world, location, goal_reachable


@pytest.mark.parametrize('graph_name', ['hub4_ice_entry', 'hub4_kibble_ice_entry'])
@pytest.mark.parametrize('area_keys', [False, True])
def test_switch310_ice_routes_succeed_and_require_source_and_unlock(graph_name: str, area_keys: bool) -> None:
    row = _row('switch', 'switch_310_mustard_map')
    graph = room_traversal_graph('switch_310_mustard_map', graph_name, area_keys)
    assert graph in rules.target_graphs(row, area_keys, advanced=False)

    resolver = policy(1, pool=['Ice'], statues=False)
    owned = frozenset(graph_items(graph) | {'Ice Ability'})
    unrestricted = not rules.target_uses_standard_carry_limit(row, advanced=False)
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=unrestricted)
    assert not rules.graph_succeeds(graph, resolver, owned - {'Ice Ability'}, gating=True, retries=True, advanced=False)
    assert not rules.graph_succeeds(graph, policy(1, pool=['Beam'], statues=False), owned, gating=True, retries=True)


@pytest.mark.parametrize('graph_name', ['hub4_fighter_1hp_entry', 'hub4_kibble_fighter_1hp_entry'])
def test_switch310_1hp_fighter_is_advanced_only(graph_name: str) -> None:
    row = _row('switch', 'switch_310_mustard_map')
    standard_names = {g.required_targets for g in rules.target_graphs(row, True, advanced=False)}
    graph = room_traversal_graph('switch_310_mustard_map', graph_name, True)
    assert not (graph.required_targets <= set().union(*standard_names))
    assert graph in rules.target_graphs(row, True, advanced=True)

    resolver = policy(1, pool=['Fighter'], statues=False)
    owned = frozenset(graph_items(graph) | {'Fighter Ability'})
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)
    assert not rules.graph_succeeds(
        graph, resolver, owned - {'Fighter Ability'}, gating=True, retries=True, advanced=True,
    )


@pytest.mark.parametrize('ability', ['Hammer', 'Missile', 'Magic'])
@pytest.mark.parametrize('advanced', [False, True])
def test_switch310_rejects_unverified_abilities(ability: str, advanced: bool) -> None:
    row = _row('switch', 'switch_310_mustard_map')
    resolver = policy(1, pool=[ability], statues=False)
    for graph in rules.target_graphs(row, True, advanced=advanced):
        owned = frozenset(graph_items(graph) | {f'{ability} Ability'}) - {CENTRAL_RETURN_EVENT}
        assert not rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=advanced)


def test_switch310_phone_alternative_requires_phone_and_repeatable_goal_game() -> None:
    world, _, _ = _fake_goal_world()
    rule = phone_alternative_rule(world, 'MAJOR_CHEST_MUSTARD_MOUNTAIN')
    assert rule is not None
    assert phone_alternative_rule(world, 'MINOR_CHEST_SPRAY_PAINT_07') is None
    assert phone_alternative_rule(world, 'SOUND_PLAYER_CHEST') is None

    def make_state(items: set[str], *, goal: bool) -> Any:
        return SimpleNamespace(has=lambda name, player: name in items, goal_reachable=goal)

    assert rule(make_state({PHONE}, goal=True))
    assert not rule(make_state({PHONE}, goal=False))
    assert not rule(make_state({BATTERY}, goal=True))
    assert not rule(make_state(set(), goal=True))


def test_switch310_installs_phone_alternative_as_or_without_affecting_other_checks() -> None:
    target_label = data.locations['MAJOR_CHEST_MUSTARD_MOUNTAIN'].label
    other_label = data.locations['MINOR_CHEST_SPRAY_PAINT_07'].label
    mustard_loc = SimpleNamespace(access_rule=lambda state: state.base_ok)
    other_loc = SimpleNamespace(access_rule=lambda state: state.base_ok)
    goal_loc = SimpleNamespace(
        key='GOAL_GAME_1_GOAL_1',
        parent_region=SimpleNamespace(name='Goal Room'),
        can_reach=lambda state: state.goal_reachable,
    )
    indirect: list[tuple[Any, Any]] = []
    resolver = policy(2, pool=['Hammer'], weight=100, statues=False)

    def get_location(name: str, player: int) -> Any:
        if name == target_label:
            return mustard_loc
        if name == other_label:
            return other_loc
        raise KeyError(name)

    def get_entrance(name: str, player: int) -> Any:
        return SimpleNamespace(access_rule=lambda state: True)

    world = SimpleNamespace(
        player=1,
        _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: True,
        _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=0),
                                advanced_logic=SimpleNamespace(value=0)),
        multiworld=SimpleNamespace(
            get_location=get_location,
            get_entrance=get_entrance,
            get_region=lambda name, player: SimpleNamespace(name=name),
            get_locations=lambda player: (goal_loc,),
            register_indirect_condition=lambda region, entrance: indirect.append((region, entrance)),
        ),
    )
    rules.install_extra_traversal_rules(world)
    state_phone = SimpleNamespace(
        base_ok=True,
        goal_reachable=True,
        has=lambda name, player: name == PHONE,
        can_reach_region=lambda name, player: False,
    )
    state_battery_only = SimpleNamespace(
        base_ok=True,
        goal_reachable=True,
        has=lambda name, player: name == BATTERY,
        can_reach_region=lambda name, player: False,
    )
    assert mustard_loc.access_rule(state_phone)
    assert not mustard_loc.access_rule(state_battery_only)
    assert other_loc.access_rule(state_battery_only)


@pytest.mark.parametrize('mode,weight', [(0, 0), (1, 0), (2, 0), (2, 100)])
@pytest.mark.parametrize('area_keys', [False, True])
def test_bomb517_central_master_works_across_modes_and_requires_all_items(
    mode: int, weight: int, area_keys: bool,
) -> None:
    graph = room_traversal_graph('bomb_517_chocolate', 'central_master', area_keys)
    resolver = policy(mode, pool=['Beam'] if mode else None, weight=weight, statues=False)
    owned = frozenset(graph_items(graph))
    assert CENTRAL_RETURN_EVENT in owned
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True)
    for missing in owned:
        assert not rules.graph_succeeds(graph, resolver, owned - {missing}, gating=True, retries=True)


@pytest.mark.parametrize('ability', ['Bomb', 'Hammer'])
def test_bomb517_excludes_bomb_and_hammer(ability: str) -> None:
    row = _row('block', 'bomb_517_chocolate')
    resolver = policy(1, pool=[ability], statues=False)
    for graph in rules.target_graphs(row, True, advanced=False):
        owned = frozenset(graph_items(graph) | {f'{ability} Ability'}) - {CENTRAL_RETURN_EVENT}
        assert not rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True)


@pytest.mark.parametrize('graph_name,ability', [
    ('room5_ufo_entry', 'UFO'),
    ('room5_ice_entry', 'Ice'),
    ('room5_smash_entry', 'Smash'),
])
def test_bomb719_room13_new_waddle_doo_abilities_and_hammer_exclusion(graph_name: str, ability: str) -> None:
    graph = room_traversal_graph('bomb_719_room13', graph_name, True)
    resolver = policy(1, pool=[ability], statues=False)
    owned = frozenset(graph_items(graph) | {f'{ability} Ability'})
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True)
    assert not rules.graph_succeeds(graph, resolver, owned - {f'{ability} Ability'}, gating=True, retries=True)
    assert rules.graph_succeeds(graph, resolver, owned - {f'{ability} Ability'}, gating=False, retries=True)

    hammer_resolver = policy(1, pool=['Hammer'], statues=False)
    row = _row('block', 'bomb_719_room13')
    for g in rules.target_graphs(row, True, advanced=False):
        avail = frozenset(graph_items(g) | {'Hammer Ability'}) - {CENTRAL_RETURN_EVENT}
        assert not rules.graph_succeeds(g, hammer_resolver, avail, gating=True, retries=True)


@pytest.mark.parametrize('graph_name,ability,consumes', [
    ('crash_entry', 'Crash', True),
    ('fighter_1hp_entry', 'Fighter', False),
])
def test_frozen825_crash_and_1hp_fighter_are_advanced_only(graph_name: str, ability: str, consumes: bool) -> None:
    row = _row('frozen', 'frozen_825_sound_effects')
    standard_names = {next(iter(g.required_targets)) for g in rules.target_graphs(row, True, advanced=False)}
    graph = room_traversal_graph('frozen_825_sound_effects', graph_name, True)
    assert not (graph.required_targets <= standard_names)
    assert graph in rules.target_graphs(row, True, advanced=True)

    resolver = policy(1, pool=[ability], statues=False)
    owned = frozenset(graph_items(graph) | {f'{ability} Ability'})
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)
    assert not rules.graph_succeeds(
        graph, resolver, owned - {f'{ability} Ability'}, gating=True, retries=True, advanced=True,
    )
    consumed = [
        CAPABILITY_CONSUMED_ABILITIES.get(r.capability, frozenset())
        if r.capability is not None else frozenset()
        for r in graph.routes
    ]
    if consumes:
        assert frozenset({'Crash'}) in consumed
    else:
        assert not any(consumed)


@pytest.mark.parametrize('ability', ['Sword', 'Smash', 'Master', 'Magic'])
def test_frozen825_excludes_unverified_abilities(ability: str) -> None:
    row = _row('block', 'frozen_825_sound_effects')
    resolver = policy(1, pool=[ability] if ability != 'Master' else ['Beam'], statues=False)
    for graph in rules.target_graphs(row, True, advanced=True):
        owned = frozenset(graph_items(graph) | {f'{ability} Ability', CENTRAL_RETURN_EVENT})
        assert not rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)


@pytest.mark.parametrize('target_id,graph_name,ability', SHORT_CARRIER_METALS)
def test_metal_short_carrier_and_throw_graphs(target_id: str, graph_name: str, ability: str) -> None:
    row = _row('metal', target_id)
    graph = room_traversal_graph(target_id, graph_name, True)
    assert graph in rules.target_graphs(row, True, advanced=False)
    assert graph.required_guaranteed_source is not None
    source_key, expected_ability = graph.required_guaranteed_source
    assert expected_ability == ability

    resolver = policy(1, pool=[ability], statues=False)
    owned = frozenset(graph_items(graph) | {f'{ability} Ability'})
    unrestricted = not rules.target_uses_standard_carry_limit(row, advanced=False)
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=unrestricted)
    assert not rules.graph_succeeds(
        graph, resolver, owned - {f'{ability} Ability'}, gating=True, retries=True, advanced=False,
    )
    assert not rules.graph_succeeds(graph, policy(1, pool=['Beam'], statues=False), owned, gating=True, retries=True)
    if ability == 'Throw':
        assert any(route.uses_object for route in graph.routes)
    if (target_id, graph_name) == ('metal_557_goal1_tomato', 'short_sparky_throw'):
        assert graph.access_region == 'REGION_RAINBOW_ROUTE/ROOM_1_10'


@pytest.mark.parametrize('target_id', STANDARD_CENTRAL_MASTER)
def test_central_master_standard_tier_included_when_advanced_off(target_id: str) -> None:
    category = _category_for_target(target_id)
    row = _row(category, target_id)
    graph = room_traversal_graph(target_id, 'central_master', True)
    assert graph in rules.target_graphs(row, True, advanced=False)
    if category == 'peg':
        assert graph in peg_witness_graphs(row, True, advanced=False)
    resolver = policy(2, pool=['Beam'], weight=100, statues=False)
    owned = frozenset(graph_items(graph))
    unrestricted = not rules.target_uses_standard_carry_limit(row, advanced=False)
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=unrestricted)


@pytest.mark.parametrize('target_id', ADVANCED_CENTRAL_MASTER)
def test_central_master_advanced_tier_excluded_in_standard(target_id: str) -> None:
    category = _category_for_target(target_id)
    row = _row(category, target_id)
    assert 'central_master' not in row.get('advanced_graphs', ())
    graph = room_traversal_graph(target_id, 'central_master', True)
    assert is_advanced_witness(row, 'central_master', graph)
    assert graph not in rules.target_graphs(row, True, advanced=False)
    assert graph in rules.target_graphs(row, True, advanced=True)
    if category == 'peg':
        assert graph not in peg_witness_graphs(row, True, advanced=False)
        assert graph in peg_witness_graphs(row, True, advanced=True)
    resolver = policy(2, pool=['Beam'], weight=100, statues=False)
    owned = frozenset(graph_items(graph))
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)


def test_central_master_carry_limit_matches_bfs_and_excludes_post_capability_exit() -> None:
    p205 = CENTRAL_MASTER_PROFILES['metal_205_to_209_top']
    assert p205.carry_transitions == 2
    assert not p205.exceeds_carry_limit(2)

    # 3 gameplay transitions through capability_step (290->210->205->209), followed by
    # a post-capability room exit (209->210), must remain within Standard carry limit.
    synthetic = CentralMasterProfile(
        target_id='synthetic_post_cap_exit',
        kind='metal',
        native_room=210,
        region='REGION_PEPPERMINT_PALACE/ROOM_7_07',
        exit='REGION_PEPPERMINT_PALACE/ROOM_7_CHEST',
        location=None,
        node_prefix='synthetic:',
        capability='metal_master_slash',
        ordered_compartments=(
            ('central', 801),
            ('stand', 801),
            ('hub', 290),
            ('r210', 210),
            ('r205', 205),
            ('r209_launch', 209),
            ('r209_thresh', 209),
            ('r210_after', 210),
        ),
        step_items=((),) * 7,
        step_area_key_items=((),) * 7,
        capability_step=5,
    )
    assert synthetic.carry_transitions == 3
    assert not synthetic.exceeds_carry_limit(STANDARD_CARRY_LIMIT)

    resolver = policy(2, pool=['Beam'], weight=100, statues=False)
    for target_id, profile in sorted(CENTRAL_MASTER_PROFILES.items()):
        if not profile.enforce_carry_limit:
            continue
        graph = room_traversal_graph(target_id, 'central_master', True)
        end, = graph.required_targets
        result = graph.evaluate(resolver, frozenset(graph_items(graph)), True, advanced_logic=False)
        assert (not result.reaches(end)) == profile.exceeds_carry_limit(STANDARD_CARRY_LIMIT), target_id


@pytest.mark.parametrize('target_id', NO_STONE_METALS)
def test_metal_targets_exclude_stone(target_id: str) -> None:
    row = _row('metal', target_id)
    resolver = policy(1, pool=['Stone'], statues=False)
    for graph in rules.target_graphs(row, True, advanced=True):
        owned = frozenset(graph_items(graph) | {'Stone Ability'}) - {CENTRAL_RETURN_EVENT}
        assert not rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)


@pytest.mark.parametrize('target_id', NO_THROW_METALS)
def test_non_throw_metal_targets_exclude_throw(target_id: str) -> None:
    row = _row('metal', target_id)
    resolver = policy(1, pool=['Throw'], statues=False)
    for graph in rules.target_graphs(row, True, advanced=True):
        owned = frozenset(graph_items(graph) | {'Throw Ability'}) - {CENTRAL_RETURN_EVENT}
        assert not rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)


@pytest.mark.parametrize('target_id,graph_name', [
    ('fuse_323', 'cannon_entry_crash'),
    ('fuse_502', 'local_crash'),
    ('fuse_827', 'upper_entry_crash'),
])
def test_issue1043_crash_fuse_cannons_are_advanced_only_and_consume_crash(target_id: str, graph_name: str) -> None:
    row = _row('fuse', target_id)
    assert graph_name not in row.get('advanced_graphs', ())
    graph = room_traversal_graph(target_id, graph_name, True)
    assert is_advanced_witness(row, graph_name, graph)
    assert graph not in rules.target_graphs(row, True, advanced=False)
    assert graph in rules.target_graphs(row, True, advanced=True)
    assert any(
        r.capability is not None and CAPABILITY_CONSUMED_ABILITIES.get(r.capability) == frozenset({'Crash'})
        for r in graph.routes
    )

    resolver = policy(1, pool=['Crash'], statues=False)
    owned = frozenset(graph_items(graph) | {'Crash Ability'})
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)
    assert not rules.graph_succeeds(
        graph, resolver, owned - {'Crash Ability'}, gating=True, retries=True, advanced=True,
    )


@pytest.mark.parametrize('target_id', tuple(sorted(CENTRAL_MASTER_PROFILES)))
@pytest.mark.parametrize('area_keys', [False, True])
def test_central_master_stand_security_invariants_across_all_profiles(target_id: str, area_keys: bool) -> None:
    graph = room_traversal_graph(target_id, 'central_master', area_keys)
    assert graph.access_region == CENTRAL_REGION
    assert len(graph.placements) == 1
    assert graph.placements[0].source_key == CENTRAL_MASTER_SOURCE
    assert CENTRAL_RETURN_EVENT in graph.placements[0].requirements
    owned = frozenset(graph_items(graph))
    assert CENTRAL_RETURN_EVENT in owned
    resolver = policy(2, pool=['Beam'], weight=100, statues=False)
    assert rules.graph_succeeds(graph, resolver, owned, gating=True, retries=True, advanced=True)
    for missing in owned:
        assert not rules.graph_succeeds(graph, resolver, owned - {missing}, gating=True, retries=True, advanced=True)

    raw = deepcopy(_raw_target_dict(target_id)['graphs']['central_master'])
    bad_access = deepcopy(raw)
    bad_access['access']['region'] = 'REGION_RAINBOW_ROUTE/ROOM_1_HUB_4'
    with pytest.raises(ValueError):
        compile_traversal_graph(bad_access)

    bad_cap = deepcopy(raw)
    bad_cap['routes'][-1]['capability'] = 'bomb_517_fire_breath'
    with pytest.raises(ValueError):
        compile_traversal_graph(bad_cap)


@pytest.mark.parametrize('options', [
    {'ability_randomization_mode': 0, 'advanced_logic': 0, 'area_keys': 0, 'ability_gating': 0},
    {'ability_randomization_mode': 0, 'advanced_logic': 1, 'area_keys': 1, 'ability_gating': 1},
    {'ability_randomization_mode': 1, 'advanced_logic': 0, 'area_keys': 1, 'ability_gating': 1},
    {'ability_randomization_mode': 2, 'advanced_logic': 0, 'area_keys': 1, 'ability_gating': 1},
    {'ability_randomization_mode': 2, 'advanced_logic': 1, 'area_keys': 1, 'ability_gating': 1},
])
def test_multiworld_setup_and_fill_succeeds_across_option_matrix(options: dict[str, int]) -> None:
    mw = setup_multiworld(KirbyAmWorld, seed=1058, options=options)
    distribute_items_restrictive(mw)
    assert mw.get_filled_locations(1)
