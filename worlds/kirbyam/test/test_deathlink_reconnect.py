"""Incoming DeathLink replay suppression belongs to the authenticated slot."""
from unittest.mock import Mock

from CommonClient import process_server_cmd

import pytest

from worlds._bizhawk import NotConnectedError, RequestFailedError

from ..client import KirbyAmClient
from ..runtime_session import ConnectedSlot
from .test_deathlink_delivery import deathlink_session, sent_deaths  # noqa: F401


def packet(timestamp=100.0, source="Isolated peer"):
    return {"cmd": "Bounced", "tags": ["DeathLink"], "data": {"time": timestamp, "source": source}}


def set_playable_runtime(client, box, hp, state):
    """A live player task distinguishes a completed save from ending screens."""
    box.memory[client._native_addr("ai_kirby_state_native")] = state.to_bytes(4, "little")
    if state == 300:
        return
    task = 0x03001A40
    header = bytearray(20)
    header[2:4] = (0x19A0).to_bytes(2, "little")
    header[4:6] = (0x1A54).to_bytes(2, "little")
    header[6:8] = (0x3A58).to_bytes(2, "little")
    header[8:12] = (0x0803EE19).to_bytes(4, "little")
    header[16:18] = (0x3000).to_bytes(2, "little")
    box.memory[hp - 0x34] = task.to_bytes(4, "little")
    box.memory[task] = bytes(header)
    box.memory[0x03003A58] = b"\0"
    box.memory[client._native_addr("current_room_native")] = (101).to_bytes(2, "little")
    box.memory[hp - 0xA0] = (101).to_bytes(2, "little")
    box.memory[client._native_addr("demo_playback_flags_native")] = bytes(4)


@pytest.mark.asyncio
@pytest.mark.parametrize("native_state", [300, 9999, 10000])
async def test_same_slot_reconnect_does_not_repeat_native_death(synthetic_slot_admission, deathlink_session, native_state):
    client, ctx, box, hp, display = deathlink_session
    set_playable_runtime(client, box, hp, native_state)
    ctx.items_received = []
    client.on_package(ctx, "Bounced", packet())
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\0"
    box.memory[hp] = b"\3"
    await client.game_watcher(ctx)
    server = ctx.server
    ctx.server = None
    await client.game_watcher(ctx)
    assert not client._incoming_death_link_pending
    assert list(client._received_death_links) == [(100.0, "Isolated peer")]
    ctx.server = server
    client._death_link_enabled = True
    client._reset_reconnect_transient_state()
    client.on_package(ctx, "Connected", {})
    client.on_package(ctx, "ReceivedItems", {"index": 0})
    for timestamp in (100.0, 100.0):
        client.on_package(ctx, "Bounced", packet(timestamp))
        await client.game_watcher(ctx)
        assert box.memory[hp] == b"\3"
    client.on_package(ctx, "Bounced", packet(101.0))
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\0"
    assert not sent_deaths(ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize("transport_resync", [False, True])
async def test_deathlink_queued_during_config_survives_watcher_reset(
        synthetic_slot_admission, deathlink_session, monkeypatch, transport_resync):
    client, ctx, box, hp, _display = deathlink_session
    set_playable_runtime(client, box, hp, 300)
    ctx.items_received = []
    server = ctx.server
    ctx.server = None
    await client.game_watcher(ctx)
    ctx.server = server
    client.on_package(ctx, "Connected", {})
    client.on_package(ctx, "ReceivedItems", {"index": 0})
    client._watcher_requires_bizhawk_resync = transport_resync
    ctx.slot_data["death_link"] = True
    monkeypatch.setattr(client, "_sync_death_link_setting",
                        KirbyAmClient._sync_death_link_setting.__get__(client))

    async def packet_during_bridge_config(_ctx):
        client.on_package(ctx, "Bounced", packet(101.0))
        assert client._incoming_death_link_pending

    monkeypatch.setattr(client, "_sync_enemy_copy_ability_runtime_config", packet_during_bridge_config)
    await client.game_watcher(ctx)

    assert box.memory[hp] == b"\0"
    assert not client._incoming_death_link_pending
    assert list(client._received_death_links) == [(101.0, "Isolated peer")]
    assert not sent_deaths(ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [NotConnectedError, RequestFailedError])
async def test_runtime_config_transport_failure_is_recovered_in_world(deathlink_session, monkeypatch, failure):
    client, ctx, _box, _hp, _display = deathlink_session

    async def failed_bridge_config(_ctx):
        raise failure("fixture connector unavailable")

    monkeypatch.setattr(client, "_sync_enemy_copy_ability_runtime_config", failed_bridge_config)
    await client.game_watcher(ctx)

    assert client._watcher_requires_bizhawk_resync
    assert not client._ram_state_loaded


@pytest.mark.parametrize("field,value", [
    ("server_seed_name", "other-seed"), ("auth", "other-auth"), ("team", 7), ("slot", 8),
])
def test_changed_identity_has_its_own_deathlink_history(mock_bizhawk_context, field, value):
    ctx = mock_bizhawk_context
    client = KirbyAmClient()
    client.initialize_client()
    ctx.slot_data["death_link"] = True
    client.on_package(ctx, "Bounced", packet())
    client._incoming_death_link_pending = False
    setattr(ctx, field, value)
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx._kirby_connected_slot = ConnectedSlot.from_context(ctx)
    client.on_package(ctx, "Bounced", packet(99.0))
    assert client._incoming_death_link_pending
    assert list(client._received_death_links) == [(99.0, "Isolated peer")]


@pytest.mark.asyncio
async def test_disable_enable_preserves_same_slot_replay_suppression(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    client = KirbyAmClient()
    client.initialize_client()
    ctx.slot_data["death_link"] = True
    client.on_package(ctx, "Bounced", packet())
    ctx.slot_data["death_link"] = False
    await client._sync_death_link_setting(ctx)
    assert not client._incoming_death_link_pending
    ctx.slot_data["death_link"] = True
    await client._sync_death_link_setting(ctx)
    client.on_package(ctx, "Bounced", packet())
    assert not client._incoming_death_link_pending
    client.on_package(ctx, "Bounced", packet(101.0))
    assert client._incoming_death_link_pending


def test_disconnected_packets_do_not_change_replay_history(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    client = KirbyAmClient()
    client.initialize_client()
    ctx.slot_data["death_link"] = True
    client.on_package(ctx, "Bounced", packet())
    client._incoming_death_link_pending = False
    ctx.server = None
    client.on_package(ctx, "Bounced", packet(101.0))
    assert not client._incoming_death_link_pending
    assert list(client._received_death_links) == [(100.0, "Isolated peer")]


@pytest.mark.asyncio
@pytest.mark.parametrize("native_state", [9999, 10000])
@pytest.mark.parametrize("credits_flags", [0x20, 0x40])
async def test_completed_save_credits_defer_death_and_item_delivery(
    deathlink_session, native_state, credits_flags
):
    client, ctx, box, hp, display = deathlink_session
    set_playable_runtime(client, box, hp, native_state)
    demo = client._native_addr("demo_playback_flags_native")
    box.memory[demo] = credits_flags.to_bytes(4, "little")
    client.on_package(ctx, "Bounced", packet())
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\3"
    assert client._incoming_death_link_pending
    assert not box.offers
    # Returning to playable completed-save state applies the death first.
    box.memory[demo] = bytes(4)
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\0"
    assert not box.offers
    box.memory[hp] = b"\3"
    await client.game_watcher(ctx)
    assert box.offers == [3860018]
    box.consume()
    await client.game_watcher(ctx)
    assert box.applied == [3860018]
    assert client._receipt_journal.acknowledged('[3860018,3960301,1,0]')
    assert not sent_deaths(ctx)


@pytest.mark.asyncio
async def test_distinct_peer_deaths_allow_clock_skew(deathlink_session):
    client, ctx, box, hp, _ = deathlink_session
    ctx.items_received = []
    ctx.on_package.side_effect = lambda cmd, args: client.on_package(ctx, cmd, args)

    await process_server_cmd(ctx, packet(100.0, "Fast clock"))
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\0"

    box.memory[hp] = b"\3"
    await client.game_watcher(ctx)
    await process_server_cmd(ctx, packet(99.0, "Slow clock"))
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\0"

    box.memory[hp] = b"\3"
    await client.game_watcher(ctx)
    # An exact time alone does not identify a death from a different peer.
    await process_server_cmd(ctx, packet(99.0, "Third peer"))
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\0"

    box.memory[hp] = b"\3"
    await client.game_watcher(ctx)
    for replay in (packet(100.0, "Fast clock"), packet(99.0, "Slow clock"), packet(99.0, "Third peer")):
        await process_server_cmd(ctx, replay)
    await client.game_watcher(ctx)
    assert box.memory[hp] == b"\3"
    assert not sent_deaths(ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["before_disconnect", "after_connected"])
@pytest.mark.parametrize("slot_change", [None, "new_slot", "opt_out"])
async def test_peer_death_across_real_socket_gap(
    synthetic_slot_admission, deathlink_session, monkeypatch, phase, slot_change,
):
    client, ctx, box, hp, _ = deathlink_session
    ctx.items_received = []
    ctx.on_package.side_effect = lambda cmd, args: client.on_package(ctx, cmd, args)
    monkeypatch.setattr(client, "_sync_death_link_setting",
                        KirbyAmClient._sync_death_link_setting.__get__(client))
    await client.game_watcher(ctx)

    if phase == "before_disconnect":
        await process_server_cmd(ctx, packet())
        assert client._incoming_death_link_pending
    ctx.server = None
    await client.game_watcher(ctx)
    if slot_change == "new_slot":
        ctx.slot = 2
    if slot_change == "opt_out":
        ctx.slot_data["death_link"] = False
    ctx.server = Mock(socket=Mock(closed=False))
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    client.on_package(ctx, "Connected", {})
    client.on_package(ctx, "ReceivedItems", {"index": 0})
    if phase == "after_connected":
        await process_server_cmd(ctx, packet())
    await client.game_watcher(ctx)

    expect_death = slot_change is None or (slot_change == "new_slot" and phase == "after_connected")
    assert box.memory[hp] == (b"\0" if expect_death else b"\3")
    assert not client._incoming_death_link_pending
    assert not sent_deaths(ctx)
