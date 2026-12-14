"""Reviewed hub statues supply physical equipment before the Chocolate carry."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ..traversal import SourcePolicy
from ..traversal_data import room_traversal_graph, room_traversal_targets
from ..traversal_rules import reviewed_renewable_witness, target_applies
from .support.source_policy import cabbage_source_is_progression
from .test_traversal import policy

TARGET = 'bomb_517_chocolate'
WITNESS = 'hub2_statues_entry'
PROVIDERS = ('Beam', 'Smash', 'Fire', 'Missile', 'Parasol', 'Spark', 'Ice', 'Sword', 'Fighter', 'UFO')


def graph():
    return room_traversal_graph(TARGET, WITNESS)


def row():
    return next(r for r in room_traversal_targets('block') if r['id'] == TARGET)


@pytest.mark.parametrize('ability', PROVIDERS)
@pytest.mark.parametrize('gating', [False, True])
def test_statue_assignment_uses_each_existing_complete_carry(ability, gating):
    p = SourcePolicy(policy(1, pool=[ability]).policy, include_statues=True)
    g = graph()
    assert g.access_region == 'REGION_CABBAGE_CAVERN/ROOM_3_HUB_2'
    assert {s.source_key for s in g.placements} == {'STATUE:353906', 'STATUE:353901'}
    assert all(s.renewable for s in g.placements)
    assert target_applies(row(), p)
    goal, = g.required_targets
    assert g.evaluate(p, frozenset({ability + ' Ability'}), gating).reaches(goal)
    if gating and ability != 'Beam':
        assert not g.evaluate(p, frozenset(), True).reaches(goal)


def test_native_statues_do_not_inherit_enemy_randomness_or_failure_weight():
    p = policy(2, pool=['Mini'], weight=100)
    g = graph()
    goal, = g.required_targets
    assert not p.grant('WADDLE_DOO', lambda _: True).abilities
    assert target_applies(row(), p)
    assert g.evaluate(p, frozenset({'Spark Ability'}), True).reaches(goal)
    assert g.evaluate(p, frozenset({'Fighter Ability'}), True).reaches(goal)
    assert not g.evaluate(p, frozenset(), True).reaches(goal)


@pytest.mark.parametrize('mutation', ['absent', 'behind_goal', 'lost'])
def test_permission_without_physical_acquisition_or_carry_does_not_suffice(mutation):
    g = graph()
    goal, = g.required_targets
    if mutation == 'absent':
        g = replace(g, placements=())
    elif mutation == 'behind_goal':
        g = replace(g, placements=tuple(replace(s, node=goal) for s in g.placements))
    else:
        g = replace(
            g, routes=tuple(replace(r, loses_equipment=True) if r.room_transition else r for r in g.routes),
        )
    assert not g.evaluate(policy(0), frozenset({'Spark Ability', 'Fighter Ability'}), True).reaches(goal)


def test_wrong_randomized_statues_do_not_manufacture_supported_equipment():
    p = SourcePolicy(policy(1, pool=['Sleep']).policy, include_statues=True)
    g = graph()
    goal, = g.required_targets
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    assert not g.evaluate(p, frozenset({'Spark Ability', 'Fighter Ability', 'Sleep Ability'}), False).reaches(goal)
    assert target_applies(row(), p)  # Central Master makes bomb_517_chocolate unconditionally applicable.
    assert not target_applies(before_gsheet_playtest_target(row()), p)


@pytest.mark.parametrize('enabled', [False, True])
def test_classification_uses_native_statues_before_region_creation(enabled):
    world = SimpleNamespace(_enemy_copy_ability_policy=policy(2, pool=['Mini'], weight=100).policy,
                            _ability_gating_enabled=lambda: True, ENABLE_MINOR_CHESTS=enabled,
                            options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=0)))
    assert cabbage_source_is_progression(world, 'Spark') is enabled
    assert cabbage_source_is_progression(world, 'Fighter') is enabled
    assert not cabbage_source_is_progression(world, 'Missile')


def test_live_statue_permission_filter_is_not_a_bounded_guarantee():
    p = policy(2, statues=True, pool=['Beam', 'Sword'])
    g = graph()
    goal, = g.required_targets
    # Runtime filters unavailable permissions, but later unlocks expand this
    # pool. Bounded logic must not rely on a temporarily singleton draw.
    assert p.grant('STATUE:353906', lambda a: a == 'Beam').guaranteed == frozenset({'Beam'})
    no_permissions = frozenset()
    beam = frozenset({'Beam Ability'})
    sword = frozenset({'Sword Ability'})
    assert not g.evaluate(p, no_permissions, True, allow_documented_retries=True).reaches(goal)
    assert not g.evaluate(p, beam, True).reaches(goal)
    assert not g.evaluate(p, sword, True).reaches(goal)
    assert not g.evaluate(p, beam | sword, True).reaches(goal)
    assert g.evaluate(p, beam, True, allow_documented_retries=True).reaches(goal)
    assert g.evaluate(p, beam | sword, True, allow_documented_retries=True).reaches(goal)


@pytest.mark.parametrize('gating', [False, True])
@pytest.mark.parametrize('ability', ['Spark', 'Fighter'])
def test_installed_statue_route_requires_independent_access(monkeypatch, gating, ability):
    from BaseClasses import CollectionState, ItemClassification
    from .. import KirbyAmWorld
    from ..data import data, format_region_label
    from .support.source_policy import set_rule_test_policy
    from .test_mini_traversal import make_world
    from .test_cabbage_parasol import CHEST, OWNER, UPSTREAM

    # Every randomized enemy has no grant; native statues remain physical sources.
    raw = policy(2, pool=['Mini'], weight=100).policy
    monkeypatch.setattr(KirbyAmWorld, 'ENABLE_MINOR_CHESTS', True)
    set_rule_test_policy(monkeypatch, lambda *args, **kwargs: raw)
    world = make_world(2, int(gating), accessibility='minimal', ability_randomization_statues=0)
    state = CollectionState(world.multiworld)
    for name in ('Spark Ability', 'Fighter Ability'):
        while state.has(name, world.player):
            state.remove(world.create_item(name))
    item = world.create_item(ability + ' Ability')
    if gating:
        assert item.classification == ItemClassification.progression
    chest = world.multiworld.get_location(data.locations[CHEST].label, world.player)
    state.can_reach_region = lambda name, player: name == format_region_label(OWNER)
    state.collect(item, prevent_sweep=True)
    assert not chest.access_rule(state)
    state.remove(item)
    state.can_reach_region = lambda name, player: name == format_region_label(UPSTREAM)
    assert chest.access_rule(state) is (not gating)
    state.collect(item, prevent_sweep=True)
    assert chest.access_rule(state)


@pytest.mark.parametrize('mode,statues,pool,reviewed', [
    (1, True, ['Sleep', 'Cook'], False),
    (2, True, ['Sleep', 'Cook'], False),
    (2, True, ['Sleep', 'Spark'], True),
    (2, False, ['Sleep', 'Spark'], False),
])
def test_chocolate_live_retry_applies_only_to_authored_physical_statue(mode, statues, pool, reviewed):
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    p = policy(mode, pool=pool, statues=statues, weight=100)
    assert reviewed_renewable_witness(before_gsheet_playtest_target(row()), p) is reviewed
    if reviewed:
        assert target_applies(before_gsheet_playtest_target(row()), p)
        assert not p.grant('STATUE:353906', lambda _: True).guaranteed
        assert not p.grant('WADDLE_DOO', lambda _: True).abilities


@pytest.mark.parametrize('area_keys', [0, 1])
@pytest.mark.parametrize('gating', [0, 1])
def test_installed_chocolate_live_retry_needs_hub_and_supported_permission(monkeypatch, area_keys, gating):
    from BaseClasses import CollectionState, ItemClassification
    from .. import KirbyAmWorld
    from .support.source_policy import set_rule_test_policy
    from .test_mini_traversal import make_world
    from .test_cabbage_parasol import CHEST, OWNER, UPSTREAM
    from ..data import data, format_region_label

    p = policy(2, pool=['Spark', 'Sleep'], statues=True, weight=100)
    set_rule_test_policy(monkeypatch, lambda: p.policy)
    monkeypatch.setattr(KirbyAmWorld, 'ENABLE_MINOR_CHESTS', True)
    world = make_world(2, gating, area_keys=area_keys, accessibility='minimal',
                       ability_randomization_statues=1)
    state = CollectionState(world.multiworld)
    chest = world.multiworld.get_location(data.locations[CHEST].label, world.player)
    spark = world.create_item('Spark Ability')
    state.can_reach_region = lambda name, player: name == format_region_label(OWNER)
    if gating:
        assert spark.classification == ItemClassification.progression
        state.collect(spark, prevent_sweep=True)
    assert not chest.access_rule(state)  # Ownership and arrival on the wrong side are not acquisition.
    if gating:
        state.remove(spark)
    state.can_reach_region = lambda name, player: name == format_region_label(UPSTREAM)
    assert chest.access_rule(state) is not bool(gating)
    if gating:
        state.collect(spark, prevent_sweep=True)
        assert chest.access_rule(state)


@pytest.mark.parametrize('gating', [0, 1])
def test_generated_chocolate_has_a_real_archive_under_mixed_live_statues(tmp_path, gating):
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    player = tmp_path / 'player.yaml'
    player.write_text(
        'name: Chocolate\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n'
        '  ability_randomization_mode: completely_random\n  ability_randomization_statues: true\n'
        '  ability_randomization_no_ability_weight: 0\n  accessibility: full\n'
        f'  ability_gating: {gating}\n', encoding='utf-8',
    )
    archive = generate_archive_from_fixture(player, tmp_path / 'out', seed=517)
    multidata = load_multidata_from_archive(archive)
    p = SourcePolicy(multidata['slot_data'][1]['enemy_copy_ability_policy'], include_statues=True)
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    assert len(p.grant('STATUE:353906', lambda _: True).abilities) > 1
    assert reviewed_renewable_witness(before_gsheet_playtest_target(row()), p)
    assert 3960511 in multidata['locations'][1]
