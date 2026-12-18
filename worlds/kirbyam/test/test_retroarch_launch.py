"""World-local RetroArch launcher and watcher tests (no real RetroArch binary required)."""
from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Iterator
import logging
import runpy
import sys
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, Mock, patch

import pytest
from typing_extensions import override

import Patch
import settings
import Utils
from worlds import _bizhawk as bh
from worlds._bizhawk import context
from worlds.LauncherComponents import components
from .. import retroarch_launcher as launcher
from ..retroarch_transport import DEFAULT_RETROARCH_PORT, KirbyRetroArchTransport


def test_world_component_preserves_bizhawk_and_mgba_associations() -> None:
    ra_component = next(c for c in components if c.display_name == "KirbyAM RetroArch Client")
    mgba_component = next(c for c in components if c.display_name == "KirbyAM mGBA Client")
    bh_component = next(c for c in components if c.display_name == "BizHawk Client")

    assert cast(Any, ra_component).func is not None
    assert not ra_component.handles_file("seed.apkirbyam")
    assert not mgba_component.handles_file("seed.apkirbyam")
    assert bh_component.handles_file("seed.apkirbyam")


def test_retroarch_patch_keeps_preflight_without_emuhawk(caplog: pytest.LogCaptureFixture) -> None:
    metadata = {"server": "localhost:38281"}
    patch_fn: Any = getattr(launcher, "_patch_game")
    with patch.object(Patch, "create_rom_file", return_value=(metadata, "seed.gba")), \
            patch.object(context, "_run_game") as run, \
            patch.object(settings, "get_settings", side_effect=AssertionError("emulator settings read")), \
            caplog.at_level("INFO", logger="Client"):
        assert patch_fn("seed.apkirbyam", use_gui=False) == (metadata, "seed.gba")
    run.assert_not_called()
    assert "patched ROM created" in caplog.text
    assert "seed.gba" not in caplog.text


def test_other_world_patch_rejected_before_patch() -> None:
    patch_fn: Any = getattr(launcher, "_patch_game")
    with patch.object(Patch, "create_rom_file") as patch_rom:
        with pytest.raises(ValueError, match="only .apkirbyam"):
            patch_fn("other.apz5", use_gui=False)
    patch_rom.assert_not_called()


@pytest.mark.parametrize("args, patch_file, port", [
    ([], "", DEFAULT_RETROARCH_PORT),
    (["seed.apkirbyam", "--retroarch-port", "55400"], "seed.apkirbyam", 55400),
])
def test_launcher_arguments(args: list[str], patch_file: str, port: int) -> None:
    parser_fn: Any = getattr(launcher, "_get_parser")
    result = parser_fn().parse_args(args)
    assert result.patch_file == patch_file
    assert result.retroarch_port == port
    assert not hasattr(result, "retroarch_host")


@pytest.fixture
def actual_retroarch_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], str]]:
    """Capture KirbyAMRetroArchClient file logs without replacing pytest capture handlers."""
    root = logging.getLogger()
    handlers, level = root.handlers, root.level
    websockets = logging.getLogger("websockets")
    websocket_level = websockets.level

    def fake_user_path(*parts: str) -> str:
        return str(tmp_path.joinpath(*parts))

    monkeypatch.setattr(Utils, "user_path", fake_user_path)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    root.handlers = []
    try:
        yield lambda: next((tmp_path / "logs").glob("KirbyAMRetroArchClient_*.txt")).read_text(encoding="utf-8-sig")
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = handlers
        root.setLevel(level)
        websockets.setLevel(websocket_level)


def test_invalid_port_rejected_without_starting_client(
    monkeypatch: pytest.MonkeyPatch,
    actual_retroarch_log: Callable[[], str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["retroarch_launcher", "--nogui", "--retroarch-port", "70000"])
    with patch.object(launcher, "_run_client", new_callable=AsyncMock) as run:
        with pytest.warns(RuntimeWarning, match="found in sys[.]modules"), pytest.raises(SystemExit) as failed:
            runpy.run_module(launcher.__name__, run_name="__main__")
    assert failed.value.code == 1
    run.assert_not_awaited()
    assert "patch selection failed (ValueError)" in actual_retroarch_log()


def test_gui_keeps_local_rom_path_out_of_saved_log(
    tmp_path: Path,
    actual_retroarch_log: Callable[[], str],
) -> None:
    patchfile = tmp_path / "private" / "seed.apkirbyam"
    rom = str(patchfile.with_suffix(".gba"))
    ctx = Mock()
    ctx.exit_event = asyncio.Event()
    ctx.shutdown = AsyncMock()
    local_messages: list[str] = []

    class GuiLog(logging.Handler):
        @override
        def emit(self, record: logging.LogRecord) -> None:
            local_messages.append(record.getMessage())

    async def watcher(_ctx: Any) -> None:
        callback = ctx.ui.bind.call_args.kwargs["on_start"]
        handler = GuiLog()
        launcher.logger.addHandler(handler)
        try:
            callback(ctx.ui)
        finally:
            launcher.logger.removeHandler(handler)

    with patch("CommonClient.gui_enabled", True), \
            patch("CommonClient.server_loop", new_callable=AsyncMock), \
            patch.object(launcher, "KirbyRetroArchClientContext", return_value=ctx), \
            patch.object(launcher, "_retroarch_game_watcher", side_effect=watcher), \
            patch.object(launcher, "disconnect"), \
            patch.object(Patch, "create_rom_file", return_value=({"server": "localhost:38281"}, rom)):
        launcher.main(str(patchfile))

    ctx.run_gui.assert_called_once()
    assert any(rom in text for text in local_messages)
    assert any("127.0.0.1:55355" in text for text in local_messages)
    assert "patched ROM created" in actual_retroarch_log()
    assert str(tmp_path) not in actual_retroarch_log()


@pytest.mark.asyncio
async def test_watcher_failure_closes_transport_and_shuts_down() -> None:
    ctx = Mock()
    ctx.exit_event = asyncio.Event()
    ctx.shutdown = AsyncMock()
    run_client_fn: Any = getattr(launcher, "_run_client")
    with patch("CommonClient.gui_enabled", False), \
            patch("CommonClient.server_loop", new_callable=AsyncMock), \
            patch.object(launcher, "KirbyRetroArchClientContext", return_value=ctx), \
            patch.object(launcher, "_retroarch_game_watcher", new_callable=AsyncMock,
                         side_effect=RuntimeError("boom")), \
            patch.object(launcher, "disconnect") as disconnect_mock:
        ok = await run_client_fn(
            argparse.Namespace(connect=None, password=None, retroarch_port=55355),
            None,
            use_gui=False,
        )
    assert ok is False
    assert ctx.exit_event.is_set()
    assert isinstance(ctx.bizhawk_ctx, KirbyRetroArchTransport)
    disconnect_mock.assert_called_once_with(ctx.bizhawk_ctx)
    ctx.shutdown.assert_awaited_once()


@pytest.mark.asyncio
async def test_watcher_resets_session_on_rom_unload_or_swap() -> None:
    ctx = Mock()
    ctx.bizhawk_ctx = KirbyRetroArchTransport()
    ctx.bizhawk_ctx.connection_status = bh.ConnectionStatus.CONNECTED
    ctx.exit_event = asyncio.Event()
    ctx.watcher_event = asyncio.Event()
    ctx.watcher_timeout = 0.001
    ctx.server = Mock(socket=Mock(closed=False))
    ctx.disconnect = AsyncMock()
    ctx.rom_hash = "mGBA:11111111"
    ctx.auth = "old-auth"
    ctx.username = "old-user"
    ctx.client_handler = Mock()
    ctx.finished_game = True
    watcher_fn: Any = getattr(launcher, "_retroarch_game_watcher")

    with patch.object(launcher, "ping", new_callable=AsyncMock), \
            patch.object(launcher, "get_hash", new_callable=AsyncMock,
                         side_effect=bh.RequestFailedError("RetroArch has no ROM loaded")):
        async def stop_soon() -> None:
            await asyncio.sleep(0.02)
            ctx.exit_event.set()

        await asyncio.gather(watcher_fn(ctx), stop_soon())

    ctx.disconnect.assert_awaited_with(False)
    assert ctx.rom_hash is None
    assert ctx.auth is None
    assert ctx.client_handler is None
    assert ctx.finished_game is False
