"""Historical projections must reject new semantics rather than hide them."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from ..traversal_data import room_traversal_graph, room_traversal_targets
from .support.historical_graphs import historical_main_compiled, historical_main_raw


@pytest.mark.parametrize('condition', [None, ('MR_FROSTY', 'UFO'), ('WADDLE_DOO', 'Ice')])
def test_compiled_projection_rejects_missing_or_altered_825_condition(condition: tuple[str, str] | None) -> None:
    graph = room_traversal_graph('frozen_825_sound_effects', 'local')
    with pytest.raises(AssertionError):
        altered = replace(graph, required_guaranteed_source=condition)
        historical_main_compiled(altered, 'frozen_825_sound_effects', 'local')


def test_compiled_projection_rejects_new_conditions_elsewhere() -> None:
    graph = room_traversal_graph('fuse_126', 'local')
    with pytest.raises(AssertionError):
        historical_main_compiled(replace(graph, required_guaranteed_source=('HOT_HEAD', 'Fire')), 'fuse_126', 'local')


def test_compiled_projection_rejects_equipment_constraint() -> None:
    graph = room_traversal_graph('fuse_126', 'local')
    routes = (replace(graph.routes[0], required_equipment=frozenset({'Fire'})), *graph.routes[1:])
    with pytest.raises(AssertionError):
        historical_main_compiled(replace(graph, routes=routes), 'fuse_126', 'local')


@pytest.mark.parametrize('condition', [None, {'source_key': 'MR_FROSTY', 'ability': 'UFO'},
                                       {'source_key': 'MR_FROSTY', 'abilities': ['Ice']}])
def test_raw_projection_rejects_missing_or_altered_825_condition(condition: dict[str, Any] | None) -> None:
    row = next(row for row in room_traversal_targets('block') if row['id'] == 'frozen_825_sound_effects')
    graph = deepcopy(row['graphs']['local'])
    if condition is None:
        del graph['requires_guaranteed_source']
    else:
        graph['requires_guaranteed_source'] = condition
    with pytest.raises(AssertionError):
        historical_main_raw(graph, row['id'], 'local')


def test_raw_projection_requires_exact_reviewed_evidence_edit() -> None:
    row = next(row for row in room_traversal_targets('fuse') if row['id'] == 'fuse_126')
    graph = deepcopy(row['graphs']['local'])
    graph['routes'][0]['evidence'] += ' changed'
    with pytest.raises(AssertionError):
        historical_main_raw(graph, row['id'], 'local')


def test_compiled_projection_retains_physical_mutations() -> None:
    graph = room_traversal_graph('fuse_126', 'local')
    routes = (replace(graph.routes[0], target=graph.routes[0].source), *graph.routes[1:])
    altered = historical_main_compiled(replace(graph, routes=routes), 'fuse_126', 'local')
    baseline = json.loads((Path(__file__).parents[1] / 'dev-docs/goal-burning-original-compiled-fingerprints.json')
                          .read_text())
    digest = hashlib.sha256(json.dumps(altered, default=sorted, sort_keys=True).encode()).hexdigest()
    assert digest != baseline['fuse_126/local/False']


def test_raw_projection_retains_physical_mutations_and_original_input() -> None:
    row = next(row for row in room_traversal_targets('fuse') if row['id'] == 'fuse_126')
    original = deepcopy(row['graphs']['local'])
    graph = deepcopy(original)
    graph['routes'][0]['to'] = 'altered_target'
    altered = historical_main_raw(graph, row['id'], 'local')
    assert original == row['graphs']['local']
    assert graph['routes'][0]['evidence'] == original['routes'][0]['evidence']
    path = Path(__file__).parents[1] / 'dev-docs/goal-burning-original-graph-fingerprints.json'
    baseline = json.loads(path.read_text())
    digest = hashlib.sha256(json.dumps(altered, sort_keys=True).encode()).hexdigest()
    assert digest != baseline['fuse_126/local']


@pytest.mark.parametrize('mutation', [
    'access', 'source', 'route', 'reset', 'equipment', 'target', 'extra_graph',
    'missing_condition', 'wrong_condition', 'target_condition', 'target_any_condition',
])
def test_green_projection_rejects_changes_to_removed_semantics(mutation: str) -> None:
    from .support.green138_history import before_green138
    row = deepcopy(next(r for r in room_traversal_targets('block') if r['id'] == 'bomb_138_green'))
    normal = row['graphs']['upper_left_normal_slide']
    spark = row['graphs']['upper_left_entry']
    if mutation == 'access':
        normal['access']['region'] = 'REGION_RAINBOW_ROUTE/ROOM_1_27'
    elif mutation == 'source':
        normal['sources'].append({'id': 'unreviewed'})
    elif mutation == 'route':
        normal['routes'][-1]['capability'] = 'bomb_138_green'
    elif mutation == 'reset':
        del normal['routes'][0]['room_instance']
    elif mutation == 'equipment':
        normal['routes'][-1]['required_equipment'] = ['Spark']
    elif mutation == 'target':
        normal['required_targets'] = [normal['starts'][0]]
    elif mutation == 'extra_graph':
        row['graphs']['unreviewed'] = deepcopy(normal)
    elif mutation == 'missing_condition':
        del spark['requires_guaranteed_source']
    elif mutation == 'wrong_condition':
        spark['requires_guaranteed_source']['ability'] = 'Beam'
    elif mutation == 'target_condition':
        row['requires_guaranteed_source'] = {'source_key': 'SPARKY', 'ability': 'Spark'}
    else:
        row['requires_any_guaranteed_source'] = []
    with pytest.raises((AssertionError, KeyError)):
        before_green138(row)


@pytest.mark.parametrize('field,value', [
    ('loses_equipment', True), ('ends_lifetimes', frozenset({'encounter'})),
    ('revives_lifetimes', frozenset({'encounter'})),
])
def test_compiled_projection_rejects_new_lifetime_route_effects(field, value):
    graph = room_traversal_graph('fuse_126', 'local')
    routes = (replace(graph.routes[0], **{field: value}), *graph.routes[1:])
    with pytest.raises(AssertionError):
        historical_main_compiled(replace(graph, routes=routes), 'fuse_126', 'local')


def test_compiled_projection_rejects_source_lifetime_and_expired_start():
    graph = room_traversal_graph('fuse_126', 'local')
    placements = (replace(graph.placements[0], lifetime='encounter'), *graph.placements[1:])
    with pytest.raises(AssertionError):
        historical_main_compiled(replace(graph, placements=placements), 'fuse_126', 'local')
    starts = (replace(graph.starts[0], expired=frozenset({'encounter'})), *graph.starts[1:])
    with pytest.raises(AssertionError):
        historical_main_compiled(replace(graph, starts=starts), 'fuse_126', 'local')


def test_small_historical_witness_fingerprints_match_current_compiled_facts():
    """Pin exact reviewed witnesses, not unrelated future routes or source files."""
    from ..tools.build_supported_source_monotonicity_catalog import build_catalog
    from .support.kibble310_history import digest

    fixtures = json.loads((Path(__file__).parent / 'support/supported_source_witness_fingerprints.json').read_text())
    rows = build_catalog()['graphs']
    for target, witnesses in fixtures.items():
        for witness, fingerprint in witnesses.items():
            pair = [row for row in rows if row['target'] == target and row['witness'] == witness]
            assert [row['area_keys'] for row in pair] == [False, True], (target, witness)
            assert digest(pair) == fingerprint, (target, witness)
