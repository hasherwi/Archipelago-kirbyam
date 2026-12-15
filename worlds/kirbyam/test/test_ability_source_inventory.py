"""Physical inventory joins must not turn ownership or presence into equipment."""
from collections import Counter
from copy import deepcopy
from random import Random
import json
from pathlib import Path

import pytest

from ..ability_randomization import build_enemy_copy_ability_policy
from ..ability_source_inventory import _validate_encounter_links, resolve_inventory_source, source_inventory
from ..enemy_ability_data import ABILITY_NAME_TO_ID
from ..enemy_ability_runtime_patch import (
    _STATUE_TABLES, build_enemy_copy_runtime_patch_writes, build_statue_runtime_allowed_mask,
)
from ..options import AbilityRandomizationMode
from ..traversal_data import compile_room_graph
from .test_traversal import policy

ROOT = Path(__file__).resolve().parents[1]
ROCK = 'room:401/template:0x088C5840'


def payload(node='pre'):
    return {
        'version': 1, 'status': 'reviewed',
        'nodes': [{'id': 'pre', 'native_room': 401}, {'id': 'post', 'native_room': 401}],
        'routes': [{'from': 'pre', 'to': 'post', 'capability': 'peg', 'evidence': 'test barrier'}],
        'sources': [{'node': node, 'inventory_id': ROCK, 'id': 'rock',
                     'acquisition_evidence': 'test acquisition limited to assigned compartment'}],
        'starts': ['pre'], 'required_targets': ['post'],
    }


def test_native_census_has_explicit_rooms_and_unique_placements():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    assert [room['native_room'] for room in inventory['rooms']] == list(range(983))
    placements = source_inventory()
    references = [key for room in inventory['rooms'] for key in room['placements']]
    assert len(references) == len(set(references)) == 3476
    generated = {row['id'] for row in inventory['generated_statue_slots']}
    assert len(generated) == 2
    generated |= {row['id'] for row in inventory['spawner_outputs'] + inventory['encounter_sources']}
    assert set(references) | generated == set(placements)
    assert {key for room in inventory['rooms'] for key in room['encounter_sources']} == {
        row['id'] for row in inventory['encounter_sources']}
    assert any(not room['placements'] for room in inventory['rooms'])
    assert any(row['native_grant'] == 'Normal' and row['source_type'] == 'enemy'
               for row in placements.values())
    for row in inventory['encounter_calls'] + inventory['dynamic_grant_types']:
        assert row['logic'] == 'advanced'
    assert all(row['status'] == 'unresolved' for row in inventory['encounter_calls'])


@pytest.mark.parametrize(('field', 'value', 'error'), [
    ('parent_placement', 'room:0/template:0x08000000', 'parent/room mismatch'),
    ('native_room', 0, 'parent/room mismatch'),
    ('logic', 'standard', 'parent/room mismatch'),
    ('source_key', 'BOMBAR_MISSILE', 'grant/type mismatch'),
    ('native_grant', 'Missile', 'grant/type mismatch'),
    ('generation', {'controller_type': 0}, 'callsite mismatch'),
])
def test_native_encounter_link_drift_fails_closed(field, value, error):
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    records = dict(source_inventory())
    identity = inventory['encounter_sources'][0]['id']
    records[identity] = {**records[identity], field: value}
    with pytest.raises(ValueError, match=error):
        _validate_encounter_links(inventory, records)



def test_encounter_room_reference_cannot_be_moved_to_another_room():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    start = next(room for room in inventory['rooms'] if room['encounter_sources'])
    displaced = start['encounter_sources'].pop()
    inventory['rooms'][0]['encounter_sources'].append(displaced)
    with pytest.raises(ValueError, match='Invalid native room encounter output reference'):
        _validate_encounter_links(inventory, source_inventory())



def test_dedicated_boss_endurance_records_remain_in_census_but_not_adventure_logic():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    excluded = {950, 951, 955, 956, 957, 969}
    assert {r['native_room'] for r in inventory['rooms'] if 'world_access' in r} == excluded
    for row in source_inventory().values():
        if row['native_room'] in excluded:
            assert row['world_access']['status'] == 'outside_adventure'
            with pytest.raises(ValueError, match='outside Adventure'):
                resolve_inventory_source({'inventory_id': row['id']}, row['native_room'],
                                         advanced=True, require_inventory=True)
        else:
            assert 'world_access' not in row
    # Copy Ability Room remains an Adventure source, unlike starting room950.
    statues = [r for r in source_inventory().values()
               if r['native_room'] == 970 and r['source_type'] == 'statue']
    assert statues
    for row in statues:
        assert resolve_inventory_source({'inventory_id': row['id']}, 970,
                                        require_inventory=True)['source_key'] == row['source_key']


def test_inventory_reference_checks_room_grant_and_unknowns():
    source = payload()['sources'][0]
    assert resolve_inventory_source(source, 401)['source_key'] == 'ROCKY'
    with pytest.raises(ValueError, match='another room'):
        resolve_inventory_source(source, 402)
    with pytest.raises(ValueError, match='grant mismatch'):
        resolve_inventory_source({**source, 'source_key': 'BONKERS'}, 401)
    with pytest.raises(ValueError, match='Unknown physical'):
        resolve_inventory_source({**source, 'inventory_id': 'missing'}, 401)


@pytest.mark.parametrize('gating', [False, True])
def test_native_presence_does_not_bootstrap_own_barrier(gating):
    graph = compile_room_graph(payload('post'), {})
    assert not graph.evaluate(policy(), frozenset({'Stone Ability'}), gating).reaches('post')
    without_source = payload()
    without_source['sources'] = []
    assert not compile_room_graph(without_source, {}).evaluate(
        policy(), frozenset({'Stone Ability'}), gating).reaches('post')


def test_physical_grant_preserves_permission_and_random_failure():
    graph = compile_room_graph(payload(), {})
    assert not graph.evaluate(policy(), frozenset(), True).reaches('post')
    assert graph.evaluate(policy(), frozenset({'Stone Ability'}), True).reaches('post')
    assert graph.evaluate(policy(), frozenset(), False).reaches('post')
    assert not graph.evaluate(policy(2, pool=['Fire']), frozenset(), False).reaches('post')
    assert not graph.evaluate(policy(2, pool=['Stone'], weight=100), frozenset(), False).reaches('post')
    assert not graph.evaluate(policy(2, pool=['Stone'], weight=50), frozenset(), False).reaches('post')


def test_encounter_type_requires_advanced_graph_even_without_inventory_reference():
    graph = payload()
    graph['sources'] = [{'node': 'pre', 'source_key': 'BOMBAR_BOMB',
                         'acquisition_evidence': 'test encounter prerequisite', 'items': ['Encounter started']}]
    with pytest.raises(ValueError, match='Advanced Logic'):
        compile_room_graph(graph, {})
    compiled = compile_room_graph(graph, {}, advanced=True)
    assert compiled.placements[0].requirements == frozenset({'Encounter started'})
    assert not compiled.evaluate(policy(), frozenset(), False).reaches('post')


def test_bombar_projectiles_are_advanced_only_even_without_a_room_crossing():
    enemy = 'room:539/template:0x088C2914'
    payload_sources = {'generation_evidence': 'fixture spawn', 'lifetime_evidence': 'fixture lifetime'}
    missiles = [record for record in source_inventory().values()
                if record.get('parent_placement') == enemy and record['source_key'] == 'BOMBAR_MISSILE']
    assert len(missiles) == 2  # Separate native launch call sites.
    for missile in missiles:
        witness = {**payload_sources, 'inventory_id': missile['id']}
        with pytest.raises(ValueError, match='Advanced Logic'):
            resolve_inventory_source(witness, 539, require_inventory=True)
        assert resolve_inventory_source(witness, 539, advanced=True,
                                        require_inventory=True)['source_key'] == 'BOMBAR_MISSILE'

    # The direct swallow after defeat is a separately reviewable Standard source.
    assert resolve_inventory_source({'inventory_id': enemy}, 539,
                                    require_inventory=True)['source_key'] == 'BOMBAR'


def test_join_does_not_mutate_witness_or_invent_renewability():
    original = payload()
    snapshot = deepcopy(original)
    graph = compile_room_graph(original, {})
    assert original == snapshot
    assert not graph.placements[0].renewable
    assert graph.placements[0].identity == 'rock'


def test_same_physical_source_cannot_be_consumed_under_two_identities():
    graph = payload()
    graph['sources'].append({**graph['sources'][0], 'id': 'second-rock'})
    with pytest.raises(ValueError, match='multiple consumption identities'):
        compile_room_graph(graph, {})


def test_reviewed_legacy_identity_joins_without_changing_consumption_contract():
    source = {'id': '0x088C5840', 'source_key': 'ROCKY', 'node': 'pre',
              'acquisition_evidence': 'existing reviewed acquisition'}
    assert resolve_inventory_source(source, 401) == source
    with pytest.raises(ValueError, match='grant mismatch'):
        resolve_inventory_source({**source, 'source_key': 'BONKERS'}, 401)


def test_legacy_binding_cannot_be_evaded_by_changing_its_room():
    source = {'id': '0x088C5840', 'source_key': 'ROCKY', 'node': 'pre',
              'acquisition_evidence': 'existing reviewed acquisition'}
    with pytest.raises(ValueError, match='another room'):
        resolve_inventory_source(source, 402)


def test_normally_empty_enemy_uses_actual_live_random_runtime_eligibility():
    record = next(row for row in source_inventory().values() if row['source_key'] == 'WADDLE_DEE')
    graph = payload()
    for node in graph['nodes']:
        node['native_room'] = record['native_room']
    graph['sources'][0]['inventory_id'] = record['id']
    compiled = compile_room_graph(graph, {})
    assert not compiled.evaluate(policy(), frozenset(), False).reaches('post')
    assert compiled.evaluate(policy(2, pool=['Stone']), frozenset(), False).reaches('post')
    assert not compiled.evaluate(policy(2, pool=['Stone'], weight=100), frozenset(), False).reaches('post')


def test_absent_consumption_identity_defaults_to_physical_placement():
    graph = payload()
    graph['sources'][0]['id'] = None
    compiled = compile_room_graph(graph, {})
    assert compiled.placements[0].identity == ROCK


def test_distinct_physical_sources_cannot_alias_consumption():
    graph = payload()
    graph['sources'].append({**graph['sources'][0],
                             'inventory_id': 'room:401/template:0x088C5864'})
    with pytest.raises(ValueError, match='share one consumption identity'):
        compile_room_graph(graph, {})


def retail_statue_grants():
    return {f'STATUE:{base + i:06X}': grant
            for base, grants in _STATUE_TABLES for i, grant in enumerate(grants)}


def test_all_fixed_statue_placements_agree_with_retail_patch_slots():
    placements = source_inventory().values()
    rows = [row for row in placements if row['source_type'] == 'statue' and row['source_key'] is not None]
    vanilla = retail_statue_grants()
    assert len(rows) == 95 and len(vanilla) == 19
    assert {row['source_key'] for row in rows} == set(vanilla)
    for row in rows:
        assert row['native_grant'] == vanilla[row['source_key']], row['id']

    for room in (950, 970):
        assert Counter(row['source_key'] for row in rows if row['native_room'] == room) == dict.fromkeys(vanilla, 1)
    assert sum(row['native_room'] not in (950, 970) for row in rows) == 57
    master, = [row for row in placements if row['source_type'] == 'master_stand']
    assert master['native_room'] == 801 and master['source_key'] is None and master['native_grant'] is None


def test_native_random_statues_have_physical_slots_but_no_guaranteed_selection():
    slots = [row for row in source_inventory().values()
             if row['source_type'] == 'statue' and row['source_key'] is None]
    assert len({row['id'] for row in slots}) == len(slots) == 2
    controller, = [row for row in source_inventory().values() if row['source_type'] == 'random_statue']
    assert controller['native_room'] == 951
    vanilla = retail_statue_grants()
    for slot in slots:
        assert slot['native_room'] == 951 and slot['parent_placement'] == controller['id']
        assert slot['native_grant'] is None
        assert Counter(slot['possible_source_keys']) == dict.fromkeys(vanilla, 1)
        with pytest.raises(ValueError, match='generation_evidence'):
            resolve_inventory_source({'inventory_id': slot['id']}, 951)


@pytest.mark.parametrize('mode', [
    AbilityRandomizationMode.option_shuffled, AbilityRandomizationMode.option_completely_random,
])
def test_randomized_statue_table_and_runtime_pool_exclude_mini(mode):
    raw = build_enemy_copy_ability_policy(
        Random(20261128), mode, False, False, whitelist=('Beam', 'Mini'), no_ability_weight=100,
    )
    enabled = build_enemy_copy_runtime_patch_writes(raw, include_statues=True)
    disabled = build_enemy_copy_runtime_patch_writes(raw, include_statues=False)
    offsets = {int(key.split(':')[1], 16) for key in retail_statue_grants()}
    beam = ABILITY_NAME_TO_ID['Beam']
    assert offsets.isdisjoint(disabled)
    assert enabled == {**disabled, **dict.fromkeys(offsets, beam)}
    assert build_statue_runtime_allowed_mask(raw, include_statues=True) == 1 << beam


def test_encounter_generated_ordinary_enemy_is_still_advanced_only():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    minny = next(call for call in inventory['encounter_calls']
                 if call.get('source_key') == 'MINNY')
    assert minny['controller_type'] == 0x3D  # Boxy's generated Minny, not a static Minny.
    assert minny['logic'] == 'advanced'
    assert minny['status'] == 'unresolved'


def test_production_graph_rejects_uncatalogued_source_instead_of_inventing_presence():
    graph = payload()
    graph['sources'][0].pop('inventory_id')
    graph['sources'][0]['source_key'] = 'ROCKY'
    with pytest.raises(ValueError, match='requires a physical inventory reference'):
        compile_room_graph(graph, {}, require_inventory=True)
    assert compile_room_graph(payload(), {}, require_inventory=True).placements[0].source_key == 'ROCKY'


def test_spawner_prototypes_are_censused_without_becoming_acquisition_witnesses():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    outputs = inventory['spawner_outputs']
    parents = {row['id'] for row in inventory['placements'] if row['source_type'] == 'object_spawner'}
    assert len(outputs) == len(parents) == 37
    assert {row['parent_placement'] for row in outputs} == parents
    assert sum(row['source_type'] == 'miniboss' for row in outputs) == 6
    candidates = {key for call in inventory['encounter_calls'] for key in call['candidate_encounters']}
    assert {row['id'] for row in outputs if row['source_type'] == 'miniboss'} <= candidates
    for row in outputs:
        assert row['configured_child_capacity'] == 1
        assert not row['reclaims_destroyed_slots']
        assert row['status'] == 'unresolved'
        assert row['id'] in source_inventory()
        with pytest.raises(ValueError, match='generation_evidence|Unresolved physical ability grant'):
            resolve_inventory_source({'inventory_id': row['id']}, row['native_room'], advanced=True)


def test_spawner_counter_dependencies_remain_conditional_and_room_local():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    records = {row['id']: row for row in inventory['placements'] + inventory['spawner_outputs']}
    for output in inventory['spawner_outputs']:
        conditions = output['spawn_conditions']
        assert conditions['counter_access_certified'] is False
        contributors = [records[key] for key in conditions['candidate_counter_contributors']]
        assert contributors
        assert all(row['native_room'] == output['native_room'] for row in contributors)
        assert all(any(event['bank'] == conditions['room_counter_bank']
                       for event in row['conditional_room_counter_events']) for row in contributors)
    # Room526 outputs depend on Boxy, not mere room access or any enemy defeat.
    room526 = [row for row in inventory['spawner_outputs'] if row['native_room'] == 526]
    assert len(room526) == 4
    assert all(row['logic'] == 'advanced' for row in room526)
    for row in room526:
        with pytest.raises(ValueError, match='Advanced Logic'):
            resolve_inventory_source({'inventory_id': row['id']}, 526)
    assert all({records[key]['native_name'] for key in row['spawn_conditions']['candidate_counter_contributors']}
               == {'OBJ_BOXY'} for row in room526)
    # A generated Boss Endurance boss can feed the next counter threshold;
    # these conditional chains do not admit the room into Adventure logic.
    endurance = [row for row in inventory['spawner_outputs'] if row['native_room'] == 955]
    assert any(any(key.endswith('/spawner-output') for key in row['spawn_conditions']['candidate_counter_contributors'])
               for row in endurance)
    assert all(row['world_access']['status'] == 'outside_adventure' for row in endurance)


def test_generated_boss_phases_retain_candidate_roots_without_becoming_sources():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    for typ in (0x4C, 0x4D):
        calls = [call for call in inventory['encounter_calls'] if call['controller_type'] == typ]
        assert calls
        assert all(call['candidate_root_encounters'] and call['controller_parent_calls'] for call in calls)
        assert all(call['logic'] == 'advanced' and call['status'] == 'unresolved' for call in calls)


@pytest.mark.parametrize('kind', ['spawner_outputs', 'encounter_sources'])
def test_generated_candidates_require_explicit_generation_and_lifetime_witness(kind):
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    record = next(r for r in inventory[kind] if r['source_key'] is not None)
    source = {'inventory_id': record['id'], 'acquisition_evidence': 'fixture'}
    for field in ('generation_evidence', 'lifetime_evidence'):
        with pytest.raises(ValueError, match=field):
            resolve_inventory_source(source, record['native_room'], advanced=True)
        source[field] = 'reviewed fixture'
    resolved = resolve_inventory_source(source, record['native_room'], advanced=True)
    assert resolved['lifetime'] == record['id']
    if record['logic'] == 'advanced':
        with pytest.raises(ValueError, match='Advanced Logic'):
            resolve_inventory_source(source, record['native_room'])
    with pytest.raises(ValueError, match='lifetime mismatch'):
        resolve_inventory_source({**source, 'lifetime': 'another encounter'},
                                 record['native_room'], advanced=True)


@pytest.mark.parametrize('effect,evidence,value', [
    ('loses_equipment', 'loss_evidence', True),
    ('ends_lifetimes', 'lifetime_evidence', ['encounter']),
    ('revives_lifetimes', 'revival_evidence', ['encounter']),
    ('activates_lifetimes', 'activation_evidence', ['encounter']),
])
def test_serialized_lifetime_effect_requires_evidence(effect, evidence, value):
    graph = payload()
    graph['sources'][0]['lifetime'] = 'encounter'
    graph['routes'][0][effect] = value
    with pytest.raises(ValueError, match=evidence):
        compile_room_graph(graph, {})
    graph['routes'][0][evidence] = 'fixture witness'
    if effect == 'revives_lifetimes':
        graph['routes'][0].update(room_instance='reset', room_transition=True, reset_evidence='fixture reset')
    compiled = compile_room_graph(graph, {})
    assert getattr(compiled.routes[0], effect) == (value if isinstance(value, bool) else frozenset(value))



def test_native_non_reclaiming_spawner_cannot_supply_unlimited_random_retries():
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    for record in inventory['spawner_outputs']:
        if record['source_key'] is None:
            continue
        source = {'inventory_id': record['id'], 'generation_evidence': 'fixture activation',
                  'lifetime_evidence': 'fixture encounter', 'renewable': True,
                  'renewable_evidence': 'unsupported retry claim', 'retry_evidence': 'retry'}
        with pytest.raises(ValueError, match='Finite non-reclaiming spawner'):
            resolve_inventory_source(source, record['native_room'], advanced=True)
        source.update(renewable=False)
        source.pop('retry_evidence')
        assert not resolve_inventory_source(source, record['native_room'], advanced=True)['renewable']


def test_room_reset_cannot_override_session_or_world_spawn_bits():
    persistent = [row for row in source_inventory().values()
                  if row.get('source_key') and row.get('spawn_conditions', {}).get('state_bank') in (1, 2)]
    assert len(persistent) == 10
    assert {row['source_key'] for row in persistent} == {'COOKIN', 'JACK'}
    for row in persistent:
        source = {'inventory_id': row['id']}
        assert resolve_inventory_source(source, row['native_room'])['room_reset_respawns'] is False
        with pytest.raises(ValueError, match='room-reset contract mismatch'):
            resolve_inventory_source(dict(source, room_reset_respawns=True), row['native_room'])
    assert resolve_inventory_source({'inventory_id': ROCK}, 401).get('room_reset_respawns', True) is True


def test_compiled_cookin_retains_consumption_across_same_room_reset():
    from dataclasses import replace
    from ..traversal import Position
    record = source_inventory()['room:133/template:0x088CBAB0']
    identity = record['id']
    graph = compile_room_graph({
        'version': 1, 'status': 'reviewed',
        'nodes': [{'id': key, 'native_room': 133} for key in ('pre', 'contact', 'goal')],
        'sources': [{'id': identity, 'inventory_id': identity, 'node': 'contact',
                     'acquisition_evidence': 'isolated physical acquisition fixture'}],
        'routes': [{'from': 'pre', 'to': 'contact', 'room_transition': True,
                    'room_instance': 'reset', 'reset_evidence': 'isolated new room slot',
                    'evidence': 'isolated return'},
                   {'from': 'contact', 'to': 'goal', 'required_equipment': ['Cook'],
                    'evidence': 'isolated equipment observation'}],
        'starts': ['pre'], 'required_targets': ['goal'],
    }, {}, require_inventory=True)
    assert graph.placements[0].room_reset_respawns is False
    initial = Position('pre', consumed=frozenset({identity}))
    spent = replace(graph, starts=(initial,))
    assert not spent.evaluate(policy(), frozenset(), gating=False).reaches('goal')
    carried = replace(graph, starts=(replace(initial, equipped='Cook'),))
    assert carried.evaluate(policy(), frozenset(), gating=False).reaches('goal')


def test_inventory_explicitly_covers_ap_rooms_and_declared_subrooms():
    import sys

    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text())
    rooms = json.loads((ROOT / 'data/regions/rooms.json').read_text())
    wikirby_map = json.loads((ROOT / 'dev-docs/native-room-wikirby-map.json').read_text())
    expected = set(rooms) | {f'{parent}__LOGIC__{key}' for parent, definition in rooms.items()
                             for key in definition.get('logical_subregions', {})}
    rows = {row['region']: row for row in inventory['ap_region_inventory']}
    assert len(rows) == len(inventory['ap_region_inventory']) == len(expected) == 354
    assert set(rows) == expected
    assert sum(row['mapping_evidence'] == 'unresolved' for row in rows.values()) == 0
    assert sum(row['mapping_evidence'] == 'reconciled_room_topology_alias' for row in rows.values()) == 58
    assert sum(row['parent_region'] is not None for row in rows.values()) == 33
    aliases = {key: room['native_room'] for room in inventory['rooms'] for key in room['ap_room_keys']}
    reconciled = {key: entry['native_id'] for entry in wikirby_map['rooms'] for key in entry['ap_keys']}
    for region, row in rows.items():
        owner = row['parent_region'] if row['parent_region'] is not None else region
        expected_room = aliases[owner] if owner in aliases else reconciled[owner]
        assert row['native_rooms'] == [expected_room]
        assert row['compartment_placement_membership'].startswith('unresolved')
    for owner, room, compartments in (
        ('REGION_PEPPERMINT_PALACE/ROOM_7_10', 229, ('CENTER_WARP', 'RIGHT_SPRAY')),
        ('REGION_CANDY_CONSTELLATION/ROOM_9_13', 419, ('UPPER_WARP',)),
    ):
        native = next(native for native in inventory['rooms'] if native['native_room'] == room)
        assert native['ap_room_keys'] == [owner]
        for compartment in compartments:
            row = rows[f'{owner}__LOGIC__{compartment}']
            assert row['parent_region'] == owner and row['native_rooms'] == [room]
            assert row['mapping_evidence'] == 'declared_logical_parent_door_alias'

    # Reconciled room aliases identify the shared native room without implying placement access.
    assert rows['REGION_RAINBOW_ROUTE/ROOM_1_24']['native_rooms'] == [117]
    assert rows['REGION_RAINBOW_ROUTE/ROOM_1_24']['mapping_evidence'] == 'native_door_list_alias'
    upper_124 = rows['REGION_RAINBOW_ROUTE/ROOM_1_24_UPPER']
    assert upper_124['native_rooms'] == [117]
    assert upper_124['mapping_evidence'] == 'reconciled_room_topology_alias'
    assert upper_124['compartment_placement_membership'].startswith('unresolved')

    tools_dir = str(ROOT / 'tools')
    added = tools_dir not in sys.path
    if added:
        sys.path.insert(0, tools_dir)
    try:
        from extract_ability_source_inventory import build_ap_region_inventory
    finally:
        if added:
            sys.path.remove(tools_dir)
    assert build_ap_region_inventory(rooms, inventory['rooms']) == inventory['ap_region_inventory']
    with pytest.raises(ValueError, match='SHA-1'):
        build_ap_region_inventory(rooms, inventory['rooms'], reconciled_map={**wikirby_map, 'rom_sha1': '0' * 40})
    bad_map = json.loads(json.dumps(wikirby_map))
    bad_map['rooms'][0]['native_id'] += 1
    with pytest.raises(ValueError, match='Conflicting native room mapping'):
        build_ap_region_inventory(rooms, inventory['rooms'], reconciled_map=bad_map)


@pytest.mark.parametrize('room,object_id,source_key,vanilla', [
    (402, '0x088C5BC8', 'WADDLE_DOO', 'Beam'),
    (825, '0x088CD3A8', 'HOT_HEAD', 'Fire'),
])
def test_reextracted_legacy_binding_matches_the_exact_authored_source(room, object_id, source_key, vanilla):
    identity = f'room:{room}/template:{object_id}'
    row = source_inventory()[identity]
    assert row['source_key'] == source_key and row['native_grant'] == vanilla
    source = {'id': object_id, 'source_key': source_key}
    assert resolve_inventory_source(source, room, require_inventory=True) == resolve_inventory_source(
        dict(source, inventory_id=identity), room, require_inventory=True)


def test_dark_mind_static_phase_selection_does_not_transfer_to_descendants():
    records = list(source_inventory().values())
    selected = [r for r in records if 'native_phase_selection' in r]
    assert len(selected) == 48
    assert sum(not r['native_phase_selection']['candidate_possible_when_mode_flag4_clear'] for r in selected) == 18
    for record in selected:
        assert record['generation']['controller_type'] == 79
        phase = record['native_phase_selection']
        assert phase['parent_template_subtype2'] == {910: 0, 912: 1, 914: 2, 916: 3}[record['native_room']]
        assert phase['possible_types_when_mode_flag4_clear'] == list(range(203, 204 + phase['parent_template_subtype2']))
        assert record['logic'] == 'advanced'
        assert record['access']['status'] == 'unresolved'
        assert record['native_contract']['attack_entry_guaranteed'] is False
    assert not any('native_phase_selection' in r for r in records
                   if r.get('generation', {}).get('controller_type') == 81)


def test_parent_audit_separates_all_native_boss_actors_from_runtime_grants():
    from ..ability_source_inventory import parent_copy_audit_for_placement
    from ..enemy_ability_data import ABILITY_SOURCES, ENCOUNTER_PARENT_COPY_AUDITS, NATIVE_PARENT_COPY_AUDIT_KEYS

    adults = set(range(0x45, 0x53))
    youth = set(range(0x37, 0x40))
    assert set(NATIVE_PARENT_COPY_AUDIT_KEYS) == adults | youth
    runtime = {source.key: source for source in ABILITY_SOURCES}
    assert len(runtime) == 73  # This annotation cannot add or reorder runtime grant types.
    for typ in adults:
        key = NATIVE_PARENT_COPY_AUDIT_KEYS[typ]
        audit = ENCOUNTER_PARENT_COPY_AUDITS[key]
        assert (audit.swallow_status, audit.vanilla_copy, audit.when) == ("not_swallowable", None, None)
        assert key not in runtime
    expected = ("Normal", "Ice", "Hammer", "Throw", "Burning", "Fighter", "Magic", "Smash", "Missile")
    for typ, ability in zip(sorted(youth), expected, strict=True):
        key = NATIVE_PARENT_COPY_AUDIT_KEYS[typ]
        audit = ENCOUNTER_PARENT_COPY_AUDITS[key]
        assert (audit.swallow_status, audit.vanilla_copy, audit.when) == (
            "swallowable", ability, "ordinary" if typ == 0x37 else "after_defeat",
        )
        assert runtime[key].default_ability_name == ability
    assert NATIVE_PARENT_COPY_AUDIT_KEYS[0x47] != NATIVE_PARENT_COPY_AUDIT_KEYS[0x3E]
    assert NATIVE_PARENT_COPY_AUDIT_KEYS[0x4D] != NATIVE_PARENT_COPY_AUDIT_KEYS[0x3E]
    rows = [row for row in source_inventory().values() if parent_copy_audit_for_placement(row) is not None]
    assert sum(row["source_type"] == "boss" for row in rows) == 15
    assert sum(row["source_type"] == "miniboss" for row in rows) == 43
    assert sum("parent_placement" in row for row in rows) == 6  # Spawned miniboss bodies, not projectiles.
    assert all(row["source_key"] is None and row["native_grant"] is None
               for row in rows if row["source_type"] == "boss")


def test_unknown_and_normal_parent_audit_states_are_not_interchangeable():
    from ..enemy_ability_data import _parse_parent_copy_audit

    raw = {
        "native_types": [{"id": 0x37, "name": "OBJ_WADDLE_DEE_2"}],
        "swallow_status": "unknown", "vanilla_copy": None, "when": None,
        "evidence": "Fixture with unverified parent behavior.",
    }
    assert _parse_parent_copy_audit("FIXTURE", raw).swallow_status == "unknown"
    with pytest.raises(ValueError, match="cannot name a vanilla grant"):
        _parse_parent_copy_audit("FIXTURE", dict(raw, vanilla_copy="Normal"))
    with pytest.raises(ValueError, match="known grant"):
        _parse_parent_copy_audit("FIXTURE", dict(raw, swallow_status="swallowable", when="ordinary"))
    assert _parse_parent_copy_audit("FIXTURE", dict(
        raw, swallow_status="swallowable", when="ordinary", vanilla_copy="Normal",
    )).vanilla_copy == "Normal"


def test_parent_audit_cannot_attach_to_projectiles_or_invent_a_boss_grant():
    from ..ability_source_inventory import parent_copy_audit_for_placement

    rows = tuple(source_inventory().values())
    child = next(row for row in rows if row.get("source_type") == "encounter_spawn")
    with pytest.raises(ValueError, match="audit mismatch"):
        parent_copy_audit_for_placement(dict(child, parent_copy_audit_key="MASTER_HAND"))
    boss = next(row for row in rows if row.get("parent_copy_audit_key") == "KRACKO")
    with pytest.raises(ValueError, match="cannot introduce a runtime grant"):
        parent_copy_audit_for_placement(dict(boss, native_grant="Normal"))
    with pytest.raises(ValueError, match="audit mismatch"):
        parent_copy_audit_for_placement(dict(boss, parent_copy_audit_key="MASTER_HAND"))
    with pytest.raises(ValueError, match="native name mismatch"):
        parent_copy_audit_for_placement(dict(boss, native_name="OBJ_MASTER_HAND"))


def test_encounter_output_audit_keeps_normal_immunity_unknown_and_mix_distinct():
    from ..ability_source_inventory import encounter_copy_audit_for_placement
    from ..enemy_ability_data import ABILITY_SOURCES, ENCOUNTER_OUTPUT_COPY_AUDITS

    placements = source_inventory()
    audited = [row for row in placements.values() if encounter_copy_audit_for_placement(row) is not None]
    assert {row['type_id'] for row in audited} == set(ENCOUNTER_OUTPUT_COPY_AUDITS)
    assert all(row['logic'] == 'advanced' and row['access']['status'] == 'unresolved'
               and row['parent_placement'] in placements for row in audited)
    audit = {row['type_id']: encounter_copy_audit_for_placement(row) for row in audited}
    assert (audit[166].swallow_status, audit[166].vanilla_copy) == ('swallowable', 'Normal')
    assert (audit[156].swallow_status, audit[156].vanilla_copy) == ('not_swallowable', None)
    assert (audit[183].swallow_status, audit[183].vanilla_copy) == ('swallowable', 'Normal')
    assert (audit[212].swallow_status, audit[212].vanilla_copy) == ('not_swallowable', None)
    assert (audit[206].swallow_status, audit[206].copy_result, audit[206].vanilla_copy) == (
        'swallowable', 'random', None)
    assert audit[178].vanilla_copy == 'Bomb'
    assert audit[179].vanilla_copy == 'Missile'
    assert audit[200].vanilla_copy == 'Burning'
    assert audit[48].vanilla_copy == 'Crash'
    assert not {'BATAFIRE_FIREBALL', 'KING_GOLEM_GORDO', 'DARK_MIND_STAR_MIX'} & {
        source.key for source in ABILITY_SOURCES
    }


def test_encounter_projectile_audit_cannot_be_attached_to_parent_or_used_in_standard_logic():
    from ..ability_source_inventory import encounter_copy_audit_for_placement

    placements = source_inventory()
    row = next(row for row in placements.values()
               if row.get('encounter_copy_audit_key') == 'BOMBAR_MISSILE'
               and 'world_access' not in row)
    parent = placements[row['parent_placement']]
    assert encounter_copy_audit_for_placement(parent) is None
    with pytest.raises(ValueError, match='output copy audit mismatch'):
        encounter_copy_audit_for_placement(dict(parent, encounter_copy_audit_key='BOMBAR_MISSILE'))
    with pytest.raises(ValueError, match='output copy audit disagrees'):
        encounter_copy_audit_for_placement(dict(row, logic='standard'))
    with pytest.raises(ValueError, match='requires Advanced Logic'):
        resolve_inventory_source({'inventory_id': row['id']}, row['native_room'])
    with pytest.raises(ValueError, match='requires generation_evidence'):
        resolve_inventory_source({'inventory_id': row['id']}, row['native_room'], advanced=True)


def test_reviewed_physical_sides_are_exact_and_do_not_replace_access_unknown():
    reviewed = {r['id']: r for r in source_inventory().values() if 'reviewed_source_compartment' in r}
    assert set(reviewed) == {
        'room:140/template:0x088B765C', 'room:149/template:0x088BC434',
        'room:190/template:0x088B7CEC', 'room:592/template:0x088CEFEC',
        'room:604/template:0x088CF704', 'room:623/template:0x088D0330',
        'room:310/template:0x088C3FEC', 'room:517/template:0x088CA04C',
        'room:590/template:0x088B6908', 'room:591/template:0x088CB010', 'room:591/template:0x088CB034',
        'room:730/template:0x088D4FC0', 'room:730/template:0x088D4F9C',
        'room:194/template:0x088B854C', 'room:195/template:0x088BC580',
        'room:210/template:0x088BF730', 'room:216/template:0x088C13EC',
        'room:515/template:0x088C9FB4', 'room:527/template:0x088CA568', 'room:528/template:0x088C93A0',
        'room:539/template:0x088C2914', 'room:592/template:0x088CEFC8',
        'room:702/template:0x088BDE80', 'room:707/template:0x088BCCDC', 'room:890/template:0x088CE274',
    }
    for row in reviewed.values():
        review = row['reviewed_source_compartment']
        assert review['status'] == 'verified_physical_side'
        assert (ROOT / review['evidence']).is_file()
        assert row['access']['status'] == 'unresolved'
    assert 'Before the Normal-only ladder' in reviewed['room:730/template:0x088D4FC0']['reviewed_source_compartment']['gate_side']
    assert 'After the Normal-only ladder' in reviewed['room:730/template:0x088D4F9C']['reviewed_source_compartment']['gate_side']
    assert 'not the west metal wall' in reviewed['room:702/template:0x088BDE80']['reviewed_source_compartment']['gate_side']
    assert 'west-bank door' in reviewed['room:195/template:0x088BC580']['reviewed_source_compartment']['gate_side']
    assert 'Defeated parent' in reviewed['room:539/template:0x088C2914']['reviewed_source_compartment']['gate_side']
    # Priority obstacles distinguish physical side from seed reachability.
    for identity, side in {
        'room:140/template:0x088B765C': 'native 108 lower-right',
        'room:149/template:0x088BC434': 'Before peg (35,18)',
        'room:190/template:0x088B7CEC': 'six-crossing carrier',
        'room:592/template:0x088CEFEC': 'three-crossing east approach',
        'room:604/template:0x088CF704': 'native 623 upper entrance',
        'room:623/template:0x088D0330': 'native 606 lower-west',
    }.items():
        assert side in reviewed[identity]['reviewed_source_compartment']['gate_side']


@pytest.mark.parametrize('mode', [
    AbilityRandomizationMode.option_off, AbilityRandomizationMode.option_shuffled,
    AbilityRandomizationMode.option_completely_random,
])
def test_room_source_review_cli_from_generated_slot(tmp_path, mode):
    import subprocess
    import sys

    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    player = tmp_path / 'player.yaml'
    player.write_text(
        'name: SourceReview\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n'
        f'  ability_randomization_mode: {mode}\n'
        '  ability_randomization_statues: true\n  ability_randomization_no_ability_weight: 0\n'
        '  ability_gating: true\n  accessibility: full\n', encoding='utf-8',
    )
    slot = load_multidata_from_archive(generate_archive_from_fixture(player, tmp_path / 'out', seed=517))[
        'slot_data'][1]
    slot_json = tmp_path / 'slot.json'
    slot_json.write_text(json.dumps(slot), encoding='utf-8')
    report = tmp_path / 'report.md'
    coverage = tmp_path / 'coverage.json'
    subprocess.run([
        sys.executable, str(ROOT / 'tools/audit_ability_source_coverage.py'),
        '--output', str(coverage), '--room-source-review', str(report), '--slot-policy', str(slot_json),
    ], check=True)
    markdown = report.read_text(encoding='utf-8')
    assert '25 reviewed physical sides;' in markdown
    assert 'before permission and unlock filtering' in markdown
    assert '## Encounter evidence priorities' in markdown
    assert '## Native room 730' in markdown
    assert 'Conditional native slot choice, not a fixed grant' in markdown
    assert 'unknown side' in markdown
    missile = next(line for line in markdown.splitlines()
                   if line.startswith('- `room:539/template:0x088C2914/encounter:63/src/bombar.c:1260/type:179`'))
    assert 'Swallowable; vanilla copy: Missile' in missile
    assert 'unknown side; acquisition unproven' in missile
    spark = next(line for line in markdown.splitlines() if '`room:591/template:0x088CB010`' in line)
    assert 'east statue platform' in spark
    if mode == AbilityRandomizationMode.option_off:
        assert 'fixed seed result: Spark;' in spark
        assert 'fixed seed result: Missile;' in missile
    if mode == AbilityRandomizationMode.option_shuffled:
        writes = build_enemy_copy_runtime_patch_writes(slot['enemy_copy_ability_policy'], include_statues=True)
        expected, = [name for name, ability_id in ABILITY_NAME_TO_ID.items() if ability_id == writes[0x353906]]
        assert f'fixed seed result: {expected};' in spark
        assert str(slot['enemy_copy_ability_policy']['seed']) in markdown
        missile_id = writes[0x352716]
        expected, = [name for name, ability_id in ABILITY_NAME_TO_ID.items() if ability_id == missile_id]
        assert f'fixed seed result: {expected};' in missile
    if mode == AbilityRandomizationMode.option_completely_random:
        mask = build_statue_runtime_allowed_mask(slot['enemy_copy_ability_policy'], include_statues=True)
        expected = sorted(name for name, ability_id in ABILITY_NAME_TO_ID.items() if mask & (1 << ability_id))
        assert len(expected) > 1 and 'Mini' not in expected
        assert 'eligible live pool: ' + ', '.join(expected) + ';' in spark
        assert 'fixed seed result' not in spark
        expected = sorted(slot['enemy_copy_ability_policy']['allowed_abilities'])
        assert 'eligible live pool: ' + ', '.join(expected) + ';' in missile
        assert 'fixed seed result' not in missile

def test_room_source_review_cli_reports_all_conditional_outputs_without_slot(tmp_path):
    import subprocess
    import sys

    report = tmp_path / 'report.md'
    coverage = tmp_path / 'coverage.json'
    subprocess.run([
        sys.executable, str(ROOT / 'tools/audit_ability_source_coverage.py'),
        '--output', str(coverage), '--room-source-review', str(report),
    ], check=True)
    markdown = report.read_text(encoding='utf-8')
    physical_lines = [line for line in markdown.splitlines() if line.startswith('- `')]
    rows = {line.split('`')[1]: line for line in physical_lines}
    physical = source_inventory()
    encounter_ids = {identity for identity, row in physical.items() if row['source_type'] == 'encounter_spawn'}
    assert set(rows) & encounter_ids == encounter_ids
    assert len(rows) == len(physical_lines)
    assert all('unknown side; acquisition unproven' in rows[identity] for identity in encounter_ids)
    assert json.loads(coverage.read_text(encoding='utf-8'))['encounter_source_candidates'] == len(encounter_ids)
    assert 'Copy policy mode:' not in markdown

    parent = 'room:539/template:0x088C2914'
    bombar_heading = f'### Encounter outputs from `OBJ_BOMBAR` `{parent}`'
    room_539 = markdown.split('## Native room 539\n', 1)[1].split('\n## Native room', 1)[0]
    assert bombar_heading in room_539
    assert 'parent body: Swallowable; vanilla copy: Missile (after defeat)' in rows[parent]
    missile = next(rows[identity] for identity in sorted(encounter_ids)
                   if identity.startswith(parent) and 'OBJ_BOMBAR_MISSILE' in rows[identity])
    assert 'call site: `src/bombar.c:1260`' in missile
    assert 'trigger: animation6' in missile and 'phase: paired missiles after launch' in missile
    assert 'Swallowable; vanilla copy: Missile' in missile and 'parent body:' not in missile

    examples = {
        'MR_FROSTY_ICE_CUBE': 'Swallowable; vanilla copy: Normal',
        'KING_GOLEM_GORDO': 'Cannot be swallowed',
        'WIZ_BALLOON': 'Swallowable; vanilla copy: Normal',
        'UNKNOWN_D4': 'Cannot be swallowed',
        'DARK_MIND_STAR_MIX': 'Swallowable; random vanilla copy (roulette)',
    }
    for key, outcome in examples.items():
        candidates = [rows[identity] for identity in encounter_ids
                      if physical[identity].get('encounter_copy_audit_key') == key]
        assert candidates and all(outcome in line for line in candidates)
        if key == 'DARK_MIND_STAR_MIX':
            assert any('candidate with mode flag 4 clear: not selected' in line for line in candidates)
    unknown = next(rows[identity] for identity in encounter_ids if 'OBJ_SCROLL_LOCK' in rows[identity])
    assert 'Unknown swallow/copy result' in unknown
    boss_endurance = 'room:957/template:0x088D5E38/spawner-output'
    assert f'### Encounter outputs from `OBJ_BOMBAR` `{boss_endurance}`' in markdown
    assert 'spawned parent body:' in rows[boss_endurance]
    assert rows[boss_endurance].endswith('[outside Adventure]')

def test_encounter_readiness_cli_distinguishes_bounded_alternatives_from_repeatability(tmp_path):
    import subprocess
    import sys

    report = tmp_path / 'report.md'
    coverage = tmp_path / 'coverage.json'
    readiness = tmp_path / 'readiness.json'
    subprocess.run([
        sys.executable, str(ROOT / 'tools/audit_ability_source_coverage.py'),
        '--output', str(coverage), '--room-source-review', str(report), '--encounter-readiness', str(readiness),
    ], check=True)
    payload = json.loads(readiness.read_text(encoding='utf-8'))
    groups = {group['category']: group for group in payload['priorities']}
    assert all(group['count'] == len(group['candidates']) for group in groups.values())
    rows = {row['id']: (group['category'], row) for group in groups.values() for row in group['candidates']}
    existing = {identity for identity, row in source_inventory().items() if row['source_type'] == 'encounter_spawn'}
    assert set(rows) == existing
    assert sum(group['count'] for group in groups.values()) == len(existing)
    assert 'inventory_references' not in json.loads(coverage.read_text(encoding='utf-8'))

    parent = 'room:825/template:0x088CD3F0'
    small = parent + '/encounter:56/src/mr_frosty.c:762/type:166'
    large = parent + '/encounter:56/src/mr_frosty.c:765/type:167'
    assert [group['category'] for group in payload['priorities'][:2]] == [
        'bounded_acquisition', 'linked_witness_review',
    ]
    small_kind, small_row = rows[small]
    assert small_kind == 'bounded_acquisition'
    assert small_row['parent_id'] == parent and small_row['native_room'] == 825
    assert small_row['acquisition_status'] == small_row['side_status'] == 'bounded_fixture'
    evidence = small_row['acquisition_evidence']
    assert json.loads((ROOT / evidence['record']).read_text(encoding='utf-8'))['inventory_id'] == small
    large_kind, large_row = rows[large]
    assert large_kind == 'bounded_acquisition'
    large_evidence = large_row['acquisition_evidence']
    assert json.loads((ROOT / large_evidence['record']).read_text(encoding='utf-8'))['inventory_id'] == large
    assert large_row['branch'] != small_row['branch']
    assert large_row['side_status'] == large_row['acquisition_status'] == 'bounded_fixture'
    assert small_row['exclusive_spawn_group'] == large_row['exclusive_spawn_group'] == parent + '/choice:mr_frosty_cube_size'
    assert small_row['exact_witness_references'] == large_row['exact_witness_references'] == [{
        'path': 'rooms/REGION_OLIVE_OCEAN/ROOM_6_GOAL_2/traversal/targets/0/graphs/generated_ice/sources/0',
        'exclusive_alternative': True,
    }]
    assert small_row['repeatability_status'] == large_row['repeatability_status'] == 'unresolved'

    assert all(row['trigger'] and row['branch'] and row['acquisition_status'] == 'unresolved'
               for row in groups['acquisition_check']['candidates'])
    assert all(row['vanilla_copy'] == 'Normal' for row in groups['normal_only']['candidates'])
    assert all(row['swallow_status'] == 'not_swallowable' for row in groups['not_swallowable']['candidates'])
    outside = rows['room:955/template:0x088D5CD0/encounter:56/src/mr_frosty.c:762/type:166']
    assert outside[0] == outside[1]['world_access_status'] == 'outside_adventure'
    assert outside[1]['acquisition_status'] == 'bounded_fixture'
    markdown = report.read_text(encoding='utf-8')
    summary = markdown.split('## Encounter evidence priorities\n', 1)[1].split('## Native room', 1)[0]
    assert summary.index(small) < summary.index(large)
