"""Tests for KnockbackLink (Issue #1191) protocol helpers and client watcher behavior."""
from __future__ import annotations

from contextlib import ExitStack
import struct
from unittest.mock import AsyncMock, patch

import pytest

from ..client_commands import build_kirbyam_command_processor
from ..client_links import (
    KIRBY_ABILITY_OFFSET,
    KIRBY_ANIMATION_INDEX_OFFSET,
    KIRBY_FLAGS_FACING_LEFT,
    KIRBY_FLAGS_OFFSET,
    KIRBY_HP_OFFSET,
    KIRBY_MOVEMENT_OVERRIDE_OFFSET,
    KIRBY_ROOM_ID_OFFSET,
    KIRBY_STRUCT_SNAPSHOT_SIZE,
    KIRBY_XSPEED_OFFSET,
    KIRBY_YSPEED_OFFSET,
    KNOCKBACK_LINK_LIFETIME_SECONDS,
    KNOCKBACK_LINK_MAX_VX,
    KNOCKBACK_LINK_MAX_VY,
    KNOCKBACK_LINK_MIN_VY,
    KNOCKBACK_LINK_RECEIVE_COOLDOWN_SECONDS,
    KNOCKBACK_LINK_SEND_COOLDOWN_SECONDS,
    KNOCKBACK_LINK_SEND_STRENGTH,
    KNOCKBACK_LINK_TAG,
    KirbyPhysicsSnapshot,
    build_outgoing_knockback_link_packet,
    can_apply_knockback_link,
    map_knockback_to_kirby_override,
    parse_incoming_knockback_link_packet,
)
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
        ability=5,
        unk_110=0,
        current_room=101,
        interlude_task=0,
        pause_flags=0,
        main_flags=0,
    )
    defaults.update(overrides)
    return KirbyPhysicsSnapshot(**defaults)


def _sent_knockback_packets(ctx) -> list[dict]:
    return [
        packet
        for call in ctx.send_msgs.await_args_list
        for packet in call.args[0]
        if packet.get("cmd") == "Bounce" and KNOCKBACK_LINK_TAG in packet.get("tags", ())
    ]


def _seed_kirby_knockback_memory(
    client,
    box: Mailbox,
    *,
    hp: int = 6,
    ability: int = 5,
    anim: int = 0,
    xspeed: int = 0,
    yspeed: int = 0,
    facing_left: bool = False,
    override_x: int = 0,
    override_y: int = 0,
    room: int = 101,
) -> tuple[int, int]:
    profile = client._active_rom_profile(None)
    kirbys_addr = profile.ewram_addr("kirbys")
    buf = bytearray(KIRBY_STRUCT_SNAPSHOT_SIZE)
    struct.pack_into("<I", buf, KIRBY_FLAGS_OFFSET, KIRBY_FLAGS_FACING_LEFT if facing_left else 0)
    struct.pack_into("<hh", buf, KIRBY_XSPEED_OFFSET, xspeed, yspeed)
    struct.pack_into("<H", buf, KIRBY_ROOM_ID_OFFSET, room)
    struct.pack_into("<hh", buf, KIRBY_MOVEMENT_OVERRIDE_OFFSET, override_x, override_y)
    struct.pack_into("<H", buf, KIRBY_ANIMATION_INDEX_OFFSET, anim)
    buf[KIRBY_HP_OFFSET] = hp & 0xFF
    buf[KIRBY_ABILITY_OFFSET] = ability & 0xFF
    box.memory[kirbys_addr] = bytes(buf)
    box.memory[kirbys_addr + KIRBY_HP_OFFSET] = bytes([hp & 0xFF])
    box.memory[kirbys_addr + KIRBY_MOVEMENT_OVERRIDE_OFFSET] = struct.pack("<hh", override_x, override_y)
    box.memory[profile.ewram_addr("current_room")] = room.to_bytes(2, "little")
    box.memory[profile.ewram_addr("in_game_interlude_task")] = (0).to_bytes(4, "little")
    box.memory[profile.iwram_addr("pause_flags")] = b"\x00"
    box.memory[profile.iwram_addr("main_flags")] = (0).to_bytes(4, "little")
    box.memory[client._native_addr("ai_kirby_state_native")] = (300).to_bytes(4, "little")
    return kirbys_addr, kirbys_addr + KIRBY_MOVEMENT_OVERRIDE_OFFSET


def _patch_knockback_io(box: Mailbox, kirbys_addr: int, override_addr: int):
    orig_read = box.read
    orig_guarded_write = box.guarded_write

    async def read(bridge, requests):
        raw = await orig_read(bridge, requests)
        out = []
        for (addr, size, _domain), chunk in zip(requests, raw):
            if addr == kirbys_addr and size == KIRBY_STRUCT_SNAPSHOT_SIZE:
                buf = bytearray(box.memory[kirbys_addr])
                ov = box.memory.get(override_addr)
                if ov and len(ov) == 4:
                    buf[KIRBY_MOVEMENT_OVERRIDE_OFFSET:KIRBY_MOVEMENT_OVERRIDE_OFFSET + 4] = ov
                out.append(bytes(buf[:size]))
            else:
                out.append(chunk)
        return out

    async def guarded_write(bridge, writes, guards):
        ok = await orig_guarded_write(bridge, writes, guards)
        if not ok:
            return False
        for w_addr, w_val, _domain in writes:
            if w_addr == override_addr and len(w_val) == 4:
                buf = bytearray(box.memory[kirbys_addr])
                buf[KIRBY_MOVEMENT_OVERRIDE_OFFSET:KIRBY_MOVEMENT_OVERRIDE_OFFSET + 4] = w_val
                box.memory[kirbys_addr] = bytes(buf)
        return True

    return read, guarded_write


def test_parse_map_and_safety_helpers():
    seen: dict[tuple[str, str, float], float] = {}
    # Self UUID filtered
    assert (
        parse_incoming_knockback_link_packet(
            {
                "tags": [KNOCKBACK_LINK_TAG],
                "data": {"time": 5.0, "uuid": "me", "source": "Ally", "value": {"x": 10, "y": -5}},
            },
            local_uuid="me",
            local_player_name="Kirby",
            seen_identities=seen,
            now=100.0,
        )
        is None
    )
    # 3D z fallback when x == 0 and y == 0
    parsed = parse_incoming_knockback_link_packet(
        {
            "tags": [KNOCKBACK_LINK_TAG],
            "data": {"time": 5.0, "uuid": "other", "source": "Ally", "value": {"x": 0, "y": 0, "z": 25.0}},
        },
        local_uuid="me",
        local_player_name="Kirby",
        seen_identities=seen,
        now=100.0,
    )
    assert parsed == (25.0, 0.0, "Ally", None)
    # Dedupe within 30s
    assert (
        parse_incoming_knockback_link_packet(
            {
                "tags": [KNOCKBACK_LINK_TAG],
                "data": {"time": 5.0, "uuid": "other", "source": "Ally", "value": {"x": 25.0, "y": 0.0}},
            },
            local_uuid="me",
            local_player_name="Kirby",
            seen_identities=seen,
            now=110.0,
        )
        is None
    )
    # Seen cache expires after 30s
    assert (
        parse_incoming_knockback_link_packet(
            {
                "tags": [KNOCKBACK_LINK_TAG],
                "data": {"time": 5.0, "uuid": "other", "source": "Ally", "value": {"x": 25.0, "y": 0.0}},
            },
            local_uuid="me",
            local_player_name="Kirby",
            seen_identities=seen,
            now=131.0,
        )
        is not None
    )

    # Clamping bounds
    vx, vy = map_knockback_to_kirby_override(9999.0, -9999.0, facing_left=False)
    assert -KNOCKBACK_LINK_MAX_VX <= vx <= KNOCKBACK_LINK_MAX_VX
    assert KNOCKBACK_LINK_MIN_VY <= vy <= KNOCKBACK_LINK_MAX_VY
    assert (vx, vy) != (0, 0)

    # Zero vector uses facing fallback
    vx_r, _ = map_knockback_to_kirby_override(0.0, 0.0, facing_left=True)
    vx_l, _ = map_knockback_to_kirby_override(0.0, 0.0, facing_left=False)
    assert vx_r > 0 and vx_l < 0

    # Safety gating
    assert can_apply_knockback_link(_snapshot()) is True
    assert can_apply_knockback_link(_snapshot(movement_override_x=10)) is False
    assert can_apply_knockback_link(_snapshot(animation_index=123)) is False
    assert can_apply_knockback_link(_snapshot(hp=0)) is False

    out = build_outgoing_knockback_link_packet(
        xspeed=300,
        yspeed=-400,
        facing_left=False,
        source="Kirby",
        local_uuid="u1",
        event_time=99.0,
    )
    val = out["data"]["value"]
    assert round((val["x"] ** 2 + val["y"] ** 2) ** 0.5, 1) == KNOCKBACK_LINK_SEND_STRENGTH


@pytest.fixture
def knockback_session(mock_bizhawk_context):
    ctx = mock_bizhawk_context
    ctx.game = "Kirby & The Amazing Mirror"
    ctx.server_seed_name = "knockback-link-seed"
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx.tags = {"AP"}
    ctx.player_names = {1: "Kirby", 2: "Ally"}
    ctx.slot_data.update(SEED_PROTOCOL_VERSIONS, knockback_link=True, minimum_health=6, maximum_health=6)
    ctx.items_received = []
    client = make_client(ctx)
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": []})
    client._sync_interactive_link_session(ctx)
    client._watcher_server_ready = True
    client._ram_state_loaded = True
    box = Mailbox(client)
    kirbys_addr, override_addr = _seed_kirby_knockback_memory(client, box)
    read_fn, write_fn = _patch_knockback_io(box, kirbys_addr, override_addr)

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
        yield client, ctx, box, kirbys_addr, override_addr, display


@pytest.mark.asyncio
async def test_incoming_knockback_applies_override_preserves_hp_and_respects_expiry(knockback_session, monkeypatch):
    client, ctx, box, kirbys_addr, override_addr, display = knockback_session
    clock = [100.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    await client.game_watcher(ctx)
    assert KNOCKBACK_LINK_TAG in ctx.tags

    client.on_package(
        ctx,
        "Bounced",
        {
            "tags": [KNOCKBACK_LINK_TAG],
            "data": {"time": 1.0, "uuid": "ally-1", "source": "Ally", "value": {"x": 40.0, "y": -20.0}},
        },
    )
    await client.game_watcher(ctx)
    ov_x, ov_y = struct.unpack("<hh", box.memory[override_addr])
    assert ov_x > 0 and ov_y < 0
    assert box.memory[kirbys_addr][KIRBY_HP_OFFSET] == 6
    assert box.memory[kirbys_addr][KIRBY_ABILITY_OFFSET] == 5
    assert any("Knockback Link from Ally" in call.args[1] for call in display.await_args_list)
    assert not _sent_knockback_packets(ctx)

    # Non-zero override and receive cooldown defer a second impulse until cleared + elapsed
    box.memory[override_addr] = struct.pack("<hh", 0, 0)
    clock[0] += 0.5
    client.on_package(
        ctx,
        "Bounced",
        {
            "tags": [KNOCKBACK_LINK_TAG],
            "data": {"time": 2.0, "uuid": "ally-1", "source": "Ally", "value": {"x": -40.0, "y": 0.0}},
        },
    )
    await client.game_watcher(ctx)
    assert box.memory[override_addr] == struct.pack("<hh", 0, 0)

    # Expire after lifetime (> 3.0s)
    clock[0] += KNOCKBACK_LINK_LIFETIME_SECONDS + 0.5
    await client.game_watcher(ctx)
    assert box.memory[override_addr] == struct.pack("<hh", 0, 0)
    assert client._session.knockback_link_pending is None

    # Fresh packet after receive cooldown applies cleanly
    assert KNOCKBACK_LINK_RECEIVE_COOLDOWN_SECONDS > 0
    client.on_package(
        ctx,
        "Bounced",
        {
            "tags": [KNOCKBACK_LINK_TAG],
            "data": {"time": 3.0, "uuid": "ally-1", "source": "Ally", "value": {"x": -40.0, "y": 0.0}},
        },
    )
    await client.game_watcher(ctx)
    ov_x2, _ = struct.unpack("<hh", box.memory[override_addr])
    assert ov_x2 < 0


@pytest.mark.asyncio
async def test_outgoing_knockback_hurt_rising_edge_and_command(knockback_session, monkeypatch):
    client, ctx, box, kirbys_addr, _override_addr, _display = knockback_session
    clock = [50.0]
    monkeypatch.setattr("worlds.kirbyam.client._link_monotonic", lambda: clock[0])

    await client.game_watcher(ctx)
    assert not _sent_knockback_packets(ctx)

    # Enter hurt animation (123) -> sends once
    _seed_kirby_knockback_memory(client, box, anim=123, xspeed=-256, yspeed=-128)
    await client.game_watcher(ctx)
    assert len(_sent_knockback_packets(ctx)) == 1

    # Staying in hurt animation does not re-send
    clock[0] += KNOCKBACK_LINK_SEND_COOLDOWN_SECONDS + 0.5
    await client.game_watcher(ctx)
    assert len(_sent_knockback_packets(ctx)) == 1

    # Exit hurt animation then re-enter -> sends again after cooldown
    _seed_kirby_knockback_memory(client, box, anim=0)
    await client.game_watcher(ctx)
    clock[0] += KNOCKBACK_LINK_SEND_COOLDOWN_SECONDS + 0.5
    _seed_kirby_knockback_memory(client, box, anim=39, xspeed=200, yspeed=0)
    await client.game_watcher(ctx)
    assert len(_sent_knockback_packets(ctx)) == 2

    class _BaseCmd:
        def __init__(self, c):
            self.ctx = c
            self.messages = []

        def output(self, msg: str):
            self.messages.append(msg)

    ProcCls = build_kirbyam_command_processor(_BaseCmd)
    proc = ProcCls(ctx)
    assert proc._cmd_knockbacklink("off") is True
    await client._sync_interactive_link_settings(ctx)
    assert KNOCKBACK_LINK_TAG not in ctx.tags
