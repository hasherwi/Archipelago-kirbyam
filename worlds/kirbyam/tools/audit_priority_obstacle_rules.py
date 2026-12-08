"""Trace compact metal, peg, rope, and fuse declarations to exact solver targets."""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ..conditional_routes import CANDY_FUSE
from ..data import data
from ..rules import (_PENDING_ROOM_ABILITY_REQUIREMENTS, _ROOM_ABILITY_GATE_RULES,
                     normal_movement_satisfies_requirement)
from ..traversal_data import _room_catalog, is_advanced_witness, room_traversal_graph
from .audit_legacy_ability_surfaces import classify, tokens
from .audit_room_topology import DOOR_INVENTORY, build_inventory
from .build_ranged_target_coverage import build_coverage

CANDY_FUSE_FALLBACK = CANDY_FUSE.TARGET

KINDS = {
    "metal": {"can_break_metal", "can_break_metal_throw"},
    "peg": {"can_pound_pegs", "CanPoundPegs"},
    "fuse": {"can_light_fuses", "CanLightFuses"},
    "rope": {"can_cut_ropes", "CanCutRopes"},
}


def _target_identity(row: dict[str, Any]) -> tuple[str, str, str]:
    kind = "exit" if row.get("exit") else "location"
    return row["region"], kind, row[kind]


def _target_name(identity: tuple[str, str, str]) -> str:
    owner, kind, target = identity
    dest = (f"`{target.removeprefix('REGION_')}`" if kind == "exit"
            else f"{data.locations[target].label} ({data.locations[target].location_id})")
    return f"`{owner.removeprefix('REGION_')}` → {dest}"


def _collect_audit_targets() -> tuple[dict[str, dict[tuple[str, str, str], str]], dict[str, list[dict[str, Any]]]]:
    all_targets, _, _ = _room_catalog()
    compact: dict[str, dict[tuple[str, str, str], str]] = defaultdict(dict)
    targets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in all_targets:
        family = "fuse" if row["id"] == CANDY_FUSE_FALLBACK else row["kind"]
        if family in KINDS:
            targets[family].append(row)

    for owner, region in data.regions.items():
        for kind, rules in (("exit", region.exit_requirements), ("location", region.location_requirements)):
            for destination, requirement in rules.items():
                terms = set(tokens(requirement))  # type: ignore[no-untyped-call]
                for family, aliases in KINDS.items():
                    if matched := terms & aliases:
                        compact[family][owner, kind, destination] = ", ".join(sorted(matched))
    return compact, targets


def audit() -> str:
    compact, targets = _collect_audit_targets()

    output = [
        "# Metal, peg, fuse, and rope solver targets",
        "",
        "Generated from the compiled room and traversal catalogs. Region names below omit the common",
        "`REGION_` prefix; the arrow is directional. A check row includes its AP location ID.",
        "An exact match uses the same obstacle family, AP owner, and exit or location—not merely the same native room.",
        "",
        "| Family | Explicit compact sites | Same-family exact matches | Catalog targets |",
        "| --- | ---: | ---: | ---: |",
    ]
    sections = []
    for family in KINDS:
        counts: Counter[str] = Counter()
        declared = compact[family]
        matched = set()
        section = [f"## {family.title()}", "",
                   "| Door / check | Catalog target and witness notes | Compact token |",
                   "| --- | --- | --- |"]
        for row in sorted(targets[family], key=lambda item: item["id"]):
            identity = _target_identity(row)
            if identity in declared:
                matched.add(identity)
            flags = []
            if any(is_advanced_witness(row, name, room_traversal_graph(row["id"], name)) for name in row["graphs"]):
                flags.append("has Advanced-only variants")
            if row.get("requires_guaranteed_source") or row.get("requires_any_guaranteed_source"):
                flags.append("conditional on source policy")
            if row.get("fail_closed"):
                flags.append("fails closed when unsupported")
            if row["id"] == CANDY_FUSE_FALLBACK:
                flags.append("block-family target with a profile-specific linked-fuse fallback")
            if row.get("new_connection"):
                flags.append("explicit new connection")
            notes = "" if not flags else "; " + "; ".join(flags)
            counts[identity[1]] += 1
            token = declared.get(identity, "—")
            if token != "—":
                token = f"`{token}`"
            section.append(f"| {_target_name(identity)} | `{row['id']}`{notes} | {token} |")
        for identity, token in sorted(declared.items()):
            if identity not in matched:
                section.append(f"| {_target_name(identity)} | No exact same-family target | `{token}` |")
        exits, checks = counts["exit"], counts["location"]
        output.append(f"| {family.title()} | {len(declared)} | {len(matched)} | {exits + checks} "
                      f"({exits} {'exit' if exits == 1 else 'exits'}, "
                      f"{checks} {'check' if checks == 1 else 'checks'}) |")
        sections.extend(["", *section])

    output.extend(sections)
    return "\n".join(output) + "\n"


def audit_generic_blocks() -> str:
    aliases = {"CanBreakBlocks", "can_break_block", "can_break_floating_block"}
    overlay_by_target = defaultdict(list)
    for row in _room_catalog()[0]:
        overlay_by_target[_target_identity(row)].append(row["id"])
    buckets: dict[str, list[Any]] = {
        "Exact catalog overlay": [],
        "Declared Normal alternative (not physical proof)": [],
        "No direct overlay or declared Normal alternative": [],
    }
    for owner, region in data.regions.items():
        for kind, rules in (("exit", region.exit_requirements), ("location", region.location_requirements)):
            for destination, requirement in rules.items():
                if not aliases.intersection(tokens(requirement)):  # type: ignore[no-untyped-call]
                    continue
                identity = owner, kind, destination
                overlays = overlay_by_target.get(identity, [])
                if overlays:
                    bucket = "Exact catalog overlay"
                elif normal_movement_satisfies_requirement(requirement):
                    bucket = "Declared Normal alternative (not physical proof)"
                else:
                    bucket = "No direct overlay or declared Normal alternative"
                buckets[bucket].append((identity, requirement, overlays))

    output = [
        "# Generic block labels: door and check inventory",
        "",
        "One row per compiled solver surface using a generic or floating block token.",
        "The arrow is directional; room keys omit `REGION_`. The exact compact expression is preserved.",
        "A matching overlay may enforce a different obstacle or be conditional. A missing direct",
        "overlay does not rule out an upstream gate, a verified Normal route, or a bypass.",
        "",
        "| Classification | Entrances | Checks |",
        "| --- | ---: | ---: |",
    ]
    for heading, rows in buckets.items():
        counts = Counter(identity[1] for identity, _, _ in rows)
        output.append(f"| {heading} | {counts['exit']} | {counts['location']} |")

    for heading, rows in buckets.items():
        output.extend(["", f"## {heading}", "",
                       "| Door / check | Compact expression | Exact overlay |",
                       "| --- | --- | --- |"])
        for identity, requirement, overlays in sorted(rows, key=lambda row: (row[0][1] != "location", row[0])):
            expression = json.dumps(requirement, separators=(",", ": "))
            names = ", ".join(f"`{name}`" for name in overlays) or "—"
            output.append(f"| {_target_name(identity)} | `{expression}` | {names} |")
    return "\n".join(output) + "\n"


# Review instructions only. Locations, IDs, grants, profiles and graph names
# come from the production catalogs; this does not install or qualify a rule.
_FALLBACK_EVIDENCE_NEEDED = {
    "bomb_517_chocolate": (
        "For an uncovered assignment, independently reach the n517 attack side, "
        "acquire the usable grant under that policy (or prove a Normal bypass), and trigger "
        "the shielded Bomb Block and award this chest with stock geometry. For a live draw, "
        "show a repeatable legal acquisition rather than one lucky grant."
    ),
    "switch_310_mustard_map": (
        "For the uncovered source and settings, show the native n310 switch hit, travel "
        "through the gate before it closes at stock timing, and award the map. Pin the "
        "independent approach, acquisition, any carry, and relevant HP/enemy-health limits; "
        "a switch hit without the timed crossing is not enough."
    ),
    "bomb_733_yellow": (
        "Before admitting another profile, show the independent 5-14 feeder and the actual "
        "grants at both required acquisitions (or an evidenced substitute path); replay the "
        "Normal ladder segment, both shielded triggers, and the exact chest award with the "
        "new settings. Matching one Sparky grant is not profile equivalence."
    ),
}


def _source_contract(source: dict[str, Any]) -> str:
    abilities = source["abilities"] if "abilities" in source else [source["ability"]]
    template = f" ({source['inventory_id']})" if "inventory_id" in source else ""
    return f"`{source['source_key']}`{template}: {', '.join(abilities)}"


def _profile_scope(profile: dict[str, Any]) -> str:
    activation = profile["activation"]
    scope = []
    if "source_region" in activation:
        scope.append("entry `" + activation["source_region"].removeprefix("REGION_") + "`")
    if "live_statue" in activation:
        scope.append("live statue " + _source_contract(activation["live_statue"]))
    if "guaranteed_source" in activation:
        scope.append("guaranteed " + _source_contract(activation["guaranteed_source"]))
    if "policy_sha256" in activation:
        scope.append(f"exact source-policy SHA-256 `{activation['policy_sha256']}`")
    if activation.get("physical_minor_check"):
        scope.append("enabled physical minor chest")
    fixture_only = set(activation.get("fixture_only_options", ()))
    either = set(activation.get("any_boolean_options", ()))
    options = [f"`{key}={'0 or 1' if key in either else value}`"
               for key, value in sorted(activation.get("fixture_options", {}).items()) if key not in fixture_only]
    if options:
        scope.append(", ".join(options))
    return f"`{profile['contract']}`: " + "; ".join(scope)


DATA_ROOT = Path(__file__).resolve().parents[1] / "data"


def _index_check_records(rom_sha1: str) -> tuple[dict[Any, list[dict[str, Any]]], dict[Any, dict[str, Any]]]:
    """Read native award/door identities from their existing canonical catalogs."""
    chest_data = json.loads((DATA_ROOT / "chest_recovery.json").read_text(encoding="utf-8"))
    goal_data = json.loads((DATA_ROOT / "goal_game_doors.json").read_text(encoding="utf-8"))
    if chest_data["rom_sha1"] != rom_sha1 or goal_data["usa_sha1"] != rom_sha1:
        raise ValueError("Native action endpoint catalogs must use the topology retail ROM")
    chests: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for chest in chest_data["records"]:
        if location := chest.get("location_key"):
            for room in chest["rooms"]:
                chests[location, room].append(chest)
    goals: dict[Any, dict[str, Any]] = {}
    for goal in goal_data["goals"]:
        key = goal["location_key"], goal["source_room"]
        if key in goals or not goal["doors"]:
            raise ValueError(f"Invalid or duplicate native Goal Game record: {key}")
        goals[key] = goal
    return chests, goals


def _physical_check_endpoint(
    location: str,
    room: int | None,
    chests: dict[Any, list[dict[str, Any]]],
    goals: dict[Any, dict[str, Any]],
) -> tuple[str, str]:
    key = location, room
    matches = chests.get(key, ())
    goal = goals.get(key)
    if goal and matches:
        raise ValueError(f"Conflicting native check endpoint types: {key}")
    if goal:
        doors = "; ".join(
            f"{tuple(d['source_tiles'])} {chr(8594)} n{d['destination_room']} "
            f"{tuple(d['destination_spawn_tiles'])} (0x{d['rom_offset']:06X})"
            for d in goal["doors"]
        )
        return "Goal Game door", f"Goal bit {goal['bit_index']}; {doors}; goal_game_doors.json"
    if len(matches) == 1:
        (chest,) = matches
        offset = int(chest["source"], 16)
        return "Chest template", (
            f"Chest template 0x{0x08000000 + offset:08X} at {tuple(chest['position'])} px; "
            f"native flag {chest['flag']}; chest_recovery.json"
        )
    if matches:
        return "Multiple chest records", "Several native chest records for this exact key and room; not resolved"
    return "No exact award record", "No native check endpoint matched this exact key and room"


def _native_edge_evidence(
    edge: dict[str, Any] | None, owner: str, destination: str, native_rooms: dict[str, int | None],
) -> tuple[str, str]:
    if not edge or "door_reconciliation" not in edge:
        if None in (native_rooms.get(owner), native_rooms.get(destination)):
            status = "One or both endpoints have no native room"
        elif native_rooms[owner] == native_rooms[destination]:
            status = "Same native room; no directed port reviewed here"
        else:
            status = "No reconciled native port"
        return status, "no physical port asserted"
    review = edge["door_reconciliation"]
    status = review["status"]
    if status in {"pinned_tile_door", "pinned_tile_group"}:
        selected = review.get("doors") or [review["door"]]
        ports = "; ".join(f"{tuple(d['trigger_tile'])} → {tuple(d['arrival_tile'])}" for d in selected)
        return "Pinned retail tile port", f"{ports}; {review['evidence']}"
    slots = edge["retail_tile_door_candidates"]
    candidates = "; ".join(
        f"{tuple(door['trigger_tile'])} {chr(8594)} {tuple(door['arrival_tile'])}"
        for door in slots
    )
    if "evidence" in review:
        detail = f"{status.replace('_', ' ')}; {review['evidence']}"
        if object_port := edge.get("configured_transition_object"):
            detail += (f"; {object_port['mechanism']} template {object_port['template_address']}"
                       f" at {tuple(object_port['position_pixels'])} px")
        if candidates:
            detail += f"; candidate tile records: {candidates}"
        return "Reviewed non-tile/parallel record", detail
    detail = f"{status.replace('_', ' ')}; not a verified physical port"
    if candidates:
        detail += f"; candidate tile records: {candidates}"
    if status == "single_tile_candidate":
        return "Single retail tile candidate", detail
    return ("Multiple retail tile candidates" if slots else "No retail tile candidate"), detail


def audit_pending_fallbacks() -> str:
    """Identify exact solver fallback surfaces without certifying their physical routes."""
    coverage = build_coverage()
    all_targets = _room_catalog()[0]
    legacy = classify(coverage["surfaces"], all_targets)  # type: ignore[no-untyped-call]
    native_rooms = {r["region"]: r["native_room"] for r in coverage["regions"]}
    topology = build_inventory()
    doors = {(edge["from_region"], edge["to_region"]): edge
             for edge in topology["edges"] if not edge["generated_by_region_builder"]}
    rom_sha1 = json.loads(DOOR_INVENTORY.read_text(encoding="utf-8"))["rom_sha1"]
    chests, goals = _index_check_records(rom_sha1)
    pending = _PENDING_ROOM_ABILITY_REQUIREMENTS | _ROOM_ABILITY_GATE_RULES.keys()
    groups = defaultdict(list)

    def native_label(identity: tuple[str, str, str]) -> str:
        owner, kind, target = identity
        mapped = [native_rooms.get(owner)] + ([native_rooms.get(target)] if kind == "exit" else [])
        return " → ".join(f"n{room}" if room is not None else "unresolved" for room in mapped)

    def native_evidence(identity: tuple[str, str, str]) -> tuple[str, str]:
        owner, kind, destination = identity
        if kind == "location":
            return _physical_check_endpoint(destination, native_rooms.get(owner), chests, goals)
        return _native_edge_evidence(doors.get((owner, destination)), owner, destination, native_rooms)

    for surface in legacy["surfaces"]:
        has_pending = any(token["token"] in pending for token in surface["tokens"])
        if not has_pending:
            continue
        identity = surface["owner"], surface["kind"], surface["target"]
        overlays = sorted(surface["installed_targets"])
        if overlays:
            label = "Exact overlay; policy conditions may still matter"
        elif normal_movement_satisfies_requirement(surface["requirement"]):
            label = "Declared Normal alternative; no physical proof claimed"
        else:
            label = "Pending compact action; no exact overlay"
        groups[label].append((identity, surface["requirement"], overlays))

    output = [
        "# Obstacle fallback inventory (#1122)",
        "",
        "One row per exact directed entrance or AP check, not per action token or native obstacle.",
        "An unresolved native mapping does not make the AP entrance/check ID uncertain.",
        "Mapping a room, native door or award does not establish the obstacle, approach, source or acquisition.",
        "Exact overlays are catalog bindings; their gates and applicability have not been replayed here.",
        "**Generation / Tracker agreement: Not evaluated by this structural audit.**",
        "",
    ]
    pending_rows = groups["Pending compact action; no exact overlay"]
    counts = Counter((identity[1], native_evidence(identity)[0]) for identity, _, _ in pending_rows)
    output.extend(["## Native endpoint reconciliation (no exact overlay)", "",
                   "| AP surface | Native endpoint evidence | Rows |",
                   "| --- | --- | ---: |"])
    for (kind, status), count in sorted(counts.items()):
        output.append(f"| {kind} | {status} | {count} |")
    output.append("")

    for label in (
        "Pending compact action; no exact overlay",
        "Declared Normal alternative; no physical proof claimed",
        "Exact overlay; policy conditions may still matter",
    ):
        rows = groups[label]
        output.extend([
            f"## {label} ({len(rows)})", "",
            "| Door / check | AP-to-native room mapping | Compact expression | Exact overlays | Native port evidence |",
            "| --- | --- | --- | --- | --- |",
        ])
        for identity, requirement, overlays in sorted(rows):
            expression = json.dumps(requirement, separators=(",", ": "))
            overlay = ", ".join(f"`{name}`" for name in overlays) or "—"
            output.append(f"| {_target_name(identity)} | {native_label(identity)} | `{expression}` | {overlay} | "
                          f"{native_evidence(identity)[1]} |")
        output.append("")

    output.extend(["## Policy-scoped permissive fallbacks", "",
                   "A guaranteed-grant, live-retry, or exact profile activates a reviewed witness only",
                   "in its declared scope. Once active, independent route access and the witness are",
                   "still required. Outside all scopes the baseline rule remains; it is not an",
                   "admitted physical solution.", "",
                   "| Door / check | Native room | Existing catalog witnesses | Baseline fallback |",
                   "| --- | --- | --- | --- |"])
    fallback_ids = set(legacy["policy_fallback_targets"])
    fallback_rows = [row for row in sorted(all_targets, key=lambda item: item["id"])
                     if row["id"] in fallback_ids]
    for row in fallback_rows:
        identity = _target_identity(row)
        advanced = {name for name in row["graphs"]
                    if is_advanced_witness(row, name, room_traversal_graph(row["id"], name))}
        graphs = ", ".join(f"`{name}`" + (" (Advanced-only)" if name in advanced else "")
                           for name in sorted(row["graphs"]))
        output.append(f"| {_target_name(identity)} | {native_label(identity)} | "
                      f"`{row['id']}`: {graphs} | Retained when no reviewed scope applies |")

    output.extend(["", "### Admission scopes and evidence needed before replacing the fallback", "",
                   "Option numbers below are the compiled option values; "
                   "`ability_randomization_mode=1` is Shuffle and `=2` is Completely Random.", "",
                   "| Target | Guaranteed source or reviewed retry scope | Additional exact profile | "
                   "Evidence still needed for uncovered configurations |",
                   "| --- | --- | --- | --- |"])
    for row in fallback_rows:
        source_rules = row.get("requires_any_guaranteed_source") or [row["requires_guaranteed_source"]]
        contract = "Any of: " + "; ".join(_source_contract(entry) for entry in source_rules)
        if alternatives := row.get("renewable_applicability_graphs"):
            contract += "; or Completely Random with enabled world-statue mask and a successful reviewed retry in " + (
                ", ".join(f"`{name}`" for name in alternatives)
            )
        profiles = "; ".join(_profile_scope(profile) for profile in row.get("conditional_routes", ())) or "None"
        evidence = _FALLBACK_EVIDENCE_NEEDED.get(
            row["id"], "Show independent entry, source and complete obstacle-to-check replay under the missing scope.")
        output.append(f"| `{row['id']}` | {contract} | {profiles} | {evidence} |")
    output.extend(["", "For each replacement candidate, retain negative controls for missing grants,",
                   "items and applicable settings, and verify generation plus Tracker slot-data",
                   "reconstruction on the exact check before upgrading the baseline rule."])
    output.extend(["", "Room 4-16 is not a permissive policy fallback (fails closed).",
                   "Candy 9-12’s conditional linked-fuse route is tracked on the exact block target",
                   "in the base obstacle report, not as a second generic fuse gate.", ""])
    return "\n".join(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--generic-blocks", action="store_true", help="Audit generic and floating block labels")
    modes.add_argument("--pending-fallbacks", action="store_true", help="Audit compact and policy fallbacks for #1122")
    args = parser.parse_args()
    report = (audit_pending_fallbacks() if args.pending_fallbacks else
              audit_generic_blocks() if args.generic_blocks else audit())
    args.output.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
