"""Shipping ROM identity, fail-closed watcher and nine-counter authority tests."""
import base64
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from ..client import KirbyAmClient
from ..completion import FULL_COMPLETION_MARKER_OFFSET, PHYSICAL_CHECK_SAVE_VERSION, physical_check_save_marker
from ..copy_room_protocol import COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET, COPY_ROOM_PROTOCOL_VERSION
from ..goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET, GOAL_PROTOCOL_VERSION
from ..hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET, HUB_PROTOCOL_VERSION
from ..phone_protocol import PHONE_CONFIG_BUS_ADDRESS, PHONE_ENABLED_CONFIG, PHONE_PROTOCOL_VERSION
from ..data import data
from ..runtime_session import ConnectedSlot
from ..rom import KirbyAmPatchExtension
from ..vitality import HEALTH_ROM_TITLE, VitalityPlan, VITALITY_ITEM_IDS


def _native_enemy_source_slot_fields():
    """Build canonical off-mode fields for synthetic Connected packets."""
    from random import Random

    from ..ability_randomization import build_enemy_copy_ability_policy
    from ..tracker import ENEMY_SOURCE_OPTION_NAMES

    policy = build_enemy_copy_ability_policy(Random(0), 0, False, False)
    return {
        "enemy_copy_ability_policy": policy,
        **{name: policy["mode" if name == "ability_randomization_mode" else name]
           for name in ENEMY_SOURCE_OPTION_NAMES},
    }


def _identity(client: Any, ctx: Any, version: int = 2, minimum: int = 1,
              maximum: int = 10) -> dict[tuple[Any, str], bytes]:
    auth = bytes(range(1, 17))
    client._health_rom_auth = auth
    ctx.auth = base64.b64encode(auth).decode()
    ctx._kirby_connected_slot = ConnectedSlot.from_context(ctx)
    ctx.slot_data.update(
        health_protocol_version=version, minimum_health=minimum, maximum_health=maximum,
        goal_game_protocol_version=GOAL_PROTOCOL_VERSION, hub_connection_protocol_version=HUB_PROTOCOL_VERSION,
        copy_ability_room_protocol_version=COPY_ROOM_PROTOCOL_VERSION, phone_protocol_version=PHONE_PROTOCOL_VERSION,
        physical_check_save_version=PHYSICAL_CHECK_SAVE_VERSION,
    )
    physical_marker = physical_check_save_marker(PHYSICAL_CHECK_SAVE_VERSION)
    assert physical_marker is not None
    return {
        (PHONE_CONFIG_BUS_ADDRESS, "System Bus"): PHONE_ENABLED_CONFIG,
        (COPY_ROOM_MARKER_OFFSET, "ROM"): COPY_ROOM_MARKER,
        (HUB_MARKER_OFFSET, "ROM"): HUB_MARKER,
        (GOAL_MARKER_OFFSET, "ROM"): GOAL_MARKER,
        (FULL_COMPLETION_MARKER_OFFSET, "ROM"): physical_marker,
        (0xA0, 'ROM'): HEALTH_ROM_TITLE,
        (0x15F690, 'ROM'): VitalityPlan(minimum, maximum).config_word.to_bytes(4, 'little'),
        (data.rom_addresses['gArchipelagoInfo'], 'ROM'): auth,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('mutation', ['title', 'auth', 'slot_version', 'bounds', 'config', 'missing_version'])
async def test_watcher_rejects_identity_change_before_any_side_effect(mock_bizhawk_context, mutation):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx, 2, 6, 10)

    async def read(_, requests):
        return [memory[a, domain] for a, _, domain in requests]
    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read):
        assert await client._health_protocol_ready(ctx)
    if mutation == 'title':
        memory[0xA0, 'ROM'] = b"AGB KIRBY AM"
    elif mutation == 'auth':
        memory[data.rom_addresses['gArchipelagoInfo'], 'ROM'] = bytes(16)
    elif mutation == 'slot_version':
        ctx.slot_data['health_protocol_version'] = 1
    elif mutation == 'bounds':
        ctx.slot_data['minimum_health'] = 1
    elif mutation == 'config':
        memory[0x15F690, 'ROM'] = bytes(4)
    else:
        del ctx.slot_data['health_protocol_version']
    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as write, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as guarded, \
         patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock) as death:
        await client.game_watcher(ctx)
    write.assert_not_awaited()
    guarded.assert_not_awaited()
    death.assert_not_awaited()
    ctx.send_msgs.assert_not_awaited()


@pytest.mark.asyncio
async def test_old_header_requests_regeneration_before_reading_auth(mock_bizhawk_context):
    client = KirbyAmClient()
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as read, \
            patch.object(client, "_display_client_message", new_callable=AsyncMock) as message:
        read.return_value = [b"AGB KIRBY AM", b"B8KE", b"01"]
        assert not await client.validate_rom(mock_bizhawk_context)
        read.assert_awaited_once()
        assert "Regenerate the patch" in message.call_args.args[-1]


@pytest.mark.asyncio
async def test_unvalidated_client_cannot_run_watcher(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    with patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock) as sync:
        await client.game_watcher(mock_bizhawk_context)
    sync.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('minimum,maximum', [(a, b) for a in range(1, 11) for b in range(a, 11)])
@pytest.mark.parametrize('hp', [1, 0, -1, -128])
async def test_shipping_authority_all_ranges_preserves_metadata_and_death(mock_bizhawk_context, minimum, maximum, hp):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx, 2, minimum, maximum)
    ctx.items_received = [SimpleNamespace(item=item) for item in reversed(VITALITY_ITEM_IDS)] * 2
    client.on_package(ctx, 'ReceivedItems', {'index': 0})
    client._start_inventory_cursor_ready = AsyncMock(return_value=True)
    addresses = [client._transport_addr('delivered_vitality_item_bits'),
                 client._native_addr('kirby_vitality_counter_native'),
                 client._native_addr('kirby_hp_native'), client._native_addr('kirby_max_hp_native')]
    values = [(0xABCDE000).to_bytes(4, 'little'), bytes(2),
              hp.to_bytes(1, 'little', signed=True), bytes([minimum])]
    for address, value in zip(addresses, values):
        memory[address, 'System Bus'] = value

    async def read(_, requests): return [memory[a, d] for a, _, d in requests]

    async def write(_, writes, guards):
        assert all(memory[a, d] == v for a, v, d in guards)
        for a, v, d in writes:
            memory[a, d] = v
        return True
    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', side_effect=write) as writes:
        await client._reconcile_vitality_ownership(ctx)
        snapshot = dict(memory)
        await client._reconcile_vitality_ownership(ctx)
    count = maximum-minimum
    assert int.from_bytes(memory[addresses[0], 'System Bus'], 'little') == 0xABCDE1FF
    assert int.from_bytes(memory[addresses[1], 'System Bus'], 'little') == count
    assert int.from_bytes(memory[addresses[2], 'System Bus'], 'little', signed=True) == (
        maximum if hp > 0 and count else hp)
    assert memory[addresses[3], 'System Bus'] == bytes([maximum])
    assert memory == snapshot
    assert writes.await_count == 1


def test_final_header_checksum_preserves_game_code_and_auth():
    rom = bytearray(0x160000)
    rom[0xA0:0xAC] = b"AGB KIRBY AM"
    rom[0xAC:0xB2] = b'B8KE01'
    rom[0x15F690:0x15F694] = VitalityPlan(1, 10).config_word.to_bytes(4, 'little')
    final = KirbyAmPatchExtension.finalize_health_header(None, bytes(rom))
    assert final[0xA0:0xAC] == HEALTH_ROM_TITLE
    assert final[0xAC:0xBD] == rom[0xAC:0xBD]
    assert (sum(final[0xA0:0xBE]) + 0x19) & 0xFF == 0
    assert final[0xBE:] == rom[0xBE:]


@pytest.mark.asyncio
@pytest.mark.parametrize('item_id', VITALITY_ITEM_IDS)
async def test_stock_server_precollects_each_v2_identity(mock_bizhawk_context, item_id):
    from NetUtils import NetworkItem
    from .test_start_inventory_protocol import server_history, mailbox
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    ctx.items_handling = 0b111
    identity = _identity(client, ctx)
    server, _ = await server_history(ctx, [NetworkItem(item_id, -2, 0)], [NetworkItem(3860026, 3960566, 1)])
    packet = server.send_msgs.call_args.args[1][0]
    assert packet['index'] == 0 and packet['items'][0].item == item_id
    ctx.items_received = packet['items']
    client.on_package(ctx, 'ReceivedItems', packet)
    memory = {(a, 'System Bus'): v for a, v in mailbox(client).items()}
    memory.update(identity)
    async def read(_, requests): return [memory[a, d] for a, _, d in requests]

    async def write(_, writes, guards):
        if not all(memory[a, d] == v for a, v, d in guards):
            return False
        for a, v, d in writes:
            memory[a, d] = v
        return True
    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', side_effect=write):
        await client._reconcile_vitality_ownership(ctx)
    assert int.from_bytes(memory[client._native_addr('kirby_vitality_counter_native'), 'System Bus'], 'little') == 1
    assert int.from_bytes(memory[client._transport_addr('delivered_vitality_item_bits'), 'System Bus'], 'little') == (
        0x80000000 | (1 << VITALITY_ITEM_IDS.index(item_id)))


@pytest.mark.asyncio
@pytest.mark.parametrize('error_name', ['RequestFailedError', 'NotConnectedError', 'ConnectorError', 'SyncError'])
async def test_identity_read_transport_failure_pauses_writes(mock_bizhawk_context, error_name):
    from ..client import bizhawk
    client = KirbyAmClient()
    client.initialize_client()
    _identity(client, mock_bizhawk_context)
    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=getattr(bizhawk, error_name)('lost connector')), \
         patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock) as sync:
        await client.game_watcher(mock_bizhawk_context)
    sync.assert_not_awaited()

async def _stock_connect_frame(ctx, slot_data, server_items):
    """Ask stock AP to construct the real Connect response for this slot."""
    from MultiServer import Client, process_client_cmd, version_tuple
    from NetUtils import NetworkSlot, SlotType, decode, encode

    server = SimpleNamespace(
        password=None,
        connect_names={ctx.auth: (0, 1)},
        games={1: KirbyAmClient.game},
        minimum_client_versions={1: version_tuple},
        compatibility=0,
        clients={0: {1: []}},
        client_ids={},
        get_players_package=lambda: [],
        locations=SimpleNamespace(get_checked=lambda *_: [], get_missing=lambda *_: []),
        location_checks={(0, 1): set()},
        location_check_points=0,
        hints_used={(0, 1): 0},
        get_hint_cost=lambda _: 0,
        slot_info={1: NetworkSlot("Kirby", KirbyAmClient.game, SlotType.player)},
        slot_data={1: slot_data},
        start_inventory={1: []},
        received_items={(0, 1, True): server_items},
        send_msgs=AsyncMock(),
    )
    class Session:
        auth = True  # Reconnect skips unrelated join notifications.
        slot = team = None
        send_index = 0
        items_handling = Client.items_handling

    session = Session()
    await process_client_cmd(server, session, {
        "cmd": "Connect", "password": None, "game": KirbyAmClient.game, "name": ctx.auth,
        "tags": [], "version": version_tuple, "items_handling": 0b111, "uuid": "unit-test",
    })
    return decode(encode(server.send_msgs.await_args.args[1]))


@pytest.mark.parametrize("history", ["omitted", "replayed", "obsolete_socket", "obsolete_slot"])
async def test_stock_connect_history_controls_vitality_repair(monkeypatch, history):
    import asyncio

    from CommonClient import process_server_cmd
    from NetUtils import NetworkItem
    from worlds._bizhawk.context import BizHawkClientContext

    from test.general import setup_multiworld

    from .. import KirbyAmWorld
    from ..options import Goal

    ctx = BizHawkClientContext("localhost", None)
    client = KirbyAmClient()
    client.initialize_client()
    ctx.client_handler = client
    ctx.game = KirbyAmClient.game
    ctx.server_seed_name = "seed-a"
    ctx.server = SimpleNamespace(socket=SimpleNamespace(open=True, closed=False))
    ctx.send_msgs = AsyncMock()
    ctx.slot_data = {}
    client._notification_settings_loaded = True
    memory = _identity(client, ctx, 2, 6, 10)
    seed = setup_multiworld(KirbyAmWorld, seed=1054, options={
        "goal": Goal.option_dark_mind, "area_keys": 0, "ability_gating": 0,
        "ability_randomization_mode": 0, "minimum_health": 6, "maximum_health": 10,
    })
    slot_data = seed.worlds[1].fill_slot_data()
    stale = [NetworkItem(VITALITY_ITEM_IDS[0], 4000, 1), NetworkItem(VITALITY_ITEM_IDS[1], 4001, 1)]
    ctx.items_received = stale.copy()
    # An old or imported save has two Vitality counters; AP authoritatively owns zero or one.
    addresses = [client._transport_addr("delivered_vitality_item_bits"),
                 client._native_addr("kirby_vitality_counter_native"),
                 client._native_addr("kirby_hp_native"), client._native_addr("kirby_max_hp_native")]
    for address, value in zip(addresses, [b"\x03\x00\x00\x00", b"\x02\x00", b"\x08", b"\x08"], strict=True):
        memory[address, "System Bus"] = value

    async def read(_, requests):
        return [memory[a, domain] for a, _, domain in requests]

    async def guarded_write(_, writes, guards):
        assert all(memory[a, d] == v for a, v, d in guards)
        for a, v, d in writes:
            memory[a, d] = v
        return True

    monkeypatch.setattr("CommonClient.Utils.persistent_store", lambda *_: None)
    try:
        replay = history == "replayed"
        frame = await _stock_connect_frame(ctx, slot_data, stale[:1] if replay else [])
        assert [packet["cmd"] for packet in frame] == (["Connected", "ReceivedItems"] if replay else ["Connected"])
        for packet in frame:
            await process_server_cmd(ctx, packet)

        if history == "obsolete_socket":
            ctx.server.socket = SimpleNamespace(open=True, closed=False)
        elif history == "obsolete_slot":
            ctx.slot_data = slot_data.copy()  # A replacement slot must earn its own authority.
        if not replay:
            assert ctx.items_received == stale  # The event loop has not validated the omission yet.

        with (
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=read) as reads,
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=guarded_write) as writes,
        ):
            if not replay:
                await client._reconcile_vitality_ownership(ctx)
                reads.assert_not_awaited()
            await asyncio.sleep(0)  # The entire websocket frame has now been handled.
            await client._reconcile_vitality_ownership(ctx)
        if history.startswith("obsolete"):
            assert ctx.items_received == stale
            reads.assert_not_awaited()
            writes.assert_not_awaited()
        else:
            owned = int(replay)
            assert ctx.items_received == (stale[:1] if replay else [])
            assert client._received_item_history_ready(ctx)
            assert memory[addresses[0], "System Bus"] == owned.to_bytes(4, "little")
            assert memory[addresses[1], "System Bus"] == owned.to_bytes(2, "little")
            assert memory[addresses[2], "System Bus"] == memory[addresses[3], "System Bus"] == bytes([6 + owned])
            writes.assert_awaited_once()
    finally:
        ctx.keep_alive_task.cancel()
        await asyncio.gather(ctx.keep_alive_task, return_exceptions=True)
