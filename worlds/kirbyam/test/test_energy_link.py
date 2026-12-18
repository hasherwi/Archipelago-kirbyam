"""Tests for EnergyLink (Issue #1190) protocol helpers and cell phone battery integration."""
from __future__ import annotations

from contextlib import ExitStack
import struct
from unittest.mock import AsyncMock, patch

import pytest
from NetUtils import NetworkItem

from ..client_commands import build_kirbyam_command_processor
from ..client_links import (
    AP_BATTERY_CONTEXT_COOKIE,
    AP_COPY_CONTEXT_COOKIE,
    AP_PHONE_CONTEXT_COOKIE,
    BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS,
    BATTERY_STANDARD_CAPACITY,
    ENERGY_LINK_CHARGE_COST,
    ENERGY_LINK_DEPOSIT_VALUE,
    ENERGY_LINK_TAG,
    KIRBY_BATTERY_OFFSET,
    build_energy_deposit_packet,
    build_energy_refund_packet,
    build_energy_withdraw_packet,
    energy_link_storage_key,
    format_energy_joules,
    resolve_withdraw_reply,
)
from ..data import data
from ..tracker import SEED_PROTOCOL_VERSIONS
from .test_receipt_journal import make_client
from .test_reset_counter_gaps import Mailbox


def _seed_battery_contexts(
    client,
    box: Mailbox,
    *,
    epoch: int = 7,
    slot: int = 0,
    task: int = 0x03004000,
    phone_owned: bool = True,
    battery_capacity: int | None = None,
    count: int = 3,
    active: int = 1,
) -> tuple[int, int]:
    profile = client._active_rom_profile(None)
    copy_addr = profile.transport_addr("copy_room_context")
    phone_addr = profile.transport_addr("phone_context")
    battery_addr = profile.transport_addr("battery_context")
    proxy_addr = profile.ewram_addr("kirbys") + KIRBY_BATTERY_OFFSET

    copy_bytes = struct.pack(
        "<IIIIIIIII",
        epoch,
        epoch,
        slot,
        0,
        slot,
        task,
        0,
        AP_COPY_CONTEXT_COOKIE,
        0,
    )
    cap_level = battery_capacity if battery_capacity is not None else (3 if phone_owned else 0)
    phone_bytes = struct.pack(
        "<IIII",
        epoch,
        slot,
        cap_level,
        AP_PHONE_CONTEXT_COOKIE,
    )
    battery_bytes = struct.pack(
        "<IIIII",
        AP_BATTERY_CONTEXT_COOKIE,
        task,
        epoch,
        count,
        active,
    )
    box.memory[copy_addr] = copy_bytes
    box.memory[phone_addr] = phone_bytes
    box.memory[battery_addr] = battery_bytes
    box.memory[battery_addr + 12] = count.to_bytes(4, "little")
    box.memory[proxy_addr] = bytes([min(count, 255)])
    box.memory[client._native_addr("kirby_hp_native")] = bytes([6])
    box.memory[client._native_addr("ai_kirby_state_native")] = (300).to_bytes(4, "little")
    return battery_addr, proxy_addr


def _patch_battery_io(box: Mailbox, battery_addr: int):
    orig_read = box.read
    orig_guarded_write = box.guarded_write

    async def read(bridge, requests):
        raw = await orig_read(bridge, requests)
        out = []
        for (addr, size, _domain), chunk in zip(requests, raw):
            if addr == battery_addr and size == 20:
                buf = bytearray(box.memory[battery_addr])
                count_override = box.memory.get(battery_addr + 12)
                if count_override is not None and len(count_override) == 4:
                    buf[12:16] = count_override
                out.append(bytes(buf[:size]))
            else:
                out.append(chunk)
        return out

    async def guarded_write(bridge, writes, guards):
        ok = await orig_guarded_write(bridge, writes, guards)
        if not ok:
            return False
        for w_addr, w_val, _domain in writes:
            if w_addr == battery_addr + 12 and len(w_val) == 4:
                buf = bytearray(box.memory[battery_addr])
                buf[12:16] = w_val
                box.memory[battery_addr] = bytes(buf)
        return True

    return read, guarded_write


def test_energy_link_protocol_math_and_race_resolution():
    assert energy_link_storage_key(0) == "EnergyLink0"
    assert energy_link_storage_key(3) == "EnergyLink3"
    assert format_energy_joules(500) == "500 J"
    assert format_energy_joules(2_500) == "2.5 kJ"
    assert format_energy_joules(375_000_000) == "375.0 MJ"
    assert format_energy_joules(1_500_000_000) == "1.50 GJ"

    dep = build_energy_deposit_packet(0, 2, request_id="d1")
    assert dep["operations"][0] == {"operation": "add", "value": 2 * ENERGY_LINK_DEPOSIT_VALUE}
    wd = build_energy_withdraw_packet(1, 2, request_id="w1")
    assert wd["key"] == "EnergyLink1"
    assert wd["operations"][0] == {"operation": "add", "value": -2 * ENERGY_LINK_CHARGE_COST}
    ref = build_energy_refund_packet(1, 200_000_000)
    assert ref["want_reply"] is False
    assert ref["operations"][0] == {"operation": "add", "value": 200_000_000}

    assert resolve_withdraw_reply(1, 1_000_000_000, 500_000_000) == (1, 0)
    assert resolve_withdraw_reply(1, 0, 0) == (0, 0)
    assert resolve_withdraw_reply(2, 700_000_000, 0) == (1, 200_000_000)


@pytest.fixture
def energy_link_session(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    ctx.game = "Kirby & The Amazing Mirror"
    ctx.server_seed_name = "energy-link-seed"
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx.tags = {"AP"}
    ctx.stored_data = {}
    ctx.slot_data.update(SEED_PROTOCOL_VERSIONS, energy_link=True, minimum_health=6, maximum_health=6)
    ctx.items_received = []
    client = make_client(ctx)
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": []})
    client._sync_interactive_link_session(ctx)
    client._watcher_server_ready = True
    client._ram_state_loaded = True
    box = Mailbox(client)
    battery_addr, proxy_addr = _seed_battery_contexts(client, box)
    read_fn, write_fn = _patch_battery_io(box, battery_addr)

    unrelated = (
        "_sync_death_link_setting",
        "_sync_enemy_copy_ability_runtime_config",
        "_sync_challenge_runtime_config",
        "_sync_starting_kirby_color_runtime_config",
        "_log_boss_shard_debug_window",
        "_reconcile_native_shard_ownership",
        "_reconcile_native_map_ownership",
        "_reconcile_vitality_ownership",
        "_enforce_no_extra_lives",
        "_enforce_health_range",
        "_poll_saved_chest_locations",
        "_poll_boss_defeat_locations",
        "_poll_major_chest_locations",
        "_poll_minor_chest_locations",
        "_poll_vitality_chest_locations",
        "_poll_sound_player_chest_locations",
        "_poll_hub_switch_locations",
        "_poll_lever_locations",
        "_poll_area_visit_locations",
        "_poll_room_sanity_locations",
        "_poll_room_entry_logging",
        "_poll_transition_attempt_events",
        "_probe_boss_defeat_candidates",
        "_probe_unsafe_delivery_candidates",
        "_poll_enemy_ability_reroll_events",
        "_maybe_report_goal",
    )
    display = AsyncMock()
    with ExitStack() as stack:
        for name in unrelated:
            stack.enter_context(patch.object(client, name, new_callable=AsyncMock))
        stack.enter_context(patch.object(client, "_health_protocol_ready", AsyncMock(return_value=True)))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.read", side_effect=read_fn))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=write_fn))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.display_message", display))
        yield client, ctx, box, battery_addr, proxy_addr, display


def _sent_packets(ctx, cmd: str) -> list[dict]:
    return [
        packet
        for call in ctx.send_msgs.await_args_list
        for packet in call.args[0]
        if packet.get("cmd") == cmd
    ]


@pytest.mark.asyncio
async def test_energy_link_subscribes_and_tracks_pool(energy_link_session):
    client, ctx, _box, _bat_addr, _proxy_addr, _display = energy_link_session
    await client.game_watcher(ctx)
    assert ENERGY_LINK_TAG in ctx.tags
    assert any("EnergyLink0" in pkt.get("keys", ()) for pkt in _sent_packets(ctx, "SetNotify"))
    assert any("EnergyLink0" in pkt.get("keys", ()) for pkt in _sent_packets(ctx, "Get"))

    client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 1_250_000_000}})
    assert client._session.energy_link_pool == 1_250_000_000

    client.on_package(ctx, "SetReply", {"key": "EnergyLink0", "value": 900_000_000})
    assert client._session.energy_link_pool == 900_000_000


@pytest.mark.asyncio
async def test_auto_deposit_excess_battery_and_abort_on_guard_failure(energy_link_session):
    client, ctx, box, battery_addr, proxy_addr, _display = energy_link_session
    _seed_battery_contexts(client, box, count=5)
    await client.game_watcher(ctx)

    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == BATTERY_STANDARD_CAPACITY
    assert box.memory[proxy_addr] == bytes([BATTERY_STANDARD_CAPACITY])
    sets = _sent_packets(ctx, "Set")
    assert any(
        s["operations"][0]["value"] == 2 * ENERGY_LINK_DEPOSIT_VALUE for s in sets
    )

    # Guarded write failure must NOT send a deposit packet
    ctx.send_msgs.reset_mock()
    _seed_battery_contexts(client, box, count=4)
    with patch("worlds.kirbyam.client.bizhawk.guarded_write", AsyncMock(return_value=False)):
        await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 4
    assert not _sent_packets(ctx, "Set")


@pytest.mark.asyncio
async def test_auto_withdraw_gated_by_phone_owned_and_drain_cooldown(energy_link_session, monkeypatch):
    client, ctx, box, battery_addr, proxy_addr, _display = energy_link_session
    clock = [100.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    # Pool funded, battery=0, but phone not owned -> no withdraw
    _seed_battery_contexts(client, box, count=0, phone_owned=False)
    await client.game_watcher(ctx)
    client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 600_000_000}})
    ctx.send_msgs.reset_mock()
    await client.game_watcher(ctx)
    assert not _sent_packets(ctx, "Set")

    # Grant phone_owned -> auto-withdraw 1 charge
    _seed_battery_contexts(client, box, count=0, phone_owned=True)
    await client.game_watcher(ctx)
    withdraws = _sent_packets(ctx, "Set")
    assert len(withdraws) == 1
    req_id = withdraws[0]["kirbyam_energy_req"]
    assert withdraws[0]["operations"][0]["value"] == -ENERGY_LINK_CHARGE_COST

    # SetReply grants 1 charge on next watcher tick
    client.on_package(
        ctx,
        "SetReply",
        {
            "key": "EnergyLink0",
            "original_value": 600_000_000,
            "value": 100_000_000,
            "kirbyam_energy_req": req_id,
        },
    )
    await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 1
    assert box.memory[proxy_addr] == bytes([1])

    # Battery Drain Trap imposes 5s cooldown against immediate auto-recharge
    drain_id = data.item_key_to_id["TRAP_BATTERY_DRAIN"]
    ctx.items_received = [NetworkItem(drain_id, 1, 2)]
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": ctx.items_received})
    await client.game_watcher(ctx)
    box.consume()
    ctx.send_msgs.reset_mock()
    _seed_battery_contexts(client, box, count=0, phone_owned=True)
    client.on_package(ctx, "SetReply", {"key": "EnergyLink0", "value": 1_000_000_000})
    await client.game_watcher(ctx)
    assert not _sent_packets(ctx, "Set")

    clock[0] += BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS + 0.1
    await client.game_watcher(ctx)
    assert len(_sent_packets(ctx, "Set")) == 1


@pytest.mark.asyncio
async def test_manual_battery_commands_and_race_refund(energy_link_session):
    client, ctx, box, battery_addr, _proxy_addr, _display = energy_link_session
    await client.game_watcher(ctx)
    client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 700_000_000}})

    class _BaseCmd:
        def __init__(self, c):
            self.ctx = c
            self.messages = []

        def output(self, msg: str):
            self.messages.append(msg)

    ProcCls = build_kirbyam_command_processor(_BaseCmd)
    proc = ProcCls(ctx)

    # /battery status works
    assert proc._cmd_battery() is True
    assert "Kirby battery: 3" in proc.messages[-1]

    # /battery deposit 1
    ctx.send_msgs.reset_mock()
    assert proc._cmd_battery("deposit", "1") is True
    await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 2
    assert any(p["operations"][0]["value"] == ENERGY_LINK_DEPOSIT_VALUE for p in _sent_packets(ctx, "Set"))

    # Withdraw 2 via /energy alias when pool only has 700 MJ -> race yields 1 grant + 200 MJ refund
    _seed_battery_contexts(client, box, count=0, phone_owned=True)
    client._session.energy_link_last_observed_battery = 0
    ctx.send_msgs.reset_mock()
    assert proc._cmd_energy("withdraw", "2") is True
    await client.game_watcher(ctx)
    sets = _sent_packets(ctx, "Set")
    req_id = sets[0]["kirbyam_energy_req"]

    ctx.send_msgs.reset_mock()
    client.on_package(
        ctx,
        "SetReply",
        {
            "key": "EnergyLink0",
            "original_value": 700_000_000,
            "value": 0,
            "kirbyam_energy_req": req_id,
        },
    )
    await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 1
    refund_packets = _sent_packets(ctx, "Set")
    assert any(
        p.get("want_reply") is False and p["operations"][0]["value"] == 200_000_000
        for p in refund_packets
    )

    # /energylink off removes tag
    assert proc._cmd_energylink("off") is True
    await client._sync_interactive_link_settings(ctx)
    assert ENERGY_LINK_TAG not in ctx.tags


@pytest.mark.asyncio
async def test_battery_drain_trap_offer_before_ack_blocks_auto_withdraw(energy_link_session, monkeypatch):
    client, ctx, box, _battery_addr, _proxy_addr, _display = energy_link_session
    clock = [100.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    await client.game_watcher(ctx)
    client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 1_000_000_000}})
    ctx.send_msgs.reset_mock()

    drain_id = data.item_key_to_id["TRAP_BATTERY_DRAIN"]
    ctx.items_received = [NetworkItem(drain_id, 1, 2)]
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": ctx.items_received})

    orig_deliver = client._deliver_items

    async def deliver_then_drain_battery(c, *args, **kwargs):
        await orig_deliver(c, *args, **kwargs)
        _seed_battery_contexts(client, box, count=0, phone_owned=True)

    with patch.object(client, "_deliver_items", side_effect=deliver_then_drain_battery):
        await client.game_watcher(ctx)

    # Cooldown must already block auto-withdraw on the offer tick before ROM ack!
    assert not _sent_packets(ctx, "Set")

    box.consume()
    await client.game_watcher(ctx)
    assert not _sent_packets(ctx, "Set")

    clock[0] += BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS + 0.1
    await client.game_watcher(ctx)
    assert len(_sent_packets(ctx, "Set")) == 1


@pytest.mark.asyncio
async def test_manual_battery_commands_require_phone_owned(energy_link_session):
    client, ctx, box, battery_addr, _proxy_addr, display = energy_link_session
    _seed_battery_contexts(client, box, count=1, phone_owned=False)
    await client.game_watcher(ctx)
    client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 1_000_000_000}})
    ctx.send_msgs.reset_mock()

    class _BaseCmd:
        def __init__(self, c):
            self.ctx = c
            self.messages = []

        def output(self, msg: str):
            self.messages.append(msg)

    ProcCls = build_kirbyam_command_processor(_BaseCmd)
    proc = ProcCls(ctx)

    # Known phone_owned=False rejects at command entry before queueing.
    assert proc._cmd_battery("deposit", "1") is False
    assert "Progressive Cell Battery" in proc.messages[-1]
    assert proc._cmd_battery("withdraw", "1") is False
    assert "Progressive Cell Battery" in proc.messages[-1]
    assert not client._session.energy_link_manual_commands

    # Even if queued before phone ownership was observed, gameplay execution refuses safely.
    client._session.energy_link_phone_owned = None
    assert proc._cmd_battery("deposit", "1") is True
    assert proc._cmd_battery("withdraw", "1") is True
    await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 1
    assert not _sent_packets(ctx, "Set")
    assert any("Progressive Cell Battery" in call.args[1] for call in display.await_args_list)

    display.reset_mock()
    await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 1
    assert not _sent_packets(ctx, "Set")
    assert any("Progressive Cell Battery" in call.args[1] for call in display.await_args_list)


@pytest.mark.asyncio
async def test_queued_grant_delivers_after_energylink_off_and_skipped_withdraw_notifies(energy_link_session):
    client, ctx, box, battery_addr, proxy_addr, display = energy_link_session
    _seed_battery_contexts(client, box, count=0, phone_owned=True)
    await client.game_watcher(ctx)
    client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 500_000_000}})

    class _BaseCmd:
        def __init__(self, c):
            self.ctx = c
            self.messages = []

        def output(self, msg: str):
            self.messages.append(msg)

    ProcCls = build_kirbyam_command_processor(_BaseCmd)
    proc = ProcCls(ctx)

    # Queue manual withdraw, then pool empties before next tick -> clear skip notice.
    ctx.send_msgs.reset_mock()
    assert proc._cmd_battery("withdraw", "1") is True
    client.on_package(ctx, "SetReply", {"key": "EnergyLink0", "value": 0})
    display.reset_mock()
    await client.game_watcher(ctx)
    assert not _sent_packets(ctx, "Set")
    assert any("withdrawal skipped" in call.args[1] for call in display.await_args_list)

    # Re-fund, initiate withdraw, then toggle /energylink off before delivery tick.
    client.on_package(ctx, "SetReply", {"key": "EnergyLink0", "value": 1_000_000_000})
    ctx.send_msgs.reset_mock()
    assert proc._cmd_battery("withdraw", "1") is True
    await client.game_watcher(ctx)
    req_id = _sent_packets(ctx, "Set")[0]["kirbyam_energy_req"]
    client.on_package(
        ctx,
        "SetReply",
        {
            "key": "EnergyLink0",
            "original_value": 1_000_000_000,
            "value": 500_000_000,
            "kirbyam_energy_req": req_id,
        },
    )
    assert proc._cmd_energylink("off") is True
    display.reset_mock()
    await client.game_watcher(ctx)
    assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 1
    assert box.memory[proxy_addr] == bytes([1])
    assert any("+1 battery charge(s)" in call.args[1] for call in display.await_args_list)
