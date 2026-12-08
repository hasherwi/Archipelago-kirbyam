# mypy: ignore-errors

"""Crash routes are an opt-in logical assumption, never a source-policy rewrite."""
from types import SimpleNamespace

import pytest
from Options import Accessibility

from .support import source_policy as permission_probe
from .. import traversal, traversal_rules as rules
from ..items import ABILITY_UNLOCK_ITEM_ID_BY_NAME
from ..options import AdvancedLogic
from ..traversal import CAPABILITY_ABILITIES, graph_requires_advanced_ability
from ..traversal_data import _room_catalog, is_advanced_witness, room_traversal_graph
from .test_traversal import policy

ADVANCED = {('fuse_126', 'lower_entry_crash'),
            ('fuse_323', 'cannon_entry_crash'),
            ('fuse_502', 'local_crash'),
            ('fuse_827', 'upper_entry_crash'),
            ('frozen_825_sound_effects', 'crash_entry'),
            ('switch_533_room16', 'hub4_crash_entry'),
            ('switch_310_mustard_map', 'hub4_crash_entry')}


def test_default_standard_and_missing_option():
    from ..options import KirbyAmOptions
    assert AdvancedLogic.display_name == "Advanced Logic"
    assert KirbyAmOptions.type_hints["advanced_logic"] is AdvancedLogic
    assert "traversal_logic" not in KirbyAmOptions.type_hints
    assert AdvancedLogic.default == 0
    assert not rules.advanced_traversal_enabled(SimpleNamespace(options=SimpleNamespace()))


@pytest.mark.parametrize('legacy_value', ['standard', 'advanced'])
def test_provisional_choice_values_are_not_toggle_aliases(legacy_value):
    from Options import OptionError
    with pytest.raises(OptionError):
        AdvancedLogic.from_any(legacy_value)


@pytest.mark.parametrize('visibility', ['template', 'simple_ui', 'complex_ui'])
def test_advanced_logic_is_grouped_under_make_the_game_harder(visibility):
    from Options import Visibility, get_option_groups
    from .. import KirbyAmWorld
    groups = get_option_groups(KirbyAmWorld, getattr(Visibility, visibility))
    assert [name for name, options in groups.items() if 'advanced_logic' in options] == [
        'Make the game harder']
    assert groups['Make the game harder']['advanced_logic'] is AdvancedLogic


def test_generated_yaml_keeps_advanced_off_by_default(monkeypatch, tmp_path):
    import yaml
    from Options import generate_yaml_templates
    from worlds.AutoWorld import AutoWorldRegister
    from .. import KirbyAmWorld
    monkeypatch.setattr(AutoWorldRegister, 'world_types', {KirbyAmWorld.game: KirbyAmWorld})
    generate_yaml_templates(tmp_path)
    files = list(tmp_path.glob('*.yaml'))
    assert len(files) == 1
    text = files[0].read_text(encoding='utf-8-sig')
    options = yaml.safe_load(text)[KirbyAmWorld.game]
    assert options['advanced_logic'] == {'false': 50, 'true': 0}
    assert 'traversal_logic' not in options
    harder = text.split('# Make the game harder #', 1)[1].split('# Ability Randomization #', 1)[0]
    assert 'advanced_logic:' in harder
    comments = harder.split('advanced_logic:', 1)[1].split("'false':", 1)[0]
    for technique in ('Using Crash or Magic', 'an enemy projectile',
                      'more than three room transitions', 'Missile for the Wheel Race'):
        assert technique in comments
    assert AdvancedLogic.from_any(False).value == AdvancedLogic.default == 0
    assert AdvancedLogic.from_any(True).value == 1


@pytest.mark.parametrize('area_keys', [False, True])
def test_all_crash_capable_catalog_routes_explicitly_advanced(area_keys):
    found = set()
    explicit_non_ability = {
        ('frozen_825_sound_effects', 'generated_ice'),
        ('frozen_825_sound_effects', 'fire_entry'),
        ('frozen_825_sound_effects', 'fighter_1hp_entry'),
        ('switch_310_mustard_map', 'hub4_fighter_1hp_entry'),
        ('switch_310_mustard_map', 'hub4_kibble_fighter_1hp_entry'),
    }
    for row in _room_catalog()[0]:
        for name in row['graphs']:
            graph = room_traversal_graph(row['id'], name, area_keys)
            crash_or_magic = any(
                (route.capability is not None
                 and CAPABILITY_ABILITIES[route.capability] & traversal.ADVANCED_ONLY_ABILITIES
                 and (route.allowed_abilities is None
                      or bool(route.allowed_abilities & traversal.ADVANCED_ONLY_ABILITIES)))
                or bool((route.required_equipment or frozenset()) & traversal.ADVANCED_ONLY_ABILITIES)
                for route in graph.routes)
            crash = any(
                (route.capability is not None
                 and 'Crash' in CAPABILITY_ABILITIES[route.capability]
                 and (route.allowed_abilities is None or 'Crash' in route.allowed_abilities))
                or 'Crash' in (route.required_equipment or ())
                for route in graph.routes)
            if crash:
                found.add((row['id'], name))
            if crash_or_magic:
                assert name not in row.get('advanced_graphs', ())
                assert graph_requires_advanced_ability(graph)
                assert is_advanced_witness(row, name, graph)
                assert graph not in rules.target_graphs(row, area_keys)
            if name == 'central_master':
                assert 'central_master' not in row.get('advanced_graphs', ())
            if name in row.get('advanced_graphs', ()):
                assert (row['id'], name) in explicit_non_ability
    assert found == ADVANCED


@pytest.mark.parametrize('target_id,witness', sorted(ADVANCED))
@pytest.mark.parametrize('advanced', [False, True])
def test_static_and_installed_rules_agree_without_fallback_leak(monkeypatch, target_id, witness, advanced):
    source = policy(1, pool=['Crash'])
    original = next(row for row in rules.extra_traversal_targets() if row['id'] == target_id)
    # Isolate the actual catalog Crash witness; no invented routes or source grants.
    row = dict(original, graphs={witness: original['graphs'][witness]})
    monkeypatch.setattr(rules, 'extra_traversal_targets', lambda: (row,))
    assert rules.target_applies(row, source)
    required = row.get("required_for_generation", True)
    assert rules.static_extra_witness(source, advanced=advanced) is (advanced or not required)
    target = SimpleNamespace(access_rule=lambda state: True)
    options = SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False),
                              advanced_logic=AdvancedLogic(int(advanced)),
                              accessibility=Accessibility(Accessibility.option_minimal))
    world = SimpleNamespace(
        player=1, options=options, _enemy_copy_ability_policy=source.policy,
        _ability_gating_enabled=lambda: False, _area_keys_enabled=lambda: False,
        multiworld=SimpleNamespace(
            get_location=lambda *args: target,
            get_entrance=lambda *args: target, get_region=lambda *args: object(),
            register_indirect_condition=lambda *args: None,
        ),
    )
    rules.install_extra_traversal_rules(world)
    state = SimpleNamespace(has=lambda *args: True, can_reach_region=lambda *args: True)
    assert target.access_rule(state) is advanced
    # Required targets fail early; optional Room16 stays closed and enabled
    # RoomSanity checks remain subject to final all-check validation.
    world.options.accessibility = Accessibility(Accessibility.option_full)
    if not advanced and required:
        with pytest.raises(ValueError, match='No reviewed source witness'):
            rules.install_extra_traversal_rules(world)
    else:
        rules.install_extra_traversal_rules(world)
        assert target.access_rule(state) is advanced


def test_live_random_pool_not_rewritten_into_guaranteed_fire():
    source = policy(2, pool=['Crash', 'Fire'])
    before = source.grant('HOT_HEAD', lambda _: True)
    for row in rules.extra_traversal_targets():
        rules.target_graphs(row, False, advanced=False)
    after = source.grant('HOT_HEAD', lambda _: True)
    assert after == before
    assert not after.guaranteed
    assert after.abilities == frozenset({'Crash', 'Fire'})


def test_crash_progression_requires_advanced():
    world = SimpleNamespace(options=SimpleNamespace(advanced_logic=AdvancedLogic(0)),
                            _enemy_copy_ability_policy=policy(1, pool=['Crash']).policy,
                            _ability_gating_enabled=lambda: True)
    assert not permission_probe.mustard_crash_is_progression(world)
    world.options.advanced_logic = AdvancedLogic(1)
    assert permission_probe.mustard_crash_is_progression(world)


@pytest.mark.parametrize('advanced', [False, True])
def test_assignment_resampling_uses_selected_logic(monkeypatch, advanced):
    from .. import logic_aware_shuffle, wheel_traversal
    first = dict(policy(1).policy, seed=1)
    second = dict(first, seed=2)
    monkeypatch.setattr(wheel_traversal, 'static_wheel_witness', lambda policy: True)
    monkeypatch.setattr(logic_aware_shuffle, 'assignment_has_peg_witness', lambda row, policy, **kwargs: True)
    seen = []

    def witness(policy, *, advanced=False):
        seen.append((policy.policy['seed'], advanced))
        return advanced or policy.policy['seed'] == 2
    monkeypatch.setattr(rules, 'static_extra_witness', witness)
    chosen = logic_aware_shuffle.select_source_assignment(
        first, lambda: second, False, max_attempts=2, advanced=advanced,
    )
    assert chosen is (first if advanced else second)
    assert seen == ([(1, True)] if advanced else [(1, False), (2, False)])


def test_standard_preserves_every_non_crash_witness():
    for row in rules.extra_traversal_targets():
        standard = rules.target_graphs(row, False)
        expected = [room_traversal_graph(row['id'], name) for name in row['graphs']
                    if not is_advanced_witness(row, name, room_traversal_graph(row['id'], name))]
        assert list(standard) == expected


@pytest.mark.parametrize('target_id,witness,ability', [
    ('switch_310_mustard_map', 'hub4_crash_entry', 'Crash'),
    ('switch_533_room16', 'hub4_magic_entry', 'Magic'),
    ('frozen_825_sound_effects', 'crash_entry', 'Crash'),
])
def test_decoupled_advanced_abilities_reject_even_without_carry_limit(target_id, witness, ability):
    graph = room_traversal_graph(target_id, witness, True)
    resolver = policy(1, pool=[ability], statues=False)
    owned = frozenset({f'{ability} Ability'})
    assert not graph.evaluate(resolver, owned, True, allow_documented_retries=True,
                              advanced_logic=False, enforce_carry_limit=False).reaches(
        next(iter(graph.required_targets))
    )
    assert graph.evaluate(resolver, owned, True, allow_documented_retries=True,
                          advanced_logic=True, enforce_carry_limit=True).reaches(
        next(iter(graph.required_targets))
    )


def test_crash_and_magic_permission_progression_blocked_in_standard_without_route_wrappers():
    magic_code = ABILITY_UNLOCK_ITEM_ID_BY_NAME['Magic']
    crash_code = ABILITY_UNLOCK_ITEM_ID_BY_NAME['Crash']
    room16 = SimpleNamespace(access_rule=lambda state: True)
    world = SimpleNamespace(
        player=1,
        options=SimpleNamespace(advanced_logic=AdvancedLogic(0)),
        _enemy_copy_ability_policy=policy(1, pool=['Magic']).policy,
        _ability_gating_enabled=lambda: True,
        multiworld=SimpleNamespace(get_entrance=lambda *args: room16, get_location=lambda *args: room16),
    )
    assert not rules.permission_is_progression(world, magic_code)
    world._enemy_copy_ability_policy = policy(1, pool=['Crash']).policy
    assert not rules.permission_is_progression(world, crash_code)
    world.options.advanced_logic = AdvancedLogic(1)
    assert rules.permission_is_progression(world, crash_code)
    world._enemy_copy_ability_policy = policy(1, pool=['Magic']).policy
    assert rules.permission_is_progression(world, magic_code)


@pytest.mark.parametrize('advanced', [False, True])
@pytest.mark.parametrize('mode', [0, 1, 2])
def test_real_world_option_survives_generation_and_slot_data(mode, advanced):
    from .test_mini_traversal import make_world
    world = make_world(mode, 1, advanced_logic=int(advanced))
    assert rules.advanced_traversal_enabled(world) is advanced
    assert world.fill_slot_data()['advanced_logic'] == int(advanced)


def test_invalid_advanced_graph_marker_rejected():
    from ..traversal_data import _validate_graphs
    row = {'id': 'bad', 'graphs': {'local': {}}, 'advanced_graphs': ['typo']}
    with pytest.raises(ValueError, match='Invalid advanced traversal graph list'):
        _validate_graphs(row, {}, {})


def test_historical_projection_only_removes_exact_logic_annotations():
    from copy import deepcopy
    from .support.advanced_crash_history import before_advanced_crash, MARKERS, ROOM16_POLICY_METADATA
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    for row in rules.extra_traversal_targets():
        original = deepcopy(row)
        gsheet_projected = before_gsheet_playtest_target(row)
        projected = before_advanced_crash(gsheet_projected)
        if row['id'] in MARKERS:
            projected['advanced_graphs'] = MARKERS[row['id']]
        if row['id'] == 'switch_533_room16':
            projected.update(ROOM16_POLICY_METADATA)
            projected['graphs']['hub4_ice_entry'] = deepcopy(row['graphs']['hub4_ice_entry'])
            projected['requires_guaranteed_source']['abilities'].append('Ice')
        assert projected == gsheet_projected
        assert row == original
    for marker in ([], ['unknown'], ['hub4_crash_entry', 'hub4_crash_entry']):
        with pytest.raises(AssertionError):
            before_advanced_crash({'id': 'switch_533_room16', 'advanced_graphs': marker})
    with pytest.raises(AssertionError):
        before_advanced_crash({'id': 'unreviewed', 'advanced_graphs': []})


@pytest.mark.parametrize('key,value', [
    ('required_for_generation', True), ('required_for_generation', 0),
    ('fail_closed', False), ('fail_closed', 1),
    ('optional_route_evidence', 'unreviewed'),
])
def test_historical_projection_rejects_changed_room16_policy_metadata(key, value):
    from copy import deepcopy
    from .support.advanced_crash_history import before_advanced_crash
    row = deepcopy(next(row for row in rules.extra_traversal_targets()
                        if row['id'] == 'switch_533_room16'))
    row[key] = value
    with pytest.raises(AssertionError):
        before_advanced_crash(row)


@pytest.mark.parametrize('mutation', ['graph', 'source'])
def test_historical_projection_rejects_changed_ice_extension(mutation):
    from copy import deepcopy
    from .support.advanced_crash_history import before_advanced_crash
    row = deepcopy(next(row for row in rules.extra_traversal_targets() if row['id'] == 'switch_533_room16'))
    if mutation == 'graph':
        row['graphs']['hub4_ice_entry']['starts'] = []
    else:
        row['requires_guaranteed_source']['abilities'].append('Sword')
    with pytest.raises(AssertionError):
        before_advanced_crash(row)
