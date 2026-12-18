"""Unit tests for binary room-transition ROM patching and client transition tracking."""
from __future__ import annotations

import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from worlds.Files import APTokenTypes
from ..client import KirbyAmClient, _build_kirbyam_command_processor
from ..conditional_routes import CANDY_FUSE as candy912_fuse
from ..enemy_ability_runtime_patch import ENEMY_SOURCE_CONFIG_LEGACY, ENEMY_SOURCE_CONFIG_ROM_OFFSET, STATUE_CONFIG_EMPTY, STATUE_CONFIG_ROM_OFFSET
from ..enemy_health_scaling import BOSS_HEALTH_TABLE_OFFSET
from ..phone_protocol import PHONE_CONFIG_FILE, PHONE_ENABLED_CONFIG
from ..retain_ability import RETAIN_ABILITY_CONFIG_OFF, RETAIN_ABILITY_CONFIG_ROM_OFFSET
from ..reward_art_config import REWARD_ART_CONFIG_EMPTY, REWARD_ART_CONFIG_ROM_OFFSET
from ..rom import (
    AREA_KEYS_CONFIG_ON,
    AREA_KEYS_CONFIG_ROM_OFFSET,
    ENEMY_HEALTH_MULTIPLIER_FILE,
    HEALTH_INITIAL_ROM_OFFSET,
    KirbyAmPatchExtension,
    KirbyAmProcedurePatch,
    ROOM_VISIT_ART_CONFIG_ROM_OFFSET,
    ROOM_VISIT_ART_CORE_ONLY,
)
from ..rom_profile import DEFAULT_ROM_PROFILE, load_rom_profile
from ..room_randomizer import portals_by_id
from ..room_transition_rom import (
    AP_ROOM_RANDO_MAGIC,
    AP_ROOM_RANDO_VERSION,
    ROOM_TRANSITIONS_FILE,
    apply_room_transitions_to_rom,
    decode_gba_rl,
    encode_gba_rl,
    pack_room_rando_config,
)
from ..vitality import HEALTH_CONFIG_MAGIC


def test_gba_rl_round_trip() -> None:
    samples = [
        bytes(64),
        bytes(range(256)),
        b"\x00\x01\x02" + b"\xAA" * 135 + b"\x03\x04\x05\x05\x05\xFF" * 10,
        bytes([0x12] * 3 + [0x34] * 2 + [0x56] * 3 + [0x78] * 4 + [0x9A] * 1 + [0xBC] * 3),
    ]
    for raw in samples:
        encoded = encode_gba_rl(raw)
        decoded, consumed = decode_gba_rl(encoded, 0)
        assert decoded == raw
        assert consumed == len(encoded)


def test_pack_room_rando_config_layout() -> None:
    packed = pack_room_rando_config(
        True,
        [(105, 315, 7, 12, 0), (528, 709, 250, 9, 1)],
    )
    assert len(packed) == 40
    magic, version, enabled, count = struct.unpack_from("<IHBB", packed, 0)
    assert magic == AP_ROOM_RANDO_MAGIC
    assert version == AP_ROOM_RANDO_VERSION
    assert enabled == 1
    assert count == 2
    assert struct.unpack_from("<HHBBH", packed, 8) == (105, 315, 7, 12, 0)
    assert struct.unpack_from("<HHBBH", packed, 16) == (528, 709, 250, 9, 1)
    assert struct.unpack_from("<HHBBH", packed, 24) == (0, 0, 0, 0, 0)


def _write_ptr(buf: bytearray, offset: int, target_offset: int, rom_base: int) -> None:
    struct.pack_into("<I", buf, offset, rom_base + target_offset)


@pytest.mark.parametrize("region", ("us", "us-vc", "eu", "eu-vc", "jp-rev1"))
def test_apply_room_transitions_synthetic_rom(region: str) -> None:
    profile = load_rom_profile(region)
    rom_base = profile.linker.rom_base
    room_props_off = profile.room_props_offset
    stride = profile.table_offset("room_props_stride")
    sol_tbl = profile.table_offset("solidity_table")
    obj_tbl = profile.table_offset("object_table")
    comp_tbl = profile.table_offset("completion_table")
    map_offs_tbl = profile.table_offset("area_map_tilemap_offsets")
    map_base = profile.table_offset("area_map_tilemaps")
    label_offs_tbl = profile.table_offset("area_map_text_label_offsets")
    label_cnts_tbl = profile.table_offset("area_map_text_label_counts")
    label_base = profile.table_offset("area_map_text_labels")
    room_rando_off = profile.extension_offset("room_rando_config")

    needed_end = max(
        room_props_off + 983 * stride,
        sol_tbl + 300 * 4,
        obj_tbl + 300 * 4,
        comp_tbl + 300 * 4,
        map_offs_tbl + 11 * 4,
        map_base + 0x2000,
        label_cnts_tbl + 11,
        label_base + 74 * 12,
        room_rando_off + 64,
    )
    buf = bytearray(needed_end)
    buf[0xAC:0xB0] = profile.provenance.game_code.encode("ascii")
    buf[0xB0:0xB2] = profile.provenance.maker_code.encode("ascii")

    pby_id = portals_by_id()
    sp_src = next(p for p in pby_id.values() if p.kind == "special_tile" and p.mechanism == "two_way_mirror")
    sp_dst = next(
        p for p in pby_id.values()
        if p.kind == "special_tile" and p.vanilla_dest_native_room != sp_src.vanilla_dest_native_room
    )
    ws_src = next(p for p in pby_id.values() if p.kind == "warp_star" and p.source_native_room != sp_src.source_native_room)
    cn_src = next(
        p for p in pby_id.values()
        if p.kind == "fuse_cannon" and p.source_native_room not in {sp_src.source_native_room, ws_src.source_native_room}
    )

    cursor = map_base + 0x200
    # Area map tilemaps (all 11 areas; 1..9 contain connecting tiles >= 0xA0)
    offsets = []
    for aid in range(11):
        raw = bytes([0x10, 0x22, 0xA1, 0xFB, 0x00, 0x00, 0x00, 0xA5] * 4)
        enc = encode_gba_rl(raw)
        offsets.append(cursor - map_base)
        buf[cursor:cursor + len(enc)] = enc
        cursor += len(enc) + 4
    struct.pack_into("<11I", buf, map_offs_tbl, *offsets)

    # Text labels: each Area 1..9 has BOSS (0), an AREA-X badge (>=2), and GOAL (1).
    label_offsets: list[int] = [0]
    label_counts: list[int] = [0]
    lbl_idx = 0
    for aid in range(1, 10):
        label_offsets.append(lbl_idx)
        entries = (
            (0x100 + aid, aid, 0, 0x20 + aid, 0x40),
            (0x200 + aid, aid, 2 + (aid % 9), 0x60 + aid, 0x80),
            (0x300 + aid, aid, 1, 0xA0 + aid, 0xC0),
        )
        for rec in entries:
            struct.pack_into("<HBBii", buf, label_base + lbl_idx * 12, *rec)
            lbl_idx += 1
        label_counts.append(len(entries))
    label_offsets.append(lbl_idx)
    label_counts.append(0)
    struct.pack_into("<11H", buf, label_offs_tbl, *label_offsets)
    buf[label_cnts_tbl:label_cnts_tbl + 11] = bytes(label_counts)

    def _alloc(size: int) -> int:
        nonlocal cursor
        off = cursor
        cursor += size
        if cursor > len(buf):
            buf.extend(bytes(cursor - len(buf) + 1024))
        return off

    # Populate special_tile source room (sol_idx=1, doors_idx=1)
    sp_room = sp_src.source_native_room
    struct.pack_into("<20H", buf, room_props_off + sp_room * stride, *([0] * 13 + [1, 0, 0, 1, 0, 1, 0]))
    sol_hdr = _alloc(8)
    sol_rec = _alloc(16)
    _write_ptr(buf, sol_tbl + 4, sol_hdr, rom_base)
    _write_ptr(buf, sol_hdr + 4, sol_rec, rom_base)
    tx, ty = sp_src.trigger_tiles[0]
    struct.pack_into("<4BH", buf, sol_rec, 3, sp_src.collision_attribute or 255, tx, ty, 14)
    struct.pack_into("<HBBB", buf, sol_rec + 8, sp_src.vanilla_dest_native_room, *sp_src.vanilla_spawn_tiles, 0x77)

    comp_hdr = _alloc(8)
    comp_rec = _alloc(8)
    _write_ptr(buf, comp_tbl + 4, comp_hdr, rom_base)
    _write_ptr(buf, comp_hdr, comp_rec, rom_base)
    buf[comp_hdr + 4] = 1
    struct.pack_into("<BB", buf, comp_rec, 2, 8)
    if sp_src.completion_entries:
        cdest, csx, csy = sp_src.completion_entries[0]
    else:
        cdest, csx, csy = sp_src.vanilla_dest_native_room, *sp_src.vanilla_spawn_tiles
    struct.pack_into("<HBB", buf, comp_rec + 4, cdest, csx, csy)

    # Populate Warp Star source room (obj_idx=2, slot 0..object_slot_index)
    ws_room = ws_src.source_native_room
    struct.pack_into("<20H", buf, room_props_off + ws_room * stride, *([0] * 16 + [2, 0, 2, 0]))
    ws_oh = _alloc(4)
    ws_slots = _alloc((ws_src.object_slot_index + 2) * 0x24)
    _write_ptr(buf, obj_tbl + 2 * 4, ws_oh, rom_base)
    _write_ptr(buf, ws_oh, ws_slots, rom_base)
    for i in range(ws_src.object_slot_index + 1):
        rec = ws_slots + i * 0x24
        if i == ws_src.object_slot_index:
            buf[rec] = 1
            buf[rec + 1] = 0x24
            buf[rec + 0xC] = 0x84
            struct.pack_into("<hhH", buf, rec + 0x1A, *ws_src.vanilla_spawn_tiles, ws_src.vanilla_dest_native_room)
        else:
            buf[rec] = 1
            buf[rec + 1] = 0x24
            buf[rec + 0xC] = 0x01
    _write_ptr(buf, comp_tbl + 2 * 4, _alloc(8), rom_base)

    # Populate Fuse Cannon source room (obj_idx=3)
    cn_room = cn_src.source_native_room
    struct.pack_into("<20H", buf, room_props_off + cn_room * stride, *([0] * 16 + [3, 0, 3, 0]))
    cn_oh = _alloc(4)
    cn_slots = _alloc((cn_src.object_slot_index + 2) * 0x24)
    _write_ptr(buf, obj_tbl + 3 * 4, cn_oh, rom_base)
    _write_ptr(buf, cn_oh, cn_slots, rom_base)
    for i in range(cn_src.object_slot_index + 1):
        rec = cn_slots + i * 0x24
        if i == cn_src.object_slot_index:
            buf[rec] = 1
            buf[rec + 1] = 0x24
            buf[rec + 0xC] = 0x8A
            struct.pack_into("<H", buf, rec + 0x12, cn_src.vanilla_dest_native_room)
        else:
            buf[rec] = 1
            buf[rec + 1] = 0x24
            buf[rec + 0xC] = 0x01
    _write_ptr(buf, comp_tbl + 3 * 4, _alloc(8), rom_base)

    clean_bytes = bytes(buf)

    # Disabled mode must be strict byte-for-byte no-op.
    assert apply_room_transitions_to_rom(clean_bytes, {"enabled": False}, profile) == clean_bytes

    payload = {
        "enabled": True,
        "portal_assignments": {
            sp_src.portal_id: sp_dst.portal_id,
            ws_src.portal_id: sp_dst.portal_id,
            cn_src.portal_id: sp_dst.portal_id,
        },
    }
    mutated = apply_room_transitions_to_rom(clean_bytes, payload, profile)
    expected_sx, expected_sy = sp_dst.safe_landing_tiles or sp_dst.vanilla_spawn_tiles
    expected_dest = sp_dst.vanilla_dest_native_room

    # Verify SpecialTile + attribute/flags swap
    assert struct.unpack_from("<HBBB", mutated, sol_rec + 8) == (
        expected_dest, expected_sx, expected_sy, sp_dst.transition_flags & 0xFF
    )
    # Verify COMPLETION_TABLE sync
    assert struct.unpack_from("<HBB", mutated, comp_rec + 4) == (expected_dest, expected_sx, expected_sy)
    # Verify Warp Star ObjectTemplate
    ws_target_rec = ws_slots + ws_src.object_slot_index * 0x24
    assert struct.unpack_from("<hhH", mutated, ws_target_rec + 0x1A) == (expected_sx, expected_sy, expected_dest)
    # Verify Fuse Cannon ObjectTemplate + ApRoomRandoConfig
    cn_target_rec = cn_slots + cn_src.object_slot_index * 0x24
    assert struct.unpack_from("<H", mutated, cn_target_rec + 0x12)[0] == expected_dest
    magic, version, enabled, count = struct.unpack_from("<IHBB", mutated, room_rando_off)
    assert (magic, version, enabled, count) == (AP_ROOM_RANDO_MAGIC, AP_ROOM_RANDO_VERSION, 1, 1)
    assert struct.unpack_from("<HHBBH", mutated, room_rando_off + 8) == (
        cn_room, expected_dest, expected_sx, expected_sy, 0
    )

    # Verify Pause Area Maps 1..9 had >=0xA0 blanked and <0xA0 preserved, while Map 0 stayed untouched.
    m0, _ = decode_gba_rl(mutated, map_base + offsets[0])
    assert any(b >= 0xA0 for b in m0)
    for aid in range(1, 10):
        dec, _ = decode_gba_rl(mutated, map_base + offsets[aid])
        orig, _ = decode_gba_rl(clean_bytes, map_base + offsets[aid])
        assert all(b < 0xA0 for b in dec)
        assert [b for b in dec if b != 0] == [b for b in orig if 0 < b < 0xA0]
        assert mutated[label_cnts_tbl + aid] == 2
        slice_off = label_base + label_offsets[aid] * 12
        kept0 = struct.unpack_from("<HBBii", mutated, slice_off)
        kept1 = struct.unpack_from("<HBBii", mutated, slice_off + 12)
        assert kept0 == (0x100 + aid, aid, 0, 0x20 + aid, 0x40)
        assert kept1 == (0x300 + aid, aid, 1, 0xA0 + aid, 0xC0)
        assert mutated[slice_off + 24:slice_off + 36] == bytes(12)


def test_patch_extension_no_op_when_disabled() -> None:
    patch = KirbyAmProcedurePatch()
    buf = bytes(0x200)
    # Missing file -> no-op
    assert KirbyAmPatchExtension.apply_room_transitions(patch, buf, ROOM_TRANSITIONS_FILE) == buf
    # Explicitly disabled -> no-op
    patch.write_file(ROOM_TRANSITIONS_FILE, json.dumps({"enabled": False}).encode("utf-8"))
    assert KirbyAmPatchExtension.apply_room_transitions(patch, buf, ROOM_TRANSITIONS_FILE) == buf


def test_client_discovered_transitions_datastorage_and_cmd_entrances() -> None:
    client = KirbyAmClient()
    client.initialize_client()
    stored: dict[str, object] = {}
    sent: list[dict] = []

    class DummyProcessor:
        def __init__(self, ctx) -> None:
            self.ctx = ctx
            self.lines: list[str] = []

        def output(self, text: str) -> None:
            self.lines.append(text)

    ctx = SimpleNamespace(
        game=KirbyAmClient.game,
        team=0,
        slot=2,
        stored_data=stored,
        client_handler=client,
        slot_data={"experimental_room_transition_randomization": 1},
        set_notify=lambda key: stored.setdefault(key, []),
    )

    async def _fake_send(_ctx, msgs):
        sent.extend(msgs)

    with patch("worlds.kirbyam.runtime_session.send_msgs", side_effect=_fake_send):
        asyncio.run(client._maybe_record_discovered_transition(ctx, 101, 210))
        # Duplicate edge does not emit a redundant Set update
        asyncio.run(client._maybe_record_discovered_transition(ctx, 101, 210))
        # Unsentinel/internal rooms ignored
        asyncio.run(client._maybe_record_discovered_transition(ctx, 101, 0xFFFF))

    assert client._discovered_transitions == {(101, 210)}
    assert len(sent) == 1
    assert sent[0]["cmd"] == "Set"
    assert sent[0]["key"] == "kirbyam_discovered_transitions_0_2"
    assert sent[0]["operations"] == [{"operation": "replace", "value": [[101, 210]]}]

    proc_cls = _build_kirbyam_command_processor(DummyProcessor)
    proc = proc_cls(ctx)
    assert proc._cmd_entrances() is True
    assert any("Rainbow Route - Room 01 (101) ->" in line and "(210)" in line for line in proc.lines)

    proc.lines.clear()
    assert proc._cmd_entrances("peppermint") is True
    assert any("Peppermint Palace" in line for line in proc.lines)

    # When slot_data carries room_transitions.portal_assignments, non-portal warps
    # (e.g. Phone L returns or boss/death warps) must not be recorded as transitions.
    pby_id = portals_by_id()
    sample_portal = next(p for p in pby_id.values() if p.portal_id == "P_101_106")
    client._reset_reconnect_transient_state()
    assert client._discovered_transitions == set()
    ctx.slot_data = {
        "experimental_room_transition_randomization": 1,
        "room_transitions": {
            "portal_assignments": {"P_101_106": "P_101_106"},
        },
    }
    sent.clear()
    with patch("worlds.kirbyam.runtime_session.send_msgs", side_effect=_fake_send):
        # Bogus warp 101 -> 801 (no portal P_101_801 exists) is rejected
        asyncio.run(client._maybe_record_discovered_transition(ctx, 101, 801))
        # Valid portal transition 101 -> 106 is recorded
        asyncio.run(client._maybe_record_discovered_transition(
            ctx, sample_portal.source_native_room, sample_portal.vanilla_dest_native_room
        ))
    assert client._discovered_transitions == {(sample_portal.source_native_room, sample_portal.vanilla_dest_native_room)}
    assert len(sent) == 1

    ctx.slot_data = {"experimental_room_transition_randomization": 0}
    proc.lines.clear()
    assert proc._cmd_entrances() is True
    assert proc.lines == ["Room Transition Randomization is not enabled for this slot."]


def test_partial_special_tile_match_raises_and_parallel_completion_protected() -> None:
    profile = load_rom_profile("us")
    rom_base = profile.linker.rom_base
    room_props_off = profile.room_props_offset
    stride = profile.table_offset("room_props_stride")
    sol_tbl = profile.table_offset("solidity_table")
    comp_tbl = profile.table_offset("completion_table")
    map_offs_tbl = profile.table_offset("area_map_tilemap_offsets")
    map_base = profile.table_offset("area_map_tilemaps")
    room_rando_off = profile.extension_offset("room_rando_config")

    pby_id = portals_by_id()
    # Pick a special_tile portal with >= 2 trigger tiles, and a room with 2 portals to same dest (174->173)
    multi_tile = next(p for p in pby_id.values() if p.kind == "special_tile" and len(p.trigger_tiles) >= 2)
    par_a = pby_id["P_174_173"]
    par_b = pby_id["P_174_173_2"]
    dst_portal = next(p for p in pby_id.values() if p.kind == "special_tile" and p.vanilla_dest_native_room not in {multi_tile.vanilla_dest_native_room, 173})

    needed_end = max(
        room_props_off + 983 * stride,
        sol_tbl + 300 * 4,
        comp_tbl + 300 * 4,
        map_offs_tbl + 11 * 4,
        map_base + 0x2000,
        room_rando_off + 64,
    )
    buf = bytearray(needed_end)
    buf[0xAC:0xB0] = profile.provenance.game_code.encode("ascii")
    buf[0xB0:0xB2] = profile.provenance.maker_code.encode("ascii")
    cursor = map_base + 0x200
    offsets = []
    for _ in range(11):
        enc = encode_gba_rl(bytes([0x10, 0x22] * 4))
        offsets.append(cursor - map_base)
        buf[cursor:cursor + len(enc)] = enc
        cursor += len(enc) + 4
    struct.pack_into("<11I", buf, map_offs_tbl, *offsets)

    def _alloc(size: int) -> int:
        nonlocal cursor
        off = cursor
        cursor += size
        if cursor > len(buf):
            buf.extend(bytes(cursor - len(buf) + 1024))
        return off

    # Only write 1 trigger tile for multi_tile -> must fail closed on partial match
    struct.pack_into("<20H", buf, room_props_off + multi_tile.source_native_room * stride, *([0] * 13 + [1, 0, 0, 0, 0, 1, 0]))
    sol_hdr = _alloc(8)
    sol_rec = _alloc(16)
    _write_ptr(buf, sol_tbl + 4, sol_hdr, rom_base)
    _write_ptr(buf, sol_hdr + 4, sol_rec, rom_base)
    tx, ty = multi_tile.trigger_tiles[0]
    struct.pack_into("<4BH", buf, sol_rec, 3, multi_tile.collision_attribute or 255, tx, ty, 14)
    struct.pack_into("<HBBB", buf, sol_rec + 8, multi_tile.vanilla_dest_native_room, *multi_tile.vanilla_spawn_tiles, 0)
    _write_ptr(buf, comp_tbl + 4, _alloc(8), rom_base)

    with pytest.raises(ValueError, match="Matched 1/"):
        apply_room_transitions_to_rom(
            bytes(buf),
            {"enabled": True, "portal_assignments": {multi_tile.portal_id: dst_portal.portal_id}},
            profile,
        )

    # Now test parallel COMPLETION_TABLE fallback protection on room 174 (par_a changed, par_b unchanged)
    buf2 = bytearray(buf)
    struct.pack_into("<20H", buf2, room_props_off + par_a.source_native_room * stride, *([0] * 13 + [2, 0, 0, 0, 0, 2, 0]))
    sol_hdr2 = _alloc(8)
    sol_recs2 = _alloc(14 * len(par_a.trigger_tiles) + 4)
    _write_ptr(buf2, sol_tbl + 8, sol_hdr2, rom_base)
    _write_ptr(buf2, sol_hdr2 + 4, sol_recs2, rom_base)
    for idx, (ptx, pty) in enumerate(par_a.trigger_tiles):
        r_off = sol_recs2 + idx * 14
        struct.pack_into("<4BH", buf2, r_off, 3, par_a.collision_attribute or 255, ptx, pty, 14)
        struct.pack_into("<HBBB", buf2, r_off + 8, par_a.vanilla_dest_native_room, *par_a.vanilla_spawn_tiles, 0)
    # Write a completion record for par_b's spawn (different spawn, same dest 173) — must NOT be overwritten
    comp_hdr2 = _alloc(8)
    comp_rec2 = _alloc(8)
    _write_ptr(buf2, comp_tbl + 8, comp_hdr2, rom_base)
    _write_ptr(buf2, comp_hdr2, comp_rec2, rom_base)
    buf2[comp_hdr2 + 4] = 1
    struct.pack_into("<BB", buf2, comp_rec2, 2, 8)
    struct.pack_into("<HBB", buf2, comp_rec2 + 4, par_b.vanilla_dest_native_room, 99, 99)

    mutated2 = apply_room_transitions_to_rom(
        bytes(buf2),
        {"enabled": True, "portal_assignments": {par_a.portal_id: dst_portal.portal_id}},
        profile,
    )
    assert struct.unpack_from("<HBB", mutated2, comp_rec2 + 4) == (par_b.vanilla_dest_native_room, 99, 99)


def test_boss_flags_swap_and_identity_noop() -> None:
    profile = load_rom_profile("us")
    rom_base = profile.linker.rom_base
    room_props_off = profile.room_props_offset
    stride = profile.table_offset("room_props_stride")
    sol_tbl = profile.table_offset("solidity_table")
    comp_tbl = profile.table_offset("completion_table")
    map_offs_tbl = profile.table_offset("area_map_tilemap_offsets")
    map_base = profile.table_offset("area_map_tilemaps")
    room_rando_off = profile.extension_offset("room_rando_config")

    pby_id = portals_by_id()
    boss_p = pby_id["P_114_129"]
    norm_p = next(
        p for p in pby_id.values()
        if p.kind == "special_tile"
        and p.mechanism == "two_way_mirror"
        and p.source_native_room != boss_p.source_native_room
        and (p.transition_flags & 0x80) == 0
    )

    needed_end = max(
        room_props_off + 983 * stride,
        sol_tbl + 300 * 4,
        comp_tbl + 300 * 4,
        map_offs_tbl + 11 * 4,
        map_base + 0x2000,
        room_rando_off + 64,
    )
    buf = bytearray(needed_end)
    buf[0xAC:0xB0] = profile.provenance.game_code.encode("ascii")
    buf[0xB0:0xB2] = profile.provenance.maker_code.encode("ascii")
    cursor = map_base + 0x200
    offsets = []
    for _ in range(11):
        enc = encode_gba_rl(bytes([0x10, 0x22] * 4))
        offsets.append(cursor - map_base)
        buf[cursor:cursor + len(enc)] = enc
        cursor += len(enc) + 4
    struct.pack_into("<11I", buf, map_offs_tbl, *offsets)

    def _alloc(size: int) -> int:
        nonlocal cursor
        off = cursor
        cursor += size
        if cursor > len(buf):
            buf.extend(bytes(cursor - len(buf) + 1024))
        return off

    # Put boss_p at sol_idx=1, comp_idx=1 and norm_p at sol_idx=2, comp_idx=2
    struct.pack_into("<20H", buf, room_props_off + boss_p.source_native_room * stride, *([0] * 13 + [1, 0, 0, 0, 0, 1, 0]))
    struct.pack_into("<20H", buf, room_props_off + norm_p.source_native_room * stride, *([0] * 13 + [2, 0, 0, 0, 0, 2, 0]))

    def _write_sp(slot: int, p, marker_flags: int) -> int:
        sol_hdr = _alloc(8)
        sol_recs = _alloc(16 * len(p.trigger_tiles))
        _write_ptr(buf, sol_tbl + slot * 4, sol_hdr, rom_base)
        _write_ptr(buf, sol_hdr + 4, sol_recs, rom_base)
        for idx, (tx, ty) in enumerate(p.trigger_tiles):
            rec = sol_recs + idx * 14
            struct.pack_into("<4BH", buf, rec, 3, p.collision_attribute or 255, tx, ty, 14)
            struct.pack_into("<HBBB", buf, rec + 8, p.vanilla_dest_native_room, *p.vanilla_spawn_tiles, marker_flags)
        _write_ptr(buf, comp_tbl + slot * 4, _alloc(8), rom_base)
        return sol_recs

    boss_rec = _write_sp(1, boss_p, 0x55)
    norm_rec = _write_sp(2, norm_p, 0x66)

    # Identity assignment must not mutate SpecialTile records at all
    ident = apply_room_transitions_to_rom(
        bytes(buf),
        {"enabled": True, "portal_assignments": {boss_p.portal_id: boss_p.portal_id, norm_p.portal_id: norm_p.portal_id}},
        profile,
    )
    assert struct.unpack_from("<B", ident, boss_rec + 12)[0] == 0x55
    assert struct.unpack_from("<B", ident, norm_rec + 12)[0] == 0x66

    # Swapping boss_p <-> norm_p must transfer 0x80 no-checkpoint flag + facing bits cleanly
    swapped = apply_room_transitions_to_rom(
        bytes(buf),
        {"enabled": True, "portal_assignments": {boss_p.portal_id: norm_p.portal_id, norm_p.portal_id: boss_p.portal_id}},
        profile,
    )
    assert struct.unpack_from("<B", swapped, boss_rec + 12)[0] == (norm_p.transition_flags & 0xFF)
    assert (struct.unpack_from("<B", swapped, boss_rec + 12)[0] & 0x80) == 0
    assert struct.unpack_from("<B", swapped, norm_rec + 12)[0] == (boss_p.transition_flags & 0xFF)
    assert (struct.unpack_from("<B", swapped, norm_rec + 12)[0] & 0x80) == 0x80


def test_off_edge_warp_stars_have_valid_safe_landings() -> None:
    pby_id = portals_by_id()
    expected = {
        "P_731_222": (14, 2),
        "P_705_409": (63, 8),
        "P_230_404": (11, 8),
        "P_318_401": (1, 11),
        "P_142_195": (1, 8),
    }
    for pid, coords in expected.items():
        p = pby_id[pid]
        assert p.safe_landing_tiles == coords


def test_client_discovery_reconnect_race_telemetry_and_fixed_exclusions() -> None:
    import time

    client = KirbyAmClient()
    client.initialize_client()
    pby_id = portals_by_id()
    p_src = pby_id["P_101_106"]
    p_fixed = pby_id["P_801_970"]
    stored: dict[str, object] = {}
    sent: list[dict] = []

    ctx = SimpleNamespace(
        game=KirbyAmClient.game,
        team=0,
        slot=3,
        stored_data=stored,
        client_handler=client,
        slot_data={
            "experimental_room_transition_randomization": 1,
            "room_transitions": {
                "portal_assignments": {"P_101_106": "P_101_106"},
            },
        },
        # Real CommonClient does NOT populate stored_data synchronously on set_notify
        set_notify=lambda _key: None,
    )

    valid_pairs = client._get_valid_transition_pairs(ctx.slot_data)
    assert valid_pairs == {(p_src.source_native_room, p_src.vanilla_dest_native_room)}
    assert (p_fixed.source_native_room, p_fixed.vanilla_dest_native_room) not in valid_pairs

    async def _fake_send(_ctx, msgs):
        sent.extend(msgs)

    with patch("worlds.kirbyam.runtime_session.send_msgs", side_effect=_fake_send):
        # 1. Reconnect race: transition before Retrieved must buffer without sending premature Set(replace)
        asyncio.run(client._maybe_record_discovered_transition(
            ctx, p_src.source_native_room, p_src.vanilla_dest_native_room
        ))
        assert len(sent) == 0
        assert client._discovered_transitions_pending == {(p_src.source_native_room, p_src.vanilla_dest_native_room)}

        # Simulate server Retrieved returning previously discovered pair (e.g. (102, 105))
        key = "kirbyam_discovered_transitions_0_3"
        stored[key] = [[102, 105]]
        client._sync_discovered_transitions_from_server(key, [[102, 105]])
        asyncio.run(client._flush_discovered_transitions(ctx, key))
        assert len(sent) == 1
        assert sent[0]["operations"] == [
            {"operation": "replace", "value": [[101, 106], [102, 105]]}
        ]

        # 2. Telemetry gating: when _last_transition_event_counter is active, warps without a matching
        # allowed portal event (Phone L / death / Save & Quit) must be rejected.
        sent.clear()
        stored[key] = []
        client._last_transition_event_counter = 5
        client._discovered_transitions.clear()
        asyncio.run(client._maybe_record_discovered_transition(
            ctx, p_src.source_native_room, p_src.vanilla_dest_native_room
        ))
        assert client._discovered_transitions == set()
        assert len(sent) == 0

        # When backed by a recent allowed portal telemetry event, it is recorded and consumed once.
        client._recent_portal_transition_events[(p_src.source_native_room, p_src.vanilla_dest_native_room)] = time.monotonic()
        asyncio.run(client._maybe_record_discovered_transition(
            ctx, p_src.source_native_room, p_src.vanilla_dest_native_room
        ))
        assert client._discovered_transitions == {(p_src.source_native_room, p_src.vanilla_dest_native_room)}
        assert len(sent) == 1
        assert (p_src.source_native_room, p_src.vanilla_dest_native_room) not in client._recent_portal_transition_events
