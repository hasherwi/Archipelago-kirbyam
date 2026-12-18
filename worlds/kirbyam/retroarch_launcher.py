"""World-local RetroArch (mGBA core) client entry point preserving BizHawk/mGBA defaults."""
from __future__ import annotations

import argparse
import asyncio
import logging
from typing import TYPE_CHECKING, Any, cast
from typing_extensions import override

import Utils
from worlds._bizhawk import (
    ConnectionStatus,
    NotConnectedError,
    RequestFailedError,
    disconnect,
    get_hash,
    get_script_version,
    get_system,
    ping,
)
from worlds._bizhawk.client import AutoBizHawkClientRegister
from worlds._bizhawk.context import EXPECTED_SCRIPT_VERSION, AuthStatus, BizHawkClientContext

from .retroarch_transport import (
    DEFAULT_RETROARCH_PORT,
    RETROARCH_LOOPBACK_HOST,
    KirbyRetroArchTransport,
    validate_retroarch_port,
)

if TYPE_CHECKING:
    from Patch import RomMeta

logger = logging.getLogger("Client")


class KirbyRetroArchClientContext(BizHawkClientContext):
    """``BizHawkClientContext`` subclass titled for the opt-in RetroArch client."""

    @override
    def make_gui(self) -> Any:
        ui = cast(Any, super()).make_gui()
        ui.base_title = "Archipelago KirbyAM RetroArch Client"
        return ui


def _get_parser() -> argparse.ArgumentParser:
    from CommonClient import get_base_parser

    parser = get_base_parser()
    assert isinstance(parser, argparse.ArgumentParser)
    parser.add_argument("patch_file", default="", nargs="?", help="KirbyAM .apkirbyam patch (optional)")
    parser.add_argument(
        "--retroarch-port",
        type=int,
        default=DEFAULT_RETROARCH_PORT,
        help=(
            f"Local RetroArch UDP network command port on {RETROARCH_LOOPBACK_HOST} "
            f"(default: {DEFAULT_RETROARCH_PORT})"
        ),
    )
    return parser


def _patch_game(patch_file: str, *, use_gui: bool) -> tuple[RomMeta, str]:
    import Patch
    from .rom import base_rom_prompt

    if not patch_file.lower().endswith(".apkirbyam"):
        raise ValueError("The KirbyAM RetroArch launcher accepts only .apkirbyam patches")
    with base_rom_prompt(use_gui):
        metadata, output_file = Patch.create_rom_file(patch_file)
    logger.info("KirbyAM RetroArch: patched ROM created", extra={"NoStream": True, "skip_gui": True})
    return metadata, output_file


def _show_setup_instructions(port: int, patched_rom: str | None) -> None:
    if patched_rom is not None:
        logger.info("Patched ROM ready: %s. Open it manually in RetroArch.", patched_rom, extra={"NoFile": True})
    logger.info(
        "KirbyAM RetroArch mode: enable Settings > Network > Network Commands on %s:%d, "
        "load the mGBA core and patched ROM, and keep saves/states isolated per seed.",
        RETROARCH_LOOPBACK_HOST,
        port,
        extra={"NoFile": True},
    )


def _report_failure(stage: str, error: Exception, *, use_gui: bool) -> None:
    title = f"KirbyAM RetroArch {stage} failed"
    logger.error("%s (%s)", title, type(error).__name__)
    if use_gui and Utils.gui_enabled:
        try:
            Utils.messagebox(title, str(error), True)
            return
        except Exception as dialog_error:
            logger.error("KirbyAM RetroArch error dialog unavailable (%s)", type(dialog_error).__name__)
    logger.error("%s: %s", title, error, extra={"NoFile": True})


async def _clear_rom_session(ctx: BizHawkClientContext) -> None:
    if ctx.rom_hash is not None:
        if ctx.server is not None and not ctx.server.socket.closed:
            logger.info("RetroArch ROM changed or unloaded. Disconnecting from server.")
        ctx.rom_hash = None
        ctx.auth = None
        ctx.username = None
        ctx.client_handler = None
        ctx.finished_game = False
        await ctx.disconnect(False)


async def _connect_retroarch(ctx: BizHawkClientContext, transport: KirbyRetroArchTransport) -> bool:
    connect_task = asyncio.create_task(transport.connect(), name="RetroArchConnect")
    exit_task = asyncio.create_task(ctx.exit_event.wait(), name="ExitWait")
    await asyncio.wait([connect_task, exit_task], return_when=asyncio.FIRST_COMPLETED)
    if exit_task.done():
        connect_task.cancel()
        return False
    exit_task.cancel()
    if not connect_task.result():
        return False
    script_version = await get_script_version(transport)
    if script_version != EXPECTED_SCRIPT_VERSION:
        logger.info(
            "RetroArch connector protocol mismatch. Expected version %d but got %d. Disconnecting.",
            EXPECTED_SCRIPT_VERSION,
            script_version,
        )
        disconnect(transport)
        return False
    return True


async def _sync_handler_and_hash(
    ctx: BizHawkClientContext,
    transport: KirbyRetroArchTransport,
    last_no_handler: bool,
) -> tuple[bool, bool]:
    rom_hash = await get_hash(transport)
    if ctx.rom_hash is not None and ctx.rom_hash != rom_hash:
        await _clear_rom_session(ctx)
        no_handler = False
    else:
        no_handler = last_no_handler
    ctx.rom_hash = rom_hash

    if ctx.client_handler is None:
        system = await get_system(transport)
        ctx.client_handler = await AutoBizHawkClientRegister.get_handler(ctx, system)
        if ctx.client_handler is None:
            if not no_handler:
                logger.info(
                    "No handler was found for this game. Load a patched Kirby & The Amazing Mirror ROM "
                    "in the mGBA core."
                )
            return False, True
        logger.info("Running handler for %s", ctx.client_handler.game)
        return True, False
    return True, False


async def _watcher_step(
    ctx: BizHawkClientContext,
    transport: KirbyRetroArchTransport,
    showed_waiting: bool,
    showed_connected: bool,
    showed_no_handler: bool,
    last_error_message: str | None,
) -> tuple[bool, bool, bool, str | None]:
    try:
        if transport.connection_status == ConnectionStatus.NOT_CONNECTED:
            showed_connected = False
            if not showed_waiting:
                logger.info(
                    "Waiting to connect to RetroArch on %s:%d...",
                    transport.host,
                    transport.port,
                )
                showed_waiting = True
            if not await _connect_retroarch(ctx, transport):
                return showed_waiting, showed_connected, showed_no_handler, last_error_message
            showed_no_handler = False
            last_error_message = None

        showed_waiting = False
        await ping(transport)
        if not showed_connected:
            showed_connected = True
            logger.info("Connected to RetroArch (%s:%d)", transport.host, transport.port)

        ready, showed_no_handler = await _sync_handler_and_hash(ctx, transport, showed_no_handler)
        if not ready:
            return showed_waiting, showed_connected, showed_no_handler, last_error_message
        last_error_message = None
    except RequestFailedError as exc:
        reason = str(exc.args[0]) if exc.args else "RetroArch request failed"
        await _clear_rom_session(ctx)
        if reason != last_error_message:
            logger.info("RetroArch not ready: %s", reason)
            last_error_message = reason
        return showed_waiting, showed_connected, showed_no_handler, last_error_message
    except NotConnectedError:
        await _clear_rom_session(ctx)
        return showed_waiting, showed_connected, showed_no_handler, last_error_message

    if ctx.server is not None and not ctx.server.socket.closed:
        if ctx.auth_status == AuthStatus.NOT_AUTHENTICATED:
            Utils.async_start(ctx.server_auth(ctx.password_requested))
    else:
        ctx.auth_status = AuthStatus.NOT_AUTHENTICATED

    if ctx.client_handler is not None:
        await ctx.client_handler.game_watcher(ctx)
    return showed_waiting, showed_connected, showed_no_handler, last_error_message


async def _retroarch_game_watcher(ctx: BizHawkClientContext) -> None:
    transport = cast(KirbyRetroArchTransport, ctx.bizhawk_ctx)
    showed_waiting = False
    showed_connected = False
    showed_no_handler = False
    last_error_message: str | None = None

    while not ctx.exit_event.is_set():
        try:
            await asyncio.wait_for(ctx.watcher_event.wait(), ctx.watcher_timeout)
        except asyncio.TimeoutError:
            pass
        ctx.watcher_event.clear()
        if ctx.exit_event.is_set():
            return
        showed_waiting, showed_connected, showed_no_handler, last_error_message = await _watcher_step(
            ctx, transport, showed_waiting, showed_connected, showed_no_handler, last_error_message,
        )


async def _run_client(args: argparse.Namespace, patched_rom: str | None, *, use_gui: bool) -> bool:
    from CommonClient import server_loop

    port = validate_retroarch_port(args.retroarch_port)
    ctx = KirbyRetroArchClientContext(args.connect, args.password)
    ctx.bizhawk_ctx = KirbyRetroArchTransport(port=port)
    ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")

    def _on_start(*_args: Any) -> None:
        _show_setup_instructions(port, patched_rom)

    try:
        if use_gui:
            cast(Any, ctx).run_gui()
            if ctx.ui is None:
                raise RuntimeError("Could not initialize the RetroArch client window")
            cast(Any, ctx.ui).bind(on_start=_on_start)
        else:
            _show_setup_instructions(port, patched_rom)
        cast(Any, ctx).run_cli()
        watcher_task = asyncio.create_task(_retroarch_game_watcher(ctx), name="RetroArchGameWatcher")
        try:
            await watcher_task
        except Exception as exc:
            _report_failure("client watcher", exc, use_gui=use_gui)
            return False
    finally:
        ctx.exit_event.set()
        disconnect(ctx.bizhawk_ctx)
        await cast(Any, ctx).shutdown()
    return True


def main(*launch_args: str) -> None:
    """Patch through world-local code and run the opt-in RetroArch client."""
    import colorama  # type: ignore[import-untyped]
    import CommonClient

    args = _get_parser().parse_args(launch_args)
    Utils.init_logging("KirbyAMRetroArchClient", exception_logger="Client")
    colorama.just_fix_windows_console()
    gui_enabled = bool(getattr(CommonClient, "gui_enabled", False))
    use_gui = gui_enabled and not getattr(args, "nogui", False)
    stage = "patch selection"
    try:
        validate_retroarch_port(args.retroarch_port)
        if not args.patch_file and use_gui:
            args.patch_file = Utils.open_filename(
                "KirbyAM patch (cancel to connect without patching)",
                [("KirbyAM patch", (".apkirbyam",))],
            ) or ""
        patched_rom = None
        if args.patch_file:
            stage = "ROM patch"
            metadata, patched_rom = _patch_game(args.patch_file, use_gui=use_gui)
            if patch_server := metadata.get("server"):
                args.connect = patch_server
        logger.info(
            "Use RetroArch with the mGBA core and Network Commands enabled on 127.0.0.1. "
            "Verified on Linux RetroArch 1.18.0 + libretro-mgba 0.10.2."
        )
        stage = "client startup"
        clean_exit = asyncio.run(_run_client(args, patched_rom, use_gui=use_gui))
    except Exception as exc:
        _report_failure(stage, exc, use_gui=use_gui)
        clean_exit = False
    finally:
        colorama.deinit()
    if not use_gui and not clean_exit:
        raise SystemExit(1)


if __name__ == "__main__":
    import sys

    main(*sys.argv[1:])
