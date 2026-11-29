"""Strict reversible projection of the accepted Green138 Normal candidate.

This graph pin identifies candidate bytes, not native acceptance. Historical
Spark evidence and catalog pins remain unchanged and checked independently.
"""
from copy import deepcopy
import hashlib
import json
from typing import Any

NORMAL_GRAPH_SHA256 = 'eda0fa78a061e1cc1c83da9c20be589da4e8c30ebb7de28d0ac817595afbfe7f'


def before_green138(target: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(target)
    if result['id'] != 'bomb_138_green':
        return result
    assert 'requires_guaranteed_source' not in result
    assert 'requires_any_guaranteed_source' not in result
    assert set(result['graphs']) == {'upper_left_entry', 'upper_left_normal_slide'}
    graph = result['graphs'].pop('upper_left_normal_slide')
    assert hashlib.sha256(json.dumps(graph, sort_keys=True, separators=(',', ':')).encode()).hexdigest() == (
        NORMAL_GRAPH_SHA256)
    condition = {'source_key': 'SPARKY', 'ability': 'Spark'}
    assert result['graphs']['upper_left_entry'].pop('requires_guaranteed_source') == condition
    result['requires_guaranteed_source'] = condition
    return result
