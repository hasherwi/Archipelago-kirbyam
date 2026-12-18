"""Localhost-only RetroArch (mGBA core) UDP transport implementing BizHawkContext."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import json
import re
import time
from typing import Any, cast
from typing_extensions import override

from worlds._bizhawk import (
    BizHawkContext,
    ConnectionStatus,
    ConnectorError,
    NotConnectedError,
    RequestFailedError,
)

RETROARCH_LOOPBACK_HOST = "127.0.0.1"
DEFAULT_RETROARCH_PORT = 55355
SUPPORTED_RETROARCH_CORES = frozenset({"mGBA"})
MAX_READ_CHUNK_BYTES = 1024
# RetroArch's ~2 KB UDP command buffer truncates 1024-byte writes to ~674 bytes.
MAX_WRITE_CHUNK_BYTES = 256
MAX_OSD_MESSAGE_CHARS = 200

GBA_ROM_BUS_BASE = 0x08000000
GBA_ROM_MAX_SIZE = 0x02000000
GBA_SYSTEM_BUS_MAX = 0x10000000

# (bus_base, max_size, readonly)
_DOMAIN_SPECS: dict[str, tuple[int, int, bool]] = {
    "ROM": (GBA_ROM_BUS_BASE, GBA_ROM_MAX_SIZE, True),
    "System Bus": (0x00000000, GBA_SYSTEM_BUS_MAX, False),
    "EWRAM": (0x02000000, 0x00040000, False),
    "IWRAM": (0x03000000, 0x00008000, False),
    "SRAM": (0x0E000000, 0x00010000, False),
}

_CRC32_PATTERN = re.compile(r"^[0-9a-fA-F]+$")
_VALID_ACTIVE_STATES = frozenset({"PLAYING", "PAUSED"})
_PAUSE_POLL_INTERVAL_SECONDS = 0.01
_PAUSE_CONFIRM_TIMEOUT_SECONDS = 0.25
_RESUME_CONFIRM_TIMEOUT_SECONDS = 0.20


@dataclass(frozen=True)
class RetroArchStatus:
    """Parsed reply from RetroArch's ``GET_STATUS`` UDP network command."""

    state: str
    core: str | None
    rom_name: str | None
    crc32: str | None


def validate_retroarch_port(port: int) -> int:
    """Validate a RetroArch UDP network command port number."""
    if isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError(f"RetroArch port must be between 1 and 65535, got {port!r}")
    return port


def parse_retroarch_status(reply: str) -> RetroArchStatus:
    """Parse a ``GET_STATUS`` response line into a ``RetroArchStatus`` record."""
    text = reply.strip()
    if not text.startswith("GET_STATUS "):
        raise RequestFailedError(f"Unexpected RetroArch status reply: {text!r}")
    body = text[len("GET_STATUS "):].strip()
    if body == "CONTENTLESS":
        return RetroArchStatus("CONTENTLESS", None, None, None)

    parts = body.split(" ", 1)
    if len(parts) != 2 or parts[0] not in _VALID_ACTIVE_STATES:
        raise RequestFailedError(f"Malformed RetroArch status reply: {text!r}")
    state, payload = parts[0], parts[1]

    if "," not in payload or ",crc32=" not in payload:
        raise RequestFailedError(f"Malformed RetroArch content metadata: {text!r}")
    core, rest = payload.split(",", 1)
    rom_name, crc32_raw = rest.rsplit(",crc32=", 1)
    crc32_clean = crc32_raw.strip().lower()
    if not core.strip() or not _CRC32_PATTERN.fullmatch(crc32_clean):
        raise RequestFailedError(f"Malformed RetroArch core/CRC32 metadata: {text!r}")
    return RetroArchStatus(state, core.strip(), rom_name, crc32_clean)


def translate_domain_address(domain: str, address: int, size: int, *, write: bool = False) -> int:
    """Translate a BizHawk-style ``(domain, address)`` pair to a GBA System Bus address."""
    spec = _DOMAIN_SPECS.get(domain)
    if spec is None:
        raise ConnectorError(f"Unsupported GBA memory domain: {domain!r}")
    if size < 0 or address < 0:
        raise ConnectorError(f"Negative memory offset or size: domain={domain!r} addr={address:#x} size={size}")
    bus_base, max_size, readonly = spec
    if write and readonly:
        raise ConnectorError(f"Memory domain {domain!r} is read-only")
    if address + size > max_size:
        raise ConnectorError(
            f"Address out of range for {domain!r}: {address:#x}+{size} > {max_size:#x}"
        )
    return bus_base + address


def parse_read_memory_reply(reply: str, expected_addr: int, expected_size: int) -> bytes:
    """Parse a ``READ_CORE_MEMORY`` response and validate address, errors, and length."""
    tokens = reply.strip().split()
    if len(tokens) < 2 or tokens[0] != "READ_CORE_MEMORY":
        raise ConnectorError(f"Malformed READ_CORE_MEMORY reply: {reply.strip()!r}")
    try:
        reply_addr = int(tokens[1], 16)
    except ValueError as exc:
        raise ConnectorError(f"Invalid READ_CORE_MEMORY address token: {tokens[1]!r}") from exc
    if reply_addr != expected_addr:
        raise ConnectorError(
            f"Mismatched READ_CORE_MEMORY address: expected {expected_addr:#x}, got {reply_addr:#x}"
        )
    if len(tokens) >= 3 and tokens[2] == "-1":
        detail = " ".join(tokens[3:]).strip() or "READ_CORE_MEMORY failed"
        raise ConnectorError(detail)
    raw_tokens = tokens[2:]
    try:
        data = bytes(int(tok, 16) for tok in raw_tokens)
    except ValueError as exc:
        raise ConnectorError(f"Invalid byte token in READ_CORE_MEMORY reply: {reply.strip()!r}") from exc
    if len(data) != expected_size:
        raise ConnectorError(
            f"Short READ_CORE_MEMORY reply at {expected_addr:#x}: expected {expected_size} bytes, got {len(data)}"
        )
    return data


def parse_write_memory_reply(reply: str, expected_addr: int, expected_size: int) -> None:
    """Parse a ``WRITE_CORE_MEMORY`` response and enforce exact byte write count."""
    tokens = reply.strip().split()
    if len(tokens) < 3 or tokens[0] != "WRITE_CORE_MEMORY":
        raise ConnectorError(f"Malformed WRITE_CORE_MEMORY reply: {reply.strip()!r}")
    try:
        reply_addr = int(tokens[1], 16)
    except ValueError as exc:
        raise ConnectorError(f"Invalid WRITE_CORE_MEMORY address token: {tokens[1]!r}") from exc
    if reply_addr != expected_addr:
        raise ConnectorError(
            f"Mismatched WRITE_CORE_MEMORY address: expected {expected_addr:#x}, got {reply_addr:#x}"
        )
    if tokens[2] == "-1":
        detail = " ".join(tokens[3:]).strip() or "WRITE_CORE_MEMORY failed"
        raise ConnectorError(detail)
    try:
        written = int(tokens[2], 10)
    except ValueError as exc:
        raise ConnectorError(f"Invalid WRITE_CORE_MEMORY count: {tokens[2]!r}") from exc
    if written != expected_size:
        raise ConnectorError(
            f"Short WRITE_CORE_MEMORY at {expected_addr:#x}: wrote {written} of {expected_size} bytes"
        )


def sanitize_osd_message(message: str) -> str:
    """Strip control characters and clamp length so ``SHOW_MSG`` cannot inject UDP commands."""
    cleaned = "".join(" " if ord(ch) < 0x20 or ord(ch) == 0x7F else ch for ch in message)
    collapsed = " ".join(cleaned.split())
    return collapsed[:MAX_OSD_MESSAGE_CHARS]


class _RetroArchUdpProtocol(asyncio.DatagramProtocol):
    """Asyncio datagram receiver queueing replies and surfacing socket errors promptly."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes | Exception] = asyncio.Queue()
        self.transport: asyncio.DatagramTransport | None = None

    @override
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    @override
    def datagram_received(self, data: bytes, addr: tuple[str, int] | Any) -> None:
        del addr
        self.queue.put_nowait(data)

    @override
    def error_received(self, exc: Exception) -> None:
        self.queue.put_nowait(exc)

    @override
    def connection_lost(self, exc: Exception | None) -> None:
        if exc is not None:
            self.queue.put_nowait(exc)


class _RetroArchSessionReader:
    """Sentinel stream reader object distinguishing each active UDP connection."""


class _RetroArchSessionWriter:
    """Sentinel stream writer whose ``close()`` delegates to ``KirbyRetroArchTransport.close_session()``."""

    def __init__(self, owner: KirbyRetroArchTransport) -> None:
        self._owner = owner

    def close(self) -> None:
        self._owner.close_session()


class KirbyRetroArchTransport(BizHawkContext):
    """Localhost-only UDP ``BizHawkContext`` adapter for RetroArch's ``mGBA`` libretro core."""

    def __init__(self, port: int = DEFAULT_RETROARCH_PORT, *, timeout: float = 1.0) -> None:
        super().__init__()
        self.host = RETROARCH_LOOPBACK_HOST
        self.port = validate_retroarch_port(port)
        self.timeout = float(timeout)
        self.retroarch_version: str | None = None
        self._active_rom_key: str | None = None
        self._lock_depth: int = 0
        self._lock_paused: bool = False
        self._udp_transport: asyncio.DatagramTransport | None = None
        self._udp_protocol: _RetroArchUdpProtocol | None = None

    def close_session(self) -> None:
        """Close the UDP endpoint and reset session state (safe to call repeatedly)."""
        if self._udp_transport is not None:
            self._udp_transport.close()
        self._udp_transport = None
        self._udp_protocol = None
        self.streams = None
        self.connection_status = ConnectionStatus.NOT_CONNECTED
        self.retroarch_version = None
        self._active_rom_key = None
        self._lock_depth = 0
        self._lock_paused = False

    async def connect(self) -> bool:
        """Open a loopback UDP socket to RetroArch and verify ``VERSION``."""
        async with self._lock:
            self.close_session()
            loop = asyncio.get_running_loop()
            try:
                transport, protocol = await loop.create_datagram_endpoint(
                    _RetroArchUdpProtocol,
                    remote_addr=(self.host, self.port),
                )
                self._udp_transport = transport
                self._udp_protocol = protocol
                version = (await self._udp_command("VERSION")).strip()
                if not version:
                    raise RequestFailedError("RetroArch returned an empty VERSION reply")
                self.retroarch_version = version
                self.streams = cast(Any, (_RetroArchSessionReader(), _RetroArchSessionWriter(self)))
                self.connection_status = ConnectionStatus.CONNECTED
                return True
            except (OSError, RequestFailedError):
                self.close_session()
                return False

    def _drain_rx(self) -> None:
        if self._udp_protocol is None:
            return
        while not self._udp_protocol.queue.empty():
            self._udp_protocol.queue.get_nowait()

    async def _udp_command(self, command: str, expected_prefix: str | None = None) -> str:
        if self._udp_transport is None or self._udp_protocol is None:
            self.close_session()
            raise NotConnectedError("Not connected to RetroArch network command port")
        self._drain_rx()
        try:
            self._udp_transport.sendto(command.encode("ascii") + b"\n")
        except OSError as exc:
            self.close_session()
            raise RequestFailedError(f"RetroArch UDP send failed: {exc}") from exc

        for _ in range(4):
            try:
                item = await asyncio.wait_for(self._udp_protocol.queue.get(), timeout=self.timeout)
            except asyncio.TimeoutError as exc:
                self.close_session()
                raise RequestFailedError("RetroArch network command timed out") from exc
            if isinstance(item, Exception):
                self.close_session()
                raise RequestFailedError(f"RetroArch UDP socket error: {item}") from item
            text = item.decode("utf-8", errors="replace")
            if expected_prefix is None or text.lstrip().startswith(expected_prefix):
                return text

        self.close_session()
        raise RequestFailedError(f"RetroArch returned mismatched reply for {expected_prefix!r}")

    def _udp_fire_and_forget(self, command: str) -> None:
        if self._udp_transport is None:
            self.close_session()
            raise NotConnectedError("Not connected to RetroArch network command port")
        try:
            self._udp_transport.sendto(command.encode("ascii") + b"\n")
        except OSError as exc:
            self.close_session()
            raise RequestFailedError(f"RetroArch UDP send failed: {exc}") from exc

    async def _get_status(self) -> RetroArchStatus:
        return parse_retroarch_status(await self._udp_command("GET_STATUS", "GET_STATUS "))

    async def _require_supported_status(self) -> RetroArchStatus:
        status = await self._get_status()
        if status.state == "CONTENTLESS":
            raise RequestFailedError("RetroArch has no ROM loaded")
        if status.core not in SUPPORTED_RETROARCH_CORES:
            raise RequestFailedError(
                f"Unsupported RetroArch core '{status.core}'; load the mGBA core"
            )
        if not status.crc32:
            raise RequestFailedError("RetroArch did not report a ROM CRC32")
        return status

    async def _read_bus(self, bus_addr: int, size: int) -> bytes:
        if size == 0:
            return b""
        out = bytearray()
        offset = 0
        while offset < size:
            chunk = min(MAX_READ_CHUNK_BYTES, size - offset)
            addr = bus_addr + offset
            reply = await self._udp_command(f"READ_CORE_MEMORY {addr:08X} {chunk}", "READ_CORE_MEMORY ")
            out.extend(parse_read_memory_reply(reply, addr, chunk))
            offset += chunk
        return bytes(out)

    async def _write_bus(self, bus_addr: int, data: bytes) -> None:
        if not data:
            return
        offset = 0
        while offset < len(data):
            chunk = data[offset:offset + MAX_WRITE_CHUNK_BYTES]
            addr = bus_addr + offset
            hex_bytes = " ".join(f"{byte:02X}" for byte in chunk)
            reply = await self._udp_command(
                f"WRITE_CORE_MEMORY {addr:08X} {hex_bytes}",
                "WRITE_CORE_MEMORY ",
            )
            parse_write_memory_reply(reply, addr, len(chunk))
            offset += len(chunk)

    async def _pause_if_playing(self) -> bool:
        status = await self._require_supported_status()
        if status.state == "PAUSED":
            return False
        self._udp_fire_and_forget("PAUSE_TOGGLE")
        deadline = time.monotonic() + _PAUSE_CONFIRM_TIMEOUT_SECONDS
        while True:
            current = await self._require_supported_status()
            if current.state == "PAUSED":
                return True
            if time.monotonic() >= deadline:
                raise RequestFailedError("RetroArch did not confirm PAUSED state for guarded write")
            await asyncio.sleep(_PAUSE_POLL_INTERVAL_SECONDS)

    async def _resume_if_paused(self) -> None:
        status = await self._get_status()
        if status.state != "PAUSED":
            return
        self._udp_fire_and_forget("PAUSE_TOGGLE")
        deadline = time.monotonic() + _RESUME_CONFIRM_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            current = await self._get_status()
            if current.state == "PLAYING":
                return
            await asyncio.sleep(_PAUSE_POLL_INTERVAL_SECONDS)

    async def _handle_control_op(self, req: dict[str, Any]) -> dict[str, Any]:
        kind = req.get("type")
        if kind == "PING":
            await self._get_status()
            return {"type": "PONG"}
        if kind == "HASH":
            status = await self._require_supported_status()
            rom_key = f"{status.core}:{status.crc32}"
            self._active_rom_key = rom_key
            return {"type": "HASH_RESPONSE", "value": rom_key}
        if kind == "SYSTEM":
            await self._require_supported_status()
            return {"type": "SYSTEM_RESPONSE", "value": "GBA"}
        if kind == "PREFERRED_CORES":
            return {"type": "PREFERRED_CORES_RESPONSE", "value": {"GBA": "mGBA"}}
        if kind == "MEMORY_SIZE":
            domain = str(req.get("domain", ""))
            spec = _DOMAIN_SPECS.get(domain)
            if spec is None:
                return {"type": "ERROR", "err": f"Unsupported GBA memory domain: {domain!r}"}
            return {"type": "MEMORY_SIZE_RESPONSE", "value": spec[1]}
        if kind == "SET_MESSAGE_INTERVAL":
            return {"type": "SET_MESSAGE_INTERVAL_RESPONSE"}
        if kind == "LOCK":
            if self._lock_depth == 0:
                self._lock_paused = await self._pause_if_playing()
            self._lock_depth += 1
            return {"type": "LOCKED"}
        if kind == "UNLOCK":
            if self._lock_depth > 0:
                self._lock_depth -= 1
                if self._lock_depth == 0 and self._lock_paused:
                    self._lock_paused = False
                    await self._resume_if_paused()
            return {"type": "UNLOCKED"}
        return {"type": "ERROR", "err": f"Unknown command: {kind}"}

    async def _check_guard_op(self, req: dict[str, Any]) -> tuple[dict[str, Any], int, bytes]:
        expected = base64.b64decode(req["expected_data"])
        bus_addr = translate_domain_address(str(req["domain"]), int(req["address"]), len(expected), write=False)
        actual = await self._read_bus(bus_addr, len(expected))
        return (
            {"type": "GUARD_RESPONSE", "address": int(req["address"]), "value": actual == expected},
            bus_addr,
            expected,
        )

    async def _execute_data_op(self, req: dict[str, Any]) -> dict[str, Any]:
        kind = req.get("type")
        if kind == "READ":
            size = int(req["size"])
            bus_addr = translate_domain_address(str(req["domain"]), int(req["address"]), size, write=False)
            data = await self._read_bus(bus_addr, size)
            return {"type": "READ_RESPONSE", "value": base64.b64encode(data).decode("ascii")}
        if kind == "WRITE":
            payload = base64.b64decode(req["value"])
            bus_addr = translate_domain_address(str(req["domain"]), int(req["address"]), len(payload), write=True)
            await self._write_bus(bus_addr, payload)
            return {"type": "WRITE_RESPONSE"}
        if kind == "DISPLAY_MESSAGE":
            clean = sanitize_osd_message(str(req.get("message", "")))
            if clean:
                self._udp_fire_and_forget(f"SHOW_MSG {clean}")
            return {"type": "DISPLAY_MESSAGE_RESPONSE"}
        return await self._handle_control_op(req)

    async def _status_matches_active_rom(self, *, require_paused: bool = False) -> bool:
        status = await self._require_supported_status()
        if require_paused and status.state != "PAUSED":
            return False
        if self._active_rom_key is not None and f"{status.core}:{status.crc32}" != self._active_rom_key:
            return False
        return True

    async def _execute_guarded_writes(self, req_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        paused_here = False
        if self._lock_depth == 0:
            paused_here = await self._pause_if_playing()
        try:
            if not await self._status_matches_active_rom(require_paused=True):
                return [
                    {"type": "GUARD_RESPONSE", "address": int(r["address"]), "value": False}
                    for r in req_list if r.get("type") == "GUARD"
                ]

            responses: list[dict[str, Any]] = []
            write_ops: list[dict[str, Any]] = []
            for req in req_list:
                if req.get("type") == "GUARD":
                    resp, _addr, _expected = await self._check_guard_op(req)
                    responses.append(resp)
                    if not resp["value"]:
                        return responses
                else:
                    write_ops.append(req)

            if not await self._status_matches_active_rom(require_paused=True):
                for resp in responses:
                    resp["value"] = False
                return responses

            for req in write_ops:
                responses.append(await self._execute_data_op(req))
            return responses
        finally:
            if paused_here and self.streams is not None:
                await self._resume_if_paused()

    async def _execute_standard_batch(self, req_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        responses: list[dict[str, Any]] = []
        guard_checks: list[tuple[int, int, bytes]] = []
        has_read = False

        for req in req_list:
            kind = req.get("type")
            try:
                if kind == "GUARD":
                    resp, bus_addr, expected = await self._check_guard_op(req)
                    guard_checks.append((len(responses), bus_addr, expected))
                    responses.append(resp)
                    if not resp["value"]:
                        return responses
                elif kind in ("READ", "WRITE", "DISPLAY_MESSAGE"):
                    if kind == "READ":
                        has_read = True
                    responses.append(await self._execute_data_op(req))
                else:
                    responses.append(await self._handle_control_op(req))
            except ConnectorError as exc:
                responses.append({"type": "ERROR", "err": str(exc)})
                return responses

        if has_read and guard_checks:
            for resp_idx, bus_addr, expected in guard_checks:
                if await self._read_bus(bus_addr, len(expected)) != expected:
                    responses[resp_idx]["value"] = False
            if self._active_rom_key is not None and not await self._status_matches_active_rom():
                for resp_idx, _addr, _exp in guard_checks:
                    responses[resp_idx]["value"] = False
        return responses

    async def _execute_batch(self, req_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not req_list:
            return []
        has_guards = any(req.get("type") == "GUARD" for req in req_list)
        has_writes = any(req.get("type") == "WRITE" for req in req_list)
        if has_guards and has_writes:
            try:
                return await self._execute_guarded_writes(req_list)
            except ConnectorError as exc:
                return [{"type": "ERROR", "err": str(exc)}]
        return await self._execute_standard_batch(req_list)

    @override
    async def _send_message(self, message: str) -> str:
        async with self._lock:
            if self.streams is None:
                raise NotConnectedError("Not connected to RetroArch network command port")
            if message == "VERSION":
                return "1"
            try:
                req_list = json.loads(message)
            except json.JSONDecodeError as exc:
                raise RequestFailedError(f"Invalid BizHawk request JSON: {exc}") from exc
            if not isinstance(req_list, list):
                raise RequestFailedError("Expected JSON request list")
            return json.dumps(await self._execute_batch(cast(list[dict[str, Any]], req_list)))
