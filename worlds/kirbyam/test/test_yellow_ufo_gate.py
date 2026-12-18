"""Entry-bound Yellow Paint requires two distinct finite UFO acquisitions."""

import json
import hashlib
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from BaseClasses import CollectionState, ItemClassification
from test.general import setup_multiworld

from .support.source_policy import set_rule_test_policy
from .. import KirbyAmWorld, traversal_rules as rules
from ..data import data, format_entrance_label, format_region_label
from ..traversal import Grant, SourcePolicy
from ..traversal_data import load_room_traversal, room_traversal_graph, room_traversal_targets
from .support.integration_generation import (
    capture_generated_worlds, generate_archive_from_fixture, load_multidata_from_archive,
)
from .test_mini_traversal import make_world
from .test_traversal import policy

OWNER = 'REGION_CARROT_CASTLE/ROOM_5_16'
UPSTREAM = 'REGION_CARROT_CASTLE/ROOM_5_14'
TARGET = 'bomb_733_yellow'
CHEST = 'MINOR_CHEST_SPRAY_PAINT_02'
EVIDENCE = Path(__file__).parents[1] / 'dev-docs' / 'carrot-yellow-ufo-source-runtime.json'
POLICIES = [
    (0, None, 0, False),
    (1, ['UFO'], 0, True),
    (1, ['Spark'], 0, False),
    (2, ['UFO'], 0, True),
    (2, ['UFO', 'Spark'], 0, False),
    (2, ['UFO'], 50, False),
    (2, ['UFO'], 100, False),
    (2, None, 0, False),
]


def target_row() -> dict[str, Any]:
    return next(row for row in room_traversal_targets('block') if row['id'] == TARGET)


@pytest.mark.parametrize('mode,pool,weight,ufo_works', POLICIES)
@pytest.mark.parametrize('gating', [0, 1])
@pytest.mark.parametrize('statues', [0, 1])
def test_actual_world_fail_closed_source_policy(
    monkeypatch: pytest.MonkeyPatch, mode: int, pool: list[str] | None,
    weight: int, ufo_works: bool, gating: int, statues: int,
) -> None:
    resolver = policy(mode, pool=pool, weight=weight, statues=bool(statues))
    set_rule_test_policy(monkeypatch, lambda *a, **kw: resolver.policy)
    world = make_world(mode, gating, accessibility='minimal', ability_randomization_statues=statues,
                       ability_randomization_no_ability_weight=weight)
    assert rules.target_applies(target_row(), SourcePolicy(world._enemy_copy_ability_policy, bool(statues)))
    target = world.multiworld.get_location(data.locations[CHEST].label, 1)
    state = CollectionState(world.multiworld)
    # Neither owner nor generic719 nor the separate734 compartment alone is
    # independent access to 720, 5-13 CUPIE, or Copy Ability Room statues.
    setattr(state, 'can_reach_region', lambda name, player: name in {
        format_region_label(OWNER), format_region_label('REGION_CARROT_CASTLE/ROOM_5_07'),
    })
    assert not target.access_rule(state)
    state.collect(world.create_item('UFO Ability'), prevent_sweep=True)
    assert not target.access_rule(state)
    setattr(state, 'can_reach_region', lambda name, player: name == format_region_label(UPSTREAM))
    assert target.access_rule(state) is ufo_works
    state.remove(world.create_item('UFO Ability'))
    assert target.access_rule(state) is (ufo_works and not gating)
    # Permanent Copy Ability Room statues are excluded from statue randomization, so
    # they supply Cupid across all modes once their route/key/permission items are owned.
    setattr(state, 'can_reach_region', lambda name, player: name == format_region_label('REGION_COPY_ABILITY_ROOM/MAIN'))
    for item in ('Copy Ability Room', 'Rainbow Route West - Hub Connection', 'Carrot Castle - Hub Connection',
                 'Carrot Castle - Area Key'):
        state.collect(world.create_item(item), prevent_sweep=True)
    assert target.access_rule(state) is (not gating)
    state.collect(world.create_item('Cupid Ability'), prevent_sweep=True)
    assert target.access_rule(state)
    # UFO was already progression. No blanket new promotion or starting grant.
    assert world.create_item('UFO Ability').classification == ItemClassification.progression
    assert not state.has('UFO Ability', 1)


@pytest.mark.parametrize('grant', [
    Grant(frozenset()), Grant(frozenset({'Normal'})), Grant(frozenset({'Unknown'})),
    Grant(frozenset({'UFO', 'Spark'}), randomized=True),
    Grant(frozenset({'UFO'}), randomized=True, can_fail=True),
])
def test_uncertain_source_grants_do_not_pass_ufo_graph(grant: Grant) -> None:
    ufo_graph = room_traversal_graph(TARGET, 'room14_entry', False)
    result = ufo_graph.evaluate(cast(Any, SimpleNamespace(grant=lambda *args: grant)), frozenset({'UFO Ability'}), True)
    assert not all(result.reaches(node) for node in ufo_graph.required_targets)


@pytest.mark.parametrize('gating', [False, True])
@pytest.mark.parametrize('area_keys', [False, True])
def test_two_finite_sources_forced_drop_and_reacquisition(gating: bool, area_keys: bool) -> None:
    graph = room_traversal_graph(TARGET, 'room14_entry', area_keys)
    resolver = SourcePolicy(json.loads(EVIDENCE.read_text())['source_policy'])
    row = target_row()
    assert (row['region'], row['native_room'], row['location']) == (OWNER, 733, CHEST)
    assert 'exit' not in row and set(row['graphs']) == {
        'room14_entry', 'room14_cupid_entry', 'stock_cupid_5_13', 'copy_room_statues',
    }
    assert graph.access_region == UPSTREAM
    assert [(start.node, start.equipped) for start in graph.starts] == [(TARGET + ':far_right', 'Normal')]
    assert [(node.key.rsplit(':', 1)[-1], node.room) for node in graph.nodes] == [
        ('far_right', 720), ('upper734', 734), ('left720', 720), ('top730', 730),
        ('upper_source', 730), ('ladder_top', 730), ('lower_source', 730),
        ('lower_carry', 730), ('arrival733', 733), ('chest', 733)]
    upper, lower = graph.placements
    assert [(p.identity, p.source_key, p.renewable, p.retry_evidence) for p in graph.placements] == [
        ('0x088D4FC0', 'SPARKY', False, None), ('0x088D4F9C', 'SPARKY', False, None)]
    assert [r.required_equipment for r in graph.routes] == [
        frozenset({name}) for name in ('Normal', 'Normal', 'Normal', 'Normal', 'UFO', 'Normal', 'UFO', 'UFO', 'UFO')]
    assert [i for i, route in enumerate(graph.routes) if route.movement == "ladder"] == [5]
    assert [r.capability for r in graph.routes] == [None] * 8 + ['bomb_733_yellow_ufo_top_charge']
    assert all(r.opens is None and not r.items and not r.recover_dropped_ability for r in graph.routes)
    assert [r.resets_room_instance for r in graph.routes] == [True, True, True, False, False, False, False, True, False]
    target, = graph.required_targets
    owned = frozenset({'UFO Ability'})
    assert graph.evaluate(resolver, frozenset(), gating).reaches(target) is (not gating)
    result = graph.evaluate(resolver, owned, gating)
    assert result.reaches(target) and not result.retry_assumptions
    # No source-less shortcut, upper-only carry or lower-only direct access.
    for placements in ((), (upper,), (lower,), (upper, replace(lower, identity=upper.identity))):
        assert not replace(graph, placements=placements).evaluate(resolver, owned, gating).reaches(target)
    for source in (upper, lower):
        behind = tuple(replace(p, node=target) if p == source else p for p in graph.placements)
        assert not replace(graph, placements=behind).evaluate(resolver, owned, gating).reaches(target)
    # Lower source is reached Normal only, with upper source already consumed.
    lower_positions = [p for p in result.positions if p.node == lower.node and p.equipped == 'Normal']
    assert lower_positions and all(upper.identity in p.consumed for p in lower_positions)
    assert all(lower.identity in p.consumed for p in result.positions if p.node == TARGET + ':lower_carry')
    for unsupported in (policy(), policy(1, pool=['Spark']), policy(2, pool=['UFO', 'Spark']),
                        policy(2, pool=['UFO'], weight=50), policy(2, pool=['UFO'], weight=100)):
        evaluated = graph.evaluate(unsupported, owned | {'Spark Ability'}, gating, allow_documented_retries=True)
        assert not evaluated.reaches(target) and not evaluated.retry_assumptions


@pytest.mark.parametrize('update', [
    {'id': 'bomb_138_green'}, {'kind': 'switch'}, {'native_room': 730},
    {'region': 'REGION_CARROT_CASTLE/ROOM_5_15'}, {'location': 'MINOR_CHEST_MUSIC_NOTE_06'},
    {'requires_guaranteed_source': {'source_key': 'UNKNOWN', 'ability': 'UFO'}},
    {'requires_guaranteed_source': {'source_key': 'SPARKY', 'abilities': ['UFO']}},
    {'requires_guaranteed_source': {'source_key': 'SPARKY', 'abilities': ['UFO', 'Spark']}},
])
def test_ufo_applicability_cannot_spread_to_another_target(update: dict[str, Any]) -> None:
    row = deepcopy(target_row())
    row['requires_guaranteed_source'] = {'source_key': 'SPARKY', 'ability': 'UFO'}
    row.update(update)
    region = row.pop('region')
    with pytest.raises(ValueError, match='applicability'):
        load_room_traversal({region: {'traversal': {'version': 1, 'targets': [row]}}})


@pytest.mark.parametrize('gating', [0, 1])
@pytest.mark.parametrize('area_keys', [0, 1])
@pytest.mark.parametrize('statues', [0, 1])
@pytest.mark.parametrize('room_sanity', [0, 1])
@pytest.mark.parametrize('minor_chests', [False, True])
def test_only_optional_yellow_chest_changes(
    monkeypatch: pytest.MonkeyPatch, gating: int, area_keys: int, statues: int, room_sanity: int, minor_chests: bool,
) -> None:
    monkeypatch.setattr(KirbyAmWorld, 'ENABLE_MINOR_CHESTS', minor_chests)
    raw = json.loads(EVIDENCE.read_text())['source_policy']
    set_rule_test_policy(monkeypatch, lambda *a, **kw: raw)
    mw = setup_multiworld(KirbyAmWorld, steps=('generate_early',), seed=8, options={
        'ability_randomization_mode': 1, 'ability_gating': gating, 'area_keys': area_keys,
        'ability_randomization_statues': statues, 'room_sanity': room_sanity, 'accessibility': 'minimal',
    })
    world = mw.worlds[1]
    world.create_regions()
    world.set_rules()
    state = CollectionState(mw)
    setattr(state, 'can_reach_region', lambda name, player: name == format_region_label(UPSTREAM))
    if minor_chests:
        target = mw.get_location(data.locations[CHEST].label, 1)
        assert target.parent_region is not None
        assert (target.address, target.parent_region.name) == (3960501, format_region_label(OWNER))
        assert target.access_rule(state) is (not gating)
        state.collect(world.create_item('Spark Ability'), prevent_sweep=True)
        assert target.access_rule(state) is (not gating)
        state.collect(world.create_item('UFO Ability'), prevent_sweep=True)
        assert target.access_rule(state)
        state.remove(world.create_item('UFO Ability'))
        assert target.access_rule(state) is (not gating)
    else:
        with pytest.raises(KeyError):
            mw.get_location(data.locations[CHEST].label, 1)
    assert world.create_item('UFO Ability').classification == ItemClassification.progression
    for name in (OWNER, UPSTREAM, 'REGION_CARROT_CASTLE/ROOM_5_15'):
        assert all(exit_.access_rule(state) for exit_ in mw.get_region(format_region_label(name), 1).exits)
    checks = [loc for loc in mw.get_locations(1)
              if loc.parent_region is not None and loc.parent_region.name.startswith(format_region_label(OWNER)) and loc.address != 3960501]
    assert len(checks) == room_sanity and all(loc.access_rule(state) for loc in checks)
    # Keep exact upstream labels and logical compartment ownership. Their
    # currently permissive implementations are not newly proved native routes.
    upstream_owner = 'REGION_CARROT_CASTLE/ROOM_5_07'
    assert data.regions[upstream_owner].exit_requirements[UPSTREAM] == {'all': ['can_climb', 'can_break_block']}
    assert mw.get_entrance(format_entrance_label(upstream_owner, UPSTREAM), 1).access_rule(state)
    area = mw.get_entrance(format_entrance_label('REGION_RAINBOW_ROUTE/ROOM_1_13_LOWER', 'REGION_CABBAGE_CAVERN/ROOM_3_04'), 1)
    assert area.access_rule(state) is (not area_keys)
    state.collect(world.create_item('Cabbage Cavern - Area Key'), prevent_sweep=True)
    assert area.access_rule(state)


def test_720_cycle_cannot_supply_its_own_independent_entry() -> None:
    incoming = {name for name, region in data.regions.items() if UPSTREAM in region.exits}
    assert incoming == {'REGION_CARROT_CASTLE/ROOM_5_07', 'REGION_CARROT_CASTLE/ROOM_5_13_UPPER',
                        'REGION_CARROT_CASTLE/ROOM_5_13__LOGIC__ENTRY_FROM_5_14'}
    alias = 'REGION_CARROT_CASTLE/ROOM_5_13_UPPER'
    assert not any(alias in region.exits for region in data.regions.values())
    compartment = 'REGION_CARROT_CASTLE/ROOM_5_13__LOGIC__ENTRY_FROM_5_14'
    assert {name for name, region in data.regions.items() if compartment in region.exits} == {UPSTREAM}
    assert set(data.regions[compartment].exits) == {
        UPSTREAM, 'REGION_CARROT_CASTLE/ROOM_5_13__ROOM_CHECK'}


@pytest.mark.parametrize('gating,area_keys,statues,room_sanity', [
    (0, 0, 0, 0), (1, 0, 0, 0), (1, 1, 0, 1), (1, 1, 1, 1),
])
@pytest.mark.parametrize('mode,applies', [(1, True), (0, False)])
def test_actual_full_generation_seed8_at_one_hp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    gating: int, area_keys: int, statues: int, room_sanity: int, mode: int, applies: bool,
) -> None:
    from .support.source_policy import keep_historical_room16_assignment

    keep_historical_room16_assignment(monkeypatch)
    from .. import build_enemy_copy_ability_policy, check_accessibility  # type: ignore[attr-defined]
    from .support.check_accessibility import audit_local_checks

    validated: list[Any] = []
    validate = check_accessibility.validate_all_checks

    def capture_validation(mw: Any, players: Any) -> Any:
        validated.append(mw)
        return validate(mw, players)

    monkeypatch.setattr(check_accessibility, 'validate_all_checks', capture_validation)

    builder_calls = 0

    def counted_builder(*args: Any, **kwargs: Any) -> Any:
        nonlocal builder_calls
        builder_calls += 1
        return build_enemy_copy_ability_policy(*args, **kwargs)

    # Observe real draws without replacing policies, RNG inputs or validators.
    monkeypatch.setattr('worlds.kirbyam.build_enemy_copy_ability_policy', counted_builder)
    generated = capture_generated_worlds(monkeypatch)
    player = tmp_path / 'player.yaml'
    player.write_text(
        'name: Yellow\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n'
        f'  ability_randomization_mode: {mode}\n  ability_gating: {gating}\n  area_keys: {area_keys}\n'
        f'  ability_randomization_statues: {statues}\n  room_sanity: {room_sanity}\n'
        '  ability_randomization_no_ability_weight: 0\n  minimum_health: 1\n  maximum_health: 1\n'
        '  accessibility: full\n', encoding='utf-8')
    if mode == 1 and room_sanity:
        # Preserve seed8's reviewed Yellow source while rejecting its unrelated
        # unqualified Room16 timed exit, rather than emitting an unsafe archive.
        with pytest.raises(check_accessibility.KirbyAmCheckAccessibilityError,
                           match=r"unavailable even with all inventory=\['Mustard Mountain - Room 16'\]"):
            generate_archive_from_fixture(player, tmp_path / 'out', seed=8)
        mw, = validated
        audit = audit_local_checks(mw, 1)
        assert audit.unfilled == ()
        assert audit.inventory_unreachable == ('Mustard Mountain - Room 16',)
        assert audit.progression_unreachable == ('Mustard Mountain - Room 16',)
        assert not generated
        assert not tuple((tmp_path / 'out').glob('*.zip'))
        raw = mw.worlds[1]._enemy_copy_ability_policy
        assert not mw.worlds[1].options.advanced_logic.value
        assert not SourcePolicy(raw).grant('FOLEY', lambda _: True).guaranteed & {'Bomb', 'UFO'}
        assert any(loc.address == 3960501 for loc in mw.get_locations(1))
    else:
        archive = generate_archive_from_fixture(player, tmp_path / 'out', seed=8)
        decoded = load_multidata_from_archive(archive)
        raw = decoded['slot_data'][1]['enemy_copy_ability_policy']
        assert decoded['locations'][1][3960501]
        mw, = generated
        assert not mw.get_unfilled_locations() and mw.can_beat_game() and mw.fulfills_accessibility()
    # Enabling statues with hub-to-hub carry exemption qualifies an earlier candidate
    # (draw 87: SPARKY grants Wheel, which cannot unlock Yellow Spray Paint from UPSTREAM).
    # Keep the exact historical native UFO policy for the no-statue controls.
    expected_ability = 'Spark' if mode == 0 else ('Wheel' if statues else 'UFO')
    assert SourcePolicy(raw).grant('SPARKY', lambda _: True).guaranteed == frozenset({expected_ability})
    if (mode, gating, area_keys, statues, room_sanity) == (1, 1, 1, 1, 1):
        assert builder_calls == 87
        # The frozen digest predates removal of the invariant Minny setting.
        assert "ability_randomization_minny" not in raw
        recorded = dict(raw, ability_randomization_minny=False)
        assert hashlib.sha256(json.dumps(recorded, sort_keys=True, separators=(',', ':')).encode()).hexdigest() == (
            'cc06102721eb5424d6006f654d44e16226607edd5b509cced3e0728d84a77616'
        )
    assert rules.target_applies(target_row(), SourcePolicy(raw))
    world = mw.worlds[1]
    state = CollectionState(mw)
    setattr(state, 'can_reach_region', lambda name, player: name == format_region_label(UPSTREAM))
    target = mw.get_location(data.locations[CHEST].label, 1)
    assert target.access_rule(state) is (mode == 1 and not gating)
    if expected_ability in ('UFO', 'Cupid'):
        state.collect(world.create_item(f'{expected_ability} Ability'), prevent_sweep=True)
        assert target.access_rule(state)
    else:
        assert not target.access_rule(state)


@pytest.mark.parametrize('raw', [None, [], 'missing-policy'])
@pytest.mark.parametrize('gating', [0, 1])
def test_missing_policy_cannot_grant_yellow_chest(
    monkeypatch: pytest.MonkeyPatch, raw: Any, gating: int,
) -> None:
    world = make_world(0, gating, room_sanity=1)
    target = world.multiworld.get_location(data.locations[CHEST].label, 1)
    state = CollectionState(world.multiworld)
    setattr(state, 'can_reach_region', lambda *args: True)
    # Valid Mode 0 reaches 5-13 CUPIE when ungated, requiring Cupid Ability when gated.
    assert target.access_rule(state) is (not gating)
    owner = world.multiworld.get_region(format_region_label(OWNER), 1)
    owner_nodes: list[Any] = [*owner.exits, *owner.locations]
    other_rules = [(node, node.access_rule) for node in owner_nodes if node is not target]
    monkeypatch.setattr(world, '_enemy_copy_ability_policy', raw)
    rules.install_extra_traversal_rules(world)
    for item in ('UFO Ability', 'Cupid Ability', 'Progressive Cell Battery'):
        state.collect(world.create_item(item), prevent_sweep=True)
    assert not target.access_rule(state)
    assert all(node.access_rule is previous for node, previous in other_rules)


def test_missing_policy_with_minor_chests_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(KirbyAmWorld, 'ENABLE_MINOR_CHESTS', False)
    world = make_world(0, 0)
    monkeypatch.delattr(world, '_enemy_copy_ability_policy')
    rules.install_extra_traversal_rules(world)
    with pytest.raises(KeyError):
        world.multiworld.get_location(data.locations[CHEST].label, 1)
