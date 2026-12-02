"""Real Kirby hosting isolation with an occupied default and concurrent listeners."""
import errno
import json
import shutil
import socket
import time
from pathlib import Path
from typing import Any, Callable, cast

import pytest

from test.hosting.serve import LocalServeGame
from Utils import version_tuple
from websockets.sync.client import ClientConnection, connect

from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
from .test_hosting_integration import FIXTURE_YAML, _read_room_info_with_retry

read_room_info = cast(Callable[[str], tuple[dict[str, Any], dict[str, Any]]], _read_room_info_with_retry)


def _kirby_connect(websocket: ClientConnection) -> dict[str, Any]:
    assert json.loads(websocket.recv(10))[0]["cmd"] == "RoomInfo"
    websocket.send(json.dumps([{
        "cmd": "Connect",
        "game": "Kirby & The Amazing Mirror",
        "name": "KirbyAM Test",
        "password": None,
        "uuid": "",
        "version": {"class": "Version", **version_tuple._asdict()},
        "items_handling": 0,
        "tags": [],
        "slot_data": False,
    }]))
    packet = json.loads(websocket.recv(10))[0]
    assert packet["cmd"] == "Connected", packet
    return packet


def test_concurrent_kirby_hosts_ignore_occupied_default_port(tmp_path: Path) -> None:
    archive = generate_archive_from_fixture(FIXTURE_YAML, tmp_path / "first", seed=367)
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second_archive = second_dir / archive.name
    shutil.copy2(archive, second_archive)
    assert "KirbyAM Test" in load_multidata_from_archive(second_archive)["connect_names"]

    # An already occupied default is also a valid setup; never close another test's listener.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        try:
            occupied.bind(("127.0.0.1", 38281))
            occupied.listen()
        except OSError as error:
            if error.errno not in (errno.EADDRINUSE, 10048):
                raise
        with LocalServeGame(archive) as first, LocalServeGame(second_archive) as second:
            assert first.address != second.address
            assert not first.address.endswith(":38281") and not second.address.endswith(":38281")
            for host in (first, second):
                room_info, packages = read_room_info(host.address)
                assert {"Kirby & The Amazing Mirror", "Archipelago"} <= set(room_info["games"])
                assert {"Kirby & The Amazing Mirror", "Archipelago"} <= set(packages)
            with connect(f"ws://{first.address}") as websocket:
                packet = _kirby_connect(websocket)
                collected_location = packet["missing_locations"][0]
                websocket.send(json.dumps([{"cmd": "LocationChecks", "locations": [collected_location]}]))
                # Wait for the server to acknowledge before shutting it down.
                deadline = time.monotonic() + 10
                while (remaining := deadline - time.monotonic()) > 0:
                    packets = json.loads(websocket.recv(remaining))
                    if any(collected_location in update.get("checked_locations", []) for update in packets):
                        break
                else:
                    pytest.fail(f"Host did not acknowledge check {collected_location}")
        assert first._exitcode == second._exitcode == 0
        assert first._proc is None and second._proc is None
        assert archive.with_suffix(".apsave").is_file()
        assert second_archive.with_suffix(".apsave").is_file()

    # The other shared-helper caller relies on persisted checks after a normal stop/restart.
    with LocalServeGame(archive) as restarted:
        with connect(f"ws://{restarted.address}") as websocket:
            assert collected_location in _kirby_connect(websocket)["checked_locations"]
    assert restarted._exitcode == 0 and restarted._proc is None
