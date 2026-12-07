"""Unit and regression tests for regional ROM profile loading, codegen, and parameterization."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, cast

import pytest

from worlds.kirbyam.kirby_ap_payload import (
    color_patch,
    generate_rom_profile,
    patch_rom,
    rom_profile,
    vitality_patch,
)

WORLD_DIR = Path(__file__).resolve().parents[1]
PAYLOAD_DIR = WORLD_DIR / "kirby_ap_payload"


def _load_usa_raw() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads((PAYLOAD_DIR / "rom_profiles" / "usa.json").read_text(encoding="utf-8")),
    )


def test_usa_profile_loads_and_matches_expected_inventory() -> None:
    assert "usa" in rom_profile.available_rom_profiles()
    profile = rom_profile.load_rom_profile("usa")
    assert profile.schema_version == rom_profile.SUPPORTED_SCHEMA_VERSION
    assert profile.region == "usa"
    assert profile.provenance.game_code == "B8KE"
    assert profile.provenance.expected_rom_size == 0x1000000
    assert profile.linker.payload_offset == 0x0015DB00
    assert profile.linker.ap_config_addr == 0x0815F688
    assert profile.linker.extension_addr == 0x09000000
    assert len(profile.minor_chest_source_ptrs) == 65
    assert len(profile.levers) == 4
    assert len(profile.goal_game_doors) == 33
    assert len(profile.battery_sites) == 13
    assert len(profile.rom_functions) >= 70


def test_load_rom_profile_rejects_unknown_and_malformed_region_names() -> None:
    with pytest.raises(FileNotFoundError, match="Unknown ROM profile"):
        rom_profile.load_rom_profile("nonexistent_region")
    for bad in ("", "../usa", "USA!", "eu/rev1"):
        with pytest.raises(ValueError, match="Invalid ROM profile region name"):
            rom_profile.load_rom_profile(bad)


def test_parse_rom_profile_enforces_schema_alignment_and_coupling_invariants() -> None:
    # Unsupported schema version
    bad = _load_usa_raw()
    bad["schema_version"] = 999
    with pytest.raises(ValueError, match="unsupported schema_version"):
        rom_profile.parse_rom_profile(bad)

    # Misaligned native function (odd address instead of even ROM bus addr)
    bad = _load_usa_raw()
    bad["rom_functions"]["world_props_entry"] = "0x08002889"
    with pytest.raises(ValueError, match="2-byte aligned"):
        rom_profile.parse_rom_profile(bad)

    # Config window must end exactly at payload_rom_addr + payload_max_size
    bad = _load_usa_raw()
    bad["linker"]["ap_config_addr"] = "0x0815F684"
    with pytest.raises(ValueError, match="must match payload window end"):
        rom_profile.parse_rom_profile(bad)

    # Transport RAM must never overlap native EWRAM symbols
    bad = _load_usa_raw()
    bad["ram_transport"]["mailbox_base"] = bad["ram_native"]["ewram"]["kirbys"]
    with pytest.raises(ValueError, match="transport RAM overlaps native EWRAM"):
        rom_profile.parse_rom_profile(bad)

    # Battery return_lr must match (rom_base + offset + 4) | 1
    bad = _load_usa_raw()
    bad["rom_hooks"]["battery_sites"][0]["return_lr"] = "0x08033A05"
    with pytest.raises(ValueError, match="return_lr"):
        rom_profile.parse_rom_profile(bad)

    # Phone gate resume_thumb_addr must match (rom_base + entry_offset + 8) | 1
    bad = _load_usa_raw()
    bad["rom_hooks"]["phone_gate"]["resume_thumb_addr"] = "0x08056C37"
    with pytest.raises(ValueError, match="phone_gate.resume_thumb_addr"):
        rom_profile.parse_rom_profile(bad)

    # Duplicate minor chest pointers are rejected
    bad = _load_usa_raw()
    bad["minor_chest_source_ptrs"][1] = bad["minor_chest_source_ptrs"][0]
    with pytest.raises(ValueError, match="duplicate pointer"):
        rom_profile.parse_rom_profile(bad)


def test_generated_rom_profile_artifacts_match_usa_profile() -> None:
    profile = rom_profile.load_rom_profile("usa")
    rendered = generate_rom_profile.render_all_files(profile)
    assert set(rendered) == {
        "generated_rom_symbols.h",
        "generated_rom_symbols.inc",
        "generated_rom_layout.ld",
        "generated_minor_chests.inc",
        "generated_goal_game_doors.inc",
    }
    for filename, expected in rendered.items():
        actual = (PAYLOAD_DIR / filename).read_text(encoding="utf-8")
        assert actual == expected, (
            f"{filename} is out of sync with rom_profiles/usa.json; "
            "run `python worlds/kirbyam/kirby_ap_payload/generate_rom_profile.py --region usa`"
        )


def test_patch_output_path_varies_by_region() -> None:
    assert patch_rom.get_fixed_patch_out("usa").name == "base_patch.bsdiff4"
    assert patch_rom.get_fixed_patch_out("eu").name == "base_patch_eu.bsdiff4"


def _build_synthetic_shifted_profile() -> Any:
    """Create a valid synthetic non-USA profile with shifted ROM/RAM/hook offsets."""
    raw = copy.deepcopy(_load_usa_raw())
    raw["region"] = "eu_synth"
    raw["description"] = "Synthetic shifted profile for parameterization unit tests."
    raw["provenance"]["game_code"] = "B8KP"

    # Shift payload & config window by +0x400
    raw["linker"]["payload_offset"] = "0x0015DF00"
    raw["linker"]["payload_legacy_offset"] = "0x0015E400"
    raw["linker"]["ap_config_addr"] = "0x0815FA88"

    # Shift a representative set of RAM & ROM symbols
    raw["ram_transport"]["mailbox_base"] = "0x0203B400"
    raw["ram_native"]["ewram"]["kirbys"] = "0x02021000"
    raw["rom_functions"]["draw_health_hud"] = "0x0803528C"
    raw["rom_functions"]["treasure_menu_select"] = "0x081448E0"
    raw["rom_functions"]["get_vitality_count"] = "0x0801A00C"
    raw["rom_functions"]["goal_start_callback"] = "0x0800DDAC"
    raw["rom_functions"]["goal_landed_callback"] = "0x0800D3E0"
    raw["rom_functions"]["goal_doorway_transition"] = "0x080563D0"
    raw["rom_functions"]["file_select_draw"] = "0x0813AE9C"
    raw["rom_functions"]["title_screen_main"] = "0x08149EC0"
    raw["rom_functions"]["title_screen_destroy"] = "0x0814A2C8"
    raw["rom_functions"]["load_bg_palette"] = "0x0803D31C"

    raw["rom_tables"]["obj_palette_dispatch_offset"] = "0x00D60920"

    # Shift hook callsites
    raw["rom_hooks"]["vitality_chest_collect_call_offset"] = "0x0000B1CC"
    raw["rom_hooks"]["health_hud_callsites"] = ["0x00033AB2", "0x00033CF2", "0x00035B62"]
    raw["rom_hooks"]["treasure_paint_call_offset"] = "0x0014416C"
    raw["rom_hooks"]["initial_health_call_offset"] = "0x0003EC0E"
    raw["rom_hooks"]["initial_health_add_offset"] = "0x0003EC12"
    raw["rom_hooks"]["collection_menu_vitality_call_offset"] = "0x0014390A"
    raw["rom_hooks"]["automatic_transition_guard_offset"] = "0x0003FF10"
    raw["rom_hooks"]["automatic_transition_guard_return_rom_addr"] = "0x0803FF5A"
    raw["rom_hooks"]["goal_game"] = {
        "start_callback_pointer_offset": "0x0000C6F0",
        "landed_callback_pointer_offset": "0x0000D3DC",
        "doorway_transition_call_offset": "0x00055EF0",
    }
    raw["rom_hooks"]["phone_gate"]["entry_offset"] = "0x00056D2C"
    raw["rom_hooks"]["phone_gate"]["resume_thumb_addr"] = "0x08056D35"
    for site in raw["rom_hooks"]["battery_sites"]:
        shifted_off = int(site["offset"], 16) + 0x100
        site["offset"] = f"0x{shifted_off:08X}"
        site["return_lr"] = f"0x{(0x08000000 + shifted_off + 4) | 1:08X}"
    raw["rom_hooks"]["color_extension"]["hud_entry_offset"] = "0x0003D31C"
    raw["rom_hooks"]["title_badge_callbacks"] = [
        {"offset": "0x00149E7C", "native_function": "title_screen_main", "symbol": "ap_title_badge_main"},
        {"offset": "0x00149E80", "native_function": "title_screen_destroy", "symbol": "ap_title_badge_destroy"},
    ]
    return rom_profile.parse_rom_profile(raw, source="<synthetic_eu>")


def test_synthetic_shifted_profile_drives_codegen_and_python_patchers() -> None:
    profile = _build_synthetic_shifted_profile()
    rendered = generate_rom_profile.render_all_files(profile)

    assert "AP_PAYLOAD_ADDR = 0x0815DF00;" in rendered["generated_rom_layout.ld"]
    assert "AP_CONFIG_ADDR = 0x0815FA88;" in rendered["generated_rom_layout.ld"]
    assert "#define KIRBY_TRANSPORT_MAILBOX_BASE 0x0203B400u" in rendered["generated_rom_symbols.h"]
    assert "#define KIRBY_EWRAM_KIRBYS 0x02021000u" in rendered["generated_rom_symbols.h"]
    assert ".equ KIRBY_PHONE_GATE_RESUME_THUMB, 0x08056D35" in rendered["generated_rom_symbols.inc"]
    assert ".equ KIRBY_RET_AP_BATTERY_HUD_INIT, 0x08033B03" in rendered["generated_rom_symbols.inc"]

    # Build a synthetic ROM large enough for shifted hooks and verify each patcher uses profile offsets
    rom = bytearray(0x01000000)

    # 1. vitality_patch (uses shifted initial_health + collection_menu offsets)
    init_hp_off = 0x0003EC0E
    menu_vit_off = 0x0014390A
    rom[init_hp_off:init_hp_off + 6] = patch_rom.thumb_bl_bytes(0x08000000 + init_hp_off, 0x0801A00C) + b"\x06\x30"
    rom[menu_vit_off:menu_vit_off + 4] = patch_rom.thumb_bl_bytes(0x08000000 + menu_vit_off, 0x0801A00C)
    vit_writes = dict(
        vitality_patch.build_vitality_hook_writes(
            rom,
            capacity_target=0x0815E440,
            menu_target=0x0815E480,
            profile=profile,
        )
    )
    assert set(vit_writes) == {0x0003EC0E, 0x0003EC12, 0x0014390A}
    assert patch_rom.decode_thumb_bl_target(0x08000000 + init_hp_off, vit_writes[init_hp_off]) == 0x0815E440
    assert patch_rom.decode_thumb_bl_target(0x08000000 + menu_vit_off, vit_writes[menu_vit_off]) == 0x0815E480

    # 2. health HUD, treasure paint, initial health
    for off in (0x00033AB2, 0x00033CF2, 0x00035B62):
        rom[off:off + 4] = patch_rom.thumb_bl_bytes(0x08000000 + off, 0x0803528C)
    hud_writes = patch_rom.build_health_hud_writes(rom, 0x0815E000, profile=profile)
    assert set(hud_writes) == {0x00033AB2, 0x00033CF2, 0x00035B62}

    paint_off = 0x0014416C
    rom[paint_off:paint_off + 4] = patch_rom.thumb_bl_bytes(0x08000000 + paint_off, 0x081448E0)
    assert set(patch_rom.build_treasure_paint_writes(rom, 0x0815E100, profile=profile)) == {paint_off}

    assert set(patch_rom.build_initial_health_writes(rom, 0x0815E200, profile=profile)) == {0x0003EC0E, 0x0003EC12}

    # 3. phone gate + battery sites + goal game + title badge
    phone_off = 0x00056D2C
    rom[phone_off:phone_off + 8] = bytes.fromhex("F0 B5 47 46 80 B4 81 B0")
    assert set(patch_rom.build_phone_gate_writes(rom, 0x09001000, profile)) == {phone_off}

    bat_targets = {}
    for site in profile.battery_sites:
        rom[site.offset:site.offset + 4] = site.expected
        bat_targets[site.symbol] = 0x0815DF20
    bat_writes = patch_rom.build_battery_writes(rom, bat_targets, profile)
    assert set(bat_writes) == {site.offset for site in profile.battery_sites}

    rom[0xC6F0:0xC6F4] = (0x0800DDAD).to_bytes(4, "little")
    rom[0xD3DC:0xD3E0] = (0x0800D3E1).to_bytes(4, "little")
    rom[0x55EF0:0x55EF4] = patch_rom.thumb_bl_bytes(0x08055EF0, 0x080563D0)
    goal_writes = patch_rom.build_goal_game_writes(
        rom,
        {
            "goal_start_target": 0x09001100,
            "goal_landed_target": 0x09001200,
            "goal_transition_target": 0x0815E300,
        },
        profile,
    )
    assert set(goal_writes) == {0xC6F0, 0xD3DC, 0x55EF0}

    rom[0x149E7C:0x149E80] = (0x08149EC1).to_bytes(4, "little")
    rom[0x149E80:0x149E84] = (0x0814A2C9).to_bytes(4, "little")
    badge_writes = patch_rom.build_title_badge_writes(
        rom,
        {"ap_title_badge_main": 0x09000100, "ap_title_badge_destroy": 0x09000200},
        profile,
    )
    assert set(badge_writes) == {0x149E7C, 0x149E80}

    # 4. color_patch uses shifted dispatch & HUD entry offsets
    disp_off = 0x00D60920
    rom[disp_off:disp_off + 4] = (profile.fn("sprite_palette_cmd") | 1).to_bytes(4, "little")
    rom[0x0003D31C:0x0003D324] = bytes.fromhex("70 B5 04 1C 0D 1C 16 1C")
    ext = bytearray(0x10000)
    ext[0:12] = b"APCOL04\0" + b"\x00\x00\x00\x00"
    color_writes = color_patch.build_color_extension_writes(
        rom, bytes(ext), 0x09000200, 0x09000300, profile=profile
    )
    assert set(color_writes) == {0x1000000, disp_off, 0x0003D31C}


def test_no_hardcoded_usa_addresses_in_non_generated_payload_sources() -> None:
    """Prevent reintroduction of raw regional ROM/RAM addresses in native sources."""
    addr_re = re.compile(r"0x(?:08[0-9A-Fa-f]{6}|090[0-9A-Fa-f]{5}|020[0-9A-Fa-f]{5}|0300[0-9A-Fa-f]{4})")
    # GBA hardware bus/stack bounds (region-independent across all GBA cartridges).
    allowed_bus_bounds = {
        "0X08000000", "0X0A000000",
        "0X02000000", "0X02040000",
        "0X03000000", "0X03007FEC", "0X03008000",
        "0X09000000",
    }
    offenders: list[str] = []
    for path in sorted(PAYLOAD_DIR.iterdir()):
        if not path.is_file() or path.name.startswith("generated_"):
            continue
        if path.suffix not in {".c", ".h", ".s", ".inc", ".ld"}:
            continue
        text = path.read_text(encoding="utf-8")
        # Strip C block comments and line comments before scanning
        no_block = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        for lineno, line in enumerate(no_block.splitlines(), 1):
            code = line.split("//", 1)[0]
            if path.suffix == ".s":
                code = code.split("@", 1)[0]
            for match in addr_re.findall(code):
                if match.upper() not in allowed_bus_bounds:
                    offenders.append(f"{path.name}:{lineno}: {match}")
    assert not offenders, "Hardcoded regional addresses found outside rom_profiles/:\n" + "\n".join(offenders)
