"""Validated format-2 native Vitality hook patch plan.

The whole plan is validated before returning any writes. All native callsite
offsets and bounds are sourced from :class:`RomProfile` (defaulting to USA).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from .thumb_branch import thumb_bl_bytes


def _load_default_profile() -> Any:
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
INITIAL_CAPACITY_CALL = DEFAULT_PROFILE.hook_int("initial_health_call_offset")
INITIAL_CAPACITY_ADD = DEFAULT_PROFILE.hook_int("initial_health_add_offset")
COLLECTION_MENU_CALL = DEFAULT_PROFILE.hook_int("collection_menu_vitality_call_offset")
NATIVE_VITALITY_GETTER = DEFAULT_PROFILE.fn("get_vitality_count")
ROM_BASE = DEFAULT_PROFILE.linker.rom_base
PAYLOAD_START = DEFAULT_PROFILE.linker.rom_base + DEFAULT_PROFILE.linker.payload_legacy_offset
HEALTH_CONFIG_START = DEFAULT_PROFILE.linker.health_config_addr


def build_vitality_hook_writes(
    rom: bytes | bytearray,
    *,
    capacity_target: int,
    menu_target: int,
    profile: Any = DEFAULT_PROFILE,
) -> tuple[tuple[int, bytes], ...]:
    """Accept verified retail callsites only; already-patched input is rejected."""
    rom_base = profile.linker.rom_base
    init_call = profile.hook_int("initial_health_call_offset")
    init_add = profile.hook_int("initial_health_add_offset")
    menu_call = profile.hook_int("collection_menu_vitality_call_offset")
    native_getter = profile.fn("get_vitality_count")
    payload_start = rom_base + profile.linker.payload_legacy_offset
    health_config_start = profile.linker.health_config_addr

    for offset in (init_call, menu_call):
        expected = thumb_bl_bytes(rom_base + offset, native_getter)
        if rom[offset:offset + 4] != expected:
            raise ValueError(f"unexpected Vitality getter callsite at {offset:#x}")
    if rom[init_add:init_add + 2] != b"\x06\x30":
        raise ValueError("unexpected native +6 health instruction")
    targets = (capacity_target, menu_target)
    if any(
        type(target) is not int or target & 1 or not payload_start <= target < health_config_start
        for target in targets
    ):
        raise ValueError("Vitality target must be aligned code inside the payload")
    if capacity_target == menu_target:
        raise ValueError("health and menu targets must be distinct")
    return (
        (init_call, thumb_bl_bytes(rom_base + init_call, capacity_target)),
        (init_add, b"\xc0\x46"),  # mov r8,r8 (Thumb-1 NOP), preserves flags
        (menu_call, thumb_bl_bytes(rom_base + menu_call, menu_target)),
    )
