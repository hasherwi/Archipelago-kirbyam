"""Trace compact metal, peg, rope, and fuse declarations to exact solver targets."""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from ..conditional_routes import CANDY_FUSE
from ..data import data
from ..rules import (_PENDING_ROOM_ABILITY_REQUIREMENTS, _ROOM_ABILITY_GATE_RULES,
                     normal_movement_satisfies_requirement)
from ..traversal_data import _room_catalog
from .audit_legacy_ability_surfaces import classify, tokens
from .audit_room_topology import build_inventory
from .build_ranged_target_coverage import build_coverage

CANDY_FUSE_FALLBACK = CANDY_FUSE.TARGET

KINDS = {
    "metal": {"can_break_metal", "can_break_metal_throw"},
    "peg": {"can_pound_pegs", "CanPoundPegs"},
    "fuse": {"can_light_fuses", "CanLightFuses"},
    "rope": {"can_cut_ropes", "CanCutRopes"},
}


def _target_identity(row: dict) -> tuple[str, str, str]:
    kind = "exit" if row.get("exit") else "location"
    return row["region"], kind, row[kind]


def _target_name(identity: tuple[str, str, str]) -> str:
    owner, kind, target = identity
    dest = (f"`{target.removeprefix('REGION_')}`" if kind == "exit"
            else f"{data.locations[target].label} ({data.locations[target].location_id})")
    return f"`{owner.removeprefix('REGION_')}` → {dest}"


def audit() -> str:
    all_targets, _, _ = _room_catalog()
    compact = defaultdict(dict)
    targets = defaultdict(list)
    for row in all_targets:
        family = "fuse" if row["id"] == CANDY_FUSE_FALLBACK else row["kind"]
        if family in KINDS:
            targets[family].append(row)

    for owner, region in data.regions.items():
        for kind, rules in (("exit", region.exit_requirements), ("location", region.location_requirements)):
            for destination, requirement in rules.items():
                terms = set(tokens(requirement))
                for family, aliases in KINDS.items():
                    if matched := terms & aliases:
                        compact[family][owner, kind, destination] = ", ".join(sorted(matched))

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
            if row.get("advanced_graphs"):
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
    buckets = {
        "Exact catalog overlay": [],
        "Declared Normal alternative (not physical proof)": [],
        "No direct overlay or declared Normal alternative": [],
    }
    for owner, region in data.regions.items():
        for kind, rules in (("exit", region.exit_requirements), ("location", region.location_requirements)):
            for destination, requirement in rules.items():
                if not aliases.intersection(tokens(requirement)):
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


def audit_pending_fallbacks() -> str:
    """Identify exact solver fallback surfaces without certifying their physical routes."""
    coverage = build_coverage()
    all_targets = _room_catalog()[0]
    legacy = classify(coverage["surfaces"], all_targets)
    native_rooms = {r["region"]: r["native_room"] for r in coverage["regions"]}
    doors = {(edge["from_region"], edge["to_region"]): edge["door_reconciliation"]
             for edge in build_inventory()["edges"] if "door_reconciliation" in edge}
    pending = _PENDING_ROOM_ABILITY_REQUIREMENTS | _ROOM_ABILITY_GATE_RULES.keys()
    groups = defaultdict(list)

    def native_label(identity: tuple[str, str, str]) -> str:
        owner, kind, target = identity
        mapped = [native_rooms.get(owner)] + ([native_rooms.get(target)] if kind == "exit" else [])
        return " → ".join(f"n{room}" if room is not None else "unresolved" for room in mapped)

    def native_evidence(identity: tuple[str, str, str]) -> str:
        owner, kind, destination = identity
        if kind == "location":
            return "AP check; no native obstacle asserted"
        review = doors.get((owner, destination))
        if not review:
            return "no physical port asserted"
        status = review["status"]
        if status in {"pinned_tile_door", "pinned_tile_group"}:
            selected = review.get("doors") or [review["door"]]
            ports = "; ".join(f"{tuple(d['trigger_tile'])} → {tuple(d['arrival_tile'])}" for d in selected)
            return f"{ports}; {review['evidence']}"
        if "evidence" in review:
            return f"{status.replace('_', ' ')}; {review['evidence']}"
        return f"{status.replace('_', ' ')}; not a verified physical port"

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
        "Mapping a room is not evidence of the physical approach, obstacle, source or acquisition.",
        "Exact overlays are catalog bindings; their gates and applicability have not been replayed here.",
        "**Generation / Tracker agreement: Not evaluated by this structural audit.**",
        "",
    ]
    for label in (
        "Pending compact action; no exact overlay",
        "Declared Normal alternative; no physical proof claimed",
        "Exact overlay; policy conditions may still matter",
    ):
        rows = groups[label]
        output.extend([f"## {label} ({len(rows)})", "",
                       "| Door / check | AP-to-native room mapping | Compact expression | Exact overlays | Native port evidence |",
                       "| --- | --- | --- | --- | --- |"])
        for identity, requirement, overlays in sorted(rows):
            expression = json.dumps(requirement, separators=(",", ": "))
            overlay = ", ".join(f"`{name}`" for name in overlays) or "—"
            output.append(f"| {_target_name(identity)} | {native_label(identity)} | `{expression}` | {overlay} | "
                          f"{native_evidence(identity)} |")
        output.append("")

    output.extend(["## Policy-scoped permissive fallbacks", "",
                   "These exact targets can retain their baseline rule when no reviewed source policy or profile",
                   "applies. Listed witnesses are existing evidence, not proof for unsupported settings.", "",
                   "| Door / check | AP-to-native room mapping | Reviewed target and witnesses | Applicability contract |",
                   "| --- | --- | --- | --- |"])
    fallback_ids = set(legacy["policy_fallback_targets"])
    for row in sorted(all_targets, key=lambda item: item["id"]):
        if row["id"] not in fallback_ids:
            continue
        identity = _target_identity(row)
        graphs = ", ".join(f"`{name}`" for name in sorted(row["graphs"]))
        source_rules = row.get("requires_any_guaranteed_source") or [row["requires_guaranteed_source"]]
        contract = ", ".join(
            f"`{entry['source_key']}`: {', '.join(entry.get('abilities', [entry.get('ability')]))}"
            for entry in source_rules
        )
        if alternatives := row.get("renewable_applicability_graphs"):
            contract += "; renewable applicability: " + ", ".join(f"`{name}`" for name in alternatives)
        output.append(f"| {_target_name(identity)} | {native_label(identity)} | "
                      f"`{row['id']}`: {graphs} | {contract} |")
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
