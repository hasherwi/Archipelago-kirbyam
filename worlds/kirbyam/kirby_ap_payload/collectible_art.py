"""Build palette-safe 16x16 OBJ tiles and animated shard frames from a clean ROM.

Every native ROM offset, script tile index, OAM/attribute table offset, and
retail SHA-256 fingerprint is loaded from a regional :class:`RomProfile`
(defaulting to USA ``B8KE``), while preserving all module-level USA constants
for existing callers and tests.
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

# Fixed AP extension format constants (region-independent).
MARKER = b"APART05\0"
ART_SIZE = 128
FIRST_ART = 9
LAST_ART = 66
TABLE_SIZE = len(MARKER) + (LAST_ART - FIRST_ART + 1) * ART_SIZE

AREA_KEY_ART_MARKER = b"APKEY01\0"
AREA_KEY_ART_COUNT = 10
AREA_KEY_ART_MASK = (1 << AREA_KEY_ART_COUNT) - 1

SHARD_ANIM_MARKER = b"APSHD01\0"
SHARD_ANIM_TICKS = 40
SHARD_ANIM_FRAME_SIZE = 512
SHARD_ANIM_SIZE = len(SHARD_ANIM_MARKER) + SHARD_ANIM_TICKS * SHARD_ANIM_FRAME_SIZE

BANK_F = (
    0x5EA0, 0x7E80, 0x00D2, 0x01B8, 0x02FE, 0x08BF, 0x025F, 0x0000,
    0x6E9F, 0x7D40, 0x7FA0, 0x1C96, 0x393B, 0x1262, 0x7FFF, 0x03FF,
)
SHARD_PIECES = ((0, 0, 16, 16, 0), (0, 16, 16, 8, 4), (16, 0, 8, 16, 6), (16, 16, 8, 8, 8))
ALL_MEDIA_PALS = (205, 206, 207, 208, 209, 210, 211, 212, 213, 214, 215, 216, 217, 218)
NINE_AREA_PALS = (206, 207, 208, 209, 211, 212, 213, 214, 215)
TEN_SHEET_PALS = (205, 206, 207, 208, 209, 211, 212, 213, 214, 215)
AURA_DELAYS = (2, *(1,) * 10, 4, *(1,) * 7)
OAM_SIZES = (
    ((8, 8), (16, 16), (32, 32), (64, 64)),
    ((16, 8), (32, 8), (32, 16), (64, 32)),
    ((8, 16), (8, 32), (16, 32), (32, 64)),
)
# Sprite order follows native animation 0x384/variants 11 through 29, not
# Archipelago item-ID or native ability-ID order.
STATUE_ABILITY_IDS = (7, 3, 13, 1, 8, 20, 9, 16, 4, 2, 15, 25, 22, 10, 17, 18, 6, 19, 5)
STATUE_PALETTE_INDEXES = (429,) * 8 + (430,) * 7 + (431,) * 3 + (42,)


def _off(mapping: dict[str, Any], key: str) -> int:
    return int(str(mapping[key]), 16)


def shard_anim_rows(profile: Any = DEFAULT_PROFILE) -> tuple[tuple[int, int, int], ...]:
    """Return ``(tile, count, delay)`` rows for the Mirror Shard animation script."""
    return tuple(
        (int(row[0]), int(row[1]), int(row[2]))
        for row in profile.rom_assets["boss_shard_script"]["rows"]
    )


def shard_anim_script(profile: Any = DEFAULT_PROFILE) -> bytes:
    """Pack the native animation bytecode table for the spinning Mirror Shard sprite."""
    rows = shard_anim_rows(profile)
    return struct.pack(
        "<49i",
        -2,
        220,
        16,
        *(
            word
            for frame, (tile, count, delay) in enumerate(rows)
            for word in (-1, tile, count, delay, frame)
        ),
        -4,
    )


def aura_script(profile: Any = DEFAULT_PROFILE) -> bytes:
    """Pack the native animation bytecode table for the shard's backing aura sprite."""
    aura_tile = int(profile.rom_assets["collectible_scripts"]["aura_tile_index"])
    return struct.pack(
        "<45i",
        -2,
        175,
        16,
        -1,
        aura_tile,
        256,
        *(word for frame, delay in enumerate(AURA_DELAYS) for word in (delay, frame)),
        -4,
    )


def retail_region_hashes(profile: Any = DEFAULT_PROFILE) -> dict[tuple[int, int], str]:
    """Return expected ``(offset, size) -> sha256`` hashes for retail collectible art regions."""
    media_base = profile.asset_int("media_tiles_offset")
    shard_base = profile.asset_int("shard_tiles_offset")
    palette_base = profile.asset_int("palette_base_offset")
    hashes = profile.rom_assets["retail_hashes"]
    return {
        (media_base, 3 * ART_SIZE): str(hashes["media_tiles"]),
        (shard_base, 9 * 32): str(hashes["shard_frame0_tiles"]),
        (palette_base + 205 * 32, 16 * 32): str(hashes["media_palettes"]),
    }


def anim_retail_hashes(profile: Any = DEFAULT_PROFILE) -> dict[tuple[int, int], str]:
    """Return expected ``(offset, size) -> sha256`` hashes for retail aura/shard animation tables."""
    cs = profile.rom_assets["collectible_scripts"]
    hashes = profile.rom_assets["retail_hashes"]
    return {
        (profile.asset_int("aura_tiles_offset"), 8192): str(hashes["aura_tiles"]),
        (profile.asset_int("shard_tiles_offset"), 2208): str(hashes["shard_anim_tiles"]),
        (_off(cs, "aura_attrs_offset"), 228): str(hashes["aura_attrs"]),
        (_off(cs, "aura_oam_offset"), 714): str(hashes["aura_oam"]),
        (_off(cs, "shard_anim_attrs_offset"), 108): str(hashes["shard_anim_attrs"]),
        (_off(cs, "shard_anim_oam_offset"), 192): str(hashes["shard_anim_oam"]),
    }


def access_art_hashes(profile: Any = DEFAULT_PROFILE) -> dict[tuple[int, int], str]:
    """Return expected ``(offset, size) -> sha256`` hashes for retail Phone/Switch/Lever sprites."""
    palette_base = profile.asset_int("palette_base_offset")
    hashes = profile.rom_assets["retail_hashes"]
    return {
        (profile.asset_int("phone_tiles_offset"), 64): str(hashes["phone_tiles"]),
        (profile.asset_int("phone_pink_palette_offset"), 32): str(hashes["phone_pink_palette"]),
        (profile.asset_int("switch_tiles_offset"), 768): str(hashes["switch_tiles"]),
        (palette_base + 235 * 32, 32): str(hashes["switch_palette"]),
        (profile.asset_int("lever_tiles_offset"), 512): str(hashes["lever_tiles"]),
        (palette_base + 159 * 32, 32): str(hashes["lever_palette"]),
    }


def access_art_metadata(profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Return expected ROM bytes for retail Hub Switch and Lever OAM/script metadata."""
    cs = profile.rom_assets["collectible_scripts"]
    return {
        _off(cs, "switch_script_offset"): struct.pack(
            "<9i", -2, 235, 16, -1, int(cs["switch_tile_index"]), 24, 1, 0, -4
        ),
        _off(cs, "switch_attrs_offset"): struct.pack("<4H2h", 0, 2, 48, 32, 24, 30),
        _off(cs, "switch_oam_offset"): struct.pack("<6H", 0, 0x8000, 0, 0x8000, 0x8020, 16),
        _off(cs, "lever_script_offset"): struct.pack(
            "<9i", -2, 159, 16, -1, int(cs["lever_tile_index"]), 16, 1, 7, -4
        ),
        _off(cs, "lever_attrs_offset"): struct.pack("<4H2h", 7, 1, 32, 32, 8, 15),
        _off(cs, "lever_oam_offset"): struct.pack("<3H", 0, 0x8000, 0),
    }


def statue_source_hashes(profile: Any = DEFAULT_PROFILE) -> dict[tuple[int, int], str]:
    """Return expected ``(offset, size) -> sha256`` hashes for retail copy-statue tiles and palettes."""
    palette_base = profile.asset_int("palette_base_offset")
    statue_base = profile.asset_int("statue_tiles_offset")
    hashes = profile.rom_assets["retail_hashes"]
    return {
        (statue_base, 19 * ART_SIZE): str(hashes["statue_tiles"]),
        (palette_base + 429 * 32, 96): str(hashes["statue_palettes"]),
    }


def statue_metadata(profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Return expected ROM animation, ability, and script tables for retail copy statues."""
    sa = profile.rom_assets["statue_art"]
    tile_base = int(sa["script_tile_base"])
    return {
        # Object table groups 0x92, 0x93, 0x94 and 0x95; Parasol's type 0x94
        # is ordered ahead of type 0x95 in the native ID array, but not in art.
        _off(sa, "anim_table_offset"): b"".join(
            struct.pack("<HBB", 0x384, n, 0) for n in (*range(11, 26), 29, 26, 27, 28)
        ),
        _off(sa, "ability_table_offset"): bytes(
            (*STATUE_ABILITY_IDS[:15], 5, *STATUE_ABILITY_IDS[15:18])
        ),
        _off(sa, "script_table_offset"): b"".join(
            struct.pack("<9i", -2, palette, 16, -1, tile_base + frame * 4, 4, 1, frame + 11, -4)
            for frame, palette in enumerate(STATUE_PALETTE_INDEXES)
        ),
        _off(sa, "attrs_table_offset"): b"".join(
            struct.pack("<4H2h", 44 + frame, 1, 16, 16, 8, 8) for frame in range(19)
        ),
        _off(sa, "oam_table_offset"): struct.pack("<3H", 0, 0x4000, 0) * 19,
    }


# Backward-compatible USA module constants derived from the default profile.
OFFSET = (
    DEFAULT_PROFILE.linker.extension_slots["collectible_art_table"]
    - DEFAULT_PROFILE.linker.rom_base
)
AREA_KEY_ART_OFFSET = (
    DEFAULT_PROFILE.linker.extension_slots["area_key_art_table"]
    - DEFAULT_PROFILE.linker.rom_base
)
SHARD_ANIM_OFFSET = (
    DEFAULT_PROFILE.linker.extension_slots["shard_anim_table"]
    - DEFAULT_PROFILE.linker.rom_base
)
PALETTE_BASE = DEFAULT_PROFILE.asset_int("palette_base_offset")
MEDIA_BASE = DEFAULT_PROFILE.asset_int("media_tiles_offset")
SHARD_BASE = DEFAULT_PROFILE.asset_int("shard_tiles_offset")
AURA_BASE = DEFAULT_PROFILE.asset_int("aura_tiles_offset")
PHONE_TILES = DEFAULT_PROFILE.asset_int("phone_tiles_offset")
PHONE_PINK_PALETTE = DEFAULT_PROFILE.asset_int("phone_pink_palette_offset")
SWITCH_TILES = DEFAULT_PROFILE.asset_int("switch_tiles_offset")
SWITCH_PALETTE = PALETTE_BASE + 235 * 32
LEVER_TILES = DEFAULT_PROFILE.asset_int("lever_tiles_offset")
LEVER_PALETTE = PALETTE_BASE + 159 * 32
STATUE_ART_BASE = DEFAULT_PROFILE.asset_int("statue_tiles_offset")

RETAIL_REGION_HASHES = retail_region_hashes(DEFAULT_PROFILE)
SHARD_ANIM_ROWS = shard_anim_rows(DEFAULT_PROFILE)
SHARD_ANIM_SCRIPT = shard_anim_script(DEFAULT_PROFILE)
AURA_SCRIPT = aura_script(DEFAULT_PROFILE)
ANIM_RETAIL_HASHES = anim_retail_hashes(DEFAULT_PROFILE)
ACCESS_ART_HASHES = access_art_hashes(DEFAULT_PROFILE)
ACCESS_ART_METADATA = access_art_metadata(DEFAULT_PROFILE)
STATUE_SOURCE_HASHES = statue_source_hashes(DEFAULT_PROFILE)
STATUE_METADATA = statue_metadata(DEFAULT_PROFILE)


def build_area_key_art_table(
    extension: bytes, *, profile: Any = DEFAULT_PROFILE
) -> bytes:
    """Insert the reproducibly generated 4bpp custom Area Key tile catalog."""
    catalog = Path(__file__).with_name("area_key_reward_art.bin").read_bytes()
    ext_offset = profile.linker.extension_offset
    table_offset = (
        profile.linker.extension_slots["area_key_art_table"] - profile.linker.rom_base
    )
    start = table_offset - ext_offset
    size = 12 + AREA_KEY_ART_COUNT * ART_SIZE
    if len(extension) < start + size or any(extension[start:start + size]):
        raise ValueError("Missing empty Area Key art extension slot")
    if len(catalog) != size or catalog[:8] != AREA_KEY_ART_MARKER:
        raise ValueError("Invalid Area Key art catalog")
    tiles = [catalog[i:i + ART_SIZE] for i in range(12, size, ART_SIZE)]
    mask = sum(1 << index for index, art in enumerate(tiles) if any(art))
    if struct.unpack_from("<I", catalog, 8)[0] != mask or len(set(tiles)) != len(tiles):
        raise ValueError("Invalid Area Key art presence mask or duplicate assets")
    return catalog


def native_abi_fixtures(*, profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Exact metadata used by these retail frames; not the source graphics."""
    cs = profile.rom_assets["collectible_scripts"]
    shard_rows = shard_anim_rows(profile)
    shard_script_off = _off(profile.rom_assets["boss_shard_script"], "offset")
    script_rows = (
        (_off(cs, "media_script_offset"), int(cs["media_tile_index"]), 4, ALL_MEDIA_PALS),
        (_off(cs, "sheet_script_offset"), int(cs["sheet_tile_index"]), 5, TEN_SHEET_PALS),
        (_off(cs, "area_script_offset"), int(cs["area_tile_index"]), 6, (205, *NINE_AREA_PALS)),
    )
    records = {
        start + i * 36: struct.pack("<9i", -2, palette, 16, -1, tile, 4, 1, frame, -4)
        for start, tile, frame, palettes in script_rows
        for i, palette in enumerate(palettes)
    }
    shard_static_oam = _off(cs, "shard_static_oam_offset")
    records.update(
        {
            # Single square 32x32 runtime display slot, independent of native shard actors.
            _off(cs, "shard_static_script_offset"): struct.pack(
                "<9i", -2, 205, 16, -1, int(cs["shard_static_tile_index"]), 16, 1, 0, -4
            ),
            _off(cs, "shard_static_attrs_offset"): struct.pack("<4H2h", 0, 1, 32, 32, 16, 14),
            shard_static_oam: struct.pack("<3H", 0, 0x8000, 0),
            _off(cs, "vitality_script_offset"): struct.pack(
                "<9i", -2, 159, 16, -1, int(cs["vitality_tile_index"]), 4, 1, 12, -4
            ),
            _off(cs, "sound_player_script_offset"): struct.pack(
                "<9i", -2, 159, 16, -1, int(cs["sound_player_tile_index"]), 4, 1, 13, -4
            ),
            shard_script_off: struct.pack(
                "<11i",
                -2,
                220,
                16,
                -1,
                shard_rows[0][0],
                shard_rows[0][1],
                shard_rows[0][2],
                0,
                -1,
                shard_rows[1][0],
                shard_rows[1][1],
            ),
            _off(cs, "media_attrs_offset"): b"".join(
                struct.pack("<4H2h", f, 1, 16, 16, 8, 8) for f in (4, 5, 6)
            ),
            _off(cs, "shard_anim_attrs_offset"): struct.pack("<4H2h", 0, 4, 24, 24, 11, 11),
            shard_static_oam + 4 * 6: struct.pack("<9H", *(0, 0x4000, 0) * 3),
            _off(cs, "shard_anim_oam_offset"): struct.pack(
                "<12H", 0, 0x4000, 0, 0x4010, 0, 4, 0x8000, 16, 6, 16, 16, 8
            ),
        }
    )
    return records


def synthetic_assets(*, profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """A non-retail checker/hash pattern used only by deterministic CI input."""
    return {
        offset: hashlib.shake_256(f"KirbyAM synthetic collectible {offset:x}".encode()).digest(size)
        for offset, size in retail_region_hashes(profile)
    }


def _validate_sources(rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE) -> None:
    for offset, expected in native_abi_fixtures(profile=profile).items():
        if rom[offset:offset + len(expected)] != expected:
            raise ValueError(f"Unexpected native collectible animation/OAM metadata at {offset:#x}")
    assets = synthetic_assets(profile=profile)
    synthetic = all(rom[offset:offset + len(value)] == value for offset, value in assets.items())
    if not synthetic:
        for (offset, size), expected_digest in retail_region_hashes(profile).items():
            digest = hashlib.sha256(rom[offset:offset + size]).hexdigest()
            if digest != expected_digest:
                raise ValueError(f"Unexpected native collectible tiles/palette at {offset:#x}")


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


def _shard_icon(rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE) -> bytes:
    palette_base = profile.asset_int("palette_base_offset")
    shard_base = profile.asset_int("shard_tiles_offset")
    grid = [0] * (24 * 24)
    colors = _remap(_palette(rom, 220, palette_base=palette_base))
    # Native 24x24 frame zero is four OAM pieces in 1D tile packing.
    for x, y, width, height, first in SHARD_PIECES:
        for py in range(height):
            for px in range(width):
                tile = first + (py // 8) * (width // 8) + px // 8
                pixel = rom[shard_base + tile * 32 + (py % 8) * 4 + (px % 8) // 2]
                grid[(y + py) * 24 + x + px] = colors[pixel >> (4 * (px % 2)) & 15]
    nearest = tuple((i * 3 + 1) // 2 for i in range(16))
    return _to_tiles([grid[y * 24 + x] for y in nearest for x in nearest])


def build_collectible_art_table(
    rom: bytes | bytearray,
    extension: bytes,
    *,
    profile: Any = DEFAULT_PROFILE,
) -> bytes:
    """Build one exact, reserved extension write; never alter retail palettes."""
    ext_offset = profile.linker.extension_offset
    table_offset = (
        profile.linker.extension_slots["collectible_art_table"] - profile.linker.rom_base
    )
    palette_base = profile.asset_int("palette_base_offset")
    media_base = profile.asset_int("media_tiles_offset")
    start = table_offset - ext_offset
    if (
        len(rom) != ext_offset
        or len(extension) < start + TABLE_SIZE
        or any(extension[start:start + TABLE_SIZE])
    ):
        raise ValueError("Missing empty collectible reward-art reserved extension slot")
    _validate_sources(rom, profile=profile)
    _validate_access_art_sources(rom, profile=profile)
    _validate_statue_sources(rom, profile=profile)
    table = bytearray(TABLE_SIZE)
    table[:len(MARKER)] = MARKER

    def put(art: int, data: bytes) -> None:
        offset = len(MARKER) + (art - FIRST_ART) * ART_SIZE
        table[offset:offset + ART_SIZE] = data

    # Vitality (18) and Sound Player (19) use their direct bank-F retail tiles.
    for first, tile_offset, palettes in (
        (9, 2 * ART_SIZE, NINE_AREA_PALS),
        (20, 0, ALL_MEDIA_PALS),
        (34, ART_SIZE, TEN_SHEET_PALS),
    ):
        src = rom[media_base + tile_offset:media_base + tile_offset + ART_SIZE]
        for i, palette in enumerate(palettes):
            colors = _remap(_palette(rom, palette, palette_base=palette_base))
            put(first + i, bytes(colors[n & 15] | colors[n >> 4] << 4 for n in src))
    put(44, _shard_icon(rom, profile=profile))
    for art, tiles in zip(range(45, 48), _access_art(rom, profile=profile), strict=True):
        put(art, tiles)
    for art, tiles in zip(range(48, 67), _statue_art(rom, profile=profile), strict=True):
        put(art, tiles)
    return bytes(table)


def synthetic_animation_assets(*, profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Playable metadata shape but invented fixture graphics; no retail art."""
    cs = profile.rom_assets["collectible_scripts"]
    shard_script_off = _off(profile.rom_assets["boss_shard_script"], "offset")
    shard_oam_off = _off(cs, "shard_anim_oam_offset")
    shard_attrs_off = _off(cs, "shard_anim_attrs_offset")
    aura_base = profile.asset_int("aura_tiles_offset")
    shard_base = profile.asset_int("shard_tiles_offset")
    palette_base = profile.asset_int("palette_base_offset")
    shard_attrs, shard_oam = bytearray(), bytearray()
    fixtures = native_abi_fixtures(profile=profile)
    for frame in range(9):
        first = len(shard_oam) // 6
        if frame in (2, 6):
            shard_attrs.extend(struct.pack("<4H2h", first, 2, 8, 24, 3, 11))
            shard_oam.extend(struct.pack("<6H", 0x8000, 0, 0, 16, 0, 2))
        else:
            shard_attrs.extend(struct.pack("<4H2h", first, 4, 24, 24, 11, 11))
            shard_oam.extend(fixtures[shard_oam_off])
    return {
        shard_script_off: shard_anim_script(profile),
        _off(cs, "aura_script_offset"): aura_script(profile),
        # Artificial per-frame particles, including native-style negative coordinates.
        _off(cs, "aura_attrs_offset"): b"".join(
            struct.pack("<4H2h", frame, 1, 0, 0, 0, 0) for frame in range(19)
        ),
        _off(cs, "aura_oam_offset"): b"".join(
            struct.pack("<3H", 0xF2, (frame - 9) & 511, frame) for frame in range(19)
        ) + bytes(600),
        shard_attrs_off: bytes(shard_attrs),
        shard_oam_off: bytes(shard_oam),
        aura_base: hashlib.shake_256(b"KirbyAM synthetic aura").digest(8192),
        shard_base: synthetic_assets(profile=profile)[shard_base]
        + hashlib.shake_256(b"KirbyAM synthetic rotation").digest(1920),
        palette_base + 175 * 32: struct.pack("<16H", *BANK_F),
    }


def _validate_animation_sources(
    rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE
) -> None:
    cs = profile.rom_assets["collectible_scripts"]
    shard_script_off = _off(profile.rom_assets["boss_shard_script"], "offset")
    palette_base = profile.asset_int("palette_base_offset")
    for off, script in (
        (shard_script_off, shard_anim_script(profile)),
        (_off(cs, "aura_script_offset"), aura_script(profile)),
    ):
        if rom[off:off + len(script)] != script:
            raise ValueError(f"Unexpected native shard/aura animation script at {off:#x}")
    synthetic = all(
        rom[off:off + len(data)] == data
        for off, data in synthetic_animation_assets(profile=profile).items()
    )
    if not synthetic:
        for (off, size), expected in anim_retail_hashes(profile).items():
            if hashlib.sha256(rom[off:off + size]).hexdigest() != expected:
                raise ValueError(f"Unexpected native shard/aura tiles or OAM at {off:#x}")
    # Retail aura palette 175 uses the stock bank-F visible colors already.
    if _palette(rom, 175, palette_base=palette_base)[1:] != BANK_F[1:]:
        raise ValueError("Unexpected native aura palette")


def _draw_native_frame(
    rom: bytes | bytearray,
    grid: list[int],
    attrs: int,
    oam: int,
    tiles: int,
    tile_count: int,
    colors: tuple[int, ...],
) -> None:
    first, count, _, _, offset_x, offset_y = struct.unpack_from("<4H2h", rom, attrs)
    first &= 0x3FFF
    # Earlier entries have native OAM foreground precedence.
    for piece in range(first + count - 1, first - 1, -1):
        a, b, c = struct.unpack_from("<3H", rom, oam + 6 * piece)
        if a & 0x2300 or (a >> 14) == 3:
            raise ValueError("Unexpected affine/8bpp native shard/aura OAM")
        width, height = OAM_SIZES[a >> 14][b >> 14]
        origin_x = ((b & 511) ^ 256) - 256 + 16 - offset_x
        origin_y = ((a & 255) ^ 128) - 128 + 16 - offset_y
        tile = c & 1023
        if tile + width * height // 64 > tile_count:
            raise ValueError("Native shard/aura OAM tile range is invalid")
        for y in range(max(0, -origin_y), min(height, 32 - origin_y)):
            py = height - 1 - y if b & 0x2000 else y
            for x in range(max(0, -origin_x), min(width, 32 - origin_x)):
                px = width - 1 - x if b & 0x1000 else x
                raw_tile = tile + py // 8 * (width // 8) + px // 8
                raw = rom[tiles + raw_tile * 32 + py % 8 * 4 + px % 8 // 2]
                pixel = raw >> (4 * (px & 1)) & 15
                if pixel:
                    grid[(origin_y + y) * 32 + origin_x + x] = colors[pixel]


def _pack_32(image: list[int]) -> bytes:
    return bytes(
        image[32 * y + x] | image[32 * y + x + 1] << 4
        for ty in range(0, 32, 8)
        for tx in range(0, 32, 8)
        for y in range(ty, ty + 8)
        for x in range(tx, tx + 8, 2)
    )


def build_shard_animation(
    rom: bytes | bytearray,
    extension: bytes,
    *,
    profile: Any = DEFAULT_PROFILE,
) -> bytes:
    """Render and pack pre-composited 32x32 shard-with-aura frames for the ROM extension."""
    ext_offset = profile.linker.extension_offset
    anim_offset = (
        profile.linker.extension_slots["shard_anim_table"] - profile.linker.rom_base
    )
    start = anim_offset - ext_offset
    if (
        len(rom) != ext_offset
        or len(extension) < start + SHARD_ANIM_SIZE
        or any(extension[start:start + SHARD_ANIM_SIZE])
    ):
        raise ValueError("Missing empty rotating shard extension slot")
    _validate_animation_sources(rom, profile=profile)
    cs = profile.rom_assets["collectible_scripts"]
    palette_base = profile.asset_int("palette_base_offset")
    aura_base = profile.asset_int("aura_tiles_offset")
    shard_base = profile.asset_int("shard_tiles_offset")
    aura_attrs_off = _off(cs, "aura_attrs_offset")
    aura_oam_off = _off(cs, "aura_oam_offset")
    shard_attrs_off = _off(cs, "shard_anim_attrs_offset")
    shard_oam_off = _off(cs, "shard_anim_oam_offset")
    rows = shard_anim_rows(profile)
    first_tile = rows[0][0]

    shard_colors = _remap(_palette(rom, 220, palette_base=palette_base))
    aura_colors = tuple(range(16))
    aura_ticks = [frame for frame, duration in enumerate(AURA_DELAYS) for _ in range(duration)]
    output = bytearray(SHARD_ANIM_MARKER)
    tick = 0
    for frame, (tile, count, duration) in enumerate(rows):
        for _ in range(duration):
            grid = [0] * 1024
            if tick < len(aura_ticks):
                _draw_native_frame(
                    rom,
                    grid,
                    aura_attrs_off + aura_ticks[tick] * 12,
                    aura_oam_off,
                    aura_base,
                    256,
                    aura_colors,
                )
                # Bloom and outer trail can fill the square clip. Keep the
                # native shard below unmasked; soften the aura to a round footprint.
                for j in range(1024):
                    if (2 * (j % 32) - 31) ** 2 + (2 * (j // 32) - 31) ** 2 > 31 ** 2:
                        grid[j] = 0
            _draw_native_frame(
                rom,
                grid,
                shard_attrs_off + frame * 12,
                shard_oam_off,
                shard_base + (tile - first_tile) * 32,
                count,
                shard_colors,
            )
            output.extend(_pack_32(grid))
            tick += 1
    return bytes(output)


def synthetic_access_assets(*, profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Generate deterministic test-ROM asset bytes matching ``access_art_hashes``."""
    lever_pal = profile.asset_int("palette_base_offset") + 159 * 32
    scratch = {
        offset: hashlib.shake_256(f"KirbyAM synthetic access sprite {offset:x}".encode()).digest(
            size
        )
        for offset, size in access_art_hashes(profile)
    }
    scratch[lever_pal] = struct.pack("<16H", *BANK_F)
    return {**scratch, **access_art_metadata(profile)}


def _validate_access_art_sources(
    rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE
) -> None:
    lever_pal = profile.asset_int("palette_base_offset") + 159 * 32
    for offset, expected in access_art_metadata(profile).items():
        if rom[offset:offset + len(expected)] != expected:
            raise ValueError(f"Unexpected native Phone/Switch/Lever animation/OAM at {offset:#x}")
    if not all(
        rom[offset:offset + len(expected)] == expected
        for offset, expected in synthetic_access_assets(profile=profile).items()
    ):
        for (offset, size), expected_hash in access_art_hashes(profile).items():
            if hashlib.sha256(rom[offset:offset + size]).hexdigest() != expected_hash:
                raise ValueError(
                    f"Unexpected native Phone/Switch/Lever tiles or palette at {offset:#x}"
                )
    if struct.unpack_from("<16H", rom, lever_pal)[1:] != BANK_F[1:]:
        raise ValueError("Unexpected native Lever palette")


def _piece(rom: bytes | bytearray, offset: int, width: int, height: int) -> list[list[int]]:
    return [
        [
            rom[offset + 32 * (y // 8 * (width // 8) + x // 8) + 4 * (y % 8) + x % 8 // 2]
            >> (4 * (x & 1))
            & 15
            for x in range(width)
        ]
        for y in range(height)
    ]


def _fit_access_art(
    image: list[list[int]], colors: tuple[int, ...], *, preserve_native_box: bool = False
) -> bytes:
    dest = [0] * 256
    if preserve_native_box:
        left, top, right, bottom = 0, 0, len(image[0]), len(image)
    else:
        opaque = [(x, y) for y, row in enumerate(image) for x, value in enumerate(row) if value]
        if not opaque:
            raise ValueError("Native access sprite is blank")
        left = min(x for x, _ in opaque)
        top = min(y for _, y in opaque)
        right = 1 + max(x for x, _ in opaque)
        bottom = 1 + max(y for _, y in opaque)
    src_w, src_h = right - left, bottom - top
    scale_denominator = max(src_w, src_h, 16)
    width = max(1, (src_w * 16 + scale_denominator // 2) // scale_denominator)
    height = max(1, (src_h * 16 + scale_denominator // 2) // scale_denominator)
    for dy in range(height):
        sy = top + (2 * dy + 1) * src_h // (2 * height)
        for dx in range(width):
            sx = left + (2 * dx + 1) * src_w // (2 * width)
            dest[((16 - height) // 2 + dy) * 16 + (16 - width) // 2 + dx] = colors[image[sy][sx]]
    return _to_tiles(dest)


def _access_art(rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE) -> tuple[bytes, ...]:
    phone_tiles = profile.asset_int("phone_tiles_offset")
    phone_pal = profile.asset_int("phone_pink_palette_offset")
    switch_tiles = profile.asset_int("switch_tiles_offset")
    switch_pal = profile.asset_int("palette_base_offset") + 235 * 32
    lever_tiles = profile.asset_int("lever_tiles_offset")
    phone = _piece(rom, phone_tiles, 8, 16)
    first, last = (_piece(rom, switch_tiles, 32, 32), _piece(rom, switch_tiles + 512, 16, 32))
    switch = [a + b for a, b in zip(first, last, strict=True)]
    lever = _piece(rom, lever_tiles, 32, 32)
    return (
        _fit_access_art(
            phone,
            _remap(struct.unpack_from("<16H", rom, phone_pal)),
            preserve_native_box=True,
        ),
        _fit_access_art(switch, _remap(struct.unpack_from("<16H", rom, switch_pal))),
        _fit_access_art(lever, tuple(range(16))),
    )


def synthetic_statue_assets(*, profile: Any = DEFAULT_PROFILE) -> dict[int, bytes]:
    """Generate deterministic test-ROM asset bytes matching ``statue_source_hashes``."""
    scratch = {
        offset: hashlib.shake_256(f"KirbyAM synthetic statue sprite {offset:x}".encode()).digest(
            size
        )
        for offset, size in statue_source_hashes(profile)
    }
    return {**scratch, **statue_metadata(profile)}


def _validate_statue_sources(
    rom: bytes | bytearray, *, profile: Any = DEFAULT_PROFILE
) -> None:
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
