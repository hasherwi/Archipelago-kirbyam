"""Candy preflight preserves transient ordering and eventual physical ACKs."""
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from NetUtils import NetworkItem

from ..copy_room_protocol import COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET
from ..data import data
from ..receipts import CANDY_EXCLUDED_ROOMS, CANDY_ITEM_ID
from ..receipts import ReceiptJournal, receipt_key
from .test_receipt_journal import receipt_env, make_client, tick, drain  # noqa: F401
from .test_reset_counter_gaps import Mailbox


def set_native_state(client: Any, box: Any, *, room: int = 101, task: int = 0x03001000,
                     flags: int = 0, hp: int = 10) -> None:
    hp_address = client._native_addr('kirby_hp_native')
    kirby = hp_address - 0x100
    for address, value, size in [(kirby + 0x60, room, 2), (kirby + 0xCC, task, 4),
                                 (kirby + 0x0C, flags, 4), (hp_address, hp & 255, 1)]:
        box.memory[address] = value.to_bytes(size, 'little')


@pytest.mark.asyncio
@pytest.mark.parametrize('room,task,flags,hp,expected', [
    (101, 0x03001000, 0, 10, True), (0, 0x03000000, 0, 1, True),
    (899, 0x03007FFC, 0, 10, True), (900, 0x03001000, 0, 10, False),
    (65535, 0x03001000, 0, 10, False), (101, 0x02FFFFFC, 0, 10, False),
    (101, 0x03008000, 0, 10, False), (101, 0x03001001, 0, 10, False),
    (101, 0, 0, 10, False), (101, 0x03001000, 0x40, 10, False),
    (101, 0x03001000, 0x20, 10, True), (101, 0x03001000, 0, 0, False),
    (101, 0x03001000, 0, -1, False),
] + [(room, 0x03001000, 0, 10, False) for room in sorted(CANDY_EXCLUDED_ROOMS)])
async def test_candy_preflight_reads_native_boundaries(
    receipt_env: Any, room: int, task: int, flags: int, hp: int, expected: bool,  # noqa: F811
) -> None:  # noqa: F811
    client = make_client(receipt_env)
    box = Mailbox(client)
    set_native_state(client, box, room=room, task=task, flags=flags, hp=hp)
    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=box.read) as read:
        assert await client._invincibility_candy_ready(receipt_env) is expected
    base = client._native_addr('kirby_hp_native') - 0x100
    read.assert_awaited_once_with(receipt_env.bizhawk_ctx, [
        (base + 0x60, 2, 'System Bus'), (base + 0xCC, 4, 'System Bus'),
        (base + 0x0C, 4, 'System Bus'), (base + 0x100, 1, 'System Bus'),
    ])


@pytest.mark.asyncio
async def test_candy_defers_without_blocking_subsequent_items_then_resumes(receipt_env: Any) -> None:  # noqa: F811
    ctx = receipt_env
    ctx.items_received = [NetworkItem(CANDY_ITEM_ID, 1, 1), NetworkItem(3860026, 2, 1)]
    client = make_client(ctx)
    box = Mailbox(client)
    display = AsyncMock()
    set_native_state(client, box, room=801)
    with patch.object(ReceiptJournal, 'reserve', autospec=True) as reserve:
        reserve.return_value = True
        for _ in range(3):
            await tick(client, ctx, box, display)
            if box.memory[client._transport_addr('incoming_item_flag')] == (1).to_bytes(4, 'little'):
                box.consume()
        # Only Small Food (3860026) is offered and reserved while in Central Circle; Candy is never reserved.
        assert all(call.args[1] != receipt_key(ctx.items_received, 0) for call in reserve.call_args_list)
    assert box.offers == [3860026]
    assert box.applied == [3860026]
    assert client._delivered_item_index == 2
    assert not client._delivery_pending
    set_native_state(client, box)
    await drain(client, ctx, box, display)
    assert box.offers == [3860026, CANDY_ITEM_ID]
    assert box.applied == [3860026, CANDY_ITEM_ID]
    assert client._delivered_item_index == 2
    assert display.await_count == 2


@pytest.mark.asyncio
async def test_pending_candy_survives_timeout_and_two_copies_ack_in_order(receipt_env: Any) -> None:  # noqa: F811
    ctx = receipt_env
    ctx.items_received = [NetworkItem(CANDY_ITEM_ID, 1, 1), NetworkItem(CANDY_ITEM_ID, 2, 1)]
    client = make_client(ctx)
    box = Mailbox(client)
    display = AsyncMock()
    set_native_state(client, box)
    await tick(client, ctx, box, display)
    assert box.offers == [CANDY_ITEM_ID]
    client._delivery_pending_frame = -100000
    client._delivery_pending_time = -100000.0
    for _ in range(5):
        await tick(client, ctx, box, display)
    assert box.offers == [CANDY_ITEM_ID]
    assert client._delivery_pending and client._delivered_item_index == 0
    assert box.memory[client._transport_addr('incoming_item_flag')] == (1).to_bytes(4, 'little')
    box.consume()
    set_native_state(client, box, flags=0x40)
    await tick(client, ctx, box, display)
    assert client._delivered_item_index == 1 and box.offers == [CANDY_ITEM_ID]
    assert not client._delivery_pending
    set_native_state(client, box)
    await drain(client, ctx, box, display)
    assert box.offers == [CANDY_ITEM_ID, CANDY_ITEM_ID]
    assert box.applied == [CANDY_ITEM_ID, CANDY_ITEM_ID]
    assert client._delivered_item_index == 2 and display.await_count == 2
    assert receipt_key(ctx.items_received, 0) != receipt_key(ctx.items_received, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize('changed', ['auth', 'rom', 'socket', 'streams', 'item', 'history'])
async def test_candy_preflight_rejects_session_or_history_change(receipt_env: Any, changed: str) -> None:  # noqa: F811
    ctx = receipt_env
    ctx.items_received = [NetworkItem(CANDY_ITEM_ID, 1, 1)]
    client = make_client(ctx)
    box = Mailbox(client)
    set_native_state(client, box)
    base = client._native_addr('kirby_hp_native') - 0x100

    async def read_with_change(bridge: Any, requests: Any) -> Any:
        result = await box.read(bridge, requests)
        if requests[0][0] == base + 0x60:
            if changed == 'auth':
                ctx.auth = 'new-auth'
            elif changed == 'rom':
                client._health_rom_auth = b'fedcba0987654321'
            elif changed == 'socket':
                ctx.server = SimpleNamespace(socket=object())
            elif changed == 'streams':
                ctx.bizhawk_ctx.streams = object()
            elif changed == 'item':
                ctx.items_received[0] = NetworkItem(CANDY_ITEM_ID, 2, 1)
            else:
                ctx.items_received.clear()
        return result

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read_with_change), \
            patch('worlds.kirbyam.client.bizhawk.write', side_effect=box.write), \
            patch.object(ReceiptJournal, 'reserve', autospec=True, return_value=True) as reserve:
        await client._deliver_items(ctx)
        reserve.assert_not_called()
    assert box.offers == [] and not client._delivery_pending
    assert client._delivered_item_index == 0


def _consume_with_native_progress(box: Mailbox) -> None:
    box.consume()
    item_id = box.applied[-1]
    if 3860041 <= item_id <= 3860048 or 3860401 <= item_id <= 3860415:
        ownership = 0x02028C64
        current = int.from_bytes(box.memory.get(ownership, bytes(4)), 'little')
        bit = (item_id - 3860041) if item_id <= 3860048 else (item_id - 3860400 + 7)
        box.memory[ownership] = (0xA8000000 | current | (1 << bit)).to_bytes(4, 'little')


@pytest.mark.asyncio
async def test_deferred_candy_in_central_circle_does_not_block_starting_mirror_or_hub_connections(
    receipt_env: Any,  # noqa: F811
) -> None:
    ctx = receipt_env
    hammer_id = data.item_key_to_id['ABILITY_UNLOCK_HAMMER']
    starting_mirror_id = data.item_key_to_id['HUB_CONNECTION_STARTING_MIRROR']
    mustard_key_id = data.item_key_to_id['AREA_KEY_4']
    ctx.items_received = [
        NetworkItem(hammer_id, 1, 1),
        NetworkItem(CANDY_ITEM_ID, 2, 1),
        NetworkItem(starting_mirror_id, 3, 1),
        NetworkItem(mustard_key_id, 4, 1),
    ]
    client = make_client(ctx)
    box = Mailbox(client)
    box.memory[COPY_ROOM_MARKER_OFFSET] = COPY_ROOM_MARKER
    display = AsyncMock()

    with patch.object(client, '_log_verbose') as log_verbose:
        # Both Central Circle (801) and Copy Ability Room (970) reject Candy.
        set_native_state(client, box, room=801)
        for _ in range(4):
            await tick(client, ctx, box, display)
            if box.memory[client._transport_addr('incoming_item_flag')] == (1).to_bytes(4, 'little'):
                _consume_with_native_progress(box)

        set_native_state(client, box, room=970)
        for _ in range(3):
            await tick(client, ctx, box, display)
            if box.memory[client._transport_addr('incoming_item_flag')] == (1).to_bytes(4, 'little'):
                _consume_with_native_progress(box)

        defer_logs = [
            call for call in log_verbose.call_args_list
            if len(call.args) >= 2 and 'Deferring %s at item index %s' in str(call.args[1])
        ]
        assert len(defer_logs) == 1

    assert box.applied == [hammer_id, starting_mirror_id, mustard_key_id]
    assert client._delivered_item_index == 4
    assert not client._delivery_pending
    assert not client._receipt_journal.acknowledged(receipt_key(ctx.items_received, 1))

    # Entering a supported room delivers the deferred Candy once.
    set_native_state(client, box, room=101)
    await drain(client, ctx, box, display)
    assert box.applied == [hammer_id, starting_mirror_id, mustard_key_id, CANDY_ITEM_ID]
    assert client._delivered_item_index == 4
    assert client._receipt_journal.acknowledged(receipt_key(ctx.items_received, 1))
    assert display.await_count == 4


@pytest.mark.asyncio
async def test_deferred_candy_survives_client_reconnect_and_delivers_in_supported_room(
    receipt_env: Any,  # noqa: F811
) -> None:
    ctx = receipt_env
    food_id = data.item_key_to_id['SMALL_FOOD']
    ctx.items_received = [NetworkItem(CANDY_ITEM_ID, 1, 1), NetworkItem(food_id, 2, 1)]
    client = make_client(ctx)
    box = Mailbox(client)
    display = AsyncMock()
    set_native_state(client, box, room=801)
    for _ in range(3):
        await tick(client, ctx, box, display)
        if box.memory[client._transport_addr('incoming_item_flag')] == (1).to_bytes(4, 'little'):
            _consume_with_native_progress(box)
    assert box.applied == [food_id]
    assert client._delivered_item_index == 2
    client._receipt_journal.close()

    # Reconnect with a fresh client reading delivered_item_index=2 from EWRAM.
    reconnected = make_client(ctx)
    await reconnected._load_persistent_state(ctx)
    box.client = reconnected
    display.reset_mock()
    for _ in range(2):
        await tick(reconnected, ctx, box, display)
    assert box.applied == [food_id]

    set_native_state(reconnected, box, room=101)
    await drain(reconnected, ctx, box, display)
    assert box.applied == [food_id, CANDY_ITEM_ID]
    assert reconnected._delivered_item_index == 2
    assert display.await_count == 1
    reconnected._receipt_journal.close()

    # Cold restart afterwards skips both already-acknowledged items.
    cold = make_client(ctx)
    box2 = Mailbox(cold)
    display.reset_mock()
    await drain(cold, ctx, box2, display)
    assert box2.applied == []
    assert display.await_count == 0


@pytest.mark.asyncio
async def test_deferred_candy_timeout_and_rewind_safety(receipt_env: Any) -> None:  # noqa: F811
    ctx = receipt_env
    food_id = data.item_key_to_id['SMALL_FOOD']
    ctx.items_received = [NetworkItem(CANDY_ITEM_ID, 1, 1), NetworkItem(food_id, 2, 1)]
    client = make_client(ctx)
    box = Mailbox(client)
    display = AsyncMock()
    set_native_state(client, box, room=801)
    for _ in range(3):
        await tick(client, ctx, box, display)
        if box.memory[client._transport_addr('incoming_item_flag')] == (1).to_bytes(4, 'little'):
            box.consume()
    assert box.applied == [food_id]
    assert client._delivered_item_index == 2

    set_native_state(client, box, room=101)
    await tick(client, ctx, box, display)
    assert client._delivery_pending and client._delivery_pending_item_index == 0
    client._delivery_pending_frame = -100000
    client._delivery_pending_time = -100000.0
    for _ in range(4):
        await tick(client, ctx, box, display)
    assert client._receipt_error is None
    assert client._delivery_pending and client._delivery_pending_item_index == 0
    box.consume()
    await tick(client, ctx, box, display)
    assert not client._delivery_pending
    assert client._delivered_item_index == 2
    assert box.applied == [food_id, CANDY_ITEM_ID]

    # Savestate counter regression rewinds cursor and prunes deferred tracking.
    client._deferred_candy_indices.add(1)
    client._deferred_candy_logged_indices.add(1)
    box.memory[client._transport_addr('debug_item_counter')] = (0).to_bytes(4, 'little')
    await tick(client, ctx, box, display, allow_new_writes=False)
    assert client._delivered_item_index == 0
    assert client._deferred_candy_indices == set()
    assert client._deferred_candy_logged_indices == set()
    await tick(client, ctx, box, display)
    assert client._delivered_item_index == 2
    assert box.applied == [food_id, CANDY_ITEM_ID]


@pytest.mark.asyncio
async def test_multiple_deferred_candies_deliver_in_order_without_blocking_later_items(
    receipt_env: Any,  # noqa: F811
) -> None:
    ctx = receipt_env
    food_id = data.item_key_to_id['SMALL_FOOD']
    meat_id = data.item_key_to_id['HUNK_OF_MEAT']
    ctx.items_received = [
        NetworkItem(CANDY_ITEM_ID, 1, 1),
        NetworkItem(CANDY_ITEM_ID, 2, 1),
        NetworkItem(food_id, 3, 1),
    ]
    client = make_client(ctx)
    box = Mailbox(client)
    display = AsyncMock()
    set_native_state(client, box, room=801)
    await drain(client, ctx, box, display)
    assert box.applied == [food_id]
    assert client._delivered_item_index == 3

    # First deferred Candy delivers in room 101; while flags=0x40 is active, a newly arrived item still delivers.
    set_native_state(client, box, room=101, flags=0)
    await tick(client, ctx, box, display)
    assert client._delivery_pending and client._delivery_pending_item_index == 0
    box.consume()
    set_native_state(client, box, room=101, flags=0x40)
    ctx.items_received.append(NetworkItem(meat_id, 4, 1))
    await drain(client, ctx, box, display)
    assert box.applied == [food_id, CANDY_ITEM_ID, meat_id]
    assert client._delivered_item_index == 4

    # Clearing active Candy flags allows the second deferred Candy to deliver.
    set_native_state(client, box, room=101, flags=0)
    await drain(client, ctx, box, display)
    assert box.applied == [food_id, CANDY_ITEM_ID, meat_id, CANDY_ITEM_ID]
    assert client._delivered_item_index == 4
    assert display.await_count == 4

