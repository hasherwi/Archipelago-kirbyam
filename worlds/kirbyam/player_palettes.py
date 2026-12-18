"""Validated player-provided custom color palette schema, loader, and ROM encoder (#600)."""

from __future__ import annotations

import json
import re
import struct
from collections.abc import Sequence, Set
from dataclasses import dataclass
from pathlib import Path

from .rom_profile import DEFAULT_ROM_PROFILE

PLAYER_PALETTE_SCHEMA_VERSION = 1
PLAYER_PALETTE_MARKER = b"APPLP01\0"
PLAYER_PALETTE_MAGIC0 = 0x4C505041  # "APPL"
PLAYER_PALETTE_MAGIC1 = 0x00313050  # "P01\0"
PLAYER_COLOR_ID_BASE = 240
PLAYER_PALETTE_MAX_COUNT = 8
PLAYER_PALETTE_MAX_BYTES = 16384
PLAYER_PALETTE_HEADER_SIZE = 16
PLAYER_PALETTE_WORDS_PER_ROW = 16
PLAYER_PALETTE_CONTEXTS = ("normal", "ufo", "hud")
PLAYER_PALETTE_TABLE_SIZE = (
    PLAYER_PALETTE_HEADER_SIZE
    + PLAYER_PALETTE_MAX_COUNT * len(PLAYER_PALETTE_CONTEXTS) * PLAYER_PALETTE_WORDS_PER_ROW * 2
)
PLAYER_PALETTE_EMPTY_TABLE = (
    struct.pack("<4I", PLAYER_PALETTE_MAGIC0, PLAYER_PALETTE_MAGIC1, 0, 0)
    + bytes(PLAYER_PALETTE_TABLE_SIZE - PLAYER_PALETTE_HEADER_SIZE)
)
PLAYER_PALETTE_TABLE_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("player_palette_table")

_KEY_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,47}$")
_HEX_COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SAFE_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TOP_SINGLE_KEYS = frozenset({"schema_version", "key", "name", "palettes"})
_TOP_PACK_KEYS = frozenset({"schema_version", "colors", "selected"})
_ENTRY_KEYS = frozenset({"key", "name", "palettes"})
_PALETTE_CONTEXT_SET = frozenset(PLAYER_PALETTE_CONTEXTS)
_MAX_NAME_LEN = 48


@dataclass(frozen=True)
class PlayerPalette:
    """Validated player-provided Kirby color palette mapped to internal ID 240..247."""

    key: str
    color_id: int
    display_name: str
    palettes: tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]
    source_origin: str = "inline"


@dataclass(frozen=True)
class ResolvedPlayerPaletteSelection:
    """Validated palette list and selected active palette from player input."""

    palettes: tuple[PlayerPalette, ...]
    selected: PlayerPalette


def _reject_json_constant(token: str) -> object:
    raise ValueError(f"Invalid JSON numeric constant '{token}' in custom Kirby palette.")


def parse_rgb555_color(value: object, *, context: str, index: int) -> int:
    """Parse one palette slot as an RGB555 integer (`0..0x7FFF`) or `#RRGGBB` hex string."""
    if type(value) is int:
        if not 0 <= value <= 0x7FFF:
            raise ValueError(
                f"Custom palette '{context}[{index}]' RGB555 value {value} is outside 0..32767 (0x7FFF)."
            )
        decoded = int(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if _HEX_COLOR_PATTERN.fullmatch(stripped) is None:
            raise ValueError(
                f"Custom palette '{context}[{index}]' color string {value!r} must use '#RRGGBB' hex format."
            )
        red = int(stripped[1:3], 16) >> 3
        green = int(stripped[3:5], 16) >> 3
        blue = int(stripped[5:7], 16) >> 3
        decoded = red | (green << 5) | (blue << 10)
    else:
        raise ValueError(
            f"Custom palette '{context}[{index}]' must be an RGB555 integer or '#RRGGBB' string, "
            f"got {type(value).__name__}."
        )

    if index == 0 and decoded != 0:
        raise ValueError(
            f"Custom palette '{context}[0]' must be transparent (0 or '#000000'), got {decoded:#06x}."
        )
    return decoded


def derive_default_ufo_palette(normal: tuple[int, ...]) -> tuple[int, ...]:
    """Build a compatible UFO saucer palette row preserving native glass/effect slots."""
    return (
        0,
        normal[1],
        normal[2],
        normal[3],
        24218,
        normal[5],
        normal[6],
        normal[7],
        normal[8],
        normal[9],
        normal[10],
        normal[11],
        118,
        4127,
        16912,
        32767,
    )


def derive_default_hud_palette(normal: tuple[int, ...]) -> tuple[int, ...]:
    """Build a compatible HUD status-bar row matching curated palette conventions."""
    return (
        0,
        normal[3],
        normal[4],
        normal[5],
        normal[10],
        normal[6],
        normal[7],
        0,
        32767,
        863,
        32589,
        607,
        479,
        20480,
        863,
        19026,
    )


def _validate_key(raw: object, *, reserved_keys: Set[str]) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"Custom palette 'key' must be a string, got {type(raw).__name__}.")
    key = raw.strip().lower()
    if _KEY_PATTERN.fullmatch(key) is None:
        raise ValueError(
            f"Custom palette key {raw!r} is invalid; expected 1..48 lowercase [a-z_][a-z0-9_]* characters."
        )
    if key in reserved_keys:
        raise ValueError(f"Custom palette key '{key}' conflicts with a reserved built-in Kirby color key.")
    return key


def _validate_name(raw: object, *, key: str) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"Custom palette '{key}' 'name' must be a string, got {type(raw).__name__}.")
    name = raw.strip()
    if not name or len(name) > _MAX_NAME_LEN:
        raise ValueError(f"Custom palette '{key}' display name must be 1..{_MAX_NAME_LEN} characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError(f"Custom palette '{key}' display name must not contain control characters.")
    return name


def _validate_row(raw: object, *, context: str, key: str) -> tuple[int, ...]:
    if not isinstance(raw, list) or len(raw) != PLAYER_PALETTE_WORDS_PER_ROW:
        raise ValueError(
            f"Custom palette '{key}.{context}' must be a list of exactly {PLAYER_PALETTE_WORDS_PER_ROW} colors."
        )
    return tuple(parse_rgb555_color(item, context=f"{key}.{context}", index=idx) for idx, item in enumerate(raw))


def _parse_palette_entry(
    entry: object,
    *,
    color_id: int,
    reserved_keys: Set[str],
    source_origin: str,
) -> PlayerPalette:
    if not isinstance(entry, dict):
        raise ValueError("Each custom Kirby palette entry must be a JSON object.")
    unknown_entry_keys = set(entry) - _ENTRY_KEYS - {"schema_version"}
    if unknown_entry_keys:
        raise ValueError(
            f"Unsupported keys in custom Kirby palette entry: {', '.join(sorted(unknown_entry_keys))}."
        )
    for required in _ENTRY_KEYS:
        if required not in entry:
            raise ValueError(f"Custom Kirby palette entry is missing required field '{required}'.")

    key = _validate_key(entry["key"], reserved_keys=reserved_keys)
    name = _validate_name(entry["name"], key=key)
    raw_palettes = entry["palettes"]
    if not isinstance(raw_palettes, dict):
        raise ValueError(f"Custom palette '{key}' field 'palettes' must be an object.")
    unknown_contexts = set(raw_palettes) - _PALETTE_CONTEXT_SET
    if unknown_contexts:
        raise ValueError(
            f"Custom palette '{key}' has unknown palette contexts: {', '.join(sorted(unknown_contexts))}."
        )
    if "normal" not in raw_palettes:
        raise ValueError(f"Custom palette '{key}' must define a 'normal' palette row.")

    normal = _validate_row(raw_palettes["normal"], context="normal", key=key)
    ufo = (
        _validate_row(raw_palettes["ufo"], context="ufo", key=key)
        if "ufo" in raw_palettes
        else derive_default_ufo_palette(normal)
    )
    hud = (
        _validate_row(raw_palettes["hud"], context="hud", key=key)
        if "hud" in raw_palettes
        else derive_default_hud_palette(normal)
    )
    return PlayerPalette(
        key=key,
        color_id=color_id,
        display_name=name,
        palettes=(normal, ufo, hud),
        source_origin=source_origin,
    )


def _extract_palette_entries(payload: dict[str, object]) -> tuple[list[object], str | None]:
    """Validate top-level schema keys and return raw palette entry dicts plus optional selected key."""
    keys = set(payload)
    if "colors" in payload:
        unknown = keys - _TOP_PACK_KEYS
        if unknown:
            raise ValueError(f"Unknown keys in custom Kirby palette pack: {', '.join(sorted(unknown))}.")
        raw_colors = payload.get("colors")
        if not isinstance(raw_colors, list) or not (1 <= len(raw_colors) <= PLAYER_PALETTE_MAX_COUNT):
            raise ValueError(
                f"Custom Kirby palette pack 'colors' must contain 1..{PLAYER_PALETTE_MAX_COUNT} entries."
            )
        selected_key_raw = payload.get("selected")
        if selected_key_raw is not None and not isinstance(selected_key_raw, str):
            raise ValueError("Custom Kirby palette pack 'selected' field must be a string key.")
        return raw_colors, selected_key_raw

    unknown = keys - _TOP_SINGLE_KEYS
    if unknown:
        raise ValueError(f"Unknown keys in custom Kirby palette: {', '.join(sorted(unknown))}.")
    return [payload], None


def _select_pack_palette(parsed: list[PlayerPalette], selected_key_raw: str | None) -> PlayerPalette:
    """Resolve the active default palette from a validated palette list."""
    if selected_key_raw is None:
        return parsed[0]
    normalized_selected = selected_key_raw.strip().lower()
    match = next((p for p in parsed if p.key == normalized_selected), None)
    if match is None:
        raise ValueError(
            f"Custom Kirby palette pack 'selected' key '{selected_key_raw}' was not found in 'colors'."
        )
    return match


def parse_player_palette_json(
    raw_text: str,
    *,
    reserved_keys: Set[str],
    source_origin: str = "inline",
) -> ResolvedPlayerPaletteSelection:
    """Parse and strictly validate a player-provided palette JSON document."""
    encoded = raw_text.encode("utf-8")
    if len(encoded) > PLAYER_PALETTE_MAX_BYTES:
        raise ValueError(
            f"Custom Kirby palette definition exceeds maximum allowed size ({PLAYER_PALETTE_MAX_BYTES} bytes)."
        )

    try:
        payload = json.loads(raw_text, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in custom Kirby palette: {exc.msg} (line {exc.lineno}).") from exc

    if not isinstance(payload, dict):
        raise ValueError("Custom Kirby palette JSON root must be an object.")

    schema_version = payload.get("schema_version")
    if type(schema_version) is not int or schema_version != PLAYER_PALETTE_SCHEMA_VERSION:
        raise ValueError(
            f"Custom Kirby palette requires integer 'schema_version': {PLAYER_PALETTE_SCHEMA_VERSION}."
        )

    entries, selected_key_raw = _extract_palette_entries(payload)

    parsed: list[PlayerPalette] = []
    seen_keys: set[str] = set()
    for index, raw_entry in enumerate(entries):
        palette = _parse_palette_entry(
            raw_entry,
            color_id=PLAYER_COLOR_ID_BASE + index,
            reserved_keys=reserved_keys,
            source_origin=source_origin,
        )
        if palette.key in seen_keys:
            raise ValueError(f"Duplicate key '{palette.key}' in custom Kirby palette pack.")
        seen_keys.add(palette.key)
        parsed.append(palette)

    selected_palette = _select_pack_palette(parsed, selected_key_raw)
    return ResolvedPlayerPaletteSelection(palettes=tuple(parsed), selected=selected_palette)


def load_player_palette_file(
    path: Path,
    *,
    reserved_keys: Set[str],
    base_dir: Path | None = None,
) -> ResolvedPlayerPaletteSelection:
    """Load and validate a palette JSON file while enforcing directory confinement."""
    resolved = path.resolve(strict=False)
    if base_dir is not None:
        base_resolved = base_dir.resolve(strict=False)
        if not resolved.is_relative_to(base_resolved):
            raise ValueError(f"Custom Kirby palette path '{path.name}' escapes configured palette directory.")
    if not resolved.exists() or not resolved.is_file():
        raise ValueError(f"Custom Kirby palette file not found: '{path.name}'.")
    size = resolved.stat().st_size
    if size > PLAYER_PALETTE_MAX_BYTES:
        raise ValueError(
            f"Custom Kirby palette file '{path.name}' exceeds {PLAYER_PALETTE_MAX_BYTES} bytes ({size} bytes)."
        )
    try:
        raw_text = resolved.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Custom Kirby palette file '{path.name}' is not valid UTF-8.") from exc
    return parse_player_palette_json(raw_text, reserved_keys=reserved_keys, source_origin=f"file:{path.name}")


def validate_custom_kirby_palette_text(
    raw_option: str,
    *,
    reserved_keys: Set[str],
) -> None:
    """Validate custom `StartingKirbyColor` text during YAML/WebHost parsing."""
    stripped = raw_option.strip()
    if not stripped:
        raise ValueError("Custom starting_kirby_color value cannot be empty.")
    if stripped.startswith("{"):
        parse_player_palette_json(stripped, reserved_keys=reserved_keys, source_origin="inline")
        return
    if (
        not stripped.lower().endswith(".json")
        or ".." in stripped
        or "/" in stripped
        or "\\" in stripped
        or _SAFE_FILENAME_PATTERN.fullmatch(stripped) is None
    ):
        raise ValueError(
            f"Invalid starting_kirby_color '{stripped}': choose a supported color name, "
            "'random', 'random_color_per_room', 'random_color_per_hit', "
            "'random_color_per_death', an inline JSON palette ('{...}'), or a .json "
            "filename inside custom_palettes_dir."
        )


def resolve_custom_kirby_palette_input(
    raw_option: str,
    *,
    reserved_keys: Set[str],
    palettes_dir: Path | None = None,
) -> ResolvedPlayerPaletteSelection | None:
    """Resolve custom `starting_kirby_color` text (inline JSON object or safe `.json` filename)."""
    stripped = raw_option.strip()
    if not stripped:
        return None
    if stripped.startswith("{"):
        return parse_player_palette_json(stripped, reserved_keys=reserved_keys, source_origin="inline")
    if (
        not stripped.lower().endswith(".json")
        or ".." in stripped
        or "/" in stripped
        or "\\" in stripped
        or _SAFE_FILENAME_PATTERN.fullmatch(stripped) is None
    ):
        raise ValueError(
            "Custom starting_kirby_color value must be an inline JSON object ('{...}') "
            "or a safe .json filename (letters/digits/._-) inside the custom palettes directory."
        )
    if palettes_dir is None:
        raise ValueError(
            f"Custom Kirby palette file '{stripped}' requires 'kirby_am_settings.custom_palettes_dir' "
            "or a valid palettes folder."
        )
    return load_player_palette_file(palettes_dir / stripped, reserved_keys=reserved_keys, base_dir=palettes_dir)


def encode_player_palette_table(palettes: Sequence[PlayerPalette]) -> bytes:
    """Serialize up to 8 validated player palettes into the 784-byte ROM extension table."""
    if len(palettes) > PLAYER_PALETTE_MAX_COUNT:
        raise ValueError(f"At most {PLAYER_PALETTE_MAX_COUNT} player palettes can be embedded in a ROM.")
    header = struct.pack("<4I", PLAYER_PALETTE_MAGIC0, PLAYER_PALETTE_MAGIC1, len(palettes), 0)
    words = bytearray(PLAYER_PALETTE_TABLE_SIZE - PLAYER_PALETTE_HEADER_SIZE)
    for slot_idx, palette in enumerate(palettes):
        expected_id = PLAYER_COLOR_ID_BASE + slot_idx
        if palette.color_id != expected_id:
            raise ValueError(
                f"Player palette '{palette.key}' ID {palette.color_id} does not match slot {expected_id}."
            )
        for ctx_idx, row in enumerate(palette.palettes):
            if len(row) != PLAYER_PALETTE_WORDS_PER_ROW:
                raise ValueError(f"Invalid row length for player palette '{palette.key}'.")
            base_off = (slot_idx * len(PLAYER_PALETTE_CONTEXTS) + ctx_idx) * PLAYER_PALETTE_WORDS_PER_ROW * 2
            struct.pack_into(f"<{PLAYER_PALETTE_WORDS_PER_ROW}H", words, base_off, *row)
    return header + bytes(words)


def classify_kirby_color_source(color_id: int, player_count: int = 0) -> str:
    """Classify a concrete color ID as ``native``, ``curated``, or ``player``."""
    if 0 <= color_id < 14:
        return "native"
    if PLAYER_COLOR_ID_BASE <= color_id < PLAYER_COLOR_ID_BASE + player_count:
        return "player"
    return "curated"
