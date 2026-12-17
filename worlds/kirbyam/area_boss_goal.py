"""Shared contract for Area Boss goal modes, ROM config, and dark-mind gating."""
from __future__ import annotations

from .data import LocationCategory, data
from .options import Goal, RequiredAreaBosses
from .rom_profile import DEFAULT_ROM_PROFILE

AREA_BOSS_GOAL_OPTIONS: frozenset[int] = frozenset({
    Goal.option_defeat_any_area_boss,
    Goal.option_defeat_area_boss,
    Goal.option_defeat_area_boss_count,
})

AREA_BOSS_GOAL_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("area_boss_goal_config")
AREA_BOSS_GOAL_CONFIG_OFF = b"AB\x00\x00"

_AREA_BOSS_GOAL_MODE_ANY = 1
_AREA_BOSS_GOAL_MODE_CONFIGURED = 2
_AREA_BOSS_GOAL_MODE_COUNT = 3

_BOSS_BIT_BY_KEY: dict[str, int] = {
    key: loc.bit_index
    for key, loc in data.locations.items()
    if loc.category == LocationCategory.BOSS_DEFEAT and loc.bit_index is not None
}


def is_area_boss_goal(goal_value: object) -> bool:
    """Return True iff *goal_value* is one of the three Area Boss goal modes."""
    return type(goal_value) is int and goal_value in AREA_BOSS_GOAL_OPTIONS


def area_boss_dark_mind_mode(goal_value: object, require_dark_mind: object) -> bool:
    """Return True iff the slot uses Area Boss + Require Dark Mind mode.

    Only in this mode are boss-defeat checks removed from the AP check pool,
    Mirror Shards omitted from the item pool (remaining vanilla on bosses),
    and all remaining Mirror Shards granted on the last required boss defeat.
    """
    return is_area_boss_goal(goal_value) and require_dark_mind is True


def encode_area_boss_goal_config(
    goal: int,
    *,
    require_dark_mind: bool,
    configured_boss_key: str | None = None,
    required_area_bosses: int = RequiredAreaBosses.default,
) -> bytes:
    """Encode the immutable 4-byte Area Boss Goal ROM configuration word."""
    if not area_boss_dark_mind_mode(goal, require_dark_mind):
        return AREA_BOSS_GOAL_CONFIG_OFF
    if goal == Goal.option_defeat_any_area_boss:
        return bytes([0x41, 0x42, _AREA_BOSS_GOAL_MODE_ANY, 0])
    if goal == Goal.option_defeat_area_boss:
        bit = _BOSS_BIT_BY_KEY.get(configured_boss_key) if isinstance(configured_boss_key, str) else None
        if bit is None or not 0 <= bit < 8:
            raise ValueError(f"Unsupported configured area boss key {configured_boss_key!r}")
        return bytes([0x41, 0x42, _AREA_BOSS_GOAL_MODE_CONFIGURED, bit])
    if goal == Goal.option_defeat_area_boss_count:
        if type(required_area_bosses) is not int or not (
            RequiredAreaBosses.range_start <= required_area_bosses <= RequiredAreaBosses.range_end
        ):
            raise ValueError(f"Unsupported required_area_bosses {required_area_bosses!r}")
        return bytes([0x41, 0x42, _AREA_BOSS_GOAL_MODE_COUNT, required_area_bosses])
    raise ValueError(f"Unsupported Area Boss goal {goal!r}")


def area_boss_goal_satisfied(
    goal: int,
    defeated_mask: int,
    *,
    configured_boss_key: str | None = None,
    required_area_bosses: int | None = None,
) -> bool:
    """Evaluate whether the 8-bit defeated area-boss mask satisfies *goal*."""
    if type(defeated_mask) is not int:
        return False
    defeated = defeated_mask & 0xFF
    if goal == Goal.option_defeat_any_area_boss:
        return defeated != 0
    if goal == Goal.option_defeat_area_boss:
        bit = _BOSS_BIT_BY_KEY.get(configured_boss_key) if isinstance(configured_boss_key, str) else None
        return bit is not None and bool(defeated & (1 << bit))
    if goal == Goal.option_defeat_area_boss_count:
        return (
            type(required_area_bosses) is int
            and RequiredAreaBosses.range_start <= required_area_bosses <= RequiredAreaBosses.range_end
            and defeated.bit_count() >= required_area_bosses
        )
    return False
