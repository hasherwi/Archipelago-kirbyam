"""World-local launcher/asset export tests. No emulator or real sockets."""
import argparse
import asyncio
import importlib
import logging
import runpy
import sys
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from worlds._bizhawk import context
from worlds.LauncherComponents import components
from .. import mgba_launcher as launcher


def test_world_component_preserves_bizhawk_patch_association():
    component = next(c for c in components if c.display_name == "KirbyAM mGBA Client")
    assert component.func is not None
    assert not component.handles_file("seed.apkirbyam")
    assert next(c for c in components if c.display_name == "BizHawk Client").handles_file("seed.apkirbyam")


def test_mgba_patch_keeps_preflight_and_metadata_without_emuhawk(caplog):
    metadata = {"server": "localhost:38281"}
    with patch.object(context.Patch, "create_rom_file", return_value=(metadata, "seed.gba")), \
            patch.object(context, "_run_game") as run, \
            patch.object(context.settings, "get_settings", side_effect=AssertionError("emulator settings read")), \
            caplog.at_level("INFO", logger="Client"):
        assert launcher._patch_game("seed.apkirbyam", use_gui=False) == (metadata, "seed.gba")
    run.assert_not_called()
    assert "patched ROM created" in caplog.text
    assert "seed.gba" not in caplog.text


def test_default_bizhawk_patch_still_schedules_existing_launcher():
    with patch.object(context.Patch, "create_rom_file", return_value=({}, "seed.gba")), \
            patch.object(context, "_run_game", new=Mock(return_value="launch sentinel")) as run, \
            patch.object(context.Utils, "async_start") as start:
        assert context._patch_and_run_game("seed.apkirbyam") == {}
    run.assert_called_once_with("seed.gba")
    start.assert_called_once_with("launch sentinel")


def test_other_world_patch_rejected_before_patch():
    with patch.object(context.Patch, "create_rom_file") as patch_rom:
        with pytest.raises(ValueError, match="only .apkirbyam"):
            launcher._patch_game("other.apz5", use_gui=False)
    patch_rom.assert_not_called()


@pytest.mark.parametrize("args, patch_file", [([], ""), (["seed.apkirbyam"], "seed.apkirbyam")])
def test_launcher_arguments(args, patch_file):
    result = launcher._get_parser().parse_args([*args, "--connector-dir", "connector"])
    assert result.patch_file == patch_file
    assert result.connector_dir == Path("connector")


def test_export_is_complete_and_idempotent(tmp_path):
    destination = tmp_path / "connector"
    script = launcher.export_connector(destination)
    assert script.name == "connector_bizhawkclient_mgba.lua"
    assert {p.name for p in destination.iterdir()} == {
        "connector_bizhawkclient_mgba.lua", "LICENSE.bhc-substitutes", "README.md", "json.lua", "base64.lua",
    }
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in destination.iterdir()}
    assert launcher.export_connector(destination) == script
    assert before == {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in destination.iterdir()}


def test_export_preserves_conflicting_file_without_partial_writes(tmp_path):
    destination = tmp_path / "connector"
    destination.mkdir()
    existing = destination / "json.lua"
    existing.write_text("player edited file")
    with pytest.raises(FileExistsError, match="fresh --connector-dir"):
        launcher.export_connector(destination)
    assert list(destination.iterdir()) == [existing]
    assert existing.read_text() == "player edited file"


@pytest.mark.parametrize("readme", ["previous bundle README", "player's local instructions"])
def test_main_reuses_default_connector_directory_with_existing_readme(tmp_path, monkeypatch, readme):
    monkeypatch.setattr(launcher.Utils, "user_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    connector = launcher.export_connector()
    destination = connector.parent
    bundled_readme = destination / "README.md"
    bundled_readme.write_text(readme, encoding="utf-8")
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in destination.iterdir()}

    with patch.object(launcher.Utils, "init_logging"), \
            patch.object(launcher, "_run_client", new_callable=AsyncMock) as run, \
            patch.object(launcher, "_report_failure") as failure:
        launcher.main("--nogui")

    failure.assert_not_called()
    run.assert_awaited_once()
    assert run.await_args.args[1] == connector
    assert before == {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in destination.iterdir()}


def test_gui_default_export_upgrades_without_overwriting_old_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.Utils, "user_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    # Simulate both the former unversioned directory and an earlier versioned export.
    legacy = launcher.export_connector(tmp_path / "kirbyam" / "mgba-connector")
    current = launcher.export_connector()
    original_get_data = launcher.pkgutil.get_data

    def upgraded_data(package, resource):
        data = original_get_data(package, resource)
        if resource.endswith("/connector_bizhawkclient_mgba.lua"):
            return data + b"\n-- upgraded bundled connector\n"
        return data

    before = {script: script.read_bytes() for script in (legacy, current)}
    monkeypatch.setattr(launcher.pkgutil, "get_data", upgraded_data)
    with patch("CommonClient.gui_enabled", True), patch.object(launcher.Utils, "init_logging"), \
            patch.object(launcher.Utils, "open_filename", return_value=""), \
            patch.object(launcher, "_run_client", new_callable=AsyncMock) as run, \
            patch.object(launcher, "_report_failure") as failure:
        launcher.main()
        launcher.main()

    failure.assert_not_called()
    upgraded, second = [call.args[1] for call in run.await_args_list]
    assert upgraded.parent.parent == current.parent.parent
    assert upgraded != current and upgraded != legacy and upgraded == second
    assert all(call.kwargs["use_gui"] for call in run.await_args_list)
    assert upgraded.read_bytes().endswith(b"-- upgraded bundled connector\n")
    assert {script: script.read_bytes() for script in before} == before


@pytest.mark.parametrize("dependency", ["base64.lua", "json.lua"])
def test_default_connector_directory_tracks_archipelago_lua_dependencies(tmp_path, monkeypatch, dependency):
    monkeypatch.setattr(launcher.Utils, "user_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    deps = tmp_path / "stock"
    deps.mkdir()
    for name in ("base64.lua", "json.lua"):
        (deps / name).write_text(f"-- AP bundled {name}\n")
    monkeypatch.setattr(launcher.Utils, "local_path", lambda *parts: str(deps / parts[-1]))

    original = launcher.export_connector()
    before = (original.parent / dependency).read_bytes()
    (deps / dependency).write_bytes(before + b"-- new bundled version\n")
    updated = launcher.export_connector()
    assert updated != original
    assert launcher.export_connector() == updated
    assert (original.parent / dependency).read_bytes() == before
    assert (updated.parent / dependency).read_bytes() == (deps / dependency).read_bytes()


def test_missing_dependency_does_not_create_output(tmp_path):
    with patch.object(launcher.Utils, "local_path", return_value=str(tmp_path / "missing.lua")):
        with pytest.raises(FileNotFoundError):
            launcher.export_connector(tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_missing_world_resource_does_not_create_output(tmp_path):
    with patch.object(launcher.pkgutil, "get_data", return_value=None):
        with pytest.raises(FileNotFoundError, match="resource missing"):
            launcher.export_connector(tmp_path / "output")
    assert not (tmp_path / "output").exists()


def test_export_reads_resources_from_zipped_package(tmp_path, monkeypatch):
    # Exercise the same pkgutil/zipimport mechanism used by installed APWorlds.
    package = "kirby_mgba_zip_fixture"
    archive = tmp_path / "fixture.apworld"
    payloads = {name: f"fixture {name}".encode() for name in launcher._CONNECTOR_FILES}
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(f"{package}/__init__.py", "")
        for name, content in payloads.items():
            zf.writestr(f"{package}/mgba/{name}", content)
    monkeypatch.syspath_prepend(str(archive))
    importlib.import_module(package)
    try:
        monkeypatch.setattr(launcher, "__package__", package)
        destination = tmp_path / "output"
        launcher.export_connector(destination)
        for name, content in payloads.items():
            assert (destination / name).read_bytes() == content
    finally:
        sys.modules.pop(package, None)


def test_main_forwards_patch_server_without_launching_emulator(tmp_path):
    with patch("CommonClient.gui_enabled", False), \
            patch.object(launcher.Utils, "init_logging"), \
            patch.object(launcher, "export_connector", return_value=tmp_path / "connector.lua"), \
            patch.object(launcher, "_patch_game", return_value=({"server": "localhost:38281"}, "seed.gba")), \
            patch.object(launcher, "_run_client", new_callable=AsyncMock) as run, \
            patch.object(context, "_run_game") as emulator:
        launcher.main("seed.apkirbyam", "--connector-dir", str(tmp_path))
    assert run.await_args.args[0].connect == "localhost:38281"
    emulator.assert_not_called()


def test_export_failure_does_not_start_client(tmp_path):
    with patch("CommonClient.gui_enabled", True), \
            patch.object(launcher.Utils, "gui_enabled", True), \
            patch.object(launcher.Utils, "init_logging"), \
            patch.object(launcher.Utils, "messagebox") as message, \
            patch.object(launcher, "export_connector", side_effect=FileExistsError("edited connector")), \
            patch.object(launcher, "_run_client", new_callable=AsyncMock) as run:
        launcher.main("seed.apkirbyam", "--connector-dir", str(tmp_path))
    run.assert_not_called()
    assert "edited connector" in message.call_args.args[1]


@pytest.mark.asyncio
async def test_watcher_failure_closes_transport_and_shuts_down():
    from ..mgba_transport import KirbyMGBATransport
    ctx = Mock()
    ctx.exit_event = asyncio.Event()
    ctx.shutdown = AsyncMock()
    with patch("CommonClient.gui_enabled", False), \
            patch("CommonClient.server_loop", new_callable=AsyncMock), \
            patch.object(context, "BizHawkClientContext", return_value=ctx), \
            patch.object(context, "_game_watcher", new_callable=AsyncMock, side_effect=RuntimeError("broken")), \
            patch("worlds._bizhawk.disconnect") as disconnect:
        assert not await launcher._run_client(
            argparse.Namespace(connect=None, password=None), Path("connector.lua"), None, use_gui=False,
        )
    assert ctx.exit_event.is_set()
    assert isinstance(ctx.bizhawk_ctx, KirbyMGBATransport)
    disconnect.assert_called_once_with(ctx.bizhawk_ctx)
    ctx.shutdown.assert_awaited_once()


def test_nogui_does_not_open_patch_picker(tmp_path):
    with patch("CommonClient.gui_enabled", True), \
            patch.object(launcher.Utils, "init_logging"), \
            patch.object(launcher.Utils, "open_filename") as picker, \
            patch.object(launcher, "export_connector", return_value=tmp_path / "connector.lua"), \
            patch.object(launcher, "_run_client", new_callable=AsyncMock) as run:
        launcher.main("--nogui", "--connector-dir", str(tmp_path))
    picker.assert_not_called()
    assert run.await_args.args[0].nogui


@pytest.fixture
def actual_mgba_log(tmp_path, monkeypatch):
    """Use Archipelago's real file handler without replacing pytest's capture handlers."""
    root = logging.getLogger()
    handlers, level = root.handlers, root.level
    websockets = logging.getLogger("websockets")
    websocket_level = websockets.level
    monkeypatch.setattr(launcher.Utils, "user_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    root.handlers = []
    try:
        yield lambda: next((tmp_path / "logs").glob("KirbyAMmGBAClient_*.txt")).read_text(encoding="utf-8-sig")
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = handlers
        root.setLevel(level)
        websockets.setLevel(websocket_level)


def test_gui_without_stdout_shows_setup_paths_only_after_start(tmp_path, monkeypatch, actual_mgba_log):
    patchfile = tmp_path / "private" / "seed.apkirbyam"
    rom = str(patchfile.with_suffix(".gba"))
    script_dir = tmp_path / "custom-connector"
    ctx = Mock()
    ctx.exit_event = asyncio.Event()
    ctx.shutdown = AsyncMock()
    local_messages = []

    class GuiLog(logging.Handler):
        def emit(self, record):
            local_messages.append(record.getMessage())

    async def watcher(_ctx):
        assert not local_messages
        callback = ctx.ui.bind.call_args.kwargs["on_start"]
        handler = GuiLog()
        launcher.logger.addHandler(handler)
        try:
            callback(ctx.ui)
        finally:
            launcher.logger.removeHandler(handler)

    with monkeypatch.context() as startup, \
            patch("CommonClient.gui_enabled", True), \
            patch("CommonClient.server_loop", new_callable=AsyncMock), \
            patch.object(context, "BizHawkClientContext", return_value=ctx), \
            patch.object(context, "_game_watcher", side_effect=watcher), \
            patch("worlds._bizhawk.disconnect"), \
            patch.object(context.Patch, "create_rom_file", return_value=({}, rom)):
        startup.setattr(sys, "stdout", None)
        launcher.main(str(patchfile), "--connector-dir", str(script_dir))

    ctx.run_gui.assert_called_once()
    assert any(rom in text for text in local_messages)
    assert any(str(script_dir / launcher._CONNECTOR_FILES[0]) in text for text in local_messages)
    assert "patched ROM created" in actual_mgba_log()
    assert str(tmp_path) not in actual_mgba_log()


@pytest.mark.parametrize("use_gui", [False, True])
def test_connector_conflict_logs_sanitized_stage_but_shows_local_error(
    tmp_path, actual_mgba_log, capsys, use_gui,
):
    destination = tmp_path / "private"
    destination.mkdir()
    conflict = destination / "json.lua"
    conflict.write_text("player edited file")
    with patch("CommonClient.gui_enabled", use_gui), \
            patch.object(launcher.Utils, "gui_enabled", use_gui), \
            patch.object(launcher.Utils, "messagebox") as dialog, \
            patch.object(launcher, "_run_client", new_callable=AsyncMock) as run:
        if use_gui:
            launcher.main("seed.apkirbyam", "--connector-dir", str(destination))
        else:
            with pytest.raises(SystemExit) as failed:
                launcher.main("seed.apkirbyam", "--connector-dir", str(destination))
            assert failed.value.code == 1

    run.assert_not_called()
    if use_gui:
        assert str(conflict) in dialog.call_args.args[1]
    else:
        dialog.assert_not_called()
        assert str(conflict) in capsys.readouterr().out
    assert "connector export failed (FileExistsError)" in actual_mgba_log()
    assert str(conflict) not in actual_mgba_log()
    assert "Traceback" not in actual_mgba_log()


def test_error_dialog_failure_keeps_private_details_out_of_log(tmp_path, actual_mgba_log, capsys):
    destination = tmp_path / "private"
    destination.mkdir()
    (destination / "json.lua").write_text("player edited file")
    with patch("CommonClient.gui_enabled", True), \
            patch.object(launcher.Utils, "gui_enabled", True), \
            patch.object(launcher.Utils, "messagebox", side_effect=RuntimeError(str(destination))):
        launcher.main("seed.apkirbyam", "--connector-dir", str(destination))

    assert str(destination) in capsys.readouterr().out
    assert "error dialog unavailable (RuntimeError)" in actual_mgba_log()
    assert str(destination) not in actual_mgba_log()


def test_headless_module_preflight_exits_nonzero(tmp_path, monkeypatch, actual_mgba_log):
    monkeypatch.setattr(sys, "argv",
                        ["mgba_launcher", "--nogui", "invalid.apz5", "--connector-dir", str(tmp_path / "connector")])
    with pytest.warns(RuntimeWarning, match="found in sys[.]modules"), pytest.raises(SystemExit) as failed:
        runpy.run_module(launcher.__name__, run_name="__main__")
    assert failed.value.code == 1
    assert "ROM patch failed (ValueError)" in actual_mgba_log()
    assert "Traceback" not in actual_mgba_log()


@pytest.mark.parametrize("failure", ["configuration", "watcher", None])
def test_headless_configuration_and_watcher_exit_status(tmp_path, failure, actual_mgba_log):
    ctx = Mock()
    ctx.exit_event = asyncio.Event()
    ctx.shutdown = AsyncMock()
    error = RuntimeError(str(tmp_path / "private"))
    with patch("CommonClient.server_loop", new_callable=AsyncMock), \
            patch.object(context, "BizHawkClientContext", return_value=ctx,
                         side_effect=error if failure == "configuration" else None), \
            patch.object(context, "_game_watcher", new_callable=AsyncMock,
                         side_effect=error if failure == "watcher" else None), \
            patch("worlds._bizhawk.disconnect"):
        args = ("--nogui", "--connector-dir", str(tmp_path / "connector"))
        if failure is None:
            launcher.main(*args)
        else:
            with pytest.raises(SystemExit) as failed:
                launcher.main(*args)
            assert failed.value.code == 1
    log = actual_mgba_log()
    if failure is not None:
        stage = "client startup" if failure == "configuration" else "client watcher"
        assert f"{stage} failed (RuntimeError)" in log
    assert str(tmp_path) not in log
    assert "Traceback" not in log
    if failure != "configuration":
        ctx.shutdown.assert_awaited_once()


def test_retry_after_short_connector_export_does_not_conflict(tmp_path, monkeypatch):
    import errno
    from contextlib import contextmanager
    from pathlib import Path
    from worlds.kirbyam.mgba_launcher import export_connector

    target = tmp_path / "connector_bizhawkclient_mgba.lua"
    original = Path.open

    class PartialWriter:
        def __init__(self, stream):
            self.stream = stream
        def write(self, raw):
            self.stream.write(raw[:12])
            raise OSError(errno.ENOSPC, "disk full")

    @contextmanager
    def short_open(path, mode="r", *args, **kwargs):
        with original(path, mode, *args, **kwargs) as stream:
            yield PartialWriter(stream) if mode == "xb" and target.name in path.name else stream

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", short_open)
        with pytest.raises(OSError, match="disk full"):
            export_connector(tmp_path)

    assert not target.exists()
    assert not list(tmp_path.glob(".*.tmp"))
    assert export_connector(tmp_path) == target
    assert target.stat().st_size > 12


@pytest.mark.parametrize("conflict", [False, True])
def test_export_does_not_overwrite_target_created_after_preflight(tmp_path, monkeypatch, conflict):
    from worlds.kirbyam import mgba_launcher

    publish = mgba_launcher._publish_connector_file
    target = tmp_path / "connector_bizhawkclient_mgba.lua"

    def with_concurrent_writer(path, data):
        if path == target:
            path.write_bytes(b"user edit" if conflict else data)
        return publish(path, data)

    monkeypatch.setattr(mgba_launcher, "_publish_connector_file", with_concurrent_writer)
    if conflict:
        with pytest.raises(FileExistsError, match="Refusing to replace"):
            mgba_launcher.export_connector(tmp_path)
        assert target.read_bytes() == b"user edit"
    else:
        assert mgba_launcher.export_connector(tmp_path) == target
        assert mgba_launcher.export_connector(tmp_path) == target
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.asyncio
async def test_gui_init_failure_shuts_down_server_task():
    from ..mgba_transport import KirbyMGBATransport

    ctx = Mock()
    ctx.exit_event = asyncio.Event()
    ctx.shutdown = AsyncMock()
    ctx.ui = None
    with patch("CommonClient.server_loop", new_callable=AsyncMock), \
            patch.object(context, "BizHawkClientContext", return_value=ctx), \
            patch("worlds._bizhawk.disconnect") as disconnect:
        with pytest.raises(RuntimeError, match="mGBA client window"):
            await launcher._run_client(
                argparse.Namespace(connect=None, password=None), Path("connector.lua"), None, use_gui=True,
            )
    assert ctx.exit_event.is_set()
    assert isinstance(ctx.bizhawk_ctx, KirbyMGBATransport)
    disconnect.assert_called_once_with(ctx.bizhawk_ctx)
    ctx.shutdown.assert_awaited_once()
