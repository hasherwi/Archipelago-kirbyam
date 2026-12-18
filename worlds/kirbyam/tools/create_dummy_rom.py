#!/usr/bin/env python3
"""Create a deterministic synthetic KirbyAM ROM for patch-builder smoke checks."""

from __future__ import annotations

import argparse
import importlib.util
import random
import runpy
import struct
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[3]
PATCH_ROM_PATH = ROOT / "worlds" / "kirbyam" / "kirby_ap_payload" / "patch_rom.py"
ROM_BASE = 0x08000000
ROM_SIZE = 0x1000000


def _load_patch_rom_module() -> Any:
    spec = importlib.util.spec_from_file_location("kirbyam_patch_rom_fixture", PATCH_ROM_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load patch_rom.py from {PATCH_ROM_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_retain_ability_fixtures(rom: bytearray, patch_rom: Any, profile: Any) -> None:
    retain_cfg = profile.rom_hooks["retain_ability"]
    for site in retain_cfg["damage_sites"]:
        offset = int(str(site["offset"]), 16)
        expected = bytes.fromhex(str(site["expected_hex"]))
        rom[offset:offset + len(expected)] = expected
    for hook in retain_cfg["prologue_hooks"]:
        offset = int(str(hook["offset"]), 16)
        expected = bytes.fromhex(str(hook["expected_hex"]))
        rom[offset:offset + len(expected)] = expected
    for anim in retain_cfg["hurt_anim_fixes"]:
        offset = int(str(anim["offset"]), 16)
        rom[offset:offset + 4] = patch_rom.RETAIN_ABILITY_HURT_ANIM_ORIGINAL


def _write_engine_optimization_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    opt_cfg = profile.rom_hooks.get("engine_optimizations")
    if not isinstance(opt_cfg, dict):
        return
    cpuset_addr = int(str(opt_cfg["cpuset_fn_addr"]), 16)
    cpuset_off = cpuset_addr - profile.linker.rom_base
    cpuset_exp = bytes.fromhex(str(opt_cfg["cpuset_expected_hex"]))
    rom[cpuset_off:cpuset_off + len(cpuset_exp)] = cpuset_exp
    for idx in range(int(opt_cfg["cpuset_expected_callsites"])):
        put_bl(0x22100 + idx * 4, cpuset_addr)
    for key in ("obj_pal_transform", "bg_pal_transform"):
        offset = int(str(opt_cfg[f"{key}_offset"]), 16)
        expected = bytes.fromhex(str(opt_cfg[f"{key}_expected_hex"]))
        rom[offset:offset + len(expected)] = expected


def _write_reward_art_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    palette_base = int(str(profile.rom_assets["palette_base_offset"]), 16)
    put_bl(
        profile.hook_int("chest_reward_art_callsite"),
        profile.fn("chest_item_popup_create"),
    )
    put_bl(
        profile.hook_int("big_switch_reward_art_callsite"),
        profile.fn("small_switch_dispatch"),
    )
    put_bl(
        profile.hook_int("room_visit_reward_art_callsite"),
        profile.fn("record_room_visit"),
    )
    for _, target, offsets in patch_rom._boss_shard_art_hook_groups(profile):
        for offset in offsets:
            put_bl(offset, target)
    offset = int(str(profile.rom_assets["boss_shard_script"]["offset"]), 16)
    script = patch_rom._boss_shard_native_script(profile)
    rom[offset:offset + len(script)] = script
    offset = int(str(profile.rom_assets["chest_reward_art"]["native_script_offset"]), 16)
    script = patch_rom._chest_reward_art_native_script_data(profile)
    rom[offset:offset + len(script)] = script
    for offset, script in patch_rom._chest_reward_art_consumable_scripts(profile):
        rom[offset:offset + len(script)] = script
    native_pal_idx = int(profile.rom_assets["chest_reward_art"]["native_palette_index"])
    offset = palette_base + native_pal_idx * 32
    rom[offset:offset + 32] = b"".join(
        color.to_bytes(2, "little")
        for color in patch_rom.CHEST_REWARD_ART_NATIVE_PALETTE_DATA
    )


def _write_central_and_area_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    rom_base = profile.linker.rom_base
    templates = profile.table_offset("central_native_templates_offset")
    preload = profile.table_offset("central_native_preload_offset")
    central_info = profile.table_offset("central_object_list_info_offset")
    template_size = int(str(profile.rom_tables["central_template_size"]), 16)
    template_count = int(profile.rom_tables["central_native_template_count"])
    struct.pack_into("<II", rom, central_info, rom_base + templates, rom_base + preload)
    for index in range(template_count):
        start = templates + index * template_size
        rom[start:start + template_size] = bytes((
            1, template_size, 0, index,
        )) + bytes(template_size - 4)
    terminator = templates + template_count * template_size
    rom[terminator:preload] = bytes(preload - terminator)
    rom[preload:preload + 5] = bytes((0x65, 0x8C, 0x8E, 0x98, 0xFF))

    for site in profile.area_object_spawn_sites:
        rom[site.offset - 6:site.offset + 8] = site.expected
    for ptr in profile.area_object_task_pointers:
        rom[ptr.offset:ptr.offset + 4] = profile.thumb_fn(ptr.native_function).to_bytes(4, "little")
    door_deco_fn = profile.fn("area_door_decoration")
    for off_str in profile.rom_hooks["area_door_decoration_sites"]:
        put_bl(int(str(off_str), 16), door_deco_fn)


def _write_hub_board_and_misc_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    rom_base = profile.linker.rom_base
    hub_cfg = patch_rom._hub_board_cfg(profile)
    anim_ptr = int(str(hub_cfg["anim_pointer_offset"]), 16)
    attr_ptr = int(str(hub_cfg["attr_pointer_offset"]), 16)
    native_variants = int(str(hub_cfg["native_variants_offset"]), 16)
    native_attrs = int(str(hub_cfg["native_attrs_offset"]), 16)
    native_script = int(str(hub_cfg["native_script_offset"]), 16)
    oam_offset = int(str(hub_cfg["oam_base_offset"]), 16) + int(hub_cfg["oam_first_entry"]) * 6
    frame = int(hub_cfg["frame"])
    for offset, data in {
        anim_ptr: (rom_base + native_variants).to_bytes(4, "little"),
        attr_ptr: (rom_base + native_attrs).to_bytes(4, "little"),
        native_variants + 24: (rom_base + native_script).to_bytes(4, "little"),
        native_script: patch_rom._hub_board_script(profile),
        native_attrs + frame * 12: patch_rom._hub_board_frame_attrs(profile),
        oam_offset: patch_rom.HUB_BOARD_OAM,
    }.items():
        rom[offset:offset + len(data)] = data

    _write_central_and_area_fixtures(rom, patch_rom, profile, put_bl)

    req_ability_fn = profile.fn("request_ability_transition")
    mini_off = profile.hook_int("mini_star_call_offset")
    mini_prefix = profile.hook_bytes("mini_star_prefix_hex")
    rom[mini_off - len(mini_prefix):mini_off] = mini_prefix
    put_bl(mini_off, req_ability_fn)

    minny_off = profile.hook_int("minny_swallow_call_offset")
    minny_prefix = profile.hook_bytes("minny_swallow_prefix_hex")
    rom[minny_off - len(minny_prefix):minny_off] = minny_prefix
    put_bl(minny_off, req_ability_fn)
    put_bl(profile.hook_int("treasure_paint_call_offset"), profile.fn("treasure_menu_select"))
    disp_off = profile.table_offset("obj_palette_dispatch_offset")
    rom[disp_off:disp_off + 4] = profile.thumb_fn("sprite_palette_cmd").to_bytes(4, "little")
    color_cfg = profile.rom_hooks["color_extension"]
    hud_off = int(str(color_cfg["hud_entry_offset"]), 16)
    hud_exp = bytes.fromhex(str(color_cfg["hud_entry_expected_hex"]))
    rom[hud_off:hud_off + len(hud_exp)] = hud_exp


def _write_statue_and_selector_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    for offset, expected, _, _ in patch_rom._file_selector_edits(profile):
        rom[offset:offset + len(expected)] = expected
    for offset, native, _ in patch_rom._title_badge_callbacks(profile):
        struct.pack_into("<I", rom, offset, native)
    for offset in patch_rom._file_selector_draw_offsets(profile):
        put_bl(offset, profile.fn("file_select_draw"))

    expected_boss_calls = profile.hook_int("expected_boss_already_owned_reward_callsites")
    boss_owned_fn = profile.fn("boss_already_owned_reward")
    for index in range(expected_boss_calls):
        put_bl(0x21000 + index * 4, boss_owned_fn)

    for _, target, offsets in patch_rom._world_statue_hook_groups(profile):
        for offset in offsets:
            put_bl(offset, target)
    spec = importlib.util.spec_from_file_location(
        "kirbyam_synthetic_statue_assets", PATCH_ROM_PATH.with_name("world_statue_assets.py"))
    assert spec is not None and spec.loader is not None
    statue_assets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(statue_assets)
    for offset, data in statue_assets.synthetic_statue_assets(profile=profile).items():
        rom[offset:offset + len(data)] = data
    palette_base = int(str(profile.rom_assets["palette_base_offset"]), 16)
    bank_f = palette_base + 42 * 32
    rom[bank_f:bank_f + 32] = struct.pack("<16H", *statue_assets.BANK_F)


def _write_goal_copy_and_sound_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    rom_base = profile.linker.rom_base
    goal_cfg = profile.rom_hooks["goal_game"]
    put_bl(
        int(str(goal_cfg["doorway_transition_call_offset"]), 16),
        profile.fn("goal_doorway_transition"),
    )
    goal_start_off = int(str(goal_cfg["start_callback_pointer_offset"]), 16)
    goal_landed_off = int(str(goal_cfg["landed_callback_pointer_offset"]), 16)
    rom[goal_start_off:goal_start_off + 4] = profile.thumb_fn("goal_start_callback").to_bytes(4, "little")
    rom[goal_landed_off:goal_landed_off + 4] = profile.thumb_fn("goal_landed_callback").to_bytes(4, "little")
    for target, _key, offsets in patch_rom._copy_room_native_calls(profile):
        for offset in offsets:
            put_bl(offset, target)
    grant_cfg = profile.rom_hooks["copy_room_native_grant"]
    grant_off = int(str(grant_cfg["grant_offset"]), 16)
    grant_exp = bytes.fromhex(str(grant_cfg["grant_expected_hex"]))
    cleanup_off = int(str(grant_cfg["cleanup_offset"]), 16)
    cleanup_exp = bytes.fromhex(str(grant_cfg["cleanup_expected_hex"]))
    rom[grant_off:grant_off + len(grant_exp)] = grant_exp
    rom[cleanup_off:cleanup_off + len(cleanup_exp)] = cleanup_exp

    start = profile.fn("m4a_song_num_start") - rom_base
    signature = bytes.fromhex(str(profile.rom_hooks["receipt_sound"]["start_signature_hex"]))
    rom[start:start + len(signature)] = signature
    song_table_offset = profile.table_offset("song_table")
    for song, player in patch_rom._receipt_sound_song_players(profile):
        offset = song_table_offset + song * 8 + 4
        rom[offset:offset + 4] = player.to_bytes(2, "little") * 2


def _write_vitality_and_battery_fixtures(
    rom: bytearray, patch_rom: Any, profile: Any, put_bl: Any
) -> None:
    rom_base = profile.linker.rom_base
    phone_cfg = profile.rom_hooks["phone_gate"]
    phone_off = int(str(phone_cfg["entry_offset"]), 16)
    phone_exp = bytes.fromhex(str(phone_cfg["expected_hex"]))
    rom[phone_off:phone_off + len(phone_exp)] = phone_exp

    for site in profile.battery_sites:
        rom[site.offset:site.offset + len(site.expected)] = site.expected

    popup_off = profile.hook_int("minor_chest_reward_popup_hook_offset")
    popup_exp = profile.hook_bytes("minor_chest_reward_popup_expected_hex")
    rom[popup_off:popup_off + len(popup_exp)] = popup_exp
    initializer = profile.hook_int("big_chest_initializer_pointer_offset")
    rom[initializer:initializer + 4] = profile.thumb_fn("chest_init_callback").to_bytes(4, "little")
    popup_start, _ = patch_rom._range_pair(profile, "chest_popup_function_range")
    put_bl(popup_start + 0x34, profile.fn("increment_room_counter"))
    commit_start, _ = patch_rom._range_pair(profile, "ability_commit_installer_range")
    commit_ptr = profile.thumb_fn("commit_ability_transition").to_bytes(4, "little")
    for rel in (0xE4, 0x2E4):
        offset = commit_start + rel
        rom[offset:offset + 4] = commit_ptr
    vitality_fn = profile.fn("get_vitality_count")
    put_bl(profile.hook_int("collection_menu_vitality_call_offset"), vitality_fn)
    init_hp_off = profile.hook_int("initial_health_call_offset")
    rom[init_hp_off:init_hp_off + 6] = patch_rom.thumb_bl_bytes(rom_base + init_hp_off, vitality_fn) + b"\x06\x30"
    health_hud_fn = profile.fn("draw_health_hud")
    for offset_str in profile.rom_hooks["health_hud_callsites"]:
        put_bl(int(str(offset_str), 16), health_hud_fn)

    bonus_table_off = profile.hook_int("bonus_spawn_table_offset")
    bonus_count = int(profile.rom_hooks["bonus_spawn_table_count"])
    bonus_start, _ = profile.bonus_code_range()
    synthetic_create_bonus = (rom_base + bonus_start + 0x2AF0) | 1
    rom[bonus_table_off:bonus_table_off + bonus_count * 4] = (
        synthetic_create_bonus.to_bytes(4, "little") * bonus_count
    )


def build_dummy_rom(profile: Any | None = None) -> bytearray:
    """Build enough synthetic retail structure to exercise every strict guard."""
    patch_rom = _load_patch_rom_module()
    active_profile = patch_rom.DEFAULT_PROFILE if profile is None else profile
    rom_base = active_profile.linker.rom_base
    rom_size = active_profile.provenance.expected_rom_size
    # Avoid pathological bsdiff behavior on a highly repetitive all-zero input.
    rom = bytearray(random.Random(0xA11CE).randbytes(rom_size))
    title_bytes = active_profile.provenance.rom_title.encode("ascii")[:12].ljust(12, b"\0")
    rom[0xA0:0xAC] = title_bytes
    rom[0xAC:0xB0] = active_profile.provenance.game_code.encode("ascii")
    rom[0xB0:0xB2] = active_profile.provenance.maker_code.encode("ascii")
    rom[0xBC] = active_profile.provenance.software_version

    # Fixed retail callsites validated for Thumb-BL shape only.
    placeholder_bl = bytes.fromhex("00 f0 00 f8")
    for hook_key in (
        "boss_collect_shard_call_offset",
        "big_chest_collect_call_offset",
        "vitality_chest_collect_call_offset",
        "spray_paint_chest_collect_call_offset",
        "sound_player_chest_collect_call_offset",
        "big_switch_unlock_call_offset",
        "minor_chest_collect_call_offset",
        "small_switch_effect_call_offset",  # Small-switch effect dispatch used by lever-item decoupling.
    ):
        offset = active_profile.hook_int(hook_key)
        rom[offset:offset + 4] = placeholder_bl

    def put_bl(offset: int, target: int) -> None:
        rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(rom_base + offset, target)

    # The Bomb Block chain hook validates the exact retail target.
    put_bl(
        active_profile.hook_int("bomb_attack_chain_call_offset"),
        active_profile.fn("bomb_block_chain"),
    )

    _write_retain_ability_fixtures(rom, patch_rom, active_profile)
    _write_engine_optimization_fixtures(rom, patch_rom, active_profile, put_bl)
    _write_statue_and_selector_fixtures(rom, patch_rom, active_profile, put_bl)

    put_bl(0x22000, active_profile.fn("request_ability_transition"))
    put_bl(0x22004, active_profile.fn("start_ability_transition"))

    start_game_fn = active_profile.fn("start_single_player_game")
    for offset in patch_rom._starting_color_call_offsets(active_profile):
        put_bl(offset, start_game_fn)

    miniboss_defeat_fn = active_profile.fn("miniboss_defeat")
    for offset in patch_rom._miniboss_defeat_callsites(active_profile):
        put_bl(offset, miniboss_defeat_fn)

    _write_goal_copy_and_sound_fixtures(rom, patch_rom, active_profile, put_bl)
    _write_reward_art_fixtures(rom, patch_rom, active_profile, put_bl)

    art = runpy.run_path(str(PATCH_ROM_PATH.with_name("collectible_art.py")))
    for offset, asset in {
        **art["native_abi_fixtures"](profile=active_profile),
        **art["synthetic_assets"](profile=active_profile),
        **art["synthetic_animation_assets"](profile=active_profile),
        **art["synthetic_access_assets"](profile=active_profile),
        **art["synthetic_statue_assets"](profile=active_profile),
    }.items():
        rom[offset:offset + len(asset)] = asset

    _write_vitality_and_battery_fixtures(rom, patch_rom, active_profile, put_bl)

    world_props_fn = active_profile.fn("world_props_entry")
    put_bl(active_profile.hook_int("door_to_hub_init_state_lookup_call_offset"), world_props_fn)
    put_bl(active_profile.hook_int("big_switch_init_state_lookup_call_offset"), world_props_fn)
    hub_cb_table = active_profile.table_offset("hub_unlock_callbacks")
    for index, cb_addr in enumerate(active_profile.hub_unlock_callbacks()):
        offset = hub_cb_table + index * 4
        rom[offset:offset + 4] = cb_addr.to_bytes(4, "little")

    _write_hub_board_and_misc_fixtures(rom, patch_rom, active_profile, put_bl)

    hub_fixture = runpy.run_path(str(ROOT / "worlds/kirbyam/test/native/hub_transition_fixture.py"))
    hub_fixture["populate_hub_transition_fixture"](rom, profile=active_profile)
    return rom


def main() -> None:
    patch_rom = _load_patch_rom_module()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "worlds" / "kirbyam" / "kirby_ap_payload" / "kirby.gba",
        help="destination path (defaults to the build tool's canonical ROM path)",
    )
    parser.add_argument(
        "--region",
        default="us",
        help="regional ROM profile under worlds/kirbyam/rom_profiles/ (default: us)",
    )
    args = parser.parse_args()
    profile = patch_rom.load_rom_profile(args.region)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(build_dummy_rom(profile))
    print(f"Wrote deterministic synthetic {profile.region.upper()} ROM ({ROM_SIZE:#x} bytes) to {args.output}")


if __name__ == "__main__":
    main()
