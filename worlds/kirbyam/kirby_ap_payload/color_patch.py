"""Validated append-only curated-color extension and native palette hooks.

All native ROM offsets and byte contracts are loaded from a regional
:class:`RomProfile` (defaulting to USA ``B8KE``) so non-USA builds can supply
their own OBJ palette dispatch and HUD palette-loader addresses without
modifying hook logic.
"""

from __future__ import annotations

import importlib.util
import struct
import sys
from pathlib import Path
from typing import Any


def _load_default_profile() -> Any:
    """Load the default USA ROM profile whether imported as package or script."""
    try:
        from ..rom_profile import DEFAULT_ROM_PROFILE
        return DEFAULT_ROM_PROFILE
    except ImportError:
        cached = sys.modules.get("kirbyam_rom_profile")
        if cached is not None:
            return cached.DEFAULT_ROM_PROFILE
        spec = importlib.util.spec_from_file_location(
            "kirbyam_rom_profile", Path(__file__).resolve().parents[1] / "rom_profile.py"
        )
        if spec is None or spec.loader is None:
            raise ImportError("unable to load rom_profile.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod.DEFAULT_ROM_PROFILE


DEFAULT_PROFILE = _load_default_profile()

# Backward-compatible USA module constants derived from the default profile.
COLOR_EXTENSION_OFFSET = DEFAULT_PROFILE.linker.extension_offset
COLOR_EXTENSION_ADDRESS = DEFAULT_PROFILE.linker.extension_addr
COLOR_EXTENSION_LIMIT = DEFAULT_PROFILE.linker.extension_limit
OBJ_DISPATCH_OFFSET = DEFAULT_PROFILE.table_offset("obj_palette_dispatch_offset")
HUD_ENTRY_OFFSET = int(
    str(DEFAULT_PROFILE.rom_hooks["color_extension"]["hud_entry_offset"]), 16
)


def build_color_extension_writes(
    rom: bytes | bytearray,
    extension: bytes,
    sprite_target: int,
    hud_target: int,
    *,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate every input before the caller mutates the ROM; reject repatching.

    Installs:
    1. The 64 KiB ``.apcolors`` ROM extension at ``profile.linker.extension_offset``.
    2. The sprite OBJ palette-command dispatch pointer redirect.
    3. An 8-byte Thumb tail-jump at the native BG/HUD palette loader prologue.
    """
    ext_offset = profile.linker.extension_offset
    ext_addr = profile.linker.extension_addr
    ext_limit = profile.linker.extension_limit
    obj_dispatch_offset = profile.table_offset("obj_palette_dispatch_offset")
    expected_sprite_cmd = struct.pack("<I", profile.thumb_fn("sprite_palette_cmd"))
    color_cfg = profile.rom_hooks["color_extension"]
    hud_entry_offset = int(str(color_cfg["hud_entry_offset"]), 16)
    hud_expected = bytes.fromhex(str(color_cfg["hud_entry_expected_hex"]))

    if len(rom) != ext_offset:
        raise ValueError("Color extension requires the original 16 MiB ROM size")
    if not extension or len(extension) > ext_limit:
        raise ValueError(f"Color extension must occupy 1..{ext_limit} bytes")
    if extension[:8] != b"APCOL04\0":
        raise ValueError("Color extension catalog marker mismatch")
    for target in (sprite_target, hud_target):
        if target & 1 or not ext_addr + 8 <= target < ext_addr + len(extension):
            raise ValueError("Color hook target must be aligned inside the appended extension")
    if rom[obj_dispatch_offset:obj_dispatch_offset + 4] != expected_sprite_cmd:
        raise ValueError("Unexpected native OBJ palette dispatch")
    if rom[hud_entry_offset:hud_entry_offset + len(hud_expected)] != hud_expected:
        raise ValueError("Unexpected native HUD palette entry")
    return {
        ext_offset: extension,
        obj_dispatch_offset: struct.pack("<I", sprite_target | 1),
        # Thumb tail jump, aligned literal; r0-r2 and caller LR remain intact.
        hud_entry_offset: bytes.fromhex("004b1847") + struct.pack("<I", hud_target | 1),
    }
