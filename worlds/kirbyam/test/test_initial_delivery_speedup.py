"""Tests for initial starting-item fast-advance and bounded burst delivery (Issue #1194)."""
from __future__ import annotations

import asyncio
import base64
import sqlite3
from contextlib import ExitStack
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from NetUtils import NetworkItem

from .. import client as client_module
from ..client import (
    KirbyAmClient,
    _DELIVERY_BURST_MAX_ITEMS,
    _DELIVERY_BURST_MAX_STALL_FRAMES,
    _MANAGED_NATIVE_MAP_BITMASK,
    _RAINBOW_ROUTE_AREA_KEY_ITEM_ID,
)
from ..copy_room_protocol import COPY_ROOM_CONTEXT_ADDRESS, COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET
from ..data import data
from ..enemy_ability_data import ABILITY_NAME_TO_ID
from ..receipts import CANDY_ITEM_ID, ReceiptJournal, receipt_key
from ..runtime_session import PollExpired, RuntimePoll, active_poll
from ..tracker import SEED_PROTOCOL_VERSIONS
from .conftest import admit_test_slot


def _all_map_item_ids() -> list[int]:
    return [
        item.item_id
        for item in sorted(data.items.values(), key=lambda entry: entry.item_id)
        if "Maps" in item.tags and item.item_id is not None
    ]


def _req_addr(addr: int | None) -> int:
    assert addr is not None
    return addr


class SimMailbox:
    """Stateful memory + ROM-consume simulator for fast-advance and burst tests."""

    def __init__(self, client: KirbyAmClient, *, auto_consume: bool = True, consume_delay_frames: int = 1) -> None:
        self.client = client
        self.auto_consume = auto_consume
        self.consume_delay_frames = consume_delay_frames
        self.pending_since_frame: int | None = None
        self.read_calls = 0
        self.write_calls = 0
        self.flag_one_writes = 0
        self.offers: list[int] = []
        self.applied: list[int] = []
        self.memory: dict[int, bytes] = {
            _req_addr(client._transport_addr("incoming_item_flag")): bytes(4),
            _req_addr(client._transport_addr("debug_item_counter")): bytes(4),
            _req_addr(client._transport_addr("delivered_item_index")): bytes(4),
            _req_addr(client._transport_addr("frame_counter")): (1).to_bytes(4, "little"),
            _req_addr(client._transport_addr("hook_heartbeat")): (1).to_bytes(4, "little"),
            _req_addr(client._transport_addr("mailbox_init_cookie")): (0x4B41504D).to_bytes(4, "little"),
            _req_addr(client._transport_addr("delivered_vitality_item_bits")): bytes(4),
            _req_addr(client._transport_addr("area_key_bitfield_runtime")): bytes(4),
            _req_addr(client._transport_addr("ability_unlock_mask_runtime")): bytes(4),
            _req_addr(client._transport_addr("hub_connection_item_mask")): bytes(4),
            _req_addr(client._native_addr("big_chest_bitfield_native")): bytes(4),
            _req_addr(client._native_addr("ai_kirby_state_native")): (300).to_bytes(4, "little"),
            _req_addr(client._native_addr("demo_playback_flags_native")): bytes(4),
            _req_addr(client._native_addr("kirby_vitality_counter_native")): bytes(2),
            _req_addr(client._native_addr("kirby_hp_native")): bytes([6]),
            _req_addr(client._native_addr("kirby_max_hp_native")): bytes([6]),
            COPY_ROOM_MARKER_OFFSET: COPY_ROOM_MARKER,
            COPY_ROOM_CONTEXT_ADDRESS: b"".join(
                word.to_bytes(4, "little") for word in (1, 1, 0, 0, 0, 0x03001000, 0, 0x43504332, 0)
            ),
            data.rom_addresses["gArchipelagoInfo"]: b"\x01" + bytes(15),
        }
        hp = client._native_addr("kirby_hp_native")
        assert hp is not None
        kirby = hp - 0x100
        self.memory.update({
            kirby + 0x60: (101).to_bytes(2, "little"),
            kirby + 0xCC: (0x03001000).to_bytes(4, "little"),
            kirby + 0x0C: bytes(4),
        })

    def u32(self, name: str, *, native: bool = False) -> int:
        addr = self.client._native_addr(name) if native else self.client._transport_addr(name)
        assert addr is not None
        return int.from_bytes(self.memory.get(addr, bytes(4))[:4], "little")

    def set_u32(self, name: str, value: int, *, native: bool = False) -> None:
        addr = self.client._native_addr(name) if native else self.client._transport_addr(name)
        assert addr is not None
        self.memory[addr] = int(value & 0xFFFFFFFF).to_bytes(4, "little")

    def advance_frame(self, delta: int = 1) -> None:
        frame = (self.u32("frame_counter") + delta) & 0xFFFFFFFF
        self.set_u32("frame_counter", frame)
        self.set_u32("hook_heartbeat", (self.u32("hook_heartbeat") + delta) & 0xFFFFFFFF)
        if self.auto_consume and self.u32("incoming_item_flag") == 1:
            if self.pending_since_frame is None:
                self.pending_since_frame = frame
            if ((frame - self.pending_since_frame) & 0xFFFFFFFF) >= self.consume_delay_frames:
                self.consume()

    def consume(self) -> None:
        assert self.u32("incoming_item_flag") == 1
        item_id = self.u32("incoming_item_id")
        self.applied.append(item_id)
        if 3860041 <= item_id <= 3860048 or 3860401 <= item_id <= 3860415:
            ownership = 0x02028C64
            current = int.from_bytes(self.memory.get(ownership, bytes(4)), "little")
            bit = (item_id - 3860041) if item_id <= 3860048 else (item_id - 3860400 + 7)
            self.memory[ownership] = (0xA8000000 | current | (1 << bit)).to_bytes(4, "little")
        self.set_u32("incoming_item_flag", 0)
        self.set_u32("debug_item_counter", (self.u32("debug_item_counter") + 1) & 0xFFFFFFFF)
        self.pending_since_frame = None

    async def read(self, _ctx: Any, requests: list[tuple[int, int, str]]) -> list[bytes]:
        self.read_calls += 1
        self.advance_frame(1)
        return [self.memory.get(addr, bytes(size))[:size] for addr, size, _domain in requests]

    async def write(self, _ctx: Any, requests: list[tuple[int, bytes, str]]) -> None:
        self.write_calls += 1
        flag_addr = _req_addr(self.client._transport_addr("incoming_item_flag"))
        id_addr = _req_addr(self.client._transport_addr("incoming_item_id"))
        for addr, value, _domain in requests:
            self.memory[addr] = value
            if addr == flag_addr and int.from_bytes(value, "little") == 1:
                self.flag_one_writes += 1
                self.offers.append(int.from_bytes(self.memory[id_addr], "little"))
                self.pending_since_frame = self.u32("frame_counter")

    async def guarded_write(
        self, ctx: Any, requests: list[tuple[int, bytes, str]], guards: list[tuple[int, bytes, str]],
    ) -> bool:
        if any(self.memory.get(addr, bytes(len(expected)))[:len(expected)] != expected for addr, expected, _ in guards):
            return False
        await self.write(ctx, requests)
        return True


def _setup_client(ctx: Any, tmp_path: Any) -> tuple[KirbyAmClient, SimMailbox]:
    ctx.server_seed_name = "speedup-test-seed"
    auth_bytes = b"\x01" + bytes(15)
    ctx.auth = base64.b64encode(auth_bytes).decode()
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx.slot_data.update(
        SEED_PROTOCOL_VERSIONS,
        start_with_all_maps=True,
        area_keys=True,
        starting_area_key_bitfield=1 << 1,
        ability_gating=True,
        ability_gateable_abilities=["Beam", "Bomb", "Burning", "Cupid", "Cutter", "Fire", "Ice", "Sword"],
        enemy_copy_ability_policy={"mode": 0},
        minimum_health=6,
        maximum_health=10,
        death_link=False,
    )
    admit_test_slot(ctx)  # type: ignore[no-untyped-call]
    ctx.watcher_event = asyncio.Event()
    client = KirbyAmClient()
    client.initialize_client()
    setattr(client, "_health_rom_auth", auth_bytes)
    client._notification_settings_loaded = True
    client._watcher_server_ready = True
    client._ram_state_loaded = True
    client.on_package(ctx, "ReceivedItems", {"index": 0})
    box = SimMailbox(client)
    return client, box


def test_receipt_journal_silent_batch_preserves_pending_and_marks_notified(tmp_path: Any) -> None:
    path = str(tmp_path / "receipts.sqlite3")
    journal = ReceiptJournal(path, "scope")
    try:
        # Pending transient reservation must never be overwritten by silent batch.
        assert journal.reserve("pending_transient")
        journal.acknowledge_silent_batch([])
        journal.acknowledge_silent_batch(["pending_transient", "r1", "r2"])
        assert journal.pending() == ["pending_transient"]
        assert journal.acknowledged("r1")
        assert journal.acknowledged("r2")
        assert not journal.claim_notice("r1")
        assert not journal.claim_notice("r2")

        # Existing acked row with un-claimed notice gets marked notified cleanly.
        assert journal.acknowledge("acked_only") is True
        journal.acknowledge_silent_batch(["acked_only"])
        assert not journal.claim_notice("acked_only")
    finally:
        journal.close()


@pytest.mark.asyncio
async def test_fast_advance_skips_reconciled_precollects_without_mailbox_writes(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)

    abilities = [
        data.item_key_to_id[key]
        for key in ("ABILITY_UNLOCK_BEAM", "ABILITY_UNLOCK_FIRE", "ABILITY_UNLOCK_ICE", "ABILITY_UNLOCK_SWORD")
    ]
    vitality_id = data.item_key_to_id["VITALITY_COUNTER_1"]
    precollects = [
        *(_all_map_item_ids()),
        _RAINBOW_ROUTE_AREA_KEY_ITEM_ID,
        *abilities,
        vitality_id,
    ]
    normal_shard = data.item_key_to_id["SHARD_1"]
    ctx.items_received = [
        *[NetworkItem(item_id, -2, 0) for item_id in precollects],
        NetworkItem(normal_shard, 3960566, 1),
    ]

    # Mark reconciled state in RAM (simulating prior per-tick reconcilers).
    box.set_u32("big_chest_bitfield_native", _MANAGED_NATIVE_MAP_BITMASK, native=True)
    box.set_u32("area_key_bitfield_runtime", 1 << 1)
    ability_mask = (
        (1 << ABILITY_NAME_TO_ID["Beam"])
        | (1 << ABILITY_NAME_TO_ID["Fire"])
        | (1 << ABILITY_NAME_TO_ID["Ice"])
        | (1 << ABILITY_NAME_TO_ID["Sword"])
    )
    box.set_u32("ability_unlock_mask_runtime", ability_mask)
    box.set_u32("delivered_vitality_item_bits", (1 << 31) | 1)

    display = AsyncMock()
    with (
        patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
        patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
        patch("worlds.kirbyam.client.bizhawk.display_message", display),
    ):
        await client._deliver_items(ctx)

        # All 15 reconciled precollects were skipped with 0 mailbox offers; SHARD_1 was offered immediately.
        assert client._delivered_item_index == len(precollects)
        assert client._delivery_counter_offset == len(precollects)
        assert box.offers == [normal_shard]
        assert box.u32("delivered_item_index") == len(precollects)
        journal = client._receipt_journal
        assert journal is not None
        for i in range(len(precollects)):
            key = receipt_key(ctx.items_received, i)
            assert journal.acknowledged(key)
            assert not journal.claim_notice(key)
        display.assert_not_awaited()

        # Next frame: SHARD_1 ACKs cleanly with debug_item_counter == 1 and emits its normal notice.
        await client._deliver_items(ctx)
        assert client._delivered_item_index == len(ctx.items_received)
        assert box.applied == [normal_shard]
        assert box.u32("debug_item_counter") == 1
        assert client._delivery_counter_offset == len(precollects)
        display.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "maps_option_off",
        "maps_ram_missing",
        "rainbow_key_ram_missing",
        "ability_ram_missing",
        "vitality_ram_missing",
        "non_precollect_map",
    ],
)
async def test_fast_advance_fails_closed_when_ram_or_policy_unverified(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any, scenario: str,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    map_id = data.item_key_to_id["MAP_RAINBOW_ROUTE"]
    ability_id = data.item_key_to_id["ABILITY_UNLOCK_BEAM"]
    vitality_id = data.item_key_to_id["VITALITY_COUNTER_1"]

    if scenario == "maps_option_off":
        ctx.slot_data["start_with_all_maps"] = False
        box.set_u32("big_chest_bitfield_native", _MANAGED_NATIVE_MAP_BITMASK, native=True)
        item = NetworkItem(map_id, -2, 0)
    elif scenario == "maps_ram_missing":
        box.set_u32("big_chest_bitfield_native", 0, native=True)
        item = NetworkItem(map_id, -2, 0)
    elif scenario == "rainbow_key_ram_missing":
        box.set_u32("area_key_bitfield_runtime", 0)
        item = NetworkItem(_RAINBOW_ROUTE_AREA_KEY_ITEM_ID, -2, 0)
    elif scenario == "ability_ram_missing":
        box.set_u32("ability_unlock_mask_runtime", 0)
        item = NetworkItem(ability_id, -2, 0)
    elif scenario == "vitality_ram_missing":
        item = NetworkItem(vitality_id, -2, 0)
    else:
        box.set_u32("big_chest_bitfield_native", _MANAGED_NATIVE_MAP_BITMASK, native=True)
        item = NetworkItem(map_id, 3960566, 1)

    ctx.items_received = [item]
    with (
        patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
        patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
        patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
    ):
        await client._deliver_items(ctx)

    assert client._delivered_item_index == 0
    assert client._delivery_pending is True
    assert box.offers == [item.item]


@pytest.mark.asyncio
async def test_fast_advance_never_skips_durable_or_transient_precollects(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    non_reconciled_precollects = [
        data.item_key_to_id["SHARD_1"],
        data.item_key_to_id["AREA_KEY_2"],
        data.item_key_to_id["HUB_CONNECTION_RAINBOW_ROUTE_EAST"],
        data.item_key_to_id["SOUND_PLAYER"],
        data.item_key_to_id["LEVER_WALL_MOONLIGHT_MANSION_2_11"],
        data.item_key_to_id["SPRAY_PAINT_01"],
        data.item_key_to_id["MUSIC_SHEET_01"],
        data.item_key_to_id["SMALL_FOOD"],
    ]
    ctx.items_received = [NetworkItem(item_id, -2, 0) for item_id in non_reconciled_precollects]

    display = AsyncMock()
    with (
        patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
        patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
        patch("worlds.kirbyam.client.bizhawk.display_message", display),
    ):
        for _ in range(len(non_reconciled_precollects) + 1):
            await client._deliver_items(ctx)

    assert box.offers == non_reconciled_precollects
    assert box.applied == non_reconciled_precollects
    assert client._delivered_item_index == len(non_reconciled_precollects)
    # Precollected items delivered through mailbox also stay silent on HUD while claiming journal notice.
    display.assert_not_awaited()
    journal = client._receipt_journal
    assert journal is not None
    for i in range(len(non_reconciled_precollects)):
        key = receipt_key(ctx.items_received, i)
        assert journal.acknowledged(key)
        assert not journal.claim_notice(key)


@pytest.mark.asyncio
async def test_game_watcher_drains_mixed_starting_backlog_and_signals_re_wake_at_cap(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)

    reconciled = [
        *_all_map_item_ids(),
        _RAINBOW_ROUTE_AREA_KEY_ITEM_ID,
        data.item_key_to_id["ABILITY_UNLOCK_BEAM"],
        data.item_key_to_id["ABILITY_UNLOCK_FIRE"],
        data.item_key_to_id["VITALITY_COUNTER_1"],
    ]
    mailbox_backlog = [
        data.item_key_to_id[f"SHARD_{i}"] for i in range(1, 9)
    ] + [
        data.item_key_to_id[f"SPRAY_PAINT_{i:02d}"] for i in range(1, 14)
    ]  # 21 non-reconciled items (> _DELIVERY_BURST_MAX_ITEMS)
    ctx.items_received = [
        *[NetworkItem(item_id, -2, 0) for item_id in reconciled],
        *[NetworkItem(item_id, 3960566 + i, 1) for i, item_id in enumerate(mailbox_backlog)],
    ]

    box.set_u32("big_chest_bitfield_native", _MANAGED_NATIVE_MAP_BITMASK, native=True)
    box.set_u32("area_key_bitfield_runtime", 1 << 1)
    box.set_u32(
        "ability_unlock_mask_runtime",
        (1 << ABILITY_NAME_TO_ID["Beam"]) | (1 << ABILITY_NAME_TO_ID["Fire"]),
    )
    box.set_u32("delivered_vitality_item_bits", (1 << 31) | 1)

    display = AsyncMock()
    unrelated_polls = (
        "_poll_saved_chest_locations", "_poll_boss_defeat_locations", "_poll_major_chest_locations",
        "_poll_minor_chest_locations", "_poll_vitality_chest_locations", "_poll_sound_player_chest_locations",
        "_poll_hub_switch_locations", "_reconcile_lever_activations", "_poll_lever_locations",
        "_poll_area_visit_locations", "_poll_room_sanity_locations", "_poll_room_entry_logging",
        "_poll_transition_attempt_events", "_probe_boss_defeat_candidates",
        "_probe_unsafe_delivery_candidates", "_poll_enemy_ability_reroll_events",
        "_maybe_report_goal", "_pump_receipt_sounds", "_pump_receipt_visuals",
    )
    with ExitStack() as stack:
        for name in unrelated_polls:
            stack.enter_context(patch.object(client, name, new_callable=AsyncMock))
        stack.enter_context(patch.object(client, "_health_protocol_ready", AsyncMock(return_value=True)))
        stack.enter_context(patch("worlds.kirbyam.client.sync_copy_room_ownership", new_callable=AsyncMock))
        stack.enter_context(patch("worlds.kirbyam.client.sync_phone_ownership", new_callable=AsyncMock))
        stack.enter_context(patch("worlds.kirbyam.client.poll_goal_games", AsyncMock(return_value=None)))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.display_message", display))

        # First watcher tick: fast-advances all 13 reconciled precollects, drains up to cap, and sets watcher_event.
        await client.game_watcher(ctx)
        assert ctx.watcher_event.is_set()
        assert len(box.offers) <= _DELIVERY_BURST_MAX_ITEMS + 1
        assert client._delivered_item_index >= len(reconciled) + 1
        assert client._delivery_counter_offset == len(reconciled)

        # Drain remaining backlog in bounded watcher ticks (re-waking whenever cap stops early).
        ticks = 1
        max_ticks = 8
        while client._delivered_item_index < len(ctx.items_received) and ticks < max_ticks:
            ctx.watcher_event.clear()
            await client.game_watcher(ctx)
            ticks += 1
            remaining = (
                client._delivered_item_index + (1 if client._delivery_pending else 0)
            ) < len(ctx.items_received)
            if remaining:
                assert ctx.watcher_event.is_set()

    assert ticks <= max_ticks
    assert box.offers == mailbox_backlog
    assert box.applied == mailbox_backlog
    assert client._delivered_item_index == len(ctx.items_received)
    assert not ctx.watcher_event.is_set()
    assert display.await_count == len(mailbox_backlog)


@pytest.mark.asyncio
async def test_burst_exits_promptly_on_deferred_item_without_spinning(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.auto_consume = False
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    hub_teleport = data.item_key_to_id["TRAP_HUB_TELEPORT"]
    ctx.items_received = [
        NetworkItem(hub_teleport, 3960566, 1),
        NetworkItem(data.item_key_to_id["SHARD_1"], 3960567, 1),
    ]
    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)
    try:
        with (
            patch.object(client, "_runtime_gameplay_state", AsyncMock(return_value=(True, "gameplay_active", 300))),
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    assert box.offers == [hub_teleport]
    assert client._delivery_pending is True
    assert not ctx.watcher_event.is_set()
    assert box.read_calls <= _DELIVERY_BURST_MAX_STALL_FRAMES + 4


@pytest.mark.asyncio
@pytest.mark.parametrize("interruption", ["gameplay_closed", "deathlink", "candy_preflight"])
async def test_burst_stops_safely_on_gameplay_gate_deathlink_or_preflight_deferral(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any, interruption: str,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    if interruption == "candy_preflight":
        hp = client._native_addr("kirby_hp_native")
        assert hp is not None
        box.memory[hp - 0x100 + 0x60] = (801).to_bytes(2, "little")  # Candy excluded in Central Circle
        ctx.items_received = [
            NetworkItem(CANDY_ITEM_ID, 3960566, 1),
        ]
    else:
        ctx.items_received = [
            NetworkItem(data.item_key_to_id[f"SHARD_{i}"], 3960565 + i, 1) for i in range(1, 5)
        ]

    gate_calls = 0

    async def runtime_state(_ctx: Any) -> tuple[bool, str, int]:
        nonlocal gate_calls
        gate_calls += 1
        if interruption == "deathlink" and gate_calls >= 1:
            client._death_link_enabled = True
            client._incoming_death_link_pending = True
            return True, "gameplay_active", 300
        if interruption == "gameplay_closed" and gate_calls >= 1:
            return False, "non_gameplay_cutscene", 200
        return True, "gameplay_active", 300

    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)
    try:
        with (
            patch.object(client, "_runtime_gameplay_state", side_effect=runtime_state),
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    if interruption == "candy_preflight":
        assert box.offers == []
        assert client._delivered_item_index == 0
        assert not ctx.watcher_event.is_set()
    else:
        # Step 1 offered SHARD_1 before the gate closed or DeathLink arrived during
        # _runtime_gameplay_state; the burst ACKed SHARD_1 with allow_new_writes=False
        # and stopped immediately without offering SHARD_2 or scheduling a re-wake.
        assert box.offers == [data.item_key_to_id["SHARD_1"]]
        assert box.applied == [data.item_key_to_id["SHARD_1"]]
        assert client._delivered_item_index == 1
        assert client._delivery_pending is False
        assert not ctx.watcher_event.is_set()


@pytest.mark.asyncio
async def test_burst_defers_unready_candy_and_delivers_subsequent_items(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    hp = client._native_addr("kirby_hp_native")
    assert hp is not None
    room_addr = hp - 0x100 + 0x60
    box.memory[room_addr] = (801).to_bytes(2, "little")
    shard1 = data.item_key_to_id["SHARD_1"]
    shard2 = data.item_key_to_id["SHARD_2"]
    ctx.items_received = [
        NetworkItem(CANDY_ITEM_ID, 3960566, 1),
        NetworkItem(shard1, 3960567, 1),
        NetworkItem(shard2, 3960568, 1),
    ]

    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)
    try:
        with (
            patch.object(client, "_runtime_gameplay_state", AsyncMock(return_value=(True, "gameplay_active", 300))),
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            await client._deliver_items(ctx, burst=True)
            await client._deliver_items(ctx, burst=True)
            assert box.applied == [shard1, shard2]
            assert client._delivered_item_index == 3
            assert not client._receipt_journal.acknowledged(receipt_key(ctx.items_received, 0))

            box.memory[room_addr] = (101).to_bytes(2, "little")
            await client._deliver_items(ctx, burst=True)
            await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    assert box.applied == [shard1, shard2, CANDY_ITEM_ID]
    assert client._delivered_item_index == 3
    assert client._receipt_journal.acknowledged(receipt_key(ctx.items_received, 0))


@pytest.mark.asyncio
async def test_burst_aborts_on_subframe_stall_and_cold_reset_recovers_cleanly(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)

    precollects = [*_all_map_item_ids(), _RAINBOW_ROUTE_AREA_KEY_ITEM_ID]
    shard1 = data.item_key_to_id["SHARD_1"]
    food = data.item_key_to_id["SMALL_FOOD"]
    shard2 = data.item_key_to_id["SHARD_2"]
    ctx.items_received = [
        *[NetworkItem(item_id, -2, 0) for item_id in precollects],
        NetworkItem(shard1, 3960566, 1),
        NetworkItem(food, 3960567, 1),
        NetworkItem(shard2, 3960568, 1),
    ]

    box.set_u32("big_chest_bitfield_native", _MANAGED_NATIVE_MAP_BITMASK, native=True)
    box.set_u32("area_key_bitfield_runtime", 1 << 1)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    with (
        patch.object(client, "_runtime_gameplay_state", AsyncMock(return_value=(True, "gameplay_active", 300))),
        patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
        patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
        patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
    ):
        poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
        token = active_poll.set(poll)
        try:
            await client._deliver_items(ctx, burst=True)
            await client._deliver_items(ctx, burst=True)
        finally:
            active_poll.reset(token)

        assert box.applied == [shard1, food, shard2]
        assert client._delivered_item_index == len(ctx.items_received)

        # Simulate cold ROM reset + new client instance: EWRAM cleared, native save lost unsaved shards.
        journal = client._receipt_journal
        assert journal is not None
        journal.close()
        client2, box2 = _setup_client(ctx, tmp_path)
        box2.set_u32("big_chest_bitfield_native", _MANAGED_NATIVE_MAP_BITMASK, native=True)
        box2.set_u32("area_key_bitfield_runtime", 1 << 1)
        poll2 = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
        token2 = active_poll.set(poll2)
        try:
            with (
                patch.object(
                    client2,
                    "_runtime_gameplay_state",
                    AsyncMock(return_value=(True, "gameplay_active", 300)),
                ),
                patch("worlds.kirbyam.client.bizhawk.read", side_effect=box2.read),
                patch("worlds.kirbyam.client.bizhawk.write", side_effect=box2.write),
                patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box2.guarded_write),
                patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock) as replay_display,
            ):
                await client2._deliver_items(ctx, burst=True)
                await client2._deliver_items(ctx, burst=True)
        finally:
            active_poll.reset(token2)

        # Maps & Rainbow Key fast-advanced, SMALL_FOOD skipped (acked transient),
        # and SHARD_1/SHARD_2 replayed silently.
        assert box2.applied == [shard1, shard2]
        assert client2._delivered_item_index == len(ctx.items_received)
        replay_display.assert_not_awaited()


@pytest.mark.asyncio
async def test_cursor_ready_caches_within_single_runtime_poll(mock_bizhawk_context: Any, tmp_path: Any) -> None:
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    ctx.items_received = [NetworkItem(_RAINBOW_ROUTE_AREA_KEY_ITEM_ID, -2, 0)]
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    poll1 = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    cursor_ready: Any = client._start_inventory_cursor_ready
    token = active_poll.set(poll1)
    try:
        with patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read):
            assert await cursor_ready(ctx) is True
            assert box.read_calls == 1
            assert await cursor_ready(ctx) is True
            assert await cursor_ready(ctx) is True
            assert box.read_calls == 1  # Cached for the remainder of poll1
    finally:
        active_poll.reset(token)

    poll2 = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token2 = active_poll.set(poll2)
    try:
        with patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read):
            assert await cursor_ready(ctx) is True
            assert box.read_calls == 2  # Fresh RuntimePoll re-verifies RAM once
    finally:
        active_poll.reset(token2)


def test_burst_subframe_constants_are_sane() -> None:
    assert _DELIVERY_BURST_MAX_ITEMS >= 8
    assert client_module._DELIVERY_BURST_TIME_BUDGET_SECONDS > 0
    assert _DELIVERY_BURST_MAX_STALL_FRAMES >= 2


@pytest.mark.asyncio
async def test_fast_advance_fails_closed_on_receipt_journal_error(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    ctx.items_received = [NetworkItem(_RAINBOW_ROUTE_AREA_KEY_ITEM_ID, -2, 0)]
    box.set_u32("area_key_bitfield_runtime", 1 << 1)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    with (
        patch.object(client, "_prepare_receipts", wraps=client._prepare_receipts),
        patch.object(ReceiptJournal, "acknowledge_silent_batch", side_effect=sqlite3.OperationalError("disk full")),
        patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
        patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
    ):
        await client._deliver_items(ctx)

    assert client._delivered_item_index == 0
    assert client._receipt_error is not None
    assert "reconciled starting items" in client._receipt_error
    assert box.offers == []


@pytest.mark.asyncio
async def test_burst_aborts_on_poll_expired_rom_swap(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)
    ctx.items_received = [
        NetworkItem(data.item_key_to_id[f"SHARD_{i}"], 3960565 + i, 1) for i in range(1, 5)
    ]

    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)

    async def expire_during_state(_ctx: Any) -> tuple[bool, str, int]:
        # Simulate stream replacement / ROM reload between burst steps.
        ctx.bizhawk_ctx.streams = object()
        return True, "gameplay_active", 300

    try:
        with (
            patch.object(client, "_runtime_gameplay_state", side_effect=expire_during_state),
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            # Step 1 offers SHARD_1 cleanly; then the ROM swap expires the poll before step 2.
            with pytest.raises(PollExpired):
                await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    assert box.offers == [data.item_key_to_id["SHARD_1"]]
    assert not ctx.watcher_event.is_set()


@pytest.mark.asyncio
async def test_burst_sleeps_and_bounds_polls_when_stalled_on_elapsed_frame_one(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.auto_consume = False
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    hub_teleport = data.item_key_to_id["TRAP_HUB_TELEPORT"]
    ctx.items_received = [
        NetworkItem(hub_teleport, 3960566, 1),
        NetworkItem(data.item_key_to_id["SHARD_1"], 3960567, 1),
    ]

    read_orig = box.read

    async def frozen_after_offer(read_ctx: Any, requests: list[tuple[int, int, str]]) -> list[bytes]:
        if box.flag_one_writes:
            offer_frame = client._delivery_pending_frame or 1
            box.set_u32("frame_counter", offer_frame + 1)
            box.set_u32("hook_heartbeat", offer_frame + 1)
            return [box.memory.get(addr, bytes(size))[:size] for addr, size, _domain in requests]
        return await read_orig(read_ctx, requests)

    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)
    try:
        with (
            patch.object(client, "_runtime_gameplay_state", AsyncMock(return_value=(True, "gameplay_active", 300))),
            patch("worlds.kirbyam.client.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=frozen_after_offer),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    assert box.offers == [hub_teleport]
    assert sleep_mock.await_count >= 1
    assert box.read_calls <= client_module._DELIVERY_BURST_MAX_SUBFRAME_POLLS + 4


@pytest.mark.asyncio
async def test_burst_rechecks_gameplay_after_bomb_trap_ack_before_offering_next_item(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    box.set_u32("delivered_vitality_item_bits", 1 << 31)
    box.consume_delay_frames = 2

    bomb_trap = data.item_key_to_id["TRAP_BOMB"]
    max_tomato = data.item_key_to_id["MAX_TOMATO"]
    ctx.items_received = [
        NetworkItem(bomb_trap, 3960566, 1),
        NetworkItem(max_tomato, 3960567, 1),
    ]

    orig_consume = box.consume

    def consume_with_bomb_damage() -> None:
        item_id = box.u32("incoming_item_id")
        orig_consume()
        if item_id == bomb_trap:
            box.memory[_req_addr(client._native_addr("kirby_hp_native"))] = bytes([0])

    monkeypatch.setattr(box, "consume", consume_with_bomb_damage)

    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)
    try:
        with (
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    assert box.offers == [bomb_trap]
    assert box.applied == [bomb_trap]
    assert client._delivered_item_index == 1
    assert box.memory[_req_addr(client._native_addr("kirby_hp_native"))] == bytes([0])


@pytest.mark.asyncio
async def test_receipt_error_clears_after_transient_sqlite_recovery(
    mock_bizhawk_context: Any, tmp_path: Any, monkeypatch: Any,
) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    client, box = _setup_client(ctx, tmp_path)
    shard = data.item_key_to_id["SHARD_1"]
    ctx.items_received = [NetworkItem(shard, 3960566, 1)]
    box.set_u32("delivered_vitality_item_bits", 1 << 31)

    with patch.object(ReceiptJournal, "pending", side_effect=sqlite3.OperationalError("database is locked")), \
         patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read):
        await client._deliver_items(ctx)
    assert client._receipt_error is not None
    assert "receipt journal unavailable" in client._receipt_error
    assert box.offers == []

    poll = RuntimePoll(ctx, ctx._kirby_connected_slot, ctx.bizhawk_ctx, ctx.bizhawk_ctx.streams, None)
    token = active_poll.set(poll)
    try:
        with (
            patch("worlds.kirbyam.client.bizhawk.read", side_effect=box.read),
            patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write),
            patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=box.guarded_write),
            patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock),
        ):
            await client._deliver_items(ctx, burst=True)
    finally:
        active_poll.reset(token)

    assert client._receipt_error is None
    assert box.offers == [shard]
