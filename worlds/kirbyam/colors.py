"""Color option/source-of-truth helpers for Kirby & The Amazing Mirror."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from random import Random

from .color_registry import KirbyColor, parse_color_catalog
from .data import load_json_data
from .player_palettes import PLAYER_COLOR_ID_BASE, PLAYER_PALETTE_MAX_COUNT

STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION = 254
STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION = 253
STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION = 252
STARTING_KIRBY_COLOR_USER_PROVIDED_CUSTOM_OPTION = 251
DYNAMIC_STARTING_KIRBY_COLOR_OPTIONS = frozenset({
    STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION,
})
COLOR_CONFIG_MAGIC = 0xC0100000
COLOR_CATALOG_VERSION = 4
COLOR_EXTENSION_MARKER = b"APCOL04\0"


def encode_color_config(color_id: int, per_room: bool, *, player_palette_count: int = 0) -> int:
    """Encode ``COLOR_CONFIG_MAGIC | (0x100 if per_room else 0) | color_id`` for ROM patching.

    When *per_room* is true, the ROM permits client-driven dynamic color
    overrides (room transition, on-hit, or on-death) to take precedence over
    saved Treasures spray paint.
    """
    is_builtin = type(color_id) is int and color_id in kirby_color_name_by_id()
    is_player = (
        type(color_id) is int
        and 0 < player_palette_count <= PLAYER_PALETTE_MAX_COUNT
        and PLAYER_COLOR_ID_BASE <= color_id < PLAYER_COLOR_ID_BASE + player_palette_count
    )
    if not (is_builtin or is_player):
        raise ValueError("Unsupported Kirby color ID")
    return COLOR_CONFIG_MAGIC | (0x100 if per_room else 0) | color_id


@lru_cache(maxsize=1)
def load_kirby_colors() -> tuple[KirbyColor, ...]:
    """Load, validate, and cache all Kirby color definitions from ``colors.json``."""
    return parse_color_catalog(load_json_data("colors.json"))


@lru_cache(maxsize=1)
def kirby_color_name_by_id() -> dict[int, str]:
    """Return a cached mapping of color ID to display name."""
    return {color.color_id: color.display_name for color in load_kirby_colors()}


@lru_cache(maxsize=1)
def reserved_kirby_color_keys() -> frozenset[str]:
    """Return all built-in color keys and mode names reserved against player overrides."""
    return frozenset({
        "random",
        "random_color",
        "random_color_per_room",
        "random_color_per_hit",
        "random_color_per_death",
        "user_provided_custom",
        "custom",
        "custom_color",
    }) | {color.key for color in load_kirby_colors()}


def resolve_kirby_color(choice_value: int, rng: Random | None = None) -> KirbyColor:
    """Resolve an already-parsed StartingKirbyColor value to color metadata."""
    colors = load_kirby_colors()
    if choice_value in DYNAMIC_STARTING_KIRBY_COLOR_OPTIONS:
        if rng is None:
            raise ValueError("Dynamic random Kirby color mode requires a seeded world RNG.")
        return rng.choice(colors)

    for color in colors:
        if color.color_id == choice_value:
            return color

    raise ValueError(f"Unsupported Kirby color choice id: {choice_value}")


def choose_different_kirby_color(
    current_color_id: int,
    rng: Random,
    *,
    extra_colors: Sequence[KirbyColor] = (),
) -> KirbyColor:
    """Choose a supported color whose ID differs from *current_color_id*."""
    colors = (*load_kirby_colors(), *extra_colors)
    if current_color_id not in {color.color_id for color in colors}:
        raise ValueError(f"Unsupported current Kirby color id: {current_color_id}")

    candidates = tuple(color for color in colors if color.color_id != current_color_id)
    if not candidates:
        raise ValueError("Kirby color data must contain at least two supported colors.")
    return rng.choice(candidates)


def kirby_color_names_for_docs() -> str:
    """Return a comma-separated list of supported color display names for documentation."""
    return ", ".join(color.display_name for color in load_kirby_colors())
