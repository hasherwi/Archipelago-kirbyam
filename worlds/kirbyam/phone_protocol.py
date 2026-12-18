"""Phone receipt transport for current seeds.

Ownership shares the authenticated native-file record with Copy Room, but has
its own request queue. Empty histories cannot revoke either item.
"""
import base64
from typing import Any, Callable

from . import runtime_session as runtime
from .data import data
from .copy_room_protocol import (
    COPY_ROOM_CONTEXT_ADDRESS, _session, copy_room_slot_version, decode_copy_room_snapshot, rom_auth_token_offset,
)
from .rom_profile import DEFAULT_ROM_PROFILE

PHONE_ITEM_ID = data.item_key_to_id["PROGRESSIVE_CELL_BATTERY"]
PHONE_ITEM_LABEL = data.items[PHONE_ITEM_ID].label
PHONE_PROTOCOL_VERSION = 2
PHONE_MAX_BATTERY_CAPACITY = 3
PHONE_CONFIG_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("phone_config")
PHONE_CONFIG_BUS_ADDRESS = DEFAULT_ROM_PROFILE.extension_addr("phone_config")
PHONE_MARKER = b"APPHN01\0"
PHONE_ENABLED_CONFIG = PHONE_MARKER + b"\1\0\0\0"
PHONE_DISABLED_CONFIG = PHONE_MARKER + bytes(4)
PHONE_CONFIG_FILE = "phone_config.bin"
PHONE_CONTEXT_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("phone_context")
PHONE_REQUEST_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("phone_request")
PHONE_COOKIE = 0x50484E31


def validate_phone_patch_intent(raw: bytes) -> bytes:
    """The base artifact is disabled; the final seed must always enable Phone."""
    if type(raw) is not bytes or raw != PHONE_ENABLED_CONFIG:
        raise ValueError("invalid Phone patch intent; regenerate the seed")
    return raw


def phone_slot_version(slot: dict[str, Any]) -> int:
    """Validate Phone and underlying Copy Room protocol versions from *slot*."""
    version = slot.get("phone_protocol_version")
    if type(version) is not int or version != PHONE_PROTOCOL_VERSION:
        raise ValueError("unsupported Phone protocol; regenerate seed and patch")
    copy_room_slot_version(slot)
    return version


def validate_phone_pairing(slot: dict[str, Any], config: bytes) -> int:
    """Require the enabled Phone configuration for this seed."""
    version = phone_slot_version(slot)
    if len(config) != 12:
        raise ValueError("truncated Phone configuration")
    if config != PHONE_ENABLED_CONFIG:
        raise ValueError("ROM and slot Phone versions differ")
    return version


def _resolved_starting_battery_level(slot: dict[str, Any]) -> int:
    owned = slot.get("starting_phone_access", False)
    if type(owned) is not bool:
        raise ValueError("invalid starting Phone ownership")
    if "starting_battery_capacity" in slot:
        raw_cap = slot["starting_battery_capacity"]
        if type(raw_cap) is not int or not 0 <= raw_cap <= PHONE_MAX_BATTERY_CAPACITY:
            raise ValueError("invalid starting battery capacity")
        if (raw_cap >= 1) != owned:
            raise ValueError("inconsistent starting Phone ownership")
        return raw_cap
    return 1 if owned else 0


async def sync_phone_ownership(ctx: Any, history_ready: Callable[[Any], bool]) -> bool:
    """Grant Phone and Progressive Cell Battery capacity only after complete history, ROM identity, and fencing."""
    slot = getattr(ctx, "slot_data", {})
    if not history_ready(ctx):
        return False
    phone_slot_version(slot)
    # Keep the scalar authorization fields as well as the dictionary identity:
    # a pending connector read can outlive an in-place capability update.
    # The sentinel distinguishes absent optional fields from explicit None.
    missing = object()
    grant_config = {key: slot.get(key, missing) for key in (
        "phone_protocol_version", "copy_ability_room_protocol_version",
        "shared_save_protocol_version", "starting_phone_access",
        "starting_battery_capacity",
    )}
    session = _session(ctx)
    items = tuple(ctx.items_received)
    starting_cap = _resolved_starting_battery_level(slot)
    received_count = sum(1 for item in items if getattr(item, "item", None) == PHONE_ITEM_ID)
    target_level = min(PHONE_MAX_BATTERY_CAPACITY, max(starting_cap, received_count))
    if target_level <= 0:
        return False
    try:
        auth = base64.b64decode(ctx.auth, validate=True)
    except (ValueError, TypeError):
        return False
    if len(auth) != 16:
        return False
    auth_offset = rom_auth_token_offset(ctx)
    reads = [(COPY_ROOM_CONTEXT_ADDRESS, 36, "System Bus"),
             (PHONE_CONTEXT_ADDRESS, 16, "System Bus"),
             (auth_offset, 16, "ROM"), (PHONE_CONFIG_OFFSET, 12, "ROM")]
    raw = await runtime.read(ctx.bizhawk_ctx, reads)  # type: ignore[no-untyped-call]
    fence = await runtime.read(  # type: ignore[no-untyped-call]
        ctx.bizhawk_ctx, [(COPY_ROOM_CONTEXT_ADDRESS, 12, "System Bus"), *reads[1:]])
    if (session != _session(ctx) or ctx.slot_data is not slot or not history_ready(ctx)
            or any(type(slot.get(key, missing)) is not type(value) or slot.get(key, missing) != value
                   for key, value in grant_config.items())
            or tuple(ctx.items_received) != items or len(raw) != 4 or len(fence) != 4
            or bytes(raw[2]) != auth or bytes(fence[2]) != auth
            or bytes(raw[3]) != PHONE_ENABLED_CONFIG or bytes(fence[3]) != PHONE_ENABLED_CONFIG
            or bytes(raw[1]) != bytes(fence[1]) or len(raw[1]) != 16):
        return False
    snapshot = decode_copy_room_snapshot(bytes(raw[0]), bytes(fence[0]))
    epoch, native_slot, saved, cookie = (int.from_bytes(raw[1][i:i + 4], "little") for i in range(0, 16, 4))
    if (snapshot is None or epoch != snapshot.epoch or native_slot != snapshot.slot
            or saved not in (0, 1, 2, 3) or cookie != PHONE_COOKIE):
        return False
    if saved >= target_level:
        return True
    return bool(await runtime.guarded_write(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (PHONE_REQUEST_ADDRESS + 4, target_level.to_bytes(4, "little"), "System Bus"),
        (PHONE_REQUEST_ADDRESS, epoch.to_bytes(4, "little"), "System Bus"),
    ], [
        (COPY_ROOM_CONTEXT_ADDRESS, bytes(fence[0]), "System Bus"),
        (PHONE_CONTEXT_ADDRESS, bytes(fence[1]), "System Bus"),
        (auth_offset, auth, "ROM"), (PHONE_CONFIG_OFFSET, PHONE_ENABLED_CONFIG, "ROM"),
    ]))
