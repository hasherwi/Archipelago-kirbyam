"""DeathLink transitions must run through the watcher gameplay gate (#975)."""
from typing import Any
from unittest.mock import Mock

from CommonClient import process_server_cmd

import pytest

from . import test_deathlink_delivery as delivery

deathlink_session = delivery.deathlink_session
sent_deaths = delivery.sent_deaths


@pytest.mark.asyncio
@pytest.mark.parametrize('hp_value', [0, -1, -128])
async def test_watcher_reports_local_death_once_and_rearms_after_respawn(deathlink_session: Any, hp_value: int) -> None:
    client, ctx, box, hp, display = deathlink_session
    ctx.items_received = []
    await client.game_watcher(ctx)
    box.memory[hp] = bytes([hp_value & 255])
    for _ in range(3):
        await client.game_watcher(ctx)
    assert len(sent_deaths(ctx)) == 1
    assert not box.offers
    box.memory[hp] = bytes([3])
    await client.game_watcher(ctx)
    box.memory[hp] = bytes([0])
    await client.game_watcher(ctx)
    assert len(sent_deaths(ctx)) == 2


@pytest.mark.asyncio
async def test_watcher_received_death_while_dead_does_not_kill_respawn(deathlink_session: Any) -> None:
    client, ctx, box, hp, display = deathlink_session
    ctx.items_received = []
    await client.game_watcher(ctx)
    box.memory[hp] = bytes([0])
    client._incoming_death_link_pending = True
    await client.game_watcher(ctx)
    assert not client._incoming_death_link_pending
    box.memory[hp] = bytes([3])
    await client.game_watcher(ctx)
    assert box.memory[hp] == bytes([3])
    assert not sent_deaths(ctx)
    box.memory[hp] = bytes([0])
    await client.game_watcher(ctx)
    assert len(sent_deaths(ctx)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('state,demo', [(0, 0), (200, 0), (300, 0x10), (9999, 0), (10000, 0)])
async def test_zero_hp_outside_gameplay_never_sends_deathlink(deathlink_session: Any, state: int, demo: int) -> None:
    client, ctx, box, hp, display = deathlink_session
    ctx.items_received = []
    await client.game_watcher(ctx)
    box.memory[hp] = bytes([0])
    box.memory[client._native_addr('ai_kirby_state_native')] = state.to_bytes(4, 'little')
    box.memory[client._native_addr('demo_playback_flags_native')] = demo.to_bytes(4, 'little')
    await client.game_watcher(ctx)
    assert not sent_deaths(ctx)
    assert not box.offers


@pytest.mark.asyncio
@pytest.mark.parametrize('prior_alive_state', [None, False])
async def test_incoming_link_before_alive_poll_does_not_suppress_later_local_death(
    deathlink_session: Any, prior_alive_state: bool | None,
) -> None:
    client, ctx, box, hp, display = deathlink_session
    client._last_local_alive_state = prior_alive_state
    ctx.items_received = []
    client._incoming_death_link_pending = True
    await client.game_watcher(ctx)
    assert box.memory[hp] == bytes([0])
    assert not sent_deaths(ctx)
    box.memory[hp] = bytes([3])
    await client.game_watcher(ctx)
    box.memory[hp] = bytes([0])
    await client.game_watcher(ctx)
    assert len(sent_deaths(ctx)) == 1


@pytest.mark.asyncio
async def test_delayed_self_echo_after_reconnect_does_not_kill_respawn(synthetic_slot_admission, deathlink_session):
    client, ctx, box, hp, display = deathlink_session
    ctx.items_received = []
    ctx.player_names = {ctx.slot: "Kirby"}
    ctx.on_package.side_effect = lambda cmd, args: client.on_package(ctx, cmd, args)
    ctx.on_deathlink.side_effect = lambda data: setattr(ctx, "last_death_link", data["time"])
    client._sync_death_link_event_session(ctx)
    await client.game_watcher(ctx)
    box.memory[hp] = bytes([0])
    await client.game_watcher(ctx)
    [sent] = sent_deaths(ctx)

    # A same-slot transport replacement and respawn must preserve outbound identity.
    ctx.server.socket = Mock(closed=False)
    client._reset_reconnect_transient_state()
    client._death_link_enabled = True
    client.on_package(ctx, "Connected", {})
    client.on_package(ctx, "ReceivedItems", {"index": 0})
    box.memory[hp] = bytes([3])
    await client.game_watcher(ctx)
    echo = {**sent, "cmd": "Bounced"}
    await process_server_cmd(ctx, echo)
    assert not client._incoming_death_link_pending
    await client.game_watcher(ctx)
    assert box.memory[hp] == bytes([3])

    # A peer is accepted even if their clock trails the local send timestamp.
    peer = {**echo, "data": {"time": sent["data"]["time"] - 1, "source": "Peer"}}
    await process_server_cmd(ctx, peer)
    assert client._incoming_death_link_pending
    await client.game_watcher(ctx)
    assert box.memory[hp] == bytes([0])
    assert len(sent_deaths(ctx)) == 1
