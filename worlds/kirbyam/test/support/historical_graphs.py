"""Strict projections for pinned pre-union main graph fingerprints.

Added compiled fields are checked before projecting the old shape.
The825 singleton is a reviewed semantic refinement, not byte identity. Raw
physical hashes additionally account for one exact accepted documentation edit.
"""
from copy import deepcopy
from dataclasses import asdict
from typing import Any

from ...traversal import TraversalGraph

FUSE_PREFIX = (
    "Ignite 0x88b950c at 72,88, then enter paired cannon 0x88b94e8 to native570 spawn6,1. "
    "This is one timed use, not a permanent opened event. "
)
HISTORICAL_FUSE_EVIDENCE = FUSE_PREFIX + (
    "Crash can ignite the fuse, but its cannon-entry timing is not yet a reviewed traversal witness."
)
ACCEPTED_FUSE_EVIDENCE = FUSE_PREFIX + (
    "The separately bounded lower_entry_crash graph models finite Crash ignition and cannon entry."
)


# Documented ladder annotations added after the original witness hashes.
LADDER_EDGES = {
    ("metal_557_goal1_tomato:entry", "metal_557_goal1_tomato:arena"),
    ("metal_708:740_hub_arrival", "metal_708:upper_left_arrival"),
    ("metal_205:210_upper", "metal_205:defeated_bonkers_arena"),
}


_DIRECT_WHEEL_EDGE = {
    "from": "step1", "to": "chest",
    "evidence": "docs/traversal-logic.md#direct-stock-wheelie-route", "capability": "wheel_race",
}


def without_direct_wheel_edge(payload: dict[str, Any]) -> dict[str, Any]:
    """Remove only the independently tested direct arrival from pre-proof pins."""
    result = deepcopy(payload)
    assert result["routes"].pop() == _DIRECT_WHEEL_EDGE
    return result


def historical_main_compiled(graph: TraversalGraph, target: str, witness: str) -> dict[str, Any]:
    """Call only for identities enumerated by the historical main fixtures."""
    payload = asdict(graph)
    expected = ('MR_FROSTY', 'Ice') if (target, witness) == ('frozen_825_sound_effects', 'local') else None
    assert payload['required_guaranteed_source'] == expected
    del payload['required_guaranteed_source']
    assert payload.pop('requires_fixed_grant') is False
    if (target, witness) == ('wheel_108_chest', 'local'):
        routes = payload['routes']
        assert routes[-1] == {**routes[-2], 'source': 'step1'}
        payload['routes'] = routes[:-1]
    for route in payload['routes']:
        assert route['required_equipment'] is None
        del route['required_equipment']
        edge = (route["source"], route["target"])
        assert route.pop("movement") == ("ladder" if edge in LADDER_EDGES else None)
        assert route.pop('loses_equipment') is False
        assert route.pop('ends_lifetimes') == frozenset()
        assert route.pop('revives_lifetimes') == frozenset()
        assert route.pop('activates_lifetimes') == frozenset()
    for placement in payload['placements']:
        assert placement.pop('lifetime') is None
        assert placement.pop('source_choices') == ()
        assert placement.pop('room_reset_respawns') is True
        assert placement.pop('native_grants') == ()
    for start in payload['starts']:
        assert start.pop('expired') == frozenset()
        assert start.pop('carried_room_transitions') == 0
        assert start.pop('active') == frozenset()
    return payload


def historical_main_raw(payload: dict[str, Any], target: str, witness: str) -> dict[str, Any]:
    """Keep every physical field except explicitly reviewed additions."""
    result = (without_direct_wheel_edge(payload) if (target, witness) == ('wheel_108_chest', 'local')
              else deepcopy(payload))
    for route in result.get("routes", ()):
        if (route["from"], route["to"]) in LADDER_EDGES:
            assert route.pop("movement") == "ladder"
    if (target, witness) == ('frozen_825_sound_effects', 'local'):
        assert result.get('requires_guaranteed_source') == {'source_key': 'MR_FROSTY', 'ability': 'Ice'}
        del result['requires_guaranteed_source']
    if (target, witness) == ('fuse_126', 'local'):
        assert result['routes'][0]['evidence'] == ACCEPTED_FUSE_EVIDENCE
        result['routes'][0]['evidence'] = HISTORICAL_FUSE_EVIDENCE
    return result
