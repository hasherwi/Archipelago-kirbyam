"""Extract and validate palette-safe world statue art from a clean base ROM.

Every native ROM offset, tile index, and SHA-256 fingerprint is read from a
regional :class:`RomProfile` (defaulting to USA ``B8KE``), while preserving the
existing module-level USA constants for tests and callers.
"""

from __future__ import annotations

import hashlib
import importlib.util
import struct
import sys
from pathlib import Path
from typing import Any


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

# Sprite order follows native animation 0x384/variants 11 through 29, not
# Archipelago item-ID or native ability-ID order.
ART_SIZE = 128
BANK_F = (
    0x5EA0, 0x7E80, 0x00D2, 0x01B8, 0x02FE, 0x08BF, 0x025F, 0x0000,
    0x6E9F, 0x7D40, 0x7FA0, 0x1C96, 0x393B, 0x1262, 0x7FFF, 0x03FF,
)
STATUE_ABILITY_IDS = (7, 3, 13, 1, 8, 20, 9, 16, 4, 2, 15, 25, 22, 10, 17, 18, 6, 19, 5)
STATUE_PALETTE_INDEXES = (429,) * 8 + (430,) * 7 + (431,) * 3 + (42,)


def statue_source_hashes(profile: Any = DEFAULT_PROFILE) -> dict[tuple[int, int], str]:
    """Return retail SHA-256 source fingerprints for the given regional profile."""
    palette_base = profile.asset_int("palette_base_offset")
    statue_base = profile.asset_int("statue_tiles_offset")
    hashes = profile.rom_assets["retail_hashes"]
    return {
        (statue_base, 19 * ART_SIZE): str(hashes["statue_tiles"]),
        (palette_base + 429 * 32, 96): str(hashes["statue_palettes"]),
    }


def statue_metadata(profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Return expected native ability-statue metadata contracts for *profile*."""
    sa = profile.rom_assets["statue_art"]
    anim_off = int(str(sa["anim_table_offset"]), 16)
    ability_off = int(str(sa["ability_table_offset"]), 16)
    script_off = int(str(sa["script_table_offset"]), 16)
    tile_base = int(sa["script_tile_base"])
    attrs_off = int(str(sa["attrs_table_offset"]), 16)
    oam_off = int(str(sa["oam_table_offset"]), 16)
    return {
        # Object table groups 0x92, 0x93, 0x94 and 0x95; Parasol's type 0x94
        # is ordered ahead of type 0x95 in the native ID array, but not in art.
        anim_off: b"".join(
            struct.pack("<HBB", 0x384, n, 0) for n in (*range(11, 26), 29, 26, 27, 28)
        ),
        ability_off: bytes((*STATUE_ABILITY_IDS[:15], 5, *STATUE_ABILITY_IDS[15:18])),
        script_off: b"".join(
            struct.pack("<9i", -2, palette, 16, -1, tile_base + frame * 4, 4, 1, frame + 11, -4)
            for frame, palette in enumerate(STATUE_PALETTE_INDEXES)
        ),
        attrs_off: b"".join(
            struct.pack("<4H2h", 44 + frame, 1, 16, 16, 8, 8) for frame in range(19)
        ),
        oam_off: struct.pack("<3H", 0, 0x4000, 0) * 19,
    }


# Backward-compatible USA module constants derived from the default profile.
OFFSET = (
    DEFAULT_PROFILE.linker.extension_slots["world_statue_art_table"]
    - DEFAULT_PROFILE.linker.rom_base
)
PALETTE_BASE = DEFAULT_PROFILE.asset_int("palette_base_offset")
STATUE_ART_BASE = DEFAULT_PROFILE.asset_int("statue_tiles_offset")
STATUE_SOURCE_HASHES = statue_source_hashes(DEFAULT_PROFILE)
STATUE_METADATA = statue_metadata(DEFAULT_PROFILE)


def _palette(
    rom: bytes | bytearray, index: int, *, palette_base: int = PALETTE_BASE
) -> tuple[int, ...]:
    return struct.unpack_from("<16H", rom, palette_base + index * 32)


def _rgb(value: int) -> tuple[int, ...]:
    return tuple(value >> shift & 31 for shift in (0, 5, 10))


def _remap(source: tuple[int, ...]) -> tuple[int, ...]:
    f = tuple(map(_rgb, BANK_F))

    def nearest(color: int) -> int:
        rgb = _rgb(color)
        return min(
            range(1, 16),
            key=lambda slot: sum(
                weight * (a - b) ** 2 for weight, a, b in zip((3, 4, 2), rgb, f[slot])
            ),
        )

    return (0, *(nearest(color) for color in source[1:]))


def _to_tiles(image: list[int]) -> bytes:
    return bytes(
        image[16 * y + x] | image[16 * y + x + 1] << 4
        for ty in (0, 8)
        for tx in (0, 8)
        for y in range(ty, ty + 8)
        for x in range(tx, tx + 8, 2)
    )


def synthetic_statue_assets(*, profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Deterministic non-retail fixture bytes for CI smoke testing."""
    scratch = {
        offset: hashlib.shake_256(f"KirbyAM synthetic statue sprite {offset:x}".encode()).digest(
            size
        )
        for offset, size in statue_source_hashes(profile)
    }
    return {**scratch, **statue_metadata(profile)}


def _validate_statue_sources(rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE) -> None:
    palette_base = profile.asset_int("palette_base_offset")
    for offset, expected in statue_metadata(profile).items():
        if rom[offset:offset + len(expected)] != expected:
            raise ValueError(f"Unexpected native ability-statue animation/OAM at {offset:#x}")
    if not all(
        rom[offset:offset + len(expected)] == expected
        for offset, expected in synthetic_statue_assets(profile=profile).items()
    ):
        for (offset, size), expected_hash in statue_source_hashes(profile).items():
            if hashlib.sha256(rom[offset:offset + size]).hexdigest() != expected_hash:
                raise ValueError(f"Unexpected native ability-statue tiles or palette at {offset:#x}")
    if _palette(rom, 42, palette_base=palette_base)[1:] != BANK_F[1:]:
        raise ValueError("Unexpected native Parasol statue palette")


def _statue_art(rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE) -> tuple[bytes, ...]:
    palette_base = profile.asset_int("palette_base_offset")
    statue_base = profile.asset_int("statue_tiles_offset")
    output = []
    for index, palette in enumerate(STATUE_PALETTE_INDEXES):
        start = statue_base + index * ART_SIZE
        tiles = rom[start:start + ART_SIZE]
        if palette == 42:
            # Parasol already uses stock palette F.
            output.append(bytes(tiles))
        else:
            colors = _remap(_palette(rom, palette, palette_base=palette_base))
            output.append(bytes(colors[n & 15] | colors[n >> 4] << 4 for n in tiles))
    return tuple(output)


def build_statue_art_table(
    rom: bytes | bytearray,
    extension: bytes,
    *,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Populate only the statue frame table, keeping the retail art untouched."""
    ext_offset = profile.linker.extension_offset
    table_offset = (
        profile.linker.extension_slots["world_statue_art_table"] - profile.linker.rom_base
    )
    start = table_offset - ext_offset
    end = start + len(STATUE_ABILITY_IDS) * ART_SIZE
    if len(rom) != ext_offset or len(extension) < end or any(extension[start:end]):
        raise ValueError("Missing empty world statue art table reservation")
    _validate_statue_sources(rom, profile=profile)
    return {table_offset: b"".join(_statue_art(rom, profile=profile))}
