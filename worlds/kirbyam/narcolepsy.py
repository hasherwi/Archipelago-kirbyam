"""Stable trap identity and native patch capability for Narcolepsy."""

from .data import data

NARCOLEPSY_ITEM_ID = data.item_key_to_id["TRAP_NARCOLEPSY"]
NARCOLEPSY_ITEM_NAME = data.items[NARCOLEPSY_ITEM_ID].label
NARCOLEPSY_ROM_MARKER_OFFSET = 0x0100FFC0
NARCOLEPSY_ROM_MARKER = b"APN1"
