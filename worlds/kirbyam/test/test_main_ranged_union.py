# mypy: ignore-errors

"""Merged main/ranged behavior, without claiming new native gameplay evidence."""
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest

from Options import Accessibility
from .. import traversal_rules as rules
from ..data import format_region_label
from ..traversal import compile_traversal_graph
from ..traversal_data import graph_items, room_traversal_graph, room_traversal_targets
from .test_traversal import policy
from .support.normal110_history import before_normal110
from .support.master719_history import before_master719
from .support.green138_history import before_green138
from .support.advanced_crash_history import before_advanced_crash
from .support.historical_graphs import historical_main_raw, historical_main_source_set

TARGET = 'frozen_825_sound_effects'


@pytest.mark.parametrize('witness,grant,permission', [
    ('local', 'Ice', 'Ice'), ('ufo_entry', 'UFO', 'UFO'),
    ('central_statues', 'Fire', 'Ice'), ('peppermint290_statues', 'Fire', 'Ice'),
])
@pytest.mark.parametrize('keys', [False, True])
@pytest.mark.parametrize('gating', [False, True])
def test_one_installed_goal2_rule_ors_all_four_independent_sources(
    monkeypatch: pytest.MonkeyPatch, witness: str, grant: str, permission: str, keys: bool, gating: bool,
) -> None:
    row, = [r for r in room_traversal_targets('block') if r['id'] == TARGET]
    assert 'requires_guaranteed_source' not in row
    assert len(row['graphs']) == 8
    assert row['advanced_graphs'] == ['generated_ice', 'fire_entry', 'fighter_1hp_entry']
    monkeypatch.setattr(rules, 'extra_traversal_targets', lambda: (row,))
    resolver = policy(1, pool=[grant])
    target = SimpleNamespace(access_rule=lambda state: state.base_rule)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: gating, _area_keys_enabled=lambda: keys,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False),
                                accessibility=Accessibility(Accessibility.option_minimal)),
        multiworld=SimpleNamespace(get_location=lambda *_: target),
    )
    rules.install_extra_traversal_rules(world)
    graph = room_traversal_graph(TARGET, witness, keys)
    owned = set(graph_items(graph)) | {permission + ' Ability'}
    access_label = format_region_label(graph.access_region) if graph.access_region is not None else None
    state = SimpleNamespace(base_rule=True, has=lambda item, _: item in owned,
                            can_reach_region=lambda name, _: name == access_label)
    # Removing all other alternatives must still leave this branch sufficient.
    assert target.access_rule(state)
    owned.discard(permission + ' Ability')
    assert target.access_rule(state) is (not gating)
    owned.add(permission + ' Ability')
    if graph.access_region is not None:
        state.can_reach_region = lambda *_: False
        assert not target.access_rule(state)
    state.base_rule = False
    assert not target.access_rule(state)


@pytest.mark.parametrize('grant', ['Fire', 'Ice', 'UFO'])
def test_goal2_no_source_or_permission_fails_closed(monkeypatch: pytest.MonkeyPatch, grant: str) -> None:
    row = next(r for r in room_traversal_targets('block') if r['id'] == TARGET)
    monkeypatch.setattr(rules, 'extra_traversal_targets', lambda: (row,))
    resolver = policy(1, pool=[grant], statues=True)
    target = SimpleNamespace(access_rule=lambda state: True)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: False,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=True),
                                accessibility=Accessibility(Accessibility.option_minimal)),
        multiworld=SimpleNamespace(get_location=lambda *_: target),
    )
    rules.install_extra_traversal_rules(world)
    state = SimpleNamespace(has=lambda *_: False, can_reach_region=lambda *_: False)
    assert not target.access_rule(state)


@pytest.mark.parametrize('witness,ability', [('local', 'Ice'), ('ufo_entry', 'UFO')])
def test_finite_goal2_conditions_are_raw_singletons(witness: str, ability: str) -> None:
    row = next(r for r in room_traversal_targets('block') if r['id'] == TARGET)
    payload = deepcopy(row['graphs'][witness])
    assert payload['requires_guaranteed_source'] == {'source_key': 'MR_FROSTY', 'ability': ability}
    payload['requires_guaranteed_source'] = {'source_key': 'MR_FROSTY', 'abilities': [ability]}
    with pytest.raises(ValueError, match='source'):
        compile_traversal_graph(payload)


@pytest.mark.parametrize('count', [0, 1, 3])
def test_main_order_ice_precollection_does_not_double_collect(count: int) -> None:
    from argparse import Namespace
    from BaseClasses import CollectionState, ItemClassification, MultiWorld
    from .. import KirbyAmWorld
    multiworld = MultiWorld(1)
    multiworld.game[1] = KirbyAmWorld.game
    multiworld.player_name = {1: 'Combined Ice lifecycle'}
    multiworld.set_seed(773)
    args = Namespace()
    overrides = {'ability_randomization_mode': 0, 'ability_gating': True,
                 'start_inventory': {'Ice Ability': count}, 'accessibility': 'minimal'}
    for name, option in KirbyAmWorld.options_dataclass.type_hints.items():
        setattr(args, name, {1: option.from_any(overrides.get(name, option.default))})
    multiworld.set_options(args)
    world = multiworld.worlds[1]
    multiworld.state = CollectionState(multiworld)
    world.generate_early()
    for _ in range(count):
        item = world.create_item('Ice Ability')
        assert item.classification == ItemClassification.progression
        multiworld.push_precollected(item)
    assert multiworld.state.count('Ice Ability', 1) == count
    world.create_regions()
    world.set_rules()
    assert multiworld.state.count('Ice Ability', 1) == count
    assert len([item for item in multiworld.precollected_items[1] if item.name == 'Ice Ability']) == count


def test_all_catalog_entries_match_the_two_reviewed_parents() -> None:
    import hashlib
    import json
    from pathlib import Path
    from ..data import load_json_data

    root = Path(__file__).resolve().parents[1]
    pins = json.loads((root / 'dev-docs/main-ranged-union-catalog.json').read_text())
    catalogs: dict[str, dict[str, Any]] = {'targets': {}, 'graph_parts': {}, 'source_sets': {}}
    rooms = load_json_data('regions/rooms.json')
    assert isinstance(rooms, dict)
    for region, room in rooms.items():
        traversal = room.get('traversal', {})
        for row in traversal.get('targets', []):
            from .support.candy912_history import TARGET as CANDY_TARGET, before_candy912_targets
            from .support.radish617_history import TARGET, before_radish617_targets
            if row['id'] == CANDY_TARGET:
                assert before_candy912_targets([{'owner': region, 'target': row}]) == []
                continue
            if row['id'] == TARGET:
                assert before_radish617_targets([{'owner': region, 'target': row}]) == []
                continue
            if row['id'] in {
                'mirra_117_carrot', 'mirra_811_olive',
                'normal_534_mustard_entry', 'normal_534_room15_entry', 'normal_815_vitality',
            }:
                from .support.mirra141_history import before_mirra141_targets
                assert before_mirra141_targets([{'owner': region, 'target': {'region': region, **row}}]) == []
                continue
            assert row['id'] not in catalogs['targets']
            # These unchanged pins describe the reviewed parents before the later
            # additions. Strict projections pin each complete added graph.
            from .support.kibble310_history import before_kibble310
            from .support.stock_short_carrier_history import before_stock_short_target
            row = before_stock_short_target(row)
            if row is None:
                continue
            # Project the current Chocolate admission before Mirra's older
            # Cabbage projector can remove the same authored field.
            if row['id'] in {'frozen_825_sound_effects', 'bomb_517_chocolate'}:
                from .support.mirra141_history import before_mirra141_targets
                projected, = before_mirra141_targets([{'owner': region, 'target': row}])
                row = projected['target']
            row = before_kibble310(row)
            catalogs['targets'][row['id']] = before_normal110(
                before_master719(before_green138(before_advanced_crash({'region': region, **row}))))
        for kind in ('graph_parts', 'source_sets'):
            for key, value in traversal.get(kind, {}).items():
                if kind == 'graph_parts':
                    from .support.stock_short_carrier_history import before_stock_short_part
                    value = before_stock_short_part(key, value)
                    if value is None:
                        continue
                assert key not in catalogs[kind]
                catalogs[kind][key] = (
                    historical_main_raw(value, key, '')
                    if kind == 'graph_parts'
                    else historical_main_source_set(value, key)
                )
    for kind, entries in catalogs.items():
        actual = {key: hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                  for key, value in entries.items()}
        assert actual == pins[kind]


def test_master719_projection_is_reversible_and_current_union_remains_complete() -> None:
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    row = next(r for r in room_traversal_targets('block') if r['id'] == 'bomb_719_room13')
    original = deepcopy(row)
    conditions = {
        'room5_entry': 'Beam', 'room5_fighter_entry': 'Fighter',
        'room5_sword_entry': 'Sword', 'room5_fire_entry': 'Fire',
        'room5_ufo_entry': 'UFO', 'room5_ice_entry': 'Ice', 'room5_smash_entry': 'Smash',
    }
    assert set(row['graphs']) == {*conditions, 'central_master'}
    assert 'requires_guaranteed_source' not in row and 'requires_any_guaranteed_source' not in row
    for witness, ability in conditions.items():
        assert row['graphs'][witness]['requires_guaranteed_source'] == {
            'source_key': 'WADDLE_DOO', 'ability': ability}
    projected = before_gsheet_playtest_target(row)
    restored = before_master719(projected)  # Includes the exact full Master graph hash assertion.
    assert restored.pop('requires_guaranteed_source') == {
        'source_key': 'WADDLE_DOO', 'abilities': ['Beam', 'Fighter', 'Sword', 'Fire']}
    for witness in ('room5_entry', 'room5_fighter_entry'):
        assert 'requires_guaranteed_source' not in restored['graphs'][witness]
        restored['graphs'][witness]['requires_guaranteed_source'] = {
            'source_key': 'WADDLE_DOO', 'ability': conditions[witness]}
    restored['graphs']['central_master'] = deepcopy(row['graphs']['central_master'])
    for witness in ('room5_ufo_entry', 'room5_ice_entry', 'room5_smash_entry'):
        restored['graphs'][witness] = deepcopy(row['graphs'][witness])
    assert 'enforce_standard_carry_limit_modes' not in projected
    restored['enforce_standard_carry_limit_modes'] = deepcopy(row['enforce_standard_carry_limit_modes'])
    assert restored == row == original
    # The independent current full-catalog pin in test_normal404_evidence and
    # Master source/closure tests still cover all five installed alternatives.


def test_green138_projection_is_reversible_and_preserves_current_union() -> None:
    row = next(r for r in room_traversal_targets('block') if r['id'] == 'bomb_138_green')
    original = deepcopy(row)
    restored = before_green138(row)
    condition = restored.pop('requires_guaranteed_source')
    assert condition == {'source_key': 'SPARKY', 'ability': 'Spark'}
    assert set(restored['graphs']) == {'upper_left_entry'}
    assert 'requires_guaranteed_source' not in restored['graphs']['upper_left_entry']
    restored['graphs']['upper_left_entry']['requires_guaranteed_source'] = condition
    restored['graphs']['upper_left_normal_slide'] = deepcopy(row['graphs']['upper_left_normal_slide'])
    assert restored == row == original


def test_all_three_historical_projections_commute_and_keep_inputs() -> None:
    from itertools import permutations
    projections = (before_normal110, before_master719, before_green138)
    for row in room_traversal_targets('block'):
        original = deepcopy(row)
        expected = before_normal110(before_master719(before_green138(row)))
        for order in permutations(projections):
            projected = row
            for project in order:
                projected = project(projected)
            assert projected == expected
            assert row == original
