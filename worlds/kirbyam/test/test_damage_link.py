"""Tests for DamageLink (SharedDamage, Issue #1189) protocol helpers and client behavior."""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack
import struct
from unittest.mock import AsyncMock, patch

import pytest
from NetUtils import NetworkItem

from ..client_commands import build_kirbyam_command_processor
from ..client_links import (
    DAMAGE_LINK_MAX_INCOMING_PACKET_POINTS,
    DAMAGE_LINK_TAG,
    DAMAGE_POINTS_PER_HP,
    KIRBY_ABILITY_OFFSET,
    KIRBY_HP_OFFSET,
    KIRBY_MAX_HP_OFFSET,
    KIRBY_ROOM_ID_OFFSET,
    KIRBY_STRUCT_SNAPSHOT_SIZE,
    KIRBY_UNK5C_IFRAME_VALUE,
    KIRBY_UNK5C_OFFSET,
    KIRBY_UNK62_PENDING_DOORWAY,
    KIRBY_UNKC_CANDY_MASK,
    KIRBY_UNKC_OFFSET,
    KirbyPhysicsSnapshot,
    build_outgoing_damage_link_packet,
    can_apply_damage_link,
    parse_incoming_damage_link_packet,
)
from ..data import data
from ..tracker import SEED_PROTOCOL_VERSIONS
from .test_receipt_journal import make_client
from .test_reset_counter_gaps import Mailbox


def _snapshot(**overrides) -> KirbyPhysicsSnapshot:
    defaults = dict(
        flags=0,
        unk_c=0,
        xspeed=0,
        yspeed=0,
        unk_5c=0,
        room_id=101,
        unk_62=0,
        movement_override_x=0,
        movement_override_y=0,
        animation_index=0,
        battery_proxy=3,
        hp=6,
        max_hp=6,
        ability=1,
        unk_110=0,
        current_room=101,
        interlude_task=0,
        pause_flags=0,
        main_flags=0,
    )
    defaults.update(overrides)
    return KirbyPhysicsSnapshot(**defaults)


def _sent_damage_packets(ctx) -> list[dict]:
    return [
        packet
        for call in ctx.send_msgs.await_args_list
        for packet in call.args[0]
        if packet.get("cmd") == "Bounce" and DAMAGE_LINK_TAG in packet.get("tags", ())
    ]


def _seed_kirby_snapshot_memory(
    client,
    box: Mailbox,
    *,
    hp: int = 6,
    max_hp: int = 6,
    room: int = 101,
    unk_c: int = 0,
    unk_5c: int = 0,
    ability: int = 1,
    animation_index: int = 0,
) -> tuple[int, int]:
    profile = client._active_rom_profile(None)
    kirbys_addr = profile.ewram_addr("kirbys")
    kirby_buf = bytearray(KIRBY_STRUCT_SNAPSHOT_SIZE)
    struct.pack_into("<I", kirby_buf, KIRBY_UNKC_OFFSET, unk_c)
    struct.pack_into("<I", kirby_buf, KIRBY_UNK5C_OFFSET, unk_5c)
    struct.pack_into("<H", kirby_buf, KIRBY_ROOM_ID_OFFSET, room)
    struct.pack_into("<H", kirby_buf, 0xD4, animation_index)
    kirby_buf[KIRBY_HP_OFFSET] = hp & 0xFF
    kirby_buf[KIRBY_MAX_HP_OFFSET] = max_hp & 0xFF
    kirby_buf[KIRBY_ABILITY_OFFSET] = ability & 0xFF

    box.memory[kirbys_addr] = bytes(kirby_buf)

    hp_addr = client._native_addr("kirby_hp_native")
    max_hp_addr = client._native_addr("kirby_max_hp_native")
    box.memory[hp_addr] = bytes([hp & 0xFF])
    box.memory[kirbys_addr + KIRBY_ROOM_ID_OFFSET] = room.to_bytes(2, "little")
    box.memory[max_hp_addr] = bytes([max_hp & 0xFF])
    box.memory[profile.ewram_addr("current_room")] = room.to_bytes(2, "little")
    box.memory[profile.ewram_addr("in_game_interlude_task")] = (0).to_bytes(4, "little")
    box.memory[profile.iwram_addr("pause_flags")] = b"\x00"
    box.memory[profile.iwram_addr("main_flags")] = (0).to_bytes(4, "little")
    box.memory[client._native_addr("ai_kirby_state_native")] = (300).to_bytes(4, "little")
    return kirbys_addr, hp_addr


def _patch_physics_read(box: Mailbox, kirbys_addr: int):
    orig_read = box.read

    async def read(bridge, requests):
        raw = await orig_read(bridge, requests)
        out = []
        for (addr, size, _domain), chunk in zip(requests, raw):
            if addr == kirbys_addr and size == KIRBY_STRUCT_SNAPSHOT_SIZE:
                buf = bytearray(box.memory.get(kirbys_addr, bytes(KIRBY_STRUCT_SNAPSHOT_SIZE)))
                hp_scalar = box.memory.get(kirbys_addr + KIRBY_HP_OFFSET)
                if hp_scalar:
                    buf[KIRBY_HP_OFFSET] = hp_scalar[0]
                out.append(bytes(buf[:size]))
            elif addr == kirbys_addr + KIRBY_HP_OFFSET and size == 1:
                hp_scalar = box.memory.get(kirbys_addr + KIRBY_HP_OFFSET)
                if hp_scalar is not None:
                    out.append(hp_scalar[:1])
                else:
                    buf = box.memory.get(kirbys_addr, bytes(KIRBY_STRUCT_SNAPSHOT_SIZE))
                    out.append(bytes([buf[KIRBY_HP_OFFSET]]))
            else:
                out.append(chunk)
        return out

    return read


def _patch_physics_guarded_write(box: Mailbox, kirbys_addr: int):
    orig_guarded_write = box.guarded_write

    async def guarded_write(bridge, writes, guards):
        buf = bytearray(box.memory.get(kirbys_addr, bytes(KIRBY_STRUCT_SNAPSHOT_SIZE)))
        hp_scalar = box.memory.get(kirbys_addr + KIRBY_HP_OFFSET)
        if hp_scalar:
            buf[KIRBY_HP_OFFSET] = hp_scalar[0]
        remaining_guards = []
        for g_addr, g_expected, g_domain in guards:
            if kirbys_addr <= g_addr < kirbys_addr + KIRBY_STRUCT_SNAPSHOT_SIZE:
                off = g_addr - kirbys_addr
                if bytes(buf[off:off + len(g_expected)]) != g_expected:
                    return False
            else:
                remaining_guards.append((g_addr, g_expected, g_domain))
        ok = await orig_guarded_write(bridge, writes, remaining_guards)
        if not ok:
            return False
        for w_addr, w_val, _domain in writes:
            if w_addr == kirbys_addr + KIRBY_HP_OFFSET:
                buf[KIRBY_HP_OFFSET] = w_val[0]
                box.memory[kirbys_addr] = bytes(buf)
        return True

    return guarded_write


def test_parse_incoming_damage_link_validation_cap_and_dedupe():
    seen: deque[tuple[str, str, float]] = deque(maxlen=64)
    # Self UUID filtered
    assert (
        parse_incoming_damage_link_packet(
            {
                "tags": [DAMAGE_LINK_TAG],
                "data": {"time": 10.0, "uuid": "me", "source": "Ally", "damage_points": 40},
            },
            local_uuid="me",
            local_player_name="Kirby",
            seen_identities=seen,
        )
        is None
    )
    # Self player name fallback filtered when uuid is omitted
    assert (
        parse_incoming_damage_link_packet(
            {
                "tags": [DAMAGE_LINK_TAG],
                "data": {"time": 10.0, "source": "Kirby", "damage_points": 40},
            },
            local_uuid="me",
            local_player_name="Kirby",
            seen_identities=seen,
        )
        is None
    )
    # Valid packet capped at 60 points
    parsed = parse_incoming_damage_link_packet(
        {
            "tags": [DAMAGE_LINK_TAG],
            "data": {"time": 11.0, "uuid": "other", "source": "Ally", "damage_points": 999, "cause": "Bonk"},
        },
        local_uuid="me",
        local_player_name="Kirby",
        seen_identities=seen,
    )
    assert parsed == (DAMAGE_LINK_MAX_INCOMING_PACKET_POINTS, "Ally", "Bonk")
    # Duplicate identity dropped
    assert (
        parse_incoming_damage_link_packet(
            {
                "tags": [DAMAGE_LINK_TAG],
                "data": {"time": 11.0, "uuid": "other", "source": "Ally", "damage_points": 20},
            },
            local_uuid="me",
            local_player_name="Kirby",
            seen_identities=seen,
        )
        is None
    )
    # Bad numbers rejected
    for bad in (0, -5, True, float("nan"), float("inf"), "nope"):
        assert (
            parse_incoming_damage_link_packet(
                {
                    "tags": [DAMAGE_LINK_TAG],
                    "data": {"time": 12.0, "uuid": "other", "source": "Ally", "damage_points": bad},
                },
                local_uuid="me",
                local_player_name="Kirby",
                seen_identities=seen,
            )
            is None
        )


def test_build_outgoing_damage_link_packet_and_safety_gates():
    pkt = build_outgoing_damage_link_packet(damage_hp=2, source="Kirby", local_uuid="u1", event_time=123.5)
    assert pkt == {
        "cmd": "Bounce",
        "tags": [DAMAGE_LINK_TAG],
        "data": {
            "time": 123.5,
            "uuid": "u1",
            "source": "Kirby",
            "damage_points": 2 * DAMAGE_POINTS_PER_HP,
            "cause": "Kirby took 2 HP of damage",
        },
    }
    assert can_apply_damage_link(_snapshot()) == (True, "ok")
    assert can_apply_damage_link(_snapshot(hp=0)) == (False, "dead")
    assert can_apply_damage_link(_snapshot(hp=1)) == (False, "at_minimum_hp")
    assert can_apply_damage_link(_snapshot(unk_c=KIRBY_UNKC_CANDY_MASK)) == (False, "invincibility_candy")
    assert can_apply_damage_link(_snapshot(unk_5c=KIRBY_UNK5C_IFRAME_VALUE)) == (False, "iframes")
    assert can_apply_damage_link(_snapshot(unk_62=KIRBY_UNK62_PENDING_DOORWAY)) == (False, "unsafe_state")
    assert can_apply_damage_link(_snapshot(room_id=101, current_room=102)) == (False, "unsafe_state")
    assert can_apply_damage_link(_snapshot(animation_index=39)) == (False, "unsafe_state")


@pytest.fixture
def damage_link_session(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    ctx.game = "Kirby & The Amazing Mirror"
    ctx.server_seed_name = "damage-link-seed"
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx.tags = {"AP"}
    ctx.player_names = {1: "Kirby", 2: "Ally"}
    ctx.slot_data.update(SEED_PROTOCOL_VERSIONS, damage_link=True, minimum_health=6, maximum_health=6)
    ctx.items_received = []
    client = make_client(ctx)
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": []})
    client._sync_interactive_link_session(ctx)
    client._watcher_server_ready = True
    client._ram_state_loaded = True
    box = Mailbox(client)
    kirbys_addr, hp_addr = _seed_kirby_snapshot_memory(client, box, hp=6, max_hp=6)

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
        stack.enter_context(
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=_patch_physics_read(box, kirbys_addr))
        )
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write))
        stack.enter_context(
            patch(
                "worlds.kirbyam.client.bizhawk.guarded_write",
                side_effect=_patch_physics_guarded_write(box, kirbys_addr),
            )
        )
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.display_message", display))
        yield client, ctx, box, kirbys_addr, hp_addr, display


@pytest.mark.asyncio
async def test_disabled_damage_link_uses_zero_io(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    ctx.tags = {"AP"}
    ctx.slot_data.update(SEED_PROTOCOL_VERSIONS, damage_link=False, energy_link=False, knockback_link=False)
    client = make_client(ctx)
    client._sync_interactive_link_session(ctx)
    with patch("worlds.kirbyam.client.bizhawk.read") as mock_read, patch(
        "worlds.kirbyam.client.bizhawk.guarded_write"
    ) as mock_write:
        await client._sync_interactive_link_settings(ctx)
        await client._poll_interactive_links(ctx)
    ctx.send_msgs.assert_not_awaited()
    mock_read.assert_not_called()
    mock_write.assert_not_called()


@pytest.mark.asyncio
async def test_incoming_damage_link_non_lethal_cooldown_and_no_echo(damage_link_session, monkeypatch):
    client, ctx, box, _kirbys_addr, hp_addr, display = damage_link_session
    clock = [100.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    await client.game_watcher(ctx)
    assert DAMAGE_LINK_TAG in ctx.tags
    assert not _sent_damage_packets(ctx)

    # Queue 60 points -> reduces HP from 6 to 3
    client.on_package(
        ctx,
        "Bounced",
        {
            "tags": [DAMAGE_LINK_TAG],
            "data": {"time": 1.0, "uuid": "ally-1", "source": "Ally", "damage_points": 60},
        },
    )
    await client.game_watcher(ctx)
    assert box.memory[hp_addr] == bytes([3])
    assert client._session.damage_link_buffered_points == 0
    assert any("Damage Link: -3 HP from Ally" in call.args[1] for call in display.await_args_list)

    # Next tick must NOT echo our own incoming DamageLink reduction
    clock[0] += 0.2
    await client.game_watcher(ctx)
    assert not _sent_damage_packets(ctx)

    # Queue 80 points while cooldown active -> buffered, not applied yet
    client.on_package(
        ctx,
        "Bounced",
        {
            "tags": [DAMAGE_LINK_TAG],
            "data": {"time": 2.0, "uuid": "ally-1", "source": "Ally", "damage_points": 200},
        },
    )
    await client.game_watcher(ctx)
    assert box.memory[hp_addr] == bytes([3])
    assert client._session.damage_link_buffered_points == 60

    # After 1.0s cooldown expires, clamps to 1 HP (-2 HP = 40 pts), 20 pts remain buffered
    clock[0] += 1.1
    await client.game_watcher(ctx)
    assert box.memory[hp_addr] == bytes([1])
    assert client._session.damage_link_buffered_points == 20
    assert not _sent_damage_packets(ctx)


@pytest.mark.asyncio
async def test_outgoing_organic_and_lethal_damage(damage_link_session, monkeypatch):
    client, ctx, box, _kirbys_addr, hp_addr, _display = damage_link_session
    clock = [10.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    await client.game_watcher(ctx)
    box.memory[hp_addr] = bytes([4])
    await client.game_watcher(ctx)
    sent = _sent_damage_packets(ctx)
    assert len(sent) == 1
    assert sent[0]["data"]["damage_points"] == 40

    # Organic death (4 -> 0) transitions into non_gameplay_kirby_dead
    box.memory[hp_addr] = bytes([0])
    await client.game_watcher(ctx)
    sent = _sent_damage_packets(ctx)
    assert len(sent) == 2
    assert sent[1]["data"]["damage_points"] == 80

    # Remaining dead does not re-send
    await client.game_watcher(ctx)
    assert len(_sent_damage_packets(ctx)) == 2


@pytest.mark.asyncio
async def test_health_down_and_bomb_trap_and_deathlink_suppress_outgoing_damage(damage_link_session, monkeypatch):
    client, ctx, box, _kirbys_addr, hp_addr, _display = damage_link_session
    clock = [10.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    health_down_id = data.item_key_to_id["TRAP_HEALTH_DOWN"]
    bomb_id = data.item_key_to_id["TRAP_BOMB"]
    ctx.items_received = [
        NetworkItem(health_down_id, 1, 2),
        NetworkItem(bomb_id, 2, 2),
    ]
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": ctx.items_received})

    await client.game_watcher(ctx)
    # Health Down Trap executes in ROM: drops 6 -> 4 and acknowledges item 0
    box.consume()
    box.memory[hp_addr] = bytes([4])
    await client.game_watcher(ctx)
    assert not _sent_damage_packets(ctx)

    # Bomb Trap executes in ROM: drops 4 -> 0 and acknowledges item 1
    box.consume()
    box.memory[hp_addr] = bytes([0])
    await client.game_watcher(ctx)
    assert not _sent_damage_packets(ctx)

    # Respawn at 6 HP clears suppression, then organic hit sends 20 pts
    box.memory[hp_addr] = bytes([6])
    await client.game_watcher(ctx)
    box.memory[hp_addr] = bytes([5])
    await client.game_watcher(ctx)
    sent = _sent_damage_packets(ctx)
    assert len(sent) == 1
    assert sent[0]["data"]["damage_points"] == 20


@pytest.mark.asyncio
async def test_damagelink_command_and_reconnect_reset(damage_link_session):
    client, ctx, _box, _kirbys_addr, _hp_addr, _display = damage_link_session
    await client.game_watcher(ctx)

    class _BaseCmd:
        def __init__(self, c):
            self.ctx = c
            self.messages = []

        def output(self, msg: str):
            self.messages.append(msg)

    ProcCls = build_kirbyam_command_processor(_BaseCmd)
    proc = ProcCls(ctx)
    assert proc._cmd_damagelink("off") is True
    assert "disabled" in proc.messages[-1].lower()
    await client._sync_interactive_link_settings(ctx)
    assert DAMAGE_LINK_TAG not in ctx.tags

    assert proc._cmd_damagelink("on") is True
    await client._sync_interactive_link_settings(ctx)
    assert DAMAGE_LINK_TAG in ctx.tags

    # Switching slot clears runtime override back to new slot's slot_data
    ctx.server_seed_name = "other-seed"
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx.slot_data = {**SEED_PROTOCOL_VERSIONS, "damage_link": False}
    with patch("worlds.kirbyam.client._current_seed_slot", return_value=True):
        client.on_package(ctx, "Connected", {})
    assert client._session.damage_link_override is None
    assert client._effective_damage_link_enabled(ctx) is False


@pytest.mark.asyncio
async def test_incoming_death_link_suppresses_damage_link_until_respawn(damage_link_session):
    client, ctx, box, _kirbys_addr, hp_addr, _display = damage_link_session
    await client.game_watcher(ctx)

    # Apply incoming DeathLink while DamageLink is active: must set HP to 0 without sending SharedDamage
    client._death_link_enabled = True
    client._incoming_death_link_pending = True
    await client._apply_pending_death_link(ctx)
    assert box.memory[hp_addr] == bytes([0])
    assert client._session.damage_link_suppress_until_respawn is True
    await client._handle_dead_tick_damage_link(ctx)
    assert not _sent_damage_packets(ctx)

    # Respawn restores normal DamageLink reporting
    box.memory[hp_addr] = bytes([6])
    await client.game_watcher(ctx)
    box.memory[hp_addr] = bytes([4])
    await client.game_watcher(ctx)
    sent = _sent_damage_packets(ctx)
    assert len(sent) == 1
    assert sent[0]["data"]["damage_points"] == 40


@pytest.mark.asyncio
async def test_trap_offer_before_ack_race_does_not_leak_damage_link(damage_link_session):
    client, ctx, box, _kirbys_addr, hp_addr, _display = damage_link_session
    await client.game_watcher(ctx)

    health_down_id = data.item_key_to_id["TRAP_HEALTH_DOWN"]
    bomb_id = data.item_key_to_id["TRAP_BOMB"]
    ctx.items_received = [NetworkItem(health_down_id, 1, 2)]
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": ctx.items_received})

    # Case 1: Health Down Trap #1 is offered and GBA mutates HP 6 -> 4 BEFORE ACK in the same tick.
    orig_deliver = client._deliver_items

    async def deliver_then_mutate_hp(c, *args, **kwargs):
        await orig_deliver(c, *args, **kwargs)
        box.memory[hp_addr] = bytes([4])

    with patch.object(client, "_deliver_items", side_effect=deliver_then_mutate_hp):
        await client.game_watcher(ctx)
    assert not _sent_damage_packets(ctx)

    # Next tick ACKs trap #1: must NOT double-credit self_inflicted_hp.
    box.consume()
    await client.game_watcher(ctx)
    assert client._session.damage_link_self_inflicted_hp == 0

    # Confirm an organic enemy hit (4 -> 3) still sends SharedDamage(20).
    box.memory[hp_addr] = bytes([3])
    await client.game_watcher(ctx)
    sent = _sent_damage_packets(ctx)
    assert len(sent) == 1 and sent[0]["data"]["damage_points"] == 20

    # Case 2: Health Down Trap #2 is offered, poll runs while HP is still 3,
    # then GBA mutates 3 -> 1 next tick before ACK.
    ctx.send_msgs.reset_mock()
    ctx.items_received.append(NetworkItem(health_down_id, 2, 2))
    client.on_package(ctx, "ReceivedItems", {"index": 1, "items": [ctx.items_received[1]]})
    await client.game_watcher(ctx)  # offers trap #2; hp still 3; self_inflicted credit must stay armed
    assert client._session.damage_link_self_inflicted_hp == 2
    box.memory[hp_addr] = bytes([1])
    await client.game_watcher(ctx)  # hp drops 3 -> 1 while still pending -> absorbed, zero SharedDamage
    assert not _sent_damage_packets(ctx)
    box.consume()
    await client.game_watcher(ctx)  # ACK trap #2 -> self_inflicted == 0
    assert client._session.damage_link_self_inflicted_hp == 0

    # Case 3: Bomb Trap is offered and GBA sets HP = 0 BEFORE ACK in the same tick.
    box.memory[hp_addr] = bytes([6])
    await client.game_watcher(ctx)
    ctx.items_received.append(NetworkItem(bomb_id, 3, 2))
    client.on_package(ctx, "ReceivedItems", {"index": 2, "items": [ctx.items_received[2]]})

    async def deliver_then_bomb_kill(c, *args, **kwargs):
        await orig_deliver(c, *args, **kwargs)
        box.memory[hp_addr] = bytes([0])

    with patch.object(client, "_deliver_items", side_effect=deliver_then_bomb_kill):
        await client.game_watcher(ctx)
    assert not _sent_damage_packets(ctx)
