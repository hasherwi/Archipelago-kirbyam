"""World-local mGBA entry point; reuse AP's unmodified BizHawk protocol client."""
from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
import pkgutil
from typing import TYPE_CHECKING

import Utils

if TYPE_CHECKING:
    from Patch import RomMeta

logger = logging.getLogger("Client")
_CONNECTOR_FILES = ("connector_bizhawkclient_mgba.lua", "LICENSE.bhc-substitutes", "README.md")


def export_connector(destination: Path) -> Path:
    """Materialize zipped APWorld assets beside AP's existing Lua dependencies.

    Never replace different existing files: the player may have edited them or
    chosen a directory holding another connector version. Choose a fresh directory
    to upgrade. Read all inputs and detect conflicts before creating output files.
    """
    package = __package__
    if not package:
        raise RuntimeError("Run the world launcher through Archipelago or python -m")
    contents: dict[str, bytes] = {}
    for name in _CONNECTOR_FILES:
        data = pkgutil.get_data(package, f"mgba/{name}")
        if data is None:
            raise FileNotFoundError(f"KirbyAM mGBA resource missing: {name}")
        contents[name] = data
    for name in ("base64.lua", "json.lua"):
        contents[name] = Path(Utils.local_path("data", "lua", name)).read_bytes()
    for name, data in contents.items():
        target = destination / name
        if target.exists() and target.read_bytes() != data:
            raise FileExistsError(f"Refusing to replace {target}; select a fresh --connector-dir")
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in contents.items():
        target = destination / name
        if not target.exists():
            # Exclusive creation also protects a file created after the preflight.
            with target.open("xb") as output:
                output.write(data)
    return destination / _CONNECTOR_FILES[0]


def _get_parser() -> argparse.ArgumentParser:
    from CommonClient import get_base_parser
    parser = get_base_parser()
    parser.add_argument("patch_file", default="", nargs="?", help="KirbyAM .apkirbyam patch (optional)")
    parser.add_argument("--connector-dir", type=Path, default=None,
                        help="Export the connector here; use a fresh directory when upgrading")
    return parser


def _patch_game(patch_file: str) -> tuple[RomMeta, str]:
    import Patch
    if not patch_file.lower().endswith(".apkirbyam"):
        raise ValueError("The KirbyAM mGBA launcher accepts only .apkirbyam patches")
    _ensure_base_rom_valid()
    metadata, output_file = Patch.create_rom_file(patch_file)
    logger.info("KirbyAM mGBA: patched ROM created", extra={"NoStream": True, "skip_gui": True})
    return metadata, output_file


def _ensure_base_rom_valid() -> None:
    # Keep Kirby-specific preflight inside the APWorld; stock AP need not carry
    # this fork's helper in the shared BizHawk context module.
    import settings
    cfg = settings.get_settings()
    kirby_settings = cfg.kirby_am_settings
    rom_cls = getattr(type(kirby_settings), "KirbyAmRomFile")
    rom_path = str(kirby_settings.rom_file)
    try:
        rom_cls.validate(rom_path)
    except (ValueError, FileNotFoundError, OSError):
        if settings.no_gui:
            raise
        replacement = rom_cls(rom_path).browse()
        if replacement is None:
            raise FileNotFoundError("KirbyAM base ROM validation failed; no replacement selected")
        rom_cls.validate(str(replacement))
        kirby_settings.rom_file = replacement
        cfg.save()


def _show_setup_paths(connector: Path, patched_rom: str | None) -> None:
    # The user's paths are needed to set up mGBA, not to diagnose it remotely.
    if patched_rom is not None:
        logger.info("Patched ROM ready: %s. Open it manually in mGBA.", patched_rom, extra={"NoFile": True})
    logger.info("KirbyAM mGBA mode: open the patched ROM and load %s in Tools > Scripting.",
                connector, extra={"NoFile": True})


def _report_failure(stage: str, error: Exception, *, use_gui: bool) -> None:
    # Exception messages and tracebacks can include user paths. Keep them local.
    title = f"KirbyAM mGBA {stage} failed"
    logger.error("%s (%s)", title, type(error).__name__)
    if use_gui and Utils.gui_enabled:
        try:
            Utils.messagebox(title, str(error), True)
            return
        except Exception as dialog_error:
            logger.error("KirbyAM mGBA error dialog unavailable (%s)", type(dialog_error).__name__)
    logger.error("%s: %s", title, error, extra={"NoFile": True})


async def _run_client(
    args: argparse.Namespace, connector: Path, patched_rom: str | None, *, use_gui: bool,
) -> None:
    from CommonClient import server_loop
    from worlds._bizhawk import disconnect
    from worlds._bizhawk.context import BizHawkClientContext, _game_watcher
    from .mgba_transport import KirbyMGBATransport
    ctx = BizHawkClientContext(args.connect, args.password)
    ctx.bizhawk_ctx = KirbyMGBATransport()
    ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")
    if use_gui:
        ctx.run_gui()
        # run_gui() schedules Kivy. Its on_start event follows construction
        # of the log panel, which does not replay earlier records.
        if ctx.ui is None:
            raise RuntimeError("Could not initialize the mGBA client window")
        ctx.ui.bind(on_start=lambda *_: _show_setup_paths(connector, patched_rom))
    else:
        _show_setup_paths(connector, patched_rom)
    ctx.run_cli()
    watcher_task = asyncio.create_task(_game_watcher(ctx), name="GameWatcher")
    try:
        await watcher_task
    except Exception as exc:
        _report_failure("client watcher", exc, use_gui=use_gui)
    finally:
        ctx.exit_event.set()
        disconnect(ctx.bizhawk_ctx)
        await ctx.shutdown()


def main(*launch_args: str) -> None:
    """Patch/export through world-local code; never launch or reconfigure an emulator."""
    import colorama
    from CommonClient import gui_enabled
    args = _get_parser().parse_args(launch_args)
    Utils.init_logging("KirbyAMmGBAClient", exception_logger="Client")
    colorama.just_fix_windows_console()
    use_gui = gui_enabled and not getattr(args, "nogui", False)
    stage = "patch selection"
    try:
        if not args.patch_file and use_gui:
            args.patch_file = Utils.open_filename(
                "KirbyAM patch (cancel to connect without patching)",
                [("KirbyAM patch", (".apkirbyam",))],
            ) or ""
        stage = "connector export"
        connector_dir = args.connector_dir or Path(Utils.user_path("kirbyam", "mgba-connector"))
        connector = export_connector(connector_dir)
        patched_rom = None
        if args.patch_file:
            stage = "ROM patch"
            metadata, patched_rom = _patch_game(args.patch_file)
            if "server" in metadata:
                args.connect = metadata["server"]
        logger.info("Use mGBA 0.10+ with scripting and only one connector instance. Notices appear in the "
                    "Archipelago Connector text panel, not over the game image. Shared transport logs still "
                    "use the name BizHawk; protocol 1 does not identify the emulator.")
        stage = "client startup"
        asyncio.run(_run_client(args, connector, patched_rom, use_gui=use_gui))
    except Exception as exc:
        _report_failure(stage, exc, use_gui=use_gui)
    finally:
        colorama.deinit()


if __name__ == "__main__":
    import sys
    main(*sys.argv[1:])
