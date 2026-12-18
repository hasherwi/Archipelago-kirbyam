"""Binary ROM mutation helpers for KirbyAM Room Transition Randomization."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
import struct
from typing import Any

from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile
from .room_randomizer import PortalDef, portals_by_id

ROOM_TRANSITIONS_FILE = "room_transitions.json"

AP_ROOM_RANDO_MAGIC = 0x524D4150
AP_ROOM_RANDO_VERSION = 1
AP_ROOM_RANDO_MAX_CANNON_OVERRIDES = 4

_ROOM_COUNT = 983
_WARP_STAR_TYPE = 0x84
_FUSE_CANNON_TYPE = 0x8A
_RL_COMPRESSION_TYPE = 0x30
_PAUSE_MAP_CONNECTING_TILE_MIN = 0xA0
_PAUSE_MAP_AREA_COUNT = 11
_PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE = 12
_PAUSE_MAP_TEXT_LABEL_AREA_BADGE_MIN = 2  # 0=BOSS, 1=GOAL, 2..10=AREA-1..AREA-9


def decode_gba_rl(rom: bytes | bytearray, offset: int) -> tuple[bytes, int]:
    """Decode a GBA BIOS LZ/RL type-0x30 run-length compressed stream.

    Returns ``(decoded_bytes, compressed_byte_length)``.
    """
    if offset < 0 or offset + 4 > len(rom):
        raise ValueError(f"RL stream header out of range at 0x{offset:06X}")
    header = struct.unpack_from("<I", rom, offset)[0]
    if (header & 0xFF) != _RL_COMPRESSION_TYPE:
        raise ValueError(f"Expected GBA RL header (0x30) at 0x{offset:06X}, got 0x{header & 0xFF:02X}")

    uncompressed_size = header >> 8
    pos = offset + 4
    out = bytearray()
    rom_len = len(rom)

    while len(out) < uncompressed_size:
        if pos >= rom_len:
            raise ValueError(f"Truncated GBA RL stream at 0x{offset:06X}")
        flag = rom[pos]
        pos += 1
        if flag & 0x80:
            run_len = (flag & 0x7F) + 3
            if pos >= rom_len:
                raise ValueError(f"Truncated GBA RL RLE run at 0x{offset:06X}")
            val = rom[pos]
            pos += 1
            out.extend([val] * run_len)
        else:
            run_len = (flag & 0x7F) + 1
            if pos + run_len > rom_len:
                raise ValueError(f"Truncated GBA RL literal run at 0x{offset:06X}")
            out.extend(rom[pos:pos + run_len])
            pos += run_len

    return bytes(out[:uncompressed_size]), pos - offset


def encode_gba_rl(data: bytes) -> bytes:
    """Encode raw bytes into a valid GBA BIOS 0x30 run-length compressed stream."""
    n = len(data)
    out = bytearray(struct.pack("<I", _RL_COMPRESSION_TYPE | (n << 8)))
    i = 0
    lit = bytearray()

    def _flush_lit() -> None:
        if not lit:
            return
        for start in range(0, len(lit), 128):
            chunk = lit[start:start + 128]
            out.append(len(chunk) - 1)
            out.extend(chunk)
        lit.clear()

    while i < n:
        b = data[i]
        run = 1
        while i + run < n and data[i + run] == b and run < 130:
            run += 1

        use_rle = False
        if run >= 4:
            use_rle = True
        elif run == 3:
            if not lit or i + 3 == n:
                use_rle = True
            else:
                nb = data[i + 3]
                next_run = 1
                while i + 3 + next_run < n and data[i + 3 + next_run] == nb and next_run < 4:
                    next_run += 1
                if next_run >= 4:
                    use_rle = True

        if use_rle:
            _flush_lit()
            out.append(0x80 | (run - 3))
            out.append(b)
            i += run
        else:
            lit.append(b)
            if len(lit) == 128:
                _flush_lit()
            i += 1

    _flush_lit()
    return bytes(out)


def pack_room_rando_config(
    enabled: bool,
    cannon_overrides: Sequence[tuple[int, int, int, int, int]] = (),
) -> bytes:
    """Pack ``ApRoomRandoConfig`` (40 bytes) matching ``room_rando_runtime_logic.h``."""
    if len(cannon_overrides) > AP_ROOM_RANDO_MAX_CANNON_OVERRIDES:
        raise ValueError(
            f"Too many cannon overrides ({len(cannon_overrides)} > {AP_ROOM_RANDO_MAX_CANNON_OVERRIDES})"
        )
    buf = bytearray(
        struct.pack(
            "<IHBB",
            AP_ROOM_RANDO_MAGIC,
            AP_ROOM_RANDO_VERSION,
            1 if enabled else 0,
            len(cannon_overrides),
        )
    )
    for idx in range(AP_ROOM_RANDO_MAX_CANNON_OVERRIDES):
        if idx < len(cannon_overrides):
            src_room, dest_room, spawn_x, spawn_y, flags = cannon_overrides[idx]
            buf.extend(
                struct.pack(
                    "<HHBBH",
                    src_room & 0xFFFF,
                    dest_room & 0xFFFF,
                    spawn_x & 0xFF,
                    spawn_y & 0xFF,
                    flags & 0xFFFF,
                )
            )
        else:
            buf.extend(bytes(8))
    return bytes(buf)


ROOM_RANDO_CONFIG_OFF: bytes = pack_room_rando_config(False, ())
ROOM_RANDO_CONFIG_ROM_OFFSET: int = DEFAULT_ROM_PROFILE.extension_offset("room_rando_config")


def _read_ptr(rom: bytes | bytearray, offset: int, rom_base: int) -> int:
    """Read a little-endian 32-bit ROM pointer at *offset* and convert to file offset."""
    addr = int(struct.unpack_from("<I", rom, offset)[0])
    rel = addr - rom_base
    if not (0 <= rel < len(rom)):
        raise ValueError(f"ROM pointer 0x{addr:08X} at offset 0x{offset:06X} out of range")
    return rel


def _arrival_target_coords(arrival_portal: PortalDef) -> tuple[int, int, int]:
    """Return ``(native_room, spawn_tile_x, spawn_tile_y)`` for *arrival_portal*."""
    sx, sy = arrival_portal.safe_landing_tiles or arrival_portal.vanilla_spawn_tiles
    return arrival_portal.vanilla_dest_native_room, sx, sy


def _blank_pause_area_map_area_badges(buf: bytearray, profile: RomProfile) -> None:
    """Drop AREA-1..AREA-9 destination badges from Pause Area Maps 1..9 while preserving BOSS/GOAL."""
    offsets_table = profile.table_offset("area_map_text_label_offsets")
    counts_table = profile.table_offset("area_map_text_label_counts")
    labels_base = profile.table_offset("area_map_text_labels")
    offsets = struct.unpack_from(f"<{_PAUSE_MAP_AREA_COUNT}H", buf, offsets_table)

    for area_id in range(1, 10):
        orig_count = buf[counts_table + area_id]
        if orig_count == 0:
            continue
        slice_start = labels_base + offsets[area_id] * _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE
        kept: list[bytes] = []
        for idx in range(orig_count):
            entry_off = slice_start + idx * _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE
            entry = bytes(buf[entry_off:entry_off + _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE])
            label_type = entry[3]
            if label_type < _PAUSE_MAP_TEXT_LABEL_AREA_BADGE_MIN:
                kept.append(entry)
        for idx, entry in enumerate(kept):
            dest_off = slice_start + idx * _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE
            buf[dest_off:dest_off + _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE] = entry
        cleared_len = (orig_count - len(kept)) * _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE
        if cleared_len > 0:
            cleared_off = slice_start + len(kept) * _PAUSE_MAP_TEXT_LABEL_ENTRY_SIZE
            buf[cleared_off:cleared_off + cleared_len] = bytes(cleared_len)
        buf[counts_table + area_id] = len(kept)


def _blank_pause_area_maps(buf: bytearray, profile: RomProfile) -> None:
    """Erase connecting arrows/lines and AREA-X badges from Pause Area Maps 1..9 in-place."""
    offsets_table = profile.table_offset("area_map_tilemap_offsets")
    tilemaps_base = profile.table_offset("area_map_tilemaps")
    offsets = struct.unpack_from(f"<{_PAUSE_MAP_AREA_COUNT}I", buf, offsets_table)

    for area_id in range(1, 10):
        start = tilemaps_base + offsets[area_id]
        raw_tiles, consumed_len = decode_gba_rl(buf, start)
        blanked = bytes(0 if b >= _PAUSE_MAP_CONNECTING_TILE_MIN else b for b in raw_tiles)
        reencoded = encode_gba_rl(blanked)
        if len(reencoded) > consumed_len:
            raise ValueError(
                f"Pause Area Map {area_id} re-compressed size ({len(reencoded)}) "
                f"exceeds original ROM slot ({consumed_len})"
            )
        buf[start:start + len(reencoded)] = reencoded
        if len(reencoded) < consumed_len:
            buf[start + len(reencoded):start + consumed_len] = bytes(consumed_len - len(reencoded))

    _blank_pause_area_map_area_badges(buf, profile)


def apply_room_transitions_to_rom(
    rom: bytes,
    payload: dict[str, Any],
    profile: RomProfile,
) -> bytes:
    """Mutate a KirbyAM GBA ROM in memory according to serialized room transition data."""
    if not payload.get("enabled"):
        return rom

    assignments_raw = payload.get("portal_assignments") or {}
    pby_id = portals_by_id()
    rom_base = profile.linker.rom_base
    room_props_off = profile.room_props_offset
    room_props_stride = profile.table_offset("room_props_stride")
    solidity_table_off = profile.table_offset("solidity_table")
    object_table_off = profile.table_offset("object_table")
    completion_table_off = profile.table_offset("completion_table")

    buf = bytearray(rom)

    # Track per-source-room reassigned portals so COMPLETION_TABLE[doorsIdx] can be
    # synchronized cleanly in a single pass per room without double-rewrites.
    reassigned_by_room: dict[int, list[tuple[PortalDef, int, int, int]]] = defaultdict(list)
    cannon_overrides: list[tuple[int, int, int, int, int]] = []
    room_dest_portal_counts: dict[tuple[int, int], int] = defaultdict(int)
    for portal in pby_id.values():
        room_dest_portal_counts[(portal.source_native_room, portal.vanilla_dest_native_room)] += 1

    for src_id, arrival_id in sorted(assignments_raw.items()):
        if src_id == arrival_id:
            continue
        src_portal = pby_id[str(src_id)]
        arrival_portal = pby_id[str(arrival_id)]
        new_dest, new_sx, new_sy = _arrival_target_coords(arrival_portal)
        new_flags = arrival_portal.transition_flags & 0xFF

        src_room = src_portal.source_native_room
        if not (0 <= src_room < _ROOM_COUNT):
            raise ValueError(f"Invalid source room ID {src_room} for portal {src_id}")
        fields = struct.unpack_from("<20H", buf, room_props_off + src_room * room_props_stride)
        sol_idx, obj_idx = fields[13], fields[16]

        reassigned_by_room[src_room].append((src_portal, new_dest, new_sx, new_sy))

        if src_portal.kind == "special_tile":
            sol_hdr = _read_ptr(buf, solidity_table_off + sol_idx * 4, rom_base)
            cur = _read_ptr(buf, sol_hdr + 4, rom_base)
            trigger_set = set(src_portal.trigger_tiles)
            matched = 0
            while True:
                kind = buf[cur]
                if kind == 0:
                    break
                kind, _attr, tx, ty, sz = struct.unpack_from("<4BH", buf, cur)
                if kind == 3 and (tx, ty) in trigger_set:
                    dest = struct.unpack_from("<H", buf, cur + 8)[0]
                    if dest == src_portal.vanilla_dest_native_room:
                        struct.pack_into("<HBBB", buf, cur + 8, new_dest, new_sx & 0xFF, new_sy & 0xFF, new_flags)
                        matched += 1
                cur += sz
            if matched < len(trigger_set):
                raise ValueError(
                    f"Matched {matched}/{len(trigger_set)} SpecialTile records for portal {src_id} in room {src_room}"
                )

        elif src_portal.kind in ("warp_star", "fuse_cannon"):
            if src_portal.object_slot_index is None:
                raise ValueError(f"Missing object_slot_index for {src_portal.kind} portal {src_id}")
            obj_hdr = _read_ptr(buf, object_table_off + obj_idx * 4, rom_base)
            ocur = _read_ptr(buf, obj_hdr, rom_base)
            slot_index = 0
            found_obj = False
            expected_tid = _WARP_STAR_TYPE if src_portal.kind == "warp_star" else _FUSE_CANNON_TYPE
            while True:
                otype, osize = struct.unpack_from("<BB", buf, ocur)
                if osize == 0:
                    break
                if slot_index == src_portal.object_slot_index:
                    if otype != 1 or osize < 0x24 or buf[ocur + 0xC] != expected_tid:
                        raise ValueError(
                            f"Object slot {slot_index} mismatch for portal {src_id} in room {src_room}"
                        )
                    if src_portal.kind == "warp_star":
                        orig_dest = struct.unpack_from("<H", buf, ocur + 0x1E)[0]
                        if orig_dest != src_portal.vanilla_dest_native_room:
                            raise ValueError(
                                f"Warp Star dest mismatch for {src_id}: expected "
                                f"{src_portal.vanilla_dest_native_room}, found {orig_dest}"
                            )
                        struct.pack_into("<hhH", buf, ocur + 0x1A, new_sx, new_sy, new_dest)
                    else:
                        orig_dest = struct.unpack_from("<H", buf, ocur + 0x12)[0]
                        if orig_dest != src_portal.vanilla_dest_native_room:
                            raise ValueError(
                                f"Fuse Cannon dest mismatch for {src_id}: expected "
                                f"{src_portal.vanilla_dest_native_room}, found {orig_dest}"
                            )
                        struct.pack_into("<H", buf, ocur + 0x12, new_dest)
                        if src_id != arrival_id:
                            cannon_overrides.append((src_room, new_dest, new_sx & 0xFF, new_sy & 0xFF, 0))
                    found_obj = True
                    break
                ocur += osize
                slot_index += 1
            if not found_obj:
                raise ValueError(
                    f"Object slot {src_portal.object_slot_index} not found for portal {src_id} in room {src_room}"
                )
        else:
            raise ValueError(f"Unsupported shuffled portal kind {src_portal.kind!r} for {src_id}")

    # Sync COMPLETION_TABLE[doorsIdx] kind==2 entries against reassigned portals.
    for src_room, entries in sorted(reassigned_by_room.items()):
        fields = struct.unpack_from("<20H", buf, room_props_off + src_room * room_props_stride)
        doors_idx = fields[18]
        comp_hdr = _read_ptr(buf, completion_table_off + doors_idx * 4, rom_base)
        comp_count = buf[comp_hdr + 4]
        if not comp_count:
            continue
        by_vanilla_triple: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        by_vanilla_dest: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
        for src_portal, new_dest, new_sx, new_sy in entries:
            target_tuple = (new_dest, new_sx & 0xFF, new_sy & 0xFF)
            for c_triple in src_portal.completion_entries:
                by_vanilla_triple[c_triple] = target_tuple
            by_vanilla_dest[src_portal.vanilla_dest_native_room].append(target_tuple)

        ccur = _read_ptr(buf, comp_hdr, rom_base)
        patched_offsets: set[int] = set()
        for _ in range(comp_count):
            kind, size = struct.unpack_from("<BB", buf, ccur)
            if kind == 2 and ccur not in patched_offsets:
                cdest, csx, csy = struct.unpack_from("<HBB", buf, ccur + 4)
                replacement = by_vanilla_triple.get((cdest, csx, csy))
                if replacement is None and room_dest_portal_counts.get((src_room, cdest), 0) == 1:
                    dest_matches = by_vanilla_dest.get(cdest, ())
                    if len(dest_matches) == 1:
                        replacement = dest_matches[0]
                if replacement is not None:
                    struct.pack_into("<HBB", buf, ccur + 4, *replacement)
                    patched_offsets.add(ccur)
            ccur += size

    # Write ApRoomRandoConfig (even when cannon_overrides is empty) so native checks stay valid.
    room_rando_offset = profile.extension_offset("room_rando_config")
    cfg_bytes = pack_room_rando_config(True, cannon_overrides)
    buf[room_rando_offset:room_rando_offset + len(cfg_bytes)] = cfg_bytes

    _blank_pause_area_maps(buf, profile)
    return bytes(buf)
