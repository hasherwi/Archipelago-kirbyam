"""Derive a read-only AP ownership crosswalk for native static enemies and statues.

An AP owner is a room/alias join, not a claim about physical access or
acquisition. An explicit physical-side record is preserved separately. Raw
coordinates never select among AP aliases.

Run from the repository root, optionally with --unresolved-only and repeated
--native-room IDs to resume review of selected rooms. No ROM is needed.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "data/ability_source_inventory.json"
TOPOLOGY = ROOT / "dev-docs/native-room-wikirby-map.json"
ROOM_RULES = ROOT / "data/regions/rooms.json"
# Audit only exact native pocket witnesses explicitly reviewed for placement.
# Positions, source identity and evidence text are joined from the data.
REVIEWED_POCKET_NODES = {
    "bomb_402_candy_chest:lower_doo": "Native 402, lower gallery",
    "frozen_825_sound_effects:fire_hot_head": "Native 825, lower approach before the Frosty arena",
}
STATIC_TYPES = frozenset({"enemy", "miniboss", "boss", "statue"})
UNRESOLVED = frozenset({"unknown_no_ap_alias", "unknown_multiple_ap_compartments"})


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _reviewed_graph_pockets(rooms: dict[str, Any], placements: dict[str, Any]) -> dict[str, Any]:
    sides = {}
    for room in rooms.values():
        for target in room.get("traversal", {}).get("targets", []):
            for graph in target.get("graphs", {}).values():
                if graph.get("status") != "reviewed":
                    continue
                for source in graph.get("sources", []):
                    node_id = source["node"]
                    if node_id not in REVIEWED_POCKET_NODES:
                        continue
                    identity = source.get("inventory_id")
                    placement = placements.get(identity)
                    node = next((node for node in graph["nodes"] if node["id"] == node_id), None)
                    approach = next((
                        route["evidence"] for route in graph["routes"]
                        if route["to"] == node_id and route.get("required_equipment") == ["Normal"]
                        and route.get("evidence")
                    ), None)
                    if (not placement or not node or not approach or not source.get("acquisition_evidence")
                            or placement["native_room"] != node["native_room"]
                            or placement["source_key"] != source["source_key"]
                            or placement["template_address"] != source["id"]):
                        raise ValueError(f"Unsupported reviewed physical pocket: {node_id}")
                    side = {
                        "status": "verified_physical_side",
                        "compartment": REVIEWED_POCKET_NODES[node_id],
                        "graph_node": node_id,
                        "evidence": [approach, source["acquisition_evidence"]],
                    }
                    if identity in sides and sides[identity] != side:
                        raise ValueError(f"Conflicting reviewed physical pockets: {identity}")
                    sides[identity] = side
    if {side["graph_node"] for side in sides.values()} != REVIEWED_POCKET_NODES.keys():
        raise ValueError("Missing reviewed physical pocket graph nodes")
    return sides


def build_crosswalk(
    inventory: dict[str, Any], topology: dict[str, Any], rooms: dict[str, Any], *,
    native_rooms: frozenset[int] = frozenset(), unresolved_only: bool = False,
) -> dict[str, Any]:
    if inventory["rom_sha1"] != topology["rom_sha1"]:
        raise ValueError("Source inventory and AP topology refer to different retail ROMs")

    aliases_by_room: dict[int, tuple[str, ...]] = {}
    room_by_alias: dict[str, int] = {}
    for room in topology["rooms"]:
        native = room["native_id"]
        if native in aliases_by_room:
            raise ValueError(f"Duplicate topology room: {native}")
        aliases = tuple(sorted(room["ap_keys"]))
        for alias in aliases:
            if alias in room_by_alias:
                raise ValueError(f"Duplicate AP alias: {alias}")
            room_by_alias[alias] = native
        aliases_by_room[native] = aliases

    # The compact inventory's primary aliases are only partial. Any claims it
    # does make must agree with the complete reconciled topology join.
    for region in inventory["ap_region_inventory"]:
        for native in region["native_rooms"]:
            if room_by_alias.get(region["region"]) != native:
                raise ValueError(f"Conflicting native alias: {region['region']}")
    registered_rooms = {row["native_room"]: row for row in inventory["rooms"]}
    if len(registered_rooms) != len(inventory["rooms"]):
        raise ValueError("Duplicate native room in source inventory")
    populated = {number for number, row in registered_rooms.items() if not row["unused_room_slot"]}
    if populated != aliases_by_room.keys():
        raise ValueError("Source inventory and topology differ in populated native rooms")
    if native_rooms - populated:
        raise ValueError(f"Unknown or unpopulated native rooms: {sorted(native_rooms - populated)}")

    registered: dict[str, int] = {}
    for number, room in registered_rooms.items():
        for placement in room["placements"]:
            if placement in registered:
                raise ValueError(f"Duplicate native placement reference: {placement}")
            registered[placement] = number
    placement_ids = {row["id"] for row in inventory["placements"]}
    if len(placement_ids) != len(inventory["placements"]) or registered.keys() != placement_ids:
        raise ValueError("Static placement references are inconsistent")

    pockets = _reviewed_graph_pockets(rooms, {row["id"]: row for row in inventory["placements"]})
    rows = []
    for placement in inventory["placements"]:
        if placement["source_type"] not in STATIC_TYPES:
            continue
        identity, native = placement["id"], placement["native_room"]
        template = placement["template_address"]
        if native not in populated or registered[identity] != native or identity != f"room:{native}/template:{template}":
            raise ValueError(f"Misjoined static placement: {identity}")
        x, y = placement["position_pixels"]
        if type(x) is not int or type(y) is not int:
            raise ValueError(f"Invalid native pixel coordinates: {identity}")

        aliases = aliases_by_room[native]
        world_access = placement.get("world_access")
        if world_access and world_access["status"] == "outside_adventure":
            status = "outside_adventure"
        elif len(aliases) == 1:
            status = "unique_ap_room_owner"
        elif aliases:
            status = "unknown_multiple_ap_compartments"
        else:
            status = "unknown_no_ap_alias"

        authored = placement.get("reviewed_source_compartment")
        derived = pockets.get(identity)
        if authored is not None:
            evidence = authored.get("evidence")
            if (authored.get("status") != "verified_physical_side"
                    or not isinstance(authored.get("compartment"), str) or not authored["compartment"].strip()
                    or not isinstance(authored.get("gate_side"), str) or not authored["gate_side"].strip()
                    or not isinstance(evidence, str) or not evidence.startswith("dev-docs/")
                    or not (ROOT / evidence).resolve().is_relative_to(ROOT / "dev-docs")
                    or not (ROOT / evidence).is_file()):
                raise ValueError(f"Missing or unsupported physical-side evidence: {identity}")
            if derived and authored["compartment"] != derived["compartment"]:
                raise ValueError(f"Conflicting authored and reviewed graph physical side: {identity}")
        reviewed = authored or derived
        if ((native_rooms and native not in native_rooms)
                or (unresolved_only and status not in UNRESOLVED)):
            continue
        rows.append({
            "placement_id": identity,
            "native_room": native,
            "template_address": template,
            "position_pixels": [x, y],
            "source_type": placement["source_type"],
            "native_name": placement["native_name"],
            "source_key": placement["source_key"],
            "native_grant": placement["native_grant"],
            "ap_ownership": status,
            "ap_room_owner": aliases[0] if status == "unique_ap_room_owner" else None,
            "ap_room_aliases": list(aliases),
            "physical_side_status": "reviewed" if reviewed else "unknown",
            "reviewed_physical_side": reviewed,
            "native_access_status": placement["access"]["status"],
            "adventure_access": world_access if status == "outside_adventure" else None,
        })

    rows.sort(key=lambda row: (row["native_room"], row["template_address"]))
    pending_rooms = Counter(row["native_room"] for row in rows if row["ap_ownership"] in UNRESOLVED)
    return {
        "schema": 1,
        "rom_sha1": inventory["rom_sha1"],
        "scope": ("Static enemies, bosses, minibosses and fixed statue templates only; "
                  "no generated projectiles, spawners, random statue slots or Master stand."),
        "limitations": [
            "The reconciled native topology supplies candidate AP aliases, not geometry.",
            "Unique AP room ownership is not an exact physical subroom or an Adventure access guarantee.",
            "Reviewed physical sides come from placement-specific inventory or reviewed native approach graphs, never coordinate proximity.",
            "No row establishes an obtainable grant, carry, repeatability, or rule eligibility.",
        ],
        "filter": {"native_rooms": sorted(native_rooms), "unresolved_only": unresolved_only},
        "counts": {
            "placements": len(rows),
            "ap_ownership": dict(sorted(Counter(row["ap_ownership"] for row in rows).items())),
            "physical_side": dict(sorted(Counter(row["physical_side_status"] for row in rows).items())),
        },
        "unresolved_ap_placements_by_native_room": [
            {"native_room": number, "placements": count} for number, count in sorted(pending_rooms.items())
        ],
        "placements": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--native-room", type=int, action="append", default=[],
                        help="Limit to this native room ID; repeat to request multiple rooms")
    parser.add_argument("--unresolved-only", action="store_true",
                        help="Only unresolved AP ownership; keep reviewed physical-side evidence if available")
    args = parser.parse_args()
    if args.output.resolve() in (INVENTORY.resolve(), TOPOLOGY.resolve(), ROOM_RULES.resolve()):
        parser.error("--output must not replace a canonical input")
    report = build_crosswalk(_read(INVENTORY), _read(TOPOLOGY), _read(ROOM_RULES),
                             native_rooms=frozenset(args.native_room), unresolved_only=args.unresolved_only)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
