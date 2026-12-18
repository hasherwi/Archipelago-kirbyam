#!/usr/bin/env python3
"""Verify Item Sanity ground-item reachability against a clean retail USA GBA ROM.

Uses the GBA KATAM foreground dimensions, RL (0x30) solidity collision grids,
and kind-1..3 solidity records to flood-fill every Item Sanity room from its
decoded arrival doors under three reachability tiers:
  1. strict_normal: open/water/platform/passable-chain cells only
  2. ordinary_breakable: also clears Star Blocks (0xF0), Bomb Blocks (0xF1)
     and their 4-neighbor chained mutation records (0xF2/0xF3), plus crumble blocks (0xF7)
  3. full_ability: also clears Metal Blocks (0xF5) and selective breakable blocks (0xF6)
     (Note: Peg/Stake 0x8D, Rope 0x7B, and Large Heave-Ho 0x7E objects are object templates outside the solidity grid.)

Also compares each ground item's reachability tier against its manifest
``obstacle_rule`` and arrival compartments in ``ground_item_manifest.json``.
"""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
import hashlib
import json
from pathlib import Path
import struct
from typing import Any, Iterable, Sequence


KIRBYAM_DIR = Path(__file__).resolve().parent.parent
MANIFEST_PATH = KIRBYAM_DIR / "data" / "ground_item_manifest.json"
DOOR_INVENTORY_PATH = KIRBYAM_DIR / "dev-docs" / "native-tile-door-inventory.json"

USA_SHA1 = "274b102b6d940f46861a92b4e65f89a51815c12c"
ROM_BASE = 0x08000000
ROOM_PROPS = 0x9331AC
FOREGROUND_TABLE = 0xD64520
SOLIDITY_TABLE = 0xD63330
COLLISION_ATTRIBUTES = 0x2D88B8
ROOM_COUNT = 0x9998 // 0x28
TABLE_COUNT = 287

# GBA KATAM collision tile attributes
TILE_EMPTY = 0x00
TILE_SOLID = 0x0D
TILE_STAR_BLOCK = 0xF0
TILE_BOMB_BLOCK = 0xF1
TILE_BOMB_CHAIN = 0xF2
TILE_BOMB_CHAIN_PASSABLE = 0xF3
TILE_METAL_BLOCK = 0xF5
TILE_SELECTIVE_BLOCK = 0xF6
TILE_CRUMBLE = 0xF7

SOLID_TERRAIN_CELLS = frozenset({TILE_SOLID})
CHAIN_SOLID_CELLS = frozenset({TILE_BOMB_CHAIN})
DEFAULT_CHAIN_CELLS = frozenset({TILE_BOMB_BLOCK, TILE_BOMB_CHAIN, TILE_BOMB_CHAIN_PASSABLE})
ORDINARY_BREAKABLE_CELLS = frozenset({TILE_STAR_BLOCK, TILE_BOMB_BLOCK, TILE_CRUMBLE})
ABILITY_ONLY_BARRIER_CELLS = frozenset({TILE_METAL_BLOCK, TILE_SELECTIVE_BLOCK})

VALID_MODES = ("strict_normal", "ordinary_breakable", "full_ability")


def unpack(rom: bytes, fmt: str, offset: int) -> tuple[int, ...]:
    """Bounds-checked ``struct.unpack_from`` over raw ROM bytes."""
    size = struct.calcsize(fmt)
    if offset < 0 or offset + size > len(rom):
        raise ValueError(f"ROM read out of bounds: {offset:#x} + {size}")
    return struct.unpack_from(fmt, rom, offset)


def pointer(rom: bytes, offset: int) -> int:
    """Read a little-endian GBA ROM pointer at *offset* as a zero-based file offset."""
    value = unpack(rom, "<I", offset)[0] - ROM_BASE
    if not 0 <= value < len(rom):
        raise ValueError(f"Invalid ROM pointer at {offset:#x}")
    return value


def decompress_rl(rom: bytes, offset: int, expected_cells: int) -> bytes:
    """Decompress a GBA BIOS RLUnComp (header tag 0x30) collision grid."""
    header, = unpack(rom, "<I", offset)
    if (header & 0xFF) != 0x30 or (header >> 8) != expected_cells or not 0 < expected_cells <= 0x2000:
        raise ValueError(f"Unsupported RL header or dimensions at {offset:#x}: {header:#x} vs {expected_cells}")
    cursor = offset + 4
    cells = bytearray()
    while len(cells) < expected_cells:
        control, = unpack(rom, "<B", cursor)
        cursor += 1
        if control & 0x80:
            value, = unpack(rom, "<B", cursor)
            count = (control & 0x7F) + 3
            if len(cells) + count > expected_cells:
                raise ValueError("RL output overrun")
            cells.extend([value] * count)
            cursor += 1
        else:
            count = control + 1
            if len(cells) + count > expected_cells:
                raise ValueError("RL output overrun")
            cells.extend(unpack(rom, f"<{count}B", cursor))
            cursor += count
    return bytes(cells)


def read_solidity_records(rom: bytes, cursor: int) -> list[dict[str, int]]:
    """Decode kind-1/2/3 solidity mutation and door-trigger records."""
    result: list[dict[str, int]] = []
    for _ in range(4096):
        kind, = unpack(rom, "<B", cursor)
        if kind == 0:
            return result
        kind, attribute, x, y, size = unpack(rom, "<4BH", cursor)
        expected_size = {1: 0x12, 2: 0x0E, 3: 0x0E}.get(kind)
        if expected_size is None or size != expected_size:
            raise ValueError(f"Unsupported solidity record kind={kind} size={size} at {cursor:#x}")
        record: dict[str, int] = {
            "offset": cursor,
            "kind": kind,
            "attribute": attribute,
            "x": x,
            "y": y,
        }
        if kind in (1, 2):
            rep_offset = cursor + (16 if kind == 1 else 12)
            record["replacement"] = unpack(rom, "<B", rep_offset)[0]
        if kind == 3:
            destination, spawn_x, spawn_y = unpack(rom, "<HBB", cursor + 8)
            record["destination_room"] = destination
            record["spawn_x"] = spawn_x
            record["spawn_y"] = spawn_y
        result.append(record)
        cursor += size
    raise ValueError("Unterminated solidity record list")


def extract_room_collision(rom: bytes, room_id: int) -> dict[str, Any]:
    """Decode dimensions, initial collision grid, and solidity records for *room_id*."""
    if not 0 <= room_id < ROOM_COUNT:
        raise ValueError(f"Invalid native room ID: {room_id}")
    props = unpack(rom, "<20H", ROOM_PROPS + room_id * 0x28)
    fg_idx, sol_idx = props[12], props[13]
    if fg_idx >= TABLE_COUNT or sol_idx >= TABLE_COUNT:
        raise ValueError(f"Room {room_id} table index out of bounds (fg={fg_idx}, sol={sol_idx})")
    fg_ptr = pointer(rom, FOREGROUND_TABLE + fg_idx * 4)
    width2, height2 = unpack(rom, "<HH", fg_ptr)
    if width2 % 2 or height2 % 2:
        raise ValueError(f"Room {room_id} has odd foreground dimensions ({width2}, {height2})")
    width, height = width2 // 2, height2 // 2
    sol_ptr = pointer(rom, SOLIDITY_TABLE + sol_idx * 4)
    grid = decompress_rl(rom, pointer(rom, sol_ptr), width * height)
    records = read_solidity_records(rom, pointer(rom, sol_ptr + 4))
    return {
        "native_room": room_id,
        "width": width,
        "height": height,
        "grid": grid,
        "records": records,
    }


def _is_cell_passable(cell: int, mode: str) -> bool:
    """Return whether collision cell *cell* is passable under reachability *mode*."""
    if cell in SOLID_TERRAIN_CELLS or cell in CHAIN_SOLID_CELLS:
        return False
    if cell in ORDINARY_BREAKABLE_CELLS:
        return mode in ("ordinary_breakable", "full_ability")
    if cell in ABILITY_ONLY_BARRIER_CELLS:
        return mode == "full_ability"
    return True


def _build_chain_groups(
    grid: bytes,
    width: int,
    height: int,
    mutation_records: Sequence[dict[str, int]],
    collision_attributes: Sequence[int] | None = None,
) -> dict[tuple[int, int], list[tuple[int, int, int]]]:
    """Group chain-enabled cells (0x40 bit) into 4-neighbor components indexed by 0xF1 triggers."""
    chain_cells = (
        frozenset(code for code, attr in enumerate(collision_attributes) if attr & 0x40)
        if collision_attributes is not None
        else DEFAULT_CHAIN_CELLS
    )

    rec_by_pos: dict[tuple[int, int], list[dict[str, int]]] = defaultdict(list)
    for rec in mutation_records:
        if rec.get("kind") in (1, 2):
            rx, ry = int(rec["x"]), int(rec["y"])
            if 0 <= rx < width and 0 <= ry < height:
                rec_by_pos[(rx, ry)].append(rec)

    chain_positions: set[tuple[int, int]] = set()
    for y in range(height):
        row_off = y * width
        for x in range(width):
            if grid[row_off + x] in chain_cells:
                chain_positions.add((x, y))

    visited: set[tuple[int, int]] = set()
    trigger_effects: dict[tuple[int, int], list[tuple[int, int, int]]] = {}

    for pos in chain_positions:
        if pos in visited:
            continue
        comp: list[tuple[int, int]] = []
        queue = deque([pos])
        visited.add(pos)
        while queue:
            cx, cy = queue.popleft()
            comp.append((cx, cy))
            for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                npos = (nx, ny)
                if npos in chain_positions and npos not in visited:
                    visited.add(npos)
                    queue.append(npos)

        effects: list[tuple[int, int, int]] = []
        triggers: list[tuple[int, int]] = []
        for cx, cy in comp:
            cell = grid[cy * width + cx]
            if cell == TILE_BOMB_BLOCK:
                triggers.append((cx, cy))
            recs = rec_by_pos.get((cx, cy))
            if recs:
                chosen = next((r for r in recs if r.get("attribute") == cell), recs[0])
                effects.append((cx, cy, int(chosen.get("replacement", TILE_EMPTY))))
            else:
                effects.append((cx, cy, TILE_EMPTY))
        for trig in triggers:
            trigger_effects[trig] = effects

    return trigger_effects


def flood_fill_room(
    grid: bytes | Sequence[int],
    width: int,
    height: int,
    starts: Iterable[tuple[int, int]],
    *,
    mode: str,
    mutation_records: Sequence[dict[str, int]] = (),
    collision_attributes: Sequence[int] | None = None,
) -> set[tuple[int, int]]:
    """Four-neighbor flood-fill across *grid* from *starts* under traversal *mode*.

    When a 0xF1 Bomb Block is adjacent to or reached under ``ordinary_breakable`` or
    ``full_ability``, its 4-neighbor chain component fires and updates the working grid
    in-place, allowing chained barriers (0xF2/0xF3) to update dynamically.
    """
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported flood-fill mode {mode!r}; expected one of {VALID_MODES}")
    raw_grid = bytes(grid)
    if len(raw_grid) != width * height:
        raise ValueError(f"Grid length {len(raw_grid)} does not match {width}x{height}")

    work = bytearray(raw_grid)
    chain_groups = _build_chain_groups(
        raw_grid, width, height, mutation_records, collision_attributes=collision_attributes
    )
    chains_enabled = mode in ("ordinary_breakable", "full_ability")

    seen: set[tuple[int, int]] = set()
    queue: deque[tuple[int, int]] = deque()
    fired_triggers: set[tuple[int, int]] = set()

    def try_enqueue(x: int, y: int) -> None:
        if not (0 <= x < width and 0 <= y < height):
            return
        pos = (x, y)
        if pos in seen:
            return
        cell = work[y * width + x]
        if chains_enabled and cell == TILE_BOMB_BLOCK and pos not in fired_triggers:
            fired_triggers.add(pos)
            for ex, ey, rep in chain_groups.get(pos, ()):
                work[ey * width + ex] = rep
                if (ex, ey) != pos and (ex, ey) not in seen and _is_cell_passable(rep, mode):
                    for ax, ay in ((ex - 1, ey), (ex + 1, ey), (ex, ey - 1), (ex, ey + 1)):
                        if (ax, ay) in seen:
                            seen.add((ex, ey))
                            queue.append((ex, ey))
                            break
            cell = work[y * width + x]
        if _is_cell_passable(cell, mode):
            seen.add(pos)
            queue.append(pos)

    for sx, sy in starts:
        try_enqueue(sx, sy)

    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            try_enqueue(nx, ny)

    return seen


def audit_room_items(
    grid: bytes | Sequence[int],
    width: int,
    height: int,
    arrivals: Sequence[tuple[int, int]],
    entries: Sequence[dict[str, Any]],
    *,
    mutation_records: Sequence[dict[str, int]] = (),
    collision_attributes: Sequence[int] | None = None,
) -> list[dict[str, Any]]:
    """Classify each ground item entry in a single room by reachability tier."""
    if not arrivals:
        return [
            {
                "location_key": entry["location_key"],
                "bit_index": entry["bit_index"],
                "native_room": entry["native_room"],
                "parent_region": entry["parent_region"],
                "tile": [int(entry["x"]) // 16, int(entry["y"]) // 16],
                "reachability_tier": "no_tile_door_arrivals",
                "has_obstacle_rule": entry.get("obstacle_rule") is not None,
                "reaching_ordinary_arrivals": [],
                "mismatch_reason": None,
            }
            for entry in entries
        ]

    reached_by_mode = {
        mode: flood_fill_room(
            grid,
            width,
            height,
            arrivals,
            mode=mode,
            mutation_records=mutation_records,
            collision_attributes=collision_attributes,
        )
        for mode in VALID_MODES
    }
    per_arrival_ordinary = {
        pos: flood_fill_room(
            grid,
            width,
            height,
            [pos],
            mode="ordinary_breakable",
            mutation_records=mutation_records,
            collision_attributes=collision_attributes,
        )
        for pos in arrivals
    }

    results: list[dict[str, Any]] = []
    for entry in entries:
        tx, ty = int(entry["x"]) // 16, int(entry["y"]) // 16
        tile = (tx, ty)
        if tile in reached_by_mode["strict_normal"]:
            tier = "normal_reachable"
        elif tile in reached_by_mode["ordinary_breakable"]:
            tier = "ordinary_breakable_reachable"
        elif tile in reached_by_mode["full_ability"]:
            tier = "ability_gated"
        else:
            tier = "unreachable_from_arrivals"

        reaching_arrivals = [list(pos) for pos, cells in per_arrival_ordinary.items() if tile in cells]
        has_obstacle_rule = entry.get("obstacle_rule") is not None
        mismatch_reason: str | None = None
        if tier == "ability_gated" and not has_obstacle_rule:
            mismatch_reason = "ROM flood-fill requires ability barrier (0xF5/0xF6), but manifest has no obstacle_rule"
        elif tier == "unreachable_from_arrivals" and not has_obstacle_rule:
            mismatch_reason = "ROM flood-fill could not reach item tile from any decoded arrival door"

        results.append({
            "location_key": entry["location_key"],
            "bit_index": entry["bit_index"],
            "native_room": entry["native_room"],
            "parent_region": entry["parent_region"],
            "tile": [tx, ty],
            "reachability_tier": tier,
            "has_obstacle_rule": has_obstacle_rule,
            "reaching_ordinary_arrivals": reaching_arrivals,
            "mismatch_reason": mismatch_reason,
        })
    return results


def _load_arrivals_by_room(door_inventory_path: Path) -> dict[int, list[tuple[int, int]]]:
    """Extract sorted zero-based arrival tile coordinates keyed by destination native room."""
    door_inv = json.loads(door_inventory_path.read_text(encoding="utf-8"))
    arrivals: dict[int, set[tuple[int, int]]] = defaultdict(set)
    for dlist in door_inv["doors_by_source_native_room"].values():
        for d in dlist:
            dst = d.get("to_native_room")
            arr = d.get("arrival_tile")
            if dst is not None and isinstance(arr, list) and len(arr) == 2:
                arrivals[int(dst)].add((max(0, int(arr[0]) - 1), max(0, int(arr[1]) - 1)))
    return {nr: sorted(pts) for nr, pts in arrivals.items()}


def run_rom_audit(
    rom_path: Path,
    *,
    manifest_path: Path = MANIFEST_PATH,
    door_inventory_path: Path = DOOR_INVENTORY_PATH,
    verify_sha1: bool = True,
) -> dict[str, Any]:
    """Flood-fill every Item Sanity room against a clean USA ROM and compare obstacle rules."""
    rom = rom_path.read_bytes()
    sha1 = hashlib.sha1(rom).hexdigest()
    if verify_sha1 and (len(rom) != 0x1000000 or sha1 != USA_SHA1):
        raise ValueError(
            f"Expected unmodified USA ROM (SHA-1 {USA_SHA1}); got len={len(rom):#x} sha1={sha1}. "
            "Pass --allow-unverified-sha1 to override."
        )

    collision_attributes = unpack(rom, "<256I", COLLISION_ATTRIBUTES)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    arrivals_by_room = _load_arrivals_by_room(door_inventory_path)
    entries_by_room: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for entry in manifest["entries"]:
        entries_by_room[int(entry["native_room"])].append(entry)

    all_rows: list[dict[str, Any]] = []
    tier_counts: dict[str, int] = defaultdict(int)
    mismatches: list[dict[str, Any]] = []

    for nr in sorted(entries_by_room):
        room_col = extract_room_collision(rom, nr)
        arrivals = arrivals_by_room.get(nr, [])
        rows = audit_room_items(
            room_col["grid"],
            room_col["width"],
            room_col["height"],
            arrivals,
            entries_by_room[nr],
            mutation_records=room_col["records"],
            collision_attributes=collision_attributes,
        )
        for row in rows:
            tier_counts[row["reachability_tier"]] += 1
            if row["mismatch_reason"] is not None:
                mismatches.append(row)
            all_rows.append(row)

    return {
        "rom_sha1": sha1,
        "rooms_audited": len(entries_by_room),
        "items_audited": len(all_rows),
        "tier_counts": dict(sorted(tier_counts.items())),
        "mismatches": mismatches,
        "items": all_rows,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point to audit ground-item reachability against a retail ROM."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, required=True, help="Path to clean retail USA GBA ROM")
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH, help="ground_item_manifest.json path")
    parser.add_argument("--doors", type=Path, default=DOOR_INVENTORY_PATH, help="native-tile-door-inventory.json path")
    parser.add_argument("--json", type=Path, help="Optional path to write full JSON audit report")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any manifest mismatches are detected")
    parser.add_argument("--allow-unverified-sha1", action="store_true", help="Allow non-vanilla USA ROM SHA-1")
    args = parser.parse_args(argv)

    report = run_rom_audit(
        args.rom,
        manifest_path=args.manifest,
        door_inventory_path=args.doors,
        verify_sha1=not args.allow_unverified_sha1,
    )
    print(
        f"Audited {report['items_audited']} items across {report['rooms_audited']} rooms "
        f"(ROM SHA-1 {report['rom_sha1']})"
    )
    print("Reachability tiers:")
    for tier, count in report["tier_counts"].items():
        print(f"  {tier}: {count}")
    if report["mismatches"]:
        print(f"Potential mismatches ({len(report['mismatches'])}):")
        for row in report["mismatches"]:
            print(f"  [R{row['native_room']:3d}] {row['location_key']} @{tuple(row['tile'])}: {row['mismatch_reason']}")
    else:
        print("OK: 0 manifest mismatches detected against ROM flood-fill.")

    if args.json is not None:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote JSON report to {args.json}")

    if args.strict and report["mismatches"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
