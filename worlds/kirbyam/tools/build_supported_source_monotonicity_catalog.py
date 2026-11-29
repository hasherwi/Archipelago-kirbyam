"""Report current compiled source-policy structure without a checked-in snapshot."""
import argparse
import json
from pathlib import Path
from typing import Any

from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES, VALID_ENEMY_COPY_ABILITIES
from ..traversal import CAPABILITY_ABILITIES, attack_provider
from ..traversal_data import _room_catalog, room_traversal_graph

def build_catalog() -> dict[str, Any]:
    result: dict[str, Any] = {
        'scope': 'Current supported public generation, not custom narrowed policy safety or native gameplay.',
    }
    result['valid_pool'] = sorted(VALID_ENEMY_COPY_ABILITIES)
    result['ungated_pool_abilities'] = sorted(set(VALID_ENEMY_COPY_ABILITIES) - set(GATEABLE_ENEMY_COPY_ABILITIES))
    result['capability_providers'] = {key: sorted(values) for key, values in CAPABILITY_ABILITIES.items()}
    sources: dict[str, list[dict[str, str | bool | list[str]]]] = {}
    rows: list[dict[str, Any]] = []
    for target in _room_catalog()[0]:
        for witness in target['graphs']:
            for keys in (False, True):
                graph = room_traversal_graph(target['id'], witness, keys)
                source_ids = set()
                for source in graph.placements:
                    assert source.identity is not None
                    key = source.source_key + '@' + source.identity
                    source_ids.add(key)
                    variant: dict[str, str | bool | list[str]] = {
                        'source_key': source.source_key, 'identity': source.identity,
                        'renewable': source.renewable, 'documented_retry': bool(source.retry_evidence)}
                    if source.native_grants:
                        variant['native_grants'] = list(source.native_grants)
                    if variant not in sources.setdefault(key, []):
                        sources[key].append(variant)
                routes = []
                for route in graph.routes:
                    if not route.capability:
                        continue
                    allowed = (CAPABILITY_ABILITIES[route.capability]
                               if route.allowed_abilities is None else route.allowed_abilities)
                    routes.append({'from': route.source, 'to': route.target, 'capability': route.capability,
                                   'water_state': route.water_state, 'allowed_abilities': sorted(allowed),
                                   'beam_provider': attack_provider('Beam', route.water_state),
                                   'beam_accepted': attack_provider('Beam', route.water_state) in allowed,
                                   'normal_accepted': attack_provider('Normal', route.water_state) in allowed,
                                   'recover_dropped_ability': route.recover_dropped_ability})
                rows.append({'target': target['id'], 'witness': witness, 'area_keys': keys,
                             'source_ids': sorted(source_ids), 'capability_routes': routes,
                             'target_source_condition': target.get('requires_guaranteed_source'),
                             'target_source_alternatives': target.get('requires_any_guaranteed_source'),
                             'graph_source_condition': (list(graph.required_guaranteed_source)
                                                        if graph.required_guaranteed_source else None),
                             'equipment_routes': [
                                 {'from': route.source, 'to': route.target,
                                  'required_equipment': sorted(route.required_equipment)}
                                 for route in graph.routes if route.required_equipment is not None]})
    rows.sort(key=lambda row: (row['target'], row['witness'], row['area_keys']))
    result.update(witnesses=len(rows) // 2, variants=len(rows), sources=sources, graphs=rows)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = build_catalog()
    with args.output.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write('\n')


if __name__ == '__main__':
    main()
