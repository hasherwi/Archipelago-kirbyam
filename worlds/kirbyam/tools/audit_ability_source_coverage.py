"""Report inventory and witness gaps without declaring unproved routes impossible."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def audit(inventory: dict, rooms: dict, *, include_references: bool = False) -> dict:
    references = []
    compact_requirements = []
    scoped_targets = []

    def walk(value, path):
        if isinstance(value, dict):
            if 'inventory_id' in value:
                references.append({'path': path, 'inventory_id': value['inventory_id']})
            for identity in value.get('inventory_alternatives', []):
                references.append({'path': path, 'inventory_id': identity,
                                   'exclusive_alternative': True})
            if 'graphs' in value and (
                'requires_guaranteed_source' in value or 'requires_any_guaranteed_source' in value
            ):
                scoped_targets.append({'id': value['id'], 'fail_closed': value.get('fail_closed', False)})
            for key, child in value.items():
                walk(child, f'{path}/{key}')
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f'{path}/{index}')
        elif isinstance(value, str) and value in {
            'CanCutRopes', 'CanBreakBlocks', 'CanUseMini', 'CanLightFuses', 'CanPoundPegs',
            'can_break_block', 'can_cut_ropes', 'can_use_mini', 'can_light_fuses', 'can_pound_pegs',
            'can_break_floating_block', 'can_break_metal', 'can_break_metal_throw',
            'can_climb', 'can_fly', 'can_swim', 'can_wheel', 'can_mirra',
            'can_hit_far_switch', 'can_get_rr_map_chest',
        }:
            compact_requirements.append({'path': path, 'token': value})

    walk(rooms, 'rooms')
    references.extend({'witness_identity': key, 'inventory_id': value}
                      for key, value in inventory['reviewed_bindings'].items())
    known = {p['id'] for p in inventory['placements'] + inventory['generated_statue_slots']
             + inventory.get('spawner_outputs', []) + inventory.get('encounter_sources', [])}
    referenced = {row['inventory_id'] for row in references}
    bound = known & referenced
    relevant = [p for p in inventory['placements'] if p['source_type'] != 'other_object']
    return {
        **({'inventory_references': references} if include_references else {}),
        'version': 1, 'issue': 1114, 'complete': False,
        'native_rooms': len(inventory['rooms']),
        'declared_ap_regions': len(inventory.get('ap_region_inventory', [])),
        'unmapped_ap_regions': [row['region'] for row in inventory.get('ap_region_inventory', [])
                               if row['mapping_evidence'] == 'unresolved'],
        'unused_native_room_slots': sum(r['unused_room_slot'] for r in inventory['rooms']),
        'empty_static_records': sum(not r['placements'] for r in inventory['rooms']),
        'static_placements': len(inventory['placements']),
        'static_types': dict(sorted(Counter(p['source_type'] for p in inventory['placements']).items())),
        'unknown_inventory_references': sorted(referenced - known),
        'reviewed_inventory_references': len(references), 'distinct_referenced_placements': len(bound),
        'unbound_source_or_encounter_placements': [p['id'] for p in relevant if p['id'] not in bound],
        'encounter_controller_call_pairs': len(inventory['encounter_calls']),
        'distinct_encounter_call_sites': len({row.get('evidence') for row in inventory['encounter_calls']
                                            if row.get('evidence')}),
        'known_dynamic_grant_types': len(inventory['dynamic_grant_types']),
        'generated_statue_slots': len(inventory['generated_statue_slots']),
        'object_spawner_outputs': len(inventory['spawner_outputs']),
        'encounter_source_candidates': len(inventory.get('encounter_sources', [])),
        'compact_requirements_requiring_target_context_review': compact_requirements,
        'policy_scoped_targets': scoped_targets,
        'blockers': [
            'Static presence is complete; acquisition compartments, spawn-state predicates and carry routes are not.',
            ('Encounter call sites are candidates, not a complete dynamic call graph; '
             'indirect helpers, phase-specific branches and lifetime prerequisites need review.'),
            ('Object-spawner output types are decoded; their acquisition/lifetime and routes to the two native '
             'random-statue slots remain unresolved.'),
            ('Legacy ability tokens and policy-scoped fallbacks remain; closing them needs accepted source routes '
             'or established Normal alternatives, not blanket rejection.'),
        ],
    }


def acquisition_backlog(inventory: dict, report: dict) -> dict:
    """Index unbound source candidates by native room, not AP compartment."""
    # Explicit and legacy references both count, including all alternatives.
    referenced = {reference['inventory_id'] for reference in report['inventory_references']}
    aliases = {}
    for region in inventory.get('ap_region_inventory', []):
        for native_room in region.get('native_rooms', []):
            aliases.setdefault(native_room, set()).add(region['region'])

    by_room = {}
    counts = Counter()
    outside_adventure = 0
    for kind in ('placements', 'generated_statue_slots', 'spawner_outputs', 'encounter_sources'):
        for row in inventory.get(kind, []):
            identity = row['id']
            if identity in referenced:
                continue
            if not (row.get('source_key') or row.get('possible_source_keys')
                    or row.get('native_grant_states') or row.get('native_grant') not in (None, 'Normal')):
                continue
            if row.get('world_access', {}).get('status') == 'outside_adventure':
                outside_adventure += 1
                continue
            room = row['native_room']
            counts[kind] += 1
            by_room.setdefault(room, []).append({
                'id': identity, 'inventory_kind': kind, 'source_type': row['source_type'],
                'native_grant': row.get('native_grant'), 'source_key': row.get('source_key'),
                'possible_source_keys': row.get('possible_source_keys', []),
                'has_phase_dependent_grant': bool(row.get('native_grant_states')),
            })
    return {
        'version': 1,
        'scope': 'Unbound, potentially granting physical records. Not accessible sources or proven routes.',
        'outside_adventure_candidates_omitted': outside_adventure,
        'candidate_counts_by_inventory_kind': dict(sorted(counts.items())),
        'rooms': [
            {'native_room': room, 'candidate_ap_regions': sorted(aliases.get(room, ())),
             'sources': sorted(by_room[room], key=lambda row: row['id'])}
            for room in sorted(by_room)
        ],
    }


def source_grant_summary(row: dict, resolver=None) -> str:
    """Describe a source independently of route access or acquired permissions."""
    native = row.get('native_grant')
    stock = native if native is not None else 'Unknown'
    if row.get('native_grant_states'):
        stock += ' (phase-dependent; see inventory)'
    if row.get('possible_source_keys'):
        stock = 'Conditional native slot choice, not a fixed grant'
    if resolver is None or not row.get('source_key'):
        return stock
    return f'{stock}; {_seed_grant_summary(row, resolver)}'


def _seed_grant_summary(row: dict, resolver) -> str:
    try:
        native_states = tuple(row.get('native_grant_states', {}).get('options', ()))
        grant = resolver.grant(row['source_key'], lambda _: True, native_states, native_room=row['native_room'])
    except KeyError:
        return 'seed grant not resolved'
    if grant.randomized:
        pool = ', '.join(sorted(grant.abilities))
        live = f'eligible live pool: {pool}' if pool else 'no eligible copy result'
        if grant.can_fail:
            live += ' (Normal possible)'
        return live
    if native_states and grant.abilities != grant.guaranteed:
        return f'conditional seed results: {", ".join(sorted(grant.abilities))}'
    if grant.guaranteed:
        return f'fixed seed result: {", ".join(sorted(grant.guaranteed))}'
    return 'no fixed copy result'

def _encounter_copy_summary(audit_row: dict) -> str:
    status = audit_row.get('swallow_status')
    if status == 'not_swallowable':
        return 'Cannot be swallowed'
    if status != 'swallowable':
        return 'Unknown swallow/copy result'
    if audit_row.get('copy_result') == 'random':
        return 'Swallowable; random vanilla copy (roulette)'
    return f"Swallowable; vanilla copy: {audit_row['vanilla_copy']}"


def _source_side(row: dict) -> str:
    review = row.get('reviewed_source_compartment')
    if review is None:
        return 'unknown side'
    return f"{review['compartment']}; {review['gate_side']} ({review['evidence']})"


def _encounter_copy_audit(row: dict, enemies: dict) -> dict:
    kind = enemies.get(row.get('encounter_copy_audit_key'), {})
    return next((entry for entry in kind.get('encounter_copy_audit', ())
                 if entry['native_type'] == row['type_id']), {})


DARK_MIND_TERMINAL_ROOMS = frozenset({909, 910, 911, 912, 913, 914, 915, 916, 918, 919})


_READINESS_ACTIONS = {
    'bounded_acquisition': 'Extend the exact physical witness; do not generalize its fixture.',
    'linked_witness_review': 'Verify this branch; a graph reference (including an alternative) is not acquisition proof.',
    'acquisition_check': 'Test the recorded attack branch, side, acquisition and retry separately.',
    'trigger_review': 'Identify the exact trigger and branch before controller testing.',
    'copy_review': 'Verify the native swallow and copy result before prioritizing acquisition.',
    'roulette': 'Treat a native roulette result separately from any fixed grant.',
    'normal_only': 'No vanilla ability; only reconsider under an explicit compatible seed policy.',
    'terminal_encounter': (
        'Dark Mind finale boss-rush encounter; abilities cannot carry back into Adventure.'
    ),
    'not_swallowable': 'Do not queue as an ability acquisition.',
    'outside_adventure': 'Keep outside Adventure, even when a bounded fixture exists.',
}


def encounter_readiness(inventory: dict, report: dict, enemies: dict) -> dict:
    """Derive a review queue, not a route or evidence of accessible sources."""
    references: dict[str, list[dict]] = {}
    for reference in report['inventory_references']:
        references.setdefault(reference['inventory_id'], []).append(
            {key: value for key, value in reference.items() if key != 'inventory_id'})
    parents = {row['id']: row for row in inventory['placements'] + inventory.get('spawner_outputs', [])}
    groups: dict[str, list[dict]] = {key: [] for key in _READINESS_ACTIONS}
    for row in sorted(inventory.get('encounter_sources', ()), key=lambda entry: entry['id']):
        identity = row['id']
        parent_id = row.get('parent_placement')
        parent = parents.get(parent_id, {})
        native_room = parent.get('native_room', row.get('native_room'))
        contract = row.get('native_contract', {})
        phase = row.get('native_phase_selection', {})
        group = row.get('exclusive_generation_group', {})
        bounded = row.get('bounded_native_evidence')
        side = row.get('reviewed_source_compartment')
        copy = _encounter_copy_audit(row, enemies)
        swallow = copy.get('swallow_status', 'unknown')
        vanilla = copy.get('vanilla_copy')
        copy_kind = copy.get('copy_result', 'unknown')
        trigger = contract.get('activation') or contract.get('attack_selection')
        branch = contract.get('branch') or group.get('selection') or phase.get('selection') or contract.get('selection')
        exact_references = references.get(identity, [])
        outside = any(entry.get('world_access', {}).get('status') == 'outside_adventure'
                      for entry in (row, parent))
        if outside:
            priority = 'outside_adventure'
        elif swallow == 'not_swallowable':
            priority = 'not_swallowable'
        elif bounded:
            priority = 'bounded_acquisition'
        elif exact_references:
            priority = 'linked_witness_review'
        elif copy_kind == 'random':
            priority = 'roulette'
        elif swallow == 'swallowable' and vanilla == 'Normal':
            priority = 'normal_only'
        elif native_room in DARK_MIND_TERMINAL_ROOMS:
            priority = 'terminal_encounter'
        elif swallow != 'swallowable' or not vanilla:
            priority = 'copy_review'
        elif not trigger or not branch:
            priority = 'trigger_review'
        else:
            priority = 'acquisition_check'
        groups[priority].append({
            'id': identity,
            'parent_id': parent_id,
            'native_room': native_room,
            'native_name': row['native_name'],
            'callsite': row.get('generation', {}).get('callsite'),
            'trigger': trigger,
            'branch': branch,
            'phase': copy.get('phase') or row.get('native_grant_states', {}).get('state_selection'),
            'exclusive_spawn_group': group.get('id'),
            'world_access_status': 'outside_adventure' if outside else 'not_marked_outside_adventure',
            'world_carry_out': (not outside) and (native_room not in DARK_MIND_TERMINAL_ROOMS),
            'swallow_status': swallow,
            'vanilla_copy_status': copy_kind,
            'vanilla_copy': vanilla,
            'native_state_copy_candidates': row.get('native_grant_states', {}).get('options', []),
            'side_status': 'reviewed' if side else 'bounded_fixture' if bounded else 'unknown',
            'acquisition_status': 'bounded_fixture' if bounded else 'unresolved',
            'acquisition_evidence': bounded,
            'repeatability_status': row.get('repeatability', 'unresolved'),
            'exact_witness_references': exact_references,
        })
    return {
        'version': 1,
        'scope': 'Evidence triage only. A catalog call, child grant, or linked witness does not establish a usable route.',
        'priorities': [{'category': key, 'next_action': action,
                        'count': len(groups[key]), 'candidates': groups[key]}
                       for key, action in _READINESS_ACTIONS.items()],
    }


def _readiness_summary(readiness: dict) -> list[str]:
    lines = ['## Encounter evidence priorities', '', readiness['scope'], '']
    for group in readiness['priorities']:
        if not group['count']:
            continue
        category = group['category']
        lines.append(f"- **{category.replace('_', ' ')} ({group['count']})**: {group['next_action']}")
        if category in {'bounded_acquisition', 'linked_witness_review', 'acquisition_check'}:
            for row in group['candidates']:
                if row['vanilla_copy'] is not None:
                    copy = f" (stock {row['vanilla_copy']})"
                else:
                    copy = ''
                lines.append(f"  - `{row['id']}`{copy}")
    return [*lines, '']


def _encounter_line(row: dict, enemies: dict, resolver=None) -> str:
    audit_row = _encounter_copy_audit(row, enemies)
    contract = row.get('native_contract', {})
    generation = row.get('generation', {})
    phase = row.get('native_phase_selection', {})
    states = row.get('native_grant_states', {})
    details = [f"call site: `{generation['callsite']}`" if generation.get('callsite') else 'unknown call site']
    for label, value in (
        ('trigger', contract.get('activation') or contract.get('attack_selection')),
        ('constructor', contract.get('generation_function')),
        ('branch', contract.get('branch')),
        ('phase', audit_row.get('phase') or states.get('state_selection')),
        ('selection', phase.get('selection') or contract.get('selection')),
    ):
        if value:
            details.append(f'{label}: {value}')
    if 'candidate_possible_when_mode_flag4_clear' in phase:
        possible = phase['candidate_possible_when_mode_flag4_clear']
        details.append(f"candidate with mode flag 4 clear: {'possible' if possible else 'not selected'}")
    results = states.get('options', ())
    if results:
        details.append(f"documented native-state copy possibilities: {', '.join(results)}")
    details.append(_encounter_copy_summary(audit_row))
    if not audit_row and row.get('native_grant') is not None:
        details.append(f"native table value: {row['native_grant']} (not an acquisition result)")
    if resolver is not None and audit_row.get('swallow_status') == 'swallowable' and row.get('source_key'):
        details.append(_seed_grant_summary(row, resolver))
    group = row.get('exclusive_generation_group')
    if group is not None:
        details.append(f"exclusive spawn group: `{group['id']}`")
    details.extend((_source_side(row), 'acquisition unproven'))
    outside = ' [outside Adventure]' if row.get('world_access', {}).get('status') == 'outside_adventure' else ''
    return f"- `{row['id']}` `{row['native_name']}`: {'; '.join(details)}.{outside}"


def room_source_review(inventory: dict, resolver=None, *, enemies: dict | None = None,
                       readiness: dict | None = None) -> str:
    """Render static sources and conditional encounter outputs without granting access."""
    if enemies is None:
        enemies = json.loads((ROOT / 'data/enemies.json').read_text(encoding='utf-8'))
    by_room: dict[int, list[dict]] = {}
    body_kinds = {'miniboss', 'boss'}
    kinds = {'enemy', 'statue', 'random_statue', 'master_stand'} | body_kinds
    spawned_bodies = [row for row in inventory.get('spawner_outputs', []) if row['source_type'] in body_kinds]
    for row in inventory['placements'] + inventory.get('generated_statue_slots', []) + spawned_bodies:
        if row['source_type'] in kinds:
            by_room.setdefault(row['native_room'], []).append(row)
    parents = {row['id']: row for row in inventory['placements'] + inventory.get('spawner_outputs', [])}
    encounters: dict[int | None, dict[str | None, list[dict]]] = {}
    for row in inventory.get('encounter_sources', []):
        identity = row.get('parent_placement')
        parent = parents.get(identity, {})
        native_room = parent.get('native_room', row.get('native_room'))
        encounters.setdefault(native_room, {}).setdefault(identity, []).append(row)
    lines = [
        '# KirbyAM physical ability-source review',
        '',
        'Inventory evidence only. No route, source access, carried ability or check is granted.',
        'Unknown means that the relevant physical side or copy evidence has not been reviewed.',
        'Seed results are before permission and unlock filtering. Live pools are possibilities, not guarantees.',
        'Encounter children (including projectiles and spawned enemies) are separate from parent bodies.',
        'A native call does not establish activation, allocation, acquisition, repeatability or route logic.',
        'Rooms with no listed source records are omitted.',
        '',
    ]
    if resolver is not None:
        lines.extend([f"Copy policy mode: {resolver.mode}; seed: {resolver.policy.get('seed', 'not randomized')}.", ''])
    reviewed_count = sum('reviewed_source_compartment' in row for rows in by_room.values() for row in rows)
    lines += [f'{reviewed_count} reviewed physical sides; '
              f'{sum(map(len, by_room.values())) - reviewed_count} unknown.',
              f"{len(inventory.get('encounter_sources', []))} conditional encounter output candidates.", '']
    if readiness is not None:
        lines += _readiness_summary(readiness)
    spawned_body_ids = {row['id'] for row in spawned_bodies}
    rooms = by_room.keys() | encounters.keys()
    for native_room in sorted(rooms, key=lambda room: (room is None, room if room is not None else 0)):
        title = f'Native room {native_room}' if native_room is not None else 'Unknown native room'
        lines += [f'## {title}', '']
        for row in sorted(by_room.get(native_room, ()), key=lambda r: r['id']):
            source = row.get('source_key') or row['source_type']
            grant = source_grant_summary(row, resolver)
            side = _source_side(row)
            outside = ' [outside Adventure]' if row.get('world_access', {}).get('status') == 'outside_adventure' else ''
            if row['source_type'] in body_kinds:
                source = row['native_name']
                audit = enemies.get(row.get('parent_copy_audit_key'), {}).get('parent_copy_audit', {})
                context = 'spawned parent body' if row['id'] in spawned_body_ids else 'parent body'
                grant = f'{context}: {_encounter_copy_summary(audit)}'
                if audit.get('when'):
                    grant += f" ({audit['when'].replace('_', ' ')})"
                if resolver is not None and audit.get('swallow_status') == 'swallowable' and row.get('source_key'):
                    grant += f'; {_seed_grant_summary(row, resolver)}'
            lines.append(f"- `{row['id']}` `{source}`: {grant}; {side}.{outside}")
        lines.append('')
        for identity, rows in sorted(encounters.get(native_room, {}).items(), key=lambda group: group[0] or ''):
            parent = parents.get(identity)
            label = f"`{identity}`" if identity is not None else 'unknown identity'
            if parent is not None:
                label = f"`{parent['native_name']}` {label}"
            else:
                label += ' (parent not resolved)'
            lines += [f'### Encounter outputs from {label}', '']
            lines.extend(_encounter_line(row, enemies, resolver) for row in sorted(rows, key=lambda row: row['id']))
            lines.append('')
    return '\n'.join(lines)


def slot_source_policy(slot: dict):
    """Use the production resolver for a single supplied, already-generated slot."""
    raw = slot.get('enemy_copy_ability_policy')
    statues = slot.get('ability_randomization_statues')
    if not isinstance(raw, dict) or type(statues) not in (bool, int) or statues not in (0, 1):
        raise ValueError('Expected one KirbyAM slot_data object with a complete copy policy and statue toggle')
    from worlds.kirbyam.traversal import SourcePolicy

    return SourcePolicy(raw, include_statues=bool(statues))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--acquisition-backlog', type=Path,
                        help='Also write unbound potential source records grouped by native room.')
    parser.add_argument('--room-source-review', type=Path,
                        help='Write a human-readable static and encounter source inventory by native room.')
    parser.add_argument('--encounter-readiness', type=Path,
                        help='Write prioritized encounter evidence and exact witness references as JSON.')
    parser.add_argument('--slot-policy', type=Path,
                        help='Optional single generated KirbyAM slot_data JSON for the room review.')
    args = parser.parse_args()
    if args.slot_policy is not None and args.room_source_review is None:
        parser.error('--slot-policy requires --room-source-review')
    inventory = json.loads((ROOT / 'data/ability_source_inventory.json').read_text(encoding='utf-8'))
    wants_readiness = args.encounter_readiness is not None or args.room_source_review is not None
    result = audit(inventory, json.loads((ROOT / 'data/regions/rooms.json').read_text(encoding='utf-8')),
                   include_references=args.acquisition_backlog is not None or wants_readiness)
    enemies = json.loads((ROOT / 'data/enemies.json').read_text(encoding='utf-8')) if wants_readiness else None
    readiness = encounter_readiness(inventory, result, enemies) if enemies is not None else None
    if args.encounter_readiness is not None:
        args.encounter_readiness.write_text(json.dumps(readiness, indent=2) + '\n', encoding='utf-8')
    if args.acquisition_backlog is not None:
        backlog = acquisition_backlog(inventory, result)
        args.acquisition_backlog.write_text(json.dumps(backlog, indent=2) + '\n')
    result.pop('inventory_references', None)
    if args.room_source_review is not None:
        resolver = None
        if args.slot_policy is not None:
            import os
            import sys
            import unittest  # enables the scoped world loader
            sys.path.insert(0, str(ROOT.parents[1]))
            os.environ['AP_TEST_WORLDS'] = 'kirbyam'
            import ModuleUpdate
            ModuleUpdate.update_ran = True  # this report does not install dependencies
            slot = json.loads(args.slot_policy.read_text(encoding='utf-8'))
            if not isinstance(slot, dict):
                parser.error('--slot-policy must contain one KirbyAM slot_data object')
            resolver = slot_source_policy(slot)
        args.room_source_review.write_text(room_source_review(inventory, resolver, enemies=enemies,
                                                            readiness=readiness), encoding='utf-8')
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(f"{result['reviewed_inventory_references']} references, "
          f"{result['distinct_referenced_placements']} distinct placements; issue remains incomplete")


if __name__ == '__main__':
    main()
