"""Per-seed ROM configuration contract for Retain Ability on Hit (Issue #1132)."""

from __future__ import annotations

from .rom_profile import DEFAULT_ROM_PROFILE

RETAIN_ABILITY_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("retain_ability_config")
RETAIN_ABILITY_CONFIG_OFF = (0x52414800).to_bytes(4, "little")
RETAIN_ABILITY_CONFIG_ON = (0x52414801).to_bytes(4, "little")


def retain_ability_config_bytes(enabled: bool) -> bytes:
    """Encode the immutable per-seed Retain Ability on Hit config word."""
    return RETAIN_ABILITY_CONFIG_ON if enabled else RETAIN_ABILITY_CONFIG_OFF
