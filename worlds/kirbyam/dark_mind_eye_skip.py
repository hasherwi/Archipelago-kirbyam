"""Configuration codec and option helpers for Skip to Dark Mind Eye Phase (#585)."""

from __future__ import annotations

import struct
from typing import Any

from .rom_profile import DEFAULT_ROM_PROFILE

DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("dark_mind_eye_skip_config")
DARK_MIND_EYE_SKIP_CONFIG_SIZE = 4

DARK_MIND_EYE_SKIP_WORD_OFF = 0x444D4500
DARK_MIND_EYE_SKIP_WORD_ON = 0x444D4501

_CONFIG_WORD_STRUCT = struct.Struct("<I")

DARK_MIND_EYE_SKIP_CONFIG_OFF = _CONFIG_WORD_STRUCT.pack(DARK_MIND_EYE_SKIP_WORD_OFF)
DARK_MIND_EYE_SKIP_CONFIG_ON = _CONFIG_WORD_STRUCT.pack(DARK_MIND_EYE_SKIP_WORD_ON)

DARK_MIND_CENTRAL_CIRCLE_ROOM = 801
DARK_MIND_DMK_ROOM = 909
DARK_MIND_EYE_ROOM = 918
DARK_MIND_EYE_SPAWN = (4, 4)
DARK_MIND_SHOOTER_ROOM = 919
DARK_MIND_SKIPPED_ROOMS = tuple(range(909, 917))


def dark_mind_eye_skip_config_bytes(enabled: bool) -> bytes:
    """Encode the 4-byte little-endian ROM configuration word for Dark Mind Eye skip."""
    return DARK_MIND_EYE_SKIP_CONFIG_ON if enabled else DARK_MIND_EYE_SKIP_CONFIG_OFF


def skip_to_dark_mind_eye_enabled(world: Any) -> bool:
    """Return True when ``skip_to_dark_mind_eye`` is enabled on ``world.options``."""
    options = getattr(world, "options", None)
    if options is None:
        return False
    option = getattr(options, "skip_to_dark_mind_eye", None)
    return bool(getattr(option, "value", option))
