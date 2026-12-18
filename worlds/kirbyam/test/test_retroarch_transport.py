"""Unit and loopback UDP protocol tests for KirbyAM RetroArch integration."""
from __future__ import annotations

import asyncio
from typing import Any, Callable, cast
from typing_extensions import override

import pytest
from worlds import _bizhawk as bh

from ..retroarch_transport import (
    MAX_OSD_MESSAGE_CHARS,
    MAX_READ_CHUNK_BYTES,
    MAX_WRITE_CHUNK_BYTES,
    KirbyRetroArchTransport,
    RetroArchStatus,
    parse_read_memory_reply,
    parse_retroarch_status,
    parse_write_memory_reply,
    sanitize_osd_message,
    translate_domain_address,
    validate_retroarch_port,
)
from .. import runtime_session


class FakeRetroArchServerProtocol(asyncio.DatagramProtocol):
    """In-process loopback UDP RetroArch emulator simulator."""

    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None
        self.version = "1.18.0"
        self.state = "PLAYING"
        self.core = "mGBA"
        self.rom_name = "kirbyam_us_patched"
        self.crc32 = "3ab7ff7f"
        self.memory: bytearray = bytearray(0x10000000)
        self.unmapped_prefixes: tuple[int, ...] = ()
        self.readonly_ranges: list[tuple[int, int]] = [(0x08000000, 0x0A000000)]
        self.truncate_writes_to: int | None = None
        self.force_unpause_before_write = False
        self.mutate_guard_on_read: tuple[int, int] | None = None
        self.commands: list[str] = []
        self.shown_messages: list[str] = []
        self.on_command: Callable[[str], None] | None = None

    @override
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    @override
    def datagram_received(self, data: bytes, addr: tuple[str, int] | Any) -> None:
        line = data.decode("utf-8", errors="replace").rstrip("\r\n")
        self.commands.append(line)
        if self.on_command is not None:
            self.on_command(line)
        reply = self._handle_command(line)
        if reply is not None and self.transport is not None:
            self.transport.sendto(reply.encode("utf-8"), addr)

    def _status_line(self) -> str:
        if self.state == "CONTENTLESS":
            return "GET_STATUS CONTENTLESS"
        return f"GET_STATUS {self.state} {self.core},{self.rom_name},crc32={self.crc32}\n"

    def _is_unmapped(self, addr: int, size: int) -> bool:
        return any(prefix <= addr < prefix + 0x01000000 or prefix <= addr + size - 1 < prefix + 0x01000000
                   for prefix in self.unmapped_prefixes)

    def _is_readonly(self, addr: int, size: int) -> bool:
        return any(not (addr + size <= lo or addr >= hi) for lo, hi in self.readonly_ranges)

    def _cmd_read_core_memory(self, line: str) -> str:
        _, addr_hex, count_str = line.split()
        addr = int(addr_hex, 16)
        count = int(count_str, 10)
        if self.state == "CONTENTLESS":
            return f"READ_CORE_MEMORY {addr:x} -1 no memory map defined\n"
        if self._is_unmapped(addr, count):
            return f"READ_CORE_MEMORY {addr:x} -1 no descriptor for address\n"
        chunk = self.memory[addr:addr + count]
        if self.mutate_guard_on_read is not None:
            m_addr, m_val = self.mutate_guard_on_read
            self.memory[m_addr] = m_val
            self.mutate_guard_on_read = None
        hex_bytes = " ".join(f"{b:02X}" for b in chunk)
        return f"READ_CORE_MEMORY {addr:x} {hex_bytes}\n"

    def _cmd_write_core_memory(self, line: str) -> str:
        parts = line.split()
        addr = int(parts[1], 16)
        payload = bytes(int(tok, 16) for tok in parts[2:])
        if self.state == "CONTENTLESS":
            return f"WRITE_CORE_MEMORY {addr:x} -1 no memory map defined\n"
        if self._is_readonly(addr, len(payload)):
            return f"WRITE_CORE_MEMORY {addr:x} -1 descriptor data is readonly\n"
        limit = len(payload) if self.truncate_writes_to is None else min(len(payload), self.truncate_writes_to)
        self.memory[addr:addr + limit] = payload[:limit]
        return f"WRITE_CORE_MEMORY {addr:x} {limit}\n"

    def _handle_command(self, line: str) -> str | None:
        if line == "VERSION":
            return f"{self.version}\n"
        if line == "GET_STATUS":
            reply = self._status_line()
            if self.force_unpause_before_write and self.state == "PAUSED":
                get_count = sum(1 for c in self.commands if c == "GET_STATUS")
                if get_count >= 3:
                    self.state = "PLAYING"
            return reply
        if line == "PAUSE_TOGGLE":
            self.state = "PAUSED" if self.state == "PLAYING" else ("PLAYING" if self.state == "PAUSED" else self.state)
            return None
        if line.startswith("SHOW_MSG "):
            self.shown_messages.append(line[len("SHOW_MSG "):])
            return None
        if line.startswith("READ_CORE_MEMORY "):
            return self._cmd_read_core_memory(line)
        if line.startswith("WRITE_CORE_MEMORY "):
            return self._cmd_write_core_memory(line)
        return None


def test_parse_retroarch_status_variants() -> None:
    assert parse_retroarch_status("GET_STATUS CONTENTLESS") == RetroArchStatus("CONTENTLESS", None, None, None)
    assert parse_retroarch_status(
        "GET_STATUS PLAYING mGBA,Kirby - Amazing Mirror (U),crc32=3AB7FF7F\n"
    ) == RetroArchStatus("PLAYING", "mGBA", "Kirby - Amazing Mirror (U)", "3ab7ff7f")
    assert parse_retroarch_status(
        "GET_STATUS PAUSED mGBA,kirby, v1,crc32=00ABCDEF\n"
    ) == RetroArchStatus("PAUSED", "mGBA", "kirby, v1", "00abcdef")
    with pytest.raises(bh.RequestFailedError):
        parse_retroarch_status("UNEXPECTED")
    with pytest.raises(bh.RequestFailedError):
        parse_retroarch_status("GET_STATUS PLAYING mGBA")


def test_domain_translation_and_memory_reply_parsers() -> None:
    assert translate_domain_address("ROM", 0x0101F540, 4, write=False) == 0x0901F540
    assert translate_domain_address("System Bus", 0x0203B000, 16, write=True) == 0x0203B000
    assert translate_domain_address("EWRAM", 0x100, 8, write=True) == 0x02000100
    assert translate_domain_address("IWRAM", 0x200, 4, write=True) == 0x03000200
    assert translate_domain_address("SRAM", 0x10, 4, write=True) == 0x0E000010

    with pytest.raises(bh.ConnectorError, match="read-only"):
        translate_domain_address("ROM", 0xA0, 1, write=True)
    with pytest.raises(bh.ConnectorError, match="Unsupported GBA memory domain"):
        translate_domain_address("BIOS", 0, 4)
    with pytest.raises(bh.ConnectorError, match="out of range"):
        translate_domain_address("IWRAM", 0x7FFC, 8)

    assert parse_read_memory_reply("READ_CORE_MEMORY 80000a0 41 47 42 20\n", 0x080000A0, 4) == b"AGB "
    with pytest.raises(bh.ConnectorError, match="no descriptor"):
        parse_read_memory_reply("READ_CORE_MEMORY 901f540 -1 no descriptor for address\n", 0x0901F540, 4)
    with pytest.raises(bh.ConnectorError, match="Short READ_CORE_MEMORY"):
        parse_read_memory_reply("READ_CORE_MEMORY 2020000 01 02\n", 0x02020000, 4)

    parse_write_memory_reply("WRITE_CORE_MEMORY 203f800 256\n", 0x0203F800, 256)
    with pytest.raises(bh.ConnectorError, match="Short WRITE_CORE_MEMORY"):
        parse_write_memory_reply("WRITE_CORE_MEMORY 203f800 674\n", 0x0203F800, 1024)
    with pytest.raises(bh.ConnectorError, match="readonly"):
        parse_write_memory_reply("WRITE_CORE_MEMORY 80000a0 -1 descriptor data is readonly\n", 0x080000A0, 1)


def test_sanitize_osd_message_and_port_validation() -> None:
    assert sanitize_osd_message("Hi\nWRITE_CORE_MEMORY 02000000 FF\r\0") == "Hi WRITE_CORE_MEMORY 02000000 FF"
    assert len(sanitize_osd_message("x" * (MAX_OSD_MESSAGE_CHARS + 50))) == MAX_OSD_MESSAGE_CHARS
    assert validate_retroarch_port(55355) == 55355
    for bad in (0, -1, 65536, True):
        with pytest.raises(ValueError):
            validate_retroarch_port(cast(Any, bad))


async def _start_fake_server() -> tuple[asyncio.DatagramTransport, FakeRetroArchServerProtocol, int]:
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(
        FakeRetroArchServerProtocol,
        local_addr=("127.0.0.1", 0),
    )
    sockname = transport.get_extra_info("sockname")
    return transport, protocol, int(sockname[1])


@pytest.mark.asyncio
async def test_loopback_connect_chunking_and_domain_errors() -> None:
    srv_transport, server, port = await _start_fake_server()
    client = KirbyRetroArchTransport(port=port, timeout=0.5)
    try:
        assert await client.connect()
        assert client.host == "127.0.0.1"
        assert client.connection_status == bh.ConnectionStatus.CONNECTED
        assert await bh.get_script_version(client) == 1
        assert await bh.get_hash(client) == "mGBA:3ab7ff7f"
        assert await bh.get_system(client) == "GBA"
        assert await bh.get_memory_size(client, "EWRAM") == 0x00040000
        assert await bh.get_cores(client) == {"GBA": "mGBA"}

        # Multi-chunk write (> 256B) and multi-chunk read (> 1024B).
        payload = bytes((i * 7 + 3) & 0xFF for i in range(MAX_READ_CHUNK_BYTES + MAX_WRITE_CHUNK_BYTES + 17))
        await bh.write(client, [(0x02020000, payload, "System Bus")])
        write_cmds = [c for c in server.commands if c.startswith("WRITE_CORE_MEMORY ")]
        assert len(write_cmds) == 6  # 1297 bytes in <=256B chunks
        assert bytes(server.memory[0x02020000:0x02020000 + len(payload)]) == payload

        readback = (await bh.read(client, [(0x02020000, len(payload), "System Bus")]))[0]
        assert readback == payload
        read_cmds = [c for c in server.commands if c.startswith("READ_CORE_MEMORY 02020")]
        assert len(read_cmds) == 2

        # Short write triggers ConnectorError cleanly.
        server.truncate_writes_to = 4
        with pytest.raises(ExceptionGroup) as exc_info:
            await bh.write(client, [(0x0203F000, b"12345678", "System Bus")])
        assert any(isinstance(e, bh.ConnectorError) for e in exc_info.value.exceptions)
        server.truncate_writes_to = None

        # Unmapped extended ROM address raises ConnectorError cleanly.
        server.unmapped_prefixes = (0x09000000,)
        with pytest.raises(ExceptionGroup):
            await bh.read(client, [(0x0101F540, 4, "ROM")])
    finally:
        bh.disconnect(client)
        srv_transport.close()


@pytest.mark.asyncio
async def test_pause_fenced_guarded_write_and_double_fenced_guarded_read() -> None:
    srv_transport, server, port = await _start_fake_server()
    client = KirbyRetroArchTransport(port=port, timeout=0.5)
    try:
        assert await client.connect()
        assert await bh.get_hash(client) == "mGBA:3ab7ff7f"
        server.memory[0x0203B010:0x0203B014] = b"\x01\x02\x03\x04"

        # 1. Guarded write pauses PLAYING -> verifies guard -> writes -> resumes PLAYING.
        server.commands.clear()
        ok = await bh.guarded_write(
            client,
            [(0x0203B020, b"\xAA\xBB\xCC\xDD", "System Bus")],
            [(0x0203B010, b"\x01\x02\x03\x04", "System Bus")],
        )
        assert ok is True
        assert server.state == "PLAYING"
        assert bytes(server.memory[0x0203B020:0x0203B024]) == b"\xAA\xBB\xCC\xDD"
        pause_indices = [i for i, cmd in enumerate(server.commands) if cmd == "PAUSE_TOGGLE"]
        write_indices = [i for i, cmd in enumerate(server.commands) if cmd.startswith("WRITE_CORE_MEMORY")]
        assert len(pause_indices) == 2 and pause_indices[0] < write_indices[0] < pause_indices[1]

        # 2. Mismatching guard writes zero bytes and resumes PLAYING.
        server.commands.clear()
        ok_bad = await bh.guarded_write(
            client,
            [(0x0203B020, b"\x00\x00\x00\x00", "System Bus")],
            [(0x0203B010, b"\x99\x99\x99\x99", "System Bus")],
        )
        assert ok_bad is False
        assert server.state == "PLAYING"
        assert bytes(server.memory[0x0203B020:0x0203B024]) == b"\xAA\xBB\xCC\xDD"
        assert not any(cmd.startswith("WRITE_CORE_MEMORY") for cmd in server.commands)

        # 3. Manual unpause race fails closed before any write executes.
        server.force_unpause_before_write = True
        ok_race = await bh.guarded_write(
            client,
            [(0x0203B020, b"\x11\x22\x33\x44", "System Bus")],
            [(0x0203B010, b"\x01\x02\x03\x04", "System Bus")],
        )
        server.force_unpause_before_write = False
        assert ok_race is False
        assert bytes(server.memory[0x0203B020:0x0203B024]) == b"\xAA\xBB\xCC\xDD"

        # 4. When already PAUSED, guarded write emits zero PAUSE_TOGGLEs and stays PAUSED.
        server.state = "PAUSED"
        server.commands.clear()
        assert await bh.guarded_write(
            client,
            [(0x0203B020, b"\x55\x66\x77\x88", "System Bus")],
            [(0x0203B010, b"\x01\x02\x03\x04", "System Bus")],
        ) is True
        assert server.state == "PAUSED"
        assert "PAUSE_TOGGLE" not in server.commands
        server.state = "PLAYING"

        # 5. Double-fenced guarded_read does not pause and catches mid-read guard mutation.
        server.memory[0x0203B030:0x0203B034] = b"\xDE\xAD\xBE\xEF"
        server.commands.clear()
        got = await bh.guarded_read(
            client,
            [(0x0203B030, 4, "System Bus")],
            [(0x0203B010, b"\x01\x02\x03\x04", "System Bus")],
        )
        assert got == [b"\xDE\xAD\xBE\xEF"]
        assert "PAUSE_TOGGLE" not in server.commands

        server.mutate_guard_on_read = (0x0203B010, 0x77)
        assert await bh.guarded_read(
            client,
            [(0x0203B030, 4, "System Bus")],
            [(0x0203B010, b"\x01\x02\x03\x04", "System Bus")],
        ) is None
    finally:
        bh.disconnect(client)
        srv_transport.close()


@pytest.mark.asyncio
async def test_wrong_core_contentless_timeout_and_runtime_session_integration() -> None:
    srv_transport, server, port = await _start_fake_server()
    client = KirbyRetroArchTransport(port=port, timeout=0.25)
    try:
        assert await client.connect()
        server.core = "VBA-M"
        with pytest.raises(bh.RequestFailedError, match="Unsupported RetroArch core 'VBA-M'"):
            await bh.get_hash(client)

        server.state = "CONTENTLESS"
        with pytest.raises(bh.RequestFailedError, match="no ROM loaded"):
            await bh.get_hash(client)

        server.state = "PLAYING"
        server.core = "mGBA"
        assert await bh.get_hash(client) == "mGBA:3ab7ff7f"

        # RuntimePoll + bind_connector + sanitized SHOW_MSG integration.
        from unittest.mock import patch

        server.memory[0x0901F4F0:0x0901F500] = b"AUTHTOKEN_123456"
        rs: Any = runtime_session
        rs.bind_connector(client)

        class _Socket:
            open = True
            closed = False

        class _Ctx:
            server = type("_Server", (), {"socket": _Socket()})()
            server_seed_name = "seed"
            team = 0
            slot = 1
            auth = "QVVUSFRPS0VOXzEyMzQ1Ng=="
            slot_data = {"goal": 0}
            connected_identity = ("seed", 0, 1)
            auth_status = 3  # AuthStatus.AUTHENTICATED
            bizhawk_ctx = client

        ctx = _Ctx()
        slot_snap = rs.ConnectedSlot.from_context(ctx)
        assert slot_snap is not None
        ctx._kirby_connected_slot = slot_snap  # type: ignore[attr-defined]
        token = rs.active_poll.set(rs.RuntimePoll(ctx, slot_snap, client, client.streams, None))
        try:
            rs.bind_validated_rom(ctx, (0x0101F4F0, b"AUTHTOKEN_123456", "ROM"))
            await rs.display_message(client, "Found Cell Battery\nFAKE_CMD")
            await asyncio.sleep(0.02)
            assert server.shown_messages[-1] == "Found Cell Battery FAKE_CMD"
        finally:
            rs.active_poll.reset(token)

        # Absent UDP server cleanly returns False on connect.
        bh.disconnect(client)
        srv_transport.close()
        await asyncio.sleep(0.02)
        with patch.object(client, "timeout", 0.15):
            assert await client.connect() is False
            assert client.connection_status == bh.ConnectionStatus.NOT_CONNECTED
    finally:
        bh.disconnect(client)
        srv_transport.close()
