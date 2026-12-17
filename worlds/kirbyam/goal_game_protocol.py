"""Goal Game completion flags in the authenticated native three-file save."""
import base64
from typing import Any

from . import runtime_session as runtime
from .copy_room_protocol import (
    COPY_ROOM_CONTEXT_ADDRESS, _session, copy_room_slot_version, decode_copy_room_snapshot, rom_auth_token_offset,
)
from .rom_profile import DEFAULT_ROM_PROFILE

GOAL_PROTOCOL_VERSION = 3
GOAL_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("goal_info")
GOAL_MARKER = b'APGOAL3\0'
GOAL_LOCATION_BASE = 3960700
GOAL_RECORD_ADDRESS = DEFAULT_ROM_PROFILE.ewram_addr("world_props_auth_record")


def goal_slot_version(slot: dict[str, Any]) -> int:
    """Validate Goal Game and underlying Copy Room protocol versions from *slot*."""
    version = slot.get('goal_game_protocol_version')
    if type(version) is not int or version != GOAL_PROTOCOL_VERSION:
        raise ValueError('unsupported Goal Game protocol; regenerate seed and patch')
    copy_room_slot_version(slot)
    return version


async def poll_goal_games(ctx: Any) -> set[int] | None:
    """Read, fence-validate, and submit cleared Goal Game room checks from WRAM."""
    slot = getattr(ctx, 'slot_data', None)
    if not isinstance(slot, dict):
        return None
    goal_slot_version(slot)
    session = _session(ctx)
    server = getattr(ctx, 'server', None)
    socket = getattr(server, 'socket', None)
    if socket is None or getattr(socket, 'closed', True):
        return None
    try:
        auth = base64.b64decode(ctx.auth, validate=True)
    except (ValueError, TypeError):
        return None
    if len(auth) != 16:
        return None
    auth_offset = rom_auth_token_offset(ctx)
    raw = await runtime.read(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_CONTEXT_ADDRESS, 36, 'System Bus'),
        (GOAL_RECORD_ADDRESS, 20, 'System Bus'), (auth_offset, 16, 'ROM'),
    ])
    fence = await runtime.read(ctx.bizhawk_ctx, [  # type: ignore[no-untyped-call]
        (COPY_ROOM_CONTEXT_ADDRESS, 12, 'System Bus'),
        (GOAL_RECORD_ADDRESS, 20, 'System Bus'), (auth_offset, 16, 'ROM'),
    ])
    if (session != _session(ctx) or ctx.slot_data is not slot
            or getattr(ctx, "server", None) is not server
            or getattr(server, "socket", None) is not socket
            or getattr(socket, 'closed', True) or len(raw) != 3 or len(fence) != 3
            or bytes(raw[2]) != auth or bytes(fence[2]) != auth
            or bytes(raw[1]) != bytes(fence[1])):
        return None
    snapshot = decode_copy_room_snapshot(bytes(raw[0]), bytes(fence[0]))
    record = bytes(raw[1])
    if snapshot is None or len(record) != 20 or record[:16] != auth:
        return None
    flags = int.from_bytes(record[16:], 'little')
    if flags & ~0x3FFFF != 0x43540000:
        return None
    bits = (flags >> 2) & 0xFFFF
    # Re-read persistent flags on each connection; never retain a RAM-derived queue.
    checks = {GOAL_LOCATION_BASE + bit for bit in range(16) if bits & (1 << bit)}
    missing = sorted(checks & set(ctx.missing_locations) - set(ctx.checked_locations))
    if missing:
        await runtime.send_msgs(ctx, [{'cmd': 'LocationChecks', 'locations': missing}])  # type: ignore[no-untyped-call]
    return checks
