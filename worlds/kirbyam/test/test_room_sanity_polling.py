"""Room-sanity polling tests for native gVisitedDoors -> LocationChecks mapping."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from . import patch_client_loggers

import pytest

from ..client import KirbyAmClient
from ..data import data


def _room_visit_bytes(*visited_doors_idx: int) -> bytes:
    payload = bytearray(0x120 * 2)
    for doors_idx in visited_doors_idx:
        if 0 <= doors_idx < 0x120:
            offset = doors_idx * 2
            payload[offset:offset + 2] = (0x8000).to_bytes(2, "little")
    return bytes(payload)


@pytest.mark.asyncio
async def test_poll_room_sanity_sends_location_checks_for_visited_doors(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["room_sanity"] = True
    mock_bizhawk_context.checked_locations = set()

    room_1_central_circle_data = data.locations["ROOM_SANITY_1_CENTRAL_CIRCLE"]
    room_1_27_data = data.locations["ROOM_SANITY_1_27"]
    room_1_central_circle = room_1_central_circle_data.location_id
    room_1_27 = room_1_27_data.location_id
    assert room_1_central_circle_data.bit_index is not None
    assert room_1_27_data.bit_index is not None

    with patch.dict(data.native_ram_addresses, {"room_visit_flags_native": 0x02028CA0}, clear=False), \
         patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        # Derive visited bits from current location metadata instead of hard-coding doorsIdx constants.
        mock_read.return_value = [_room_visit_bytes(room_1_central_circle_data.bit_index, room_1_27_data.bit_index)]

        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [room_1_central_circle, room_1_27]}
    ])


@pytest.fixture(scope="module")
def room_sanity_off_seed():
    from test.general import setup_multiworld

    from .. import KirbyAmWorld

    multiworld = setup_multiworld(KirbyAmWorld, seed=1054, options={"room_sanity": 0})
    return multiworld.worlds[1].fill_slot_data()


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata", ["generated", "missing", "empty", "non-landmark", "malformed"])
async def test_room_sanity_off_uses_catalog_and_server_locations(
    mock_bizhawk_context, room_sanity_off_seed, metadata,
):
    from ..client import _current_seed_slot

    client = KirbyAmClient()
    client.initialize_client()
    landmarks = [location for location in data.locations.values() if "CoreLandmark" in location.tags]
    assert len(landmarks) == 8 and all(location.bit_index is not None for location in landmarks)
    landmark_ids = sorted(location.location_id for location in landmarks)
    optional = data.locations["ROOM_SANITY_1_CENTRAL_CIRCLE"]
    assert optional.bit_index is not None and optional.location_id not in landmark_ids

    slot = dict(room_sanity_off_seed)
    assert not slot["room_sanity"]
    assert slot["core_landmark_location_ids"] == landmark_ids
    if metadata == "missing":
        del slot["core_landmark_location_ids"]
    elif metadata == "empty":
        slot["core_landmark_location_ids"] = []
    elif metadata == "non-landmark":
        slot["core_landmark_location_ids"] = [optional.location_id]
    elif metadata == "malformed":
        slot["core_landmark_location_ids"] = "not a list"
    assert _current_seed_slot(slot)
    mock_bizhawk_context.slot_data = slot
    mock_bizhawk_context.checked_locations = set()
    # Include the visited optional room in the server test set to prove the
    # catalog still selects landmarks only. Suppress one visited landmark on the second poll.
    mock_bizhawk_context.server_locations = {*landmark_ids, optional.location_id}
    flags = _room_visit_bytes(*(location.bit_index for location in landmarks), optional.bit_index)
    with patch("worlds.kirbyam.client.bizhawk.read", AsyncMock(return_value=[flags])):
        await client._poll_room_sanity_locations(mock_bizhawk_context)
        mock_bizhawk_context.server_locations.remove(landmark_ids[-1])
        await client._poll_room_sanity_locations(mock_bizhawk_context)
    assert [call.args[0] for call in mock_bizhawk_context.send_msgs.await_args_list] == [
        [{"cmd": "LocationChecks", "locations": landmark_ids}],
        [{"cmd": "LocationChecks", "locations": landmark_ids[:-1]}],
    ]


@pytest.mark.asyncio
async def test_poll_room_sanity_dedupes_already_server_acknowledged(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["room_sanity"] = True
    room_1_central_circle_data = data.locations["ROOM_SANITY_1_CENTRAL_CIRCLE"]
    room_1_central_circle = room_1_central_circle_data.location_id
    assert room_1_central_circle_data.bit_index is not None
    mock_bizhawk_context.checked_locations = {room_1_central_circle}

    with patch.dict(data.native_ram_addresses, {"room_visit_flags_native": 0x02028CA0}, clear=False), \
         patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [_room_visit_bytes(room_1_central_circle_data.bit_index)]

        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()
    mock_logger.debug.assert_called_once()
    debug_args = mock_logger.debug.call_args.args
    assert "dedupe suppressed room-sanity LocationChecks" in debug_args[0]
    assert debug_args[1] == [room_1_central_circle]


@pytest.mark.asyncio
async def test_poll_room_sanity_skips_when_address_missing(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["room_sanity"] = True

    native_without_room_visits = {
        key: value
        for key, value in data.native_ram_addresses.items()
        if key != "room_visit_flags_native"
    }

    with patch.dict(data.native_ram_addresses, native_without_room_visits, clear=True), \
         patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconnect_room_sanity_resends_once_then_dedupes(mock_bizhawk_context):
    """Reconnect-equivalent room polling should resend once then dedupe after server ack."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["room_sanity"] = True
    room_1_central_circle_data = data.locations["ROOM_SANITY_1_CENTRAL_CIRCLE"]
    room_1_central_circle = room_1_central_circle_data.location_id
    assert room_1_central_circle_data.bit_index is not None
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.native_ram_addresses, {"room_visit_flags_native": 0x02028CA0}, clear=False), \
         patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        # First poll: visited in RAM but not on server -> send.
        mock_read.return_value = [_room_visit_bytes(room_1_central_circle_data.bit_index)]
        await client._poll_room_sanity_locations(mock_bizhawk_context)

        # Reconnect-equivalent poll: now server has acknowledged -> dedupe.
        mock_bizhawk_context.checked_locations = {room_1_central_circle}
        mock_read.return_value = [_room_visit_bytes(room_1_central_circle_data.bit_index)]
        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [room_1_central_circle]}
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("word,rooms,reported", [(0x8000, True, True), (0x7FFF, True, False),
                                                  (0x8000, False, False)])
async def test_exact_candy_n406_visit_does_not_report_sound_player(
        mock_bizhawk_context, word, rooms, reported):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["room_sanity"] = rooms
    mock_bizhawk_context.checked_locations = set()
    visit = data.locations["ROOM_SANITY_9_CHEST_1"]
    assert (visit.location_id, visit.bit_index) == (3961236, 148)
    assert data.locations["SOUND_PLAYER_CHEST"].location_id == 3960304
    memory = bytearray(_room_visit_bytes())
    offset = 2 * visit.bit_index
    assert 0x02028CA0 + offset == 0x02028DC8
    memory[offset:offset + 2] = word.to_bytes(2, "little")
    with patch.dict(data.native_ram_addresses, {"room_visit_flags_native": 0x02028CA0}, clear=False), \
         patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [bytes(memory)]
        await client._poll_room_sanity_locations(mock_bizhawk_context)
    if reported:
        mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [3961236]}])
    else:
        mock_send.assert_not_awaited()
