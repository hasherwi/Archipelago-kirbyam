"""Exercise stock server history, precollect authority and cursor isolation."""
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import pytest
from MultiServer import Client, process_client_cmd
from NetUtils import NetworkItem
from .conftest import admit_test_slot
from ..client import KirbyAmClient, _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX
from ..data import data
from ..copy_room_protocol import COPY_ROOM_CONTEXT_ADDRESS
from ..amnesia import AMNESIA_ROM_MARKER, AMNESIA_ROM_MARKER_OFFSET
from ..receipts import SLEEP_ROM_MARKER, SLEEP_ROM_MARKER_OFFSET
from ..random_teleport import RANDOM_TELEPORT_ROM_MARKER, RANDOM_TELEPORT_ROM_MARKER_OFFSET
from ..phone_protocol import PHONE_CONFIG_BUS_ADDRESS, PHONE_ENABLED_CONFIG
from ..completion import FULL_COMPLETION_MARKER, FULL_COMPLETION_MARKER_OFFSET
from ..copy_room_protocol import COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET
from ..goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET
from ..hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET


async def validated_client(ctx):
    client = KirbyAmClient()
    ctx.command_processor = None
    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as read:
        read.side_effect = [[b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')], [b'\x01' + bytes(15)], [b'\x00\xf0\x00\xf8']]
        assert await client.validate_rom(ctx)
    ctx.auth = base64.b64encode(b'\x01' + bytes(15)).decode()
    # The simulated Connected packet must admit the validated ROM token.
    ctx.slot_data.update(
        health_protocol_version=2, minimum_health=6, maximum_health=10,
        goal_game_protocol_version=3, hub_connection_protocol_version=2, copy_ability_room_protocol_version=2,
        phone_protocol_version=2, physical_check_save_version=2,
        ability_gating=False, ability_gateable_abilities=[],
    )
    admit_test_slot(ctx)
    return client


async def server_history(ctx, starting, received):
    server = SimpleNamespace(
        start_inventory={1: starting},
        received_items={(0, 1, True): received},
        send_msgs=AsyncMock(),
    )
    connection = SimpleNamespace(auth=True, slot=1, team=0, send_index=0)
    Client.items_handling.fset(connection, ctx.items_handling)
    await process_client_cmd(server, connection, {'cmd': 'Sync'})
    return (server, connection)


def mailbox(client, *, received=0, delivered=0, bits=0, cookie=0x4B41504D, flag=0):
    values = {
        'delivered_vitality_item_bits': bits,
        'debug_item_counter': received,
        'delivered_item_index': delivered,
        'incoming_item_flag': flag,
        'mailbox_init_cookie': cookie,
    }
    memory = {client._transport_addr(k): v.to_bytes(4, 'little') for k, v in values.items()}
    memory.update({
        client._native_addr('kirby_vitality_counter_native'): bytes(2),
        client._native_addr('kirby_hp_native'): bytes([2]),
        client._native_addr('kirby_max_hp_native'): bytes([6]),
    })
    memory.update({
        PHONE_CONFIG_BUS_ADDRESS: PHONE_ENABLED_CONFIG,
        GOAL_MARKER_OFFSET: GOAL_MARKER,
        HUB_MARKER_OFFSET: HUB_MARKER,
        COPY_ROOM_MARKER_OFFSET: COPY_ROOM_MARKER,
        FULL_COMPLETION_MARKER_OFFSET: FULL_COMPLETION_MARKER,
        0xA0: b'KIRBYAM APV2',
        0x15F690: bytes.fromhex('060a02a9'),
        data.rom_addresses['gArchipelagoInfo'] & 0x1FFFFFF: b'\x01' + bytes(15),
    })
    # A live primary Kirby in a room where native consumables can activate.
    hp = client._native_addr('kirby_hp_native')
    assert hp is not None
    kirby = hp - 0x100
    memory.update({
        kirby + 0x60: (101).to_bytes(2, 'little'),
        kirby + 0xCC: 0x03001000 .to_bytes(4, 'little'),
        kirby + 0x0C: bytes(4),
    })
    return memory


def io(memory):

    async def read(_ctx, requests):
        return [memory[a] for a, n, d in requests]

    async def write(_ctx, requests, guards):
        if not all((memory[a] == value for a, value, d in guards)):
            return False
        for a, value, d in requests:
            memory[a] = value
        return True
    return (read, write)


@pytest.mark.asyncio
async def test_stock_server_starting_vitality_reaches_authoritative_mask(synthetic_slot_admission, mock_bizhawk_context):
    ctx = mock_bizhawk_context
    client = await validated_client(ctx)
    server, _ = await server_history(ctx, [NetworkItem(3860018, -2, 0)], [NetworkItem(3860026, 3960566, 1)])
    packet = server.send_msgs.call_args.args[1][0]
    assert packet['index'] == 0
    assert [item.item for item in packet['items']] == [3860018, 3860026]
    ctx.items_received = packet['items']
    client.on_package(ctx, 'ReceivedItems', packet)
    memory = mailbox(client)
    read, write = io(memory)
    with (
        patch('worlds.kirbyam.client.bizhawk.read', side_effect=read),
        patch('worlds.kirbyam.client.bizhawk.guarded_write', side_effect=write),
    ):
        await client._reconcile_vitality_ownership(ctx)
        assert int.from_bytes(memory[client._native_addr('kirby_vitality_counter_native')], 'little') == 1
        assert int.from_bytes(memory[client._transport_addr('delivered_vitality_item_bits')], 'little') == 0x80000001
        memory[client._native_addr('kirby_hp_native')] = bytes([2])
        client.on_package(ctx, 'Connected', {})
        client.on_package(ctx, 'ReceivedItems', packet)
        await client._reconcile_vitality_ownership(ctx)
        assert memory[client._native_addr('kirby_hp_native')] == bytes([2])


@pytest.mark.asyncio
async def test_stock_server_includes_every_starting_item_type(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    await validated_client(ctx)
    starting = [NetworkItem(item.item_id, -2, 0) for item in data.items.values()]
    server, connection = await server_history(ctx, starting, [NetworkItem(3860026, 3960566, 1)])
    packet = server.send_msgs.call_args.args[1][0]
    assert packet['items'] == starting + [NetworkItem(3860026, 3960566, 1)]
    assert connection.send_index == len(starting) + 1


@pytest.mark.asyncio
async def test_truly_empty_stock_history_does_not_authorize_migration(synthetic_slot_admission, mock_bizhawk_context):
    ctx = mock_bizhawk_context
    client = await validated_client(ctx)
    server, _ = await server_history(ctx, [], [])
    server.send_msgs.assert_not_awaited()
    client.on_package(ctx, 'Connected', {})
    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as read:
        await client._reconcile_vitality_ownership(ctx)
        read.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('received,delivered,flag', [(3, 3, 0), (0, 2, 0), (0, 0, 1)])
async def test_unmarked_live_cursor_blocks_until_current_cold_boot(mock_bizhawk_context, received, delivered, flag):
    ctx = mock_bizhawk_context
    client = await validated_client(ctx)
    ctx.items_received = [NetworkItem(3860018, -2, 0), NetworkItem(3860026, 3960566, 1)]
    client.on_package(ctx, 'ReceivedItems', {'index': 0, 'items': ctx.items_received})
    client._delivered_item_index = 3
    client._acknowledged_non_redeliverable_indices.add(0)
    memory = mailbox(client, received=received, delivered=delivered, flag=flag)
    read, write = io(memory)
    with (
        patch('worlds.kirbyam.client.bizhawk.read', side_effect=read),
        patch('worlds.kirbyam.client.bizhawk.guarded_write', side_effect=write) as writes,
    ):
        assert not await client._start_inventory_cursor_ready(ctx)
        await client._reconcile_vitality_ownership(ctx)
        await client._deliver_items(ctx)
        writes.assert_not_called()
        for key in ['debug_item_counter', 'delivered_item_index', 'incoming_item_flag']:
            memory[client._transport_addr(key)] = bytes(4)
        assert await client._start_inventory_cursor_ready(ctx)
        assert client._delivered_item_index == 0
        assert client._acknowledged_non_redeliverable_indices == {0}
        # A new-format live cursor remains valid through reconnect, without reset.
        memory[client._transport_addr('debug_item_counter')] = (2).to_bytes(4, 'little')
        client._delivered_item_index = 2
        assert await client._start_inventory_cursor_ready(ctx)
        assert client._delivered_item_index == 2


@pytest.mark.asyncio
async def test_prefix_marker_waits_for_payload_init_and_atomic_guard(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    client = await validated_client(ctx)
    ctx.items_received = [NetworkItem(3860018, -2, 0)]
    client.on_package(ctx, 'ReceivedItems', {'index': 0, 'items': ctx.items_received})
    memory = mailbox(client, cookie=0)
    read, _ = io(memory)
    with (
        patch('worlds.kirbyam.client.bizhawk.read', side_effect=read),
        patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock, return_value=False) as write,
    ):
        assert not await client._start_inventory_cursor_ready(ctx)
        write.assert_not_called()
        memory[client._transport_addr('mailbox_init_cookie')] = 0x4B41504D .to_bytes(4, 'little')
        assert not await client._start_inventory_cursor_ready(ctx)
        assert memory[client._transport_addr('delivered_vitality_item_bits')] == bytes(4)


@pytest.mark.asyncio
@pytest.mark.parametrize('defer_starting_candy', [False, True])
async def test_all_starting_item_ids_keep_mailbox_order_before_normal_history(
    mock_bizhawk_context,
    defer_starting_candy,
    tmp_path,
):
    ctx = mock_bizhawk_context
    client = await validated_client(ctx)
    starting = [NetworkItem(item.item_id, -2, 0) for item in data.items.values()]
    server, _ = await server_history(ctx, starting, [NetworkItem(3860026, 3960566, 1)])
    packet = server.send_msgs.call_args.args[1][0]
    ctx.items_received = packet['items']
    client.on_package(ctx, 'ReceivedItems', packet)
    memory = mailbox(client)
    memory.update({
        SLEEP_ROM_MARKER_OFFSET: SLEEP_ROM_MARKER,
        RANDOM_TELEPORT_ROM_MARKER_OFFSET: RANDOM_TELEPORT_ROM_MARKER,
        AMNESIA_ROM_MARKER_OFFSET: AMNESIA_ROM_MARKER,
        COPY_ROOM_CONTEXT_ADDRESS: b"".join(word.to_bytes(4, "little") for word in
                                             (1, 1, 0, 0, 0, 0x03001000, 0, 0x43504332, 0)),
    })

    async def read(_ctx, requests):
        return [memory.get(a, bytes(n))[:n] for a, n, d in requests]

    async def write(_ctx, requests):
        for a, v, d in requests:
            memory[a] = v

    async def guarded(_ctx, requests, guards):
        assert all((memory.get(a, bytes(len(v)))[:len(v)] == v for a, v, d in guards))
        await write(_ctx, requests)
        return True
    observed = []
    flag = client._transport_addr('incoming_item_flag')
    candy_deferred = False
    room_addr = None
    with (
        patch('worlds.kirbyam.client.bizhawk.read', side_effect=read),
        patch('worlds.kirbyam.client.bizhawk.write', side_effect=write),
        patch('worlds.kirbyam.client.bizhawk.guarded_write', side_effect=guarded),
        patch.object(client, '_emit_receive_notification', new_callable=AsyncMock),
        patch('worlds.kirbyam.client.Utils.user_path', return_value=str(tmp_path / 'receipts.sqlite3')),
    ):
        for index in range(len(ctx.items_received)):
            if defer_starting_candy and ctx.items_received[index].item == 3860029 and not candy_deferred:
                hp = client._native_addr('kirby_hp_native')
                assert hp is not None
                room_addr = hp - 0x100 + 0x60
                memory[room_addr] = (801).to_bytes(2, 'little')
                candy_deferred = True
                # In room 801, Candy is deferred without blocking the remaining items.
                continue
            await client._deliver_items(ctx)
            assert int.from_bytes(memory[flag], 'little') == 1
            offered_item = int.from_bytes(memory[client._transport_addr('incoming_item_id')], 'little')
            assert offered_item == ctx.items_received[index].item
            observed.append(offered_item)
            # Current native File 1 records Hub ownership before ACK.
            door = _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX.get(observed[-1])
            if door is not None and 1 <= door <= 15:
                ownership = 0x02028C64
                current = int.from_bytes(memory.get(ownership, bytes(4)), "little")
                memory[ownership] = (0xA8000000 | current | (1 << (door + 7))).to_bytes(4, "little")
            memory[flag] = bytes(4)
            counter = client._transport_addr('debug_item_counter')
            memory[counter] = (int.from_bytes(memory[counter], 'little') + 1).to_bytes(4, 'little')
        if candy_deferred:
            assert room_addr is not None
            await client._deliver_items(ctx)
            assert memory[flag] == bytes(4)
            assert client._delivered_item_index == len(ctx.items_received)
            memory[room_addr] = (101).to_bytes(2, 'little')
            await client._deliver_items(ctx)
            assert int.from_bytes(memory[flag], 'little') == 1
            offered_item = int.from_bytes(memory[client._transport_addr('incoming_item_id')], 'little')
            assert offered_item == 3860029
            observed.append(offered_item)
            memory[flag] = bytes(4)
            counter = client._transport_addr('debug_item_counter')
            memory[counter] = (int.from_bytes(memory[counter], 'little') + 1).to_bytes(4, 'little')
        await client._deliver_items(ctx)
    if defer_starting_candy:
        expected = [item.item for item in packet['items'] if item.item != 3860029] + [3860029]
    else:
        expected = [item.item for item in packet['items']]
    assert observed == expected
    assert client._delivered_item_index == len(observed)
