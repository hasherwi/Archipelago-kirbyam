"""Color option/source-of-truth helpers for Kirby & The Amazing Mirror."""

from __future__ import annotations

from functools import lru_cache
from random import Random

from .color_registry import KirbyColor, parse_color_catalog
from .data import load_json_data

STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION = 254
STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION = 253
STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION = 252
DYNAMIC_STARTING_KIRBY_COLOR_OPTIONS = frozenset({
    STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION,
})
COLOR_CONFIG_MAGIC = 0xC0100000
COLOR_CATALOG_VERSION = 4
COLOR_EXTENSION_MARKER = b"APCOL04\0"


def encode_color_config(color_id: int, per_room: bool) -> int:
    """Encode ``COLOR_CONFIG_MAGIC | (0x100 if per_room else 0) | color_id`` for ROM patching.

    When *per_room* is true, the ROM permits client-driven dynamic color
    overrides (room transition, on-hit, or on-death) to take precedence over
    saved Treasures spray paint.
    """
    if type(color_id) is not int or color_id not in kirby_color_name_by_id():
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
    current_color_id: int, rng: Random,
) -> KirbyColor:
    """Choose a supported color whose ID differs from *current_color_id*."""
    colors = load_kirby_colors()
    if current_color_id not in {color.color_id for color in colors}:
        raise ValueError(f"Unsupported current Kirby color id: {current_color_id}")

    candidates = tuple(color for color in colors if color.color_id != current_color_id)
    if not candidates:
        raise ValueError("Kirby color data must contain at least two supported colors.")
    return rng.choice(candidates)


def kirby_color_names_for_docs() -> str:
    """Return a comma-separated list of supported color display names for documentation."""
    return ", ".join(color.display_name for color in load_kirby_colors())
