"""Extract and validate region-portable room transition portals for KirbyAM.

No ROM bytes or hardcoded ROM offsets are emitted. Portals are identified by
(source_native_room, vanilla_dest_native_room, mechanism, trigger_tiles,
vanilla_spawn_tiles) and bound to exact AP compartments in rooms.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    import types

    for pkg_name, pkg_path in (
        ("worlds", ROOT.parent),
        ("worlds.kirbyam", ROOT),
        ("worlds.kirbyam.tools", Path(__file__).resolve().parent),
    ):
        if pkg_name not in sys.modules:
            pkg = types.ModuleType(pkg_name)
            pkg.__path__ = [str(pkg_path)]
            sys.modules[pkg_name] = pkg
    __package__ = "worlds.kirbyam.tools"

from ..rom_profile import RomProfile, load_rom_profile  # noqa: E402
from .extract_room_evidence import ROM_BASE, unpack  # noqa: E402
from .review_parallel_door_geometry import PLAIN_SOLID_CELLS, decode_rl  # noqa: E402

ROOMS_JSON = ROOT / "data/regions/rooms.json"
WIKIMAP_JSON = ROOT / "dev-docs/native-room-wikirby-map.json"
HUB_CONTRACT_JSON = ROOT / "data/hub_switch_contract.json"
GOAL_DOORS_JSON = ROOT / "data/goal_game_doors.json"
DEFAULT_OUT = ROOT / "data/transition_portals.json"


def _profile_tables(profile: RomProfile) -> dict[str, int]:
    """Extract ROM table offsets needed for portal extraction from ``profile``."""
    return {
        "room_props": profile.room_props_offset,
        "solidity_table": profile.table_offset("solidity_table"),
        "object_table": profile.table_offset("object_table"),
        "completion_table": profile.table_offset("completion_table"),
        "foreground_table": profile.table_offset("foreground_table"),
    }


USA_TABLES = _profile_tables(load_rom_profile("us"))
_EU_PROFILE = load_rom_profile("eu")
EU_SHA1 = _EU_PROFILE.provenance.sha1
EU_TABLES = _profile_tables(_EU_PROFILE)

ROOM_COUNT = 983
TABLE_COUNT = 287
WARP_STAR_TYPE = 0x84
FUSE_CANNON_TYPE = 0x8A
HUB_MIRROR_TYPES = {0x8C}

EXCLUDED_INTERNAL_ROOMS = {950, 951, 955, 956, 957, 969, 980, 981, 982} | set(range(909, 920))
TUTORIAL_ROOMS = {803, 804, 805}
BOSS_ARENA_ROOMS = {129, 219, 324, 417, 516, 710, 738, 822}
WIND_CHUTE_ROOMS = {180, 181}
HUB_ROOMS = {190, 191, 192, 193, 194, 290, 291, 390, 490, 590, 591, 592, 690, 790, 890}
UNMODELED_FIXED_PAIRS = {(117, 192), (209, 208), (570, 590), (706, 790)}

# Exact compartment bindings for multi-cluster / multi-compartment pairs verified
# against split-door-topology.md and collision-grid reachability.
EXPLICIT_PORTAL_BINDINGS: dict[tuple[int, int, tuple[int, int]], tuple[list[str], str]] = {
    # 106 -> 107 (Rainbow 1-02 -> 1-03 upper/lower)
    (106, 107, (4, 4)): (["REGION_RAINBOW_ROUTE/ROOM_1_02"], "REGION_RAINBOW_ROUTE/ROOM_1_03_UPPER"),
    (106, 107, (4, 9)): (["REGION_RAINBOW_ROUTE/ROOM_1_02"], "REGION_RAINBOW_ROUTE/ROOM_1_03_LOWER"),
    # 174 -> 173 (Rainbow 1-17 -> 1-18 upper/main)
    (174, 173, (30, 11)): (["REGION_RAINBOW_ROUTE/ROOM_1_17"], "REGION_RAINBOW_ROUTE/ROOM_1_18_UPPER"),
    (174, 173, (30, 16)): (["REGION_RAINBOW_ROUTE/ROOM_1_17"], "REGION_RAINBOW_ROUTE/ROOM_1_18"),
    # 132 -> 133 (Olive 6-04 -> 6-05)
    (132, 133, (2, 6)): (["REGION_OLIVE_OCEAN/ROOM_6_04"], "REGION_OLIVE_OCEAN/ROOM_6_05_SUBROOM"),
    (132, 133, (3, 18)): (["REGION_OLIVE_OCEAN/ROOM_6_04"], "REGION_OLIVE_OCEAN/ROOM_6_05__LOGIC__ENTRY_FROM_6_04_OR_6_06"),
    # 149 -> 148 (Moonlight 2-20 -> Goal 2)
    (149, 148, (59, 13)): (["REGION_MOONLIGHT_MANSION/ROOM_2_20"], "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2_BOTTOM_RIGHT"),
    (149, 148, (60, 19)): (["REGION_MOONLIGHT_MANSION/ROOM_2_20"], "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2"),
    # 204 -> 227 (Peppermint 7-12 -> 7-06)
    (204, 227, (18, 3)): (["REGION_PEPPERMINT_PALACE/ROOM_7_12"], "REGION_PEPPERMINT_PALACE/ROOM_7_06"),
    (204, 227, (27, 2)): (["REGION_PEPPERMINT_PALACE/ROOM_7_12"], "REGION_PEPPERMINT_PALACE/ROOM_7_06__LOGIC__HAPPY_NOTES_ENTRY"),
    # 210 -> 209 (Peppermint 7-05 -> 7-CHEST)
    (210, 209, (2, 9)): (["REGION_PEPPERMINT_PALACE/ROOM_7_05"], "REGION_PEPPERMINT_PALACE/ROOM_7_CHEST__LOGIC__UPPER_ENTRY"),
    (210, 209, (2, 20)): (["REGION_PEPPERMINT_PALACE/ROOM_7_05__LOGIC__SNOW_HALL"], "REGION_PEPPERMINT_PALACE/ROOM_7_CHEST__LOGIC__LOWER_MAP"),
    # 228 -> 229 (Peppermint 7-09 -> 7-10)
    (228, 229, (17, 29)): (["REGION_PEPPERMINT_PALACE/ROOM_7_09"], "REGION_PEPPERMINT_PALACE/ROOM_7_10"),
    (228, 229, (23, 29)): (["REGION_PEPPERMINT_PALACE/ROOM_7_09"], "REGION_PEPPERMINT_PALACE/ROOM_7_10__LOGIC__CENTER_WARP"),
    (228, 229, (29, 29)): (["REGION_PEPPERMINT_PALACE/ROOM_7_09"], "REGION_PEPPERMINT_PALACE/ROOM_7_10__LOGIC__RIGHT_SPRAY"),
    # 300 -> 324 (Mustard 4-14 -> Boss)
    (300, 324, (4, 19)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_14"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_BOSS"),
    (300, 324, (11, 19)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_14__LOGIC__CANNON_LEFT"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_BOSS"),
    # 315 -> 323 (Mustard 4-12 -> 4-13)
    (315, 323, (13, 36)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_12"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_13__LOGIC__CANNON_LEFT"),
    (315, 323, (30, 39)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_12"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_13"),
    # 321 -> 308 (Mustard 4-05 -> 4-09)
    (321, 308, (39, 29)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_05"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_09"),
    (321, 308, (43, 29)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_05__LOGIC__RIGHT_ENTRY"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_09"),
    # 323 -> 300 (Mustard 4-13 -> 4-14)
    (323, 300, (13, 18)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_13"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_14"),
    (323, 300, (2, 1)): (["REGION_MUSTARD_MOUNTAIN/ROOM_4_13__LOGIC__CANNON_LEFT"], "REGION_MUSTARD_MOUNTAIN/ROOM_4_14__LOGIC__CANNON_LEFT"),
    # 402 -> 419 (Candy 9-12 -> 9-13)
    (402, 419, (3, 4)): (["REGION_CANDY_CONSTELLATION/ROOM_9_12"], "REGION_CANDY_CONSTELLATION/ROOM_9_13__LOGIC__UPPER_WARP"),
    (402, 419, (3, 15)): (["REGION_CANDY_CONSTELLATION/ROOM_9_12"], "REGION_CANDY_CONSTELLATION/ROOM_9_13"),
    # 512 -> 529 (Cabbage 3-04 -> 3-03)
    (512, 529, (7, 3)): (["REGION_CABBAGE_CAVERN/ROOM_3_04"], "REGION_CABBAGE_CAVERN/ROOM_3_03"),
    (512, 529, (24, 3)): (["REGION_CABBAGE_CAVERN/ROOM_3_04_SUB"], "REGION_CABBAGE_CAVERN/ROOM_3_03__LOGIC__UPPER_LEFT"),
    # 527 -> 515 (Cabbage 3-14 -> 3-15)
    (527, 515, (2, 3)): (["REGION_CABBAGE_CAVERN/ROOM_3_14"], "REGION_CABBAGE_CAVERN/ROOM_3_15_UPPER_ENTRY"),
    (527, 515, (5, 24)): (["REGION_CABBAGE_CAVERN/ROOM_3_14"], "REGION_CABBAGE_CAVERN/ROOM_3_15_LOWER_ENTRY"),
    # 529 -> 512 (Cabbage 3-03 -> 3-04)
    (529, 512, (10, 19)): (["REGION_CABBAGE_CAVERN/ROOM_3_03"], "REGION_CABBAGE_CAVERN/ROOM_3_04"),
    (529, 512, (23, 19)): (["REGION_CABBAGE_CAVERN/ROOM_3_03__LOGIC__UPPER_LEFT"], "REGION_CABBAGE_CAVERN/ROOM_3_04_SUB"),
    # 708 -> 743 (Moonlight 2-01 -> 2-11)
    (708, 743, (6, 3)): (["REGION_MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_LEFT", "REGION_MOONLIGHT_MANSION/ROOM_2_01__LOGIC__RIGHT_TOP"], "REGION_MOONLIGHT_MANSION/ROOM_2_11"),
    (708, 743, (12, 3)): (["REGION_MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_RIGHT", "REGION_MOONLIGHT_MANSION/ROOM_2_01__LOGIC__RIGHT_TOP"], "REGION_MOONLIGHT_MANSION/ROOM_2_11_DEAD_END"),
    # 741 -> 742 (Moonlight 2-14 -> 2-15)
    (741, 742, (19, 8)): (["REGION_MOONLIGHT_MANSION/ROOM_2_14"], "REGION_MOONLIGHT_MANSION/ROOM_2_15"),
    (741, 742, (30, 29)): (["REGION_MOONLIGHT_MANSION/ROOM_2_14_UPPER"], "REGION_MOONLIGHT_MANSION/ROOM_2_15__LOGIC__UPPER_RETURN"),
    # 743 -> 708 (Moonlight 2-11 -> 2-01)
    (743, 708, (23, 29)): (["REGION_MOONLIGHT_MANSION/ROOM_2_11"], "REGION_MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_LEFT"),
    (743, 708, (30, 29)): (["REGION_MOONLIGHT_MANSION/ROOM_2_11_DEAD_END"], "REGION_MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_RIGHT"),
    # Unmodeled ROM shortcuts (kept fixed)
    (117, 192, (3, 9)): (["REGION_RAINBOW_ROUTE/ROOM_1_24"], "REGION_RAINBOW_ROUTE/ROOM_1_HUB_3"),
    (209, 208, (29, 4)): (["REGION_PEPPERMINT_PALACE/ROOM_7_CHEST__LOGIC__BOTTOM_MINOR"], "REGION_PEPPERMINT_PALACE/ROOM_7_03"),
    (570, 590, (3, 7)): (["REGION_RAINBOW_ROUTE/ROOM_1_33"], "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4"),
    (706, 790, (14, 9)): (["REGION_MOONLIGHT_MANSION/ROOM_2_03"], "REGION_MOONLIGHT_MANSION/ROOM_2_HUB"),
}


def _ptr(rom: bytes, offset: int) -> int:
    """Read a little-endian GBA ROM pointer at ``offset`` and return a file offset."""
    val = unpack(rom, "<I", offset)[0] - ROM_BASE
    if not 0 <= val < len(rom):
        raise ValueError(f"Invalid ROM pointer at {offset:#x}")
    return val


def _room_grid(rom: bytes, room_id: int, tables: dict[str, int]) -> tuple[int, int, bytes]:
    """Decode and return ``(width, height, solidity_grid)`` for ``room_id``."""
    props = tables["room_props"] + room_id * 0x28
    fields = unpack(rom, "<20H", props)
    fg_idx, sol_idx = fields[12], fields[13]
    fg_ptr = _ptr(rom, tables["foreground_table"] + fg_idx * 4)
    w2, h2 = unpack(rom, "<HH", fg_ptr)
    width, height = w2 // 2, h2 // 2
    sol_hdr = _ptr(rom, tables["solidity_table"] + sol_idx * 4)
    grid = decode_rl(rom, _ptr(rom, sol_hdr), width * height)
    return width, height, grid


def _is_safe_landing(rom: bytes, room_id: int, sx: int, sy: int, tables: dict[str, int],
                     auto_tiles: set[tuple[int, int]]) -> bool:
    """Return True if tile ``(sx, sy)`` in ``room_id`` is non-solid and not an auto-trigger."""
    w, h, grid = _room_grid(rom, room_id, tables)
    if not (0 <= sx < w and 0 <= sy < h):
        return False
    cell = grid[sy * w + sx]
    if cell in PLAIN_SOLID_CELLS:
        return False
    if (sx, sy) in auto_tiles:
        return False
    return True


def _extract_raw_portals(
    rom: bytes,
    tables: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[int, set[tuple[int, int]]]]:
    """Extract raw portal records and auto-trigger tile sets across all rooms in ``rom``."""
    raw_portals: list[dict[str, Any]] = []
    auto_tiles_by_room: dict[int, set[tuple[int, int]]] = defaultdict(set)

    for room_id in range(ROOM_COUNT):
        fields = unpack(rom, "<20H", tables["room_props"] + room_id * 0x28)
        if fields[0] == 0xFFFF:
            continue
        if room_id in EXCLUDED_INTERNAL_ROOMS:
            continue
        sol_idx, obj_idx, doors_idx = fields[13], fields[16], fields[18]

        # Read completion kind==2 records for matching
        comp_hdr = _ptr(rom, tables["completion_table"] + doors_idx * 4)
        comp_count = unpack(rom, "<B", comp_hdr + 4)[0]
        comp_doors: set[tuple[int, int, int]] = set()
        if comp_count:
            ccur = _ptr(rom, comp_hdr)
            for _ in range(comp_count):
                kind, size = unpack(rom, "<BB", ccur)
                if kind == 2:
                    cdest, csx, csy = unpack(rom, "<HBB", ccur + 4)
                    comp_doors.add((cdest, csx, csy))
                ccur += size

        # Read SpecialTile kind==3 records
        sh = _ptr(rom, tables["solidity_table"] + sol_idx * 4)
        cur = _ptr(rom, sh + 4)
        tiles_by_group: dict[tuple[int, int], list[tuple[int, int, int, int, int, int]]] = defaultdict(list)
        while True:
            kind = unpack(rom, "<B", cur)[0]
            if kind == 0:
                break
            kind, attr, tx, ty, sz = unpack(rom, "<4BH", cur)
            if kind == 3:
                dest, sx, sy, tflags = unpack(rom, "<HBBB", cur + 8)
                if attr != 255:
                    auto_tiles_by_room[room_id].add((tx, ty))
                if dest != room_id:
                    tiles_by_group[(dest, attr)].append((tx, ty, sx, sy, tflags, cur))
            cur += sz

        # Cluster by 8-neighbor adjacency for same (dest, attr); keep same spawn unless
        # horizontal auto-strip (like 232->231 where sx tracks tx).
        for (dest, attr), tlist in sorted(tiles_by_group.items()):
            by_pos = {(tx, ty): (sx, sy, tflags) for tx, ty, sx, sy, tflags, _ in tlist}
            rem = set(by_pos)
            while rem:
                seed = min(rem)
                rem.remove(seed)
                q = deque([seed])
                cluster = [seed]
                s_sx, s_sy, s_tflags = by_pos[seed]
                while q:
                    cx, cy = q.popleft()
                    for nx in range(cx - 1, cx + 2):
                        for ny in range(cy - 1, cy + 2):
                            if (nx, ny) not in rem:
                                continue
                            nsx, nsy, ntflags = by_pos[(nx, ny)]
                            if (nsx, nsy, ntflags) == (s_sx, s_sy, s_tflags) or (
                                attr != 255 and nsy == s_sy and abs(nsx - s_sx) <= 4
                            ):
                                rem.remove((nx, ny))
                                q.append((nx, ny))
                                cluster.append((nx, ny))
                cluster.sort()
                spawns = sorted({by_pos[p][:2] for p in cluster})
                rep_sx, rep_sy = by_pos[cluster[0]][:2]
                comp_matches = sorted([list(c) for c in comp_doors if c[0] == dest and (c[1], c[2]) in spawns])
                raw_portals.append({
                    "kind": "special_tile",
                    "source_native_room": room_id,
                    "vanilla_dest_native_room": dest,
                    "trigger_tiles": [list(p) for p in cluster],
                    "vanilla_spawn_tiles": [rep_sx, rep_sy],
                    "all_spawn_tiles": [list(s) for s in spawns],
                    "collision_attribute": attr,
                    "transition_flags": s_tflags,
                    "completion_entries": comp_matches,
                })

        # Read Warp Stars (0x84) and Fuse Cannons (0x8A)
        oh = _ptr(rom, tables["object_table"] + obj_idx * 4)
        ocur = _ptr(rom, oh)
        slot_index = 0
        while True:
            otype, osize = unpack(rom, "<BB", ocur)
            if osize == 0:
                break
            if otype == 1 and osize >= 0x24:
                tid = unpack(rom, "<B", ocur + 0xC)[0]
                if tid in (WARP_STAR_TYPE, FUSE_CANNON_TYPE):
                    px, py = unpack(rom, "<hh", ocur + 6)
                    if tid == WARP_STAR_TYPE:
                        sx_tile, sy_tile, dest = unpack(rom, "<hhH", ocur + 0x1A)
                        comp_matches = sorted([list(c) for c in comp_doors if c[0] == dest])
                        raw_portals.append({
                            "kind": "warp_star",
                            "source_native_room": room_id,
                            "vanilla_dest_native_room": dest,
                            "trigger_tiles": [[px // 16, py // 16]],
                            "object_position_pixels": [px, py],
                            "object_slot_index": slot_index,
                            "vanilla_spawn_tiles": [sx_tile, sy_tile],
                            "all_spawn_tiles": [[sx_tile, sy_tile]],
                            "collision_attribute": None,
                            "transition_flags": 0,
                            "completion_entries": comp_matches,
                        })
                    else:
                        dest, = unpack(rom, "<H", ocur + 0x12)
                        packed, = unpack(rom, "<H", ocur + 0x18)
                        cx, = unpack(rom, "<b", ocur + 0x19)
                        comp_matches = sorted([list(c) for c in comp_doors if c[0] == dest])
                        raw_portals.append({
                            "kind": "fuse_cannon",
                            "source_native_room": room_id,
                            "vanilla_dest_native_room": dest,
                            "trigger_tiles": [[px // 16, py // 16]],
                            "object_position_pixels": [px, py],
                            "object_slot_index": slot_index,
                            "vanilla_spawn_tiles": [cx, int(packed != 0)],
                            "all_spawn_tiles": [[cx, int(packed != 0)]],
                            "collision_attribute": None,
                            "transition_flags": 0,
                            "completion_entries": comp_matches,
                        })
            ocur += osize
            slot_index += 1

    return raw_portals, auto_tiles_by_room


def build_portals(
    rom: bytes,
    eu_rom: bytes | None = None,
    verify_roms: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    """Build the full ``transition_portals.json`` payload from clean regional GBA ROMs."""
    us_profile = load_rom_profile("us")
    if (
        len(rom) != us_profile.provenance.expected_rom_size
        or hashlib.sha1(rom).hexdigest() != us_profile.provenance.sha1
    ):
        raise ValueError("Expected unmodified USA ROM (SHA-1 mismatch)")

    raw_portals, auto_tiles = _extract_raw_portals(rom, _profile_tables(us_profile))
    verified_rom_sha1s: dict[str, str] = {"us": us_profile.provenance.sha1}
    roms_to_verify: dict[str, bytes] = dict(verify_roms or {})
    if eu_rom is not None:
        roms_to_verify.setdefault("eu", eu_rom)
    for region, region_rom in sorted(roms_to_verify.items()):
        profile = load_rom_profile(region)
        if (
            len(region_rom) != profile.provenance.expected_rom_size
            or hashlib.sha1(region_rom).hexdigest() != profile.provenance.sha1
        ):
            raise ValueError(f"Expected unmodified {region.upper()} ROM (SHA-1 mismatch)")
        region_raw, _ = _extract_raw_portals(region_rom, _profile_tables(profile))
        if raw_portals != region_raw:
            raise ValueError(
                f"US vs {region.upper()} raw portal parity mismatch: {len(raw_portals)} vs {len(region_raw)}"
            )
        verified_rom_sha1s[region] = profile.provenance.sha1

    rooms_json = json.loads(ROOMS_JSON.read_text(encoding="utf-8"))
    wikimap = json.loads(WIKIMAP_JSON.read_text(encoding="utf-8"))
    goal_doors = json.loads(GOAL_DOORS_JSON.read_text(encoding="utf-8"))

    ap_to_native: dict[str, int] = {}
    native_to_title: dict[int, str] = {}
    for row in wikimap["rooms"]:
        nid = row["native_id"]
        native_to_title[nid] = row["wiki_title"] or f"Native {nid}"
        for k in row["ap_keys"]:
            ap_to_native[k] = nid

    # Map (native_src, native_dest) -> list[(ap_src, ap_dst)]
    edge_pairs: dict[tuple[int, int], list[tuple[str, str]]] = defaultdict(list)
    for rname, rdef in rooms_json.items():
        exits = rdef.get("exits", {})
        if isinstance(exits, list):
            exits = {e: None for e in exits}
        overrides = rdef.get("logical_exit_overrides", {})
        for d in exits:
            if d.endswith("__ROOM_CHECK") or d in ("REGION_GAME_START", "REGION_DIMENSION_MIRROR/MAIN"):
                continue
            dest = f"{d}__LOGIC__{overrides[d]}" if d in overrides else d
            if ap_to_native[rname] != ap_to_native[dest]:
                edge_pairs[(ap_to_native[rname], ap_to_native[dest])].append((rname, dest))
        for sr, sv in rdef.get("logical_subregions", {}).items():
            sex = sv.get("exits", {})
            if isinstance(sex, list):
                sex = {e: None for e in sex}
            src = f"{rname}__LOGIC__{sr}"
            for d in sex:
                if d.endswith("__ROOM_CHECK") or d in ("REGION_GAME_START", "REGION_DIMENSION_MIRROR/MAIN"):
                    continue
                if ap_to_native[src] != ap_to_native[d]:
                    edge_pairs[(ap_to_native[src], ap_to_native[d])].append((src, d))

    goal_door_pairs = {(g["source_room"], d["destination_room"]) for g in goal_doors["goals"] for d in g["doors"]}

    # Assign unique portal_ids and compartment bindings
    pair_counters: dict[tuple[int, int], int] = defaultdict(int)
    portals: list[dict[str, Any]] = []
    for raw in raw_portals:
        ns = raw["source_native_room"]
        nd = raw["vanilla_dest_native_room"]
        sx, sy = raw["vanilla_spawn_tiles"]
        pair_counters[(ns, nd)] += 1
        seq = pair_counters[(ns, nd)]
        portal_id = f"P_{ns}_{nd}" if seq == 1 else f"P_{ns}_{nd}_{seq}"

        if nd in (980, 981, 982) and (ns, nd) in goal_door_pairs:
            # Goal game door: find exact source AP region
            srcs = [k for k, n in ap_to_native.items() if n == ns and not k.endswith("__ROOM_CHECK")]
            # Prefer canonical room key
            canon = [k for k in srcs if "__LOGIC__" not in k]
            src_regs = [canon[0]] if canon else [srcs[0]]
            dst_reg = f"SPECIAL_GOAL_MINIGAME_{nd}"
        elif (ns, nd, (sx, sy)) in EXPLICIT_PORTAL_BINDINGS:
            src_regs, dst_reg = EXPLICIT_PORTAL_BINDINGS[(ns, nd, (sx, sy))]
        else:
            aps = edge_pairs.get((ns, nd), [])
            if not aps:
                raise ValueError(f"Unmapped ROM portal {ns} -> {nd} spawn=({sx},{sy})")
            unique_dsts = sorted({d for _, d in aps})
            if len(unique_dsts) != 1:
                raise ValueError(f"Ambiguous destination regions for {ns} -> {nd} spawn=({sx},{sy}): {unique_dsts}")
            src_regs = sorted({s for s, _ in aps})
            dst_reg = unique_dsts[0]

        # Compute landing safety for special_tile / warp_star
        if raw["kind"] == "fuse_cannon" or (raw["kind"] == "warp_star" and (sx < 0 or sy < 0 or (sx == 0 and sy == 0))):
            # Use safe door-like spawn from destination's own outgoing/arrival record when shuffled;
            # negative/zero warp star tile coordinates defer to room default or safe_by_region fallback.
            safe_spawn = None
        else:
            safe = _is_safe_landing(rom, nd, sx, sy, USA_TABLES, auto_tiles.get(nd, set()))
            if not safe and nd not in (980, 981, 982):
                # Check if (sx-1, sy-1) or nearby 1-tile offset is safe (some arrivals spawn 1 tile above floor)
                safe = any(
                    _is_safe_landing(rom, nd, sx + dx, sy + dy, USA_TABLES, auto_tiles.get(nd, set()))
                    for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                )
            safe_spawn = [sx, sy] if safe else None

        # Classify mechanism
        if ns in TUTORIAL_ROOMS or nd in TUTORIAL_ROOMS:
            mech = "fixed_special"
        elif (ns, nd) in ((801, 970), (970, 801)) or (ns == 801 and nd == 909):
            mech = "fixed_special"
        elif (ns, nd) in UNMODELED_FIXED_PAIRS:
            mech = "unmodeled_fixed"
        elif nd in (980, 981, 982):
            mech = "goal_game_door"
        elif nd in BOSS_ARENA_ROOMS:
            mech = "boss_door"
        elif raw["kind"] == "warp_star":
            mech = "warp_star"
        elif raw["kind"] == "fuse_cannon":
            mech = "fuse_cannon"
        elif ns == 801 and nd == 101:
            mech = "central_exit"
        elif (ns == 801 and nd in HUB_ROOMS) or (ns in HUB_ROOMS and nd == 801) or (ns in HUB_ROOMS and nd in HUB_ROOMS):
            mech = "hub_mirror"
        elif nd in WIND_CHUTE_ROOMS:
            mech = "wind_chute_entry"
        elif ns in WIND_CHUTE_ROOMS:
            mech = "wind_chute_exit"
        elif raw["collision_attribute"] != 255:
            mech = "auto_current"
        else:
            mech = "one_way_mirror"  # upgraded to two_way_mirror in pass 2 if physical reciprocal exists

        src_title = native_to_title.get(ns, f"Room {ns}")
        dst_title = native_to_title.get(nd, f"Room {nd}")
        portals.append({
            "portal_id": portal_id,
            "kind": raw["kind"],
            "mechanism": mech,
            "source_native_room": ns,
            "source_regions": src_regs,
            "vanilla_dest_native_room": nd,
            "vanilla_dest_region": dst_reg,
            "trigger_tiles": raw["trigger_tiles"],
            "vanilla_spawn_tiles": raw["vanilla_spawn_tiles"],
            "all_spawn_tiles": raw["all_spawn_tiles"],
            **({"vanilla_spawn_pixels": raw["vanilla_spawn_pixels"]} if "vanilla_spawn_pixels" in raw else {}),
            **({"object_position_pixels": raw["object_position_pixels"],
                "object_slot_index": raw["object_slot_index"]} if "object_slot_index" in raw else {}),
            "collision_attribute": raw["collision_attribute"],
            "transition_flags": raw["transition_flags"],
            "completion_entries": raw["completion_entries"],
            "safe_landing_tiles": safe_spawn,
            "is_two_way": False,
            "reciprocal_portal_id": None,
            "human_label": f"{src_title} -> {dst_title} @{raw['trigger_tiles'][0]}",
        })

    # Pass 2: Physical two-way reciprocity check!
    # Two special_tile mirrors P (A->B) and Q (B->A) with attr==255 form a physical two-way pair iff:
    # 1. Both are currently 'one_way_mirror'
    # 2. P.vanilla_dest_region in Q.source_regions AND Q.vanilla_dest_region in P.source_regions
    # 3. P's spawn lands within Chebyshev distance <= 2 of Q's trigger tiles, AND
    #    Q's spawn lands within Chebyshev distance <= 2 of P's trigger tiles.
    def lands_near(spawn: list[int], triggers: list[list[int]]) -> bool:
        """Return True if ``spawn`` lands within Chebyshev distance 2 of any trigger tile."""
        sx, sy = spawn
        return any(max(abs(sx - tx), abs(sy - ty)) <= 2 for tx, ty in triggers)

    by_rooms: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for p in portals:
        if p["mechanism"] in ("one_way_mirror", "hub_mirror"):
            by_rooms[(p["source_native_room"], p["vanilla_dest_native_room"])].append(p)

    for p in portals:
        if p["mechanism"] not in ("one_way_mirror", "hub_mirror") or p["reciprocal_portal_id"] is not None:
            continue
        candidates = [
            q for q in by_rooms.get((p["vanilla_dest_native_room"], p["source_native_room"]), [])
            if q["reciprocal_portal_id"] is None
            and q["mechanism"] == p["mechanism"]
            and (
                p["mechanism"] == "hub_mirror"
                or (p["vanilla_dest_region"] in q["source_regions"] and q["vanilla_dest_region"] in p["source_regions"])
            )
            and lands_near(p["vanilla_spawn_tiles"], q["trigger_tiles"])
            and lands_near(q["vanilla_spawn_tiles"], p["trigger_tiles"])
        ]
        if candidates:
            if len(candidates) > 1:
                def dist(q_cand: dict[str, Any]) -> int:
                    """Compute symmetric Manhattan spawn-to-trigger distance for tie-breaking."""
                    d1 = min(
                        abs(p["vanilla_spawn_tiles"][0] - tx) + abs(p["vanilla_spawn_tiles"][1] - ty)
                        for tx, ty in q_cand["trigger_tiles"]
                    )
                    d2 = min(
                        abs(q_cand["vanilla_spawn_tiles"][0] - tx) + abs(q_cand["vanilla_spawn_tiles"][1] - ty)
                        for tx, ty in p["trigger_tiles"]
                    )
                    return d1 + d2
                candidates.sort(key=dist)
            q = candidates[0]
            if p["mechanism"] == "one_way_mirror":
                p["mechanism"] = "two_way_mirror"
                q["mechanism"] = "two_way_mirror"
            p["is_two_way"] = True
            q["is_two_way"] = True
            p["reciprocal_portal_id"] = q["portal_id"]
            q["reciprocal_portal_id"] = p["portal_id"]

    # Also ensure every fuse cannon or default-spawn warp star destination room has a safe explicit
    # landing tile derived from the same compartment's nearest connected open-air floor tile.
    safe_list_by_region: dict[str, list[list[int]]] = defaultdict(list)
    for p in portals:
        if p["safe_landing_tiles"] is not None:
            safe_list_by_region[p["vanilla_dest_region"]].append(p["safe_landing_tiles"])
    for p in portals:
        if p["mechanism"] in ("fuse_cannon", "warp_star") and p["safe_landing_tiles"] is None:
            nd = p["vanilla_dest_native_room"]
            w, h, grid = _room_grid(rom, nd, USA_TABLES)
            vx, vy = p["vanilla_spawn_tiles"]
            cx = max(1, min(w - 2, vx))
            cy = max(1, min(h - 2, vy))
            nd_auto = auto_tiles.get(nd, set())
            peers = safe_list_by_region.get(p["vanilla_dest_region"], [])

            reachable_tiles: set[tuple[int, int]] | None = None
            if peers:
                reachable_tiles = set()
                q: deque[tuple[int, int]] = deque()
                for sx0, sy0 in peers:
                    for dy0 in (0, -1, 1):
                        py0 = sy0 + dy0
                        if 0 <= sx0 < w and 0 <= py0 < h and grid[py0 * w + sx0] not in PLAIN_SOLID_CELLS:
                            if (sx0, py0) not in reachable_tiles:
                                reachable_tiles.add((sx0, py0))
                                q.append((sx0, py0))
                            break
                while q:
                    qx, qy = q.popleft()
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = qx + dx, qy + dy
                        if (
                            0 <= nx < w
                            and 0 <= ny < h
                            and (nx, ny) not in reachable_tiles
                            and grid[ny * w + nx] not in PLAIN_SOLID_CELLS
                        ):
                            reachable_tiles.add((nx, ny))
                            q.append((nx, ny))

            best_tile: tuple[int, int, int] | None = None
            for y in range(1, h - 1):
                for x in range(1, w - 1):
                    if reachable_tiles is not None and (x, y) not in reachable_tiles:
                        continue
                    if (
                        grid[y * w + x] == 0
                        and grid[(y - 1) * w + x] == 0
                        and grid[(y + 1) * w + x] in PLAIN_SOLID_CELLS
                        and (x, y) not in nd_auto
                    ):
                        if abs(x - cx) <= 24:
                            cand = (abs(x - cx) + abs(y - cy), y, x)
                            if best_tile is None or cand < best_tile:
                                best_tile = cand
            if best_tile is not None:
                fallback = [best_tile[2], best_tile[1]]
            elif peers:
                px, py = min(peers, key=lambda pt: (abs(pt[0] - cx) + abs(pt[1] - cy), pt[1], pt[0]))
                fallback = [px, py]
            else:
                fallback = None
                for y in range(1, h - 1):
                    if (
                        grid[y * w + cx] not in PLAIN_SOLID_CELLS
                        and grid[(y + 1) * w + cx] != 0
                        and (cx, y) not in nd_auto
                    ):
                        fallback = [cx, y]
                        break
            p["safe_landing_tiles"] = fallback

    return {
        "schema": 1,
        "rom_sha1": us_profile.provenance.sha1,
        "eu_sha1": verified_rom_sha1s.get("eu"),
        "verified_rom_sha1s": verified_rom_sha1s,
        "portals": portals,
    }


def main() -> None:
    """CLI entry point to extract ``transition_portals.json`` from a clean USA ROM."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, required=True, help="Clean USA GBA ROM")
    parser.add_argument("--eu-rom", type=Path, help="Optional clean EU GBA ROM for parity check")
    parser.add_argument(
        "--verify-rom",
        action="append",
        default=[],
        metavar="REGION=PATH",
        help="Additional clean regional ROM(s) to verify raw portal parity against US",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    usa = args.rom.read_bytes()
    eu = args.eu_rom.read_bytes() if args.eu_rom else None
    verify_roms: dict[str, bytes] = {}
    for entry in args.verify_rom:
        if "=" not in entry:
            parser.error(f"Expected REGION=PATH for --verify-rom, got {entry!r}")
        region_name, path_str = entry.split("=", 1)
        verify_roms[region_name.strip().lower()] = Path(path_str).read_bytes()
    payload = build_portals(usa, eu, verify_roms=verify_roms)
    args.output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    from collections import Counter
    mechs = Counter(p["mechanism"] for p in payload["portals"])
    ignored_mechs = ("goal_game_door", "fuse_cannon", "wind_chute_entry", "unmodeled_fixed", "fixed_special")
    unsafe = [
        p["portal_id"]
        for p in payload["portals"]
        if p["safe_landing_tiles"] is None and p["mechanism"] not in ignored_mechs
    ]
    print(f"Wrote {len(payload['portals'])} portals to {args.output}")
    print("Verified regions:", sorted(payload["verified_rom_sha1s"]))
    print("By mechanism:", dict(sorted(mechs.items())))
    print("Unsafe landings:", unsafe)


if __name__ == "__main__":
    main()
