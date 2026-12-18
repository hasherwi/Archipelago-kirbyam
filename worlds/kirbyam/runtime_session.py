"""Bind one Kirby poll to the AP admission and the emulator it observed."""
import asyncio
from base64 import b64encode
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

from worlds import _bizhawk as bizhawk


def _socket_open(socket) -> bool:
    # Both flags are false during WebSocket CLOSING. Match CommonClient's
    # send eligibility so a silent no-op cannot look like a successful send.
    return bool(getattr(socket, "open", False) and not getattr(socket, "closed", True))


def _identity(ctx):
    return (getattr(ctx, "server_seed_name", None), getattr(ctx, "team", None), getattr(ctx, "slot", None))


@dataclass(frozen=True, eq=False)
class ConnectedSlot:
    """Immutable admission snapshot binding an AP WebSocket, seed/team/slot, auth, and slot_data."""

    socket: Any
    identity: tuple[str, int, int]
    auth: str
    slot_data: dict

    @classmethod
    def from_context(cls, ctx):
        """Construct a ``ConnectedSlot`` from *ctx* if socket and identity are valid, else ``None``."""
        socket = getattr(getattr(ctx, "server", None), "socket", None)
        seed, team, slot = _identity(ctx)
        auth = getattr(ctx, "auth", None)
        data = getattr(ctx, "slot_data", None)
        if (not _socket_open(socket)
                or not isinstance(seed, str) or not seed or type(team) is not int or type(slot) is not int
                or not isinstance(auth, str) or not auth or not isinstance(data, dict)
                or getattr(ctx, "connected_identity", None) != (seed, team, slot)):
            return None
        return cls(socket, (seed, team, slot), auth, data)

    def current(self, ctx):
        """Return True if *ctx* is still bound to this exact open socket and slot identity."""
        from worlds._bizhawk.context import AuthStatus

        # Stock server_auth can write PENDING after Connected while the Connect
        # write drains. Only this receipt, for this exact socket, can override it.
        return (getattr(ctx, "_kirby_connected_slot", None) is self
                and getattr(ctx, "auth_status", None) in (AuthStatus.AUTHENTICATED, AuthStatus.PENDING)
                and getattr(getattr(ctx, "server", None), "socket", None) is self.socket
                and _socket_open(self.socket)
                and getattr(ctx, "connected_identity", None) == self.identity == _identity(ctx)
                and getattr(ctx, "auth", None) == self.auth
                and getattr(ctx, "slot_data", None) is self.slot_data)


def admitted_slot(ctx) -> ConnectedSlot | None:
    """Return *ctx*'s active ``ConnectedSlot`` if it is still current, else ``None``."""
    slot = getattr(ctx, "_kirby_connected_slot", None)
    return slot if isinstance(slot, ConnectedSlot) and slot.current(ctx) else None


class PollExpired(asyncio.CancelledError):
    """Cancel the poll, not the task; also bypass best-effort display handlers."""


@dataclass(frozen=True, eq=False)
class RuntimePoll:
    """Per-iteration poll token fencing emulator I/O against slot/ROM/connector swaps."""

    ctx: Any
    slot: ConnectedSlot
    connector: Any
    streams: Any
    rom_guard: tuple[int, bytes, str] | None

    def current(self):
        """Return True if the slot admission, connector, and Lua stream remain unchanged."""
        return (self.slot.current(self.ctx) and self.ctx.bizhawk_ctx is self.connector
                and getattr(self.connector, "streams", None) is self.streams)

    def check(self):
        """Raise ``PollExpired`` if this poll snapshot has been invalidated."""
        if not self.current():
            raise PollExpired


# One watcher can call helpers shared with isolated protocol tests. Binding the
# poll here lets every awaited I/O check the same snapshot without threading
# optional identity parameters through the gameplay logic.
active_poll: ContextVar[RuntimePoll | None] = ContextVar("kirby_runtime_poll", default=None)


def bind_validated_rom(ctx, guard):
    """Only successful ROM validation promotes an admission to runtime I/O."""
    poll = active_poll.get()
    if poll is not None:
        poll.check()
        if poll.ctx is not ctx or b64encode(guard[1]).decode() != poll.slot.auth:
            raise PollExpired
        active_poll.set(replace(poll, rom_guard=guard))


class _PollLock:
    """Fence queued requests once they acquire the stock transport's lock."""

    def __init__(self, lock: asyncio.Lock, connector):
        self.lock = lock
        self.connector = connector

    async def __aenter__(self):
        await self.lock.acquire()
        try:
            _check(self.connector)
        except PollExpired:
            self.lock.release()
            raise

    async def __aexit__(self, *_):
        self.lock.release()


def bind_connector(connector):
    """Wrap *connector._lock* with ``_PollLock`` to fence queued I/O against stream swaps."""
    # The stock transport looks up streams inside this lock. Recheck on
    # acquisition so a request queued behind a different task cannot use a
    # replacement stream. Leave non-Kirby and handshake traffic unchanged.
    lock = getattr(connector, "_lock", None)
    if isinstance(lock, asyncio.Lock):
        connector._lock = _PollLock(lock, connector)


def _check(connector=None):
    poll = active_poll.get()
    if poll is not None:
        poll.check()
        if connector is not None and poll.connector is not connector:
            raise PollExpired
    return poll


def check_poll():
    """Raise ``PollExpired`` if an active poll has been invalidated."""
    _check()


def is_connector_reply_error(error: Exception) -> bool:
    """Recognize stock connector errors, not mixed failures or cancellation."""
    if isinstance(error, ExceptionGroup):
        return error.split(bizhawk.ConnectorError)[1] is None
    return isinstance(error, bizhawk.ConnectorError)


async def _request(connector, operation, *args):
    """Translate stock connector reply errors at the active poll boundary."""
    try:
        return await operation(connector, *args)
    except (bizhawk.ConnectorError, ExceptionGroup) as exc:
        if not is_connector_reply_error(exc):
            raise
        # Unit/protocol calls without a poll retain the stock reply contract.
        # An expired poll must take the quiet path, not log a connector fault.
        if _check(connector) is None:
            raise
        raise bizhawk.RequestFailedError("connector_request_error") from None


async def read(connector, requests):
    """Perform a poll-fenced emulator read, appending the ROM auth guard if bound."""
    poll = _check(connector)
    if poll is None or poll.rom_guard is None:
        result = await _request(connector, bizhawk.read, requests)
    else:
        address, expected, domain = poll.rom_guard
        # Append the ROM identity to the same transaction. This prevents a
        # swapped ROM's reads from changing pending state, even with no write.
        result = await _request(connector, bizhawk.read, [*requests, (address, len(expected), domain)])
        if len(result) != len(requests) + 1 or bytes(result[-1]) != expected:
            raise PollExpired
        result = result[:-1]
    _check(connector)
    return result


async def guarded_read(connector, requests, guards):
    """Perform a poll-fenced ``guarded_read`` prepending any active ROM auth guard."""
    poll = _check(connector)
    if poll is not None and poll.rom_guard is not None:
        guards = [poll.rom_guard, *guards]
    result = await _request(connector, bizhawk.guarded_read, requests, guards)
    _check(connector)
    if result is None and poll is not None and poll.rom_guard is not None:
        await read(connector, [])  # Distinguish a native memory race from a ROM swap.
    return result


async def guarded_write(connector, writes, guards):
    """Perform a poll-fenced ``guarded_write`` prepending any active ROM auth guard."""
    poll = _check(connector)
    if poll is not None and poll.rom_guard is not None:
        guards = [poll.rom_guard, *guards]
    result = await _request(connector, bizhawk.guarded_write, writes, guards)
    _check(connector)
    if result is False and poll is not None and poll.rom_guard is not None:
        await read(connector, [])
    return result


async def write(connector, writes):
    """Perform a poll-fenced emulator write guarded by the bound ROM auth token."""
    poll = _check(connector)
    if poll is not None and poll.rom_guard is not None:
        if not await guarded_write(connector, writes, []):
            raise PollExpired
    else:
        await _request(connector, bizhawk.write, writes)
        _check(connector)


async def display_message(connector, message):
    """Display an in-emulator OSD message guarded against mid-poll ROM swaps."""
    poll = _check(connector)
    if poll is None or poll.rom_guard is None:
        await _request(connector, bizhawk.display_message, message)
    else:
        address, expected, domain = poll.rom_guard
        response = await _request(connector, bizhawk.send_requests, [
            {"type": "GUARD", "address": address, "expected_data": b64encode(expected).decode(), "domain": domain},
            {"type": "DISPLAY_MESSAGE", "message": message},
        ])
        if len(response) != 2 or response[-1]["type"] != "DISPLAY_MESSAGE_RESPONSE":
            raise PollExpired
    _check(connector)


async def send_msgs(ctx, messages):
    """Re-verify the active ROM before sending AP packets to prevent cross-ROM leaks."""
    poll = _check()
    if poll is not None and poll.ctx is not ctx:
        raise PollExpired
    if poll is not None and poll.rom_guard is not None:
        # A ROM can change without the Lua socket changing. Never submit a
        # location/goal observed in the old ROM to this AP session.
        await read(poll.connector, [])
    await ctx.send_msgs(messages)
    _check()
