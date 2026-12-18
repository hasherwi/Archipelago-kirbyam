"""Regression tests for Kirby AM patch ROM tooling."""

from __future__ import annotations

import importlib.util
import os
import tempfile
from pathlib import Path

import pytest


PATCH_ROM_PATH = Path(__file__).resolve().parents[1] / "kirby_ap_payload" / "patch_rom.py"
PATCH_ROM_SPEC = importlib.util.spec_from_file_location("kirbyam_patch_rom", PATCH_ROM_PATH)
if PATCH_ROM_SPEC is None or PATCH_ROM_SPEC.loader is None:
    raise RuntimeError(f"Failed to load patch_rom module from {PATCH_ROM_PATH}")
patch_rom = importlib.util.module_from_spec(PATCH_ROM_SPEC)
PATCH_ROM_SPEC.loader.exec_module(patch_rom)


def test_patch_rom_accepts_expected_usa_rom_size() -> None:
    assert patch_rom.get_rom_size_warning(0x1000000) is None


def test_patch_rom_warns_for_unexpected_rom_size() -> None:
    warning = patch_rom.get_rom_size_warning(0x400000)
    assert warning == "Warning: ROM size is 0x400000, expected 0x1000000. Proceeding anyway."


def test_thumb_bl_bytes_round_trips_synthetic_pair() -> None:
    src = 0x08100000
    dst = 0x08101234
    opcode = patch_rom.thumb_bl_bytes(src, dst)
    assert patch_rom.is_thumb_bl_instruction(opcode)

    hi = int.from_bytes(opcode[0:2], "little")
    lo = int.from_bytes(opcode[2:4], "little")
    imm = ((hi & 0x07FF) << 11) | (lo & 0x07FF)
    if imm & (1 << 21):
        imm -= (1 << 22)
    decoded_dst = src + 4 + (imm << 1)
    assert decoded_dst == dst


def test_is_thumb_bl_instruction_accepts_bl_opcode() -> None:
    assert patch_rom.is_thumb_bl_instruction(bytes.fromhex("0B F0 07 FE")) is True


def test_is_thumb_bl_instruction_rejects_non_bl_opcode() -> None:
    assert patch_rom.is_thumb_bl_instruction(bytes.fromhex("00 20 70 47")) is False


def test_validate_thumb_bl_callsite_accepts_valid_opcode() -> None:
    rom = bytearray(b"\x00" * 16)
    rom[4:8] = bytes.fromhex("0B F0 07 FE")
    original = patch_rom.validate_thumb_bl_callsite(rom, 4, "boss shard")
    assert original == bytes.fromhex("0B F0 07 FE")


def test_validate_thumb_bl_callsite_rejects_non_bl_opcode() -> None:
    rom = bytearray(b"\x00" * 16)
    rom[4:8] = bytes.fromhex("00 20 70 47")
    with pytest.raises(SystemExit, match="not a Thumb BL"):
        patch_rom.validate_thumb_bl_callsite(rom, 4, "boss shard")


def test_validate_thumb_bl_callsite_rejects_out_of_bounds_offset() -> None:
    rom = bytearray(b"\x00" * 8)
    with pytest.raises(SystemExit, match="out of ROM bounds"):
        patch_rom.validate_thumb_bl_callsite(rom, 6, "boss shard")


def test_validate_thumb_bl_callsite_rejects_odd_offset() -> None:
    rom = bytearray(b"\x00" * 16)
    with pytest.raises(SystemExit, match="not halfword aligned"):
        patch_rom.validate_thumb_bl_callsite(rom, 5, "boss shard")


def test_boss_collect_shard_call_offset_matches_verified_hook_site() -> None:
    # sub_0801D948 at ROM addr 0x0801D948 (file offset 0x1D948); BL CollectShard
    # follows the `ldr r0, [r0]` setup and starts at +0xA → 0x1D948 + 0xA.
    # Source: d:\kirbyam-extras\katam\src\code_0801C6F8.c line 703-705.
    assert patch_rom.BOSS_COLLECT_SHARD_CALL_OFFSET == 0x001D952


def test_boss_already_owned_reward_target_matches_verified_symbol() -> None:
    assert patch_rom.ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR == 0x08088A38


def test_boss_already_owned_expected_callsite_count_matches_design_contract() -> None:
    assert patch_rom.EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES == 8


def test_minor_chest_collect_call_offset_matches_verified_hook_site() -> None:
    # sub_0800AFC8 at ROM addr 0x0800AFC8 (file offset 0xAFC8); BL CollectChest
    # follows the `ldrb r0, [r0]` setup and starts at +0x24 → 0xAFC8 + 0x24.
    # Source: katam/asm/chest.s (CollectChest callsite sequence).
    assert patch_rom.MINOR_CHEST_COLLECT_CALL_OFFSET == 0x0000AFEC


def test_minor_chest_reward_popup_hook_matches_verified_thumb_sequence() -> None:
    assert patch_rom.MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET == 0x0000B9A4
    assert patch_rom.MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES == bytes.fromhex("D4 6C 20 1C")

    rom = bytearray(b"\x00" * 0x200000)
    start = patch_rom.MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET
    rom[start:start + 4] = patch_rom.MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES
    assert patch_rom.validate_expected_instruction_sequence(
        rom,
        start,
        patch_rom.MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES,
        "minor chest reward popup",
    ) == patch_rom.MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES

    rom[start] ^= 0xFF
    with pytest.raises(SystemExit, match="verified US-ROM bytes"):
        patch_rom.validate_expected_instruction_sequence(
            rom,
            start,
            patch_rom.MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES,
            "minor chest reward popup",
        )


def test_big_chest_collect_call_offset_matches_verified_hook_site() -> None:
    assert patch_rom.BIG_CHEST_COLLECT_CALL_OFFSET == 0x0000B144


def test_vitality_chest_collect_call_offset_matches_verified_hook_site() -> None:
    assert patch_rom.VITALITY_CHEST_COLLECT_CALL_OFFSET == 0x0000B0CC


def test_spray_paint_chest_collect_call_offset_matches_verified_hook_site() -> None:
    assert patch_rom.SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET == 0x0000B1D0


def test_sound_player_chest_collect_call_offset_matches_verified_hook_site() -> None:
    assert patch_rom.SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET == 0x0000B264


def test_patch_installs_popup_and_spray_paint_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patch_rom, "build_runtime_regression_writes", lambda *args: {})
    # The hub contract has separate corruption tests and local real-ROM validation.
    monkeypatch.setattr(patch_rom, "build_hub_teleport_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_copy_room_context_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_goal_game_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_copy_room_native_grant_writes", lambda *args: {})
    rom = bytearray(b"\xA5" * 0x200000)
    rom[0x56C2C:0x56C34] = bytes.fromhex("f0 b5 47 46 80 b4 81 b0")
    for offset, native_bytes in patch_rom.BATTERY_SITES.values():
        rom[offset:offset + 4] = bytes.fromhex(native_bytes)
    # RC4 rolls back the coupled File 1/menu and WORLD-layout changes (#1037).
    # The native selector, Back route and all three files must remain untouched.
    native_file_selection = {
        0x14A802: patch_rom.thumb_bl_bytes(0x0814A802, 0x08138B44),
        0x13D8A0: bytes.fromhex("15c41308"),
        0x26A: bytes.fromhex("022c"),
        0x278: bytes.fromhex("0f2e"),
    }
    for offset in (0xA9EC, 0xAA18, 0xAADC, 0xAB04, 0xABF4, 0xAD4C,
                   0x325DC, 0x32640, 0x3280C):
        native_file_selection[offset] = bytes.fromhex("fc912d08")
    for offset, native_bytes in native_file_selection.items():
        rom[offset:offset + len(native_bytes)] = native_bytes
    rom[patch_rom.PAYLOAD_OFFSET:patch_rom.PAYLOAD_LEGACY_OFFSET] = bytes(
        patch_rom.PAYLOAD_LEGACY_OFFSET - patch_rom.PAYLOAD_OFFSET
    )
    for offset in patch_rom.HEALTH_HUD_CALLSITES:
        rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(0x08000000 + offset, 0x0803518C)
    rom[0x14406C:0x144070] = patch_rom.thumb_bl_bytes(0x0814406C, 0x081447E0)
    rom[0x14380A:0x14380E] = patch_rom.thumb_bl_bytes(0x0814380A, 0x08019F0C)
    rom[0x3EB0E:0x3EB14] = patch_rom.thumb_bl_bytes(0x0803EB0E, 0x08019F0C) + b"\x06\x30"
    hook_bl_bytes = {
        "automatic_transition_guard_bytes": b"\0" * len(patch_rom.AUTOMATIC_TRANSITION_GUARD_ORIGINAL),
        "main_hook_bl_bytes": b"\x00\x00\x00\x00",
        "boss_hook_bl_bytes": b"\x00\x00\x00\x00",
        "minor_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "minor_chest_reward_popup_hook_bl_bytes": b"\x12\x34\x56\x78",
        "big_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "vitality_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "spray_paint_chest_hook_bl_bytes": b"\x56\x78\x9a\xbc",
        "sound_player_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "hub_switch_hook_bl_bytes": b"\x00\x00\x00\x00",
        "hub_switch_init_state_hook_bl_bytes": b"\x00\x00\x00\x00",
        "small_switch_effect_hook_bl_bytes": b"\x00\x00\x00\x00",
    }

    patch_rom.patch_rom_with_payload(
        rom,
        b"\x12",
        hook_bl_bytes,
        {},
        [],
        [],
        [], [], [], [], [], [], [],
        {"unknown83_transition_hook_target": 0x08100600, "hub_trap_hook_target": 0x08100500,
         "starting_color_start_game_hook_target": 0x08100000,
         "treasure_paint_hook_target": 0x08100400,
         "health_hud_hook_target": 0x08100100, "initial_health_hook_target": 0x08100200,
         "vitality_menu_hook_target": 0x08100300, "phone_call_extension_target": 0x09001234,
         **dict.fromkeys(patch_rom.BATTERY_SITES, 0x0815F600)},
        0x08000000,
    )

    for offset, native_bytes in native_file_selection.items():
        assert rom[offset:offset + len(native_bytes)] == native_bytes, hex(offset)

    for offset in patch_rom.HEALTH_HUD_CALLSITES:
        assert patch_rom.decode_thumb_bl_target(
            0x08000000 + offset, rom[offset:offset + 4]) == 0x08100100

    assert rom[
        patch_rom.SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET:
        patch_rom.SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET + 4
    ] == b"\x56\x78\x9a\xbc"
    assert rom[
        patch_rom.MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET:
        patch_rom.MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET + 4
    ] == b"\x12\x34\x56\x78"


def test_big_switch_unlock_call_offset_matches_verified_hook_site() -> None:
    assert patch_rom.BIG_SWITCH_UNLOCK_CALL_OFFSET == 0x00039EEE


def test_big_switch_init_state_lookup_callsite_matches_verified_target() -> None:
    # sub_0811938C (asm/big_small_switch.s) initializes the Big Switch and
    # reads its physical-check state at 0x081193C4 (ROM offset 0x1193C4).
    assert patch_rom.BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET == 0x001193C4
    assert patch_rom.ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR == 0x08002888

    offset = patch_rom.BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET
    rom = bytearray(offset + 4)
    rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(
        0x08000000 + offset,
        patch_rom.ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR,
    )
    original = patch_rom.validate_thumb_bl_callsite_target(
        rom,
        offset,
        "hub switch initialization state lookup",
        patch_rom.ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR,
    )
    assert original == rom[offset:offset + 4]


def test_door_to_hub_init_state_lookup_is_separate_and_left_native(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patch_rom, "build_runtime_regression_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_initial_health_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_health_hud_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_hub_teleport_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_copy_room_context_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_goal_game_writes", lambda *args: {})
    monkeypatch.setattr(patch_rom, "build_copy_room_native_grant_writes", lambda *args: {})
    # sub_0802AD00 in special_doors.c activates the physical door from this
    # state. The hook belongs only to sub_0811938C's switch initializer.
    assert patch_rom.DOOR_TO_HUB_INIT_STATE_LOOKUP_CALL_OFFSET == 0x0002AD24
    door_offset = patch_rom.DOOR_TO_HUB_INIT_STATE_LOOKUP_CALL_OFFSET
    switch_offset = patch_rom.BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET
    native_target = patch_rom.ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR
    switch_hook_target = 0x08100000
    rom = bytearray(0x200000)
    rom[0x56C2C:0x56C34] = bytes.fromhex("f0 b5 47 46 80 b4 81 b0")
    for offset, native_bytes in patch_rom.BATTERY_SITES.values():
        rom[offset:offset + 4] = bytes.fromhex(native_bytes)
    rom[0x14380A:0x14380E] = patch_rom.thumb_bl_bytes(0x0814380A, 0x08019F0C)
    rom[0x14406C:0x144070] = patch_rom.thumb_bl_bytes(0x0814406C, 0x081447E0)
    door_call = patch_rom.thumb_bl_bytes(0x08000000 + door_offset, native_target)
    switch_call = patch_rom.thumb_bl_bytes(0x08000000 + switch_offset, native_target)
    rom[door_offset:door_offset + 4] = door_call
    rom[switch_offset:switch_offset + 4] = switch_call

    hook_bl_bytes = {
        "main_hook_bl_bytes": b"\x00\x00\x00\x00",
        "boss_hook_bl_bytes": b"\x00\x00\x00\x00",
        "minor_chest_reward_popup_hook_bl_bytes": b"\0" * 4,
        "spray_paint_chest_hook_bl_bytes": b"\0" * 4,
        "minor_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "big_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "vitality_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "sound_player_chest_hook_bl_bytes": b"\x00\x00\x00\x00",
        "hub_switch_hook_bl_bytes": b"\x00\x00\x00\x00",
        "hub_switch_init_state_hook_bl_bytes": patch_rom.thumb_bl_bytes(
            0x08000000 + switch_offset,
            switch_hook_target,
        ),
        "small_switch_effect_hook_bl_bytes": b"\x00\x00\x00\x00",
        "automatic_transition_guard_bytes": bytes(16),
    }

    patch_rom.patch_rom_with_payload(
        rom,
        b"\x12",
        hook_bl_bytes,
        {},
        [],
        [],
        [], [], [], [], [], [], [],
        {"unknown83_transition_hook_target": 0x08100600, "starting_color_start_game_hook_target": 0x08100000,
         "health_hud_hook_target": 0x08100100, "initial_health_hook_target": 0x08100200,
         "vitality_menu_hook_target": 0x08100300,
         "treasure_paint_hook_target": 0x08100400, "hub_trap_hook_target": 0x08100500,
         "phone_call_extension_target": 0x09001234,
         **dict.fromkeys(patch_rom.BATTERY_SITES, 0x0815F600)},
        0x08000000,
    )

    assert rom[door_offset:door_offset + 4] == door_call
    patched_switch_target = patch_rom.decode_thumb_bl_target(
        0x08000000 + switch_offset,
        rom[switch_offset:switch_offset + 4],
    )
    assert patched_switch_target == switch_hook_target


def test_small_switch_effect_call_offset_matches_verified_hook_site() -> None:
    # sub_08119B3C loads gUnk_08357B8C[source+0x14] and then calls the selected
    # effect through `_call_via_r0`; the BL starts at ROM file offset 0x119B98.
    assert patch_rom.SMALL_SWITCH_EFFECT_CALL_OFFSET == 0x00119B98


# ── Negative-path tests: parse_args ──────────────────────────────────────────

@pytest.mark.parametrize(("argv", "message"), [
    (["--source-type", "arg"], "requires IN_ROM"),
    (["--source-type", "arg", "a.gba", "old-output.bsdiff4"], "unrecognized arguments"),
    (["--source-type", "file", "old-output.bsdiff4"], "only accepted with --source-type arg"),
    (["a.gba", "out.gba"], "unrecognized arguments"),
])
def test_parse_args_rejects_wrong_positionals(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        patch_rom.parse_args(["patch_rom.py", *argv])
    assert caught.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(("argv", "source", "path"), [
    ([], "file", "file.gba"),
    (["--source-type", "file"], "file", "file.gba"),
    (["--source-type", "file", "--region", "us"], "file", "file.gba"),
    (["--source-type", "arg", "a.gba", "--hash-debug"], "arg", "a.gba"),
])
def test_parse_args_accepts_current_inputs(
    argv: list[str], source: str, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(patch_rom, "read_rom_path_from_tmp", lambda _: "file.gba")
    assert patch_rom.parse_args(["patch_rom.py", *argv]) == {
        "source_type": source, "region": "us", "in_path": path,
        "patch_path": str(patch_rom.get_fixed_patch_out("us")),
        "hash_debug": "--hash-debug" in argv,
    }


# ── Negative-path tests: read_rom_path_from_tmp ───────────────────────────────

def test_read_rom_path_from_tmp_missing_file() -> None:
    """Missing rom_path.tmp should raise SystemExit with an actionable message."""
    with tempfile.TemporaryDirectory() as tmpdir:
        missing = os.path.join(tmpdir, "rom_path.tmp")
        with pytest.raises(SystemExit) as exc_info:
            patch_rom.read_rom_path_from_tmp(missing)
        assert "not found" in str(exc_info.value)


def test_read_rom_path_from_tmp_empty_file() -> None:
    """Empty rom_path.tmp (whitespace only) should raise SystemExit with an actionable message."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_file = os.path.join(tmpdir, "rom_path.tmp")
        with open(tmp_file, "w") as f:
            f.write("   \n\n")
        with pytest.raises(SystemExit) as exc_info:
            patch_rom.read_rom_path_from_tmp(tmp_file)
        assert "no usable ROM path" in str(exc_info.value)


def test_read_rom_path_from_tmp_and_resolve_multi_region(tmp_path: Path) -> None:
    """Multi-region <region>=<path> entries and rom_path_<region>.tmp resolve per region cleanly."""
    default_tmp = tmp_path / "rom_path.tmp"
    default_tmp.write_text("# comment\nus='D:/ROMs/Kirby (USA).gba'\neu=\"D:/ROMs/Kirby (EU).gba\"\n", "utf-8")
    assert patch_rom.read_rom_path_from_tmp(str(default_tmp), "us") == "D:/ROMs/Kirby (USA).gba"
    assert patch_rom.read_rom_path_from_tmp(str(default_tmp), "eu") == "D:/ROMs/Kirby (EU).gba"

    # Legacy single-line path works for us but fails fast when asking for eu without an eu entry.
    default_tmp.write_text("legacy_us.gba\n", "utf-8")
    assert patch_rom.read_rom_path_from_tmp(str(default_tmp), "us") == "legacy_us.gba"
    with pytest.raises(SystemExit, match="region 'eu'"):
        patch_rom.read_rom_path_from_tmp(str(default_tmp), "eu")

    # Separate rom_path_<region>.tmp accepts either bare path or <region>=<path>.
    eu_tmp = tmp_path / "rom_path_eu.tmp"
    eu_tmp.write_text("custom_eu.gba\n", "utf-8")
    resolved_path, source_file = patch_rom.resolve_rom_path_from_file(tmp_path, "eu")
    assert resolved_path == "custom_eu.gba"
    assert source_file == eu_tmp


# ── Tests: decode_thumb_bl_target ─────────────────────────────────────────────

def test_decode_thumb_bl_target_round_trips_forward_branch() -> None:
    """decode_thumb_bl_target() should recover the exact dst from thumb_bl_bytes()."""
    src = 0x08000100
    dst = 0x080547C4
    opcode = patch_rom.thumb_bl_bytes(src, dst)
    assert patch_rom.decode_thumb_bl_target(src, opcode) == dst


def test_decode_thumb_bl_target_round_trips_backward_branch() -> None:
    """decode_thumb_bl_target() should handle negative offsets (backward branches)."""
    src = 0x080547C4
    dst = 0x08000100
    opcode = patch_rom.thumb_bl_bytes(src, dst)
    assert patch_rom.decode_thumb_bl_target(src, opcode) == dst


def test_decode_thumb_bl_target_raises_for_non_bl_opcode() -> None:
    """decode_thumb_bl_target() should raise ValueError for non-BL opcodes."""
    with pytest.raises(ValueError, match="not a 32-bit Thumb BL"):
        patch_rom.decode_thumb_bl_target(0x08000000, b"\x00\x20\x70\x47")


# ── Tests: ability-transition callsite scan ────────────────────────────────────

def test_ability_transition_callsite_scan_finds_exactly_expected_callsites() -> None:
    """A synthetic ROM with two BL→target and one BL→unrelated yields only the two matching offsets."""
    ROM_BASE = 0x08000000
    _GBA_ROM_CODE_START = 0xC0
    target = patch_rom.ORIGINAL_ABILITY_TRANSITION_FN_ADDR
    target_candidates = {target, target | 1}

    # Build a minimal ROM: header zeros, then three BL instructions.
    # Offset 0xC0: BL → target  (should be found)
    # Offset 0xC4: BL → target  (should be found)
    # Offset 0xC8: BL → unrelated address  (should NOT be found)
    rom = bytearray(_GBA_ROM_CODE_START + 12)
    off_a = _GBA_ROM_CODE_START       # 0xC0
    off_b = _GBA_ROM_CODE_START + 4   # 0xC4
    off_c = _GBA_ROM_CODE_START + 8   # 0xC8

    rom[off_a:off_a + 4] = patch_rom.thumb_bl_bytes(ROM_BASE + off_a, target)
    rom[off_b:off_b + 4] = patch_rom.thumb_bl_bytes(ROM_BASE + off_b, target)
    rom[off_c:off_c + 4] = patch_rom.thumb_bl_bytes(ROM_BASE + off_c, 0x08001000)

    found = patch_rom.discover_thumb_bl_callsites_to_targets(
        rom,
        target_candidates,
        rom_base=ROM_BASE,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=patch_rom.PAYLOAD_OFFSET,
    )

    assert found == [off_a, off_b]


def test_ability_transition_callsite_scan_skips_gba_header_region() -> None:
    """The callsite scan should not look at bytes before 0xC0 (GBA header region)."""
    ROM_BASE = 0x08000000
    _GBA_ROM_CODE_START = 0xC0
    target = patch_rom.ORIGINAL_ABILITY_TRANSITION_FN_ADDR
    target_candidates = {target, target | 1}

    # Place a BL→target inside the header region (offset 0x10), which should be skipped.
    rom = bytearray(_GBA_ROM_CODE_START + 4)
    off_in_header = 0x10
    rom[off_in_header:off_in_header + 4] = patch_rom.thumb_bl_bytes(ROM_BASE + off_in_header, target)

    found = patch_rom.discover_thumb_bl_callsites_to_targets(
        rom,
        target_candidates,
        rom_base=ROM_BASE,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=patch_rom.PAYLOAD_OFFSET,
    )

    assert found == []  # BL in header region must not be picked up by the code-region scan


def test_boss_already_owned_callsite_scan_finds_expected_synthetic_callsites() -> None:
    rom_base = 0x08000000
    scan_start = 0xC0
    target = patch_rom.ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR
    target_candidates = {target, target | 1}

    rom = bytearray(scan_start + 16)
    off_a = scan_start
    off_b = scan_start + 4
    off_c = scan_start + 8

    rom[off_a:off_a + 4] = patch_rom.thumb_bl_bytes(rom_base + off_a, target)
    rom[off_b:off_b + 4] = patch_rom.thumb_bl_bytes(rom_base + off_b, target)
    rom[off_c:off_c + 4] = patch_rom.thumb_bl_bytes(rom_base + off_c, 0x08001000)

    found = patch_rom.discover_thumb_bl_callsites_to_targets(
        rom,
        target_candidates,
        rom_base=rom_base,
        scan_start=scan_start,
        scan_end=patch_rom.PAYLOAD_OFFSET,
    )

    assert found == [off_a, off_b]


def test_ability_transition_start_callsite_scan_finds_statue_bypass_path() -> None:
    """The generic BL scanner must also discover calls to sub_08054C0C."""
    rom_base = 0x08000000
    scan_start = 0xC0
    target = patch_rom.ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR
    rom = bytearray(scan_start + 8)
    expected_offset = scan_start
    rom[expected_offset:expected_offset + 4] = patch_rom.thumb_bl_bytes(
        rom_base + expected_offset,
        target,
    )

    found = patch_rom.discover_thumb_bl_callsites_to_targets(
        rom,
        {target, target | 1},
        rom_base=rom_base,
        scan_start=scan_start,
        scan_end=patch_rom.PAYLOAD_OFFSET,
    )

    assert found == [expected_offset]


def test_starting_color_game_start_callsites_match_verified_retail_assembly() -> None:
    assert patch_rom.ORIGINAL_START_GAME_FN_ADDR == 0x080332BC
    assert patch_rom.STARTING_COLOR_START_GAME_CALL_OFFSETS == (
        0x00123EF2,
        0x00124022,
    )


def test_validate_starting_color_callsite_target_accepts_expected_target() -> None:
    rom_base = 0x08000000
    offset = patch_rom.STARTING_COLOR_START_GAME_CALL_OFFSETS[0]
    rom = bytearray(offset + 4)
    rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(
        rom_base + offset,
        patch_rom.ORIGINAL_START_GAME_FN_ADDR,
    )

    original = patch_rom.validate_thumb_bl_callsite_target(
        rom,
        offset,
        "single-player game start",
        patch_rom.ORIGINAL_START_GAME_FN_ADDR,
    )
    assert patch_rom.decode_thumb_bl_target(rom_base + offset, original) == 0x080332BC


def test_validate_starting_color_callsite_target_rejects_other_revision() -> None:
    rom_base = 0x08000000
    offset = patch_rom.STARTING_COLOR_START_GAME_CALL_OFFSETS[0]
    rom = bytearray(offset + 4)
    rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(
        rom_base + offset,
        0x08033000,
    )

    with pytest.raises(SystemExit, match="expected 0x080332BC"):
        patch_rom.validate_thumb_bl_callsite_target(
            rom,
            offset,
            "single-player game start",
            patch_rom.ORIGINAL_START_GAME_FN_ADDR,
        )


def test_extended_payload_padding_rejects_unexpected_native_bytes() -> None:
    rom = bytearray(0x200000)
    rom[patch_rom.PAYLOAD_OFFSET + 9] = 1
    with pytest.raises(SystemExit, match="extended payload retail zero padding"):
        patch_rom.patch_rom_with_payload(rom, b"", {}, {}, [], [], [], [], [], [], [], [], [], {}, 0x08000000)


def test_hub_dispatch_table_rejects_shifted_or_changed_callbacks() -> None:
    start = patch_rom.HUB_UNLOCK_CALLBACK_TABLE_OFFSET
    rom = bytearray(start + 15 * 4)
    for i, callback in enumerate(patch_rom.HUB_UNLOCK_CALLBACKS):
        rom[start + i * 4:start + i * 4 + 4] = callback.to_bytes(4, "little")
    patch_rom.validate_hub_unlock_callback_table(rom)
    for i in range(15):
        bad = bytearray(rom)
        bad[start + i * 4] ^= 1
        with pytest.raises(SystemExit, match="Hub unlock callback table"):
            patch_rom.validate_hub_unlock_callback_table(bad)
    with pytest.raises(SystemExit, match="Hub unlock callback table"):
        patch_rom.validate_hub_unlock_callback_table(rom[:-1])


def test_goal_game_hooks_validate_exact_native_completion_and_transition() -> None:
    rom = bytearray(0x60000)
    rom[0xC5F0:0xC5F4] = (0x0800DCAD).to_bytes(4, 'little')
    rom[0xD2DC:0xD2E0] = (0x0800D2E1).to_bytes(4, 'little')
    rom[0x55DF0:0x55DF4] = patch_rom.thumb_bl_bytes(0x08055DF0, 0x080562D0)
    targets = {'goal_start_target': 0x09002000, 'goal_landed_target': 0x09002100,
               'goal_transition_target': 0x0815E000}
    writes = patch_rom.build_goal_game_writes(rom, targets)
    assert set(writes) == {0xC5F0, 0xD2DC, 0x55DF0}
    for offset in writes:
        changed = bytearray(rom)
        changed[offset] ^= 1
        with pytest.raises(SystemExit):
            patch_rom.build_goal_game_writes(changed, targets)
    for name in ('goal_start_target', 'goal_landed_target'):
        with pytest.raises(SystemExit):
            patch_rom.build_goal_game_writes(rom, dict(targets, **{name: 0x02000000}))


@pytest.mark.parametrize("name", ["goal_start_target", "goal_landed_target"])
def test_goal_callbacks_validate_only_extension_code(name: str) -> None:
    patch_rom.validate_payload_targets({name: 0x09002000}, 0x0815DC00, 0x0815F688)
    for target in (0x02000000, 0x0815DC00, 0x0900FFD4, 0x09010000):
        with pytest.raises(SystemExit, match="callback outside extension"):
            patch_rom.validate_payload_targets({name: target}, 0x0815DC00, 0x0815F688)


def test_merge_non_overlapping_writes_checks_conflicts_and_whitelisted_overlaps() -> None:
    merged = patch_rom.merge_non_overlapping_writes([
        ("first", {0x100: b"\x01\x02\x03\x04"}),
        ("same", {0x102: b"\x03\x04\x05"}),
        ("disjoint", {0x200: b"\xAA\xBB"}),
    ])
    assert merged == {
        0x100: b"\x01\x02\x03\x04",
        0x102: b"\x03\x04\x05",
        0x200: b"\xAA\xBB",
    }

    with pytest.raises(ValueError, match=r"first and conflict: 0x000102\.\.0x000104"):
        patch_rom.merge_non_overlapping_writes([
            ("first", {0x100: b"\x01\x02\x03\x04"}),
            ("conflict", {0x102: b"\xFF\x04"}),
        ])

    allowed = frozenset({("first", "conflict", 0x102, 0x104)})
    permitted = patch_rom.merge_non_overlapping_writes(
        [("first", {0x100: b"\x01\x02\x03\x04"}), ("conflict", {0x102: b"\xFF\x04"})],
        allowed_overlaps=allowed,
    )
    assert permitted == {0x100: b"\x01\x02\x03\x04", 0x102: b"\xFF\x04"}

    with pytest.raises(ValueError, match=r"first and conflict: 0x000101\.\.0x000104"):
        patch_rom.merge_non_overlapping_writes(
            [("first", {0x100: b"\x01\x02\x03\x04"}), ("conflict", {0x101: b"\xEE\xFF\x04"})],
            allowed_overlaps=allowed,
        )


def test_apply_extension_writes_overlays_subslots_over_base_extension() -> None:
    profile = patch_rom.DEFAULT_PROFILE
    ext_off = profile.linker.extension_offset
    rom_base = profile.linker.rom_base
    area_key_off = profile.linker.extension_slots["area_key_art_table"] - rom_base
    shard_anim_off = profile.linker.extension_slots["shard_anim_table"] - rom_base
    board_off = shard_anim_off - 0x400
    rom = bytearray(ext_off + 0x10000)

    writes = {
        ext_off: b"\x00" * 0x10000,
        0x100: b"\x11\x22\x33\x44",
    }
    board_writes = {board_off: b"BOARD123"}
    shard_payload = b"S" * ((area_key_off + 8) - shard_anim_off)
    area_key_payload = b"K" * 16
    collectible_writes = {
        shard_anim_off: shard_payload,
        area_key_off: area_key_payload,
    }
    patch_rom.apply_extension_writes(
        rom, writes, board_writes, {}, {}, {}, {},
        collectible_writes, {}, {}, {}, {}, profile,
    )
    assert rom[0x100:0x104] == b"\x11\x22\x33\x44"
    assert rom[board_off:board_off + 8] == b"BOARD123"
    assert rom[area_key_off:area_key_off + 16] == area_key_payload
    assert rom[shard_anim_off:area_key_off] == shard_payload[:area_key_off - shard_anim_off]

    with pytest.raises(ValueError, match="Overlapping ROM writes between board_writes and custom_statue_writes"):
        patch_rom.apply_extension_writes(
            rom, writes, board_writes, {}, {}, {}, {},
            collectible_writes, {board_off + 2: b"CLASH"}, {}, {}, {}, profile,
        )


def test_build_item_sanity_bonus_table_writes() -> None:
    profile = patch_rom.DEFAULT_PROFILE
    rom_base = profile.linker.rom_base
    bonus_table_off = profile.hook_int("bonus_spawn_table_offset")
    bonus_start, _ = profile.bonus_code_range()
    orig_create_bonus = (rom_base + bonus_start + 0x10) | 1
    hook_target = rom_base + 0x0100CF1E
    hook_info_off = profile.linker.extension_slots["item_sanity_hook_info"] - rom_base

    rom = bytearray(profile.linker.extension_offset + 0x10000)
    rom[bonus_table_off:bonus_table_off + 28] = b"".join(orig_create_bonus.to_bytes(4, "little") for _ in range(7))

    writes = patch_rom.build_item_sanity_bonus_table_writes(rom, hook_target, profile)
    assert writes[bonus_table_off] == b"".join((hook_target | 1).to_bytes(4, "little") for _ in range(7))
    assert writes[hook_info_off + 4] == orig_create_bonus.to_bytes(4, "little")

    bad_mismatch = bytearray(rom)
    bad_mismatch[bonus_table_off:bonus_table_off + 4] = (orig_create_bonus + 4).to_bytes(4, "little")
    with pytest.raises(SystemExit, match="gSpawnFuncTable1"):
        patch_rom.build_item_sanity_bonus_table_writes(bad_mismatch, hook_target, profile)

    bad_arm = bytearray(rom)
    non_thumb = orig_create_bonus & ~1
    bad_arm[bonus_table_off:bonus_table_off + 28] = b"".join(non_thumb.to_bytes(4, "little") for _ in range(7))
    with pytest.raises(SystemExit, match="unexpected CreateBonus pointer"):
        patch_rom.build_item_sanity_bonus_table_writes(bad_arm, hook_target, profile)

    bad_range = bytearray(rom)
    oob_ptr = (rom_base + 0x100) | 1
    bad_range[bonus_table_off:bonus_table_off + 28] = b"".join(oob_ptr.to_bytes(4, "little") for _ in range(7))
    with pytest.raises(SystemExit, match="unexpected CreateBonus pointer"):
        patch_rom.build_item_sanity_bonus_table_writes(bad_range, hook_target, profile)
