"""Common physical source facts; inventory presence is never an access rule."""
from __future__ import annotations

import json
import pkgutil
import re
from functools import lru_cache
from typing import Any, Mapping

from .enemy_ability_data import (
    ENCOUNTER_OUTPUT_COPY_AUDITS, ENCOUNTER_PARENT_COPY_AUDITS, NATIVE_PARENT_COPY_AUDIT_KEYS,
    EncounterOutputCopyAudit, EncounterParentCopyAudit,
)


@lru_cache(maxsize=1)
def _inventory_payload() -> dict[str, Any]:
    raw = pkgutil.get_data(__name__, 'data/ability_source_inventory.json')
    if raw is None:
        raise FileNotFoundError('Missing physical ability source inventory')
    payload = json.loads(raw)
    if payload.get('version') != 1:
        raise ValueError('Unsupported physical ability source inventory')
    return payload


def parent_copy_audit_for_placement(placement: Mapping[str, Any]) -> EncounterParentCopyAudit | None:
    """Resolve parent facts without admitting the body or its children as routes."""
    key = placement.get("parent_copy_audit_key")
    parent = placement.get("source_type") in ("boss", "miniboss")
    native_type = placement.get("type_id")
    expected = NATIVE_PARENT_COPY_AUDIT_KEYS.get(native_type) if parent and type(native_type) is int else None
    if key != expected or (parent and expected is None):
        raise ValueError(f"Encounter parent copy audit mismatch: {placement.get('id')}")
    if key is None:
        return None
    audit = ENCOUNTER_PARENT_COPY_AUDITS[key]
    if (placement.get("type_id"), placement.get("native_name")) not in audit.native_types:
        raise ValueError(f"Encounter parent copy audit native name mismatch: {placement.get('id')}")
    if placement.get("source_type") == "boss" and (
            placement.get("source_key") is not None or placement.get("native_grant") is not None):
        raise ValueError(f"Boss parent audit cannot introduce a runtime grant: {placement.get('id')}")
    return audit


def encounter_copy_audit_for_placement(placement: Mapping[str, Any]) -> EncounterOutputCopyAudit | None:
    """Resolve output facts only for this native child, never its encounter parent."""
    key = placement.get("encounter_copy_audit_key")
    child = placement.get("source_type") == "encounter_spawn"
    native_type = placement.get("type_id")
    expected = ENCOUNTER_OUTPUT_COPY_AUDITS.get(native_type) if child and type(native_type) is int else None
    if expected is None and key is None:
        return None
    if expected is None or key != expected[0]:
        raise ValueError(f"Encounter output copy audit mismatch: {placement.get('id')}")
    audit = expected[1]
    if (placement.get("logic") != "advanced" or placement.get("native_name") != audit.native_name
            or (audit.copy_result == "fixed" and placement.get("native_grant") != audit.vanilla_copy)
            or (audit.copy_result == "random" and placement.get("native_grant") != "Wait")):
        raise ValueError(f"Encounter output copy audit disagrees with native facts: {placement.get('id')}")
    return audit


def _validate_encounter_links(payload: Mapping[str, Any], records: Mapping[str, Mapping[str, Any]]) -> None:
    """Validate the root/call/output join without treating it as a spawn guarantee."""
    calls = {(row['controller_type'], row['evidence']): row for row in payload['encounter_calls']}
    if len(calls) != len(payload['encounter_calls']):
        raise ValueError('Duplicate native encounter callsite identity')
    expected = set()
    for (controller, callsite), call in calls.items():
        for root_id in call['candidate_root_encounters']:
            parent = records.get(root_id)
            if parent is None or parent['source_type'] not in ('boss', 'miniboss'):
                raise ValueError(f'Unknown or non-encounter root: {root_id}')
            # A call may belong to a spawned controller, not the room's root.
            outputs = call['possible_outputs']
            for output in outputs:
                identity = f"{root_id}/encounter:{controller}/{callsite}/type:{output['type_id']}"
                child = records.get(identity)
                expected.add(identity)
                if (child is None or child['source_type'] != 'encounter_spawn'
                        or child['parent_placement'] != root_id or child['native_room'] != parent['native_room']
                        or child['logic'] != 'advanced'):
                    raise ValueError(f'Encounter source parent/room mismatch: {identity}')
                fields = ('type_id', 'native_name', 'source_key', 'native_grant_id', 'native_grant')
                if any(child[field] != output[field] for field in fields):
                    raise ValueError(f'Encounter source grant/type mismatch: {identity}')
                generation = child['generation']
                if (generation['controller_type'] != controller or generation['callsite'] != callsite
                        or generation['candidate_types'] != [row['type_id'] for row in outputs]):
                    raise ValueError(f'Encounter source callsite mismatch: {identity}')
    if expected != {row['id'] for row in payload['encounter_sources']}:
        raise ValueError('Unexpected physical encounter output(s) outside native call census')

    room_references = set()
    for room in payload['rooms']:
        for identity in room['encounter_sources']:
            if (identity in room_references or identity not in expected
                    or records[identity]['native_room'] != room['native_room']):
                raise ValueError(f'Invalid native room encounter output reference: {identity}')
            room_references.add(identity)
    if room_references != expected:
        raise ValueError('Native room encounter output references are incomplete')


@lru_cache(maxsize=1)
def source_inventory() -> Mapping[str, Mapping[str, Any]]:
    """Load, audit, and index all physical ability sources by ``id``."""
    payload = _inventory_payload()
    records = (payload['placements'] + payload['generated_statue_slots']
               + payload.get('spawner_outputs', []) + payload.get('encounter_sources', []))
    for row in records:
        parent_copy_audit_for_placement(row)
        encounter_copy_audit_for_placement(row)
    result = {row['id']: row for row in records}
    if len(result) != len(records):
        raise ValueError('Duplicate physical ability placement identity')
    _validate_encounter_links(payload, result)
    return result


def generation_instance_suffix(source: Mapping[str, Any]) -> str:
    """Name an explicitly evidenced finite occurrence of a generated prototype."""
    if 'generation_instance' not in source:
        return ''
    instance = source['generation_instance']
    if not isinstance(instance, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', instance) is None:
        raise ValueError('Generated instance requires a simple nonempty identity')
    evidence = source.get('instance_evidence')
    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError('Generated instance requires instance_evidence')
    return '/instance:' + instance


def inventory_alternative_group(source: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Resolve an exhaustive native selection without multiplying its finite supply."""
    if 'inventory_alternatives' not in source:
        return None
    identities = source['inventory_alternatives']
    if (not isinstance(identities, list) or len(identities) < 2
            or any(not isinstance(identity, str) for identity in identities)
            or len(set(identities)) != len(identities) or 'inventory_id' in source):
        raise ValueError('Native alternatives require distinct exhaustive inventory references')
    inventory = source_inventory()
    if any(identity not in inventory for identity in identities):
        raise ValueError('Unknown native alternative inventory reference')
    records = [inventory[identity] for identity in identities]
    if any(record.get('source_type') != 'encounter_spawn' or record.get('logic') != 'advanced'
           for record in records):
        raise ValueError('Native alternatives require Advanced encounter outputs')
    first = records[0]
    group = first.get('exclusive_generation_group')
    if (not group or group.get('outputs_per_call') != 1
            or sorted(identities) != group.get('members')
            or any(record.get('exclusive_generation_group') != group for record in records)):
        raise ValueError('Native alternatives must cover one complete exclusive generation group')
    if any((record.get('native_room'), record.get('parent_placement'), record.get('logic')) !=
           (first['native_room'], first['parent_placement'], first['logic']) for record in records):
        raise ValueError('Native alternatives cannot combine different encounters or rooms')
    if any(record.get('source_key') is None or record.get('native_grant_states') for record in records):
        raise ValueError('Unresolved native alternative grants cannot be selected favorably')
    if not isinstance(source.get('alternatives_acquisition_evidence'), str) or not source['alternatives_acquisition_evidence'].strip():
        raise ValueError('Native alternatives require acquisition evidence for every branch')
    if source.get('renewable'):
        raise ValueError('Exclusive native outputs have no reviewed repeatability contract')
    keys = sorted({record['source_key'] for record in records})
    result = {**first, 'id': group['id']}
    if len(keys) > 1:
        result['source_key'] = None
        result['possible_source_keys'] = keys
    return result


def resolve_inventory_source(source: Mapping[str, Any], native_room: int,
                             *, advanced: bool = False, require_inventory: bool = False) -> dict[str, Any]:
    """Join a reviewed compartment witness to physical facts without adding access.

    Native spawn state, acquisition, renewability and geometry are separate.
    The witness must still supply all those conditions. A catalog row alone
    cannot construct a Placement or justify a retry of a finite random source.
    """
    result = dict(source)
    instance_suffix = generation_instance_suffix(result)
    alternative = inventory_alternative_group(result)
    result.pop('inventory_alternatives', None)
    identity = result.pop('inventory_id', None) if alternative is None else alternative['id']
    if identity is None:
        identity = _inventory_payload()['reviewed_bindings'].get(f"{native_room}:{source.get('id')}")
    if identity is None:
        if instance_suffix:
            raise ValueError('Generated instance requires a physical inventory reference')
        legacy_id = source.get('id')
        if legacy_id is not None and any(
            key.partition(':')[2] == legacy_id for key in _inventory_payload()['reviewed_bindings']
        ):
            raise ValueError(f'Physical ability placement belongs to another room: {legacy_id}')
        if require_inventory:
            from .master_source import CENTRAL_MASTER_SOURCE
            if source.get('source_key') != CENTRAL_MASTER_SOURCE:
                raise ValueError(f"Production ability source requires a physical inventory reference: "
                                 f"room={native_room}, id={source.get('id')}, key={source.get('source_key')}")
        return result  # Isolated solver fixtures and the special Master contract.
    record = source_inventory().get(identity) if alternative is None else alternative
    if record is None:
        raise ValueError(f'Unknown physical ability placement: {identity}')
    if record['native_room'] != native_room:
        raise ValueError(f'Physical ability placement belongs to another room: {identity}')
    if require_inventory and record.get('world_access', {}).get('status') == 'outside_adventure':
        raise ValueError(f'Physical ability placement is outside Adventure: {identity}')
    if instance_suffix and 'parent_placement' not in record:
        raise ValueError('Only a generated prototype can declare generation instances')
    if instance_suffix and record.get('reclaims_destroyed_slots') is False:
        raise ValueError('Non-reclaiming spawner cannot declare additional generation instances')
    if instance_suffix and record.get('source_type') != 'encounter_spawn':
        raise ValueError('Only encounter output prototypes support named generation instances')
    key = record['source_key']
    if key is None:
        choices = record.get('possible_source_keys')
        if not choices:
            raise ValueError(f'Unresolved physical ability grant: {identity}')
        if result.get('source_choices', choices) != choices:
            raise ValueError(f'Native source choices mismatch: {identity}')
        # Retry evidence describes physical repeated contact, not a native
        # selector reroll. SourcePolicy admits a live retry only when ALL
        # fixed choices have the same randomized runtime outcome contract.
        key = choices[0]
        result['source_choices'] = list(choices)
    if 'source_choices' in result and result['source_choices'] != record.get('possible_source_keys'):
        raise ValueError(f'Native source choices mismatch: {identity}')
    if result.get('source_key', key) != key:
        raise ValueError(f'Physical ability placement grant mismatch: {identity}')
    if record['logic'] == 'advanced' and not advanced:
        raise ValueError(f'Encounter source requires Advanced Logic: {identity}')
    if 'parent_placement' in record:
        # Native candidates are not automatically available. A reviewed graph
        # must put activation/branch conditions on its path to this compartment.
        for field in ('generation_evidence', 'lifetime_evidence'):
            if not isinstance(result.get(field), str) or not result[field].strip():
                raise ValueError(f'Generated source requires {field}: {identity}')
        # Generation ownership is not object lifetime: statue controllers die
        # immediately, while their outputs persist. Each output needs an explicit
        # activation and expiry contract; sharing the controller ID was unsound.
        lifetime = record['id'] + instance_suffix
        if result.get('lifetime', lifetime) != lifetime:
            raise ValueError(f'Generated source lifetime mismatch: {identity}')
        if (record.get('configured_child_capacity') == 1
                and record.get('reclaims_destroyed_slots') is False and result.get('renewable')):
            raise ValueError(f'Finite non-reclaiming spawner cannot be renewable: {identity}')
        result['lifetime'] = lifetime
    if 'parent_placement' not in record:
        # A new room slot clears bank0 only. Session/world spawn bits survive;
        # a room-reset edge cannot by itself recreate those finite placements.
        room_reset_respawns = record.get('spawn_conditions', {}).get('state_bank') not in (1, 2)
        if result.get('room_reset_respawns', room_reset_respawns) != room_reset_respawns:
            raise ValueError(f'Physical source room-reset contract mismatch: {identity}')
        if not room_reset_respawns:
            result['room_reset_respawns'] = False
    native_states = record.get('native_grant_states')
    if native_states is not None:
        options = native_states['options']
        requested = result.get('native_grants', options)
        if (not isinstance(requested, list) or not requested
                or any(not isinstance(value, str) for value in requested)
                or len(set(requested)) != len(requested) or not set(requested) <= set(options)):
            raise ValueError(f'Native phase grants must narrow the physical state contract: {identity}')
        if set(requested) != set(options) and not (
                isinstance(result.get('native_grant_evidence'), str) and result['native_grant_evidence'].strip()):
            raise ValueError(f'Native phase selection requires acquisition evidence: {identity}')
        result['native_grants'] = requested
    elif 'native_grants' in result or 'native_grant_evidence' in result:
        raise ValueError(f'Physical source has no native phase grant contract: {identity}')
    result['source_key'] = key
    return result
