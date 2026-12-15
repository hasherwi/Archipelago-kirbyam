"""Exact finite Spark/Ice Chocolate alternatives; inventory is permission only."""

from dataclasses import replace

import pytest
from BaseClasses import CollectionState, ItemClassification

from .support.source_policy import set_rule_test_policy
from .support.cabbage_statues import statue_alternative_available
from .support import source_policy as permission_probe
from .. import KirbyAmWorld, traversal_rules as rules
from ..data import data, format_entrance_label, format_region_label
from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..traversal import CAPABILITY_ABILITIES, ROOM_SCOPED_CAPABILITIES, Position, SourcePolicy
from ..traversal_data import room_traversal_graph
from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
from .test_cabbage_parasol import CHEST, OWNER, TARGET, UPSTREAM, cabbage_row
from .test_mini_traversal import make_world
from .test_traversal import policy


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('gating', [False, True])
@pytest.mark.parametrize('area_keys', [False, True])
def test_exact_finite_graph(ability, gating, area_keys):
    graph = room_traversal_graph(TARGET, f'hub2_{ability.lower()}_entry', area_keys)
    resolver = policy(1, pool=[ability])
    owned = frozenset({f'{ability} Ability'})
    assert graph.access_region == UPSTREAM
    assert graph.required_guaranteed_source == ('WADDLE_DOO', ability)
    assert all(start.equipped == 'Normal' for start in graph.starts)
    assert [(n.key.rsplit(':', 1)[-1], n.room) for n in graph.nodes] == [
        ('hub2', 591), ('arrival', 517), ('source', 517), ('chest', 517)]
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable, source.retry_evidence) == (
        '0x088CA04C', 'WADDLE_DOO', False, None)
    assert [r.resets_room_instance for r in graph.routes] == [True, False, False]
    assert all(not r.items and not r.opens and not r.recover_dropped_ability for r in graph.routes)
    assert graph.routes[-1].capability == TARGET
    assert graph.routes[-1].allowed_abilities == frozenset({ability})
    assert CAPABILITY_ABILITIES[TARGET] == frozenset({'Beam', 'Spark', 'Ice', 'Smash'})
    assert ROOM_SCOPED_CAPABILITIES[TARGET] == 517
    chest, = graph.required_targets
    result = graph.evaluate(resolver, owned, gating, allow_documented_retries=True)
    assert result.reaches(chest) and not result.retry_assumptions
    assert any(p.equipped == ability and source.identity in p.consumed
               for p in result.positions if p.node == chest)
    assert graph.evaluate(resolver, frozenset(), gating).reaches(chest) is (not gating)
    assert not replace(graph, placements=()).evaluate(resolver, owned, gating).reaches(chest)
    assert not replace(graph, placements=(replace(source, node=chest),)).evaluate(
        resolver, owned, gating).reaches(chest)
    spent = replace(graph, starts=(Position(source.node, 'Normal', consumed=frozenset({source.identity})),))
    assert not spent.evaluate(resolver, owned, gating).reaches(chest)
    for other in ('Beam', 'Smash', 'Spark', 'Ice', 'Fire', 'Missile', 'Parasol'):
        if other != ability:
            assert not graph.evaluate(policy(1, pool=[other]), owned, gating).positions


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('gating', [False, True])
@pytest.mark.parametrize('mixed,weight', [(True, 0), (False, 50), (False, 100)])
def test_raw_guarantee_not_permission_filtered(ability, gating, mixed, weight):
    graph = room_traversal_graph(TARGET, f'hub2_{ability.lower()}_entry')
    pool = [ability, 'Missile'] if mixed else [ability]
    resolver = policy(2, pool=pool, weight=weight)
    assert rules.target_applies(cabbage_row(), resolver)  # Native hub statues remain independent.
    for owned in (frozenset(), frozenset({f'{ability} Ability'}),
                  frozenset({f'{ability} Ability', 'Missile Ability'})):
        assert not graph.evaluate(resolver, owned, gating, allow_documented_retries=True).positions


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('mode', [1, 2])
def test_excluded_original_source_cannot_supply_assignment(ability, mode):
    resolver = policy(mode, pool=[ability])
    resolver.writes.pop(0x3517FE, None)
    bitmap = bytearray(resolver.source_config)
    bitmap[4:8] = (int.from_bytes(bitmap[4:8], 'little') & ~(1 << 18)).to_bytes(4, 'little')
    resolver.source_config = bytes(bitmap)
    assert resolver.grant('WADDLE_DOO', lambda _: True).guaranteed == frozenset({'Beam'})
    graph = room_traversal_graph(TARGET, f'hub2_{ability.lower()}_entry')
    assert not graph.evaluate(resolver, frozenset({f'{ability} Ability'}), True).positions


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('gating', [0, 1])
@pytest.mark.parametrize('area_keys', [0, 1])
@pytest.mark.parametrize('statues', [0, 1])
@pytest.mark.parametrize('room_sanity', [0, 1])
@pytest.mark.parametrize('minor_chests', [False, True])
def test_actual_world_scope(monkeypatch, ability, gating, area_keys, statues, room_sanity, minor_chests):
    # Start with shuffled assignments, then isolate Doo so prior promotion reasons are absent.
    raw = natural_policy(ability)
    monkeypatch.setattr(KirbyAmWorld, 'ENABLE_MINOR_CHESTS', minor_chests)
    set_rule_test_policy(monkeypatch, lambda *args, **kwargs: raw)
    world = make_world(1, gating, accessibility='minimal', area_keys=area_keys,
                       ability_randomization_statues=statues, room_sanity=room_sanity)
    state = CollectionState(world.multiworld)
    item = world.create_item(f'{ability} Ability')
    assert ability in GATEABLE_ENEMY_COPY_ABILITIES
    # WADDLE_DOO -> Ice now also unlocks Carrot Room 5->13 (bomb_719_room13:room5_ice_entry),
    # so Ice remains progression with gating=1 even when minor chests are disabled.
    ice_carrot_route = ability == 'Ice'
    assert item.classification == (ItemClassification.progression if gating and (minor_chests or ice_carrot_route)
                                   else ItemClassification.useful)
    assert permission_probe.cabbage_element_is_progression(world, ability) is bool(gating and minor_chests)
    if minor_chests:
        chest = world.multiworld.get_location(data.locations[CHEST].label, 1)
        assert chest.address == 3960511 and chest.parent_region.name == format_region_label(OWNER)
        state.can_reach_region = lambda name, player: name == format_region_label(OWNER)
        assert not chest.access_rule(state)
        state.collect(item, prevent_sweep=True)
        assert not chest.access_rule(state)
        state.remove(item)
        state.can_reach_region = lambda name, player: name == format_region_label(UPSTREAM)
        assert chest.access_rule(state) is (not gating or statue_alternative_available(world, state))
        state.collect(world.create_item('Missile Ability'), prevent_sweep=True)
        assert chest.access_rule(state) is (not gating or statue_alternative_available(world, state))
        state.collect(item, prevent_sweep=True)
        assert chest.access_rule(state)
        state.remove(item)
        assert chest.access_rule(state) is (not gating or statue_alternative_available(world, state))
    else:
        with pytest.raises(KeyError):
            world.multiworld.get_location(data.locations[CHEST].label, 1)
    state.can_reach_region = lambda name, player: name == format_region_label(OWNER)
    owner = world.multiworld.get_region(format_region_label(OWNER), 1)
    assert all(exit.access_rule(state) for exit in owner.exits)
    room_checks = [loc for loc in owner.locations if loc.address != 3960511]
    assert len(room_checks) == room_sanity and all(loc.access_rule(state) for loc in room_checks)
    area = world.multiworld.get_entrance(
        format_entrance_label('REGION_RAINBOW_ROUTE/ROOM_1_13_LOWER', 'REGION_CABBAGE_CAVERN/ROOM_3_04'), 1)
    assert area.access_rule(state) is (not area_keys)
    state.collect(world.create_item('Cabbage Cavern - Area Key'), prevent_sweep=True)
    assert area.access_rule(state)


def natural_policy(ability):
    from ..enemy_ability_data import ABILITY_NAME_TO_ID
    raw = policy(1, pool=sorted(set(ABILITY_NAME_TO_ID) - {'Normal', 'Master', 'Wait'})).policy
    raw['seed'] = {'Spark': 14282527318440564224, 'Ice': 13204005821666718668}[ability]
    resolver = SourcePolicy(raw)
    assert resolver.grant('WADDLE_DOO', lambda _: True).guaranteed == frozenset({ability})
    assert resolver.grant('SPARKY', lambda _: True).guaranteed != frozenset({'Spark'})
    assert resolver.grant('MR_FROSTY', lambda _: True).guaranteed != frozenset({'Ice'})
    return raw


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('gating,minor_chests,count', [
    (1, True, 0), (1, True, 1), (1, True, 3), (0, True, 1), (1, False, 3),
])
def test_natural_full_pool_fill_and_main_start_order(tmp_path, monkeypatch, ability, gating, minor_chests, count):
    from .support.source_policy import keep_historical_room16_assignment

    keep_historical_room16_assignment(monkeypatch)
    import Main
    from .. import check_accessibility
    from .support.check_accessibility import audit_local_checks

    validated, validate = [], check_accessibility.validate_all_checks

    def capture_validation(mw, players):
        validated.append(mw)
        return validate(mw, players)

    monkeypatch.setattr(check_accessibility, 'validate_all_checks', capture_validation)

    generated, before, after = [], [], []
    main, create_regions = Main.main, KirbyAmWorld.create_regions
    name = f'{ability} Ability'

    def capture_regions(world):
        before.append(world.multiworld.state.count(name, world.player))
        create_regions(world)
        after.append(world.multiworld.state.count(name, world.player))

    def capture_main(*args, **kwargs):
        multiworld = main(*args, **kwargs)
        generated.append(multiworld)
        return multiworld

    monkeypatch.setattr(KirbyAmWorld, 'ENABLE_MINOR_CHESTS', minor_chests)
    monkeypatch.setattr(KirbyAmWorld, 'create_regions', capture_regions)
    monkeypatch.setattr(Main, 'main', capture_main)
    player = tmp_path / 'player.yaml'
    player.write_text(
        'name: CabbageElement\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n'
        '  ability_randomization_mode: 1\n  ability_randomization_no_ability_weight: 0\n'
        f'  ability_gating: {gating}\n  start_inventory:\n    {name}: {count}\n'
        f'  room_sanity: {int(not minor_chests)}\n'
        '  minimum_health: 1\n  maximum_health: 1\n  accessibility: full\n', encoding='utf-8')
    seed = {'Spark': 22, 'Ice': 149}[ability]
    if not minor_chests:
        # These exact RoomSanity fixtures have no qualified timed-exit source.
        with pytest.raises(check_accessibility.KirbyAmCheckAccessibilityError,
                           match=r"unavailable even with all inventory=\['Mustard Mountain - Room 16'\]"):
            generate_archive_from_fixture(player, tmp_path / 'out', seed=seed)
        multiworld, = validated
        audit = audit_local_checks(multiworld, 1)
        assert audit.unfilled == ()
        assert audit.inventory_unreachable == ('Mustard Mountain - Room 16',)
        assert audit.progression_unreachable == ('Mustard Mountain - Room 16',)
        assert not generated
        assert not tuple((tmp_path / 'out').glob('*.zip'))
        raw = multiworld.worlds[1]._enemy_copy_ability_policy
        assert not multiworld.worlds[1].options.advanced_logic.value
        assert not SourcePolicy(raw).grant('FOLEY', lambda _: True).guaranteed & {'Bomb', 'UFO'}
    else:
        archive = generate_archive_from_fixture(player, tmp_path / 'out', seed=seed)
        decoded = load_multidata_from_archive(archive)
        raw = decoded['slot_data'][1]['enemy_copy_ability_policy']
        multiworld, = generated
        assert not multiworld.get_unfilled_locations()
        assert multiworld.can_beat_game() and multiworld.fulfills_accessibility()
    assert len(raw['allowed_abilities']) == 25
    assert raw['seed'] == natural_policy(ability)['seed']
    assert SourcePolicy(raw).grant('WADDLE_DOO', lambda _: True).guaranteed == frozenset({ability})
    starting_count = count
    ice_carrot_route = ability == 'Ice'
    expected = starting_count if gating and (minor_chests or ice_carrot_route) else 0
    assert before == [expected] and after == [expected]
    starting = [item for item in multiworld.precollected_items[1] if item.name == name]
    assert len(starting) == starting_count
    assert all(item.classification == (ItemClassification.progression if gating and (minor_chests or ice_carrot_route)
                                       else ItemClassification.useful) for item in starting)
    state = CollectionState(multiworld)
    assert state.count(name, 1) == expected
    if minor_chests:
        chest = multiworld.get_location(data.locations[CHEST].label, 1)
        assert decoded['locations'][1][3960511]
        state.can_reach_region = lambda name, player: name == format_region_label(OWNER)
        assert not chest.access_rule(state)
        state.can_reach_region = lambda name, player: name == format_region_label(UPSTREAM)
        assert chest.access_rule(state) is (
            bool(starting_count) or not gating or statue_alternative_available(multiworld.worlds[1], state)
        )
        for item in starting:
            state.remove(item)
        assert not state.has(name, 1)
        assert chest.access_rule(state) is (not gating or statue_alternative_available(multiworld.worlds[1], state))


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('mode,gating,area_keys', [(1, 1, 0), (1, 0, 1), (2, 1, 1)])
@pytest.mark.parametrize('room_sanity', [0, 1])
def test_singleton_generated_policy_with_optional_sources_off(
    tmp_path, monkeypatch, ability, mode, gating, area_keys, room_sanity,
):
    from .support.source_policy import keep_historical_room16_assignment

    keep_historical_room16_assignment(monkeypatch)
    import Main
    from ..ability_randomization import build_enemy_copy_ability_policy
    from .. import check_accessibility
    from .support.check_accessibility import audit_local_checks

    validated, validate = [], check_accessibility.validate_all_checks

    def capture_validation(mw, players):
        validated.append(mw)
        return validate(mw, players)

    monkeypatch.setattr(check_accessibility, 'validate_all_checks', capture_validation)

    def singleton(*args, **kwargs):
        return build_enemy_copy_ability_policy(*args, **kwargs, whitelist=[ability])

    generated = []
    main = Main.main

    def capture(*args, **kwargs):
        multiworld = main(*args, **kwargs)
        generated.append(multiworld)
        return multiworld

    monkeypatch.setattr('worlds.kirbyam.build_enemy_copy_ability_policy', singleton)
    monkeypatch.setattr(Main, 'main', capture)
    player = tmp_path / 'player.yaml'
    player.write_text(
        'name: SingletonElement\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n'
        f'  ability_randomization_mode: {mode}\n  ability_gating: {gating}\n  area_keys: {area_keys}\n'
        '  ability_randomization_statues: 0\n  ability_randomization_minibosses: 0\n'
        '  ability_randomization_boss_spawns: 0\n  ability_randomization_minny: 0\n'
        '  ability_randomization_passive_enemies: 0\n  ability_randomization_no_ability_weight: 0\n'
        '  minimum_health: 1\n  maximum_health: 1\n  enemy_health_multiplier: 500\n'
        f'  room_sanity: {room_sanity}\n  accessibility: full\n', encoding='utf-8')
    seed = 22 if ability == 'Spark' else 149
    if room_sanity and ability != 'Ice':
        with pytest.raises(check_accessibility.KirbyAmCheckAccessibilityError,
                           match=r"unavailable even with all inventory=\['Mustard Mountain - Room 16'\]"):
            generate_archive_from_fixture(player, tmp_path / 'out', seed=seed)
        multiworld, = validated
        audit = audit_local_checks(multiworld, 1)
        assert audit.unfilled == ()
        assert audit.inventory_unreachable == audit.progression_unreachable == ('Mustard Mountain - Room 16',)
        assert not generated
        assert not tuple((tmp_path / 'out').glob('*.zip'))
        raw = multiworld.worlds[1]._enemy_copy_ability_policy
        assert SourcePolicy(raw).grant('FOLEY', lambda _: True).guaranteed == frozenset({ability})
    else:
        archive = generate_archive_from_fixture(player, tmp_path / 'out', seed=seed)
        raw = load_multidata_from_archive(archive)['slot_data'][1]['enemy_copy_ability_policy']
        multiworld, = generated
        assert not multiworld.get_unfilled_locations()
        assert multiworld.can_beat_game() and multiworld.fulfills_accessibility()
        audit = audit_local_checks(multiworld, 1)
        assert audit.unfilled == audit.inventory_unreachable == audit.progression_unreachable == ()
    assert list(raw['allowed_abilities']) == [ability]
    assert SourcePolicy(raw).grant('WADDLE_DOO', lambda _: True).guaranteed == frozenset({ability})
    state = CollectionState(multiworld)
    state.can_reach_region = lambda name, player: name == format_region_label(UPSTREAM)
    chest = multiworld.get_location(data.locations[CHEST].label, 1)
    assert chest.access_rule(state) is (not gating or statue_alternative_available(multiworld.worlds[1], state))
    state.collect(multiworld.worlds[1].create_item(f'{ability} Ability'), prevent_sweep=True)
    assert chest.access_rule(state)


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
def test_reconciliation_does_not_double_collect_progression(monkeypatch, ability):
    from test.general import setup_multiworld

    raw = natural_policy(ability)
    set_rule_test_policy(monkeypatch, lambda *args, **kwargs: raw)
    multiworld = setup_multiworld(KirbyAmWorld, steps=('generate_early',), seed=22, options={
        'ability_randomization_mode': 1, 'ability_gating': 1, 'accessibility': 'minimal',
    })
    world = multiworld.worlds[1]
    name = f'{ability} Ability'
    ready = world.create_item(name)
    ready.classification = ItemClassification.progression
    multiworld.push_precollected(ready)
    for _ in range(2):
        early = world.create_item(name)
        assert early.classification == ItemClassification.progression
        multiworld.push_precollected(early)
    assert multiworld.state.count(name, 1) == 3
    world.create_regions()
    assert multiworld.state.count(name, 1) == CollectionState(multiworld).count(name, 1) == 3


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('pool,weight', [(['Spark', 'Ice'], 0), (['Spark'], 50), (['Ice'], 100)])
def test_uncertain_enemy_policy_uses_native_statue_instead_of_fallback(monkeypatch, ability, pool, weight):
    raw = policy(2, pool=pool, weight=weight).policy
    set_rule_test_policy(monkeypatch, lambda *args, **kwargs: raw)
    world = make_world(2, 1, accessibility='minimal', ability_randomization_no_ability_weight=weight)
    item = world.create_item(f'{ability} Ability')
    assert item.classification == ItemClassification.progression
    assert permission_probe.cabbage_element_is_progression(world, ability) is (ability == 'Spark')
    state = CollectionState(world.multiworld)
    state.can_reach_region = lambda name, player: name == format_region_label(OWNER)
    chest = world.multiworld.get_location(data.locations[CHEST].label, 1)
    assert not chest.access_rule(state)
    state.can_reach_region = lambda name, player: name == format_region_label(UPSTREAM)
    state.collect(world.create_item('Spark Ability'), prevent_sweep=True)
    assert chest.access_rule(state)


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
def test_chocolate_and_remaining_independent_promotion_reasons(monkeypatch, ability):
    # Chocolate promotes both elements. The independent gates are Goal 2 for
    # Ice and the verified Candy 9-12 route for a guaranteed local Spark.
    raw = policy(1, pool=[ability]).policy
    set_rule_test_policy(monkeypatch, lambda *args, **kwargs: raw)
    world = make_world(1, 1, accessibility='minimal')
    assert permission_probe.cabbage_element_is_progression(world, ability)
    assert world.create_item(f'{ability} Ability').classification == ItemClassification.progression
    monkeypatch.setitem(data.locations, CHEST, data.locations[CHEST]._replace(source_rom_offset=None))
    assert not permission_probe.cabbage_element_is_progression(world, ability)
    assert permission_probe.goal2_ice_is_progression(world)
    assert permission_probe.candy912_source_is_progression(world, ability) is (ability == 'Spark')
    assert world.create_item(f'{ability} Ability').classification == ItemClassification.progression

    candy = 'MINOR_CHEST_CANDY_CONSTELLATION_9_12'
    monkeypatch.setitem(data.locations, candy, data.locations[candy]._replace(source_rom_offset=None))
    assert not permission_probe.candy912_source_is_progression(world, ability)
    expected = ItemClassification.progression if ability == 'Ice' else ItemClassification.useful
    assert world.create_item(f'{ability} Ability').classification == expected


@pytest.mark.parametrize('ability', ['Spark', 'Ice'])
@pytest.mark.parametrize('weight', [0, 50, 100])
def test_uncertain_chocolate_preserves_independent_early_ice_progression(monkeypatch, ability, weight):
    from test.general import setup_multiworld

    raw = policy(2, pool=['Spark', 'Ice'] if weight == 0 else [ability], weight=weight).policy
    set_rule_test_policy(monkeypatch, lambda *args, **kwargs: raw)
    multiworld = setup_multiworld(KirbyAmWorld, steps=('generate_early',), seed=22, options={
        'ability_randomization_mode': 2, 'ability_gating': 1, 'accessibility': 'minimal',
        'ability_randomization_no_ability_weight': weight,
    })
    world = multiworld.worlds[1]
    items = [world.create_item(f'{ability} Ability') for _ in range(3)]
    for item in items:
        multiworld.push_precollected(item)
    world.create_regions()
    assert all(item.classification == ItemClassification.progression for item in items)
    expected = 3
    assert multiworld.state.count(items[0].name, 1) == CollectionState(multiworld).count(items[0].name, 1) == expected
