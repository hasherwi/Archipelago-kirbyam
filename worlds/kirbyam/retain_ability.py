"""Per-seed ROM configuration contract for Retain Ability on Hit (Issue #1132)."""

from __future__ import annotations

RETAIN_ABILITY_CONFIG_ROM_OFFSET = 0x1006FFC
RETAIN_ABILITY_CONFIG_OFF = (0x52414800).to_bytes(4, "little")
RETAIN_ABILITY_CONFIG_ON = (0x52414801).to_bytes(4, "little")


def retain_ability_config_bytes(enabled: bool) -> bytes:
    """Encode the immutable per-seed Retain Ability on Hit config word."""
    return RETAIN_ABILITY_CONFIG_ON if enabled else RETAIN_ABILITY_CONFIG_OFF
