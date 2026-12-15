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


# Native Batafire replay changed only these three precise annotations.
_BATAFIRE_EVIDENCE = [('routes',
  0,
  'evidence',
  'dev-docs/ordinary-176-burning-acceptance.json entry_approach and arena_release_contract: actual175 '
  'door0x880934 arrives456,40.996; Normal controller descent reaches actual Batafire floor184.652,616.996. '
  'Existing ordinary miniboss-combat assumption defeats Batafire; native shared state slot1 deletes '
  'scroll-lock0x8BAEBC and restores boundaries. Actual defeat is source-established, not a completed '
  'controller replay.',
  'dev-docs/ordinary-176-burning-acceptance.json entry_approach and arena_release_contract: actual175 '
  'door0x880934 arrives456,40.996; Normal controller descent reaches actual Batafire floor184.652,616.996. '
  'Existing ordinary miniboss-combat assumption defeats Batafire; native shared state slot1 deletes '
  'scroll-lock0x8BAEBC and restores boundaries. The separate native_defeat_and_swallow_replay defeats '
  'actual Batafire after a lower-n176 startup, using local Beam and a P1 hurt guard for combat; it is not '
  'a continuous n175-to-Beam replay.'),
 ('routes',
  2,
  'evidence',
  'dev-docs/ordinary-176-burning-acceptance.json Physical fixture replaces Batafire with a Burning essence '
  'and relocates only the scroll lock to simulate source-proven post-defeat release. No terrain, attack or '
  'chest edits; no actual acquisition or other provider proof.',
  'dev-docs/ordinary-176-burning-acceptance.json The historical isolated fixture simulated post-defeat '
  'release. The separate native_defeat_and_swallow_replay uses the actual defeated Batafire without an '
  'essence or scroll-lock replacement, and the hurt guard is off during the F5 and chest sequence. Native '
  'flag only; no AP acknowledgment or other provider proof.'),
 ('sources',
  0,
  'acquisition_evidence',
  'dev-docs/ordinary-176-burning-acceptance.json native_source_contract: actual type0x3B at40,544, '
  'table0x351BD6=Burning3; shared defeated-miniboss inhale/swallow mechanism under actual source policy. '
  'Normal entry and capture-to-launch floor/slopes precede F5. Ordinary boss-combat assumption, not a full '
  'defeat/acquisition replay.',
  'dev-docs/ordinary-176-burning-acceptance.json native_source_contract: actual type0x3B at40,544, '
  'table0x351BD6=Burning3; shared defeated-miniboss inhale/swallow mechanism under actual source policy. '
  'Normal entry and capture-to-launch floor/slopes precede F5. The separate '
  'native_defeat_and_swallow_replay witnesses actual defeated-body inhale and Burning with a P1 hurt '
  'guard; no randomized or One-Hit grant was tested.')]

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
        reqs = placement.get('requirements')
        if reqs and 'Copy Ability Room' in reqs:
            placement['requirements'] = frozenset(
                'Copy Ability Room Access' if item == 'Copy Ability Room' else item
                for item in reqs
            )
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
    if (target, witness) == ('metal_176_goal2_drink', 'local'):
        for kind, index, key, historical, current in _BATAFIRE_EVIDENCE:
            assert result[kind][index][key] == current
            result[kind][index][key] = historical
    if (target, witness) == ('fuse_126', 'local'):
        assert result['routes'][0]['evidence'] == ACCEPTED_FUSE_EVIDENCE
        result['routes'][0]['evidence'] = HISTORICAL_FUSE_EVIDENCE
    return result


def historical_main_source_set(payload: dict[str, Any], key: str) -> dict[str, Any]:
    """Reverse only the Issue #1150 Copy Ability Room item rename on frozen source_sets."""
    result = deepcopy(payload)
    if key == 'statues_970':
        assert result['items'] == ['Copy Ability Room']
        result['items'] = ['Copy Ability Room Access']
    return result
