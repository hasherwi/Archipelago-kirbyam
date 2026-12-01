"""Tests for KirbyAM test logging support."""

import logging
import uuid

import pytest


@pytest.mark.asyncio
async def test_kirbyam_test_logging_records_protocol_traffic(
    tmp_path,
    mock_bizhawk_context,
    mock_bizhawk_read,
    mock_bizhawk_write,
    caplog,
) -> None:
    test_log_file = tmp_path / "kirbyam-test-logging.log"
    test_logger = logging.getLogger("worlds.kirbyam.test")
    previous_level = test_logger.level
    test_file_handler = logging.FileHandler(test_log_file, mode="w", encoding="utf-8")
    test_file_handler.setLevel(logging.DEBUG)
    test_logger.setLevel(logging.DEBUG)
    test_logger.addHandler(test_file_handler)
    caplog.set_level(logging.DEBUG)
    try:
        marker = f"TEST_MARKER {uuid.uuid4().hex}"
        test_logger.info(marker)

        await mock_bizhawk_read(mock_bizhawk_context.bizhawk_ctx, [(0x0203B000, 4, "System Bus")])
        await mock_bizhawk_write(mock_bizhawk_context.bizhawk_ctx, [(0x0203B004, (1).to_bytes(4, "little"), "System Bus")])
        await mock_bizhawk_context.send_msgs([{"cmd": "LocationChecks", "locations": [3860101]}])

        for handler in logging.getLogger().handlers:
            flush = getattr(handler, "flush", None)
            if callable(flush):
                flush()
        test_file_handler.flush()

        assert test_log_file.exists()
        log_text = test_log_file.read_text(encoding="utf-8", errors="replace")
        marker_index = log_text.rfind(marker)
        assert marker_index != -1
        log_section = log_text[marker_index:]
        assert "bizhawk.read" in log_section
        assert "bizhawk.write" in log_section
        assert "ap.send_msgs" in log_section
        assert "bizhawk.read" in caplog.text
        assert "bizhawk.write" in caplog.text
        assert "ap.send_msgs" in caplog.text
    finally:
        test_logger.removeHandler(test_file_handler)
        test_file_handler.close()
        test_logger.setLevel(previous_level)


@pytest.mark.parametrize("client_name", ["BizHawkClient", "KirbyAMmGBAClient"])
def test_default_client_logging_keeps_routine_debug_file_only(client_name, tmp_path, monkeypatch, capsys):
    import sys

    import Utils
    from CommonClient import logger as client_logger
    from ..client import KirbyAmClient

    root = logging.getLogger()
    websockets = logging.getLogger("websockets")
    root_handlers = root.handlers
    root_level, client_level, websocket_level = root.level, client_logger.level, websockets.level
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(Utils, "user_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    # Exercise the real Archipelago sinks without touching pytest's handlers.
    root.handlers = []
    try:
        Utils.init_logging(client_name, exception_logger="Client")
        client_logger.setLevel(logging.NOTSET)
        assert client_logger.getEffectiveLevel() == logging.INFO
        client = KirbyAmClient()
        for level in (logging.INFO, logging.DEBUG):
            # A single diagnostic logger should be used regardless of the parent threshold.
            client_logger.setLevel(level)
            client._log_verbose("debug", "native evidence: awaiting server acknowledgement")
        client._log_client("warning", "slot mismatch: load the matching ROM")

        log_text = next((tmp_path / "logs").glob(f"{client_name}_*.txt")).read_text(encoding="utf-8-sig")
        diagnostic_lines = [line for line in log_text.splitlines() if "native evidence" in line]
        assert len(diagnostic_lines) == 2
        assert all(line.startswith("[Client.KirbyAMDiagnostics at ") for line in diagnostic_lines)
        assert "slot mismatch: load the matching ROM" in log_text
        stdout = capsys.readouterr().out
        assert "native evidence" not in stdout
        assert "slot mismatch: load the matching ROM" in stdout
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = root_handlers
        root.setLevel(root_level)
        client_logger.setLevel(client_level)
        websockets.setLevel(websocket_level)


def test_invalid_generation_settings_log_stage_seed_and_profile(caplog):
    import json
    from types import SimpleNamespace

    from Options import OptionError
    from ..generation_logging import GENERATION_DIAGNOSTIC, log_option_validation_rejections
    from ..options import validate_generation_options

    options = SimpleNamespace(goal=SimpleNamespace(value=-1))
    world = SimpleNamespace(player=2, options=options, multiworld=SimpleNamespace(seed=12345))
    caplog.set_level(logging.INFO, logger="Kirby & The Amazing Mirror")
    with pytest.raises(OptionError, match="unsupported goal value"):
        with log_option_validation_rejections(world):
            validate_generation_options(options, "test slot")
    (diagnostic,) = [record.message for record in caplog.records if record.message.startswith(GENERATION_DIAGNOSTIC)]
    assert json.loads(diagnostic.removeprefix(GENERATION_DIAGNOSTIC)) == {
        "schema": 1, "kind": "invalid_settings", "stage": "option_validation",
        "reason": "invalid_option_value", "seed": 12345, "player": 2,
        "profile": {"goal": -1}, "source_policy_seed": None,
    }

def test_unexpected_validation_error_is_not_labeled_invalid_settings(caplog):
    from ..generation_logging import GENERATION_DIAGNOSTIC, log_option_validation_rejections

    caplog.set_level(logging.INFO, logger="Kirby & The Amazing Mirror")
    with pytest.raises(ValueError, match="internal programming error"):
        with log_option_validation_rejections(object()):
            raise ValueError("internal programming error")
    assert GENERATION_DIAGNOSTIC not in caplog.text


@pytest.mark.asyncio
async def test_default_logs_omit_unchanged_ownership_polls(mock_bizhawk_context, monkeypatch, caplog):
    from unittest.mock import AsyncMock

    from .. import client as client_module

    client = client_module.KirbyAmClient()
    client.initialize_client()

    async def read_zero(_context, reads):
        return [bytes(width) for _, width, _ in reads]

    read = AsyncMock(side_effect=read_zero)
    write = AsyncMock()
    monkeypatch.setattr(client_module.bizhawk, "read", read)
    monkeypatch.setattr(client_module.bizhawk, "write", write)
    monkeypatch.setattr(client, "_ap_owned_native_shard_bits", lambda _: 0)
    monkeypatch.setattr(client, "_ap_owned_native_map_bits", lambda _: 0)

    for _ in range(3):
        await client._reconcile_native_shard_ownership(mock_bizhawk_context)
        await client._reconcile_native_map_ownership(mock_bizhawk_context)
    assert read.await_count == 6
    assert "additive-preserve" not in caplog.text
    write.assert_not_awaited()

    # Restores still get recorded at the same default configuration.
    monkeypatch.setattr(client, "_ap_owned_native_shard_bits", lambda _: 1)
    monkeypatch.setattr(client, "_ap_owned_native_map_bits", lambda _: 1)
    await client._reconcile_native_shard_ownership(mock_bizhawk_context)
    await client._reconcile_native_map_ownership(mock_bizhawk_context)
    assert write.await_count == 2
    assert caplog.text.count("reconciled shard ownership") == 1
    assert caplog.text.count("reconciled native map ownership") == 1
    assert "write-restore" not in caplog.text
