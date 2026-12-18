"""Shared constants and config codecs for Progressive Cell Battery capacity (#1147)."""
from __future__ import annotations

from .rom_profile import DEFAULT_ROM_PROFILE

PROGRESSIVE_CELL_BATTERY_ITEM_ID = 3860502
PROGRESSIVE_CELL_BATTERY_ITEM_KEY = "PROGRESSIVE_CELL_BATTERY"
PROGRESSIVE_CELL_BATTERY_ITEM_LABEL = "Progressive Cell Battery"

BATTERY_CAPACITY_CONFIG_MAGIC = b"APBAT02\x00"
BATTERY_CAPACITY_CONFIG_SIZE = 16
BATTERY_CAPACITY_MAX = 3
BATTERY_CAPACITY_ITEM_COUNT = 3
BATTERY_CAPACITY_WORD_TAG = 0x42430000

BATTERY_CAPACITY_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("battery_capacity_config")
BATTERY_CAPACITY_CONFIG_ALWAYS_ON = BATTERY_CAPACITY_CONFIG_MAGIC + (1).to_bytes(4, "little") + bytes(4)


def decode_battery_capacity_upgrades(word: int, *, slot: int) -> int:
    """Decode slot-authenticated Progressive Cell Battery ownership count (0..3) from SRAM WORLD[19]."""
    if not (0 <= slot <= 2):
        return 0
    if (word & 0xFFFFFF00) != (BATTERY_CAPACITY_WORD_TAG | (slot << 8)):
        return 0
    return min(word & 0xFF, BATTERY_CAPACITY_MAX)


def battery_capacity_for_upgrades(upgrades: int) -> int:
    """Compute effective maximum cell phone battery capacity (0..3) from owned upgrade count."""
    return min(max(0, upgrades), BATTERY_CAPACITY_MAX)
