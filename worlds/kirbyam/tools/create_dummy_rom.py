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


def build_dummy_rom() -> bytearray:
    """Build enough synthetic retail structure to exercise every strict guard."""
    patch_rom = _load_patch_rom_module()
    # Avoid pathological bsdiff behavior on a highly repetitive all-zero input.
    rom = bytearray(random.Random(0xA11CE).randbytes(ROM_SIZE))

    # Fixed retail callsites validated for Thumb-BL shape only.
    placeholder_bl = bytes.fromhex("00 f0 00 f8")
    for offset in (
        0x001D952,
        0x0000B144,
        0x0000B0CC,
        0x0000B1D0,
        0x0000B264,
        0x00039EEE,
        0x0000AFEC,
        0x00119B98,  # Small-switch effect dispatch used by lever-item decoupling.
    ):
        rom[offset:offset + 4] = placeholder_bl

    def put_bl(offset: int, target: int) -> None:
        rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(ROM_BASE + offset, target)

    # The Bomb Block chain hook validates the exact retail target.
    put_bl(patch_rom.BOMB_ATTACK_CHAIN_CALL_OFFSET, patch_rom.ORIGINAL_BOMB_CHAIN_ADDR)

    # Retain Ability on Hit validates all 7 damage drop guards, 3 UFO recovery
    # prologues, and 3 missing hurt-body animation slots.
    for offset, expected_hex, _, _ in patch_rom.RETAIN_ABILITY_DAMAGE_SITES:
        expected = bytes.fromhex(expected_hex)
        rom[offset:offset + len(expected)] = expected
    for offset, expected_hex, _, _ in patch_rom.RETAIN_ABILITY_PROLOGUE_HOOKS:
        expected = bytes.fromhex(expected_hex)
        rom[offset:offset + len(expected)] = expected
    for offset, _ in patch_rom.RETAIN_ABILITY_HURT_ANIM_FIXES:
        rom[offset:offset + 4] = patch_rom.RETAIN_ABILITY_HURT_ANIM_ORIGINAL

    for offset, expected, _, _ in patch_rom.FILE_SELECTOR_EDITS:
        rom[offset:offset + len(expected)] = expected
    for offset, native, _ in patch_rom.TITLE_BADGE_CALLBACKS:
        struct.pack_into("<I", rom, offset, native)
    for offset in patch_rom.FILE_SELECTOR_DRAW_OFFSETS:
        put_bl(offset, patch_rom.FILE_SELECTOR_DRAW_ADDR)

    # patch_rom.py requires exactly eight direct calls to the retail
    # boss-already-owned reward function.
    for index in range(patch_rom.EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES):
        put_bl(0x21000 + index * 4, patch_rom.ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR)

    for _, target, offsets in patch_rom.WORLD_STATUE_HOOK_GROUPS:
        for offset in offsets:
            put_bl(offset, target)
    spec = importlib.util.spec_from_file_location(
        "kirbyam_synthetic_statue_assets", PATCH_ROM_PATH.with_name("world_statue_assets.py"))
    assert spec is not None and spec.loader is not None
    statue_assets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(statue_assets)
    for offset, data in statue_assets.synthetic_statue_assets().items():
        rom[offset:offset + len(data)] = data
    bank_f = statue_assets.PALETTE_BASE + 42 * 32
    rom[bank_f:bank_f + 32] = struct.pack("<16H", *statue_assets.BANK_F)

    # Ordinary enemy / ability-star request path.
    put_bl(0x22000, patch_rom.ORIGINAL_ABILITY_TRANSITION_FN_ADDR)
    # Direct statue / scripted transitioningAbility path.
    put_bl(0x22004, patch_rom.ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR)

    # The starting-color fix validates two retail single-player calls.
    for offset in patch_rom.STARTING_COLOR_START_GAME_CALL_OFFSETS:
        put_bl(offset, patch_rom.ORIGINAL_START_GAME_FN_ADDR)

    put_bl(0x55DF0, 0x080562D0)
    rom[0xC5F0:0xC5F4] = (0x0800DCAD).to_bytes(4, "little")
    rom[0xD2DC:0xD2E0] = (0x0800D2E1).to_bytes(4, "little")
    for target, _key, offsets in patch_rom.COPY_ROOM_NATIVE_CALLS:
        for offset in offsets:
            put_bl(offset, target)
    rom[0x12630A:0x12631C] = bytes.fromhex("0f 2d 46 d1 02 20 12 21 00 22 dc f6 b8 fa 01 21 01 60")
    rom[0x12639C:0x1263A8] = bytes.fromhex("03 48 00 68 2c f0 4c fc 13 f7 64 f9")

    # Match the validated native receipt-audio ABI without including any
    # retail audio or playable tracks. The production guard remains strict.
    start = patch_rom.NATIVE_RECEIPT_START_OFFSET
    signature = patch_rom.NATIVE_RECEIPT_START_SIGNATURE
    rom[start:start + len(signature)] = signature
    for song, player in patch_rom.NATIVE_RECEIPT_SONG_PLAYERS:
        offset = patch_rom.NATIVE_RECEIPT_SONG_TABLE_OFFSET + song * 8 + 4
        rom[offset:offset + 4] = player.to_bytes(2, "little") * 2

    # Minimal validated chest art ABI; no original tiles or images are needed.
    put_bl(patch_rom.CHEST_REWARD_ART_CALLSITE, patch_rom.CHEST_REWARD_ART_NATIVE_FUNCTION)
    put_bl(patch_rom.BIG_SWITCH_REWARD_ART_CALLSITE, patch_rom.BIG_SWITCH_REWARD_ART_NATIVE_FUNCTION)
    put_bl(patch_rom.ROOM_VISIT_REWARD_ART_CALLSITE, patch_rom.ROOM_VISIT_REWARD_ART_NATIVE_FUNCTION)
    for _, target, offsets in patch_rom.BOSS_SHARD_ART_HOOK_GROUPS:
        for offset in offsets:
            put_bl(offset, target)
    offset = patch_rom.BOSS_SHARD_NATIVE_SCRIPT_OFFSET
    script = patch_rom.BOSS_SHARD_NATIVE_SCRIPT
    rom[offset:offset + len(script)] = script
    offset = patch_rom.CHEST_REWARD_ART_NATIVE_SCRIPT
    script = patch_rom.CHEST_REWARD_ART_NATIVE_SCRIPT_DATA
    rom[offset:offset + len(script)] = script
    for offset, script in patch_rom.CHEST_REWARD_ART_CONSUMABLE_SCRIPTS:
        rom[offset:offset + len(script)] = script
    offset = patch_rom.CHEST_REWARD_ART_NATIVE_PALETTE
    rom[offset:offset + 32] = b"".join(color.to_bytes(2, "little")
                                      for color in patch_rom.CHEST_REWARD_ART_NATIVE_PALETTE_DATA)

    # Deterministic non-retail tiles; exact script/OAM shape exercises the real builder.
    art = runpy.run_path(str(PATCH_ROM_PATH.with_name("collectible_art.py")))
    for offset, asset in {**art["native_abi_fixtures"](), **art["synthetic_assets"](),
                          **art["synthetic_animation_assets"](), **art["synthetic_access_assets"](),
                          **art["synthetic_statue_assets"]()}.items():
        rom[offset:offset + len(asset)] = asset

    # The common R-call entry is validated before installing the Phone wrapper.
    rom[0x56C2C:0x56C34] = bytes.fromhex("f0 b5 47 46 80 b4 81 b0")

    # All battery writer/HUD guards need verified instruction fixtures too.
    # Share the closed site inventory; the patcher still validates every byte.
    for offset, original in patch_rom.BATTERY_SITES.values():
        rom[offset:offset + 4] = bytes.fromhex(original)

    # Current main's delayed chest, lever, ability and health hooks.
    rom[0xB9A4:0xB9A8] = bytes.fromhex("D4 6C 20 1C")
    initializer = 0x351648 + 0x81 * 0x18 + 0x10
    rom[initializer:initializer + 4] = (0x0800BD4D).to_bytes(4, "little")
    put_bl(0xB9B0, 0x080029F4)
    for offset in (0x5C200, 0x5C400):
        rom[offset:offset + 4] = (0x0805C619).to_bytes(4, "little")
    put_bl(0x14380A, 0x08019F0C)
    rom[0x3EB0E:0x3EB14] = patch_rom.thumb_bl_bytes(0x0803EB0E, 0x08019F0C) + b"\x06\x30"
    for offset in (0x339B2, 0x33BF2, 0x35A62):
        put_bl(offset, 0x0803518C)
    # Hub switch initialization and dispatcher contract from current main.
    put_bl(0x2AD24, 0x08002888)
    put_bl(0x1193C4, 0x08002888)
    for index in range(15):
        offset = 0x34BDBC + index * 4
        rom[offset:offset + 4] = (0x08126405 + index * 12).to_bytes(4, "little")

    # Synthetic native sprite metadata, no retail graphics/palette bytes.
    for offset, data in {
        patch_rom.HUB_BOARD_ANIM_POINTER: (0x0841E494).to_bytes(4, "little"),
        patch_rom.HUB_BOARD_ATTR_POINTER: (0x0846A744).to_bytes(4, "little"),
        patch_rom.HUB_BOARD_NATIVE_VARIANTS + 24: (0x0841E348).to_bytes(4, "little"),
        patch_rom.HUB_BOARD_NATIVE_SCRIPT: patch_rom.HUB_BOARD_SCRIPT,
        patch_rom.HUB_BOARD_NATIVE_ATTRS + 32 * 12: patch_rom.HUB_BOARD_FRAME_ATTRS,
        patch_rom.HUB_BOARD_OAM_OFFSET: patch_rom.HUB_BOARD_OAM,
    }.items():
        rom[offset:offset + len(data)] = data

    # Synthetic Central Circle object-list metadata, not retail assets.
    templates = patch_rom.CENTRAL_NATIVE_TEMPLATES
    preload = patch_rom.CENTRAL_NATIVE_PRELOAD
    struct.pack_into("<II", rom, patch_rom.CENTRAL_OBJECT_LIST_INFO,
                     ROM_BASE + templates, ROM_BASE + preload)
    for index in range(patch_rom.CENTRAL_NATIVE_TEMPLATE_COUNT):
        start = templates + index * patch_rom.CENTRAL_TEMPLATE_SIZE
        rom[start:start + patch_rom.CENTRAL_TEMPLATE_SIZE] = bytes((
            1, patch_rom.CENTRAL_TEMPLATE_SIZE, 0, index,
        )) + bytes(patch_rom.CENTRAL_TEMPLATE_SIZE - 4)
    terminator = templates + patch_rom.CENTRAL_NATIVE_TEMPLATE_COUNT * patch_rom.CENTRAL_TEMPLATE_SIZE
    rom[terminator:preload] = bytes(preload - terminator)
    rom[preload:preload + 5] = bytes((0x65, 0x8C, 0x8E, 0x98, 0xFF))

    # Native Mini-star source load, flag, and request ABI.
    rom[0x9C690:0x9C69C] = bytes.fromhex("2c 1c 84 34 20 78 80 21 01 43 30 1c")
    put_bl(0x9C69C, patch_rom.ORIGINAL_ABILITY_TRANSITION_FN_ADDR)

    # Minny enemy ABI and native treasure-menu paint selection.
    rom[0x9C6A2:0x9C6AA] = bytes.fromhex("2c 1c 84 34 21 78 30 1c")
    put_bl(0x9C6AA, patch_rom.ORIGINAL_ABILITY_TRANSITION_FN_ADDR)
    put_bl(0x14406C, 0x081447E0)
    rom[0xD60820:0xD60824] = (0x08155401).to_bytes(4, "little")
    rom[0x3D21C:0x3D224] = bytes.fromhex("70 b5 04 1c 0d 1c 16 1c")

    # Mirror decoration and Warp Star lifecycle hooks require the original
    # native instruction/register contracts, just like the retail patch input.
    for offset, (_, expected) in patch_rom.AREA_OBJECT_SPAWN_SITES.items():
        rom[offset - 6:offset + 8] = expected
    for offset, (native, _) in patch_rom.AREA_OBJECT_TASK_POINTERS.items():
        rom[offset:offset + 4] = native.to_bytes(4, "little")
    for offset in patch_rom.AREA_DOOR_DECORATION_SITES:
        put_bl(offset, 0x0802B2F4)

    # Exact checked native hub excerpts are shared with the regression fixtures.
    hub_fixture = runpy.run_path(str(ROOT / "worlds/kirbyam/test/native/hub_transition_fixture.py"))
    hub_fixture["populate_hub_transition_fixture"](rom)
    return rom


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "worlds" / "kirbyam" / "kirby_ap_payload" / "kirby.gba",
        help="destination path (defaults to the build tool's canonical ROM path)",
    )
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(build_dummy_rom())
    print(f"Wrote deterministic synthetic ROM ({ROM_SIZE:#x} bytes) to {args.output}")


if __name__ == "__main__":
    main()
