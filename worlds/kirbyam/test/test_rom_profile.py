"""Unit and regression tests for regional ROM profile loading, codegen, and parameterization."""

from __future__ import annotations

import ast
import copy
import importlib
from importlib import resources
import json
import re
import runpy
from pathlib import Path
from typing import Any, cast

import pytest

from worlds.kirbyam import rom_profile
from worlds.kirbyam.kirby_ap_payload import (
    collectible_art,
    color_patch,
    generate_rom_profile,
    patch_rom,
    vitality_patch,
    world_statue_assets,
)

WORLD_DIR = Path(__file__).resolve().parents[1]
PAYLOAD_DIR = WORLD_DIR / "kirby_ap_payload"
PROFILES_DIR = WORLD_DIR / "rom_profiles"


def _load_usa_raw() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads((PROFILES_DIR / "us.json").read_text(encoding="utf-8")),
    )


def test_usa_profile_loads_and_matches_expected_inventory() -> None:
    assert "us" in rom_profile.available_rom_profiles()
    profile = rom_profile.load_rom_profile("us")
    assert profile.schema_version == rom_profile.SUPPORTED_SCHEMA_VERSION
    assert profile.region == "us"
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

    # Provenance fields validate header codes and hex digest lengths
    bad = _load_usa_raw()
    bad["provenance"]["game_code"] = "B8K"
    with pytest.raises(ValueError, match="provenance.game_code"):
        rom_profile.parse_rom_profile(bad)

    bad = _load_usa_raw()
    bad["provenance"]["md5"] = "ZZZZ"
    with pytest.raises(ValueError, match="provenance.md5"):
        rom_profile.parse_rom_profile(bad)

    bad = _load_usa_raw()
    bad["provenance"]["sha256"] = "1234"
    with pytest.raises(ValueError, match="provenance.sha256"):
        rom_profile.parse_rom_profile(bad)

    # Enemy ability table base must track object2_metadata_table + 6
    bad = _load_usa_raw()
    bad["rom_tables"]["enemy_ability_table_base_offset"] = "0x00351650"
    with pytest.raises(ValueError, match="enemy_ability_table_base_offset"):
        rom_profile.parse_rom_profile(bad)

    # Statue table offsets[0] must match statue_art.ability_table_offset
    bad = _load_usa_raw()
    bad["rom_tables"]["statue_ability_table_offsets"][0] = "0x00353900"
    with pytest.raises(ValueError, match="statue_ability_table_offsets"):
        rom_profile.parse_rom_profile(bad)

    # Retain Ability damage site and prologue byte lengths are validated
    bad = _load_usa_raw()
    bad["rom_hooks"]["retain_ability"]["damage_sites"][0]["expected_hex"] = "3a 49"
    with pytest.raises(ValueError, match="damage_sites"):
        rom_profile.parse_rom_profile(bad)

    bad = _load_usa_raw()
    bad["rom_hooks"]["retain_ability"]["prologue_hooks"][0]["expected_hex"] = "10 b5"
    with pytest.raises(ValueError, match="prologue"):
        rom_profile.parse_rom_profile(bad)


def test_generated_rom_profile_artifacts_match_usa_profile() -> None:
    profile = rom_profile.load_rom_profile("us")
    rendered = generate_rom_profile.render_all_files(profile)
    assert set(rendered) == {
        "generated_rom_symbols.h",
        "generated_rom_symbols.inc",
        "generated_rom_layout.ld",
        "generated_minor_chests.inc",
        "generated_goal_game_doors.inc",
        "generated_ground_items.inc",
    }
    for filename, expected in rendered.items():
        actual = (PAYLOAD_DIR / filename).read_text(encoding="utf-8")
        assert actual == expected, (
            f"{filename} is out of sync with rom_profiles/us.json; "
            "run `python worlds/kirbyam/kirby_ap_payload/generate_rom_profile.py --region us`"
        )
    for region_name in ("us", "eu", "jp-rev1", "us-vc", "eu-vc"):
        reg = rom_profile.load_rom_profile(region_name)
        assert len(reg.ground_item_source_ptrs) == 371
        assert list(reg.ground_item_source_ptrs) == sorted(set(reg.ground_item_source_ptrs))


def test_patch_output_path_varies_by_region() -> None:
    assert patch_rom.get_fixed_patch_out("us").name == "base_patch_us.bsdiff4"
    assert patch_rom.get_fixed_patch_out("eu").name == "base_patch_eu.bsdiff4"
    assert patch_rom.get_fixed_patch_out("us-vc").name == "base_patch_us-vc.bsdiff4"
    assert patch_rom.get_fixed_patch_out("eu-vc").name == "base_patch_eu-vc.bsdiff4"
    assert patch_rom.get_fixed_patch_out("jp-rev1").name == "base_patch_jp-rev1.bsdiff4"


def test_vc_profiles_inherit_retail_layout_and_drive_dummy_validators() -> None:
    usa = rom_profile.load_rom_profile("us")
    eu = rom_profile.load_rom_profile("eu")
    us_vc = rom_profile.load_rom_profile("us-vc")
    eu_vc = rom_profile.load_rom_profile("eu-vc")

    assert usa.inherits is None
    assert usa.base_region == "us"
    assert eu.inherits is None
    assert eu.base_region == "eu"

    create_dummy = runpy.run_path(str(WORLD_DIR / "tools" / "create_dummy_rom.py"))["build_dummy_rom"]
    for vc, parent in ((us_vc, usa), (eu_vc, eu)):
        assert vc.inherits == parent.region
        assert vc.base_region == parent.region
        assert vc.linker == parent.linker
        assert vc.rom_functions == parent.rom_functions
        assert vc.rom_tables == parent.rom_tables
        assert vc.rom_hooks == parent.rom_hooks
        assert vc.rom_assets == parent.rom_assets
        assert vc.minor_chest_source_ptrs == parent.minor_chest_source_ptrs
        assert vc.levers == parent.levers
        assert vc.goal_game_doors == parent.goal_game_doors
        assert vc.provenance.game_code == parent.provenance.game_code
        assert vc.provenance.maker_code == parent.provenance.maker_code
        assert vc.provenance.md5 != parent.provenance.md5

        dummy_vc = create_dummy(vc)
        blank_ext = bytes(vc.linker.extension_limit)
        patch_rom.validate_rom_callsite_instructions(dummy_vc, vc)
        patch_rom.validate_candy_room_table(dummy_vc, vc)
        patch_rom.validate_receipt_sound_native_contract(dummy_vc, vc)
        patch_rom.validate_wind_chute_routes(dummy_vc, vc)
        collectible_art.build_collectible_art_table(dummy_vc, blank_ext, profile=vc)
        world_statue_assets.build_statue_art_table(dummy_vc, blank_ext, profile=vc)
        patch_rom.build_hub_teleport_writes(dummy_vc, vc.linker.payload_rom_addr + 0x100, vc)


def test_profile_inheritance_rejects_cycles_invalid_parents_and_mismatched_region(
    tmp_path: Path,
) -> None:
    profiles_dir = tmp_path / "rom_profiles"
    profiles_dir.mkdir()
    usa_raw = _load_usa_raw()
    (profiles_dir / "us.json").write_text(json.dumps(usa_raw), encoding="utf-8")

    (profiles_dir / "self-cycle.json").write_text(
        json.dumps({"schema_version": 1, "region": "self-cycle", "inherits": "self-cycle"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Circular ROM profile inheritance"):
        rom_profile.load_rom_profile("self-cycle", profiles_dir=profiles_dir)

    (profiles_dir / "loop-a.json").write_text(
        json.dumps({"schema_version": 1, "region": "loop-a", "inherits": "loop-b"}),
        encoding="utf-8",
    )
    (profiles_dir / "loop-b.json").write_text(
        json.dumps({"schema_version": 1, "region": "loop-b", "inherits": "loop-a"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Circular ROM profile inheritance"):
        rom_profile.load_rom_profile("loop-a", profiles_dir=profiles_dir)

    (profiles_dir / "bad-parent.json").write_text(
        json.dumps({"schema_version": 1, "region": "bad-parent", "inherits": "../usa"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid inherits region identifier"):
        rom_profile.load_rom_profile("bad-parent", profiles_dir=profiles_dir)

    (profiles_dir / "missing-parent.json").write_text(
        json.dumps({"schema_version": 1, "region": "missing-parent", "inherits": "jp"}),
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError, match="Unknown ROM profile 'jp'"):
        rom_profile.load_rom_profile("missing-parent", profiles_dir=profiles_dir)

    (profiles_dir / "wrong-region.json").write_text(
        json.dumps({"schema_version": 1, "region": "other", "inherits": "us"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not match requested region"):
        rom_profile.load_rom_profile("wrong-region", profiles_dir=profiles_dir)

    (profiles_dir / "bad-child-schema.json").write_text(
        json.dumps({"schema_version": 999, "region": "bad-child-schema", "inherits": "us"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unsupported schema_version"):
        rom_profile.load_rom_profile("bad-child-schema", profiles_dir=profiles_dir)

    # Multi-hop inheritance resolves root base_region cleanly.
    (profiles_dir / "us-vc.json").write_text(
        (PROFILES_DIR / "us-vc.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (profiles_dir / "us-vc-alt.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "region": "us-vc-alt",
                "inherits": "us-vc",
                "description": "Two-hop inherited variant.",
                "provenance": {"md5": "0123456789ABCDEF0123456789ABCDEF"},
            }
        ),
        encoding="utf-8",
    )
    multi_hop = rom_profile.load_rom_profile("us-vc-alt", profiles_dir=profiles_dir)
    assert multi_hop.inherits == "us-vc"
    assert multi_hop.base_region == "us"
    assert multi_hop.linker == rom_profile.load_rom_profile("us").linker
    assert multi_hop.provenance.md5 == "0123456789ABCDEF0123456789ABCDEF"


def test_eu_profile_loads_and_drives_codegen_and_dummy_patch() -> None:
    eu = rom_profile.load_rom_profile("eu")
    assert eu.region == "eu"
    assert eu.provenance.game_code == "B8KP"
    assert eu.provenance.maker_code == "01"
    assert eu.provenance.md5 == "1C759EDF84A20174989588664BBBEC55"
    assert eu.linker.payload_offset == 0x0015E000
    assert eu.linker.ap_config_addr == 0x0815FB88
    assert eu.linker.auth_token_addr == 0x08F50000

    rendered = generate_rom_profile.render_all_files(eu)
    assert "AP_PAYLOAD_ADDR = 0x0815E000;" in rendered["generated_rom_layout.ld"]
    assert "AP_CONFIG_ADDR = 0x0815FB88;" in rendered["generated_rom_layout.ld"]
    assert "#define KIRBY_AUTH_TOKEN_ADDR 0x08F50000u" in rendered["generated_rom_symbols.h"]
    assert "#define KIRBY_FN_KIRBY_TASK_MAIN_THUMB 0x0803EE55u" in rendered["generated_rom_symbols.h"]
    assert ".equ KIRBY_RET_AP_BATTERY_HUD_INIT, 0x08033A3F" in rendered["generated_rom_symbols.inc"]

    dummy_eu = runpy.run_path(str(WORLD_DIR / "tools" / "create_dummy_rom.py"))["build_dummy_rom"](eu)
    assert len(dummy_eu) == eu.provenance.expected_rom_size

    # Exercise full EU Python contract validators against the synthetic EU ROM
    blank_ext = bytes(eu.linker.extension_limit)
    patch_rom.validate_rom_callsite_instructions(dummy_eu, eu)
    patch_rom.validate_candy_room_table(dummy_eu, eu)
    patch_rom.validate_receipt_sound_native_contract(dummy_eu, eu)
    collectible_art.build_collectible_art_table(dummy_eu, blank_ext, profile=eu)
    world_statue_assets.build_statue_art_table(dummy_eu, blank_ext, profile=eu)
    patch_rom.build_hub_teleport_writes(dummy_eu, eu.linker.payload_rom_addr + 0x100, eu)


def test_jp_rev1_profile_loads_and_enforces_revision_guard() -> None:
    jp = rom_profile.load_rom_profile("jp-rev1")
    assert jp.region == "jp-rev1"
    assert jp.provenance.game_code == "B8KJ"
    assert jp.provenance.maker_code == "01"
    assert jp.provenance.software_version == 1
    assert jp.linker.payload_offset == 0x0015DA00
    assert jp.linker.ap_config_addr == 0x0815F588
    assert jp.linker.auth_token_addr == 0x08F90000

    rendered = generate_rom_profile.render_all_files(jp)
    assert "AP_PAYLOAD_ADDR = 0x0815DA00;" in rendered["generated_rom_layout.ld"]
    assert "#define KIRBY_AUTH_TOKEN_ADDR 0x08F90000u" in rendered["generated_rom_symbols.h"]
    assert rom_profile.game_code_requires_software_version_check("B8KJ") is True
    assert rom_profile.game_code_requires_software_version_check("B8KE") is False
    assert rom_profile.game_code_requires_software_version_check("B8KP") is False

    dummy_jp = runpy.run_path(str(WORLD_DIR / "tools" / "create_dummy_rom.py"))["build_dummy_rom"](jp)
    assert len(dummy_jp) == jp.provenance.expected_rom_size
    assert dummy_jp[0xBC] == 1
    assert rom_profile.detect_rom_profile_from_bytes(bytes(dummy_jp)) == jp

    # Japan Rev 0 (0xBC == 0) must be rejected instead of misidentified as jp-rev1.
    dummy_jp_v0 = bytearray(dummy_jp)
    dummy_jp_v0[0xBC] = 0
    assert rom_profile.detect_rom_profile_from_bytes(bytes(dummy_jp_v0)) is None

    blank_ext = bytes(jp.linker.extension_limit)
    patch_rom.validate_rom_callsite_instructions(dummy_jp, jp)
    patch_rom.validate_candy_room_table(dummy_jp, jp)
    patch_rom.validate_receipt_sound_native_contract(dummy_jp, jp)
    collectible_art.build_collectible_art_table(dummy_jp, blank_ext, profile=jp)
    world_statue_assets.build_statue_art_table(dummy_jp, blank_ext, profile=jp)
    patch_rom.build_hub_teleport_writes(dummy_jp, jp.linker.payload_rom_addr + 0x100, jp)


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


def test_runtime_modules_and_health_tables_match_default_rom_profile() -> None:
    """Every runtime world/protocol module derives USA constants from DEFAULT_ROM_PROFILE."""
    from worlds.kirbyam import (
        area_boss_goal,
        client,
        completion,
        conditional_routes,
        copy_room_protocol,
        enemy_ability_data,
        enemy_ability_runtime_patch,
        enemy_health_scaling,
        goal_game_protocol,
        hub_protocol,
        phone_protocol,
        random_teleport,
        receipt_sounds,
        receipt_visuals,
        receipts,
        retain_ability,
        reward_art_config,
        reward_art_types,
        rom,
        vitality,
    )

    p = rom_profile.DEFAULT_ROM_PROFILE
    assert rom.AREA_KEYS_CONFIG_ROM_OFFSET == p.linker.area_keys_config_offset
    assert rom.ABILITY_RANDOMIZATION_MINNY_ROM_OFFSET == p.linker.minny_config_offset
    assert rom.HEALTH_INITIAL_ROM_OFFSET == p.linker.health_config_offset
    assert rom.STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET == p.linker.starting_color_config_offset
    assert rom.ABILITY_GATE_MASK_INITIAL_ROM_OFFSET == p.linker.ability_gate_mask_config_offset
    assert (
        rom.ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET
        == p.linker.statue_allowed_mask_config_offset
    )
    assert rom.ROOM_VISIT_ART_CONFIG_ROM_OFFSET == p.extension_offset("visit_room_art_config")
    assert rom.KirbyAmProcedurePatch.hash == p.provenance.md5

    assert vitality.HEALTH_CONFIG_OFFSET == p.linker.health_config_offset
    assert area_boss_goal.AREA_BOSS_GOAL_CONFIG_ROM_OFFSET == p.extension_offset("area_boss_goal_config")
    assert completion.FULL_COMPLETION_MARKER_OFFSET == p.extension_offset("full_completion_info")
    assert completion.PHYSICAL_SAVE_ADDRESS == p.ewram_addr("world_props_saved_checks")
    assert conditional_routes.CandyFuseContract.ROM_OFFSET == p.extension_offset("candy912_config")
    assert (
        conditional_routes.Room16TimerContract.ROM_OFFSET
        == p.table_offset("room16_switch_timer_offset")
    )

    assert copy_room_protocol.COPY_ROOM_MARKER_OFFSET == p.extension_offset("copy_room_info")
    assert copy_room_protocol.COPY_ROOM_CONTEXT_ADDRESS == p.transport_addr("copy_room_context")
    assert copy_room_protocol.COPY_ROOM_REQUEST_ADDRESS == p.transport_addr("copy_room_request")
    assert copy_room_protocol.PROGRESS_RESTORE_ADDRESS == p.transport_addr("progress_restore")
    assert copy_room_protocol.AUTH_TOKEN_OFFSET == p.linker.auth_token_offset

    assert goal_game_protocol.GOAL_MARKER_OFFSET == p.extension_offset("goal_info")
    assert goal_game_protocol.GOAL_RECORD_ADDRESS == p.ewram_addr("world_props_auth_record")
    assert hub_protocol.HUB_MARKER_OFFSET == p.extension_offset("hub_info")

    assert phone_protocol.PHONE_CONFIG_OFFSET == p.extension_offset("phone_config")
    assert phone_protocol.PHONE_CONFIG_BUS_ADDRESS == p.extension_addr("phone_config")
    assert phone_protocol.PHONE_CONTEXT_ADDRESS == p.transport_addr("phone_context")
    assert phone_protocol.PHONE_REQUEST_ADDRESS == p.transport_addr("phone_request")

    assert (
        random_teleport.RANDOM_TELEPORT_ROM_MARKER_OFFSET
        == p.extension_offset("random_teleport_info")
    )
    assert random_teleport.RANDOM_TELEPORT_NONCE_ADDR == p.transport_addr("random_teleport_nonce")
    assert random_teleport.RANDOM_TELEPORT_EPOCH_ADDR == p.transport_addr("random_teleport_epoch")

    assert receipt_sounds.CUE_ROM_OFFSET == p.extension_offset("receipt_cue_info")
    assert receipt_sounds.CUE_MAILBOX == p.transport_addr("cue_mailbox")
    assert receipt_visuals.VISUAL_ROM_OFFSET == p.extension_offset("receipt_visual_info")
    assert receipt_visuals.VISUAL_MAILBOX == p.transport_addr("visual_mailbox")
    assert receipt_visuals.AREA_KEY_ART_HEADER_OFFSET == p.extension_offset("area_key_art_table")
    assert receipts.SLEEP_ROM_MARKER_OFFSET == p.extension_offset("sleep_info")
    from .. import amnesia
    assert amnesia.AMNESIA_ROM_MARKER_OFFSET == p.extension_offset("amnesia_info")
    assert p.transport_addr("amnesia_state") == 0x0203B540
    assert rom.MASTER_GATE_INFO_ROM_OFFSET == p.extension_offset("master_gate_info")
    from .. import dark_mind_eye_skip
    assert dark_mind_eye_skip.DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET == p.extension_offset(
        "dark_mind_eye_skip_config"
    )
    assert p.extension_offset("dark_mind_eye_skip_config") == 0x101F530
    from .. import miniboss_checks
    assert miniboss_checks.MINIBOSS_CONFIG_ROM_OFFSET == p.extension_offset("miniboss_config")
    assert p.extension_offset("miniboss_config") == 0x101F540
    assert miniboss_checks.MINIBOSS_FLAGS_ADDRESS == p.ewram_addr("world_props_miniboss_flags")
    assert p.fn("miniboss_defeat") == 0x0809D060
    assert len(p.rom_hooks["miniboss_defeat_callsites"]) == 2

    assert retain_ability.RETAIN_ABILITY_CONFIG_ROM_OFFSET == p.extension_offset(
        "retain_ability_config"
    )
    assert reward_art_config.REWARD_ART_CONFIG_ROM_OFFSET == p.extension_offset("reward_art_config")
    assert (
        reward_art_types.CUSTOM_STATUE_ART_ROM_OFFSET
        == p.extension_offset("custom_statue_art_table")
    )
    assert enemy_ability_data.ENEMY_ABILITY_TABLE_BASE_OFFSET == p.table_offset(
        "enemy_ability_table_base_offset"
    )
    assert enemy_ability_runtime_patch.STATUE_CONFIG_ROM_OFFSET == p.extension_offset(
        "world_statue_config"
    )
    assert enemy_ability_runtime_patch.ENEMY_SOURCE_CONFIG_ROM_OFFSET == p.extension_offset(
        "enemy_source_config"
    )

    assert client.EXPECTED_ROM_GAME_CODE == p.provenance.game_code.lower()
    assert client.EXPECTED_ROM_MAKER_CODE == p.provenance.maker_code
    assert client._MAIN_HOOK_OFFSET == p.hook_int("main_hook_offset")
    assert client._PAYLOAD_OFFSET == p.linker.payload_legacy_offset
    assert client._EXTENSION_ROM_OFFSET == p.linker.extension_offset
    assert client._OWNERSHIP_ADDR == p.ewram_addr("world_props_progress_word")
    assert client._KIRBY_TASK_CALLBACK == p.thumb_fn("kirby_task_main")
    assert client._ROOM_PROPS_ROM_BASE == p.table_offset("room_props_offset")

    # enemy_health_scaling.py is Git-blob SHA-pinned in immutable evidence tests;
    # cross-check that its constants stay aligned with rom_profiles/us.json.
    assert enemy_health_scaling.REGULAR_ENEMY_METER_TABLE_OFFSET == p.table_offset(
        "regular_enemy_meter_table_offset"
    )
    assert enemy_health_scaling.BOSS_METER_TABLE_OFFSET == p.table_offset("boss_meter_table_offset")
    assert enemy_health_scaling.BOSS_HEALTH_TABLE_OFFSET == p.table_offset(
        "boss_health_table_offset"
    )
    assert enemy_health_scaling.DARK_MIND_FORM1_HEALTH_TABLE_OFFSET == p.table_offset(
        "dark_mind_form1_health_table_offset"
    )
    assert enemy_health_scaling.DARK_MIND_FORM1_METER_TABLE_OFFSET == p.table_offset(
        "dark_mind_form1_meter_table_offset"
    )
    assert enemy_health_scaling.REGULAR_ENEMY_TABLE_OFFSET == p.table_offset(
        "object2_metadata_table"
    )


def test_default_profile_matches_world_data_manifests() -> None:
    """Regional USA profile agrees with addresses.json, full_completion, minor chests, and goal doors."""
    p = rom_profile.DEFAULT_ROM_PROFILE
    addresses = json.loads((WORLD_DIR / "data" / "addresses.json").read_text(encoding="utf-8"))
    assert int(addresses["rom"]["gArchipelagoInfo"], 16) == p.linker.auth_token_addr
    assert int(addresses["ram"]["transport"]["shard_bitfield"], 16) == p.transport_addr("mailbox_base")
    assert (
        int(addresses["ram"]["transport"]["copy_room_context"], 16)
        == p.transport_addr("copy_room_context")
    )
    assert (
        int(addresses["ram"]["transport"]["copy_room_ownership_request"], 16)
        == p.transport_addr("copy_room_request")
    )
    assert int(addresses["ram"]["native"]["current_room_native"], 16) == p.ewram_addr("current_room")
    assert int(addresses["ram"]["native"]["room_visit_flags_native"], 16) == p.ewram_addr(
        "visited_doors"
    )
    assert int(addresses["ram"]["native"]["shard_bitfield_native"], 16) == p.ewram_addr(
        "treasures_shards"
    )

    fc = json.loads((WORLD_DIR / "data" / "full_completion.json").read_text(encoding="utf-8"))
    native = fc["native_addresses"]
    assert int(native["chest_flags"]["address"], 16) == p.ewram_addr("treasures_small_chests")
    assert int(native["shards"]["address"], 16) == p.ewram_addr("treasures_shards")
    assert int(native["room_visits"]["address"], 16) == p.ewram_addr("visited_doors")
    assert int(native["world_switches"]["address"], 16) == p.ewram_addr("boss_mirror_table")
    assert int(native["save_id"]["address"], 16) == p.ewram_addr("save_slot_id")
    assert int(native["ai_state"]["address"], 16) == p.ewram_addr("ai_kirby_state")
    assert int(native["demo_flags"]["address"], 16) == p.ewram_addr("demo_playback_flags")

    mc = json.loads((WORLD_DIR / "data" / "minor_chest_manifest.json").read_text(encoding="utf-8"))
    expected_chests = tuple(
        p.linker.rom_base + int(entry["resolved_rom_offset"], 16) for entry in mc["entries"]
    )
    assert p.minor_chest_source_ptrs == expected_chests

    gd = json.loads((WORLD_DIR / "data" / "goal_game_doors.json").read_text(encoding="utf-8"))
    expected_doors = tuple(
        (p.linker.rom_base + int(door["rom_offset"]), int(goal["source_room"]),
         int(door["destination_room"]), int(goal["bit_index"]))
        for goal in gd["goals"]
        for door in goal["doors"]
    )
    actual_doors = tuple(
        (d.door_ptr, d.source_room, d.dest_room, d.bit_index) for d in p.goal_game_doors
    )
    assert actual_doors == expected_doors


def test_rom_profile_packaged_zip_fallback_uses_package_anchor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Loading profiles inside an .apworld ZIP works with Python 3.11 package anchors."""
    real_files = resources.files

    def package_only_files(anchor: str) -> Any:
        mod = importlib.import_module(anchor)
        if mod.__spec__ is None or mod.__spec__.submodule_search_locations is None:
            raise TypeError(f"{anchor!r} is not a package")
        return real_files(anchor)

    monkeypatch.setattr(rom_profile, "__file__", str(tmp_path / "kirbyam.apworld/kirbyam/rom_profile.py"))
    monkeypatch.setattr(resources, "files", package_only_files)
    assert {"us", "eu", "us-vc", "eu-vc", "jp-rev1"} <= set(rom_profile.available_rom_profiles())
    loaded = rom_profile.load_rom_profile("us")
    assert loaded.provenance == rom_profile.DEFAULT_ROM_PROFILE.provenance
    loaded_us_vc = rom_profile.load_rom_profile("us-vc")
    assert loaded_us_vc.inherits == "us"
    assert loaded_us_vc.linker == loaded.linker
    loaded_eu_vc = rom_profile.load_rom_profile("eu-vc")
    assert loaded_eu_vc.inherits == "eu"
    assert loaded_eu_vc.base_region == "eu"


def test_create_dummy_rom_uses_default_profile() -> None:
    dummy = runpy.run_path(str(WORLD_DIR / "tools" / "create_dummy_rom.py"))["build_dummy_rom"]()
    assert len(dummy) == rom_profile.DEFAULT_ROM_PROFILE.provenance.expected_rom_size


def test_build_packaging_includes_all_supported_regional_profiles_and_patches() -> None:
    from worlds.kirbyam import build

    regions = rom_profile.available_rom_profiles()
    assert set(regions) == set(build.discover_rom_regions(WORLD_DIR))
    for region in regions:
        assert f"rom_profiles/{region}.json" in build._REQUIRED_PACKAGE_PATHS
        assert f"data/base_patch_{region}.bsdiff4" in build._REQUIRED_PACKAGE_PATHS


def test_no_hardcoded_regional_addresses_in_parameterized_runtime_modules() -> None:
    """Ensure newly parameterized runtime modules keep regional addresses in rom_profiles/."""
    allowed_bus_bounds = {
        0x08000000, 0x0A000000,
        0x02000000, 0x02040000,
        0x03000000, 0x03007FEC, 0x03008000,
        0x09000000,
    }
    runtime_modules = (
        "area_boss_goal.py",
        "client.py",
        "client_commands.py",
        "client_delivery.py",
        "client_polling.py",
        "client_state.py",
        "completion.py",
        "conditional_routes.py",
        "copy_room_protocol.py",
        "enemy_ability_data.py",
        "enemy_ability_runtime_patch.py",
        "goal_game_protocol.py",
        "hub_protocol.py",
        "phone_protocol.py",
        "random_teleport.py",
        "receipt_sounds.py",
        "receipt_visuals.py",
        "receipts.py",
        "retain_ability.py",
        "reward_art_config.py",
        "reward_art_types.py",
        "rom.py",
        "room_transition_rom.py",
        "traversal.py",
        "vitality.py",
    )
    offenders: list[str] = []
    for rel in runtime_modules:
        tree = ast.parse((WORLD_DIR / rel).read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and type(node.value) is int:
                value = node.value
                in_bus = (
                    (0x02000000 <= value < 0x02040000)
                    or (0x03000000 <= value < 0x03008000)
                    or (0x08000000 <= value < 0x0A000000)
                )
                if in_bus and value not in allowed_bus_bounds:
                    offenders.append(f"{rel}:{node.lineno}: 0x{value:08X}")
    assert not offenders, "Hardcoded regional addresses found in runtime modules:\n" + "\n".join(offenders)


def test_rom_profile_extension_bounds_reads_and_minor_chest_translation() -> None:
    from dataclasses import replace

    default = rom_profile.DEFAULT_ROM_PROFILE
    canon_offset = next(iter(rom_profile._canonical_minor_chest_offset_set()))
    for region in rom_profile.available_rom_profiles():
        profile = rom_profile.load_rom_profile(region)
        bounds = profile.extension_slot_bounds()
        ordered = sorted(bounds.values(), key=lambda entry: entry.start_addr)
        assert ordered[0].start_addr >= profile.linker.extension_addr
        assert ordered[-1].end_addr == profile.linker.extension_addr + profile.linker.extension_limit
        for prev, curr in zip(ordered, ordered[1:]):
            assert prev.capacity > 0
            assert prev.end_addr == curr.start_addr
            assert prev.end_offset == curr.start_offset
        assert profile.extension_slot_capacity("collectible_art_table") == bounds["collectible_art_table"].capacity

        assert profile.room_props_doors_idx_read(3) == (profile.room_props_offset + 3 * 0x28 + 0x24, 2, "ROM")
        assert profile.auth_token_read() == (profile.linker.auth_token_offset, 16, "ROM")
        assert profile.health_config_read() == (profile.linker.health_config_offset, 4, "ROM")
        assert profile.extension_read("phone_config", 12) == (profile.extension_offset("phone_config"), 12, "ROM")

        regional = profile.minor_chest_offset_to_regional(canon_offset)
        assert regional is not None
        assert profile.minor_chest_ptr_to_canonical(profile.linker.rom_base + regional) == canon_offset
        assert profile.minor_chest_ptr_to_canonical(regional) == canon_offset
        assert profile.minor_chest_ptr_to_canonical(profile.linker.rom_base + 0x100) is None

    dup_linker = replace(
        default.linker,
        extension_slots={"a": default.linker.extension_addr, "b": default.linker.extension_addr},
    )
    with pytest.raises(ValueError, match="share 0x"):
        dup_linker.extension_slot_bounds()

    oob_linker = replace(
        default.linker,
        extension_slots={"oob": default.linker.extension_addr + default.linker.extension_limit},
    )
    with pytest.raises(ValueError, match="falls outside"):
        oob_linker.extension_slot_bounds()
