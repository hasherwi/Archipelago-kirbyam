"""Both launch routes must honor Kirby's world-local base ROM selection."""

from hashlib import md5
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import settings
import Utils
from worlds._bizhawk import context

from .. import KirbyAmSettings, mgba_launcher
from .. import rom


@pytest.fixture
def base_rom_patch(tmp_path, monkeypatch):
    """Use AP's real Path, validator and generic patch entry point, no game ROM."""
    wrong = tmp_path / "wrong.gba"
    wrong.write_bytes(b"Wrong fixture")
    valid = tmp_path / "valid.gba"
    valid.write_bytes(b"Valid fixture")
    name = tmp_path / "seed.apkirbyam"
    settings_group = KirbyAmSettings()
    rom_type = settings_group.KirbyAmRomFile
    settings_group.rom_file = rom_type(str(wrong))
    cfg = SimpleNamespace(kirby_am_settings=settings_group, save=Mock())
    monkeypatch.setattr(rom, "get_settings", lambda: cfg)
    monkeypatch.setattr(settings, "no_gui", False)
    monkeypatch.setattr(Utils, "gui_enabled", True)
    monkeypatch.setattr(Utils, "user_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    monkeypatch.setattr(rom_type, "md5s", [md5(valid.read_bytes()).hexdigest()])
    # Exercise AP patch input/dispatch without applying game-specific bsdiff.
    monkeypatch.setattr(rom.KirbyAmProcedurePatch, "procedure", [])
    monkeypatch.setattr(rom.KirbyAmProcedurePatch, "get_source_data_with_cache",
                        classmethod(lambda cls: cls.get_source_data()))
    rom.KirbyAmProcedurePatch(str(name), player=1, player_name="Test").write()
    return name, wrong, valid, cfg


@pytest.mark.parametrize("missing", [False, True])
def test_bizhawk_open_patch_recovers_and_saves_base_rom(base_rom_patch, monkeypatch, missing):
    name, wrong, valid, cfg = base_rom_patch
    if missing:
        wrong.unlink()
    select = Mock(return_value=str(valid))
    monkeypatch.setattr(Utils, "open_filename", select)
    schedule_emulator = Mock()
    monkeypatch.setattr(context, "_run_game", Mock(return_value=None))
    monkeypatch.setattr(context.Utils, "async_start", schedule_emulator)

    metadata = context._patch_and_run_game(str(name))

    assert metadata["player"] == 1
    select.assert_called_once()
    cfg.save.assert_called_once()
    assert Path(cfg.kirby_am_settings.rom_file).read_bytes() == valid.read_bytes()
    assert name.with_suffix(".gba").read_bytes() == valid.read_bytes()
    schedule_emulator.assert_called_once()


@pytest.mark.parametrize("missing", [False, True])
def test_mgba_explicit_nogui_never_browses_for_base_rom(base_rom_patch, monkeypatch, missing):
    name, wrong, _valid, cfg = base_rom_patch
    if missing:
        wrong.unlink()
    select = Mock(side_effect=AssertionError("headless launcher tried to open a file picker"))
    monkeypatch.setattr(Utils, "open_filename", select)

    expected_error = FileNotFoundError if missing else ValueError
    message = None if missing else "File hash does not match"
    with pytest.raises(expected_error, match=message) as error:
        mgba_launcher._patch_game(str(name), use_gui=False)
    if missing:
        assert error.value.filename == str(wrong)

    select.assert_not_called()
    cfg.save.assert_not_called()
    assert not name.with_suffix(".gba").exists()


def test_mgba_gui_recovers_wrong_rom_without_launching_bizhawk(base_rom_patch, monkeypatch):
    name, _wrong, valid, cfg = base_rom_patch
    select = Mock(return_value=str(valid))
    monkeypatch.setattr(Utils, "open_filename", select)

    metadata, output = mgba_launcher._patch_game(str(name), use_gui=True)

    assert metadata["player"] == 1
    assert Path(output).read_bytes() == valid.read_bytes()
    select.assert_called_once()
    cfg.save.assert_called_once()


def test_mgba_main_passes_nogui_to_rom_selection(base_rom_patch, monkeypatch):
    import CommonClient

    name, wrong, _valid, cfg = base_rom_patch
    wrong.unlink()
    monkeypatch.setattr(CommonClient, "gui_enabled", True)
    monkeypatch.setattr(Utils, "init_logging", Mock())
    select = Mock()
    monkeypatch.setattr(Utils, "open_filename", select)
    monkeypatch.setattr(mgba_launcher, "export_connector", Mock(return_value=Path("connector.lua")))
    failure = Mock()
    monkeypatch.setattr(mgba_launcher, "_report_failure", failure)

    with pytest.raises(SystemExit) as exit_status:
        mgba_launcher.main(str(name), "--nogui")

    assert exit_status.value.code == 1
    select.assert_not_called()
    cfg.save.assert_not_called()
    assert isinstance(failure.call_args.args[1], FileNotFoundError)
    assert failure.call_args.kwargs["use_gui"] is False


def test_bizhawk_open_patch_cancel_keeps_configured_rom(base_rom_patch, monkeypatch):
    name, wrong, _valid, cfg = base_rom_patch
    select = Mock(return_value=None)
    monkeypatch.setattr(Utils, "open_filename", select)
    message = Mock()
    monkeypatch.setattr(Utils, "messagebox", message)

    assert context._patch_and_run_game(str(name)) == {}

    select.assert_called_once()
    cfg.save.assert_not_called()
    assert object.__getattribute__(cfg.kirby_am_settings, "rom_file") == str(wrong)
    assert not name.with_suffix(".gba").exists()
    assert "No replacement" in message.call_args.args[1]


@pytest.mark.parametrize("patch_server", ["", "hosted.example:38281"])
def test_mgba_open_patch_preserves_explicit_connect_when_archive_has_no_server(
    base_rom_patch, monkeypatch, patch_server,
):
    name, _, valid, cfg = base_rom_patch
    cfg.kirby_am_settings.rom_file = cfg.kirby_am_settings.KirbyAmRomFile(str(valid))
    rom.KirbyAmProcedurePatch(str(name), player=1, player_name="Test", server=patch_server).write()
    monkeypatch.setattr(mgba_launcher.Utils, "init_logging", Mock())
    monkeypatch.setattr(mgba_launcher, "_run_client", run := AsyncMock())

    mgba_launcher.main(str(name), "--nogui", "--connect", "localhost:38281",
                       "--connector-dir", str(name.parent / "connector"))

    run.assert_awaited_once()
    assert run.await_args.args[0].connect == (patch_server or "localhost:38281")
    assert name.with_suffix(".gba").read_bytes() == valid.read_bytes()


@pytest.mark.parametrize("select_replacement", [False, True])
def test_patcher_hashes_the_same_rom_bytes_it_returns(base_rom_patch, monkeypatch, select_replacement):
    import builtins
    import os
    from contextlib import contextmanager

    name, _wrong, valid, cfg = base_rom_patch
    expected = valid.read_bytes()
    rom_type = cfg.kirby_am_settings.KirbyAmRomFile
    source = valid
    if select_replacement:
        monkeypatch.setattr(Utils, "open_filename", Mock(return_value=str(source)))
        installed = Path(rom_type(rom_type.copy_to).resolve())
        installed.write_bytes(b"Older invalid copy")
    else:
        cfg.kirby_am_settings.rom_file = rom_type(str(source))
    replacement = name.parent / "synced.gba"
    changed = b"Local sync replaced the selected file"
    replacement.write_bytes(changed)
    open_read_counts = 0

    actual_open = builtins.open

    @contextmanager
    def replace_after_read(file):
        nonlocal open_read_counts
        with file:
            yield file
        open_read_counts += 1
        if open_read_counts == 1:
            os.replace(replacement, source)

    def simulate_sync(path, mode="r", *args, **kwargs):
        stream = actual_open(path, mode, *args, **kwargs)
        return replace_after_read(stream) if os.fspath(path) == str(source) and mode == "rb" else stream

    monkeypatch.setattr(builtins, "open", simulate_sync)
    _, output = mgba_launcher._patch_game(str(name), use_gui=select_replacement)
    assert source.read_bytes() == changed
    assert Path(output).read_bytes() == expected
    assert open_read_counts == 1
    assert cfg.save.call_count == int(select_replacement)


    if select_replacement:
        assert installed.read_bytes() == expected


@pytest.mark.parametrize("launcher", ["bizhawk", "mgba"])
def test_can_reselect_already_installed_default_rom(base_rom_patch, monkeypatch, launcher):
    name, wrong, valid, cfg = base_rom_patch
    wrong.unlink()
    rom_type = cfg.kirby_am_settings.KirbyAmRomFile
    installed = Path(rom_type(rom_type.copy_to).resolve())
    installed.write_bytes(valid.read_bytes())
    select = Mock(return_value=str(installed))
    monkeypatch.setattr(Utils, "open_filename", select)
    monkeypatch.setattr(Utils, "messagebox", Mock())
    if launcher == "bizhawk":
        monkeypatch.setattr(context, "_run_game", Mock())
        monkeypatch.setattr(context.Utils, "async_start", Mock())
        assert context._patch_and_run_game(str(name)).get("player") == 1
    else:
        assert mgba_launcher._patch_game(str(name), use_gui=True)[0]["player"] == 1
    cfg.save.assert_called_once()
    assert name.with_suffix(".gba").read_bytes() == installed.read_bytes()


def test_invalid_selection_preserves_existing_installation(base_rom_patch, monkeypatch):
    name, wrong, valid, cfg = base_rom_patch
    rom_type = cfg.kirby_am_settings.KirbyAmRomFile
    installed = Path(rom_type(rom_type.copy_to).resolve())
    installed.write_bytes(valid.read_bytes())
    monkeypatch.setattr(Utils, "open_filename", Mock(return_value=str(wrong)))

    with pytest.raises(ValueError, match="File hash does not match"):
        mgba_launcher._patch_game(str(name), use_gui=True)

    cfg.save.assert_not_called()
    assert installed.read_bytes() == valid.read_bytes()
    assert not name.with_suffix(".gba").exists()


def test_failed_base_rom_publish_leaves_previous_copy_and_settings(base_rom_patch, monkeypatch):
    name, wrong, valid, cfg = base_rom_patch
    rom_type = cfg.kirby_am_settings.KirbyAmRomFile
    installed = Path(rom_type(rom_type.copy_to).resolve())
    previous = b"Earlier installation"
    installed.write_bytes(previous)
    monkeypatch.setattr(Utils, "open_filename", Mock(return_value=str(valid)))

    def fail_replace(staged, destination):
        assert destination == installed
        assert staged.read_bytes() == valid.read_bytes()
        assert installed.read_bytes() == previous
        raise PermissionError("fixture destination locked")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(PermissionError, match="destination locked"):
        mgba_launcher._patch_game(str(name), use_gui=True)

    cfg.save.assert_not_called()
    assert object.__getattribute__(cfg.kirby_am_settings, "rom_file") == str(wrong)
    assert installed.read_bytes() == previous
    assert not list(installed.parent.glob(f".{installed.name}.*.tmp"))
    assert not name.with_suffix(".gba").exists()
