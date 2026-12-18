"""Runtime helpers and Archipelago client protocol for Optional Mini-Boss Defeat Checks (#1149)."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, cast

from . import runtime_session as runtime
from .copy_room_protocol import (
    COPY_ROOM_CONTEXT_ADDRESS,
    copy_room_slot_version,
    decode_copy_room_snapshot,
    rom_auth_token_offset,
)
from .goal_game_protocol import GOAL_RECORD_ADDRESS
from .rom_profile import DEFAULT_ROM_PROFILE

MINIBOSS_MANIFEST_PATH = Path(__file__).with_name("data") / "miniboss_manifest.json"
MINIBOSS_LOCATION_ID_BASE = 3960800
MINIBOSS_COUNT = 34

MINIBOSS_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("miniboss_config")
MINIBOSS_CONFIG_OFF_WORD = 0x4D423100
MINIBOSS_CONFIG_ON_WORD = 0x4D423101
MINIBOSS_CONFIG_OFF = MINIBOSS_CONFIG_OFF_WORD.to_bytes(4, "little")
MINIBOSS_CONFIG_ON = MINIBOSS_CONFIG_ON_WORD.to_bytes(4, "little")

MINIBOSS_FLAGS_ADDRESS = DEFAULT_ROM_PROFILE.ewram_addr("world_props_miniboss_flags")
MINIBOSS_FLAGS_SIZE = 8
MINIBOSS_FLAGS_HI_TAG = 0x4D420000
MINIBOSS_FLAGS_HI_SLOT_SHIFT = 8
MINIBOSS_FLAGS_HI_BITS = 0x00000003


@dataclass(frozen=True)
class MinibossEncounter:
    """Static definition of one eligible Adventure mini-boss check (#1149)."""

    bit_index: int
    location_id: int
    location_key: str
    label: str
    parent_region: str
    native_room: int
    state_bank: int
    state_bit: int
    species_id: int
    species_name: str
    is_goal_room: bool


def load_miniboss_manifest(path: Path = MINIBOSS_MANIFEST_PATH) -> tuple[MinibossEncounter, ...]:
    """Load the deterministic 34-entry mini-boss encounter manifest."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("schema_version") != 1:
        raise ValueError(f"Unsupported miniboss manifest schema_version: {raw.get('schema_version')!r}")
    entries = tuple(
        MinibossEncounter(
            bit_index=int(entry["bit_index"]),
            location_id=int(entry["location_id"]),
            location_key=str(entry["location_key"]),
            label=str(entry["label"]),
            parent_region=str(entry["parent_region"]),
            native_room=int(entry["native_room"]),
            state_bank=int(entry["state_bank"]),
            state_bit=int(entry["state_bit"]),
            species_id=int(entry["species_id"]),
            species_name=str(entry["species_name"]),
            is_goal_room=bool(entry["is_goal_room"]),
        )
        for entry in raw["entries"]
    )
    if len(entries) != MINIBOSS_COUNT:
        raise ValueError(f"Expected {MINIBOSS_COUNT} miniboss entries, got {len(entries)}")
    return entries


def miniboss_checks_enabled(world_or_slot: Any) -> bool:
    """Resolve whether ``miniboss_checks`` is active on *world* or *slot_data*."""
    if isinstance(world_or_slot, dict):
        slot = cast(dict[str, Any], world_or_slot)
        return bool(slot.get("miniboss_checks", False))
    options = getattr(world_or_slot, "options", None)
    if options is None:
        return False
    opt = getattr(options, "miniboss_checks", False)
    return bool(getattr(opt, "value", opt))


def miniboss_config_bytes(enabled: bool) -> bytes:
    """Encode the immutable ROM config word for ``gApMinibossConfig``."""
    return MINIBOSS_CONFIG_ON if enabled else MINIBOSS_CONFIG_OFF


def decode_miniboss_flags(raw_flags: bytes, slot: int) -> set[int] | None:
    """Decode authenticated ``WORLD[16..17]`` mini-boss defeat bits into location IDs."""
    if len(raw_flags) != MINIBOSS_FLAGS_SIZE or not 0 <= slot <= 2:
        return None
    lo = int.from_bytes(raw_flags[:4], "little")
    hi = int.from_bytes(raw_flags[4:8], "little")
    if lo == 0 and hi == 0:
        return set()
    expected_tag = MINIBOSS_FLAGS_HI_TAG | (slot << MINIBOSS_FLAGS_HI_SLOT_SHIFT)
    if (hi & ~MINIBOSS_FLAGS_HI_BITS) != expected_tag:
        return None
    checks: set[int] = set()
    for bit in range(32):
        if lo & (1 << bit):
            checks.add(MINIBOSS_LOCATION_ID_BASE + bit)
    hi_bits = hi & MINIBOSS_FLAGS_HI_BITS
    for offset in range(MINIBOSS_COUNT - 32):
        if hi_bits & (1 << offset):
            checks.add(MINIBOSS_LOCATION_ID_BASE + 32 + offset)
    return checks


def _miniboss_session(ctx: Any) -> tuple[Any, ...]:
    server = getattr(ctx, "server", None)
    return (
        getattr(ctx, "server_seed_name", None),
        ctx.auth,
        getattr(ctx, "team", None),
        getattr(ctx, "slot", None),
        server,
        getattr(server, "socket", None),
        ctx.bizhawk_ctx,
    )


async def poll_miniboss_checks(ctx: Any) -> set[int] | None:
    """Read, fence-validate, and submit cleared mini-boss checks from ``WORLD[16..17]``."""
    raw_slot = getattr(ctx, "slot_data", None)
    if not isinstance(raw_slot, dict):
        return None
    slot = cast(dict[str, Any], raw_slot)
    if slot.get("miniboss_checks") is not True:
        return None
    copy_room_slot_version(slot)
    session = _miniboss_session(ctx)
    server = getattr(ctx, "server", None)
    socket = getattr(server, "socket", None)
    if socket is None or getattr(socket, "closed", True):
        return None
    try:
        auth = base64.b64decode(ctx.auth, validate=True)
    except (ValueError, TypeError):
        return None
    if len(auth) != 16:
        return None
    auth_offset = rom_auth_token_offset(ctx)
    raw = cast(list[bytes], list(await runtime.read(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_CONTEXT_ADDRESS, 36, "System Bus"),
        (GOAL_RECORD_ADDRESS, 20, "System Bus"),
        (MINIBOSS_FLAGS_ADDRESS, MINIBOSS_FLAGS_SIZE, "System Bus"),
        (auth_offset, 16, "ROM"),
    ])))
    fence = cast(list[bytes], list(await runtime.read(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_CONTEXT_ADDRESS, 12, "System Bus"),
        (GOAL_RECORD_ADDRESS, 20, "System Bus"),
        (MINIBOSS_FLAGS_ADDRESS, MINIBOSS_FLAGS_SIZE, "System Bus"),
        (auth_offset, 16, "ROM"),
    ])))
    if (
        session != _miniboss_session(ctx)
        or getattr(ctx, "slot_data", None) is not slot
        or getattr(ctx, "server", None) is not server
        or getattr(server, "socket", None) is not socket
        or getattr(socket, "closed", True)
        or len(raw) != 4
        or len(fence) != 4
        or bytes(raw[3]) != auth
        or bytes(fence[3]) != auth
        or bytes(raw[1]) != bytes(fence[1])
        or bytes(raw[2]) != bytes(fence[2])
    ):
        return None
    snapshot = decode_copy_room_snapshot(bytes(raw[0]), bytes(fence[0]))
    record = bytes(raw[1])
    if snapshot is None or len(record) != 20 or record[:16] != auth:
        return None
    record_flags = int.from_bytes(record[16:], "little")
    if record_flags & ~0x3FFFF != 0x43540000:
        return None
    checks = decode_miniboss_flags(bytes(raw[2]), snapshot.slot)
    if checks is None:
        return None
    missing = sorted(checks & set(ctx.missing_locations) - set(ctx.checked_locations))
    if missing:
        await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing}])  # type: ignore[no-untyped-call]
    return checks
