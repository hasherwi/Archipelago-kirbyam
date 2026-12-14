"""Pending ROM reads must not diagnose an ordinary AP disconnect as a bad patch."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from websockets.legacy.protocol import WebSocketCommonProtocol
from websockets.protocol import State

from CommonClient import CommonContext
from ..client import KirbyAmClient, bizhawk
from ..hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET
from .test_vitality_protocol import _identity, _native_enemy_source_slot_fields


@pytest.mark.asyncio
async def test_disconnect_before_nested_health_validation_is_quiet(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx, 2, 6, 10)
    server, auth, team, slot, seed = (
        ctx.server, ctx.auth, ctx.team, ctx.slot, ctx.server_seed_name)

    async def read(_, requests):
        return [memory[a, domain] for a, _, domain in requests]

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read) as reads, \
            patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as write, \
            patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as guarded, \
            patch.object(client, '_log_client') as log:
        assert await client._health_protocol_ready(ctx)
        # Disconnect can finish in an earlier awaited watcher phase, before
        # this nested validator snapshots the session.
        CommonContext.reset_server_state(ctx)
        reads.reset_mock()
        await client._enforce_health_range(ctx)
        reads.assert_not_awaited()
        log.assert_not_called()
        write.assert_not_awaited()
        guarded.assert_not_awaited()
        ctx.send_msgs.assert_not_awaited()
        ctx.server, ctx.auth, ctx.team, ctx.slot, ctx.server_seed_name = (
            server, auth, team, slot, seed)
        assert await client._health_protocol_ready(ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize('hub_marker_valid', [False, True])
@pytest.mark.parametrize('change', ['reset', 'close', 'server', 'socket', 'slot', 'slot_data'])
async def test_expired_rom_poll_is_quiet_and_has_no_side_effects(mock_bizhawk_context, hub_marker_valid, change):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx, 2, 6, 10)
    if not hub_marker_valid:
        # A ROM mismatch from an expired session must also stay silent.
        memory[HUB_MARKER_OFFSET, 'ROM'] = bytes(len(HUB_MARKER))
    original_server = ctx.server
    original_socket = ctx.server.socket
    original_slot = ctx.slot
    original_auth = ctx.auth
    original_data = ctx.slot_data
    original_team = ctx.team
    original_seed = ctx.server_seed_name
    changed = False

    async def read(_, requests):
        nonlocal changed
        assert any(a == 0xA0 for a, _, _ in requests)
        assert any(a == HUB_MARKER_OFFSET for a, _, _ in requests)
        if not changed:
            changed = True
            if change == 'reset':
                CommonContext.reset_server_state(ctx)
            elif change == 'close':
                ctx.server.socket.closed = True
            elif change == 'server':
                ctx.server = SimpleNamespace(socket=SimpleNamespace(open=True, closed=False))
            elif change == 'socket':
                ctx.server.socket = SimpleNamespace(open=True, closed=False)
            elif change == 'slot':
                ctx.slot += 1
            else:
                ctx.slot_data = dict(ctx.slot_data)
        return [memory[a, domain] for a, _, domain in requests]

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
            patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as write, \
            patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as guarded, \
            patch.object(client, '_log_client') as log, \
            patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock) as sync:
        await client.game_watcher(ctx)
        assert changed
        log.assert_not_called()
        write.assert_not_awaited()
        guarded.assert_not_awaited()
        sync.assert_not_awaited()
        ctx.send_msgs.assert_not_awaited()
        # Re-authenticated subsequent poll can validate the very same ROM.
        ctx.server = original_server
        ctx.server.socket = original_socket
        original_socket.closed = False
        ctx.slot = original_slot
        ctx.auth = original_auth
        ctx.slot_data = original_data
        ctx.team = original_team
        ctx.server_seed_name = original_seed
        memory[HUB_MARKER_OFFSET, 'ROM'] = HUB_MARKER
        assert await client._health_protocol_ready(ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize('disconnect', [False, True])
@pytest.mark.parametrize('error_name', ['RequestFailedError', 'NotConnectedError', 'ConnectorError', 'SyncError'])
async def test_connector_loss_pauses_without_compatibility_error(mock_bizhawk_context, disconnect, error_name):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx)
    client._ram_state_loaded = True
    client._delivery_pending = True

    async def failed_read(_, requests):
        if disconnect:
            CommonContext.reset_server_state(ctx)
        raise getattr(bizhawk, error_name)('Connection reset')

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=failed_read), \
            patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as write, \
            patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as guarded, \
            patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock) as sync, \
            patch.object(client, '_log_verbose') as verbose, \
            patch.object(client, '_log_client') as log:
        await client.game_watcher(ctx)
        await client.game_watcher(ctx)
        log.assert_not_called()
        write.assert_not_awaited()
        guarded.assert_not_awaited()
        sync.assert_not_awaited()
        assert verbose.call_count == (0 if disconnect else 1)
    if not disconnect:
        assert client._watcher_requires_bizhawk_resync
        assert not client._ram_state_loaded
        assert not client._delivery_pending

        async def restored_read(_, requests):
            return [memory[a, domain] for a, _, domain in requests]

        with patch('worlds.kirbyam.client.bizhawk.read', side_effect=restored_read):
            assert await client._health_protocol_ready(ctx)


@pytest.mark.asyncio
async def test_real_config_mismatch_still_reports_compatibility_error(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx)
    memory[0x15F690, 'ROM'] = bytes(4)

    async def read(_, requests):
        return [memory[a, domain] for a, _, domain in requests]

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
            patch.object(client, '_log_client') as log:
        assert not await client._health_protocol_ready(ctx)
    assert log.call_count == 1
    assert 'compatibility check failed' in log.call_args.args[1]
    assert not client._watcher_requires_bizhawk_resync


@pytest.mark.asyncio
async def test_live_auth_change_still_reports_real_mismatch(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    memory = _identity(client, ctx)

    async def read(_, requests):
        ctx.auth = 'different-live-auth'
        return [memory[a, domain] for a, _, domain in requests]

    with patch('worlds.kirbyam.client.bizhawk.read', side_effect=read), \
            patch.object(client, '_log_client') as log:
        assert not await client._health_protocol_ready(ctx)
    assert log.call_args.args[-1] == 'ROM authentication changed'


@pytest.mark.asyncio
@pytest.mark.parametrize('transport_name', ['bizhawk', 'mgba'])
@pytest.mark.parametrize('interruption', ['pre_connected', 'tag_update'])
async def test_same_slot_reconnect_waits_for_connected_before_runtime_work(
        mock_bizhawk_context, synthetic_slot_admission, transport_name, interruption):
    """A matching local ROM token cannot substitute for the current Connected packet."""
    from worlds._bizhawk import BizHawkContext, ConnectionStatus
    from worlds._bizhawk.context import AuthStatus, BizHawkClientContext
    from ..mgba_transport import KirbyMGBATransport
    from .test_deathlink_reconnect import packet

    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    ctx.client_handler = client
    ctx.bizhawk_ctx = KirbyMGBATransport() if transport_name == 'mgba' else BizHawkContext()
    ctx.bizhawk_ctx.connection_status = ConnectionStatus.CONNECTED
    ctx.send_connect = AsyncMock()
    ctx.slot_data['death_link'] = True
    memory = _identity(client, ctx, 2, 6, 10)
    original = ctx.auth, ctx.team, ctx.slot, ctx.server_seed_name
    click = packet()
    BizHawkClientContext.on_package(ctx, 'Connected', {'slot_data': ctx.slot_data})
    BizHawkClientContext.on_package(ctx, 'Bounced', click)
    assert client._incoming_death_link_pending

    def reset():
        CommonContext.reset_server_state(ctx)
        ctx.auth_status = AuthStatus.NOT_AUTHENTICATED

    async def read(_, requests):
        return [memory[address, domain] for address, _, domain in requests]

    with patch.object(bizhawk, 'read', side_effect=read) as reads, \
            patch.object(bizhawk, 'write', new_callable=AsyncMock) as write, \
            patch.object(client, '_runtime_gameplay_state', new=AsyncMock(return_value=(False, 'menu', 1))), \
            patch.object(client, '_load_persistent_state', new_callable=AsyncMock), \
            patch.object(client, '_start_inventory_cursor_ready', new=AsyncMock(return_value=True)), \
            patch.object(client, '_maybe_report_goal', new_callable=AsyncMock), \
            patch.object(client, '_display_client_message', new_callable=AsyncMock), \
            patch.object(client, '_deliver_items', new_callable=AsyncMock):
        if interruption == 'tag_update':
            ctx.update_death_link.side_effect = lambda _: reset()
            await client.game_watcher(ctx)
            # No stale handoff from the suspended tag update to config writes.
            assert client._death_link_enabled is None
            write.assert_not_awaited()
            ctx.update_death_link.side_effect = None
        else:
            reset()
        await client.game_watcher(ctx)
        assert client._incoming_death_link_pending
        assert list(client._received_death_links) == [(100.0, "Isolated peer")]

        ctx.server = SimpleNamespace(socket=SimpleNamespace(open=True, closed=False))
        ctx.server_seed_name = original[3]
        await BizHawkClientContext.server_auth(ctx)
        assert ctx.auth == original[0]
        assert ctx.auth_status == AuthStatus.PENDING
        assert await client._health_protocol_ready(ctx)
        reads.reset_mock()
        ctx.update_death_link.reset_mock()
        BizHawkClientContext.on_package(ctx, 'ReceivedItems', {'index': 0, 'items': []})
        BizHawkClientContext.on_package(ctx, 'Bounced', packet(99.0))
        await client.game_watcher(ctx)
        reads.assert_not_awaited()
        write.assert_not_awaited()
        ctx.update_death_link.assert_not_awaited()
        assert client._incoming_death_link_pending
        assert list(client._received_death_links) == [(100.0, "Isolated peer")]
        assert not client._received_item_history_ready(ctx)

        ctx.team, ctx.slot = original[1:3]
        BizHawkClientContext.on_package(ctx, 'Connected', {'slot_data': ctx.slot_data})
        BizHawkClientContext.on_package(ctx, 'ReceivedItems', {'index': 0, 'items': []})
        BizHawkClientContext.on_package(ctx, 'Bounced', packet(101.0))
        assert client._received_item_history_ready(ctx)
        assert client._incoming_death_link_pending
        assert list(client._received_death_links) == [(100.0, "Isolated peer"), (101.0, "Isolated peer")]


@pytest.fixture
def stock_admission(monkeypatch):
    """Use stock AP dispatch and genuine current-goal admission, with no network."""
    import Utils
    from CommonClient import process_server_cmd
    from ..completion import PHYSICAL_CHECK_SAVE_VERSION
    from ..options import Goal

    monkeypatch.setattr(Utils, 'persistent_store', lambda *_: None)

    async def connected(ctx, *, slot=1, missing=(), send=None, socket=None):
        if send is None:
            send = AsyncMock()
        ctx.server = SimpleNamespace(
            socket=socket or SimpleNamespace(open=True, closed=False, send=send, close=AsyncMock())
        )
        ctx.game = KirbyAmClient.game
        ctx.server_seed_name = 'runtime-test-seed'
        await process_server_cmd(ctx, {
            'cmd': 'Connected', 'team': 0, 'slot': slot, 'slot_info': {}, 'players': [],
            'missing_locations': list(missing), 'checked_locations': [],
            'slot_data': dict(
                death_link=True, health_protocol_version=2,
                physical_check_save_version=PHYSICAL_CHECK_SAVE_VERSION,
                goal_game_protocol_version=3, hub_connection_protocol_version=2,
                copy_ability_room_protocol_version=2, phone_protocol_version=1,
                goal=Goal.option_full_completion, require_dark_mind=True, required_goal_rooms=8,
                area_keys=False, starting_area_key_bitfield=0,
                ability_gating=False, ability_gateable_abilities=[], minimum_health=6, maximum_health=10,
                **_native_enemy_source_slot_fields(),
            ),
        })
        assert ctx.client_handler._server_session_ready(ctx)
        return send

    return connected


@pytest.mark.asyncio
async def test_stock_connect_drain_cannot_undo_accepted_admission(stock_admission, monkeypatch):
    import json
    import Utils
    from worlds._bizhawk import ConnectionStatus
    from worlds._bizhawk.context import AuthStatus, BizHawkClientContext

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = client = KirbyAmClient()
    client.initialize_client()
    ctx.auth = 'rom-token'
    ctx.items_handling = 7
    ctx.bizhawk_ctx.connection_status = ConnectionStatus.CONNECTED
    monkeypatch.setattr(Utils, 'get_unique_identifier', lambda: 'runtime-client')
    written, drain = asyncio.Event(), asyncio.Event()

    async def send(wire):
        if json.loads(wire)[0]['cmd'] == 'Connect':
            written.set()
            await drain.wait()

    ctx.server = SimpleNamespace(socket=SimpleNamespace(open=True, closed=False, send=send))
    ctx.game = client.game
    auth_task = asyncio.create_task(ctx.server_auth())
    try:
        await asyncio.wait_for(written.wait(), 2)
        assert not client._server_session_ready(ctx)
        socket = ctx.server.socket
        await stock_admission(ctx, send=send, socket=socket)
        assert client._server_session_ready(ctx)
    finally:
        drain.set()
        await auth_task
    assert ctx.auth_status is AuthStatus.PENDING
    assert client._server_session_ready(ctx)
    ctx.server.socket = SimpleNamespace(open=True, closed=False)
    assert not client._server_session_ready(ctx)


def _open_stock_websocket():
    """Use the pinned WebSocket's real open/closed properties without a network."""
    socket = WebSocketCommonProtocol()
    socket.state = State.OPEN
    socket.transfer_data_task = asyncio.get_running_loop().create_future()
    socket.send = AsyncMock()
    socket.close = AsyncMock()
    return socket


@pytest.mark.asyncio
async def test_closing_websocket_cannot_admit_or_send_for_existing_poll(stock_admission):
    import base64
    from worlds._bizhawk.context import BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = KirbyAmClient()
    ctx.client_handler.initialize_client()
    auth = bytes(range(16))
    ctx.auth = base64.b64encode(auth).decode()
    socket = _open_stock_websocket()
    await stock_admission(ctx, socket=socket)
    socket.send.reset_mock()
    admission = runtime.admitted_slot(ctx)
    connector = ctx.bizhawk_ctx
    poll = runtime.RuntimePoll(ctx, admission, connector, connector.streams, (0xF00000, auth, 'ROM'))

    async def identity_read(_, requests):
        socket.state = State.CLOSING
        assert not socket.open and not socket.closed
        return [auth]

    token = runtime.active_poll.set(poll)
    try:
        with patch.object(bizhawk, 'read', side_effect=identity_read), pytest.raises(runtime.PollExpired):
            await runtime.send_msgs(ctx, [{'cmd': 'LocationChecks', 'locations': [1]}])
    finally:
        runtime.active_poll.reset(token)

    assert not poll.current()
    assert runtime.admitted_slot(ctx) is None
    assert runtime.ConnectedSlot.from_context(ctx) is None
    socket.send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('phase', ['chest', 'death', 'challenge', 'persistent', 'hud'])
@pytest.mark.parametrize(
    'gap',
    ['same_slot', 'different_slot', 'emulator_stream', 'same_stream_wrong_rom', 'closing_socket'],
)
async def test_runtime_poll_cannot_commit_stale_observations(stock_admission, monkeypatch, phase, gap):
    import base64
    from worlds._bizhawk.context import BizHawkClientContext
    from ..data import data
    from ..completion import FULL_COMPLETION_MARKER, FULL_COMPLETION_MARKER_OFFSET
    from ..copy_room_protocol import COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET
    from ..goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET
    from ..phone_protocol import PHONE_CONFIG_BUS_ADDRESS, PHONE_ENABLED_CONFIG
    from ..vitality import HEALTH_ROM_TITLE, VitalityPlan

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = client = KirbyAmClient()
    client.initialize_client()
    auth = client._health_rom_auth = bytes(range(16))
    ctx.auth = base64.b64encode(auth).decode()
    bit, checks = next(iter(client._major_chest_location_ids_by_bit.items()))
    ctx.bizhawk_ctx.streams = object()
    socket = _open_stock_websocket()
    await stock_admission(ctx, missing=checks, socket=socket)
    first_send = send = socket.send
    first_send.reset_mock()
    client._incoming_death_link_pending = True
    client._death_link_enabled = True
    client._receipt_sounds.supported = True
    client._receipt_sounds.pending.append(1)
    client._watcher_server_ready = True
    client._last_challenge_runtime_config_signature = (0, 1)
    client._challenge_runtime_config_revalidate_counter = 100_000
    ctx.slot_data.update(no_extra_lives=True)
    preflight = {
        (GOAL_MARKER_OFFSET, 'ROM'): GOAL_MARKER,
        (PHONE_CONFIG_BUS_ADDRESS, 'System Bus'): PHONE_ENABLED_CONFIG,
        (FULL_COMPLETION_MARKER_OFFSET, 'ROM'): FULL_COMPLETION_MARKER,
        (COPY_ROOM_MARKER_OFFSET, 'ROM'): COPY_ROOM_MARKER,
        (HUB_MARKER_OFFSET, 'ROM'): HUB_MARKER,
        (0xA0, 'ROM'): HEALTH_ROM_TITLE,
        (0x15F690, 'ROM'): VitalityPlan(6, 10).config_word.to_bytes(4, 'little'),
        (data.rom_addresses['gArchipelagoInfo'], 'ROM'): auth,
    }

    side_effect = {
        'chest': client._poll_major_chest_locations,
        'death': client._apply_pending_death_link,
        'challenge': client._sync_challenge_runtime_config,
        'persistent': client._load_persistent_state,
        'hud': client._pump_receipt_sounds,
    }[phase]
    monkeypatch.setattr(client, '_sync_death_link_setting', side_effect)
    monkeypatch.setattr(client, '_sync_enemy_copy_ability_runtime_config', AsyncMock())
    monkeypatch.setattr(client, '_sync_hub_connection_item_ownership', AsyncMock())
    monkeypatch.setattr(client, '_received_item_history_ready', lambda _: False)
    hit = False
    wrong_rom = False
    death_memory = {
        client._native_addr("ai_kirby_state_native"): (300).to_bytes(4, "little"),
        client._native_addr("demo_playback_flags_native"): bytes(4),
        client._native_addr("kirby_hp_native"): b"\x03",
    }

    async def read(_, requests):
        nonlocal hit, send, wrong_rom
        if all((address, domain) in preflight for address, _, domain in requests):
            return [preflight[address, domain] for address, _, domain in requests]
        if not hit:
            hit = True
            if gap in ('same_slot', 'different_slot'):
                await ctx.connection_closed()
                ctx.auth = base64.b64encode(auth).decode()
                send = await stock_admission(ctx, slot=2 if gap == 'different_slot' else 1, missing=checks)
                send.reset_mock()
                client._death_link_enabled = True
            elif gap == 'emulator_stream':
                ctx.bizhawk_ctx.streams = object()
            elif gap == 'closing_socket':
                socket.state = State.CLOSING
                assert not socket.open and not socket.closed
            else:
                wrong_rom = True
        return [
            (bytes(16) if wrong_rom else auth) if address == data.rom_addresses['gArchipelagoInfo'] else
            ((1 << bit).to_bytes(4, 'little') if phase == 'chest' else
             death_memory.get(address, bytes(size)) if phase == 'death' else
             (11).to_bytes(size, 'little') if phase == 'persistent' else bytes(size))
            for address, size, _ in requests
        ]

    with patch.object(bizhawk, 'read', side_effect=read), \
            patch.object(bizhawk, 'write', new_callable=AsyncMock) as write, \
            patch.object(bizhawk, 'guarded_write', new_callable=AsyncMock) as guarded:
        await client.game_watcher(ctx)
        assert hit
        assert client._delivered_item_index == 0
        assert client._incoming_death_link_pending is (gap != 'different_slot')
        first_send.assert_not_awaited()
        send.assert_not_awaited()
        guarded.assert_not_awaited()
        write.assert_not_awaited()
        if phase == 'death' and gap == 'same_slot':
            # A queued death survives expiry and is applied only by a fresh poll.
            await client.game_watcher(ctx)
            hp = client._native_addr('kirby_hp_native')
            assert any(call.args[1] == [(hp, bytes(1), 'System Bus')] for call in guarded.await_args_list)
            assert not client._incoming_death_link_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["replacement_stream", "closing_socket"])
async def test_queued_write_cannot_cross_runtime_boundary(stock_admission, change):
    from worlds._bizhawk.context import BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = KirbyAmClient()
    ctx.client_handler.initialize_client()
    ctx.auth = 'test-auth'
    socket = _open_stock_websocket()
    await stock_admission(ctx, socket=socket)
    connector = ctx.bizhawk_ctx
    old_writer, new_writer = AsyncMock(), AsyncMock()
    connector.streams = (object(), old_writer)
    entered = asyncio.Event()

    async def queued_write():
        poll = runtime.RuntimePoll(ctx, runtime.admitted_slot(ctx), connector, connector.streams, None)
        token = runtime.active_poll.set(poll)
        try:
            entered.set()
            await runtime.write(connector, [(0x02000000, b'\x01', 'System Bus')])
        finally:
            runtime.active_poll.reset(token)

    lock = connector._lock
    runtime.bind_connector(connector)
    async with lock:
        task = asyncio.create_task(queued_write())
        await entered.wait()  # The task is suspended on the transport lock.
        if change == "replacement_stream":
            connector.streams = (object(), new_writer)
        else:
            socket.state = State.CLOSING
            assert not socket.open and not socket.closed
    with pytest.raises(runtime.PollExpired):
        await task
    assert not lock.locked()
    old_writer.write.assert_not_called()
    new_writer.write.assert_not_called()


@pytest.mark.asyncio
async def test_queued_send_popup_cannot_follow_replacement_emulator(stock_admission, monkeypatch):
    import Utils
    from worlds._bizhawk.context import BizHawkClientContext

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = client = KirbyAmClient()
    client.initialize_client()
    client._health_rom_auth = bytes(range(16))
    ctx.auth = 'test-auth'
    await stock_admission(ctx)
    queued = []
    monkeypatch.setattr(Utils, 'async_start', queued.append)
    client._queue_send_popup(ctx, 'An item from the old poll')
    assert len(queued) == 1
    ctx.bizhawk_ctx.streams = object()
    with patch.object(bizhawk, 'send_requests', new_callable=AsyncMock) as wire:
        await queued[0]
    wire.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [False, True])
async def test_stock_guard_error_pauses_watcher_without_leaking_error_and_retries(
    stock_admission, monkeypatch, stale,
):
    from base64 import b64decode, b64encode
    import json

    from worlds._bizhawk.context import BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = client = KirbyAmClient()
    client.initialize_client()
    auth = client._health_rom_auth = bytes(range(16))
    ctx.auth = b64encode(auth).decode()
    socket = _open_stock_websocket()
    await stock_admission(ctx, socket=socket)
    socket.send.reset_mock()

    # Keep handshake-specific coverage in the stock-admission tests. Here
    # the guard and connector error must use the real AP request decoders.
    async def validate(current):
        runtime.bind_validated_rom(current, (0xF00000, auth, "ROM"))
        return True

    ram = {}
    failing = True
    requests_seen = []

    async def connector_send(wire):
        requests = json.loads(wire)
        requests_seen.append([request["type"] for request in requests])
        if failing:
            assert requests_seen[-1] == ["GUARD", "WRITE"]
            if stale:
                socket.state = State.CLOSING
            return json.dumps([
                {"type": "ERROR", "err": "connector detail that must not be logged"},
                {"type": "GUARD_RESPONSE", "value": False},
            ])
        assert requests[0]["type"] == "GUARD"
        assert b64decode(requests[0]["expected_data"]) == auth
        write = requests[1]
        ram[write["address"]] = b64decode(write["value"])
        return json.dumps([
            {"type": "GUARD_RESPONSE", "value": True},
            {"type": "WRITE_RESPONSE", "address": write["address"]},
        ])

    async def write_runtime(current):
        await runtime.write(current.bizhawk_ctx, [(0x02000000, b"\x01", "System Bus")])

    monkeypatch.setattr(ctx.bizhawk_ctx, "_send_message", connector_send)
    monkeypatch.setattr(client, "_health_protocol_ready", validate)
    monkeypatch.setattr(client, "_sync_death_link_setting", write_runtime)
    followup = AsyncMock()
    monkeypatch.setattr(client, "_sync_enemy_copy_ability_runtime_config", followup)
    monkeypatch.setattr(client, "_sync_challenge_runtime_config", AsyncMock())
    monkeypatch.setattr(client, "_sync_hub_connection_item_ownership", AsyncMock())
    monkeypatch.setattr(client, "_received_item_history_ready", lambda _: False)

    with patch.object(client, "_log_verbose") as verbose:
        await client.game_watcher(ctx)
        assert requests_seen == [["GUARD", "WRITE"]]
        assert not ram
        followup.assert_not_awaited()
        socket.send.assert_not_awaited()
        assert client._watcher_requires_bizhawk_resync
        assert not client._ram_state_loaded
        retry_logs = [call for call in verbose.call_args_list if "request failed" in str(call)]
        assert "connector detail" not in str(verbose.call_args_list)
        if stale:
            assert not retry_logs
            assert client._last_watcher_transport_error == "expired_runtime_poll"
            ctx.auth = b64encode(auth).decode()
            socket = _open_stock_websocket()
            await stock_admission(ctx, socket=socket)
        else:
            assert len(retry_logs) == 1
            assert retry_logs[0].args[-1] == "connector_request_error"
        failing = False
        await client.game_watcher(ctx)

    assert requests_seen == [["GUARD", "WRITE"], ["GUARD", "WRITE"]]
    assert ram == {0x02000000: b"\x01"}
    followup.assert_awaited_once()
    assert not client._watcher_requires_bizhawk_resync


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["direct", "homogeneous", "mixed", "cancelled"])
async def test_connector_request_only_normalizes_retryable_poll_errors(stock_admission, kind):
    from worlds._bizhawk.context import BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = KirbyAmClient()
    ctx.client_handler.initialize_client()
    ctx.auth = "test-auth"
    await stock_admission(ctx)
    connector = ctx.bizhawk_ctx
    poll = runtime.RuntimePoll(ctx, runtime.admitted_slot(ctx), connector, connector.streams, None)
    direct = bizhawk.ConnectorError("connector detail")
    errors = {
        "direct": direct,
        "homogeneous": ExceptionGroup("nested", [ExceptionGroup("inner", [direct]), direct]),
        "mixed": ExceptionGroup("mixed", [direct, ValueError("not a connector error")]),
        "cancelled": asyncio.CancelledError(),
    }
    raw_error = errors[kind]
    token = runtime.active_poll.set(poll)
    try:
        with patch.object(bizhawk, "read", new=AsyncMock(side_effect=raw_error)):
            if kind in ("direct", "homogeneous"):
                with pytest.raises(bizhawk.RequestFailedError, match="^connector_request_error$"):
                    await runtime.read(connector, [])
            else:
                with pytest.raises(type(raw_error)) as raised:
                    await runtime.read(connector, [])
                assert raised.value is raw_error
    finally:
        runtime.active_poll.reset(token)


@pytest.mark.asyncio
@pytest.mark.parametrize("send_kind", ["location_checks", "death_link_tags"])
async def test_stock_websocket_disconnect_while_flushing_expires_poll_and_reconnects(
    stock_admission, monkeypatch, send_kind,
):
    from base64 import b64encode
    import json

    from worlds._bizhawk.context import BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = client = KirbyAmClient()
    client.initialize_client()
    auth = client._health_rom_auth = bytes(range(16))
    ctx.auth = b64encode(auth).decode()
    socket = _open_stock_websocket()
    await stock_admission(ctx, socket=socket)
    ctx.slot_data["death_link"] = send_kind == "death_link_tags"

    # Restore the real stock send/drain path after handling Connected. Only
    # its wire transport is simulated, including a loss after frame write.
    del socket.send
    socket.close_connection_task = asyncio.get_running_loop().create_future()
    written = []

    def write_frame(_fin, _opcode, data):
        written.extend(json.loads(data))

    async def lose_connection_during_drain():
        await asyncio.sleep(0)
        socket.state = State.CLOSED
        raise ConnectionResetError("private connector details")

    socket.write_frame_sync = write_frame
    socket._drain = lose_connection_during_drain

    async def validate(current):
        runtime.bind_validated_rom(current, (0xF00000, auth, "ROM"))
        return True

    async def read(_, requests):
        assert requests == [(0xF00000, len(auth), "ROM")]
        return [auth]

    async def send_location_check(current):
        await runtime.send_msgs(current, [{"cmd": "LocationChecks", "locations": [1]}])

    monkeypatch.setattr(client, "_health_protocol_ready", validate)
    if send_kind == "location_checks":
        monkeypatch.setattr(client, "_sync_death_link_setting", send_location_check)
    followup = AsyncMock()
    monkeypatch.setattr(client, "_sync_enemy_copy_ability_runtime_config", followup)
    monkeypatch.setattr(client, "_sync_challenge_runtime_config", AsyncMock())
    monkeypatch.setattr(client, "_sync_hub_connection_item_ownership", AsyncMock())
    monkeypatch.setattr(client, "_received_item_history_ready", lambda _: False)

    with patch.object(bizhawk, "read", side_effect=read), patch.object(client, "_log_verbose") as log:
        await client.game_watcher(ctx)
        assert client._last_watcher_transport_error == "expired_runtime_poll"
        assert client._watcher_requires_bizhawk_resync
        followup.assert_not_awaited()
        assert "private connector details" not in repr(log.call_args_list)
        assert not socket.open and socket.closed

        # The same slot can be admitted on a new socket; the failed send
        # must not end the watcher or permit later phases on the old socket.
        replacement = _open_stock_websocket()
        await stock_admission(ctx, socket=replacement)
        replacement.send.reset_mock()
        await client.game_watcher(ctx)

    if send_kind == "location_checks":
        assert written == [{"cmd": "LocationChecks", "locations": [1]}]
        replacement.send.assert_awaited_once()
        assert json.loads(replacement.send.await_args.args[0]) == written
    else:
        assert written[0]["cmd"] == "ConnectUpdate"
        assert "DeathLink" in written[0]["tags"]
        assert client._death_link_enabled is True
    followup.assert_awaited_once()
    assert not client._watcher_requires_bizhawk_resync


@pytest.mark.asyncio
async def test_stock_login_retries_after_transient_rom_token_read(monkeypatch):
    from base64 import b64encode
    import json

    import Utils
    from worlds._bizhawk.context import AuthStatus, BizHawkClientContext, _game_watcher
    from ..mgba_transport import KirbyMGBATransport

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.client_handler = client = KirbyAmClient()
    client.initialize_client()
    ctx.game = client.game
    ctx.items_handling = 7
    ctx.want_slot_data = True
    ctx.watcher_timeout = 0.001
    ctx.rom_hash = "unchanged"
    ctx.bizhawk_ctx = KirbyMGBATransport()
    ctx.bizhawk_ctx.connection_status = bizhawk.ConnectionStatus.CONNECTED
    socket = _open_stock_websocket()
    ctx.server = SimpleNamespace(socket=socket)
    auth = b64encode(bytes(range(16))).decode("ascii")
    reader = asyncio.StreamReader()
    counts = {"PING": 0, "HASH": 0, "READ": 0}

    class ScriptedConnector:
        def write(self, raw):
            (request,) = json.loads(raw)
            operation = request["type"]
            counts[operation] += 1
            if operation == "PING":
                response = {"type": "PONG"}
                if counts[operation] == 5:
                    ctx.exit_event.set()
            elif operation == "HASH":
                response = {"type": "HASH_RESPONSE", "value": "unchanged"}
            elif counts["READ"] == 1:
                response = {"type": "ERROR", "err": "private temporary connector detail"}
            else:
                response = {"type": "READ_RESPONSE", "value": auth}
            reader.feed_data(json.dumps([response]).encode() + b"\n")

        async def drain(self):
            pass

    ctx.bizhawk_ctx.streams = (reader, ScriptedConnector())
    auth_tasks = []

    def start(coroutine):
        auth_tasks.append(asyncio.create_task(coroutine))

    monkeypatch.setattr(Utils, "get_unique_identifier", lambda: "local-test")
    monkeypatch.setattr(Utils, "async_start", start)
    await asyncio.wait_for(_game_watcher(ctx), 2)
    task_results = await asyncio.gather(*auth_tasks, return_exceptions=True)
    assert counts["READ"] == 2
    assert ctx.auth_status == AuthStatus.PENDING
    assert ctx.auth == auth
    assert len(task_results) == 2
    assert type(task_results[0]) is bizhawk.RequestFailedError
    assert "private temporary connector detail" not in str(task_results[0])
    assert task_results[1] is None
    sent = [message for call in socket.send.await_args_list for message in json.loads(call.args[0])]
    assert [message["cmd"] for message in sent] == ["Connect", "Get"]
    assert sent[0]["name"] == auth


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["transport", "missing_connector", "mixed", "cancelled", "replacement_room"])
async def test_token_read_only_rearms_the_current_recoverable_login(kind):
    from worlds._bizhawk.context import AuthStatus, BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.server = SimpleNamespace(socket=_open_stock_websocket())
    ctx.auth_status = AuthStatus.NEED_INFO
    connector = bizhawk.ConnectorError("connector details")
    errors = {
        "transport": bizhawk.RequestFailedError("connector details"),
        "missing_connector": bizhawk.NotConnectedError("connector details"),
        "mixed": ExceptionGroup("mixed", [connector, ValueError("unrelated")]),
        "cancelled": asyncio.CancelledError(),
        "replacement_room": connector,
    }

    async def read(*_):
        if kind == "replacement_room":
            ctx.server = SimpleNamespace(socket=_open_stock_websocket())
        raise errors[kind]

    retryable = kind in {"transport", "missing_connector", "replacement_room"}
    with patch.object(runtime, "read", side_effect=read):
        with pytest.raises(bizhawk.RequestFailedError if retryable else type(errors[kind])) as caught:
            await KirbyAmClient().set_auth(ctx)
    if retryable:
        assert str(caught.value) == "connector_auth_read_failed"
    else:
        assert caught.value is errors[kind]
    status = AuthStatus.NOT_AUTHENTICATED if retryable and kind != "replacement_room" else AuthStatus.NEED_INFO
    assert ctx.auth is None and ctx.auth_status == status


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["room", "streams", "connector"])
async def test_successful_old_token_read_is_discarded_after_session_change(change):
    from worlds._bizhawk.context import AuthStatus, BizHawkClientContext
    from .. import runtime_session as runtime

    ctx = BizHawkClientContext('ws://local.invalid', None)
    ctx.server = SimpleNamespace(socket=_open_stock_websocket())
    ctx.auth_status = AuthStatus.NEED_INFO

    async def old_read(*_):
        if change == "room":
            ctx.server = SimpleNamespace(socket=_open_stock_websocket())
            ctx.auth = 'new-room-token'
            ctx.auth_status = AuthStatus.AUTHENTICATED
        elif change == "streams":
            ctx.bizhawk_ctx.streams = (None, None)
        else:
            ctx.bizhawk_ctx = bizhawk.BizHawkContext()
        return [b'0123456789abcdef']

    with patch.object(runtime, "read", side_effect=old_read):
        with pytest.raises(bizhawk.RequestFailedError, match="connector_auth_session_changed"):
            await KirbyAmClient().set_auth(ctx)
    if change == "room":
        assert ctx.auth == 'new-room-token'
        assert ctx.auth_status == AuthStatus.AUTHENTICATED
    else:
        assert ctx.auth is None
        assert ctx.auth_status == AuthStatus.NOT_AUTHENTICATED
