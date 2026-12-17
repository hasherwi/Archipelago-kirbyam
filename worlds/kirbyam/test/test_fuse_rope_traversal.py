"""Audited cannon/rope bindings, physical acquisition, and runtime policy contracts."""

from .. import KirbyAmWorld

from copy import deepcopy
from dataclasses import replace
import random
import re
from unittest.mock import patch

import pytest
from BaseClasses import CollectionState, ItemClassification

from ..ability_randomization import build_enemy_copy_ability_policy
from ..data import data, format_entrance_label, format_region_label
from ..enemy_ability_data import ABILITY_NAME_TO_ID, ABILITY_SOURCES
from ..enemy_ability_runtime_patch import build_enemy_copy_runtime_patch_writes
from ..master_source import CENTRAL_RETURN_EVENT
from ..traversal import CAPABILITY_ABILITIES, Grant, SourcePolicy
from ..traversal_data import graph_items, room_traversal_graph, room_traversal_targets
from ..traversal_rules import graph_succeeds, static_extra_witness
from .test_mini_traversal import make_world


FUSE_BINDINGS = {
    'fuse_126': ('REGION_RAINBOW_ROUTE/ROOM_1_32', 'REGION_RAINBOW_ROUTE/ROOM_1_33_LEFT'),
    'fuse_323': ('REGION_MUSTARD_MOUNTAIN/ROOM_4_13__LOGIC__CANNON_LEFT',
                 'REGION_MUSTARD_MOUNTAIN/ROOM_4_14__LOGIC__CANNON_LEFT'),
    'fuse_827': ('REGION_OLIVE_OCEAN/ROOM_6_07', 'REGION_OLIVE_OCEAN/ROOM_6_05__LOGIC__ENTRY_FROM_6_07'),
    'fuse_502': ('REGION_RADISH_RUINS/ROOM_8_16', 'REGION_RADISH_RUINS/ROOM_8_17'),
}
ROPE_BINDINGS = {
    'rope_143_23_14': ('REGION_RAINBOW_ROUTE/ROOM_1_42', 'exit', 'REGION_RAINBOW_ROUTE/ROOM_1_42_CUT'),
    'rope_316_35_5': ('REGION_MUSTARD_MOUNTAIN/ROOM_4_10', 'location',
                      'MINOR_CHEST_MUSTARD_MOUNTAIN_4_10_OBJECT_01'),
    'rope_553_26_7': ('REGION_OLIVE_OCEAN/ROOM_6_16', 'location', 'MINOR_CHEST_OLIVE_OCEAN_6_16'),
    'rope_227_20_12': ('REGION_PEPPERMINT_PALACE/ROOM_7_06', 'location',
                       'MINOR_CHEST_PEPPERMINT_PALACE_7_06_OBJECT_03'),
    'rope_228_11_21': ('REGION_PEPPERMINT_PALACE/ROOM_7_09', 'location',
                       'MINOR_CHEST_PEPPERMINT_PALACE_7_09_OBJECT_02'),
    'rope_217_6_5': ('REGION_PEPPERMINT_PALACE/ROOM_7_20', 'exit', 'REGION_PEPPERMINT_PALACE/ROOM_7_21'),
}
CANNON_PROVIDERS = frozenset({'Fire', 'Burning', 'Bomb', 'Laser', 'UFO', 'Master', 'Hammer'})


def live_policy(weight: int, statues: bool = False,
                pool: tuple[str, ...] = ('Fire', 'Cutter', 'Laser', 'Bomb', 'Sword', 'Stone')) -> SourcePolicy:
    raw = build_enemy_copy_ability_policy(random.Random(427), 2, True, True,
                                          whitelist=pool, include_passive_enemies=True, no_ability_weight=weight)
    return SourcePolicy(raw, statues)


def test_exact_ap_bindings_and_reviewed_census() -> None:
    fuse = room_traversal_targets('fuse')
    rope = room_traversal_targets('rope')
    assert {r['id']: (r['region'], r['exit']) for r in fuse} == FUSE_BINDINGS
    assert {r['id']: (r['region'], 'exit' if r.get('exit') else 'location', r.get('exit') or r['location'])
            for r in rope} == ROPE_BINDINGS
    # More independently audited carriers may be added without changing this census.
    assert sum(len(r['graphs']) for r in rope) >= 17


def test_cannon_traversal_is_narrower_than_ignition_and_never_persistent() -> None:
    assert CAPABILITY_ABILITIES['fuse'] == CANNON_PROVIDERS | {'Crash'}
    for row in room_traversal_targets('fuse'):
        local = room_traversal_graph(row['id'], 'local')
        assert next(r for r in local.routes if r.capability == 'fuse').allowed_abilities == CANNON_PROVIDERS
        for witness in row['graphs']:
            graph = room_traversal_graph(row['id'], witness)
            for route in graph.routes:
                if route.capability == 'fuse':
                    assert route.opens is None
                    if (row['id'], witness) in {
                        ('fuse_126', 'lower_entry_crash'),
                        ('fuse_323', 'cannon_entry_crash'),
                        ('fuse_502', 'local_crash'),
                        ('fuse_827', 'upper_entry_crash'),
                    }:
                        assert route.allowed_abilities == frozenset({'Crash'})
                    else:
                        assert route.allowed_abilities and route.allowed_abilities <= CANNON_PROVIDERS


def physical_exits(region: str) -> set[str]:
    exits = set(data.regions[region].exits)
    for name in exits:
        if name.endswith('__ROOM_CHECK'):
            assert not data.regions[name].exits
    return {name for name in exits if not name.endswith('__ROOM_CHECK')}


def test_mustard_compartments_and_olive_cannon_arrival_do_not_leak() -> None:
    mustard = 'REGION_MUSTARD_MOUNTAIN/'
    assert physical_exits(mustard + 'ROOM_4_13') == {mustard + 'ROOM_4_14'}
    assert physical_exits(mustard + 'ROOM_4_13__LOGIC__CANNON_LEFT') == {
        mustard + 'ROOM_4_14__LOGIC__CANNON_LEFT',
    }
    assert physical_exits(mustard + 'ROOM_4_14__LOGIC__CANNON_LEFT') == {mustard + 'ROOM_4_BOSS'}
    olive = 'REGION_OLIVE_OCEAN/'
    assert physical_exits(olive + 'ROOM_6_05__LOGIC__ENTRY_FROM_6_07') == {olive + 'ROOM_6_06'}
    assert olive + 'ROOM_6_17' in data.regions[olive + 'ROOM_6_16'].exits
    assert not any(r.get('exit') == olive + 'ROOM_6_17' for r in room_traversal_targets('rope'))


def test_radish_normal_bypass_needs_neither_fuse_nor_equipment() -> None:
    graph = replace(room_traversal_graph('fuse_502', 'local'), placements=())
    assert any(route.capability is None for route in graph.routes)
    assert graph_succeeds(graph, SourcePolicy({'mode': 0}), frozenset(), True, retries=False)


def test_olive_chest_does_not_invent_a_behind_rope_kibble_source() -> None:
    row = next(r for r in room_traversal_targets('rope') if r['id'] == 'rope_553_26_7')
    for witness in row['graphs']:
        graph = room_traversal_graph(row['id'], witness)
        rooms = {n.key: n.room for n in graph.nodes}
        assert not any(p.source_key == 'SIR_KIBBLE' and rooms[p.node] == 553 for p in graph.placements)
        if witness == 'central_master':
            with pytest.raises(ValueError, match='Central Master'):
                graph_succeeds(replace(graph, placements=()), SourcePolicy({'mode': 0}),
                               graph_items(graph) | {'Sword Ability', 'Cutter Ability'}, True, retries=True)
            assert not graph_succeeds(
                graph, SourcePolicy({'mode': 0}),
                (graph_items(graph) | {'Sword Ability', 'Cutter Ability'}) - {CENTRAL_RETURN_EVENT},
                True, retries=True,
            )
        else:
            assert not graph_succeeds(replace(graph, placements=()), SourcePolicy({'mode': 0}),
                                      graph_items(graph) | {'Sword Ability', 'Cutter Ability'}, True, retries=True)
    sword = room_traversal_graph(row['id'], 'sword_811')
    assert [(p.identity, p.source_key, p.node) for p in sword.placements] == [
        ('0x088CC904', 'SWORD_KNIGHT', '811'),
    ]


def test_all_physical_source_identities_are_explicit_and_shared_consistently() -> None:
    identities: dict[tuple[int, int], str] = {}
    for kind in ('fuse', 'rope'):
        for row in room_traversal_targets(kind):
            for witness in row['graphs']:
                graph = room_traversal_graph(row['id'], witness)
                native = {node.key: node.room for node in graph.nodes}
                for source in graph.placements:
                    assert source.identity and re.fullmatch(r'(?:\d+:)?0x[0-9A-Fa-f]+', source.identity)
                    physical = (int(source.identity.split(':')[-1], 16), native[source.node])
                    assert identities.setdefault(physical, source.source_key) == source.source_key
                    if source.retry_evidence:
                        assert source.renewable


@pytest.mark.parametrize('ability', ['Fire', 'Bomb', 'Laser', 'UFO', 'Sword', 'Cupid', 'Cutter'])
def test_new_provider_permission_items_are_progression(ability: str) -> None:
    item = next(item for item in data.items.values() if item.label == ability + ' Ability')
    assert item.classification & ItemClassification.progression


@pytest.mark.parametrize('target', ['fuse_126', 'fuse_323', 'fuse_827'])
@pytest.mark.parametrize('weight', [0, 99, 100])
def test_ordinary_renewable_fuse_sources_need_positive_live_support(target: str, weight: int) -> None:
    graph = room_traversal_graph(target, 'local')
    assert any(p.renewable and p.retry_evidence for p in graph.placements)
    policy = live_policy(weight, pool=('Fire', 'Stone'))
    assert graph_succeeds(graph, policy, frozenset(), False, retries=True) == (weight < 100)
    if weight > 0:
        assert not graph_succeeds(graph, policy, frozenset(), False, retries=False)


@pytest.mark.parametrize('statues', [False, True])
@pytest.mark.parametrize('target,witness', [
    ('fuse_126', 'rainbow_hub194_statue'), ('fuse_827', 'olive_hub890_statue'),
    ('rope_143_23_14', 'statues_194'), ('rope_553_26_7', 'statues_191'),
    ('rope_227_20_12', 'statues_290_lower'), ('rope_228_11_21', 'statues_290'),
])
def test_statue_carriers_survive_weight100_with_positive_provider_pool(
    target: str,
    witness: str,
    statues: bool,
) -> None:
    graph = room_traversal_graph(target, witness)
    assert graph_succeeds(graph, live_policy(100, statues), graph_items(graph), False, retries=True)


@pytest.mark.parametrize('enabled', [False, True])
def test_real_area_key_option_preserves_olive_source_path(enabled: bool) -> None:
    graph = room_traversal_graph('rope_553_26_7', 'statues_191', area_keys=enabled)
    expected = {'Olive Ocean - Hub Connection'} | ({'Olive Ocean - Area Key'} if enabled else set())
    assert graph_items(graph) == expected
    policy = SourcePolicy({'mode': 0})
    assert graph_succeeds(graph, policy, frozenset(expected), False, retries=False)
    if enabled:
        assert not graph_succeeds(graph, policy, frozenset({'Olive Ocean - Hub Connection'}), False, retries=False)


@pytest.fixture(scope='module')
def vanilla_world() -> KirbyAmWorld:
    return make_world(0, True)


def test_all_four_chests_are_installed_and_require_physical_sources(vanilla_world: KirbyAmWorld) -> None:
    world = vanilla_world
    state = CollectionState(world.multiworld)
    for item in data.items.values():
        state.collect(world.create_item(item.label), prevent_sweep=True)
    chests = [row for row in room_traversal_targets('rope') if row.get('location')]
    assert len(chests) == 4
    with patch.object(state, 'can_reach_region', return_value=True), \
            patch.object(SourcePolicy, 'grant', return_value=Grant(frozenset())):
        for row in chests:
            target = world.multiworld.get_location(data.locations[row['location']].label, 1)
            assert not target.access_rule(state), row['id']


@pytest.mark.parametrize("gating", [0, 1], ids=["native-profile", "locked-permission-control"])
def test_mustard_410_fixed_wheelie_smash_is_an_independent_local_source(monkeypatch, tmp_path, gating) -> None:
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, goal="defeat_any_area_boss",
                   area_keys=0, ability_gating=gating, ability_randomization_mode=1,
                   ability_randomization_no_ability_weight=0, ability_randomization_statues=0,
                   ability_randomization_passive_enemies=0, ability_randomization_minibosses=1,
                   room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 371, [options])
    tracker = _rebuild_filled_archive(decoded, original)

    graph = room_traversal_graph("rope_316_35_5", "local", False)
    wheelie, = (source for source in graph.placements if source.identity == "0x088C4774")
    assert wheelie.source_key == "WHEELIE" and not wheelie.renewable
    row, = (row for row in room_traversal_targets("rope") if row["id"] == "rope_316_35_5")
    assert [(name, source.identity) for name in row["graphs"]
            for source in room_traversal_graph(row["id"], name).placements
            if source.source_key == "WHEELIE"] == [("local", "0x088C4774")]
    assert {node.room for node in graph.nodes} == {316}
    (rope,) = graph.routes
    assert rope.capability == "rope" and rope.opens == "rope_316_35_5"
    isolated = replace(graph, placements=(wheelie,))
    permission = "Smash Ability"

    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        state, checks, goal = _swept_state(multiworld)
        assert checks == frozenset(decoded["locations"][1]) and goal and 3960597 in checks
        chest = next(loc for loc in multiworld.get_locations(1) if loc.address == 3960597)
        assert chest.parent_region.name == format_region_label("REGION_MUSTARD_MOUNTAIN/ROOM_4_10")
        policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert policy.grant("WHEELIE", lambda _: True, native_room=316).guaranteed == {"Smash"}
        crossed = isolated.evaluate(policy, frozenset({permission}), bool(gating), advanced_logic=False)
        assert any(pos.node == "target" and pos.equipped == "Smash" and pos.carried_room_transitions == 0
                   for pos in crossed.positions)

        # Verify the source room and permission can be obtained without the very
        # chest this route opens. Then isolate this branch from other rope grants.
        with monkeypatch.context() as control:
            control.setattr(chest, "access_rule", lambda _: False)
            independent, seen, _ = _swept_state(multiworld)
            assert 3960597 not in seen
            assert chest.parent_region.can_reach(independent)
            if gating:
                assert independent.has(permission, 1)

        def reachable(feeder, *, unlocked=True, source_present=True):
            state = CollectionState(multiworld)
            state.stale[1] = False
            if feeder:
                state.reachable_regions[1].add(chest.parent_region)
            if unlocked:
                state.prog_items[1][permission] = 1

            original_grant = SourcePolicy.grant

            def isolated_grant(self, key, permitted, native_grants=(), *, native_room=None):
                if source_present and key == "WHEELIE":
                    return original_grant(self, key, permitted, native_grants, native_room=native_room)
                return Grant(frozenset())

            with patch.object(SourcePolicy, "grant", isolated_grant):
                return chest.can_reach(state)

        assert reachable(True)
        assert not reachable(False)
        assert reachable(True, unlocked=False) is not bool(gating)
        assert not reachable(True, source_present=False)


def test_static_policy_uses_rom_assignments_without_forcing_sources() -> None:
    raw = build_enemy_copy_ability_policy(random.Random(73), 1, True, True,
                                          whitelist=('Stone',), include_passive_enemies=True)
    before = deepcopy(raw)
    policy = SourcePolicy(raw, True)
    writes = build_enemy_copy_runtime_patch_writes(raw, True)
    hot_head = next(source for source in ABILITY_SOURCES if source.key == 'HOT_HEAD')
    assert writes[hot_head.addresses[0]] == ABILITY_NAME_TO_ID['Stone']
    assert policy.grant('HOT_HEAD', lambda _: True).guaranteed == {'Stone'}
    assert not static_extra_witness(policy)
    assert raw == before


@pytest.mark.parametrize('gating', [False, True])
@pytest.mark.parametrize('statues', [False, True])
def test_real_world_live_options_and_local_permission(gating: bool, statues: bool) -> None:
    world = make_world(2, gating, ability_randomization_statues=statues,
                       ability_randomization_no_ability_weight=100)
    assert bool(world.options.ability_randomization_statues.value) is statues
    assert world._ability_gating_enabled() is gating
    policy = SourcePolicy(world._enemy_copy_ability_policy, statues)
    assert policy.policy['ability_randomization_no_ability_weight'] == 100
    local = room_traversal_graph('fuse_126', 'local')
    assert not graph_succeeds(local, policy, frozenset({'Fire Ability'}), gating, retries=True)
    carrier = room_traversal_graph('fuse_126', 'rainbow_hub194_statue')
    permissions = frozenset(ability + ' Ability' for ability in ABILITY_NAME_TO_ID)
    assert graph_succeeds(carrier, policy, graph_items(carrier) | permissions, gating, retries=True)


def test_real_local_fuse_rule_needs_fire_permission_and_retains_ordinary_paths(vanilla_world: KirbyAmWorld) -> None:
    world = vanilla_world
    state = CollectionState(world.multiworld)
    source, destination = FUSE_BINDINGS['fuse_126']
    entrance = world.multiworld.get_entrance(format_entrance_label(source, destination), 1)
    with patch.object(state, 'can_reach_region', return_value=False):
        assert not entrance.access_rule(state)
        state.collect(world.create_item('Fire Ability'), prevent_sweep=True)
        assert entrance.access_rule(state)
        state.remove(world.create_item('Fire Ability'))
        assert not entrance.access_rule(state)
    for source, destination in (
        ('REGION_MUSTARD_MOUNTAIN/ROOM_4_13', 'REGION_MUSTARD_MOUNTAIN/ROOM_4_14'),
        ('REGION_OLIVE_OCEAN/ROOM_6_16', 'REGION_OLIVE_OCEAN/ROOM_6_17'),
        ('REGION_RADISH_RUINS/ROOM_8_16', 'REGION_RADISH_RUINS/ROOM_8_17'),
    ):
        assert world.multiworld.get_entrance(format_entrance_label(source, destination), 1).access_rule(state)


def test_joint_static_validation_rejects_bad_actual_assignment_without_rewriting() -> None:
    from ..logic_aware_shuffle import select_source_assignment

    raw = build_enemy_copy_ability_policy(random.Random(73), 1, True, True,
                                          whitelist=('Stone',), include_passive_enemies=True)
    before = deepcopy(raw)
    # The fixed Copy Ability Room satisfies the Wheel witness, but this
    # assignment still fails the subsequent fuse/rope witness.
    with pytest.raises(ValueError, match='Reviewed fuse/rope/block-source search budget exhausted'):
        select_source_assignment(raw, lambda: pytest.fail('One-attempt budget must not draw another assignment'),
                                 include_statues=True, max_attempts=1)
    assert raw == before


@pytest.mark.parametrize("area_keys", [False, True])
@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("target,near,far", [
    ("fuse_126", "rainbow_hub194_statue", "rainbow_hub592_burning"),
    ("fuse_827", "olive_hub890_statue", "olive_hub592_burning"),
])
def test_installed_fuse_carry_limit_uses_real_options_and_independent_source_access(mode, target, near, far, area_keys):
    from .. import traversal_rules

    # Keep statues native while exercising all three enemy grant modes. Each
    # named witness gets its own entry condition; local or alternate grants
    # must not mask the result of rejecting the long witness.
    near_graph, far_graph = (room_traversal_graph(target, name, area_keys) for name in (near, far))
    near_ability = {"fuse_126": "Laser", "fuse_827": "Bomb"}[target]
    for advanced in (False, True):
        world = make_world(mode, True, area_keys=area_keys, advanced_logic=advanced,
                           ability_randomization_statues=False)
        state = CollectionState(world.multiworld)
        source, destination = FUSE_BINDINGS[target]
        entrance = world.multiworld.get_entrance(format_entrance_label(source, destination), 1)
        for name in graph_items(near_graph) | graph_items(far_graph):
            state.collect(world.create_item(name), prevent_sweep=True)
        with patch.object(traversal_rules, "has_graph_access",
                          side_effect=lambda w, s, graph: graph is far_graph):
            assert not entrance.access_rule(state)
            state.collect(world.create_item("Burning Ability"), prevent_sweep=True)
            assert entrance.access_rule(state) is advanced
            state.remove(world.create_item("Burning Ability"))
        with patch.object(traversal_rules, "has_graph_access",
                          side_effect=lambda w, s, graph: graph is near_graph):
            assert not entrance.access_rule(state)
            state.collect(world.create_item(f"{near_ability} Ability"), prevent_sweep=True)
            assert entrance.access_rule(state)
        with patch.object(traversal_rules, "has_graph_access", return_value=False):
            assert not entrance.access_rule(state)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_exact_cabbage_peg_hammer_three_versus_stone_four(mode):
    from .test_traversal import policy

    # Configured randomization excludes this Bonkers and these fixed statues;
    # each graph still has to acquire the actual required ability before use.
    resolver = policy(mode, minibosses=False, statues=False)
    for witness, ability, crossings in (("short_bonkers_hammer", "Hammer", 3), ("carry", "Stone", 4)):
        graph = room_traversal_graph("peg_510_7_7", witness, area_keys=True)
        keys = graph_items(graph)
        owned = keys | {f"{ability} Ability"}
        action, = [route for route in graph.routes if route.target == "target"]
        assert action.capability == "peg"
        rooms = {node.key: node.room for node in graph.nodes}
        assert rooms[action.source] == rooms[action.target] == 510
        for advanced in (False, True):
            assert not graph_succeeds(graph, resolver, keys, True, retries=False, advanced=advanced)
            assert graph_succeeds(graph, resolver, owned, True, retries=False, advanced=advanced) is (
                advanced or crossings == 3
            )
        arrivals = graph.evaluate(resolver, owned, True, advanced_logic=False).positions
        assert {p.carried_room_transitions for p in arrivals
                if p.node == action.source and p.equipped == ability} == {crossings}
