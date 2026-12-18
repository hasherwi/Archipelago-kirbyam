"""Configuration codec, EWRAM telemetry decoder, and user messages for Ability Decay (#410)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .rom_profile import DEFAULT_ROM_PROFILE

ABILITY_DECAY_MARKER = b"APAD01\0\0"
ABILITY_DECAY_CONFIG_SIZE = 16
ABILITY_DECAY_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("ability_decay_config")
ABILITY_DECAY_STATE_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("ability_decay_state")
ABILITY_DECAY_STATE_MAGIC = 0x31444141  # "AAD1"
ABILITY_DECAY_STATE_SIZE = 40

ABILITY_DECAY_MODE_OFF = 0
ABILITY_DECAY_MODE_TIMER = 1
ABILITY_DECAY_MODE_TRANSITIONS = 2

ABILITY_DECAY_MIN_TIMER = 10
ABILITY_DECAY_MAX_TIMER = 300
ABILITY_DECAY_DEFAULT_TIMER = 60

ABILITY_DECAY_MIN_TRANSITIONS = 1
ABILITY_DECAY_MAX_TRANSITIONS = 20
ABILITY_DECAY_DEFAULT_TRANSITIONS = 5

_CONFIG_STRUCT = struct.Struct("<8sBBHHH")
_STATE_STRUCT = struct.Struct("<IBBBBIIIIIHHII")


@dataclass(frozen=True)
class AbilityDecayConfig:
    """Per-seed ROM configuration written into the ``ability_decay_config`` slot."""

    mode: int
    timer_seconds: int
    transition_limit: int


@dataclass(frozen=True)
class AbilityDecayState:
    """Live EWRAM telemetry snapshot written by the native ROM decay loop."""

    mode: int
    tracked_ability: int
    warning_stage: int
    pending_strip: int
    remaining_value: int
    configured_limit: int
    decay_event_counter: int
    last_decayed_ability: int
    last_decay_reason: int
    last_room: int
    last_epoch: int


def encode_ability_decay_config(
    mode: int,
    timer_seconds: int = ABILITY_DECAY_DEFAULT_TIMER,
    transition_limit: int = ABILITY_DECAY_DEFAULT_TRANSITIONS,
) -> bytes:
    """Encode a 16-byte ``ApAbilityDecayConfig`` payload record after strict bounds validation."""
    if mode not in (ABILITY_DECAY_MODE_OFF, ABILITY_DECAY_MODE_TIMER, ABILITY_DECAY_MODE_TRANSITIONS):
        raise ValueError(f"Unsupported Ability Decay mode: {mode}")
    if not (ABILITY_DECAY_MIN_TIMER <= timer_seconds <= ABILITY_DECAY_MAX_TIMER):
        raise ValueError(
            f"Ability Decay timer must be within {ABILITY_DECAY_MIN_TIMER}..{ABILITY_DECAY_MAX_TIMER}, "
            f"got {timer_seconds}"
        )
    if not (ABILITY_DECAY_MIN_TRANSITIONS <= transition_limit <= ABILITY_DECAY_MAX_TRANSITIONS):
        raise ValueError(
            f"Ability Decay transitions must be within "
            f"{ABILITY_DECAY_MIN_TRANSITIONS}..{ABILITY_DECAY_MAX_TRANSITIONS}, got {transition_limit}"
        )
    return _CONFIG_STRUCT.pack(ABILITY_DECAY_MARKER, mode, 0, timer_seconds, transition_limit, 0)


ABILITY_DECAY_CONFIG_OFF = encode_ability_decay_config(
    ABILITY_DECAY_MODE_OFF,
    ABILITY_DECAY_DEFAULT_TIMER,
    ABILITY_DECAY_DEFAULT_TRANSITIONS,
)


def decode_ability_decay_config(raw: bytes) -> AbilityDecayConfig:
    """Decode and validate a 16-byte ``ApAbilityDecayConfig`` byte sequence."""
    if len(raw) != ABILITY_DECAY_CONFIG_SIZE:
        raise ValueError(f"Ability Decay config must be {ABILITY_DECAY_CONFIG_SIZE} bytes, got {len(raw)}")
    marker, mode, _reserved, timer_seconds, transition_limit, _pad = _CONFIG_STRUCT.unpack(raw)
    if marker != ABILITY_DECAY_MARKER:
        raise ValueError(f"Invalid Ability Decay config marker: {marker!r}")
    # Re-validate decoded mode and numeric bounds through encode_ability_decay_config.
    encode_ability_decay_config(mode, timer_seconds, transition_limit)
    return AbilityDecayConfig(mode=mode, timer_seconds=timer_seconds, transition_limit=transition_limit)


def decode_ability_decay_state(raw: bytes) -> AbilityDecayState | None:
    """Decode a 40-byte ``ApAbilityDecayState`` EWRAM block, returning None when uninitialized."""
    if len(raw) < ABILITY_DECAY_STATE_SIZE:
        return None
    (
        magic,
        mode,
        tracked_ability,
        warning_stage,
        pending_strip,
        remaining_value,
        configured_limit,
        decay_event_counter,
        last_decayed_ability,
        last_decay_reason,
        last_room,
        _reserved,
        last_epoch,
        _reserved2,
    ) = _STATE_STRUCT.unpack(raw[:ABILITY_DECAY_STATE_SIZE])
    if magic != ABILITY_DECAY_STATE_MAGIC:
        return None
    return AbilityDecayState(
        mode=mode,
        tracked_ability=tracked_ability,
        warning_stage=warning_stage,
        pending_strip=pending_strip,
        remaining_value=remaining_value,
        configured_limit=configured_limit,
        decay_event_counter=decay_event_counter,
        last_decayed_ability=last_decayed_ability,
        last_decay_reason=last_decay_reason,
        last_room=last_room,
        last_epoch=last_epoch,
    )


def format_ability_decay_countdown(ability_name: str, mode: int, warning_stage: int) -> str | None:
    """Format a user-facing pre-decay warning message for OSD/log notifications."""
    if warning_stage <= 0:
        return None
    if mode == ABILITY_DECAY_MODE_TIMER:
        unit = "second" if warning_stage == 1 else "seconds"
        return f"Ability Decay: {ability_name} fades in {warning_stage} {unit}!"
    if mode == ABILITY_DECAY_MODE_TRANSITIONS:
        unit = "room transition" if warning_stage == 1 else "room transitions"
        return f"Ability Decay: {ability_name} fades in {warning_stage} {unit}!"
    return None


def format_ability_decay_pending(ability_name: str) -> str:
    """Format the message shown if decay reached 0 during a protected state (e.g. Mini tunnel)."""
    return f"Ability Decay: {ability_name} is ready to fade once safe!"


def format_ability_decay_expired(
    ability_name: str,
    reason: int,
    timer_seconds: int,
    transition_limit: int,
) -> str:
    """Format the user-facing notification explaining why an ability decayed."""
    if reason == ABILITY_DECAY_MODE_TIMER:
        return f"Ability Decay: Lost {ability_name} ({timer_seconds}s timer expired)."
    if reason == ABILITY_DECAY_MODE_TRANSITIONS:
        unit = "room transition" if transition_limit == 1 else "room transitions"
        return f"Ability Decay: Lost {ability_name} ({transition_limit} {unit} reached)."
    return f"Ability Decay: Lost {ability_name}."
