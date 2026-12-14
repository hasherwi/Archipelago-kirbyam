# mypy: ignore-errors
"""Frozen scalar/hash native538 contracts; these tests do not replay the ROM."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from ..data import data, load_json_data
from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..tools.build_ranged_target_coverage import build_coverage
from ..traversal import CAPABILITY_ABILITIES, ROOM_SCOPED_CAPABILITIES
from ..traversal_data import room_traversal_targets
from .test_beam538_crossover import CAPABILITY, DESTINATION, OWNER, TARGET, UPSTREAM
from .test_yellow_ufo_upstream_evidence import lf_text_sha256
from .support.normal110_history import before_normal110
from .support.master719_history import before_master719
from .support.green138_history import before_green138
from .support.main_sync_history import main_text

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'dev-docs/rainbow-beam538-acceptance.json'


def historical_client_before_ice_start(raw, expected):
    """Reverse the pinned feature delta, then the reviewed two-line Ice receipt expansion."""
    raw = main_text('client.py', raw)
    text = raw.decode('utf-8').replace('\r\n', '\n')
    changes = (
        ('from .enemy_ability_data import STARTING_COPY_ABILITIES, '
         'resolve_slot_gateable_abilities, starting_copy_abilities',
         'from .enemy_ability_data import STARTING_COPY_ABILITIES, resolve_slot_gateable_abilities'),
        ('{f"{name} Ability" for name in (*STARTING_COPY_ABILITIES, *starting_copy_abilities(0))}',
         '{f"{name} Ability" for name in STARTING_COPY_ABILITIES}'),
    )
    for current, historical in changes:
        assert text.count(current) == 1, 'Missing or duplicated reviewed Ice receipt delta'
        text = text.replace(current, historical, 1)
    projected = text.encode('utf-8')
    assert lf_text_sha256(projected) == expected, 'Unreviewed client change outside Ice receipt delta'
    return projected


def evidence():
    return json.loads(EVIDENCE.read_text(encoding='utf-8'))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def raw_targets(value):
    if isinstance(value, dict):
        yield from value.get('traversal', {}).get('targets', [])
        for child in value.values():
            yield from raw_targets(child)
    elif isinstance(value, list):
        for child in value:
            yield from raw_targets(child)


def before_reviewed_fire719_addition(rooms):
    """Compare frozen Beam538 snapshots without erasing the later reviewed Fire OR."""
    previous = json.loads(json.dumps(rooms))
    for row in raw_targets(previous):
        if row['id'] == 'bomb_110_room9':
            projected = before_normal110(row)
            row.clear()
            row.update(projected)
    green, = [row for row in raw_targets(previous) if row['id'] == 'bomb_138_green']
    assert green in previous['REGION_RAINBOW_ROUTE/ROOM_1_28']['traversal']['targets']
    projected = before_green138(green)
    green.clear()
    green.update(projected)
    target, = [row for row in raw_targets(previous) if row['id'] == 'bomb_719_room13']
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    projected = before_master719(
        before_gsheet_playtest_target(target) if 'room5_ufo_entry' in target['graphs'] else target)
    target.clear()
    target.update(projected)
    assert target['requires_guaranteed_source'] == {
        'source_key': 'WADDLE_DOO', 'abilities': ['Beam', 'Fighter', 'Sword', 'Fire']}
    graph = target['graphs'].pop('room5_fire_entry')
    assert digest(graph) == '3b2302e9a5279b590640ae82d4803d38dc039e1897103f25d447ef931f1a0d4f'
    assert graph['requires_guaranteed_source'] == {'source_key': 'WADDLE_DOO', 'ability': 'Fire'}
    assert graph['routes'][-1]['capability'] == 'bomb_719_fire_breath'
    target['requires_guaranteed_source']['abilities'].remove('Fire')
    target, = [row for row in raw_targets(previous) if row['id'] == 'bomb_517_chocolate']
    from .support.cabbage_statue_history import before_cabbage_statues_target
    projected = before_cabbage_statues_target(
        before_gsheet_playtest_target(target) if 'central_master' in target['graphs'] else target)
    target.clear()
    target.update(projected)
    assert target['requires_guaranteed_source'] == {
        'source_key': 'WADDLE_DOO',
        'abilities': ['Beam', 'Smash', 'Fire', 'Missile', 'Parasol', 'Spark', 'Ice', 'Sword', 'Fighter', 'UFO']}
    for ability, sha256 in (
        ('Spark', '3a1c44ebb5f4aa00972240ce29ebed4d1dbf41de0c42695c015321ab16b94591'),
        ('Ice', '5e34628d8ec3d5e184a1c7b804ac3cef54f6e723a98d82f596d0db82e72a2f15'),
        ('Sword', '5ed43c0175b3f0c7eef920f50217a710b2d025e679c996c82e2dc6c808cf0b43'),
        ('Fighter', 'cfc3dead21e2dda844d11e4007f44e9f634f3115be4ca12a828117f6955aa01d'),
        ('UFO', '509cfb10498966a0448551e79c09bb0289bcea6fe8494ccdfed1e7d0073c6bf5'),
    ):
        assert digest(target['graphs'].pop(f'hub2_{ability.lower()}_entry')) == sha256
        target['requires_guaranteed_source']['abilities'].remove(ability)
    return previous


@pytest.mark.parametrize('mutation', ['access', 'placement', 'route'])
def test_historical_reconstruction_rejects_changed_fire719_graph(mutation):
    rooms = load_json_data('regions/rooms.json')
    # Do not mutate the shared loaded room data while probing this hash guard.
    rooms = json.loads(json.dumps(rooms))
    target, = [row for row in raw_targets(rooms) if row['id'] == 'bomb_719_room13']
    graph = target['graphs']['room5_fire_entry']
    if mutation == 'access':
        graph['access']['region'] = 'REGION_CARROT_CASTLE/ROOM_5_07'
    elif mutation == 'placement':
        graph['sources'][0]['node'] = 'bomb_719_room13:left_door'
    else:
        graph['routes'][2]['required_equipment'] = []
    with pytest.raises(AssertionError):
        before_reviewed_fire719_addition(rooms)


@pytest.mark.parametrize(("target", "contract", "field", "changed"), [
    ("wheel_108_chest", "rainbow_wheel_race_west_live_statue", "source_region", "OTHER_ROOM"),
    ("switch_310_mustard_map", "mustard_map_hub4_live_cutter", "source_region", "OTHER_ROOM"),
    ("switch_310_mustard_map", "mustard_map_local_kibble_fire", "requires_guaranteed_witness", False),
    ("bomb_733_yellow", "carrot_yellow_cupid", "source_region", "OTHER_ROOM"),
])
def test_historical_projection_rejects_unreviewed_condition_changes(target, contract, field, changed):
    from .support.conditional_route_history import before_conditional_routes_target

    regions = load_json_data("regions/rooms.json")
    row, = (row for region in regions.values() for row in region.get("traversal", {}).get("targets", ())
            if row["id"] == target)
    profile, = (profile for profile in row["conditional_routes"] if profile["contract"] == contract)
    profile["activation"][field] = changed
    with pytest.raises(AssertionError):
        before_conditional_routes_target(row)


def test_exact_owner_native_rooms_and_unchanged_neighbor_contracts():
    # Compare physical neighbor records to their historical pins, not new logic metadata.
    from .support.advanced_crash_history import rooms_before_advanced_crash
    from .support.stock_short_carrier_history import before_stock_short_part, before_stock_short_target
    e, rooms = evidence(), json.loads(json.dumps(load_json_data('regions/rooms.json')))

    # Reverse only the exact new room witnesses before checking preserved native pins.
    def _project_container(container: dict) -> None:
        if "targets" in container:
            targets = [before_stock_short_target(row) for row in container["targets"]]
            container["targets"] = [row for row in targets if row is not None]
        if "graph_parts" in container:
            container["graph_parts"] = {
                key: old for key, part in container["graph_parts"].items()
                if (old := before_stock_short_part(key, part)) is not None
            }

    for region in rooms.values():
        _project_container(region.get("traversal", {}))
        for sub in region.get("logical_subregions", {}).values():
            _project_container(sub.get("traversal", {}))
    rooms = rooms_before_advanced_crash(rooms)

    assert e['target'] == {
        'id': TARGET, 'owner': OWNER, 'exit': DESTINATION, 'native_room': 538,
        'actual_exit_native_room': 537, 'independent_access': UPSTREAM}
    assert e['source'] == {'template': '0x088B6138', 'source_key': 'WADDLE_DOO', 'native_room': 542,
                           'native_type': 18, 'native_ability': 7, 'finite': True}
    assert CAPABILITY_ABILITIES[CAPABILITY] == frozenset({'Beam'})
    assert ROOM_SCOPED_CAPABILITIES[CAPABILITY] == 538
    assert 'Beam' in GATEABLE_ENEMY_COPY_ABILITIES
    assert load_json_data('abilities.json')['Beam'] == {
        'runtime_ability_id': 7, 'safe_to_gate': True, 'unlock_item': 'ABILITY_UNLOCK_BEAM',
    }
    union = json.loads((ROOT / 'dev-docs/main-ranged-union-catalog.json').read_text())
    for name, sha256 in e['preserved_region_sha256'].items():
        expected = union['adopted_main_region_spaced_sha256'].get(name, sha256)
        assert digest({key: value for key, value in rooms[name].items()
                       if key != 'permission_progression_routes'}) == expected
    # The main merge deliberately changes its reviewed targets. Keep the old native
    # record historical; compare those targets against the separate pinned union.
    union = json.loads((ROOT / 'dev-docs/main-ranged-union-catalog.json').read_text())
    from .support.kibble310_history import before_kibble310
    from .support.cabbage_statue_history import before_cabbage_statues_target
    from .support.frosty825_history import before_frosty825_generated
    current = {t['id']: before_kibble310(before_frosty825_generated(before_cabbage_statues_target(t)))
               for t in raw_targets(rooms)}
    targets = {t['id']: before_kibble310(before_frosty825_generated(t))
               for t in raw_targets(before_reviewed_fire719_addition(rooms))}
    assert len(e['preserved_target_sha256']) == 37
    for name, sha256 in e['preserved_target_sha256'].items():
        if name in union['main_changed_targets']:
            assert digest(current[name]) == union['target_spaced_sha256'][name]
        else:
            assert digest(targets[name]) == sha256
    row, = [row for row in room_traversal_targets('block') if row['id'] == TARGET]
    assert row['new_connection'] and not row['required_for_generation']
    assert 'requires_guaranteed_source' not in row and 'requires_any_guaranteed_source' not in row
    assert row['region'] == OWNER and row['exit'] == DESTINATION
    assert set(data.regions[OWNER].exits) == {
        DESTINATION, 'REGION_RAINBOW_ROUTE/ROOM_1_35', 'REGION_RAINBOW_ROUTE/ROOM_1_37',
        OWNER + '__ROOM_CHECK'}
    assert not data.regions[OWNER + '__ROOM_CHECK'].exits


def test_all_positive_and_matched_omission_boundaries():
    e = evidence()
    assert (len(e['positive']), len(e['controls'])) == (9, 4)
    assert {(c['hp'], c['options']['enemy_health_multiplier']) for c in e['positive']} == {
        (1, 100), (6, 100), (1, 500), (6, 500), (1, 124), (1, 125), (1, 349), (1, 350)}
    assert sum(c['options']['ability_gating'] for c in e['positive']) == 1
    by_name = {c['run']: c for c in e['positive']}
    for c in e['positive']:
        assert c['hp_min'] == c['hp_max'] == c['hp'] and c['final_ability'] == 7
        assert c['options']['ability_randomization_mode'] == c['options']['area_keys'] == 0
        assert [t['room'] for t in c['transitions']] == [544, 543, 542, 538, 537]
        assert c['transitions'][0]['xy'] == [40, e['startup']['first_logged_y_by_hp'][str(c['hp'])]]
        assert c['beam_acquired_frame'] < c['transitions'][3]['frame'] < c['first_scanner_frame']
        assert c['first_scanner_frame'] < c['chain_complete_frame'] < c['transitions'][-1]['frame']
        assert c['chain_change_count'] == 34 and len(c['chain_changes_sha256']) == 64
        assert c['source_first']['template'] == '0x88b6138' and c['source_first']['copy_field'] == 7
        assert c['source_last']['copy_field'] == 0 and c['source_last']['state'] == '0x809c48d'
        assert {tuple(x['xy']) for x in c['room542_changes']} == {(30, 17), (21, 8), (6, 3)}
    for c in e['controls']:
        matched = by_name[c['matched_positive']]
        assert c['hp'] == matched['hp'] and c['options'] == matched['options']
        assert c['transitions'] == matched['transitions'][:-1]
        assert c['frame_count'] == matched['frame_count'] and c['chain_unchanged']
        assert c['final_xy'] == [134, 168.99609375]
        assert c['hashes']['inputs.json'] != matched['hashes']['inputs.json']
        assert c['beam_acquired_frame'] == matched['beam_acquired_frame']
    for c in e['positive'] + e['controls']:
        assert all(len(h) == 64 and int(h, 16) >= 0 for h in c['hashes'].values())


def test_exact_left_scanner_and_nine_new_solid_cells():
    e = evidence()
    cells = e['geometry']['targets']
    assert len(cells) == 34
    assert {old: sum(c['initial'] == old for c in cells) for old in (0xF1, 0xF2, 0xF3)} == {
        0xF1: 2, 0xF2: 12, 0xF3: 20}
    assert {(c['x'], c['y']) for c in cells if c['replacement'] == 13} == {
        (8, 9), (9, 9), (10, 9), (8, 12), (9, 12), (10, 12), (11, 12), (12, 12), (9, 13)}
    assert sum(c['replacement'] == 0 for c in cells) == 25
    for c in e['positive']:
        scanner = c['first_scanner']
        assert scanner['room'] == 538 and scanner['parent'] == '0x2020ee0'
        assert scanner['counter'] == scanner['segment_frame'] == 5
        assert scanner['bounds'] == [-2, -2, 2, 2] and scanner['damage_box'] == [-6, -6, 6, 6]
        assert scanner['state'] == '0x807d209' and scanner['flags'] == '0xa0084105'
        assert scanner['category'] == '0x20000403' and scanner['damage'] == 3
        assert [scanner['x'], scanner['y']] == [91.2578125, 185.99609375]
        assert [scanner['vx'], scanner['vy']] == [-1877, -768]


def test_provenance_is_compact_separate_from_integration_and_private_payloads():
    e = evidence()
    assert e['production_source_commit'] == '6948ac7295d3b3e8e1eaf08506338592d707254e'
    assert e['integration_base'] == '0c35d3203987a3153359fa609bc4aaa6bec7a275'
    assert e['native_source_commit'] == '7d969fbce14fdc838d2c1ea01389717fb96c3189'
    assert e['private_artifact_sha256']['validation.json'] == (
        '62cb8bffe233b06ff06f30a1341aacc998cc399591e9550f09868e9404d73243')
    assert e['private_artifact_sha256']['report.md'] == (
        '0417c0d764dbe1f862d23c891301fab3b6a24f14be208a41a46d3f367f41f8a2')
    assert e['setup']['client_config_writes'] == 8 and e['setup']['configuration_frame'] == 1085
    assert e['setup']['helpers_room'] == 101 and e['setup']['fresh_blank_battery_bytes'] == 32768
    forbidden = ('gameplay_ram_writes', 'runtime_rom_writes', 'state_restores',
                 'phone_inputs', 'helper_parent_attacks_in_route')
    assert not any(e['setup'][k] for k in forbidden)
    assert 'zero-frame snapshot at1541' in e['hash_semantics']
    assert any('continuous upstream1HP' in limit for limit in e['limitations'])
    union = json.loads((ROOT / 'dev-docs/main-ranged-union-catalog.json').read_text())
    for path, expected in e['tracked_source_sha256'].items():
        expected = union['adopted_main_source_sha256'].get(path, expected)
        raw = (ROOT / path).read_bytes()
        if path == 'client.py':
            raw = historical_client_before_ice_start(raw, expected)
        if path == 'data/abilities.json':
            # Historical records predate explicit AP unlock item bindings.
            raw, removed = re.subn(rb'    "unlock_item": "ABILITY_UNLOCK_[A-Z]+",\r?\n', b'', raw)
            assert removed == 25
            # Permission classification was not part of the recorded native ability catalog.
            raw = re.sub(rb',\r?\n    "progression_permission": \{[^{}]*\r?\n    \}', b'', raw)
            # This witness used the older seed format in which Beam was ungated.
            raw, count = re.subn(
                rb'("Beam": \{\r?\n    "runtime_ability_id": 7,\r?\n    "safe_to_gate": )true',
                rb'\g<1>false', raw)
            assert count == 1
        assert lf_text_sha256(raw) == expected
    for path in (EVIDENCE, EVIDENCE.with_name('rainbow-beam538-source-witness.md')):
        text = path.read_text(encoding='utf-8')
        assert all(private not in text for private in ('/home/', '/Users/', 'C:\\', 'D:\\'))
    assert not any(k in e for k in ('inputs', 'frames', 'replay', 'savestate'))


def test_historical_ownership_snapshot_and_current_union_are_separate():
    snapshot = evidence()['structural_snapshot']
    current = build_coverage()
    # Preserve the native record's actual earlier catalog and starting permissions.
    assert snapshot['counts'] == {
        'regions': 366, 'mapped_native_definitions': 343, 'locations': 384,
        'surfaces': 1059, 'room_sanity_locations': 263, 'installed_target_definitions': 38}
    assert current['counts'] == {
        'regions': 418, 'mapped_native_definitions': 354, 'locations': 402,
        'surfaces': 1179, 'room_sanity_locations': 263, 'installed_target_definitions': 68}
    # Later host data (including the placement census) is not Beam native evidence.
    assert set(current['input_sha256']) - set(snapshot['input_sha256']) == {
        'data/full_completion.json',
        'data/goal_game_doors.json',
        'data/ability_source_inventory.json',
        'data/room_requirements.json',
        'data/goal_logic.json', 'data/mirror_access.json',
        'data/phone_logic.json',
        'data/traversal_capabilities.json', 'data/traversal_source_scopes.json',
        'data/item_pool_policy.json', 'data/phone_return.json'}
    assert set(snapshot['input_sha256']) - {'data/native_address_policy.json'} <= set(current['input_sha256'])
    # Exact current target/part/source bytes are pinned against both reviewed
    # parents by test_main_ranged_union, not labeled as fresh native evidence.
    assert snapshot['new_surface'] == {
        'owner': OWNER, 'kind': 'exit', 'target': DESTINATION, 'requirement': None, 'room_sanity': False}


def test_separate_health_supplement_preserves_exact_frozen_identity_and_scope():
    primary = evidence()
    reference = primary['health_supplement']
    raw = (EVIDENCE.parent / reference['file']).read_bytes()
    assert lf_text_sha256(raw) == reference['sha256'] == (
        '376fab1233e223f95974d611641defbf7b2a3bfdb23be6cdcfec1dfda4a9c2ae')
    assert reference['private_inventory_sha256'] == (
        'd8469923b3793d874b3a66c57d39f76b094c5b1ece2101fd9af3efc84a76e3b6')
    supplement = json.loads(raw)
    assert supplement['status'] == 'PASS_BOUNDED'
    assert (supplement['new_no_hit_1hp_runs'], supplement['known_tuple_classes'],
            supplement['primary_representatives']) == (26, 32, 6)
    assert len(supplement['positive_runs']) == 26
    assert all(private not in raw for private in (b'/home/', b'/Users/', b'C:\\', b'D:\\'))
    assert any('not all percentages or all RNG' in limit for limit in supplement['limits'])
    assert any('No full upstream1HP' in limit for limit in supplement['limits'])
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in supplement['artifact_hashes'].values())


def test_all32_health_tuples_have_actual_native_representatives_not_interpolation():
    from ..enemy_health_scaling import scale_hp_value
    primary = evidence()
    supplement = json.loads((EVIDENCE.parent / primary['health_supplement']['file']).read_text(encoding='utf-8'))
    intervals = supplement['tuple_coverage']
    tuples = {tuple(scale_hp_value(base, h) for base in (1, 2, 4)) for h in range(50, 501)}
    assert len(intervals) == len(tuples) == 32
    assert {tuple(interval['tuple']) for interval in intervals} == tuples
    assert [h for interval in intervals for h in range(interval['lo'], interval['hi'] + 1)] == list(range(50, 501))
    packets = {'primary': {c['run']: c for c in primary['positive']},
               'supplement': {c['run']: c for c in supplement['positive_runs']}}
    for interval in intervals:
        expected = tuple(interval['tuple'])
        assert all(tuple(scale_hp_value(base, h) for base in (1, 2, 4)) == expected
                   for h in range(interval['lo'], interval['hi'] + 1))
        representative = interval['representative']
        case = packets[representative['packet']][representative['run']]
        assert case['hp'] == 1 and case['options']['enemy_health_multiplier'] == representative['percent']
        assert interval['lo'] <= representative['percent'] <= interval['hi']
        assert representative['input_sha256'] == case['hashes']['inputs.json']
        assert representative['state_sha256'] == case['hashes']['states.json']
    for case in supplement['positive_runs']:
        assert case['hp'] == case['options']['minimum_health'] == case['options']['maximum_health'] == 1
        assert case['options']['ability_randomization_mode'] == case['options']['ability_gating'] == 0
        assert case['options']['area_keys'] == 0
        assert [t['room'] for t in case['transitions']] == [544, 543, 542, 538, 537]
        h1, h2, h4 = case['rounded_hp_tuple']
        runtime = case['runtime_initial_health']
        assert runtime['0x88c30c0']['hp'] == h2  # Waddle before the Normal fall.
        assert runtime['0x88c3054']['hp'] == runtime['0x88b6138']['hp'] == h4  # Sparky and original Doo.
        assert runtime['0x88b6060']['hp'] == h1  # Scarfy.
        recipe = 'full05' if case['options']['enemy_health_multiplier'] < 125 else 'full500-04'
        assert case['hashes']['inputs.json'] == packets['primary'][recipe]['hashes']['inputs.json']


@pytest.mark.parametrize('ability', ['Spark', 'Ice', 'Sword', 'Fighter', 'UFO'])
@pytest.mark.parametrize('mutation', ['access', 'placement', 'route', 'applicability', 'unrelated'])
def test_historical_reconstruction_does_not_mask_cabbage_edits(ability, mutation):
    rooms = json.loads(json.dumps(load_json_data('regions/rooms.json')))
    target, = [row for row in raw_targets(rooms) if row['id'] == 'bomb_517_chocolate']
    graph = target['graphs'][f'hub2_{ability.lower()}_entry']
    if mutation == 'access':
        graph['access']['region'] = 'REGION_CABBAGE_CAVERN/ROOM_3_06'
    elif mutation == 'placement':
        graph['sources'][0]['node'] = 'bomb_517_chocolate:chest'
    elif mutation == 'route':
        graph['routes'][-1]['allowed_abilities'] = ['Beam']
    elif mutation == 'applicability':
        graph['requires_guaranteed_source']['ability'] = 'Beam' if ability != 'Beam' else 'Fire'
    else:
        target['graphs']['hub2_entry']['routes'][-1]['allowed_abilities'] = ['Ice']
        previous = before_reviewed_fire719_addition(rooms)
        restored, = [row for row in raw_targets(previous) if row['id'] == 'bomb_517_chocolate']
        assert digest(restored) != evidence()['preserved_target_sha256']['bomb_517_chocolate']
        return
    with pytest.raises(AssertionError):
        before_reviewed_fire719_addition(rooms)


@pytest.mark.parametrize('mutation', ['normal_access', 'normal_action', 'condition', 'spark_source', 'owner'])
def test_historical_reconstruction_rejects_green_contract_mutations(mutation):
    rooms = json.loads(json.dumps(load_json_data('regions/rooms.json')))
    target, = [row for row in raw_targets(rooms) if row['id'] == 'bomb_138_green']
    normal = target['graphs']['upper_left_normal_slide']
    if mutation == 'normal_access':
        normal['access']['region'] = 'REGION_RAINBOW_ROUTE/ROOM_1_27_UPPER_RIGHT'
    elif mutation == 'normal_action':
        normal['routes'][-1]['capability'] = 'bomb_138_green'
    elif mutation == 'condition':
        target['requires_guaranteed_source'] = target['graphs']['upper_left_entry'].pop('requires_guaranteed_source')
    elif mutation == 'spark_source':
        target['graphs']['upper_left_entry']['sources'][0]['source_key'] = 'WADDLE_DOO'
    else:
        rooms['REGION_RAINBOW_ROUTE/ROOM_1_28']['traversal']['targets'].remove(target)
        rooms['REGION_RAINBOW_ROUTE/ROOM_1_29']['traversal'] = {'targets': [target]}
    with pytest.raises(AssertionError):
        previous = before_reviewed_fire719_addition(rooms)
        restored, = [row for row in raw_targets(previous) if row['id'] == 'bomb_138_green']
        assert digest(restored) == evidence()['preserved_target_sha256']['bomb_138_green']


@pytest.mark.parametrize('line_ending', [b'\n', b'\r\n'], ids=['LF', 'CRLF'])
@pytest.mark.parametrize('mutation', ['unrelated', 'duplicate', 'missing', 'weaken_receipt'])
def test_historical_client_projection_rejects_unreviewed_changes(mutation, line_ending):
    raw = (ROOT / 'client.py').read_bytes().replace(b'\r\n', b'\n').replace(b'\n', line_ending)
    union = json.loads((ROOT / 'dev-docs/main-ranged-union-catalog.json').read_text())
    expected = union['adopted_main_source_sha256'].get('client.py', evidence()['tracked_source_sha256']['client.py'])
    historical_client_before_ice_start(raw, expected)
    if mutation == 'unrelated':
        raw += b'\n# unrelated mutation\n'
    elif mutation == 'duplicate':
        raw += b'\n# TUTORIAL_STARTING_ABILITY_RECEIPT_ITEMS\n'
    elif mutation == 'missing':
        mutated = raw.replace(b'import resolve_slot_gateable_abilities', b'import ABILITY_NAME_TO_ID', 1)
        assert mutated != raw
        raw = mutated
    else:
        raw = raw.replace(b'getattr(item, "location", None) != -2', b'getattr(item, "location", None) != -1', 1)
    with pytest.raises(AssertionError):
        historical_client_before_ice_start(raw, expected)
