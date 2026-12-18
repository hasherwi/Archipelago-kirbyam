"""Fenced mailbox item-delivery protocol, receipt journal integration, and burst loop."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import runtime_session as runtime
from .amnesia import (
    AMNESIA_ITEM_ID,
    AMNESIA_ITEM_NAME,
    AMNESIA_ROM_MARKER,
    AMNESIA_ROM_MARKER_OFFSET,
)
from .area_keys import combined_hub_door_mask_for_area_id
from .copy_room_protocol import COPY_ROOM_CONTEXT_ADDRESS, decode_copy_room_snapshot
from .random_teleport import (
    RANDOM_TELEPORT_CONNECTION_BITS,
    RANDOM_TELEPORT_EPOCH_ADDR,
    RANDOM_TELEPORT_ITEM_ID,
    RANDOM_TELEPORT_ITEM_NAME,
    RANDOM_TELEPORT_NONCE_ADDR,
    RANDOM_TELEPORT_ROM_MARKER,
    RANDOM_TELEPORT_ROM_MARKER_OFFSET,
    teleport_nonce,
)
from .receipts import (
    CANDY_ITEM_ID,
    SLEEP_ITEM_ID,
    SLEEP_ITEM_NAME,
    SLEEP_ROM_MARKER,
    SLEEP_ROM_MARKER_OFFSET,
    TRANSIENT_ITEM_IDS,
    receipt_key,
)
from .starting_mirror import STARTING_MIRROR_ITEM_ID

MemoryTuple = tuple[int, bytes, str]
ReadTuple = tuple[int, int, str]


@dataclass(frozen=True)
class DeliveryConfig:
    """Timing, burst-budget, and item-classification settings for mailbox delivery."""

    ack_timeout_frames: int = 30
    ack_timeout_seconds: float = 1.0
    ack_retry_backoff_seconds: float = 0.5
    timeout_summary_every: int = 5
    burst_max_items: int = 16
    burst_time_budget_seconds: float = 0.15
    burst_max_stall_frames: int = 2
    burst_max_subframe_polls: int = 2
    burst_subframe_sleep_seconds: float = 0.017
    deferral_item_ids: frozenset[int] = field(default_factory=frozenset)
    area_key_item_id_to_area_id: Mapping[int, int] = field(default_factory=dict)
    hub_connection_item_id_to_door_index: Mapping[int, int] = field(default_factory=dict)
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep


@dataclass(frozen=True)
class MailboxSnapshot:
    """Typed view of one batched mailbox and frame-counter read."""

    flag: int
    rom_received_count: int | None
    current_frame: int | None
    hook_heartbeat: int | None


@dataclass(frozen=True)
class DeliveryContext:
    """Session and transport identity snapshot captured at start of delivery step."""

    receipt_session: tuple[Any, Any]
    delivery_socket: object
    delivery_streams: object
    flag_addr: int
    counter_addr: int | None
    id_addr: int
    player_addr: int


# --------------------------
# Session handshake and mailbox state snapshot
# --------------------------


def _session_signature(client: Any, ctx: Any) -> tuple[Any, Any]:
    return (client._authenticated_session_key(ctx), getattr(client, "_health_rom_auth", None))


def _offer_still_current(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    delivery_index: int,
    item_obj: Any,
    *,
    check_history_ready: bool = False,
    expected_cursor: int | None = None,
) -> bool:
    if _session_signature(client, ctx) != dctx.receipt_session:
        return False
    if dctx.delivery_socket is not getattr(getattr(ctx, "server", None), "socket", None):
        return False
    if dctx.delivery_streams is not getattr(ctx.bizhawk_ctx, "streams", None):
        return False
    if check_history_ready and not client._received_item_history_ready(ctx):
        return False
    cursor_target = delivery_index if expected_cursor is None else expected_cursor
    if client._delivered_item_index != cursor_target or delivery_index >= len(ctx.items_received):
        return False
    return ctx.items_received[delivery_index] is item_obj


async def _read_mailbox_snapshot(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
) -> MailboxSnapshot | None:
    frame_addr = client._transport_addr("frame_counter")
    heartbeat_addr = client._transport_addr("hook_heartbeat")
    reads: list[ReadTuple] = [(dctx.flag_addr, 4, "System Bus")]
    optional_addrs = (dctx.counter_addr, frame_addr, heartbeat_addr)
    for addr in optional_addrs:
        if addr is not None:
            reads.append((addr, 4, "System Bus"))
    raw_values = await runtime.read(ctx.bizhawk_ctx, reads)
    if _session_signature(client, ctx) != dctx.receipt_session:
        return None

    flag = client._u32_le(raw_values[0])
    next_idx = 1
    rom_received_count: int | None = None
    if dctx.counter_addr is not None and len(raw_values) > next_idx:
        rom_received_count = client._u32_le(raw_values[next_idx])
        next_idx += 1
    current_frame: int | None = None
    if frame_addr is not None and len(raw_values) > next_idx:
        current_frame = client._u32_le(raw_values[next_idx])
        next_idx += 1
    hook_heartbeat: int | None = None
    if heartbeat_addr is not None and len(raw_values) > next_idx:
        hook_heartbeat = client._u32_le(raw_values[next_idx])
        if client._last_hook_heartbeat is None or hook_heartbeat != client._last_hook_heartbeat:
            client._hook_heartbeat_stale_ticks = 0
        else:
            client._hook_heartbeat_stale_ticks += 1
        client._last_hook_heartbeat = hook_heartbeat

    return MailboxSnapshot(flag, rom_received_count, current_frame, hook_heartbeat)


def _reconcile_rom_counter(client: Any, ctx: Any, snapshot: MailboxSnapshot) -> bool:
    rom_count = snapshot.rom_received_count
    previous_count = client._last_rom_received_count
    counter_regressed = (
        rom_count is not None
        and previous_count is not None
        and rom_count < previous_count
    )
    wrapped_ack = (
        client._delivery_pending
        and snapshot.flag == 0
        and previous_count == 0xFFFFFFFF
        and rom_count == 0
    )
    counter_regressed = counter_regressed and not wrapped_ack
    if rom_count is not None:
        client._last_rom_received_count = rom_count
    if counter_regressed:
        client._delivery_counter_offset = 0
    if rom_count is not None:
        _update_counter_ahead_status(client, ctx, rom_count)
    return counter_regressed


# --------------------------
# Counter reconciliation and receipt journaling
# --------------------------


def _update_counter_ahead_status(client: Any, ctx: Any, rom_count: int) -> None:
    received_len = len(ctx.items_received)
    if rom_count > received_len:
        if not client._delivery_counter_ahead_fallback_active:
            client._log_verbose(
                "info",
                "KirbyAM: ROM delivery counter is ahead of received items (rom=%s, received=%s); "
                "ignoring ROM counter and continuing mailbox delivery",
                rom_count,
                received_len,
            )
        client._delivery_counter_ahead_fallback_active = True
        return
    if client._delivery_counter_ahead_fallback_active:
        client._log_verbose(
            "info",
            "KirbyAM: ROM delivery counter is back in range (rom=%s, received=%s); "
            "restoring normal mailbox synchronization",
            rom_count,
            received_len,
        )
    client._delivery_counter_ahead_fallback_active = False
    client._delivery_counter_ahead_resume_logged = False


def _clear_pending_offer_fields(client: Any) -> None:
    client._delivery_pending = False
    client._delivery_pending_frame = None
    client._delivery_pending_time = None
    client._delivery_pending_item_index = None


def _check_journal_reset_on_ack(client: Any, snapshot: MailboxSnapshot) -> bool:
    if client._receipt_journal is None or not client._delivery_pending or snapshot.flag != 0:
        return False
    expected_count = (
        None if client._receipt_offer_count is None
        else (client._receipt_offer_count + 1) & 0xFFFFFFFF
    )
    if expected_count not in (None, 0) and snapshot.rom_received_count == expected_count:
        return False
    _clear_pending_offer_fields(client)
    client._receipt_active = None
    client._receipt_offer_count = None
    client._receipts_ready(snapshot.flag)
    return True


def _commit_journal_ack(client: Any, ctx: Any, delivered_index: int) -> bool:
    if client._receipt_journal is None:
        return True
    try:
        confirmed_receipt = receipt_key(ctx.items_received, delivered_index)
        if confirmed_receipt != client._receipt_active:
            client._receipt_failure(
                "item history changed during an in-flight delivery; reconnect before continuing"
            )
            return False
        first_ack = client._receipt_journal.acknowledge(confirmed_receipt)
        is_deferred_ack = delivered_index < client._delivered_item_index
        fresh = first_ack and (is_deferred_ack or delivered_index >= client._max_delivered_item_index_seen)
        item = ctx.items_received[delivered_index]
        if fresh:
            client._receipt_sounds.enqueue(item)
        if client._receipt_visuals.matches(
            getattr(getattr(ctx, "server", None), "socket", None),
            client._authenticated_session_key(ctx),
        ):
            client._receipt_visuals.acknowledge(delivered_index, item, first=fresh)
        client._receipt_active = None
    except (OSError, sqlite3.Error, ValueError) as exc:
        client._receipt_failure(f"could not record item acknowledgement ({exc})")
        return False
    return True


async def _consume_pending_ack(
    client: Any,
    ctx: Any,
    snapshot: MailboxSnapshot,
    *,
    counter_regressed: bool,
    offer_after_ack: bool,
) -> tuple[bool, bool, bool]:
    if not (client._delivery_pending and snapshot.flag == 0 and not counter_regressed):
        return False, False, False

    delivered_index = client._delivery_pending_item_index
    if delivered_index is None:
        delivered_index = client._delivered_item_index
    if not _commit_journal_ack(client, ctx, delivered_index):
        return False, False, True

    if delivered_index >= client._delivered_item_index:
        client._delivered_item_index = delivered_index + 1
    client._deferred_candy_indices.discard(delivered_index)
    client._deferred_candy_logged_indices.discard(delivered_index)
    if snapshot.rom_received_count is not None:
        client._delivery_counter_offset = max(
            0, client._delivered_item_index - snapshot.rom_received_count
        )
    client._max_delivered_item_index_seen = max(
        client._max_delivered_item_index_seen, client._delivered_item_index
    )
    _clear_pending_offer_fields(client)
    client._delivery_timeout_streak = 0
    client._delivery_retry_not_before = 0.0
    client._delivery_payload_stall_warned = False
    client._hook_heartbeat_stale_ticks = 0
    client._receipt_error = None
    await client._persist_u32(ctx, "delivered_item_index", client._delivered_item_index)
    client._record_acknowledged_non_redeliverable_index(ctx, delivered_index)
    if (on_ack := getattr(client, "_on_delivered_item_acknowledged", None)) is not None:
        on_ack(ctx, delivered_index)
    await client._emit_receive_notification(ctx, delivered_index)
    client._log_verbose(
        "info",
        "KirbyAM: Mailbox delivery confirmed at history index %s (ROM count=%s)",
        delivered_index,
        snapshot.rom_received_count,
    )
    should_stop = (
        snapshot.rom_received_count is None
        or not offer_after_ack
        or (client._death_link_enabled is True and client._incoming_death_link_pending)
    )
    return True, True, should_stop


async def _maybe_rewind_history(
    client: Any,
    ctx: Any,
    snapshot: MailboxSnapshot,
    *,
    counter_regressed: bool,
) -> None:
    if snapshot.rom_received_count is None:
        return
    history_position = snapshot.rom_received_count + client._delivery_counter_offset
    if history_position >= client._delivered_item_index:
        return
    if not counter_regressed and client._delivery_pending:
        return
    client._max_delivered_item_index_seen = max(
        client._max_delivered_item_index_seen, client._delivered_item_index
    )
    client._log_verbose(
        "info",
        "KirbyAM: ROM delivery counter moved backward; rewinding history index %s to %s",
        client._delivered_item_index,
        history_position,
    )
    client._delivered_item_index = history_position
    client._deferred_candy_indices.difference_update(
        idx for idx in tuple(client._deferred_candy_indices) if idx >= history_position
    )
    client._deferred_candy_logged_indices.difference_update(
        idx for idx in tuple(client._deferred_candy_logged_indices) if idx >= history_position
    )
    _clear_pending_offer_fields(client)
    client._delivery_timeout_streak = 0
    client._delivery_retry_not_before = 0.0
    client._delivery_payload_stall_warned = False
    await client._persist_u32(ctx, "delivered_item_index", client._delivered_item_index)


# --------------------------
# Timeout diagnostics and un-redeliverable item skipping
# --------------------------


def _compute_timeout_reason(
    client: Any,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
) -> str | None:
    if snapshot.current_frame is not None and client._delivery_pending_frame is not None:
        elapsed_frames = (snapshot.current_frame - client._delivery_pending_frame) & 0xFFFFFFFF
        if elapsed_frames >= config.ack_timeout_frames:
            return f"frame timeout ({elapsed_frames} frames >= {config.ack_timeout_frames})"

    frame_counter_stuck = (
        snapshot.current_frame is None
        or client._delivery_pending_frame is None
        or snapshot.current_frame == client._delivery_pending_frame
    )
    if frame_counter_stuck and client._delivery_pending_time is not None:
        elapsed_seconds = config.clock() - client._delivery_pending_time
        if elapsed_seconds >= config.ack_timeout_seconds:
            return f"time timeout ({elapsed_seconds:.1f}s >= {config.ack_timeout_seconds}s)"
    return None


def _is_timeout_deferred(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
) -> bool:
    if snapshot.flag != 1:
        return False
    if client._receipt_journal is not None:
        index = client._delivery_pending_item_index
        if (
            dctx.delivery_socket is not getattr(getattr(ctx, "server", None), "socket", None)
            or dctx.delivery_streams is not getattr(ctx.bizhawk_ctx, "streams", None)
        ):
            return True
        try:
            valid_deferred_candy = (
                index is not None
                and 0 <= index < min(client._delivered_item_index, len(ctx.items_received))
                and getattr(ctx.items_received[index], "item", None) == CANDY_ITEM_ID
            )
            if (
                index is None
                or (index != client._delivered_item_index and not valid_deferred_candy)
                or receipt_key(ctx.items_received, index) != client._receipt_active
            ):
                raise ValueError("in-flight item history changed")
        except ValueError as exc:
            client._receipt_failure(f"{exc}; reconnect before continuing")
            return True
        if ctx.items_received[index].item in TRANSIENT_ITEM_IDS:
            return True

    pending_index = client._delivery_pending_item_index
    return (
        pending_index is not None
        and 0 <= pending_index < len(ctx.items_received)
        and getattr(ctx.items_received[pending_index], "item", None) in config.deferral_item_ids
    )


def _log_payload_stall_warning(client: Any, snapshot: MailboxSnapshot) -> None:
    if (
        client._delivery_payload_stall_warned
        or client._delivery_timeout_streak < 3
        or snapshot.current_frame != 0
        or client._delivery_pending_frame not in (None, 0)
    ):
        return
    if snapshot.hook_heartbeat is not None and client._hook_heartbeat_stale_ticks >= 3:
        client._log_client(
            "warning",
            "KirbyAM: Repeated mailbox ACK timeouts with frame_counter stuck at 0 and "
            "hook_heartbeat not advancing (value=%s); payload hook appears inactive",
            snapshot.hook_heartbeat,
        )
    elif snapshot.hook_heartbeat is not None:
        client._log_client(
            "warning",
            "KirbyAM: Repeated mailbox ACK timeouts with frame_counter stuck at 0 while "
            "hook_heartbeat advances (value=%s); frame_counter slot may be unstable",
            snapshot.hook_heartbeat,
        )
    else:
        client._log_client(
            "warning",
            "KirbyAM: Repeated mailbox ACK timeouts with frame_counter stuck at 0; "
            "payload hook may be inactive in the loaded ROM patch",
        )
    client._delivery_payload_stall_warned = True


def _is_pending_progress_item(client: Any, ctx: Any, config: DeliveryConfig) -> bool:
    if client._progress_receipt_fence:
        return True
    pending_index = client._delivery_pending_item_index
    if pending_index is None or not (0 <= pending_index < len(ctx.items_received)):
        return False
    pending_item = getattr(ctx.items_received[pending_index], "item", None)
    if not isinstance(pending_item, int):
        return False
    return (
        2 <= config.area_key_item_id_to_area_id.get(pending_item, 0) <= 9
        or pending_item in config.hub_connection_item_id_to_door_index
    )


async def _try_clear_progress_timeout(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
) -> bool:
    if (
        snapshot.flag != 1
        or dctx.counter_addr is None
        or snapshot.rom_received_count is None
        or snapshot.rom_received_count != client._receipt_offer_count
    ):
        return False
    clear = [(dctx.flag_addr, bytes(4), "System Bus")]
    guards = [
        (dctx.flag_addr, snapshot.flag.to_bytes(4, "little"), "System Bus"),
        (dctx.counter_addr, snapshot.rom_received_count.to_bytes(4, "little"), "System Bus"),
        *client._progress_receipt_fence,
    ]
    return bool(await runtime.guarded_write(ctx.bizhawk_ctx, clear, guards))


async def _handle_pending_timeout(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
) -> None:
    timeout_reason = _compute_timeout_reason(client, snapshot, config)
    if timeout_reason is None or _is_timeout_deferred(client, ctx, dctx, snapshot, config):
        return

    pending_progress = _is_pending_progress_item(client, ctx, config)
    if pending_progress and not await _try_clear_progress_timeout(client, ctx, dctx, snapshot):
        return

    client._delivery_timeout_streak += 1
    client._delivery_timeout_total += 1
    client._delivery_timeout_last_reason = timeout_reason
    client._log_client(
        "warning",
        "KirbyAM: Mailbox ACK timeout at item index %s; clearing flag and retrying (%s)",
        client._delivered_item_index,
        timeout_reason,
    )
    if (client._delivery_timeout_total % config.timeout_summary_every) == 0:
        client._log_verbose(
            "info",
            "KirbyAM: mailbox timeout summary total=%s, streak=%s, delivered_index=%s, last_reason=%s",
            client._delivery_timeout_total,
            client._delivery_timeout_streak,
            client._delivered_item_index,
            client._delivery_timeout_last_reason,
        )
    _log_payload_stall_warning(client, snapshot)
    if not pending_progress:
        await runtime.write(ctx.bizhawk_ctx, [(dctx.flag_addr, bytes(4), "System Bus")])
    _clear_pending_offer_fields(client)
    client._delivery_retry_not_before = config.clock() + config.ack_retry_backoff_seconds


async def _advance_skipped_item(client: Any, ctx: Any, rom_received_count: int | None) -> None:
    client._delivered_item_index += 1
    if rom_received_count is not None:
        client._delivery_counter_offset = max(0, client._delivered_item_index - rom_received_count)
    _clear_pending_offer_fields(client)
    client._delivery_timeout_streak = 0
    client._delivery_retry_not_before = 0.0
    client._delivery_payload_stall_warned = False
    await client._persist_u32(ctx, "delivered_item_index", client._delivered_item_index)


def _log_skipped_non_redeliverable(
    client: Any,
    ctx: Any,
    snapshot: MailboxSnapshot,
    item_id: int,
    player_id: int,
) -> None:
    rom_count = snapshot.rom_received_count
    item_name = client._item_name(ctx, item_id, player_id)
    player_name = client._player_name(ctx, player_id)
    if rom_count is None:
        client._log_verbose(
            "info",
            "KirbyAM: skipping session-ACKed non-redeliverable replay at item index %s "
            "(%s from %s); ROM counter unavailable",
            client._delivered_item_index,
            item_name,
            player_name,
        )
    elif client._delivery_counter_ahead_fallback_active or rom_count > len(ctx.items_received):
        client._log_verbose(
            "info",
            "KirbyAM: skipping session-ACKed non-redeliverable replay at item index %s "
            "(%s from %s); ROM counter=%s unreliable/out-of-range",
            client._delivered_item_index,
            item_name,
            player_name,
            rom_count,
        )
    else:
        client._log_verbose(
            "info",
            "KirbyAM: skipping session-ACKed non-redeliverable replay at item index %s "
            "(%s from %s); ROM counter=%s",
            client._delivered_item_index,
            item_name,
            player_name,
            rom_count,
        )


async def _skip_malformed_or_acked_item(
    client: Any,
    ctx: Any,
    snapshot: MailboxSnapshot,
    itm: Any,
) -> tuple[bool, bool, tuple[int, int] | None]:
    """Return ``(should_continue, abort_step, item_fields)`` for one queued history item."""
    item_fields = client._extract_delivery_item_fields(itm)
    if item_fields is None:
        client._log_client(
            "warning",
            "KirbyAM: Skipping malformed ReceivedItems entry at index %s: %r",
            client._delivered_item_index,
            itm,
        )
        await _advance_skipped_item(client, ctx, snapshot.rom_received_count)
        return True, False, None

    item_id, player_id = item_fields
    durable_ack = False
    if client._receipt_journal is not None and item_id in TRANSIENT_ITEM_IDS:
        try:
            durable_ack = client._receipt_journal.acknowledged(
                receipt_key(ctx.items_received, client._delivered_item_index)
            )
        except (OSError, sqlite3.Error, ValueError) as exc:
            client._receipt_failure(f"could not read receipt ({exc})")
            return False, True, None

    session_acked = (
        client._receipt_journal is None
        and client._is_acknowledged_non_redeliverable_index(ctx, client._delivered_item_index)
    )
    if durable_ack or session_acked:
        _log_skipped_non_redeliverable(client, ctx, snapshot, item_id, player_id)
        await _advance_skipped_item(client, ctx, snapshot.rom_received_count)
        return True, False, None
    return False, False, item_fields


# --------------------------
# Special transient items and progress fencing
# --------------------------


async def _prepare_teleport_offer(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    delivery_index: int,
    item_obj: Any,
) -> tuple[bool, list[MemoryTuple] | None, list[MemoryTuple] | None]:
    auth = client._health_rom_auth
    auth_addr = client._auth_token_offset(ctx)
    mask_addr = client._transport_addr("hub_connection_item_mask")
    if client._receipt_journal is None or auth is None or auth_addr is None or mask_addr is None:
        return False, None, None
    mask = await client._sync_hub_connection_item_ownership(ctx)
    if (
        mask is None
        or not _offer_still_current(client, ctx, dctx, delivery_index, item_obj, check_history_ready=True)
    ):
        return False, None, None
    raw_file, file_fence = await runtime.read(ctx.bizhawk_ctx, [
        (COPY_ROOM_CONTEXT_ADDRESS, 36, "System Bus"),
        (COPY_ROOM_CONTEXT_ADDRESS, 12, "System Bus"),
    ])
    native_file = decode_copy_room_snapshot(bytes(raw_file), bytes(file_fence))
    if (
        native_file is None
        or not _offer_still_current(client, ctx, dctx, delivery_index, item_obj, check_history_ready=True)
    ):
        return False, None, None
    prefix_mask = 0
    for received in ctx.items_received[:delivery_index]:
        fields = client._extract_delivery_item_fields(received)
        if fields and fields[0] in RANDOM_TELEPORT_CONNECTION_BITS:
            prefix_mask |= 1 << RANDOM_TELEPORT_CONNECTION_BITS[fields[0]]
    try:
        nonce = teleport_nonce(client._receipt_scope, receipt_key(ctx.items_received, delivery_index))
    except ValueError as exc:
        client._receipt_failure(f"could not identify Random Teleport receipt ({exc})")
        return False, None, None
    teleport_request: list[MemoryTuple] = [
        (RANDOM_TELEPORT_NONCE_ADDR, (nonce | prefix_mask).to_bytes(4, "little"), "System Bus"),
        (RANDOM_TELEPORT_EPOCH_ADDR, native_file.epoch.to_bytes(4, "little"), "System Bus"),
    ]
    teleport_guards: list[MemoryTuple] = [
        (COPY_ROOM_CONTEXT_ADDRESS, bytes(file_fence), "System Bus"),
        (auth_addr, auth, "ROM"),
        (mask_addr, mask.to_bytes(4, "little"), "System Bus"),
        (dctx.flag_addr, bytes(4), "System Bus"),
    ]
    return True, teleport_guards, teleport_request


async def _prepare_special_item_offer(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    item_id: int,
    item_obj: Any,
) -> tuple[bool, list[MemoryTuple] | None, list[MemoryTuple] | None]:
    if (item_id not in (CANDY_ITEM_ID, SLEEP_ITEM_ID, RANDOM_TELEPORT_ITEM_ID, AMNESIA_ITEM_ID)):
        return True, None, None

    delivery_index = client._delivered_item_index
    if item_id == CANDY_ITEM_ID:
        if not await client._invincibility_candy_ready(ctx):
            return False, None, None
    else:
        if item_id == SLEEP_ITEM_ID:
            marker_offset, expected_marker, name = (
                SLEEP_ROM_MARKER_OFFSET, SLEEP_ROM_MARKER, SLEEP_ITEM_NAME
            )
        elif item_id == RANDOM_TELEPORT_ITEM_ID:
            marker_offset, expected_marker, name = (
                RANDOM_TELEPORT_ROM_MARKER_OFFSET, RANDOM_TELEPORT_ROM_MARKER, RANDOM_TELEPORT_ITEM_NAME
            )
        else:
            marker_offset, expected_marker, name = (
                AMNESIA_ROM_MARKER_OFFSET, AMNESIA_ROM_MARKER, AMNESIA_ITEM_NAME
            )
        (marker,) = await runtime.read(ctx.bizhawk_ctx, [(marker_offset, len(expected_marker), "ROM")])
        if not _offer_still_current(client, ctx, dctx, delivery_index, item_obj):
            return False, None, None
        if bytes(marker) != expected_marker:
            client._receipt_failure(
                f"this ROM does not support {name}; patch your seed with the current APWorld"
            )
            return False, None, None

    if not _offer_still_current(client, ctx, dctx, delivery_index, item_obj):
        return False, None, None
    if item_id == RANDOM_TELEPORT_ITEM_ID:
        return await _prepare_teleport_offer(client, ctx, dctx, delivery_index, item_obj)
    return True, None, None


async def _read_progress_fence_guards(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    item_id: int,
    item_obj: Any,
) -> tuple[bool, list[MemoryTuple]]:
    delivery_index = client._delivered_item_index
    native_auth = client._health_rom_auth
    auth_addr = client._require_auth_token_offset(ctx)
    read_size = 36 if item_id == STARTING_MIRROR_ITEM_ID else 12
    native_file, auth = await runtime.read(ctx.bizhawk_ctx, [
        (COPY_ROOM_CONTEXT_ADDRESS, read_size, "System Bus"),
        (auth_addr, 16, "ROM"),
    ])
    fence = bytes(native_file[:12])
    if item_id == STARTING_MIRROR_ITEM_ID:
        valid_file = decode_copy_room_snapshot(native_file, fence) is not None
    else:
        valid_file = len(fence) == 12 and bool(client._u32_le(fence[:4])) and client._u32_le(fence[8:12]) <= 2
    if not valid_file or bytes(auth) != native_auth:
        return False, []
    if not _offer_still_current(client, ctx, dctx, delivery_index, item_obj, check_history_ready=True):
        return False, []
    return True, [(COPY_ROOM_CONTEXT_ADDRESS, fence, "System Bus"), (auth_addr, bytes(auth), "ROM")]


async def _write_progress_offer(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    item_id: int,
    item_obj: Any,
    offer: list[MemoryTuple],
    *,
    hub_door: int | None,
    durable_progress: bool,
    required_hub_mask: int = 0,
) -> tuple[bool, list[MemoryTuple]]:
    delivery_index = client._delivered_item_index
    guards: list[MemoryTuple] = [(dctx.flag_addr, bytes(4), "System Bus")]
    progress_fence: list[MemoryTuple] = []
    if item_id == STARTING_MIRROR_ITEM_ID and client._health_rom_auth is None:
        return False, progress_fence
    if durable_progress or item_id == STARTING_MIRROR_ITEM_ID:
        ok, fence_guards = await _read_progress_fence_guards(client, ctx, dctx, item_id, item_obj)
        if not ok:
            return False, progress_fence
        guards += fence_guards
        progress_fence = fence_guards + offer[:2]
    effective_hub_mask = required_hub_mask or (1 << hub_door if hub_door is not None else 0)
    if effective_hub_mask:
        mask = await client._sync_hub_connection_item_ownership(ctx)
        mask_addr = client._transport_addr("hub_connection_item_mask")
        if mask is None or mask_addr is None or (mask & effective_hub_mask) != effective_hub_mask:
            return False, progress_fence
        guards.append((mask_addr, mask.to_bytes(4, "little"), "System Bus"))
    if not _offer_still_current(client, ctx, dctx, delivery_index, item_obj, check_history_ready=True):
        return False, progress_fence
    if not await runtime.guarded_write(ctx.bizhawk_ctx, offer, guards):
        return False, progress_fence
    if not _offer_still_current(client, ctx, dctx, delivery_index, item_obj, check_history_ready=True):
        return False, progress_fence
    return True, progress_fence


# --------------------------
# Precollect fast-advance and mailbox offer assembly
# --------------------------


async def _run_fast_precollect_advance(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    *,
    allow_new_writes: bool,
) -> tuple[bool, bool]:
    if not allow_new_writes:
        return False, False
    fast_count, fast_failed = await client._fast_advance_reconciled_precollects(
        ctx,
        rom_received_count=snapshot.rom_received_count,
        receipt_session=dctx.receipt_session,
        delivery_socket=dctx.delivery_socket,
        delivery_streams=dctx.delivery_streams,
    )
    if fast_failed:
        return True, False
    return False, fast_count > 0


async def _offer_single_item(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
    itm: Any,
    item_fields: tuple[int, int],
) -> bool:
    item_id, player_id = item_fields
    if client._delivery_counter_ahead_fallback_active and not client._delivery_counter_ahead_resume_logged:
        client._log_verbose(
            "info",
            "KirbyAM: ROM counter fallback active; continuing mailbox delivery "
            "at item index %s (rom=%s, received=%s)",
            client._delivered_item_index,
            snapshot.rom_received_count,
            len(ctx.items_received),
        )
        client._delivery_counter_ahead_resume_logged = True

    special_ok, teleport_guards, teleport_request = await _prepare_special_item_offer(
        client, ctx, dctx, item_id, itm
    )
    if not special_ok:
        return False

    client._log_verbose(
        "info",
        "KirbyAM: Delivering mailbox item index %s (%s from %s)",
        client._delivered_item_index,
        client._item_name(ctx, item_id, player_id),
        client._player_name(ctx, player_id),
    )
    pending_receipt = _reserve_receipt_if_needed(client, ctx, item_id)
    if pending_receipt is False:
        return False

    offer: list[MemoryTuple] = [
        (dctx.id_addr, item_id.to_bytes(4, "little"), "System Bus"),
        (dctx.player_addr, player_id.to_bytes(4, "little"), "System Bus"),
        (dctx.flag_addr, (1).to_bytes(4, "little"), "System Bus"),
    ]
    sent, progress_fence = await _dispatch_offer_write(
        client, ctx, dctx, item_id, itm, offer,
        pending_receipt=pending_receipt,
        teleport_guards=teleport_guards,
        teleport_request=teleport_request,
        config=config,
    )
    if not sent or _session_signature(client, ctx) != dctx.receipt_session:
        return False
    client._receipt_active = pending_receipt
    client._receipt_offer_count = snapshot.rom_received_count
    client._progress_receipt_fence = progress_fence
    client._delivery_pending = True
    client._delivery_pending_frame = snapshot.current_frame
    client._delivery_pending_time = config.clock()
    client._delivery_pending_item_index = client._delivered_item_index
    client._receipt_error = None
    if (on_offer := getattr(client, "_on_delivered_item_offered", None)) is not None:
        on_offer(ctx, client._delivery_pending_item_index)
    return True


def _is_deferred_candy_candidate(client: Any, ctx: Any, index: int) -> tuple[bool, bool]:
    if index < 0 or index >= len(ctx.items_received):
        return False, False
    fields = client._extract_delivery_item_fields(ctx.items_received[index])
    if fields is None or fields[0] != CANDY_ITEM_ID:
        return False, False
    if client._receipt_journal is not None:
        try:
            if client._receipt_journal.acknowledged(receipt_key(ctx.items_received, index)):
                client._deferred_candy_indices.discard(index)
                client._deferred_candy_logged_indices.discard(index)
                return False, False
        except (OSError, sqlite3.Error, ValueError) as exc:
            client._receipt_failure(f"could not read deferred candy receipt ({exc})")
            return False, True
        return True, False
    if index not in client._deferred_candy_indices:
        return False, False
    if client._is_acknowledged_non_redeliverable_index(ctx, index):
        client._deferred_candy_indices.discard(index)
        client._deferred_candy_logged_indices.discard(index)
        return False, False
    return True, False


def _find_deferred_candy_index(client: Any, ctx: Any) -> tuple[int | None, bool]:
    limit = min(client._delivered_item_index, len(ctx.items_received))
    if limit <= 0:
        return None, False
    if client._receipt_journal is None:
        candidates = sorted(idx for idx in client._deferred_candy_indices if 0 <= idx < limit)
    else:
        candidates = [
            idx
            for idx in range(limit)
            if (fields := client._extract_delivery_item_fields(ctx.items_received[idx])) is not None
            and fields[0] == CANDY_ITEM_ID
        ]
    for idx in candidates:
        eligible, abort_step = _is_deferred_candy_candidate(client, ctx, idx)
        if abort_step:
            return None, True
        if eligible:
            return idx, False
    return None, False


def _has_non_candy_item_after(client: Any, ctx: Any, index: int) -> bool:
    for item in ctx.items_received[index + 1 :]:
        fields = client._extract_delivery_item_fields(item)
        if fields is not None and fields[0] != CANDY_ITEM_ID:
            return True
    return False


def _log_deferred_candy_once(
    client: Any,
    ctx: Any,
    delivery_index: int,
    item_id: int,
    player_id: int,
) -> None:
    if delivery_index in client._deferred_candy_logged_indices:
        return
    client._deferred_candy_logged_indices.add(delivery_index)
    client._log_verbose(
        "info",
        "KirbyAM: Deferring %s at item index %s (from %s) until Kirby enters a supported room",
        client._item_name(ctx, item_id, player_id),
        delivery_index,
        client._player_name(ctx, player_id),
    )


async def _offer_candy_item(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
    delivery_index: int,
    itm: Any,
    item_fields: tuple[int, int],
) -> tuple[bool, bool]:
    cursor = client._delivered_item_index
    item_id, player_id = item_fields
    ready = await client._invincibility_candy_ready(ctx)
    if not _offer_still_current(client, ctx, dctx, delivery_index, itm, expected_cursor=cursor):
        return False, False
    if not ready:
        return False, True

    if client._delivery_counter_ahead_fallback_active and not client._delivery_counter_ahead_resume_logged:
        client._log_verbose(
            "info",
            "KirbyAM: ROM counter fallback active; continuing mailbox delivery "
            "at item index %s (rom=%s, received=%s)",
            delivery_index,
            snapshot.rom_received_count,
            len(ctx.items_received),
        )
        client._delivery_counter_ahead_resume_logged = True

    label = "deferred mailbox" if delivery_index < cursor else "mailbox"
    client._log_verbose(
        "info",
        "KirbyAM: Delivering %s item index %s (%s from %s)",
        label,
        delivery_index,
        client._item_name(ctx, item_id, player_id),
        client._player_name(ctx, player_id),
    )
    pending_receipt = _reserve_receipt_if_needed(client, ctx, item_id, delivery_index=delivery_index)
    if pending_receipt is False:
        return False, False

    offer: list[MemoryTuple] = [
        (dctx.id_addr, item_id.to_bytes(4, "little"), "System Bus"),
        (dctx.player_addr, player_id.to_bytes(4, "little"), "System Bus"),
        (dctx.flag_addr, (1).to_bytes(4, "little"), "System Bus"),
    ]
    await runtime.write(ctx.bizhawk_ctx, offer)
    if _session_signature(client, ctx) != dctx.receipt_session:
        return False, False
    client._receipt_active = pending_receipt
    client._receipt_offer_count = snapshot.rom_received_count
    client._progress_receipt_fence = []
    client._delivery_pending = True
    client._delivery_pending_frame = snapshot.current_frame
    client._delivery_pending_time = config.clock()
    client._delivery_pending_item_index = delivery_index
    client._receipt_error = None
    if (on_offer := getattr(client, "_on_delivered_item_offered", None)) is not None:
        on_offer(ctx, delivery_index)
    return True, False


async def _ready_to_offer(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
    *,
    allow_new_writes: bool,
) -> tuple[bool, bool]:
    if client._delivery_retry_not_before > 0.0 and config.clock() < client._delivery_retry_not_before:
        return False, False
    if allow_new_writes and not await client._restore_confirmed_file_progress(ctx, dctx.flag_addr):
        return False, False
    if client._delivered_item_index >= len(ctx.items_received):
        if not allow_new_writes:
            return False, False
        deferred_index, abort_step = _find_deferred_candy_index(client, ctx)
        if abort_step or deferred_index is None:
            return False, False
        return True, False
    fast_failed, fast_progress = await _run_fast_precollect_advance(
        client, ctx, dctx, snapshot, allow_new_writes=allow_new_writes
    )
    if fast_failed:
        return False, False
    return True, fast_progress


async def _offer_next_item(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    snapshot: MailboxSnapshot,
    config: DeliveryConfig,
    *,
    allow_new_writes: bool,
    allow_starting_abilities: bool,
) -> bool:
    ready, fast_progress = await _ready_to_offer(
        client, ctx, dctx, snapshot, config, allow_new_writes=allow_new_writes
    )
    if not ready:
        return False

    candy_unready_this_step = False
    if allow_new_writes:
        deferred_index, abort_step = _find_deferred_candy_index(client, ctx)
        if abort_step:
            return fast_progress
        if deferred_index is not None:
            deferred_itm = ctx.items_received[deferred_index]
            deferred_fields = client._extract_delivery_item_fields(deferred_itm)
            if deferred_fields is not None:
                offered, can_defer = await _offer_candy_item(
                    client, ctx, dctx, snapshot, config, deferred_index, deferred_itm, deferred_fields
                )
                if offered:
                    return True
                if not can_defer:
                    return fast_progress
                candy_unready_this_step = True

    if fast_progress and client._delivered_item_index >= len(ctx.items_received):
        return True

    while client._delivered_item_index < len(ctx.items_received):
        delivery_index = client._delivered_item_index
        itm = ctx.items_received[delivery_index]
        if not allow_new_writes and not client._is_guaranteed_starting_ability_receipt(itm):
            return fast_progress
        should_continue, abort_step, item_fields = await _skip_malformed_or_acked_item(
            client, ctx, snapshot, itm
        )
        if abort_step:
            return fast_progress
        if should_continue or item_fields is None:
            fast_progress = True
            continue
        if allow_new_writes and item_fields[0] == CANDY_ITEM_ID:
            if candy_unready_this_step:
                offered, can_defer = False, True
            else:
                offered, can_defer = await _offer_candy_item(
                    client, ctx, dctx, snapshot, config, delivery_index, itm, item_fields
                )
                if offered:
                    return True
                if not can_defer:
                    return fast_progress
                candy_unready_this_step = True
            _log_deferred_candy_once(client, ctx, delivery_index, item_fields[0], item_fields[1])
            if _has_non_candy_item_after(client, ctx, delivery_index):
                client._deferred_candy_indices.add(delivery_index)
                await _advance_skipped_item(client, ctx, snapshot.rom_received_count)
                fast_progress = True
                continue
            return fast_progress
        return await _offer_single_item(client, ctx, dctx, snapshot, config, itm, item_fields) or fast_progress
    return fast_progress


def _reserve_receipt_if_needed(
    client: Any,
    ctx: Any,
    item_id: int,
    *,
    delivery_index: int | None = None,
) -> Any:
    if client._receipt_journal is None:
        return None
    try:
        index = client._delivered_item_index if delivery_index is None else delivery_index
        pending_receipt = receipt_key(ctx.items_received, index)
        if item_id in TRANSIENT_ITEM_IDS and not client._receipt_journal.reserve(pending_receipt):
            return False
        return pending_receipt
    except (OSError, sqlite3.Error, ValueError) as exc:
        client._receipt_failure(f"could not reserve receipt ({exc})")
        return False


async def _dispatch_offer_write(
    client: Any,
    ctx: Any,
    dctx: DeliveryContext,
    item_id: int,
    item_obj: Any,
    offer: list[MemoryTuple],
    *,
    pending_receipt: Any,
    teleport_guards: list[MemoryTuple] | None,
    teleport_request: list[MemoryTuple] | None,
    config: DeliveryConfig,
) -> tuple[bool, list[MemoryTuple]]:
    hub_door = config.hub_connection_item_id_to_door_index.get(item_id)
    area_id = config.area_key_item_id_to_area_id.get(item_id, 0)
    combined_enabled = bool(
        getattr(client, "_combine_area_keys_and_hub_connections_enabled", lambda _ctx: False)(ctx)
    )
    required_hub_mask = (
        1 << hub_door
        if hub_door is not None
        else (combined_hub_door_mask_for_area_id(area_id) if combined_enabled and 2 <= area_id <= 9 else 0)
    )
    durable_progress = client._receipt_journal is not None and client._health_rom_auth is not None and (
        hub_door is not None or 2 <= area_id <= 9
    )
    if required_hub_mask or durable_progress:
        return await _write_progress_offer(
            client, ctx, dctx, item_id, item_obj, offer,
            hub_door=hub_door, durable_progress=durable_progress, required_hub_mask=required_hub_mask,
        )
    if teleport_guards is not None and teleport_request is not None:
        if not await runtime.guarded_write(ctx.bizhawk_ctx, [*teleport_request, *offer], teleport_guards):
            try:
                client._receipt_journal.resolve(pending_receipt, "retry")
            except (OSError, sqlite3.Error, ValueError) as exc:
                client._receipt_failure(f"could not release rejected teleport offer ({exc})")
            return False, []
        if not _offer_still_current(client, ctx, dctx, client._delivered_item_index, item_obj):
            return False, []
        return True, []
    await runtime.write(ctx.bizhawk_ctx, offer)
    return True, []


# --------------------------
# Delivery step orchestration
# --------------------------


async def _open_delivery_step(client: Any, ctx: Any) -> DeliveryContext | None:
    if not await client._start_inventory_cursor_ready(ctx) or not client._prepare_receipts(ctx):
        return None
    flag_addr = client._transport_addr("incoming_item_flag")
    id_addr = client._transport_addr("incoming_item_id")
    player_addr = client._transport_addr("incoming_item_player")
    if flag_addr is None or id_addr is None or player_addr is None:
        return None
    return DeliveryContext(
        receipt_session=_session_signature(client, ctx),
        delivery_socket=getattr(getattr(ctx, "server", None), "socket", None),
        delivery_streams=getattr(ctx.bizhawk_ctx, "streams", None),
        flag_addr=flag_addr,
        counter_addr=client._transport_addr("debug_item_counter"),
        id_addr=id_addr,
        player_addr=player_addr,
    )


async def deliver_items_step(
    client: Any,
    ctx: Any,
    allow_new_writes: bool = True,
    *,
    allow_starting_abilities: bool = False,
    offer_after_ack: bool = True,
    config: DeliveryConfig | None = None,
) -> tuple[bool, int | None, bool]:
    """Execute one poll/offer step of the mailbox delivery protocol."""
    cfg = config or DeliveryConfig()
    dctx = await _open_delivery_step(client, ctx)
    if dctx is None:
        return False, None, False
    snapshot = await _read_mailbox_snapshot(client, ctx, dctx)
    if snapshot is None:
        return False, None, False

    if not client._receipts_ready(snapshot.flag):
        if allow_new_writes and snapshot.flag == 0:
            await client._restore_confirmed_file_progress(ctx, dctx.flag_addr)
        return False, snapshot.current_frame, False

    counter_regressed = _reconcile_rom_counter(client, ctx, snapshot)
    if _check_journal_reset_on_ack(client, snapshot):
        return False, snapshot.current_frame, False

    made_progress, mailbox_acked, should_return = await _consume_pending_ack(
        client, ctx, snapshot, counter_regressed=counter_regressed, offer_after_ack=offer_after_ack,
    )
    if should_return:
        return made_progress, snapshot.current_frame, mailbox_acked

    await _maybe_rewind_history(client, ctx, snapshot, counter_regressed=counter_regressed)
    if client._delivery_pending:
        await _handle_pending_timeout(client, ctx, dctx, snapshot, cfg)
        return made_progress, snapshot.current_frame, mailbox_acked
    if snapshot.flag != 0 or (not allow_new_writes and not allow_starting_abilities):
        return made_progress, snapshot.current_frame, mailbox_acked

    offered = await _offer_next_item(
        client, ctx, dctx, snapshot, cfg,
        allow_new_writes=allow_new_writes, allow_starting_abilities=allow_starting_abilities,
    )
    return made_progress or offered, snapshot.current_frame, mailbox_acked


# --------------------------
# Bounded gameplay burst delivery
# --------------------------


def _has_delivery_backlog(client: Any, ctx: Any) -> bool:
    pending_at_cursor = (
        client._delivery_pending
        and client._delivery_pending_item_index == client._delivered_item_index
    )
    pending_offset = 1 if pending_at_cursor else 0
    return (client._delivered_item_index + pending_offset) < len(ctx.items_received)


def _burst_can_continue(client: Any, ctx: Any, cfg: DeliveryConfig, *, made_progress: bool) -> bool:
    if not client._delivery_pending and not made_progress:
        return False
    if client._receipt_blocked is not None or client._receipt_error is not None:
        return False
    if client._delivery_retry_not_before > 0.0 and cfg.clock() < client._delivery_retry_not_before:
        return False
    if client._death_link_enabled is True and client._incoming_death_link_pending:
        return False
    runtime.check_poll()
    return bool(client._received_item_history_ready(ctx))


async def _wait_for_burst_ack_frame(
    client: Any,
    current_frame: int | None,
    offer_frame: int | None,
    subframe_polls: int,
    cfg: DeliveryConfig,
) -> tuple[bool, int]:
    if not client._delivery_pending or current_frame is None or offer_frame is None:
        return True, subframe_polls
    if ((current_frame - offer_frame) & 0xFFFFFFFF) >= cfg.burst_max_stall_frames:
        return True, subframe_polls
    next_polls = subframe_polls + 1
    if next_polls > cfg.burst_max_subframe_polls:
        return True, next_polls
    await cfg.sleep(cfg.burst_subframe_sleep_seconds)
    return False, next_polls


def _should_wake_watcher_for_backlog(client: Any, ctx: Any, *, hit_cap: bool) -> bool:
    return (
        hit_cap
        and _has_delivery_backlog(client, ctx)
        and client._receipt_blocked is None
        and client._receipt_error is None
        and not (client._death_link_enabled is True and client._incoming_death_link_pending)
    )


async def _burst_gameplay_ready(client: Any, ctx: Any) -> bool:
    gameplay_active, _reason, _ai_state = await client._runtime_gameplay_state(ctx)
    if gameplay_active and not (client._death_link_enabled is True and client._incoming_death_link_pending):
        return True
    if client._delivery_pending:
        await client._deliver_items_step(ctx, allow_new_writes=False, offer_after_ack=False)
    return False


async def _run_delivery_burst_loop(
    client: Any,
    ctx: Any,
    cfg: DeliveryConfig,
    *,
    made_progress: bool,
    mailbox_burst_items: int,
    any_progress: bool,
    burst_start: float,
) -> bool:
    subframe_polls = 0
    while _has_delivery_backlog(client, ctx):
        if mailbox_burst_items >= cfg.burst_max_items or (cfg.clock() - burst_start) >= cfg.burst_time_budget_seconds:
            return any_progress
        if not _burst_can_continue(client, ctx, cfg, made_progress=made_progress):
            return False
        if not await _burst_gameplay_ready(client, ctx):
            return False

        was_pending = client._delivery_pending
        offer_frame = client._delivery_pending_frame
        made_progress, current_frame, mailbox_acked = await client._deliver_items_step(
            ctx, allow_new_writes=True, offer_after_ack=False,
        )
        any_progress = any_progress or made_progress or mailbox_acked
        if mailbox_acked:
            mailbox_burst_items += 1
            subframe_polls = 0
            continue
        if made_progress or not was_pending:
            subframe_polls = 0
            continue
        should_break, subframe_polls = await _wait_for_burst_ack_frame(
            client, current_frame, offer_frame, subframe_polls, cfg
        )
        if should_break:
            return False
    return False


async def deliver_items(
    client: Any,
    ctx: Any,
    allow_new_writes: bool = True,
    *,
    allow_starting_abilities: bool = False,
    burst: bool | None = None,
    config: DeliveryConfig | None = None,
) -> None:
    """Deliver items via mailbox protocol, draining bounded bursts during active gameplay ticks."""
    cfg = config or DeliveryConfig()
    if burst is None:
        burst = getattr(client, "_delivery_burst_active", False)
    if not burst or not allow_new_writes:
        await client._deliver_items_step(
            ctx, allow_new_writes=allow_new_writes, allow_starting_abilities=allow_starting_abilities,
        )
        return

    burst_start = cfg.clock()
    made_progress, _current_frame, mailbox_acked = await client._deliver_items_step(
        ctx, allow_new_writes=True, offer_after_ack=False,
    )
    hit_cap = await _run_delivery_burst_loop(
        client, ctx, cfg,
        made_progress=made_progress,
        mailbox_burst_items=1 if mailbox_acked else 0,
        any_progress=made_progress or mailbox_acked,
        burst_start=burst_start,
    )
    if _should_wake_watcher_for_backlog(client, ctx, hit_cap=hit_cap):
        watcher_event = getattr(ctx, "watcher_event", None)
        if isinstance(watcher_event, asyncio.Event):
            watcher_event.set()
