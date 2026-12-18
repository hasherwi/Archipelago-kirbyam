"""Seed-authenticated Copy Room ownership on the native three-file save layout."""
import base64
from dataclasses import dataclass
from typing import Any, Callable

from . import runtime_session as runtime
from .data import data
from .rom_profile import DEFAULT_ROM_PROFILE, active_rom_profile

COPY_ROOM_ITEM_ID = data.item_key_to_id["COPY_ABILITY_ROOM_ACCESS"]
COPY_ROOM_ITEM_LABEL = data.items[COPY_ROOM_ITEM_ID].label
COPY_ROOM_PROTOCOL_VERSION = 2
COPY_ROOM_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("copy_room_info")
COPY_ROOM_MARKER = b"APCPY04\0"
COPY_ROOM_CONTEXT_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("copy_room_context")
COPY_ROOM_REQUEST_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("copy_room_request")
PROGRESS_RESTORE_ADDRESS = DEFAULT_ROM_PROFILE.transport_addr("progress_restore")
AUTH_TOKEN_OFFSET = DEFAULT_ROM_PROFILE.linker.auth_token_offset


def rom_auth_token_offset(ctx: Any = None) -> int:
    """Return the 16-byte ROM auth token file offset for the session's ROM region."""
    profile = active_rom_profile(ctx)
    if profile.base_region == DEFAULT_ROM_PROFILE.region:
        return AUTH_TOKEN_OFFSET
    return profile.linker.auth_token_offset


def copy_room_slot_version(slot: dict[str, Any]) -> int:
    """Validate and return the required Copy Room protocol version from *slot*."""
    version = slot.get("copy_ability_room_protocol_version")
    if type(version) is not int or version != COPY_ROOM_PROTOCOL_VERSION:
        raise ValueError("unsupported Copy Ability Room protocol; regenerate seed and patch")
    if "shared_save_protocol_version" in slot:
        raise ValueError("Copy Ability Room protocol requires the native save layout")
    return version


@dataclass(frozen=True)
class CopyRoomSnapshot:
    """Fenced snapshot of native Copy Room ownership and dirty state from WRAM."""

    epoch: int
    slot: int
    owned: bool
    dirty: bool


def decode_copy_room_snapshot(raw: bytes, fence: bytes) -> CopyRoomSnapshot | None:
    """Decode and fence-validate a 36-byte Copy Room context read against a 12-byte fence."""
    if len(raw) != 36 or len(fence) != 12 or raw[:12] != fence:
        return None
    epoch, serial, slot, dirty, loaded_slot, task, owned, cookie, _retry = (
        int.from_bytes(raw[i:i+4], "little") for i in range(0, 36, 4)
    )
    if (not epoch or epoch != serial or slot > 2 or loaded_slot != slot
            or dirty not in (0, 1) or owned not in (0, 1) or cookie != 0x43504332
            or not 0x03000000 <= task <= 0x03007FEC or task & 3):
        return None
    return CopyRoomSnapshot(epoch, slot, bool(owned), bool(dirty))


def _session(ctx: Any) -> tuple[Any, ...]:
    return (getattr(ctx, "server_seed_name", None), ctx.auth,
            getattr(ctx, "team", None), getattr(ctx, "slot", None),
            getattr(ctx, "server", None), getattr(getattr(ctx, "server", None), "socket", None),
            ctx.bizhawk_ctx)


async def sync_copy_room_ownership(ctx: Any, history_ready: Callable[[Any], bool]) -> bool:
    """Grant permanently within the authenticated native file; never revoke."""
    slot = getattr(ctx, "slot_data", {})
    if not history_ready(ctx):
        return False
    copy_room_slot_version(slot)
    # Fence scalar authorization too: slot dictionaries can change in place
    # while either connector read is pending. Types distinguish bool/int aliases;
    # the sentinel distinguishes absent optional fields from explicit None.
    missing = object()
    grant_config = {key: slot.get(key, missing) for key in (
        "copy_ability_room_protocol_version", "shared_save_protocol_version",
        "starting_copy_ability_room_access",
    )}
    session = _session(ctx)
    items = tuple(ctx.items_received)
    owned = slot.get("starting_copy_ability_room_access", False)
    if type(owned) is not bool:
        raise ValueError("invalid starting Copy Ability Room ownership")
    owned = owned or any(getattr(item, "item", None) == COPY_ROOM_ITEM_ID for item in items)
    if not owned:
        return False  # No grant evidence. Preserve saved ownership, including offline grants.
    try:
        auth = base64.b64decode(ctx.auth, validate=True)
    except (ValueError, TypeError):
        return False
    if len(auth) != 16:
        return False
    auth_offset = rom_auth_token_offset(ctx)
    raw = await runtime.read(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_CONTEXT_ADDRESS, 36, "System Bus"), (auth_offset, 16, "ROM")])
    fence = await runtime.read(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_CONTEXT_ADDRESS, 12, "System Bus"), (auth_offset, 16, "ROM")])
    if (session != _session(ctx) or ctx.slot_data is not slot or not history_ready(ctx)
            or any(type(slot.get(key, missing)) is not type(value) or slot.get(key, missing) != value
                   for key, value in grant_config.items())
            or tuple(ctx.items_received) != items or len(raw) != 2 or len(fence) != 2
            or bytes(raw[1]) != auth or bytes(fence[1]) != auth):
        return False
    snapshot = decode_copy_room_snapshot(bytes(raw[0]), bytes(fence[0]))
    if snapshot is None:
        return False
    if snapshot.owned:
        return True
    # The native handler checks the epoch, selected/loaded file, live task and
    # saved seed identity again. Publish request epoch last, never write WORLD.
    return bool(await runtime.guarded_write(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_REQUEST_ADDRESS + 4, (1).to_bytes(4, "little"), "System Bus"),
        (COPY_ROOM_REQUEST_ADDRESS, snapshot.epoch.to_bytes(4, "little"), "System Bus"),
    ], [
        (COPY_ROOM_CONTEXT_ADDRESS, bytes(fence[0]), "System Bus"),
        (auth_offset, auth, "ROM"),
    ]))
