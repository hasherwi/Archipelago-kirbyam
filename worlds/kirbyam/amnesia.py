"""Constants and EWRAM telemetry codec for the Amnesia Trap (#1209)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .data import data
from .rom_profile import DEFAULT_ROM_PROFILE

AMNESIA_ITEM_ID = data.item_key_to_id["TRAP_AMNESIA"]
AMNESIA_ITEM_NAME = data.items[AMNESIA_ITEM_ID].label
AMNESIA_ROM_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("amnesia_info")
AMNESIA_ROM_MARKER = b"APA1"

AMNESIA_STATE_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("amnesia_state")
AMNESIA_STATE_MAGIC = 0x414D4E31  # "AMN1"
AMNESIA_STATE_SIZE = 32

AMNESIA_DURATION_SECONDS = 20
AMNESIA_DURATION_FRAMES = AMNESIA_DURATION_SECONDS * 60
AMNESIA_MAX_FRAMES = 3600
AMNESIA_WARN_FRAMES = 300

AMNESIA_CLEAR_NONE = 0
AMNESIA_CLEAR_EXPIRED = 1
AMNESIA_CLEAR_DEATH = 2
AMNESIA_CLEAR_BOSS_EXEMPT = 3
AMNESIA_CLEAR_SESSION_RESET = 4

_STATE_STRUCT = struct.Struct("<IBBBBIIIIII")


@dataclass(frozen=True)
class AmnesiaState:
    """Live EWRAM telemetry snapshot published by the native Amnesia Trap runtime."""

    active: bool
    warning_stage: int
    last_blocked_ability: int
    last_clear_reason: int
    frames_remaining: int
    last_epoch: int
    trigger_count: int
    blocked_count: int
    clear_count: int


def decode_amnesia_state(raw: bytes) -> AmnesiaState | None:
    """Decode a 32-byte ``ApAmnesiaState`` EWRAM block, returning None if uninitialized."""
    if len(raw) < AMNESIA_STATE_SIZE:
        return None
    (
        magic,
        active,
        warning_stage,
        last_blocked_ability,
        last_clear_reason,
        frames_remaining,
        last_epoch,
        trigger_count,
        blocked_count,
        clear_count,
        _reserved,
    ) = _STATE_STRUCT.unpack(raw[:AMNESIA_STATE_SIZE])
    if magic != AMNESIA_STATE_MAGIC:
        return None
    return AmnesiaState(
        active=active != 0,
        warning_stage=warning_stage,
        last_blocked_ability=last_blocked_ability,
        last_clear_reason=last_clear_reason,
        frames_remaining=frames_remaining,
        last_epoch=last_epoch,
        trigger_count=trigger_count,
        blocked_count=blocked_count,
        clear_count=clear_count,
    )


def format_amnesia_seconds(frames: int) -> int:
    """Convert remaining Amnesia frames (at 60 FPS) to ceiling whole seconds."""
    if frames <= 0:
        return 0
    return (frames + 59) // 60
