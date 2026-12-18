# mypy: ignore-errors
"""BizHawk and mGBA client integration for Kirby & The Amazing Mirror.

``KirbyAmClient`` coordinates emulator attachment, ROM/slot validation,
fenced WRAM reads/writes (via :mod:`.runtime_session`), mailbox item delivery
(:mod:`.client_delivery`), polling/deduplication (:mod:`.client_polling`),
receipt journaling (:mod:`.receipts`), and chat command status helpers
(:mod:`.client_commands`), with connection-scoped state held in containers
defined in :mod:`.client_state`.
"""
# TODO(typing): keep mypy enabled for CI overall while this legacy client module
# is incrementally migrated from dynamic AP/BizHawk structures to strict types.

import asyncio
import logging
import math
import random
import re
import time
import json
import sqlite3
import struct
from struct import unpack_from
from typing import TYPE_CHECKING, Any, Callable, Optional

from websockets.exceptions import ConnectionClosed

import Utils
import worlds._bizhawk as bizhawk
from worlds._bizhawk.client import BizHawkClient

from . import runtime_session as runtime
from .area_keys import (
    AREA_KEY_AREA_ID_BY_LABEL,
    AREA_NAME_BY_ID,
    combined_hub_door_mask_for_area_id,
    combined_hub_progress_mask_for_area_id,
)
from .receipts import (
    ReceiptJournal, TRANSIENT_ITEM_IDS, candy_delivery_ready, receipt_key, scope_key,
)
from .client_commands import (
    DISCOVERED_TRANSITIONS_KEY_PREFIX,
    REGENERATE_SEED_MESSAGE,
    acknowledged_area_boss_count,
    acknowledged_goal_game_count,
    build_kirbyam_command_processor,
    patch_kirbyam_command_processor,
)
from .client_delivery import DeliveryConfig, deliver_items, deliver_items_step
from .client_links import (
    AP_BATTERY_CONTEXT_SIZE,
    AP_COPY_CONTEXT_SIZE,
    AP_PHONE_CONTEXT_SIZE,
    BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS,
    BATTERY_MAX_SAFE_COUNT,
    BATTERY_STANDARD_CAPACITY,
    DAMAGE_LINK_APPLY_COOLDOWN_SECONDS,
    DAMAGE_LINK_MAX_BUFFERED_POINTS,
    DAMAGE_LINK_TAG,
    DAMAGE_POINTS_PER_HP,
    ENERGY_LINK_AUTO_WITHDRAW_COOLDOWN_SECONDS,
    ENERGY_LINK_CHARGE_COST,
    ENERGY_LINK_TAG,
    KIRBY_BATTERY_OFFSET,
    KIRBY_HP_OFFSET,
    KIRBY_HURT_ANIMATION_INDICES,
    KIRBY_MOVEMENT_OVERRIDE_OFFSET,
    KIRBY_ROOM_ID_OFFSET,
    KIRBY_STRUCT_SNAPSHOT_SIZE,
    KNOCKBACK_LINK_LIFETIME_SECONDS,
    KNOCKBACK_LINK_RECEIVE_COOLDOWN_SECONDS,
    KNOCKBACK_LINK_SEND_COOLDOWN_SECONDS,
    KNOCKBACK_LINK_TAG,
    KirbyPhysicsSnapshot,
    build_energy_deposit_packet,
    build_energy_refund_packet,
    build_energy_withdraw_packet,
    build_outgoing_damage_link_packet,
    build_outgoing_knockback_link_packet,
    can_apply_damage_link,
    can_apply_knockback_link,
    decode_battery_context_snapshot,
    decode_kirby_physics_snapshot,
    energy_link_storage_key,
    map_knockback_to_kirby_override,
    parse_incoming_damage_link_packet,
    parse_incoming_knockback_link_packet,
    resolve_withdraw_reply,
)
from .client_polling import (
    compute_event_ring_window,
    decode_bitfield_locations,
    reconcile_polled_locations,
)
from .client_state import (
    ClientDeliveryState,
    ClientPollState,
    ClientSessionState,
    delivery_field,
    poll_field,
    session_field,
)
from .receipt_sounds import ReceiptSounds
from .receipt_visuals import ReceiptVisuals
from .rom_profile import (
    DEFAULT_ROM_PROFILE,
    RomProfile,
    all_rom_profiles,
    game_code_requires_software_version_check,
    load_rom_profile_by_game_code,
    supported_rom_md5s,
)
from .color_registry import KirbyColor
from .colors import (
    COLOR_CATALOG_VERSION,
    COLOR_EXTENSION_MARKER,
    choose_different_kirby_color,
    kirby_color_name_by_id,
    load_kirby_colors,
)
from .player_palettes import (
    PLAYER_COLOR_ID_BASE,
    PLAYER_PALETTE_MARKER,
    PLAYER_PALETTE_MAX_COUNT,
    PLAYER_PALETTE_TABLE_ROM_OFFSET,
    classify_kirby_color_source,
)
from .phone_protocol import (
    PHONE_CONFIG_BUS_ADDRESS, sync_phone_ownership, validate_phone_pairing,
)
from .copy_room_protocol import (
    COPY_ROOM_CONTEXT_ADDRESS, COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET, PROGRESS_RESTORE_ADDRESS,
    copy_room_slot_version, decode_copy_room_snapshot, sync_copy_room_ownership,
)
from .goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET, goal_slot_version, poll_goal_games
from .miniboss_checks import poll_miniboss_checks
from .starting_mirror import STARTING_MIRROR_MASK_BIT
from .hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET, hub_slot_version
from .data import BASE_OFFSET, LocationCategory, data, format_room_region_label, load_json_data, normalize_gba_rom_address
from .enemy_ability_data import ABILITY_SOURCES
from .enemy_ability_data import ABILITY_NAME_TO_ID
from .enemy_ability_data import ability_source_addr_to_key
from .enemy_ability_data import resolve_slot_gateable_abilities, runtime_ability_mask
from .generated_hub_switch_contract import HUB_SWITCH_RUNTIME_AP_BIT_BY_LOCATION_KEY
from .health import (
    MAXIMUM_HEALTH_DEFAULT,
    MINIMUM_HEALTH_DEFAULT,
    reconcile_health,
)
from .vitality import (VITALITY_ITEM_BITS, VITALITY_MASK, HEALTH_CONFIG_OFFSET, HEALTH_PROTOCOL_VERSION,
                       HEALTH_ROM_TITLE, VitalityPlan, decode_health_config, resolve_vitality_plan,
                       validate_health_protocol)
from .kirby_ap_payload.thumb_branch import is_thumb_bl_instruction
from .item_sanity import (
    GROUND_ITEM_BITFIELD_BYTES,
    GROUND_ITEM_STATE_MAGIC,
    GROUND_ITEM_STATE_SIZE,
    decode_ground_item_bitfield,
    encode_ground_item_bitfield,
)
from .items import ABILITY_UNLOCK_NAME_BY_ITEM_ID
from .ability_decay import (
    ABILITY_DECAY_DEFAULT_TIMER,
    ABILITY_DECAY_DEFAULT_TRANSITIONS,
    ABILITY_DECAY_MODE_OFF,
    ABILITY_DECAY_STATE_SIZE,
    decode_ability_decay_state,
    format_ability_decay_countdown,
    format_ability_decay_expired,
    format_ability_decay_pending,
)
from .amnesia import (
    AMNESIA_CLEAR_BOSS_EXEMPT,
    AMNESIA_CLEAR_DEATH,
    AMNESIA_CLEAR_EXPIRED,
    AMNESIA_STATE_SIZE,
    AmnesiaState,
    decode_amnesia_state,
    format_amnesia_seconds,
)
from .options import Goal
from .area_boss_goal import (
    AREA_BOSS_GOAL_CONFIG_ROM_OFFSET,
    area_boss_dark_mind_mode,
    area_boss_goal_satisfied,
    encode_area_boss_goal_config,
)
from .goal_reporting_data import (
    configured_area_boss_key,
    required_area_boss_count,
    required_goal_room_count,
)
from .client_types import KirbyAmBizHawkClientContext

if TYPE_CHECKING:
    from worlds._bizhawk.context import BizHawkClientContext
    from worlds.generic.shared_utils import NetworkItem


# Keep one diagnostic logger independent of the shared client's level.
# Archipelago's existing file, console and GUI handlers still handle the records.
_DIAGNOSTIC_LOGGER = logging.getLogger("Client").getChild("KirbyAMDiagnostics")
_DIAGNOSTIC_LOGGER.setLevel(logging.DEBUG)

_CHEST_RECOVERY_RECORDS = load_json_data("chest_recovery.json")["records"]

EXPECTED_ROM_GAME_CODE = DEFAULT_ROM_PROFILE.provenance.game_code.lower()
EXPECTED_ROM_MAKER_CODE = DEFAULT_ROM_PROFILE.provenance.maker_code
_SUPPORTED_ROM_MD5S_LOWER = frozenset(md5.lower() for md5 in supported_rom_md5s())
_SUPPORTED_ROM_CRC32S_LOWER = frozenset(
    profile.provenance.crc32.lower().zfill(8) for profile in all_rom_profiles()
)


def _is_unpatched_base_rom_hash(rom_hash: object) -> bool:
    if not isinstance(rom_hash, str):
        return False
    normalized = rom_hash.strip().lower()
    if normalized in _SUPPORTED_ROM_MD5S_LOWER:
        return True
    return 1 <= len(normalized) <= 8 and normalized.zfill(8) in _SUPPORTED_ROM_CRC32S_LOWER


_AUTH_TOKEN_SIZE = 16
_START_INVENTORY_HISTORY_BIT = 1 << 31
_BOSS_MIRROR_TABLE_PROBE_BYTES = 32
_AI_STATE_ADDR_WIDTH = 4
_AI_STATE_TUTORIAL = 100
_GOAL_STATE_DARK_MIND_CLEAR = 9999
_GOAL_STATE_FULL_CLEAR = 10000
_MAILBOX_ACK_TIMEOUT_FRAMES = 30
_MAILBOX_ACK_TIMEOUT_SECONDS = 1.0  # Fallback when frame_counter is stuck
_MAILBOX_ACK_RETRY_BACKOFF_SECONDS = 0.5
_MAILBOX_TIMEOUT_SUMMARY_EVERY = 5
_DELIVERY_BURST_MAX_ITEMS = 16
_DELIVERY_BURST_TIME_BUDGET_SECONDS = 0.15
_DELIVERY_BURST_MAX_STALL_FRAMES = 2
_DELIVERY_BURST_MAX_SUBFRAME_POLLS = 2
_DELIVERY_BURST_SUBFRAME_SLEEP_SECONDS = 0.017
_RAINBOW_ROUTE_AREA_KEY_ITEM_ID = data.item_key_to_id["AREA_KEY_1"]
_MAIN_HOOK_OFFSET = DEFAULT_ROM_PROFILE.hook_int("main_hook_offset")
_PAYLOAD_OFFSET = DEFAULT_ROM_PROFILE.linker.payload_legacy_offset
_EXTENSION_ROM_OFFSET = DEFAULT_ROM_PROFILE.linker.extension_offset
_OWNERSHIP_ADDR = DEFAULT_ROM_PROFILE.ewram_addr("world_props_progress_word")
_AI_STATE_CUTSCENE_THRESHOLD = 200
_AI_STATE_NORMAL = 300
_DEMO_PLAYBACK_FLAGS_ADDR_KEY = "demo_playback_flags_native"
_DEMO_PLAYBACK_ACTIVE_FLAG = 0x10
_POST_CLEAR_NON_GAMEPLAY_FLAGS = 0x70  # Demo, interactive credits, final demo sequence.
_DEMO_PLAYBACK_FLAGS_WIDTH = 4
_KIRBY_HP_ADDR_KEY = "kirby_hp_native"
_KIRBY_HP_READ_WIDTH = 1
# USA CreateKirby (0803E920) installs this task callback and a one-byte
# KirbyIdx payload. TaskDestroy replaces the callback before freeing it.
_KIRBY_TASK_CALLBACK = DEFAULT_ROM_PROFILE.thumb_fn("kirby_task_main")
_KIRBY_TASK_OFFSET_FROM_HP = 0xCC - 0x100
_KIRBY_ROOM_OFFSET_FROM_HP = 0x60 - 0x100
_KIRBY_MAX_HP_ADDR_KEY = "kirby_max_hp_native"
_KIRBY_MAX_HP_READ_WIDTH = 1
_KIRBY_VITALITY_COUNTER_ADDR_KEY = "kirby_vitality_counter_native"
_KIRBY_VITALITY_COUNTER_READ_WIDTH = 2
_MINOR_CHEST_EVENT_COUNTER_ADDR_KEY = "minor_chest_event_counter"
_MINOR_CHEST_EVENT_RING_BASE_ADDR_KEY = "minor_chest_event_ring_base"
_MINOR_CHEST_EVENT_RING_SLOT_COUNT = 8
_MINOR_CHEST_EVENT_RING_READ_WIDTH = _MINOR_CHEST_EVENT_RING_SLOT_COUNT * 4
_ROOM_VISIT_FLAGS_ADDR_KEY = "room_visit_flags_native"
_ROOM_VISIT_FLAGS_ENTRY_COUNT = 0x120
_ROOM_VISIT_FLAGS_BIT_MASK = 0x8000
_CURRENT_ROOM_ADDR_KEY = "current_room_native"
_ROOM_REGION_AREA_TOKEN_PATTERN = re.compile(r"^REGION_([A-Z_]+)/ROOM_[A-Z0-9_]+$")
_AREA_REGION_TOKEN_TO_AREA_ID: dict[str, int] = {
    "RAINBOW_ROUTE": 1,
    "MOONLIGHT_MANSION": 2,
    "CABBAGE_CAVERN": 3,
    "MUSTARD_MOUNTAIN": 4,
    "CARROT_CASTLE": 5,
    "OLIVE_OCEAN": 6,
    "PEPPERMINT_PALACE": 7,
    "RADISH_RUINS": 8,
    "CANDY_CONSTELLATION": 9,
}
# Issue #859 moves lever location authority out of the native wall-unlock bits.
# The ROM hook latches one bit per physical lever activation here; receiving a
# Lever Wall item may then set the native wall bit without creating a false check.
_LEVER_ACTIVATION_FLAGS_ADDR_KEY = "lever_activation_flags"
_STARTING_KIRBY_COLOR_REVALIDATE_TICKS = 4
# Revalidate every watcher tick so transport resets cannot leave a stale
# completely-random config window where statue pickups fall back to static table writes.
_ABILITY_RUNTIME_CONFIG_REVALIDATE_TICKS = 1
_CHALLENGE_RUNTIME_CONFIG_REVALIDATE_TICKS = 4
_OPTIONAL_UNSAFE_DELIVERY_COUNTERS = (
    ("shadow_kirby_encounters_native", "shadow_kirby_encounters"),
    ("mirra_encounters_native", "mirra_encounters"),
)
_SEND_NOTIFY_WINDOW_SECONDS = 2.0
_SEND_NOTIFY_MAX_PER_WINDOW = 5
_TRACKER_ROOM_KEY_PREFIX = "KirbyAM"
_LOCATION_ID_TO_LABEL: dict[int, str] = {
    loc.location_id: loc.label
    for loc in data.locations.values()
    if loc.location_id is not None
}
_ABILITY_ID_TO_NAME: dict[int, str] = {
    ability_id: ability_name
    for ability_name, ability_id in ABILITY_NAME_TO_ID.items()
}
_MAP_ITEM_LABEL_TO_AREA_ID: dict[str, int] = {
    "Rainbow Route - Map": 1,
    "Moonlight Mansion - Map": 2,
    "Cabbage Cavern - Map": 3,
    "Mustard Mountain - Map": 4,
    "Carrot Castle - Map": 5,
    "Olive Ocean - Map": 6,
    "Peppermint Palace - Map": 7,
    "Radish Ruins - Map": 8,
    "Candy Constellation - Map": 9,
}
_MAP_ITEM_ID_TO_AREA_ID: dict[int, int] = {
    item.item_id: _MAP_ITEM_LABEL_TO_AREA_ID[item.label]
    for item in data.items.values()
    if item.label in _MAP_ITEM_LABEL_TO_AREA_ID
}
_AREA_KEY_ITEM_ID_TO_AREA_ID: dict[int, int] = {
    item.item_id: AREA_KEY_AREA_ID_BY_LABEL[item.label]
    for item in data.items.values()
    if item.item_id is not None and item.label in AREA_KEY_AREA_ID_BY_LABEL
}


def _build_shard_item_id_to_bit() -> dict[int, int]:
    """Map Mirror Shard item IDs to the bit index of their corresponding boss defeat."""
    mapping: dict[int, int] = {}
    for item_key, item_id in data.item_key_to_id.items():
        if not item_key.startswith("SHARD_"):
            continue
        item = data.items.get(item_id)
        if item is None or "Shards" not in item.tags:
            continue
        boss_loc = data.locations.get(f"BOSS_DEFEAT_{item_key.removeprefix('SHARD_')}")
        if boss_loc is None or boss_loc.bit_index is None:
            continue
        mapping[item_id] = boss_loc.bit_index
    return mapping


_SHARD_ITEM_ID_TO_BIT: dict[int, int] = _build_shard_item_id_to_bit()
_HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX: dict[int, int] = {
    item.item_id: item.item_id - (BASE_OFFSET + 400)
    for item in data.items.values()
    if item.item_id is not None and "HubConnections" in item.tags
}
_TRAP_ITEM_IDS: frozenset[int] = frozenset(
    item.item_id
    for item in data.items.values()
    if type(item.classification).trap in item.classification and item.item_id is not None
)
# Historical pre-v2 Hub drafts reused some IDs now assigned to Area Keys.
_MAILBOX_DEFERRAL_ITEM_IDS = frozenset(data.item_key_to_id[key] for key in (
    "TRAP_HUB_TELEPORT",
    "INVINCIBILITY_CANDY",
    "BATTERY",
    "HUB_CONNECTION_STARTING_MIRROR",
))
_NON_REDELIVERABLE_ITEM_IDS = TRANSIENT_ITEM_IDS
_TRAP_HEALTH_DOWN_ITEM_ID = data.item_key_to_id["TRAP_HEALTH_DOWN"]
_TRAP_BOMB_ITEM_ID = data.item_key_to_id["TRAP_BOMB"]
_TRAP_BATTERY_DRAIN_ITEM_ID = data.item_key_to_id["TRAP_BATTERY_DRAIN"]
_link_monotonic = time.monotonic
_ROOM_PROPS_ROM_BASE = DEFAULT_ROM_PROFILE.table_offset("room_props_offset")
_ROOM_PROPS_STRIDE = 0x28  # sizeof(struct RoomProps)
_ROOM_PROPS_DOORS_IDX_OFFSET = 0x24  # offsetof(struct RoomProps, doorsIdx)
_ROOM_UPDATE_BOUNCE_TYPE = "RoomUpdate"
_MANAGED_NATIVE_MAP_BITMASK = 0
for area_id in _MAP_ITEM_ID_TO_AREA_ID.values():
    _MANAGED_NATIVE_MAP_BITMASK |= 1 << area_id
_MANAGED_AREA_KEY_BITMASK = 0
for area_id in _AREA_KEY_ITEM_ID_TO_AREA_ID.values():
    _MANAGED_AREA_KEY_BITMASK |= 1 << area_id
_MANAGED_NATIVE_SHARD_BITMASK = 0
for shard_bit in _SHARD_ITEM_ID_TO_BIT.values():
    _MANAGED_NATIVE_SHARD_BITMASK |= 1 << shard_bit
_ABILITY_SOURCE_ADDR_TO_KEY: dict[int, str] = {
    address: source.key
    for source in ABILITY_SOURCES
    for address in source.addresses
}
_ABILITY_REROLL_SOURCE_KIND_TO_LABEL: dict[int, str] = {
    0: "UNSPECIFIED",
    1: "OBJECT2_TYPE",
    2: "NULL_SOURCE_PTR",
    3: "NON_EWRAM_SOURCE_PTR",
    4: "ABILITY_STATUE",
}
_GAME_OPTION_SLOT_DATA_KEYS: tuple[str, ...] = (
    "goal",
    "configured_area_boss",
    "required_area_bosses",
    "require_dark_mind",
    "skip_to_dark_mind_eye",
    "required_goal_rooms",
    "shards",
    "start_with_all_maps",
    "retain_ability_on_hit",
    "starting_kirby_color",
    "starting_kirby_color_key",
    "starting_kirby_color_source",
    "player_kirby_palette_count",
    "starting_kirby_color_randomize_on_room_transition",
    "starting_kirby_color_randomize_on_hit",
    "starting_kirby_color_randomize_on_death",
    "no_extra_lives",
    "ability_gating",
    "gate_master_ability",
    "enable_traps",
    "trap_fill_percentage",
    "enemy_health_multiplier",
    "minimum_health",
    "maximum_health",
    "death_link",
    "damage_link",
    "energy_link",
    "knockback_link",
    "ability_randomization_mode",
    "ability_randomization_boss_spawns",
    "ability_randomization_minibosses",
    "ability_randomization_passive_enemies",
    "ability_randomization_no_ability_weight",
    "ability_randomization_statues",
    "room_sanity",
    "item_sanity",
    "experimental_room_transition_randomization",
    "experimental_room_transition_hub_mirrors",
    "experimental_room_transition_bosses",
    "experimental_room_transition_warp_stars",
    "experimental_room_transition_cannons",
)


_REGENERATE_SEED_MESSAGE = REGENERATE_SEED_MESSAGE


def _slot_vitality_plan(slot: dict[str, Any]) -> VitalityPlan:
    return resolve_vitality_plan(
        slot.get("minimum_health", MINIMUM_HEALTH_DEFAULT),
        slot.get("maximum_health", MAXIMUM_HEALTH_DEFAULT),
    )


def _current_seed_slot(slot: object, *, active_ids: set[int] | None = None) -> bool:
    """Recognize slot contracts the current producer always exports."""
    from .tracker import (
        SEED_PROTOCOL_VERSIONS, validate_seed_enemy_source_policy, validate_seed_start_contract,
        validate_tracker_option_binding,
    )

    if not isinstance(slot, dict):
        return False
    if ("shared_save_protocol_version" in slot
            or any(type(slot.get(key)) is not int or slot[key] != version for key, version in SEED_PROTOCOL_VERSIONS.items())):
        return False
    if (type(slot.get("goal")) is not int or slot["goal"] not in Goal.name_lookup
            or type(slot.get("require_dark_mind")) is not bool
            or type(slot.get("required_goal_rooms")) is not int
            or not 1 <= slot["required_goal_rooms"] <= 16
            or type(slot.get("area_keys")) is not bool
            or type(slot.get("starting_area_key_bitfield")) is not int
            or not 0 <= slot["starting_area_key_bitfield"] <= _MANAGED_AREA_KEY_BITMASK
            or slot["starting_area_key_bitfield"] & ~_MANAGED_AREA_KEY_BITMASK):
        return False
    try:
        # Reject invalid or missing canonical bounds before starting gameplay.
        resolve_vitality_plan(slot.get("minimum_health"), slot.get("maximum_health"))
        tracker = slot.get("tracker")
        if "tracker" in slot:
            options = tracker.get("options") if isinstance(tracker, dict) else None
            if not isinstance(options, dict):
                return False
            validate_tracker_option_binding(slot, options, active_ids=active_ids)
        validate_seed_enemy_source_policy(slot)
        validate_seed_start_contract(slot, tracker)
    except ValueError:
        return False
    return True


_acknowledged_area_boss_count = acknowledged_area_boss_count
_acknowledged_goal_game_count = acknowledged_goal_game_count


def _build_kirbyam_command_processor(base_command_processor: type) -> type:
    """Build wrapped command processor delegating to :mod:`.client_commands`."""
    return build_kirbyam_command_processor(base_command_processor, client_cls=KirbyAmClient)


def _patch_kirbyam_command_processor(base_command_processor: type) -> type:
    return patch_kirbyam_command_processor(base_command_processor, client_cls=KirbyAmClient)


def _is_exact_minor_chest_location(loc) -> bool:
    return getattr(loc, "source_rom_offset", None) is not None


class KirbyAmClient(BizHawkClient):
    """Archipelago BizHawk/mGBA client handling KirbyAM ROM validation, polling, and delivery."""

    game = "Kirby & The Amazing Mirror"
    system = "GBA"
    patch_suffix = ".apkirbyam"

    _rom_profile = session_field("rom_profile")
    _health_rom_auth = session_field("health_rom_auth")
    _last_health_protocol_error = session_field("last_health_protocol_error")
    _connected_slot_rejected = session_field("connected_slot_rejected")
    _curated_color_rom_confirmed = session_field("curated_color_rom_confirmed")
    _full_completion_reported_scope = session_field("full_completion_reported_scope")
    _dark_mind_ready_notified_scope = session_field("dark_mind_ready_notified_scope")
    _observed_area_boss_defeats = session_field("observed_area_boss_defeats")
    _unsupported_start_cursor_warned = session_field("unsupported_start_cursor_warned")
    _ram_state_loaded = session_field("ram_state_loaded")
    _goal_reported = session_field("goal_reported")
    _native_goal_signal_seen = session_field("native_goal_signal_seen")
    _goal_target_trace_logged = session_field("goal_target_trace_logged")
    _last_runtime_gate_reason = session_field("last_runtime_gate_reason")
    _watcher_server_ready = session_field("watcher_server_ready")
    _last_runtime_poll = session_field("last_runtime_poll")
    _watcher_requires_bizhawk_resync = session_field("watcher_requires_bizhawk_resync")
    _last_watcher_transport_error = session_field("last_watcher_transport_error")
    _received_item_history = session_field("received_item_history")
    _hub_connection_unknown_mask_socket = session_field("hub_connection_unknown_mask_socket")
    _logged_slot_metadata_signature = session_field("logged_slot_metadata_signature")
    _notification_settings_loaded = session_field("notification_settings_loaded")
    _receive_notifications_enabled = session_field("receive_notifications_enabled")
    _send_notifications_enabled = session_field("send_notifications_enabled")
    _notified_receive_indices = session_field("notified_receive_indices")
    _acknowledged_non_redeliverable_indices = session_field("acknowledged_non_redeliverable_indices")
    _notified_send_keys = session_field("notified_send_keys")
    _send_notify_window_start = session_field("send_notify_window_start")
    _send_notify_window_count = session_field("send_notify_window_count")
    _send_notify_window_suppressed = session_field("send_notify_window_suppressed")
    _death_link_enabled = session_field("death_link_enabled")
    _incoming_death_link_pending = session_field("incoming_death_link_pending")
    _received_death_links = session_field("received_death_links")
    _sent_death_links = session_field("sent_death_links")
    _death_link_event_session = session_field("death_link_event_session")
    _last_local_alive_state = session_field("last_local_alive_state")
    _suppress_next_local_death_send = session_field("suppress_next_local_death_send")
    _debug_logging_enabled = session_field("debug_logging_enabled")

    _delivered_item_index = delivery_field("delivered_item_index")
    _delivery_counter_offset = delivery_field("delivery_counter_offset")
    _last_rom_received_count = delivery_field("last_rom_received_count")
    _delivery_pending = delivery_field("delivery_pending")
    _delivery_pending_frame = delivery_field("delivery_pending_frame")
    _delivery_pending_time = delivery_field("delivery_pending_time")
    _delivery_pending_item_index = delivery_field("delivery_pending_item_index")
    _receipt_offer_count = delivery_field("receipt_offer_count")
    _progress_receipt_fence = delivery_field("progress_receipt_fence")
    _delivery_timeout_streak = delivery_field("delivery_timeout_streak")
    _delivery_retry_not_before = delivery_field("delivery_retry_not_before")
    _delivery_payload_stall_warned = delivery_field("delivery_payload_stall_warned")
    _max_delivered_item_index_seen = delivery_field("max_delivered_item_index_seen")
    _last_hook_heartbeat = delivery_field("last_hook_heartbeat")
    _hook_heartbeat_stale_ticks = delivery_field("hook_heartbeat_stale_ticks")
    _delivery_counter_ahead_fallback_active = delivery_field("delivery_counter_ahead_fallback_active")
    _delivery_counter_ahead_resume_logged = delivery_field("delivery_counter_ahead_resume_logged")
    _cursor_ready_poll = delivery_field("cursor_ready_poll")
    _delivery_burst_active = delivery_field("delivery_burst_active")
    _cached_delivered_map_bits = delivery_field("cached_delivered_map_bits")
    _cached_map_bits_index = delivery_field("cached_map_bits_index")
    _cached_map_bits_items_len = delivery_field("cached_map_bits_items_len")
    _cached_delivered_shard_bits = delivery_field("cached_delivered_shard_bits")
    _cached_shard_bits_index = delivery_field("cached_shard_bits_index")
    _cached_shard_bits_items_len = delivery_field("cached_shard_bits_items_len")
    _cached_delivered_area_key_bits = delivery_field("cached_delivered_area_key_bits")
    _cached_area_key_bits_index = delivery_field("cached_area_key_bits_index")
    _cached_area_key_bits_items_len = delivery_field("cached_area_key_bits_items_len")
    _delivery_timeout_total = delivery_field("delivery_timeout_total")
    _delivery_timeout_last_reason = delivery_field("delivery_timeout_last_reason")
    _deferred_candy_indices = delivery_field("deferred_candy_indices")
    _deferred_candy_logged_indices = delivery_field("deferred_candy_logged_indices")

    _last_minor_chest_event_counter = poll_field("last_minor_chest_event_counter")
    _pending_minor_chest_locations = poll_field("pending_minor_chest_locations")
    _minor_chest_session_key = poll_field("minor_chest_session_key")
    _logged_unknown_minor_chest_source_ptrs = poll_field("logged_unknown_minor_chest_source_ptrs")
    _last_boss_probe_snapshot = poll_field("last_boss_probe_snapshot")
    _boss_probe_stream_marker = poll_field("boss_probe_stream_marker")
    _last_shard_poll_log = poll_field("last_shard_poll_log")
    _last_boss_poll_log = poll_field("last_boss_poll_log")
    _last_major_chest_poll_log = poll_field("last_major_chest_poll_log")
    _last_vitality_chest_poll_log = poll_field("last_vitality_chest_poll_log")
    _last_sound_player_chest_poll_log = poll_field("last_sound_player_chest_poll_log")
    _last_hub_switch_poll_log = poll_field("last_hub_switch_poll_log")
    _last_lever_poll_log = poll_field("last_lever_poll_log")
    _lever_checked_session = poll_field("lever_checked_session")
    _hub_switch_baseline_mask = poll_field("hub_switch_baseline_mask")
    _hub_switch_session_initialized = poll_field("hub_switch_session_initialized")
    _hub_switch_stream_marker = poll_field("hub_switch_stream_marker")
    _last_room_sanity_poll_log = poll_field("last_room_sanity_poll_log")
    _last_area_visit_poll_log = poll_field("last_area_visit_poll_log")
    _transition_notice_last_at = poll_field("transition_notice_last_at")
    _last_native_room_id = poll_field("last_native_room_id")
    _last_sent_room_update_native_room_id = poll_field("last_sent_room_update_native_room_id")
    _room_transition_color_last_native_room_id = poll_field("room_transition_color_last_native_room_id")
    _current_room_key = poll_field("current_room_key")
    _last_room_region_key = poll_field("last_room_region_key")
    _discovered_transitions_key = poll_field("discovered_transitions_key")
    _discovered_transitions = poll_field("discovered_transitions")
    _discovered_transitions_synced_key = poll_field("discovered_transitions_synced_key")
    _discovered_transitions_pending = poll_field("discovered_transitions_pending")
    _recent_portal_transition_events = poll_field("recent_portal_transition_events")
    _valid_transition_pairs = poll_field("valid_transition_pairs")
    _valid_transition_pairs_slot_id = poll_field("valid_transition_pairs_slot_id")
    _cached_room_visit_flags_view = poll_field("cached_room_visit_flags_view")
    _unsafe_delivery_probe_stream_marker = poll_field("unsafe_delivery_probe_stream_marker")
    _last_unsafe_delivery_counter_values = poll_field("last_unsafe_delivery_counter_values")
    _last_logged_ai_state = poll_field("last_logged_ai_state")
    _last_logged_demo_flags = poll_field("last_logged_demo_flags")
    _boss_shard_debug_window_active = poll_field("boss_shard_debug_window_active")
    _last_ability_runtime_config_signature = poll_field("last_ability_runtime_config_signature")
    _ability_runtime_config_revalidate_counter = poll_field("ability_runtime_config_revalidate_counter")
    _last_ability_reroll_event_counter = poll_field("last_ability_reroll_event_counter")
    _last_transition_event_counter = poll_field("last_transition_event_counter")
    _ground_item_session_key = poll_field("ground_item_session_key")
    _last_ground_item_poll_log = poll_field("last_ground_item_poll_log")
    _last_ground_item_event_nonce = poll_field("last_ground_item_event_nonce")
    _last_ground_item_synced_bytes = poll_field("last_ground_item_synced_bytes")
    _ability_decay_last_event_counter = poll_field("ability_decay_last_event_counter")
    _ability_decay_last_warning_key = poll_field("ability_decay_last_warning_key")
    _ability_decay_last_pending_key = poll_field("ability_decay_last_pending_key")
    _amnesia_last_trigger_count = poll_field("amnesia_last_trigger_count")
    _amnesia_last_blocked_count = poll_field("amnesia_last_blocked_count")
    _amnesia_last_clear_count = poll_field("amnesia_last_clear_count")
    _amnesia_last_warning_stage = poll_field("amnesia_last_warning_stage")
    _amnesia_last_epoch = poll_field("amnesia_last_epoch")
    _starting_kirby_color_synced_id = poll_field("starting_kirby_color_synced_id")
    _starting_kirby_color_logged_signature = poll_field("starting_kirby_color_logged_signature")
    _starting_kirby_color_revalidate_counter = poll_field("starting_kirby_color_revalidate_counter")
    _player_palette_rom_confirmed = poll_field("player_palette_rom_confirmed")
    _master_gate_rom_confirmed = poll_field("master_gate_rom_confirmed")
    _color_trigger_prev_hp = poll_field("color_trigger_prev_hp")
    _color_trigger_was_dead = poll_field("color_trigger_was_dead")
    _last_challenge_runtime_config_signature = poll_field("last_challenge_runtime_config_signature")
    _challenge_runtime_config_revalidate_counter = poll_field("challenge_runtime_config_revalidate_counter")

    def _reset_item_delivery_state(self) -> None:
        self._delivery = ClientDeliveryState()

    def initialize_client(self) -> None:
        """Reset per-session state containers and precompute location/bitfield lookup tables."""
        old_journal = getattr(self, "_receipt_journal", None)
        if old_journal is not None:
            old_journal.close()
        self._session = ClientSessionState()
        self._delivery = ClientDeliveryState()
        self._poll = ClientPollState()
        self._receipt_journal = None
        self._receipt_scope = None
        self._receipt_sounds = ReceiptSounds()
        self._receipt_visuals = ReceiptVisuals()
        self._receipt_active = None
        self._receipt_blocked = None
        self._receipt_resolution = None
        self._receipt_error = None

        # Deterministic location ordering
        self._all_location_ids_sorted: list[int] = [
            loc.location_id for loc in sorted(data.locations.values(), key=lambda l: l.location_id)
        ]
        self._non_goal_location_ids_sorted = [
            loc.location_id for loc in sorted(data.locations.values(), key=lambda loc: loc.location_id)
            if loc.category != LocationCategory.GOAL
        ]
        # Boss defeat bitfield -> location IDs (BOSS_DEFEAT category; polled from boss_defeat_flags)
        self._boss_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.BOSS_DEFEAT)
        self._boss_location_ids_all: set[int] = {
            location_id
            for location_ids in self._boss_location_ids_by_bit.values()
            for location_id in location_ids
        }

        # Map chest bitfield -> location IDs (MAP_CHEST category; polled from major_chest_flags)
        # Bit N corresponds to area ID N in enum AreaId (e.g. bit 3 = AREA_CABBAGE_CAVERN).
        self._major_chest_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.MAP_CHEST)

        # Exact events provide prompt checks; audited saved flags provide recovery.
        self._minor_chest_location_id_by_source_ptr = self._build_minor_chest_source_ptr_map()
        exact_event_minor_count = sum(
            1
            for loc in data.locations.values()
            if loc.category == LocationCategory.MINOR_CHEST and _is_exact_minor_chest_location(loc)
        )
        if exact_event_minor_count:
            self._log_verbose(
                "info",
                "KirbyAM: %s exact-source minor chest checks active; event-ring checks have audited native-save recovery.",
                exact_event_minor_count,
            )
        self._saved_chest_location_by_flag = {
            row["flag"]: data.locations[row["location_key"]].location_id
            for row in _CHEST_RECOVERY_RECORDS if row["location_key"] is not None
        }

        # Vitality chest bitfield -> location IDs (VITALITY_CHEST category; dedicated transport register)
        self._vitality_chest_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.VITALITY_CHEST)

        # Sound Player chest bitfield -> location IDs (SOUND_PLAYER_CHEST category).
        self._sound_player_chest_location_ids_by_bit = self._build_location_ids_by_bit(
            LocationCategory.SOUND_PLAYER_CHEST
        )

        # Decode the ROM's physical-switch bits, not the catalog indices.
        # Keep the persisted ROM bits and Archipelago location IDs unchanged.
        self._hub_switch_location_ids_by_bit = {}
        for location_key, runtime_bit in HUB_SWITCH_RUNTIME_AP_BIT_BY_LOCATION_KEY.items():
            location_id = data.locations[location_key].location_id
            self._hub_switch_location_ids_by_bit[runtime_bit] = [location_id]
        self._hub_switch_location_ids_all: set[int] = {
            location_id
            for location_ids in self._hub_switch_location_ids_by_bit.values()
            for location_id in location_ids
        }

        # Physical lever activation transport bit -> location IDs (Issues #850/#859).
        self._lever_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.LEVER)

        # Room-sanity bitfield index (doorsIdx) -> location IDs.
        self._room_sanity_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.ROOM_SANITY)
        self._ground_item_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.GROUND_ITEM)
        self._core_landmark_location_ids_by_bit = self._build_location_ids_by_bit(
            LocationCategory.ROOM_SANITY,
            lambda location: "CoreLandmark" in getattr(location, "tags", ()),
        )

        # Area-first-visit location map keyed by area id (1..9).
        self._area_visit_location_ids_by_area_id = self._build_location_ids_by_bit(LocationCategory.AREA_VISIT)
        self._area_visit_area_ids_sorted: list[int] = sorted(self._area_visit_location_ids_by_area_id.keys())

        # Room entry logging (always file-only via NoStream=True).
        self._room_transition_color_rng = random.Random()
        room_label_lookup, room_region_key_lookup, room_area_lookup, boss_room_lookup = self._build_room_metadata_maps()
        self._room_label_by_doors_idx: dict[int, str] = room_label_lookup
        self._room_region_key_by_doors_idx: dict[int, str] = room_region_key_lookup
        self._room_area_id_by_doors_idx: dict[int, int] = room_area_lookup
        self._boss_location_ids_by_room_region: dict[str, list[int]] = boss_room_lookup

        self._death_link_flavor_templates: list[str] = self._load_death_link_flavor_templates()

    @staticmethod
    def _server_session_ready(ctx: "BizHawkClientContext") -> bool:
        """Require this socket's accepted Connected packet, not a local ROM token."""
        return runtime.admitted_slot(ctx) is not None

    @staticmethod
    def _synced_server_checks(ctx: "BizHawkClientContext") -> set[int] | None:
        """Use server acknowledgements, never local pending checks or slot catalog guesses."""
        if not KirbyAmClient._server_session_ready(ctx):
            return None
        checked = getattr(ctx, "checked_locations", None)
        missing = getattr(ctx, "missing_locations", None)
        active = getattr(ctx, "server_locations", None)
        if (not isinstance(checked, set) or not isinstance(missing, set) or not isinstance(active, set)
                or not active or checked & missing or (checked | missing) != active):
            return None
        return checked

    @staticmethod
    def _slot_location_id_set(ctx: "BizHawkClientContext") -> set[int] | None:
        """Return active slot location IDs from slot_data when available."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return None
        slot_locations = slot_data.get("locations")
        if not isinstance(slot_locations, dict):
            return None

        ids: set[int] = set()
        for location_meta in slot_locations.values():
            if not isinstance(location_meta, dict):
                continue
            location_id = location_meta.get("location_id")
            if isinstance(location_id, int):
                ids.add(location_id)
        return ids

    @staticmethod
    def _active_location_id_set(ctx: "BizHawkClientContext") -> set[int] | None:
        """Return active location IDs from server state, falling back to slot_data metadata."""
        server_locations = getattr(ctx, "server_locations", None)
        if isinstance(server_locations, set):
            return {location_id for location_id in server_locations if isinstance(location_id, int)}

        missing_locations = getattr(ctx, "missing_locations", None)
        checked_locations = getattr(ctx, "checked_locations", None)
        if isinstance(missing_locations, set) and isinstance(checked_locations, set):
            combined = missing_locations | checked_locations
            return {location_id for location_id in combined if isinstance(location_id, int)}

        return KirbyAmClient._slot_location_id_set(ctx)

    def _log_notify(self, level: str, msg: str, *args: object, **kwargs: object) -> None:
        """
        Level 1 (Notify): AP client output + log file, paired with BizHawk popup at call sites.
        Use for critical player-facing events requiring immediate attention.
        """
        logger_obj = self._get_logger()
        logger_func = getattr(logger_obj, level, logger_obj.info)
        logger_func(msg, *args, **kwargs)
        # Note: BizHawk popup dispatch happens at call sites to allow for async handling.

    def _log_client(self, level: str, msg: str, *args: object, **kwargs: object) -> None:
        """
        Level 2 (Client): AP client output + log file (no popup).
        Use for important non-critical info and diagnostics.
        """
        logger_obj = self._get_logger()
        logger_func = getattr(logger_obj, level, logger_obj.info)
        logger_func(msg, *args, **kwargs)

    def _log_verbose(self, level: str, msg: str, *args: object, **kwargs: object) -> None:
        """
        Level 3 (Verbose): Log file only (never emitted to AP client output).
        Routine traces do not require a global DEBUG level. Additional emulator
        probes still follow the debug setting so normal polling does not change.
        """
        logger_func = getattr(_DIAGNOSTIC_LOGGER, level, _DIAGNOSTIC_LOGGER.info)
        extra = dict(kwargs.pop("extra", {}))
        extra["NoStream"] = True
        # Keep verbose diagnostics out of the live GUI log panel as well.
        extra["skip_gui"] = True
        kwargs["extra"] = extra
        logger_func(msg, *args, **kwargs)

    @staticmethod
    def _get_logger() -> logging.Logger:
        # Late import avoids world-load circular imports and keeps tests that patch
        # CommonClient.logger observing calls from these helper methods.
        from CommonClient import logger as common_logger

        return common_logger

    @staticmethod
    def _build_location_ids_by_bit(
        category: LocationCategory,
        include_predicate: Callable[[object], bool] | None = None,
    ) -> dict[int, list[int]]:
        """Build a bit-index map for locations in the requested category."""
        result: dict[int, list[int]] = {}
        for loc in data.locations.values():
            if loc.bit_index is None or loc.category != category:
                continue
            if include_predicate is not None and not include_predicate(loc):
                continue
            result.setdefault(loc.bit_index, []).append(loc.location_id)
        return result

    @staticmethod
    def _build_room_metadata_maps() -> "tuple[dict[int, str], dict[int, str], dict[int, int], dict[str, list[int]]]":
        """Build runtime lookups from the shared authored physical room catalog."""
        room_label_result: dict[int, str] = {}
        room_region_result: dict[int, str] = {}
        room_area_result: dict[int, int] = {}
        boss_room_result: dict[str, list[int]] = {}
        for loc_meta in data.locations.values():
            if loc_meta.category != LocationCategory.BOSS_DEFEAT:
                continue
            if loc_meta.parent_region not in data.authored_rooms:
                continue
            boss_room_result.setdefault(loc_meta.parent_region, []).append(loc_meta.location_id)
        for location_ids in boss_room_result.values():
            location_ids.sort()

        for region_key, room in data.authored_rooms.items():
            # ROM indices also identify physical rooms without an enabled check.
            doors_idx = room.visit_bit_index
            if doors_idx is None:
                continue
            room_label_result[doors_idx] = format_room_region_label(region_key)
            room_region_result[doors_idx] = region_key

            match = _ROOM_REGION_AREA_TOKEN_PATTERN.match(region_key)
            if match is not None:
                area_id = _AREA_REGION_TOKEN_TO_AREA_ID.get(match.group(1))
                if area_id is not None:
                    room_area_result[doors_idx] = area_id

        return room_label_result, room_region_result, room_area_result, boss_room_result

    def _reset_reconnect_transient_state(self) -> None:
        """Reset transient watcher diagnostics/probes so reconnect starts from clean baselines."""
        # Incoming events belong to the authenticated slot, not an emulator
        # transport baseline. Clearing one here would also lose its replay.
        if (session := getattr(self, "_session", None)) is not None:
            session.reset_reconnect_baselines()
        if (delivery := getattr(self, "_delivery", None)) is not None:
            delivery.reset_reconnect_baselines()
        if (poll := getattr(self, "_poll", None)) is not None:
            poll.reset_reconnect_baselines()

    def _build_minor_chest_source_ptr_map(self) -> dict[int, int]:
        """Map exact normalized ROM source offsets to active minor-chest IDs."""
        source_ptr_map: dict[int, int] = {}
        for loc in data.locations.values():
            if loc.category != LocationCategory.MINOR_CHEST or loc.source_rom_offset is None:
                continue
            source_ptr = normalize_gba_rom_address(loc.source_rom_offset)
            if source_ptr in source_ptr_map:
                raise ValueError(
                    "KirbyAM minor chest source pointer is mapped more than once: "
                    f"0x{source_ptr:08X}"
                )
            source_ptr_map[source_ptr] = loc.location_id
        return source_ptr_map

    async def _get_room_visit_flags_view(self, ctx: KirbyAmBizHawkClientContext) -> memoryview | None:
        """Read gVisitedDoors once per watcher tick and return a shared memory view."""
        if self._cached_room_visit_flags_view is not None:
            return self._cached_room_visit_flags_view

        room_visit_addr = self._native_addr(_ROOM_VISIT_FLAGS_ADDR_KEY)
        if room_visit_addr is None:
            return None

        read_width = _ROOM_VISIT_FLAGS_ENTRY_COUNT * 2
        raw = (await runtime.read(ctx.bizhawk_ctx, [(room_visit_addr, read_width, "System Bus")]))[0]

        if len(raw) != read_width:
            self._log_verbose(
                "warning",
                "KirbyAM: visited-door poll expected %s bytes from gVisitedDoors, got %s; skipping tick",
                read_width,
                len(raw),
            )
            return None

        self._cached_room_visit_flags_view = memoryview(raw)
        return self._cached_room_visit_flags_view

    def _no_extra_lives_enabled(self, ctx: "BizHawkClientContext") -> bool:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return False
        return self._coerce_bool(slot_data.get("no_extra_lives", False), False)

    @staticmethod
    def _is_trap_item(item_id: int) -> bool:
        """Return True if item_id is a trap item."""
        return item_id in _TRAP_ITEM_IDS

    @staticmethod
    def _is_non_redeliverable_item(item_id: int) -> bool:
        """Return True for items that should never be replayed after reload."""
        return item_id in _NON_REDELIVERABLE_ITEM_IDS

    def _record_acknowledged_non_redeliverable_index(self, ctx: "BizHawkClientContext", delivered_index: int) -> None:
        if delivered_index < 0 or delivered_index >= len(ctx.items_received):
            return

        item_fields = self._extract_delivery_item_fields(ctx.items_received[delivered_index])
        if item_fields is None:
            return

        item_id, _player_id = item_fields
        if self._is_non_redeliverable_item(item_id):
            self._acknowledged_non_redeliverable_indices.add(delivered_index)

    def _is_acknowledged_non_redeliverable_index(self, ctx: "BizHawkClientContext", delivered_index: int) -> bool:
        if delivered_index not in self._acknowledged_non_redeliverable_indices:
            return False
        if delivered_index < 0 or delivered_index >= len(ctx.items_received):
            return False

        item_fields = self._extract_delivery_item_fields(ctx.items_received[delivered_index])
        if item_fields is None:
            return False

        item_id, _player_id = item_fields
        return self._is_non_redeliverable_item(item_id)

    def _start_with_all_maps_enabled(self, ctx: "BizHawkClientContext") -> bool:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return False
        return self._coerce_bool(slot_data.get("start_with_all_maps", False), False)

    def _ap_owned_native_map_bits(self, ctx: "BizHawkClientContext") -> int:
        delivered_items = getattr(ctx, "items_received", ())
        delivered_count = min(self._delivered_item_index, len(delivered_items))

        # Rebuild cache on reconnect rewinds or when the received-item list shrinks.
        if (
            self._cached_map_bits_index > delivered_count
            or self._cached_map_bits_items_len > len(delivered_items)
        ):
            self._cached_delivered_map_bits = 0
            self._cached_map_bits_index = 0

        # Apply only newly delivered entries so per-tick reconciliation stays O(1) after catch-up.
        for item_index in range(self._cached_map_bits_index, delivered_count):
            item_fields = self._extract_delivery_item_fields(delivered_items[item_index])
            if item_fields is None:
                continue
            item_id, _player_id = item_fields
            area_id = _MAP_ITEM_ID_TO_AREA_ID.get(item_id)
            if area_id is not None:
                self._cached_delivered_map_bits |= 1 << area_id

        self._cached_map_bits_index = delivered_count
        self._cached_map_bits_items_len = len(delivered_items)

        owned_bits = self._cached_delivered_map_bits
        if self._start_with_all_maps_enabled(ctx):
            owned_bits |= _MANAGED_NATIVE_MAP_BITMASK
        return owned_bits

    def _ap_owned_native_shard_bits(self, ctx: "BizHawkClientContext") -> int:
        delivered_items = getattr(ctx, "items_received", ())
        delivered_count = min(self._delivered_item_index, len(delivered_items))

        # Rebuild cache on reconnect rewinds or when the received-item list shrinks.
        if (
            self._cached_shard_bits_index > delivered_count
            or self._cached_shard_bits_items_len > len(delivered_items)
        ):
            self._cached_delivered_shard_bits = 0
            self._cached_shard_bits_index = 0

        for item_index in range(self._cached_shard_bits_index, delivered_count):
            item_fields = self._extract_delivery_item_fields(delivered_items[item_index])
            if item_fields is None:
                continue
            item_id, _player_id = item_fields
            shard_bit = _SHARD_ITEM_ID_TO_BIT.get(item_id)
            if shard_bit is not None:
                self._cached_delivered_shard_bits |= 1 << shard_bit

        self._cached_shard_bits_index = delivered_count
        self._cached_shard_bits_items_len = len(delivered_items)
        return self._cached_delivered_shard_bits & _MANAGED_NATIVE_SHARD_BITMASK

    def _area_keys_enabled(self, ctx: "BizHawkClientContext") -> bool:
        """Read the explicit Area Key option from an admitted slot."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return True
        return self._coerce_bool(slot_data.get("area_keys", False), False)

    def _combine_area_keys_and_hub_connections_enabled(self, ctx: "BizHawkClientContext") -> bool:
        """Return True when this slot combines Areas 2-9 Area Keys with their Hub Connections."""
        if not self._area_keys_enabled(ctx):
            return False
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return False
        return self._coerce_bool(slot_data.get("combine_area_keys_and_hub_connections", False), False)

    def _effective_battery_capacity(self, ctx: "BizHawkClientContext") -> int:
        """Return the current cell phone battery maximum charge capacity (0..3)."""
        del ctx
        return int(getattr(self._session, "energy_link_battery_capacity", 0))

    def _starting_area_key_bits(self, ctx: "BizHawkClientContext") -> int:
        if not self._area_keys_enabled(ctx):
            return 0
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return 0

        starting_bits = self._coerce_u32(slot_data.get("starting_area_key_bitfield", 0))
        if starting_bits is None:
            return 0
        return starting_bits & _MANAGED_AREA_KEY_BITMASK

    def _ap_owned_area_key_bits(self, ctx: "BizHawkClientContext") -> int:
        """Return the exact Area Key mask confirmed as delivered to this client.

        ``items_received`` already represents items received by the local slot, so
        ``NetworkItem.player`` is the sender and must not affect ownership. Only the
        prefix acknowledged by the ROM delivery cursor is authoritative; queued
        entries later in the list do not unlock mirrors early.
        """
        if not self._area_keys_enabled(ctx):
            # An older save or reconnect must not resurrect ownership when the
            # seed has disabled Area Keys. The immutable ROM option bypasses
            # their gates independently, including before client connection.
            self._cached_delivered_area_key_bits = 0
            self._cached_area_key_bits_index = 0
            self._cached_area_key_bits_items_len = 0
            return 0
        delivered_items = getattr(ctx, "items_received", ())
        delivered_count = min(self._delivered_item_index, len(delivered_items))

        if (
            self._cached_area_key_bits_index > delivered_count
            or self._cached_area_key_bits_items_len > len(delivered_items)
        ):
            self._cached_delivered_area_key_bits = 0
            self._cached_area_key_bits_index = 0

        for item_index in range(self._cached_area_key_bits_index, delivered_count):
            item_id = self._coerce_u32(getattr(delivered_items[item_index], "item", None))
            if item_id is None:
                continue
            area_id = _AREA_KEY_ITEM_ID_TO_AREA_ID.get(item_id)
            if area_id is not None:
                self._cached_delivered_area_key_bits |= 1 << area_id

        self._cached_area_key_bits_index = delivered_count
        self._cached_area_key_bits_items_len = len(delivered_items)
        return (
            self._starting_area_key_bits(ctx) | self._cached_delivered_area_key_bits
        ) & _MANAGED_AREA_KEY_BITMASK

    async def _sync_area_key_runtime_config(self, ctx: "BizHawkClientContext") -> None:
        """Reconcile the ROM Area Key gate bitfield with confirmed AP ownership."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict) or "starting_area_key_bitfield" not in slot_data:
            return

        area_key_addr = self._transport_addr("area_key_bitfield_runtime")
        if area_key_addr is None:
            return

        desired_bits = self._ap_owned_area_key_bits(ctx)
        current_raw = (
            await runtime.read(ctx.bizhawk_ctx, [(area_key_addr, 4, "System Bus")])
        )[0]
        current_bits = self._u32_le(current_raw)
        if current_bits == desired_bits:
            return

        await runtime.write(
            ctx.bizhawk_ctx,
            [(area_key_addr, desired_bits.to_bytes(4, "little"), "System Bus")],
        )
        self._log_verbose(
            "info",
            "KirbyAM: reconciled Area Key runtime ownership "
            "(current=0x%08X, desired=0x%08X, delivered_item_index=%s)",
            current_bits,
            desired_bits,
            self._delivered_item_index,
        )

    async def _reconcile_native_shard_ownership(self, ctx: "BizHawkClientContext") -> None:
        """Reassert AP-owned shard bits after SaveRAM loss or reconnect drift.

        Reconciliation is additive for managed bits: it restores AP-owned shard bits
        but never clears shard bits that are already set in native/transport state.
        This avoids progress loss when reconnect starts before the delivery cursor
        catches up to the full received-item history.
        """
        native_addr = self._native_addr("shard_bitfield_native")
        delivered_addr = self._transport_addr("delivered_shard_bitfield")
        if native_addr is None and delivered_addr is None:
            return

        reads: list[tuple[int, int, str]] = []
        if native_addr is not None:
            reads.append((native_addr, 1, "System Bus"))
        if delivered_addr is not None:
            reads.append((delivered_addr, 4, "System Bus"))
        raw_values = await runtime.read(ctx.bizhawk_ctx, reads)

        next_index = 0
        current_native = 0
        if native_addr is not None:
            current_native = int.from_bytes(raw_values[next_index][:1], "little")
            next_index += 1
        current_delivered = 0
        if delivered_addr is not None:
            current_delivered = self._u32_le(raw_values[next_index])

        desired_bits = self._ap_owned_native_shard_bits(ctx)
        writes: list[tuple[int, bytes, str]] = []

        if native_addr is not None:
            desired_managed_native = (current_native & _MANAGED_NATIVE_SHARD_BITMASK) | desired_bits
            desired_native = (current_native & ~_MANAGED_NATIVE_SHARD_BITMASK) | desired_managed_native
            if desired_native != current_native:
                writes.append((native_addr, bytes([desired_native & 0xFF]), "System Bus"))

        if delivered_addr is not None:
            desired_managed_delivered = (current_delivered & _MANAGED_NATIVE_SHARD_BITMASK) | desired_bits
            desired_delivered = (current_delivered & ~_MANAGED_NATIVE_SHARD_BITMASK) | desired_managed_delivered
            if desired_delivered != current_delivered:
                writes.append((delivered_addr, int(desired_delivered).to_bytes(4, "little"), "System Bus"))

        if not writes:
            if self._debug_logging_enabled:
                self._log_verbose(
                    "debug",
                    "KirbyAM: reconcile shard tick result=additive-preserve (native=0x%02X, delivered=0x%02X, desired=0x%02X, delivered_item_index=%s)",
                    current_native & 0xFF,
                    current_delivered & 0xFF,
                    desired_bits & 0xFF,
                    self._delivered_item_index,
                )
            return

        await runtime.write(ctx.bizhawk_ctx, writes)
        self._log_verbose(
            "info",
            "KirbyAM: reconciled shard ownership (native=0x%02X, delivered=0x%02X, desired=0x%02X, delivered_item_index=%s)",
            current_native & 0xFF,
            current_delivered & 0xFF,
            desired_bits & 0xFF,
            self._delivered_item_index,
        )

    async def _reconcile_native_map_ownership(self, ctx: "BizHawkClientContext") -> None:
        """
        Reassert AP-owned native map bits from runtime state.

        This covers start_with_all_maps precollects immediately from slot_data and
        restores later map receipts after reconnect/savestate drift without relying
        on native big-chest map ownership as the AP check authority.

        Reconciliation is additive for managed bits: it restores AP-owned maps but
        never clears map bits that are already set. This prevents reconnect-time
        cursor lag from temporarily stripping discovered maps.
        """
        map_addr = self._native_addr("big_chest_bitfield_native")
        if map_addr is None:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(map_addr, 4, "System Bus")]))[0]
        current_bits = self._u32_le(raw)
        desired_map_bits = self._ap_owned_native_map_bits(ctx)
        desired_managed_bits = (current_bits & _MANAGED_NATIVE_MAP_BITMASK) | desired_map_bits
        desired_bits = (current_bits & ~_MANAGED_NATIVE_MAP_BITMASK) | desired_managed_bits
        if current_bits == desired_bits:
            if self._debug_logging_enabled:
                self._log_verbose(
                    "debug",
                    "KirbyAM: reconcile map tick result=additive-preserve (current=0x%08X, desired=0x%08X, start_with_all_maps=%s, delivered_item_index=%s)",
                    current_bits,
                    desired_bits,
                    self._start_with_all_maps_enabled(ctx),
                    self._delivered_item_index,
                )
            return

        await runtime.write(
            ctx.bizhawk_ctx,
            [(map_addr, desired_bits.to_bytes(4, "little"), "System Bus")],
        )

        self._log_verbose(
            "info",
            "KirbyAM: reconciled native map ownership (current=0x%08X, desired=0x%08X, start_with_all_maps=%s, delivered_item_index=%s)",
            current_bits,
            desired_bits,
            self._start_with_all_maps_enabled(ctx),
            self._delivered_item_index,
        )

    def _mark_bizhawk_watcher_transport_error(self, reason: str) -> bool:
        """Prepare handler state for a clean BizHawk-side recovery on the next successful tick."""
        self._watcher_requires_bizhawk_resync = True
        self._ram_state_loaded = False
        self._delivery_pending = False
        self._delivery_pending_frame = None
        self._delivery_pending_time = None
        self._delivery_pending_item_index = None
        self._delivery_timeout_streak = 0
        self._delivery_retry_not_before = 0.0
        self._delivery_payload_stall_warned = False
        self._last_hook_heartbeat = None
        self._hook_heartbeat_stale_ticks = 0

        if self._last_watcher_transport_error == reason:
            return False

        self._last_watcher_transport_error = reason
        return True

    @staticmethod
    def _coerce_bool(value: object, default: bool) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            if value in {0, 1}:
                return bool(value)
            return default
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"1", "true", "yes", "on"}:
                return True
            if lowered in {"0", "false", "no", "off"}:
                return False
        return default

    def _load_notification_settings(self, ctx: "BizHawkClientContext") -> None:
        if self._notification_settings_loaded:
            return

        slot_data = getattr(ctx, "slot_data", None)
        if isinstance(slot_data, dict):
            self._receive_notifications_enabled = self._coerce_bool(
                slot_data.get("enable_receive_notifications", True),
                True,
            )
            self._send_notifications_enabled = self._coerce_bool(
                slot_data.get("enable_send_notifications", True),
                True,
            )

        self._notification_settings_loaded = True

    def _load_debug_settings(self, ctx: "BizHawkClientContext") -> None:
        # Debug diagnostics are no longer configured via slot_data.
        # Keep this hook so existing call sites remain stable while relying on
        # standard logger configuration for verbose diagnostic gating.
        _ = ctx
        logger_obj = self._get_logger()
        try:
            effective_level = logger_obj.getEffectiveLevel()
            if isinstance(effective_level, int):
                self._debug_logging_enabled = effective_level <= logging.DEBUG
                return

            enabled = logger_obj.isEnabledFor(logging.DEBUG)
            self._debug_logging_enabled = enabled if isinstance(enabled, bool) else False
        except Exception:
            self._debug_logging_enabled = False

    def _room_transition_random_color_enabled(self, ctx: "BizHawkClientContext") -> bool:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return False
        return self._coerce_bool(
            slot_data.get("starting_kirby_color_randomize_on_room_transition", False),
            False,
        )

    def _hit_random_color_enabled(self, ctx: "BizHawkClientContext") -> bool:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return False
        return self._coerce_bool(
            slot_data.get("starting_kirby_color_randomize_on_hit", False),
            False,
        )

    def _death_random_color_enabled(self, ctx: "BizHawkClientContext") -> bool:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return False
        return self._coerce_bool(
            slot_data.get("starting_kirby_color_randomize_on_death", False),
            False,
        )

    def _dynamic_random_color_enabled(self, ctx: "BizHawkClientContext") -> bool:
        return (
            self._room_transition_random_color_enabled(ctx)
            or self._hit_random_color_enabled(ctx)
            or self._death_random_color_enabled(ctx)
        )

    def _slot_player_palettes(self, ctx: "BizHawkClientContext") -> tuple[KirbyColor, ...]:
        """Return validated player custom palette metadata exposed by ``slot_data``."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return ()
        count = slot_data.get("player_kirby_palette_count", 0)
        if type(count) is not int or not (0 < count <= PLAYER_PALETTE_MAX_COUNT):
            return ()
        raw_list = slot_data.get("player_kirby_palettes")
        if not isinstance(raw_list, list) or len(raw_list) != count:
            return ()
        palettes: list[KirbyColor] = []
        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                return ()
            expected_id = PLAYER_COLOR_ID_BASE + idx
            pid = item.get("id")
            key = item.get("key")
            name = item.get("name")
            if (
                type(pid) is not int
                or pid != expected_id
                or not isinstance(key, str) or not key.strip()
                or not isinstance(name, str) or not name.strip()
            ):
                return ()
            palettes.append(KirbyColor(key=key.strip(), color_id=pid, display_name=name.strip()))
        return tuple(palettes)

    def _valid_color_ids_for_slot(self, ctx: "BizHawkClientContext") -> dict[int, str]:
        """Return mapping of supported color ID -> display name for this slot."""
        mapping = dict(kirby_color_name_by_id())
        for palette in self._slot_player_palettes(ctx):
            mapping[palette.color_id] = palette.display_name
        return mapping

    def _starting_color_identity_and_source(
        self,
        ctx: "BizHawkClientContext",
        color_id: int,
    ) -> tuple[str, str]:
        """Resolve canonical `(key, source)` for client logs without trusting unvalidated text."""
        slot_data = getattr(ctx, "slot_data", None)
        player_palettes = self._slot_player_palettes(ctx)
        source = classify_kirby_color_source(color_id, len(player_palettes))
        key_raw = slot_data.get("starting_kirby_color_key") if isinstance(slot_data, dict) else None
        if isinstance(key_raw, str) and key_raw.strip():
            key = key_raw.strip()
        else:
            all_colors = (*load_kirby_colors(), *player_palettes)
            matched = next((c for c in all_colors if c.color_id == color_id), None)
            key = matched.key if matched is not None else f"color_{color_id}"
        return key, source

    def _get_starting_kirby_color_config(self, ctx: "BizHawkClientContext") -> tuple[int, str] | None:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return None

        valid_colors = self._valid_color_ids_for_slot(ctx)
        color_value = self._coerce_u32(slot_data.get("starting_kirby_color"))
        if color_value not in valid_colors:
            return None

        color_name_raw = slot_data.get("starting_kirby_color_name", "")
        color_name = color_name_raw.strip() if isinstance(color_name_raw, str) else ""
        if not color_name:
            color_name = valid_colors.get(color_value, f"Color {color_value}")

        return int(color_value), color_name

    def _log_starting_kirby_color_config_once(self, ctx: "BizHawkClientContext") -> None:
        config = self._get_starting_kirby_color_config(ctx)
        if config is None:
            return
        if not self._debug_logging_enabled:
            return
        if config == self._starting_kirby_color_logged_signature:
            return

        self._starting_kirby_color_logged_signature = config
        color_id, color_name = config
        color_key, color_source = self._starting_color_identity_and_source(ctx, color_id)

        self._log_verbose(
            "info",
            "KirbyAM: configured starting Kirby color is %s (%s, key=%s, source=%s)",
            color_name,
            color_id,
            color_key,
            color_source,
        )

    def _log_slot_metadata_once(self, ctx: "BizHawkClientContext") -> None:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return

        world_version_raw = slot_data.get("world_version")
        world_version = world_version_raw if isinstance(world_version_raw, str) and world_version_raw else "unknown"
        option_pairs = tuple(
            (key, slot_data.get(key))
            for key in _GAME_OPTION_SLOT_DATA_KEYS
            if key in slot_data
        )
        signature = f"{world_version}|{option_pairs!r}"
        if self._logged_slot_metadata_signature == signature:
            return

        self._logged_slot_metadata_signature = signature
        game_options = dict(option_pairs)
        options_json = json.dumps(game_options, sort_keys=True, separators=(",", ":"), default=str)
        self._logged_slot_metadata_signature = signature
        self._log_verbose(
            "info",
            "KirbyAM: slot metadata loaded (world_version=%s, game_options=%s)",
            world_version,
            options_json,
        )

    async def _player_palette_rom_ready(self, ctx: "BizHawkClientContext") -> bool:
        """Require the seed ROM to carry the ``APPLP01`` table when player palettes exist."""
        slot_data = getattr(ctx, "slot_data", None)
        count = slot_data.get("player_kirby_palette_count", 0) if isinstance(slot_data, dict) else 0
        start_id = self._coerce_u32(slot_data.get("starting_kirby_color")) if isinstance(slot_data, dict) else None
        needs_player_table = (type(count) is int and count > 0) or (
            start_id is not None and start_id >= PLAYER_COLOR_ID_BASE
        )
        if not needs_player_table:
            return True
        if self._player_palette_rom_confirmed is None:
            try:
                marker = (await runtime.read(ctx.bizhawk_ctx, [(PLAYER_PALETTE_TABLE_ROM_OFFSET, 8, "ROM")]))[0]
            except bizhawk.RequestFailedError:
                return False
            self._player_palette_rom_confirmed = bytes(marker) == PLAYER_PALETTE_MARKER
            if not self._player_palette_rom_confirmed:
                self._log_client("warning", "KirbyAM: player custom palettes require a regenerated ROM patch.")
        return self._player_palette_rom_confirmed

    async def _color_catalog_ready(self, ctx: "BizHawkClientContext") -> bool:
        """Require the current seed catalog and matching ROM marker before writing colors."""
        slot_data = getattr(ctx, "slot_data", None)
        version = slot_data.get("kirby_color_catalog_version") if isinstance(slot_data, dict) else None
        if type(version) is not int or version != COLOR_CATALOG_VERSION:
            return False
        expected = COLOR_EXTENSION_MARKER
        if self._curated_color_rom_confirmed is None:
            try:
                marker = (await runtime.read(ctx.bizhawk_ctx, [(_EXTENSION_ROM_OFFSET, 8, "ROM")]))[0]
            except bizhawk.RequestFailedError:
                return False
            self._curated_color_rom_confirmed = bytes(marker) == expected
            if not self._curated_color_rom_confirmed:
                self._log_client("warning", "KirbyAM: this color catalog requires a regenerated ROM patch.")
        if not self._curated_color_rom_confirmed:
            return False
        return await self._player_palette_rom_ready(ctx)

    async def _sync_starting_kirby_color_runtime_config(self, ctx: "BizHawkClientContext") -> None:
        config = self._get_starting_kirby_color_config(ctx)
        if config is None:
            return

        color_id, color_name = config
        if not await self._color_catalog_ready(ctx):
            return
        color_transport_addr = self._transport_addr("starting_kirby_color_id")
        if color_transport_addr is None:
            return

        dynamic_random = self._dynamic_random_color_enabled(ctx)
        color_is_synced = (
            self._starting_kirby_color_synced_id is not None
            if dynamic_random
            else self._starting_kirby_color_synced_id == color_id
        )
        if color_is_synced:
            self._starting_kirby_color_revalidate_counter += 1
            if self._starting_kirby_color_revalidate_counter < _STARTING_KIRBY_COLOR_REVALIDATE_TICKS:
                return
        self._starting_kirby_color_revalidate_counter = 0

        # Read back the current mailbox value so soft resets are handled correctly.
        # In dynamic random modes (per-room, on-hit, on-death), any supported live
        # color stays authoritative until the next trigger; only an invalid/reset
        # sentinel restores the generated initial color.
        current_raw = (
            await runtime.read(ctx.bizhawk_ctx, [(color_transport_addr, 4, "System Bus")])
        )[0]
        current_color_id = int.from_bytes(current_raw, "little")
        valid_colors = self._valid_color_ids_for_slot(ctx)
        if (
            dynamic_random
            and current_color_id in valid_colors
        ):
            self._starting_kirby_color_synced_id = current_color_id
            return
        if current_color_id == color_id:
            self._starting_kirby_color_synced_id = color_id
            return

        await runtime.write(
            ctx.bizhawk_ctx,
            [(color_transport_addr, int(color_id).to_bytes(4, "little"), "System Bus")],
        )
        self._starting_kirby_color_synced_id = color_id

        if not self._debug_logging_enabled:
            return

        self._log_verbose(
            "info",
            "KirbyAM: synced starting Kirby color runtime config (%s / %s)",
            color_name,
            color_id,
        )

    @staticmethod
    def _player_name(ctx: "BizHawkClientContext", player_id: int) -> str:
        if player_id == 0:
            return "Archipelago"
        player_names = getattr(ctx, "player_names", None)
        if isinstance(player_names, dict):
            value = player_names.get(player_id)
            if isinstance(value, str) and value:
                return value
        return f"Player {player_id}"

    @staticmethod
    def _item_name(ctx: "BizHawkClientContext", item_id: int, item_player: int) -> str:
        lookup = getattr(ctx, "item_names", None)
        if lookup is not None:
            try:
                resolved = lookup.lookup_in_slot(item_id, item_player)
                if (
                    isinstance(resolved, str)
                    and resolved
                    and not resolved.startswith("Unknown item (ID:")
                ):
                    return resolved
            except Exception:
                pass
        # Fallback: try direct lookup from KirbyAM data
        item_data = data.items.get(item_id)
        if item_data is not None:
            return item_data.label
        return f"Item {item_id}"

    @staticmethod
    def _location_name(location_id: Optional[int]) -> str:
        """Get location display name from AP location ID (address)."""
        if location_id is None:
            return ""
        label = _LOCATION_ID_TO_LABEL.get(location_id)
        return label if label is not None else f"Location {location_id}"

    def _receipt_failure(self, message):
        if message != self._receipt_error:
            self._log_client("error", "KirbyAM: item delivery paused: %s", message)
            self._receipt_error = message

    def _clear_transient_receipt_error(self) -> None:
        if self._receipt_error and self._receipt_error.startswith("receipt journal unavailable"):
            self._receipt_error = None

    def _prepare_receipts(self, ctx):
        # Only a validated ROM supplies the identity needed for durable receipts.
        auth = getattr(self, "_health_rom_auth", None)
        if not isinstance(auth, bytes) or len(auth) != _AUTH_TOKEN_SIZE:
            return True
        seed = getattr(ctx, "server_seed_name", None)
        if (not isinstance(seed, str) or not seed or type(ctx.team) is not int
                or type(ctx.slot) is not int or ctx.team < 0 or ctx.slot < 1
                or not self._received_item_history_ready(ctx)):
            return False  # Wait for complete authenticated history, not an empty startup list.
        scope = scope_key(seed, auth, ctx.team, ctx.slot)
        try:
            if scope != self._receipt_scope:
                if self._receipt_journal is not None:
                    self._receipt_journal.close()
                    self._receipt_journal = None
                    self._reset_item_delivery_state()
                    self._notified_receive_indices.clear()
                    self._acknowledged_non_redeliverable_indices.clear()
                    self._receipt_visuals = ReceiptVisuals()
                self._receipt_active = self._receipt_blocked = self._receipt_resolution = None
                self._receipt_error = None
                self._receipt_sounds = ReceiptSounds()
                self._receipt_journal = ReceiptJournal(Utils.user_path("kirbyam", "receipts.sqlite3"), scope)
                self._receipt_scope = scope
            self._clear_transient_receipt_error()
            return True
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._receipt_failure(f"receipt journal unavailable ({exc}); restore access before continuing")
            return False

    def _receipts_ready(self, flag):
        if self._receipt_journal is None:
            self._clear_transient_receipt_error()
            return True
        try:
            pending = self._receipt_journal.pending()
            unresolved = [key for key in pending
                          if not (self._delivery_pending and key == self._receipt_active)]
            if unresolved:
                blocked = (self._receipt_scope, unresolved[0])
                self._receipt_blocked = blocked
                if (flag == 0 and self._receipt_resolution is not None
                        and self._receipt_resolution[:2] == blocked):
                    self._receipt_journal.resolve(unresolved[0], self._receipt_resolution[2])
                    self._receipt_resolution = self._receipt_blocked = None
                    self._receipt_error = None
                    return False  # Recheck all pending records on the next tick.
                self._receipt_failure("an interrupted consumable has an unknown outcome. "
                                      "Restart the ROM from its native save, then use /receipt received "
                                      "or /receipt retry. Receipt: " + unresolved[0])
                return False
            self._receipt_blocked = None
            self._clear_transient_receipt_error()
            return True
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._receipt_failure(f"receipt journal unavailable ({exc})")
            return False

    # --------------------------
    # ROM profile and receipt helpers
    # --------------------------

    def _active_rom_profile(self, ctx: Any = None) -> RomProfile:
        candidate = getattr(ctx, "kirbyam_rom_profile", None)
        if isinstance(candidate, RomProfile):
            return candidate
        stored = getattr(self, "_rom_profile", None)
        if isinstance(stored, RomProfile):
            return stored
        return DEFAULT_ROM_PROFILE

    def _auth_token_offset(self, ctx: Any = None, *, profile: RomProfile | None = None) -> int | None:
        active = profile if profile is not None else self._active_rom_profile(ctx)
        if active.region == DEFAULT_ROM_PROFILE.region:
            return data.rom_addresses.get("gArchipelagoInfo")
        return active.linker.auth_token_offset

    def _require_auth_token_offset(self, ctx: Any = None) -> int:
        auth_addr = self._auth_token_offset(ctx)
        if auth_addr is None:
            raise KeyError("gArchipelagoInfo")
        return auth_addr

    def _health_config_offset(self, ctx: Any = None) -> int:
        active = self._active_rom_profile(ctx)
        if active.region == DEFAULT_ROM_PROFILE.region:
            return HEALTH_CONFIG_OFFSET
        return active.linker.health_config_offset

    def _room_props_rom_base(self, ctx: Any = None) -> int:
        active = self._active_rom_profile(ctx)
        if active.region == DEFAULT_ROM_PROFILE.region:
            return _ROOM_PROPS_ROM_BASE
        return active.room_props_offset

    def _kirby_task_callback(self, ctx: Any = None) -> int:
        active = self._active_rom_profile(ctx)
        if active.region == DEFAULT_ROM_PROFILE.region:
            return _KIRBY_TASK_CALLBACK
        return active.kirby_task_callback

    def _ability_source_addr_to_key(self, ctx: Any = None) -> dict[int, str]:
        active = self._active_rom_profile(ctx)
        if active.region == DEFAULT_ROM_PROFILE.region:
            return _ABILITY_SOURCE_ADDR_TO_KEY
        return ability_source_addr_to_key(active)

    async def _pump_receipt_sounds(self, ctx: "BizHawkClientContext") -> None:
        auth = self._health_rom_auth
        auth_addr = self._auth_token_offset(ctx)
        frame_addr = self._transport_addr("frame_counter")
        if auth is None or auth_addr is None or frame_addr is None:
            return
        try:
            await self._receipt_sounds.pump(
                ctx.bizhawk_ctx, auth_offset=auth_addr,
                auth=auth, frame_addr=frame_addr,
            )
        except (bizhawk.RequestFailedError, bizhawk.NotConnectedError, bizhawk.SyncError):
            # Do not let a sound-only failure pause item delivery.
            return

    async def _pump_receipt_visuals(self, ctx: "BizHawkClientContext") -> None:
        auth = self._health_rom_auth
        auth_addr = self._auth_token_offset(ctx)
        frame_addr = self._transport_addr("frame_counter")
        if auth is None or auth_addr is None or frame_addr is None:
            return
        visuals = self._receipt_visuals

        def session_current():
            return (visuals is self._receipt_visuals and auth == self._health_rom_auth
                    and visuals.matches(getattr(getattr(ctx, "server", None), "socket", None),
                                        self._authenticated_session_key(ctx)))
        try:
            await visuals.pump(
                ctx.bizhawk_ctx, auth_offset=auth_addr,
                auth=auth, frame_addr=frame_addr, session_current=session_current,
            )
        except (bizhawk.RequestFailedError, bizhawk.NotConnectedError, bizhawk.SyncError):
            # A cosmetic transport outage must not affect acknowledged delivery.
            return

    async def _emit_receive_notification(self, ctx: "BizHawkClientContext", delivered_index: int) -> None:
        if delivered_index < 0 or delivered_index >= len(ctx.items_received):
            return
        if self._receipt_journal is not None:
            try:
                if not self._receipt_journal.claim_notice(receipt_key(ctx.items_received, delivered_index)):
                    return
            except (OSError, sqlite3.Error, ValueError) as exc:
                self._receipt_failure(f"could not record notification ({exc})")
                return
        # ACK-gated + index-deduped to avoid replay spam during reconnect
        # rewind/fast-forward reconciliation.
        if not self._receive_notifications_enabled:
            return
        if self._receipt_journal is None and delivered_index in self._notified_receive_indices:
            return

        item = ctx.items_received[delivered_index]
        item_fields = self._extract_delivery_item_fields(item)
        if item_fields is None:
            return

        self._notified_receive_indices.add(delivered_index)
        if self._is_precollected_item(item):
            return
        item_id, player_id = item_fields
        receiver_slot = self._coerce_u32(getattr(ctx, "slot", None))
        lookup_slot = receiver_slot if receiver_slot is not None else player_id
        item_name = self._item_name(ctx, item_id, lookup_slot)
        sender_name = self._player_name(ctx, player_id)
        is_self_receive = receiver_slot is not None and player_id == receiver_slot
        if is_self_receive:
            message = f"You found your {item_name}."
        else:
            prefix = "Received trap: " if self._is_trap_item(item_id) else "Received "
            message = f"{prefix}{item_name} from {sender_name}"


        self._log_verbose(
            "info",
            "KirbyAM: receive notification queued (index=%s, item=%s, sender=%s, lookup_slot=%s)",
            delivered_index,
            item_name,
            sender_name,
            lookup_slot,
        )
        try:
            await runtime.display_message(ctx.bizhawk_ctx, message)
        except Exception:
            self._log_client(
                "warning",
                "KirbyAM: failed to emit receive notification (index=%s)",
                delivered_index,
            )

    def _maybe_emit_send_notification(self, ctx: "BizHawkClientContext", args: dict) -> None:
        if not self._send_notifications_enabled:
            return
        if args.get("type") != "ItemSend":
            return

        item = args.get("item")
        if item is None:
            return

        item_id = self._coerce_u32(getattr(item, "item", None))
        sender_id = self._coerce_u32(getattr(item, "player", None))
        receiver_id = self._coerce_u32(args.get("receiving"))
        location_id = self._coerce_u32(getattr(item, "location", None))
        if item_id is None or sender_id is None or receiver_id is None:
            return
        if sender_id != getattr(ctx, "slot", None):
            return
        if sender_id == receiver_id and self._receive_notifications_enabled:
            self._log_verbose(
                "info",
                "KirbyAM: self-send popup suppressed (item=%s, slot=%s)",
                item_id,
                sender_id,
            )
            return

        send_key = (item_id, sender_id, receiver_id, location_id if location_id is not None else 0xFFFFFFFF)
        if send_key in self._notified_send_keys:
            return
        self._notified_send_keys.add(send_key)

        # ItemSend packets should resolve item names in the receiving slot context.
        item_name = self._item_name(ctx, item_id, receiver_id)
        sender_name = self._player_name(ctx, sender_id)
        receiver_name = self._player_name(ctx, receiver_id)
        location_name = self._location_name(location_id)

        # Build message with location context if available
        if location_name:
            message = f"You sent {item_name} to {receiver_name} at {location_name}"
        else:
            message = f"You sent {item_name} to {receiver_name}"


        now = time.monotonic()
        if self._send_notify_window_start == 0.0:
            self._send_notify_window_start = now

        elapsed = now - self._send_notify_window_start
        if elapsed >= _SEND_NOTIFY_WINDOW_SECONDS:
            if self._send_notify_window_suppressed > 0:
                suppressed_count = self._send_notify_window_suppressed
                summary = f"Skipped {suppressed_count} send popup(s) to reduce spam"
                self._log_verbose(
                    "info",
                    "KirbyAM: send notification burst suppression summary (suppressed=%s)",
                    suppressed_count,
                )
                self._queue_send_popup(ctx, summary)
            self._send_notify_window_start = now
            self._send_notify_window_count = 0
            self._send_notify_window_suppressed = 0

        if self._send_notify_window_count >= _SEND_NOTIFY_MAX_PER_WINDOW:
            self._send_notify_window_suppressed += 1
            self._log_verbose(
                "debug",
                "KirbyAM: send notification suppressed by rate limit (item=%s, sender=%s, receiver=%s)",
                item_name,
                sender_name,
                receiver_name,
            )
            return

        self._send_notify_window_count += 1

        self._log_verbose(
            "info",
            "KirbyAM: send notification queued (item=%s, sender=%s, receiver=%s, location=%s)",
            item_name,
            sender_name,
            receiver_name,
            location_name,
        )
        self._queue_send_popup(ctx, message)

    def _queue_send_popup(self, ctx: "BizHawkClientContext", message: str) -> None:
        # Packet callbacks are not part of the watcher task. Bind before
        # scheduling so a queued popup cannot follow a replacement session.
        admission = runtime.admitted_slot(ctx)
        if admission is None:
            return
        connector = ctx.bizhawk_ctx
        runtime.bind_connector(connector)
        auth = self._health_rom_auth
        auth_addr = self._auth_token_offset(ctx)
        guard = (auth_addr, auth, "ROM") if auth is not None and auth_addr is not None else None
        poll = runtime.RuntimePoll(ctx, admission, connector, getattr(connector, "streams", None), guard)

        async def popup():
            token = runtime.active_poll.set(poll)
            try:
                await self._display_client_message(ctx, message)
            except runtime.PollExpired:
                pass
            finally:
                runtime.active_poll.reset(token)

        Utils.async_start(popup())

    async def _display_client_message(self, ctx: "BizHawkClientContext", message: str) -> None:
        """Best-effort popup helper for player-facing messages."""
        try:
            await runtime.display_message(ctx.bizhawk_ctx, message)
        except Exception:
            self._log_client(
                "warning",
                "KirbyAM: failed to display client popup (message=%r)",
                message,
                exc_info=True,
            )

    # --------------------------
    # ROM validation, authentication, and main watcher loop
    # --------------------------

    async def validate_rom(self, ctx: "BizHawkClientContext") -> bool:
        """Validate ROM header/profile match, bind RomProfile, and initialize client state."""
        async def _fail(reason: str, popup_message: str | None = None) -> bool:
            if popup_message is not None and getattr(self, "_last_validation_failure_reason", None) != reason:
                await self._display_client_message(ctx, popup_message)
            self._last_validation_failure_reason = reason
            return False

        rom_hash = getattr(ctx, "rom_hash", None)
        if _is_unpatched_base_rom_hash(rom_hash):
            self._log_client(
                "error",
                "You appear to be running an unpatched Kirby & The Amazing Mirror ROM. "
                "Generate a patch file and use it to create a patched ROM before opening the BizHawk client."
            )
            return await _fail(
                "unpatched_base_rom",
                "Unable to load ROM: base ROM detected. Please use a patched ROM.",
            )

        try:
            title_bytes, game_code_bytes, maker_code_bytes = await runtime.read(
                ctx.bizhawk_ctx,
                [
                    (0xA0, 12, "ROM"),
                    (0xAC, 4, "ROM"),
                    (0xB0, 2, "ROM"),
                ],
            )
            rom_title = bytes(title_bytes).decode("ascii", errors="ignore").rstrip("\0").lower()
            game_code = bytes(game_code_bytes).decode("ascii", errors="ignore").rstrip("\0").lower()
            maker_code = bytes(maker_code_bytes).decode("ascii", errors="ignore").rstrip("\0")
            software_version: int | None = None
            if game_code_requires_software_version_check(game_code):
                ver_bytes = (await runtime.read(ctx.bizhawk_ctx, [(0xBC, 1, "ROM")]))[0]
                if not ver_bytes:
                    return await _fail("header_read_failed")
                software_version = int(ver_bytes[0])
            profile = load_rom_profile_by_game_code(
                game_code,
                maker_code,
                software_version=software_version,
            )
            if profile is None:
                self._log_verbose(
                    "info",
                    "KirbyAM: ROM validation failed (title=%r, game_code=%r, maker=%r, ver=%r)",
                    rom_title,
                    game_code,
                    maker_code,
                    software_version,
                )
                return await _fail("header_mismatch")
        except bizhawk.RequestFailedError as exc:
            self._log_verbose("info", "KirbyAM: ROM header read failed during validation: %s", exc)
            return await _fail("header_read_failed")
        except Exception:
            self._log_client("error", "KirbyAM: unexpected error during ROM header validation", exc_info=True)
            return await _fail("header_validation_exception")

        try:
            if rom_title != HEALTH_ROM_TITLE.decode().lower():
                raise ValueError("unsupported ROM header")
            config_offset = profile.linker.health_config_offset
            config_raw = (await runtime.read(ctx.bizhawk_ctx, [(config_offset, 4, "ROM")]))[0]
            if len(config_raw) != 4:
                raise ValueError("truncated health config")
            decode_health_config(int.from_bytes(config_raw, "little"))
        except (ValueError, bizhawk.RequestFailedError):
            return await _fail("health_protocol_mismatch",
                               "Incompatible health ROM. Regenerate the patch and update the client.")

        auth_addr = self._auth_token_offset(ctx, profile=profile)
        if auth_addr is None:
            self._log_client(
                "error",
                "KirbyAM: missing rom address 'gArchipelagoInfo' in worlds/kirbyam/data/addresses.json",
            )
            return await _fail("missing_auth_address", "Unable to load ROM: patch metadata address is missing.")

        try:
            auth_raw = (await runtime.read(ctx.bizhawk_ctx, [(auth_addr, _AUTH_TOKEN_SIZE, "ROM")]))[0]
        except bizhawk.RequestFailedError as exc:
            self._log_verbose("info", "KirbyAM: ROM auth read failed during validation: %s", exc)
            return await _fail("auth_read_failed", "Unable to load ROM: could not read patch metadata.")
        except Exception:
            self._log_client("error", "KirbyAM: unexpected error during ROM auth validation", exc_info=True)
            return await _fail(
                "auth_validation_exception",
                "Unable to load ROM: patch metadata validation failed.",
            )

        if not any(auth_raw):
            if getattr(self, "_last_validation_failure_reason", None) != "missing_patch_metadata":
                self._log_client(
                    "error",
                    "KirbyAM patch metadata was missing from the loaded ROM. "
                    "Regenerate the patch and recreate the patched ROM before opening the BizHawk client."
                )
            return await _fail(
                "missing_patch_metadata",
                "Unable to load ROM: missing patch metadata. Rebuild your patched ROM.",
            )

        # Require the expected patched callsite so we only claim explicitly KirbyAM-patched ROMs.
        main_hook_offset = profile.main_hook_offset
        try:
            hook_bytes = (await runtime.read(ctx.bizhawk_ctx, [(main_hook_offset, 4, "ROM")]))[0]
            if not is_thumb_bl_instruction(bytes(hook_bytes)):
                self._log_client(
                    "error",
                    "KirbyAM: main hook callsite at 0x%06X is not patched with a Thumb BL (found=%s). "
                    "Refusing to claim this ROM.",
                    main_hook_offset,
                    bytes(hook_bytes).hex(" "),
                )
                return await _fail(
                    "main_hook_mismatch",
                    "Unable to load ROM: this is not a compatible KirbyAM patched ROM.",
                )
        except bizhawk.RequestFailedError as exc:
            self._log_verbose("info", "KirbyAM: main hook opcode probe failed during validation: %s", exc)
            return await _fail(
                "main_hook_probe_failed",
                "Unable to load ROM: could not verify patch compatibility.",
            )
        except Exception:
            self._log_client("error", "KirbyAM: unexpected error during main hook probe", exc_info=True)
            return await _fail(
                "main_hook_probe_exception",
                "Unable to load ROM: patch compatibility validation failed.",
            )

        self._last_validation_failure_reason = None

        # Minimal AP settings
        ctx.game = self.game
        # Include local, remote and starting items in authoritative history.
        ctx.items_handling = 0b111
        ctx.want_slot_data = True
        ctx.watcher_timeout = 0.125
        base_command_processor = getattr(ctx, "command_processor", None)
        if base_command_processor is not None:
            if not isinstance(base_command_processor, type):
                base_command_processor = base_command_processor.__class__
            ctx.command_processor = _patch_kirbyam_command_processor(base_command_processor)

        self.initialize_client()
        self._rom_profile = profile
        ctx.kirbyam_rom_profile = profile
        self._health_rom_auth = bytes(auth_raw)
        self._log_client("info", "KirbyAM: ROM validated (%s).", profile.region.upper())
        return True

    async def set_auth(self, ctx: "BizHawkClientContext") -> None:
        """Read the per-seed 16-byte auth token at the active RomProfile offset and set ``ctx.auth``."""
        import base64
        from worlds._bizhawk.context import AuthStatus

        auth_addr = self._auth_token_offset(ctx)
        if auth_addr is None:
            raise Exception("Missing rom address 'gArchipelagoInfo' in worlds/kirbyam/data/addresses.json")

        server = ctx.server
        socket = getattr(server, "socket", None)
        connector, auth, status = ctx.bizhawk_ctx, ctx.auth, ctx.auth_status
        streams = connector.streams

        def same_room() -> bool:
            return ctx.server is server and getattr(server, "socket", None) is socket

        def rearm() -> None:
            # Don't reset a newer socket's admission or retry over another login.
            if same_room() and ctx.auth is None and ctx.auth_status == AuthStatus.NEED_INFO:
                ctx.auth_status = AuthStatus.NOT_AUTHENTICATED

        try:
            auth_raw = (await runtime.read(connector, [(auth_addr, _AUTH_TOKEN_SIZE, "ROM")]))[0]
        except (bizhawk.ConnectorError, bizhawk.RequestFailedError, bizhawk.NotConnectedError, ExceptionGroup) as exc:
            if isinstance(exc, ExceptionGroup) and not runtime.is_connector_reply_error(exc):
                raise
            # Returning without a token would prompt for a username.
            rearm()
            raise bizhawk.RequestFailedError("connector_auth_read_failed") from None
        if (not same_room() or ctx.bizhawk_ctx is not connector or connector.streams is not streams
                or ctx.auth != auth or ctx.auth_status != status):
            # A completed read does not make an old login current again.
            if ctx.auth == auth and ctx.auth_status == status:
                rearm()
            raise bizhawk.RequestFailedError("connector_auth_session_changed")
        ctx.auth = base64.b64encode(auth_raw).decode("utf-8")

    async def _health_protocol_ready(self, ctx: Any) -> bool:
        """Reject incompatible ROM/slot pairs before any watcher writes.

        Re-read ROM identity on every poll: connector ROM changes must not inherit
        permission from an earlier seed, slot, auth token, or health config.
        """
        import base64
        slot = getattr(ctx, "slot_data", None)
        if not isinstance(slot, dict):
            return False
        # AP disconnect/reconnect may complete while a connector read is pending.
        # Such a poll belongs to the old session, not an incompatible ROM.
        server = getattr(ctx, "server", None)
        socket = getattr(server, "socket", None)
        # A prior awaited watcher phase may already have completed disconnect.
        # Do not validate against the cleared authentication of that session.
        if server is None or socket is None:
            return False
        slot_identity = (getattr(ctx, "server_seed_name", None),
                         getattr(ctx, "team", None), getattr(ctx, "slot", None))

        def session_expired() -> bool:
            return (getattr(ctx, "server", None) is not server
                    or getattr(server, "socket", None) is not socket
                    or getattr(ctx, "slot_data", None) is not slot
                    or slot_identity != (getattr(ctx, "server_seed_name", None),
                                         getattr(ctx, "team", None), getattr(ctx, "slot", None))
                    or (socket is not None and getattr(socket, "closed", True)))

        if session_expired():
            return False
        try:
            goal_slot_version(slot)
            physical_version = slot.get("physical_check_save_version")
            copy_room_slot_version(slot)
            hub_slot_version(slot)
            plan = _slot_vitality_plan(slot)
            slot_version = slot.get("health_protocol_version")
            if type(slot_version) is not int or slot_version != HEALTH_PROTOCOL_VERSION:
                raise ValueError("unsupported slot health protocol")
            rom_auth = self._health_rom_auth
            if rom_auth is None:
                raise ValueError("unvalidated ROM identity")

            # One connector request gives the slot validators a coherent ROM snapshot.
            phone_probe = (PHONE_CONFIG_BUS_ADDRESS, 12, "System Bus")
            markers = [
                ((GOAL_MARKER_OFFSET, len(GOAL_MARKER), "ROM"), GOAL_MARKER,
                 "ROM and slot Goal Game versions differ"),
                ((COPY_ROOM_MARKER_OFFSET, len(COPY_ROOM_MARKER), "ROM"), COPY_ROOM_MARKER,
                 "ROM and slot Copy Ability Room versions differ"),
                ((HUB_MARKER_OFFSET, len(HUB_MARKER), "ROM"), HUB_MARKER,
                 "ROM and slot Hub versions differ"),
            ]
            from .completion import FULL_COMPLETION_MARKER_OFFSET, physical_check_save_marker

            expected = physical_check_save_marker(physical_version)
            if expected is None:
                raise ValueError("unsupported physical check save protocol")
            markers.append(((FULL_COMPLETION_MARKER_OFFSET, len(expected), "ROM"), expected,
                            "physical check persistence requires a regenerated ROM patch"))
            probes = [phone_probe, *(probe for probe, _, _ in markers)]
            auth_addr = self._require_auth_token_offset(ctx)
            identity_probes = [(0xA0, 12, "ROM"), (self._health_config_offset(ctx), 4, "ROM"),
                               (auth_addr, _AUTH_TOKEN_SIZE, "ROM")]
            probes.extend(identity_probes)

            values = await runtime.read(ctx.bizhawk_ctx, probes)
            if session_expired():
                return False
            if len(values) != len(probes):
                raise ValueError("truncated ROM identity")
            snapshot = dict(zip(probes, values))
            for probe, expected, error in markers:
                if bytes(snapshot[probe]) != expected:
                    raise ValueError(error)
            validate_phone_pairing(slot, bytes(snapshot[phone_probe]))
            title, config, auth = (snapshot[probe] for probe in identity_probes)
            if any(len(value) != probe[1] for value, probe in zip((title, config, auth), identity_probes)):
                raise ValueError("truncated ROM identity")
            if (bytes(auth) != rom_auth or base64.b64encode(auth).decode() != getattr(ctx, "auth", None)):
                raise ValueError("ROM authentication changed")
            validate_health_protocol(bytes(title).rstrip(b"\0"),
                                     int.from_bytes(config, "little"), slot_version, plan)
            runtime.bind_validated_rom(ctx, (auth_addr, bytes(auth), "ROM"))
            return True
        except (bizhawk.RequestFailedError, bizhawk.NotConnectedError,
                bizhawk.ConnectorError, bizhawk.SyncError) as exc:
            if session_expired():
                return False
            reason = f"{type(exc).__name__}: {exc}"
            if self._mark_bizhawk_watcher_transport_error(reason):
                self._log_verbose(
                    "info",
                    "KirbyAM: connector read failed during ROM validation; waiting for reconnect (%s)",
                    reason,
                )
            return False
        except (ValueError, KeyError, TypeError) as exc:
            if session_expired():
                return False
            reason = str(exc)
            if getattr(self, "_last_health_protocol_error", None) != reason:
                self._log_client("error", "KirbyAM: ROM/slot compatibility check failed (%s). "
                                 "Regenerate the patch and update the client; game writes are paused.", reason)
                self._last_health_protocol_error = reason
            return False

    async def game_watcher(self, ctx: "BizHawkClientContext") -> None:
        """Main emulator watcher tick: sync config, poll checks, deliver items, and report goals."""

        # Only run when connected and slot_data is ready
        if not self._server_session_ready(ctx):
            if self._receipt_visuals.socket is not None:
                self._receipt_visuals = ReceiptVisuals()
            self._watcher_server_ready = False
            self._last_runtime_poll = None
            self._watcher_requires_bizhawk_resync = False
            self._last_watcher_transport_error = None
            self._received_item_history = None
            self._hub_connection_unknown_mask_socket = None
            # A queued death belongs to the authenticated slot, not the socket.
            # Clear it only if the next authenticated slot differs or opts out.
            self._death_link_enabled = None
            self._last_local_alive_state = None
            self._suppress_next_local_death_send = False
            self._session.damage_link_enabled = None
            self._session.energy_link_enabled = None
            self._session.knockback_link_enabled = None
            self._session.energy_link_subscribed_key = None
            self._session.energy_link_pending_withdraw_requests.clear()
            self._reset_interactive_link_baselines()
            return

        admission = runtime.admitted_slot(ctx)
        connector = ctx.bizhawk_ctx
        runtime.bind_connector(connector)
        poll = runtime.RuntimePoll(ctx, admission, connector, getattr(connector, "streams", None), None)
        token = runtime.active_poll.set(poll)
        try:
            if self._connected_slot_rejected or not await self._health_protocol_ready(ctx):
                return
            poll = runtime.active_poll.get()
            poll.check()
            self._load_notification_settings(ctx)
            self._load_debug_settings(ctx)
            self._log_slot_metadata_once(ctx)

            if self._last_runtime_poll is not None and not self._last_runtime_poll.current():
                self._mark_bizhawk_watcher_transport_error("runtime_endpoint_changed")
            self._last_runtime_poll = poll

            if not self._watcher_server_ready:
                self._log_verbose("info", "KirbyAM: AP session ready; reconnect-safe reconciliation active")
                self._watcher_server_ready = True
                self._reset_reconnect_transient_state()

            if self._watcher_requires_bizhawk_resync:
                self._reset_reconnect_transient_state()
                self._watcher_requires_bizhawk_resync = False

            await self._sync_death_link_setting(ctx)
            poll.check()
            await self._sync_interactive_link_settings(ctx)
            poll.check()
            await self._sync_enemy_copy_ability_runtime_config(ctx)
            poll.check()
            await self._sync_challenge_runtime_config(ctx)
            poll.check()

            # Restore the payload's full item-ownership view before checks or delivery.
            await self._sync_hub_connection_item_ownership(ctx)
            poll.check()
            if not self._received_item_history_ready(ctx):
                # Wait for the current connection's complete ReceivedItems
                # replay. Slot data may still be present from the old session.
                return

            self._log_starting_kirby_color_config_once(ctx)

            # Starting inventory must not reuse an incompatible live cursor.
            if not await self._start_inventory_cursor_ready(ctx):
                return
            # Load persisted state from RAM once per session (after bizhawk_ctx is valid)
            if not self._ram_state_loaded:
                await self._load_persistent_state(ctx)
                self._ram_state_loaded = True

            await self._sync_starting_kirby_color_runtime_config(ctx)
            await self._sync_area_key_runtime_config(ctx)

            gameplay_active, defer_reason, ai_state = await self._runtime_gameplay_state(ctx)
            # Tutorial room transitions happen while the normal gameplay gate is
            # closed. Observe them here so random_color_per_room can advance
            # without enabling location polling or item writes during the tutorial.
            if ai_state == _AI_STATE_TUTORIAL:
                await self._poll_tutorial_color_room_transition(ctx)
                # Report only the tutorial world-map chest while normal location
                # polling and new item writes remain deferred.
                await self._poll_major_chest_locations(ctx, tutorial_world_map_only=True)
                await self._poll_saved_chest_locations(ctx, tutorial_world_map_only=True)
            await self._log_boss_shard_debug_window(
                ctx,
                gameplay_active=gameplay_active,
                defer_reason=defer_reason,
                ai_state=ai_state,
            )
            if not gameplay_active:
                if defer_reason == "non_gameplay_kirby_dead":
                    # Keep real death observation active while delivery is paused.
                    self._color_trigger_was_dead = True
                    self._color_trigger_prev_hp = 0
                    await self._poll_and_send_local_death_link(ctx)
                else:
                    self._last_local_alive_state = None
                    self._suppress_next_local_death_send = False
                    self._color_trigger_prev_hp = None
                    self._color_trigger_was_dead = False
                    self._reset_interactive_link_baselines()
                was_deferred = self._last_runtime_gate_reason is not None
                if self._last_runtime_gate_reason != defer_reason:
                    self._log_verbose(
                        "info",
                        "KirbyAM: deferring location polling/new item writes (%s, ai_state=%s)",
                        defer_reason,
                        ai_state if ai_state is not None else "unavailable",
                    )
                    self._last_runtime_gate_reason = defer_reason
                if not was_deferred:
                    await self._display_client_message(ctx, "Item sending paused by game state")

                # Only the guaranteed precollected permission receipts are safe
                # here. Their native handler ORs an unlock bit; it never equips
                # an ability, heals Kirby, or changes a world/save flag.
                if (ai_state == _AI_STATE_TUTORIAL
                        and defer_reason == "non_gameplay_tutorial_or_menu"
                        and await self._tutorial_starting_abilities_ready(ctx)):
                    await self._deliver_items(ctx, allow_new_writes=False,
                                              allow_starting_abilities=True)
                else:
                    await self._deliver_items(ctx, allow_new_writes=False)
                if defer_reason == "non_gameplay_kirby_dead":
                    await self._handle_dead_tick_damage_link(ctx)
                # Goal detection remains active because native goal signals may only
                # be observable in post-clear non-gameplay phases.
                await self._maybe_report_goal(ctx, ai_state_override=ai_state)
                self._last_watcher_transport_error = None
                return

            if self._last_runtime_gate_reason is not None:
                self._log_verbose("info", "KirbyAM: gameplay-active state restored; resuming normal watcher flow")
                await self._display_client_message(ctx, "Item sending resumed")
                self._last_runtime_gate_reason = None

            await sync_copy_room_ownership(ctx, self._received_item_history_ready)
            await sync_phone_ownership(ctx, self._received_item_history_ready)
            await self._reconcile_native_shard_ownership(ctx)
            await self._reconcile_native_map_ownership(ctx)
            await self._reconcile_vitality_ownership(ctx)
            await self._enforce_no_extra_lives(ctx)
            await self._enforce_health_range(ctx)
            death_link_was_pending = self._death_link_enabled is True and self._incoming_death_link_pending
            await self._apply_pending_death_link(ctx)
            await self._poll_and_send_local_death_link(ctx)

            await self._poll_saved_chest_locations(ctx)

            # Boss defeat location polling via transport register
            await self._poll_boss_defeat_locations(ctx)

            # Major chest location polling via dedicated major_chest_flags transport register
            await self._poll_major_chest_locations(ctx)

            # Minor chest location polling via exact source events
            await self._poll_minor_chest_locations(ctx)

            # Ground item location polling & server sync (Issue #382)
            await self._poll_ground_item_locations(ctx)

            # Vitality chest location polling via dedicated vitality_chest_flags transport register
            await self._poll_vitality_chest_locations(ctx)

            # Sound Player chest location polling via dedicated sound_player_chest_flags register
            await self._poll_sound_player_chest_locations(ctx)

            # Hub switch location polling via dedicated hub_switch_flags register
            await self._poll_hub_switch_locations(ctx)

            await self._reconcile_lever_activations(ctx)
            await poll_goal_games(ctx)
            await poll_miniboss_checks(ctx)
            # Physical lever checks remain independent of native wall ownership.
            await self._poll_lever_locations(ctx)

            # Share one gVisitedDoors read for area-first-visit and room-sanity polling.
            self._cached_room_visit_flags_view = None

            # Area-first-visit location polling via native gVisitedDoors bit 15.
            await self._poll_area_visit_locations(ctx)

            # Room-sanity location polling via native gVisitedDoors bit 15.
            await self._poll_room_sanity_locations(ctx)

            # Native transition attempts, including Area Key denials.
            await self._poll_transition_attempt_events(ctx)

            # Room entry logging (always file-only via NoStream=True).
            await self._poll_room_entry_logging(ctx)

            # Candidate discovery for non-shard boss defeat signals.
            await self._probe_boss_defeat_candidates(ctx)

            # Research-first observational probes for in-game unsafe delivery windows.
            await self._probe_unsafe_delivery_candidates(ctx)

            # Completely-random reroll telemetry logging from runtime swallow hook.
            await self._poll_enemy_ability_reroll_events(ctx)

            # Item delivery (mailbox protocol)
            if death_link_was_pending or (self._death_link_enabled is True and self._incoming_death_link_pending):
                # The earlier gameplay snapshot predates DeathLink's HP write.
                # Keep ACK/recovery processing, but wait for a fresh alive tick
                # before offering another item. Also catch links queued while
                # the intervening location polls were awaiting bridge IO.
                await self._deliver_items(ctx, allow_new_writes=False)
            else:
                self._delivery_burst_active = True
                try:
                    await self._deliver_items(ctx)
                finally:
                    self._delivery_burst_active = False

            await self._poll_interactive_links(ctx)
            await self._poll_kirby_color_damage_and_respawn_triggers(ctx)
            await self._poll_ability_decay_telemetry(ctx)
            await self._poll_amnesia_telemetry(ctx)

            # Audio is best-effort and runs after delivery. A connector error
            # cannot change the receipt cursor or defer any gameplay work.
            await self._pump_receipt_sounds(ctx)
            await self._pump_receipt_visuals(ctx)

            # Goal reporting
            await self._maybe_report_goal(ctx, ai_state_override=ai_state)
            self._last_watcher_transport_error = None
        except (runtime.PollExpired, ConnectionClosed):
            # A room disconnect can raise while a stock WebSocket send drains.
            self._mark_bizhawk_watcher_transport_error("expired_runtime_poll")
            return
        except bizhawk.RequestFailedError as exc:
            reason = exc.args[0] if exc.args else "request_failed"
            if self._mark_bizhawk_watcher_transport_error(reason):
                self._log_verbose(
                    "info",
                    "KirbyAM: BizHawk request failed during watcher tick; waiting for reconnect (%s)",
                    reason,
                )
            return
        except bizhawk.NotConnectedError:
            if self._mark_bizhawk_watcher_transport_error("not_connected"):
                self._log_verbose(
                    "info",
                    "KirbyAM: BizHawk disconnected during watcher tick; waiting for reconnect",
                )
            return
        finally:
            runtime.active_poll.reset(token)

    # --------------------------
    # Runtime configuration and gameplay mode sync
    # --------------------------

    async def _sync_death_link_setting(self, ctx: "BizHawkClientContext") -> None:
        """Mirror slot_data death_link into AP DeathLink tag state with de-dupe."""

        self._sync_death_link_event_session(ctx)
        enabled = self._death_link_slot_enabled(ctx)

        if self._death_link_enabled is enabled:
            return

        session = self._authenticated_session_key(ctx)
        socket = ctx.server.socket
        await ctx.update_death_link(enabled)
        runtime.check_poll()
        if (not self._server_session_ready(ctx) or ctx.server.socket is not socket
                or self._authenticated_session_key(ctx) != session):
            return
        self._death_link_enabled = enabled
        if not enabled:
            self._incoming_death_link_pending = False
            self._last_local_alive_state = None
            self._suppress_next_local_death_send = False
        self._log_client("info", "KirbyAM: DeathLink %s", "enabled" if enabled else "disabled")

    async def _sync_enemy_copy_ability_runtime_config(self, ctx: "BizHawkClientContext") -> None:
        """Write enemy copy-ability runtime config into payload mailbox fields."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return

        policy = slot_data.get("enemy_copy_ability_policy")
        if not isinstance(policy, dict):
            return
        try:
            mode = int(policy.get("mode", 0)) & 0xFFFFFFFF
            seed = int(policy.get("seed", 0)) & 0xFFFFFFFFFFFFFFFF
            no_ability_weight = int(policy.get("ability_randomization_no_ability_weight", 0)) & 0xFFFFFFFF
            allowed_abilities_raw = policy.get("allowed_abilities", [])
        except (TypeError, ValueError):
            return

        allowed_names = (name for name in allowed_abilities_raw if isinstance(name, str)) if isinstance(
            allowed_abilities_raw, (list, tuple, set),
        ) else ()
        allowed_mask = runtime_ability_mask(allowed_names, strict=False)
        ability_gating_enabled = self._coerce_bool(slot_data.get("ability_gating", True), True)
        gate_master_enabled = self._coerce_bool(slot_data.get("gate_master_ability", False), False)
        gateable_abilities = (
            resolve_slot_gateable_abilities(slot_data.get("ability_gateable_abilities"))
            if (ability_gating_enabled or gate_master_enabled)
            else ()
        )
        gated_mask = runtime_ability_mask(gateable_abilities)
        master_bit = 1 << 26
        if gated_mask & master_bit:
            if self._master_gate_rom_confirmed is None:
                profile = self._active_rom_profile(ctx)
                try:
                    marker = (
                        await runtime.read(
                            ctx.bizhawk_ctx,
                            [(profile.extension_offset("master_gate_info"), 4, "ROM")],
                        )
                    )[0]
                except bizhawk.RequestFailedError:
                    return
                self._master_gate_rom_confirmed = bytes(marker) == b"APM1"
                if not self._master_gate_rom_confirmed:
                    self._log_client(
                        "warning",
                        "KirbyAM: Master ability gating requires a regenerated ROM patch; "
                        "skipping Master gate bit to avoid Dark Mind softlock.",
                    )
            if not self._master_gate_rom_confirmed:
                gated_mask &= ~master_bit
        unlocked_mask = runtime_ability_mask(
            (name for item in ctx.items_received
             if (item_id := self._coerce_u32(getattr(item, "item", None))) is not None
             if (name := ABILITY_UNLOCK_NAME_BY_ITEM_ID.get(item_id)) is not None),
        )

        seed_lo = seed & 0xFFFFFFFF
        seed_hi = (seed >> 32) & 0xFFFFFFFF
        signature = (
            mode,
            seed_lo,
            seed_hi,
            no_ability_weight,
            allowed_mask,
            ability_gating_enabled,
            gated_mask,
            unlocked_mask,
        )
        mode_addr = self._transport_addr("ability_randomization_mode_runtime")
        seed_lo_addr = self._transport_addr("ability_randomization_seed_lo_runtime")
        seed_hi_addr = self._transport_addr("ability_randomization_seed_hi_runtime")
        weight_addr = self._transport_addr("ability_randomization_no_ability_weight_runtime")
        mask_addr = self._transport_addr("ability_randomization_allowed_mask_runtime")
        gate_addr = self._transport_addr("ability_gate_mask_runtime")
        unlock_addr = self._transport_addr("ability_unlock_mask_runtime")
        rng_state_addr = self._transport_addr("ability_randomization_rng_state_runtime")
        if None in (mode_addr, seed_lo_addr, seed_hi_addr, weight_addr, mask_addr, gate_addr, unlock_addr, rng_state_addr):
            return

        unchanged = self._last_ability_runtime_config_signature == signature
        if unchanged:
            self._ability_runtime_config_revalidate_counter += 1
            if self._ability_runtime_config_revalidate_counter < _ABILITY_RUNTIME_CONFIG_REVALIDATE_TICKS:
                return

        roll_addresses = (mode_addr, seed_lo_addr, seed_hi_addr, weight_addr, mask_addr)
        roll_policy = (mode, seed_lo, seed_hi, no_ability_weight, allowed_mask)
        addresses = (*roll_addresses, gate_addr, unlock_addr)
        desired = (*roll_policy, gated_mask, unlocked_mask)
        raw = await runtime.read(ctx.bizhawk_ctx, [(addr, 4, "System Bus") for addr in addresses])
        observed = tuple(self._u32_le(word) for word in raw)
        self._ability_runtime_config_revalidate_counter = 0
        if observed == desired:
            self._last_ability_runtime_config_signature = signature
            return

        self._log_verbose("info", "KirbyAM: %s; synchronizing runtime ability configuration",
                          "mailbox drift detected" if unchanged else "ability configuration changed")
        writes = [(addr, value.to_bytes(4, "little"), "System Bus")
                  for addr, value in zip(addresses, desired)]
        # Ownership, reconnects and gate-mask repairs do not start a new roll
        # stream. A real change to the policy stored in RAM does.
        if observed[:len(roll_policy)] != roll_policy:
            writes.append((rng_state_addr, bytes(4), "System Bus"))
        await runtime.write(ctx.bizhawk_ctx, writes)
        self._last_ability_runtime_config_signature = signature

    async def _poll_transition_attempt_events(self, ctx: "BizHawkClientContext") -> None:
        """Log ROM-reported transition attempts and notify on missing Area Keys."""
        counter_addr = self._transport_addr("transition_event_counter_runtime")
        ring_addr = self._transport_addr("transition_event_ring_runtime")
        cookie_addr = self._transport_addr("transition_event_telemetry_cookie_runtime")
        if counter_addr is None or ring_addr is None or cookie_addr is None:
            return

        try:
            cookie_raw, counter_raw = (await runtime.read(ctx.bizhawk_ctx, [
                (cookie_addr, 4, "System Bus"),
                (counter_addr, 4, "System Bus"),
            ]))
        except (bizhawk.RequestFailedError, bizhawk.ConnectorError, bizhawk.SyncError, TypeError, AttributeError):
            return
        if len(cookie_raw) != 4 or len(counter_raw) != 4:
            return
        if self._u32_le(cookie_raw) != 0x54524E31:
            return
        event_counter = self._u32_le(counter_raw)
        window = compute_event_ring_window(
            self._last_transition_event_counter,
            event_counter,
            8,
            replay_on_baseline=False,
            replay_on_regression=False,
            inclusive_start=True,
        )
        if not window.sequences:
            self._last_transition_event_counter = event_counter
            return
        if window.dropped:
            self._log_verbose(
                "info",
                "KirbyAM: transition telemetry ring overran; %d attempt(s) are no longer available.",
                window.dropped,
            )
        for sequence in window.sequences:
            slot_addr = ring_addr + ((sequence % 8) * 12)
            try:
                raw = (await runtime.read(ctx.bizhawk_ctx, [
                    (slot_addr, 12, "System Bus"),
                ]))[0]
            except (bizhawk.RequestFailedError, bizhawk.ConnectorError, bizhawk.SyncError, TypeError, AttributeError):
                return
            if len(raw) != 12:
                return
            slot_sequence = self._u32_le(raw[0:4])
            if slot_sequence != sequence:
                continue
            packed_rooms = self._u32_le(raw[4:8])
            source_room = packed_rooms >> 16
            destination_room = packed_rooms & 0xFFFF
            metadata = self._u32_le(raw[8:12])
            method_id = metadata & 0xF
            allowed = bool((metadata >> 4) & 1)
            reason_id = (metadata >> 5) & 0xF
            method = {
                0: "unclassified transition",
                1: "warp star",
                2: "cannon",
                3: "wind chute",
                4: "Mirror Shard",
                5: "door/special transition",
            }.get(method_id, f"unknown method {method_id}")
            reason = {
                0: "same-area allowance",
                1: "destination is unkeyed; hub/escape route allowed",
                2: "missing destination Area Key",
                3: "destination Area Key present",
                4: "destination is outside the Area Key set",
                5: "room-area metadata unavailable; fail-open compatibility path",
                6: "Area Keys disabled for this seed",
            }.get(reason_id, f"reason {reason_id}")
            self._log_verbose(
                "info",
                "KirbyAM: area transition attempt %s: method=%s source=0x%04X destination=0x%04X reason=%s.",
                "allowed" if allowed else "denied",
                method,
                source_room,
                destination_room,
                reason,
            )
            if allowed and method_id in (0, 1, 2, 5):
                if not hasattr(self, "_recent_portal_transition_events"):
                    self._recent_portal_transition_events = {}
                self._recent_portal_transition_events[(source_room, destination_room)] = time.monotonic()
            if not allowed and reason_id == 2 and self._area_keys_enabled(ctx):
                # Resolve the destination's ROM doorsIdx through the same room
                # metadata table used by room-entry reporting. Unknown rooms
                # stay silent rather than naming the wrong key.
                doors_idx_read = self._active_rom_profile(ctx).room_props_doors_idx_read(
                    destination_room,
                    stride=_ROOM_PROPS_STRIDE,
                    doors_idx_offset=_ROOM_PROPS_DOORS_IDX_OFFSET,
                )
                try:
                    doors_idx_raw = (await runtime.read(ctx.bizhawk_ctx, [doors_idx_read]))[0]
                except (bizhawk.RequestFailedError, bizhawk.ConnectorError, bizhawk.SyncError, TypeError, AttributeError):
                    continue
                if len(doors_idx_raw) != 2:
                    continue
                doors_idx = int.from_bytes(doors_idx_raw, "little")
                area_id = self._room_area_id_by_doors_idx.get(doors_idx)
                area_name = AREA_NAME_BY_ID.get(area_id) if area_id is not None else None
                if area_name is None:
                    continue
                signature = (source_room, destination_room)
                now = time.monotonic()
                if now - self._transition_notice_last_at.get(signature, 0.0) < 1.0:
                    continue
                self._transition_notice_last_at[signature] = now
                try:
                    await runtime.display_message(ctx.bizhawk_ctx, f"You need the {area_name} Area Key.")
                except (bizhawk.RequestFailedError, bizhawk.ConnectorError, bizhawk.SyncError, TypeError, AttributeError):
                    pass
        self._last_transition_event_counter = event_counter

    async def _poll_enemy_ability_reroll_events(self, ctx: "BizHawkClientContext") -> None:
        """Log file-only ability telemetry events emitted by the runtime hook."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return
        if int(slot_data.get("ability_randomization_mode", 0)) not in (1, 2):
            return

        counter_addr = self._transport_addr("ability_reroll_event_counter_runtime")
        source_addr_addr = self._transport_addr("ability_reroll_source_addr_runtime")
        ability_id_addr = self._transport_addr("ability_reroll_ability_id_runtime")
        if None in (counter_addr, source_addr_addr, ability_id_addr):
            return
        source_kind_addr = self._transport_addr("ability_reroll_source_kind_runtime")
        callsite_pc_addr = self._transport_addr("ability_reroll_callsite_pc_runtime")
        kirby_index_addr = self._transport_addr("ability_reroll_kirby_index_runtime")

        counter_raw = (await runtime.read(ctx.bizhawk_ctx, [
            (counter_addr, 4, "System Bus"),
        ]))[0]
        event_counter = self._u32_le(counter_raw)
        window = compute_event_ring_window(
            self._last_ability_reroll_event_counter,
            event_counter,
            1,
            replay_on_baseline=False,
            replay_on_regression=False,
            inclusive_start=True,
        )
        if not window.sequences:
            self._last_ability_reroll_event_counter = event_counter
            return

        payload_reads = [
            (source_addr_addr, 4, "System Bus"),
            (ability_id_addr, 4, "System Bus"),
        ]
        if source_kind_addr is not None:
            payload_reads.append((source_kind_addr, 4, "System Bus"))
        if callsite_pc_addr is not None:
            payload_reads.append((callsite_pc_addr, 4, "System Bus"))
        if kirby_index_addr is not None:
            payload_reads.append((kirby_index_addr, 4, "System Bus"))
        payload_raw = await runtime.read(ctx.bizhawk_ctx, payload_reads)

        source_raw = payload_raw[0]
        ability_raw = payload_raw[1]
        source_kind = 0
        callsite_pc = 0
        kirby_index = 0xFFFFFFFF
        next_idx = 2
        if source_kind_addr is not None:
            source_kind = self._u32_le(payload_raw[next_idx])
            next_idx += 1
        if callsite_pc_addr is not None:
            callsite_pc = self._u32_le(payload_raw[next_idx])
            next_idx += 1
        if kirby_index_addr is not None:
            kirby_index = self._u32_le(payload_raw[next_idx])

        source_addr = self._u32_le(source_raw)
        ability_id = self._u32_le(ability_raw) & 0x1F
        normalized_source_addr = normalize_gba_rom_address(source_addr)
        ability_map = self._ability_source_addr_to_key(ctx)
        enemy_name = ability_map.get(source_addr)
        if enemy_name is None:
            enemy_name = ability_map.get(normalized_source_addr)
        if enemy_name is None:
            if source_kind == 2:
                enemy_name = f"UNKNOWN_NULL_SRC_0x{source_addr:08X}"
            elif source_kind == 3:
                enemy_name = f"UNKNOWN_NON_EWRAM_SRC_0x{source_addr:08X}"
            else:
                enemy_name = f"UNKNOWN_0x{source_addr:08X}"
        ability_name = _ABILITY_ID_TO_NAME.get(ability_id, f"Ability_{ability_id}")
        kirby_label = "Kirby"
        if kirby_index <= 3:
            kirby_label = f"Kirby P{kirby_index + 1}"

        if window.dropped:
            self._log_verbose(
                "info",
                "KirbyAM: %d reroll event(s) occurred between polls; only the most recent is available.",
                window.dropped,
            )
        if source_kind == 4:
            statue_ability_id = source_addr & 0x1F
            statue_ability_name = _ABILITY_ID_TO_NAME.get(statue_ability_id, f"Ability_{statue_ability_id}")
            self._log_verbose(
                "info",
                "%s touched %s Statue. Ability grant resolved to %s.",
                kirby_label,
                statue_ability_name,
                ability_name,
            )
            if statue_ability_id != 0 and ability_id == 0:
                self._log_verbose(
                    "info",
                    "%s statue grant for %s was suppressed by ability gating (resolved to no ability).",
                    kirby_label,
                    statue_ability_name,
                )
        else:
            self._log_verbose(
                "info",
                "%s swallowed a %s. Ability was rerolled to %s.",
                kirby_label,
                enemy_name,
                ability_name,
            )
        if source_kind != 4 and enemy_name.startswith("UNKNOWN"):
            self._log_verbose(
                "info",
                "KirbyAM reroll telemetry detail: kirby_index=%d, source_kind=%s(%d), callsite=0x%08X, raw_source=0x%08X.",
                kirby_index,
                _ABILITY_REROLL_SOURCE_KIND_TO_LABEL.get(source_kind, "UNRECOGNIZED"),
                source_kind,
                callsite_pc,
                source_addr,
            )
        self._last_ability_reroll_event_counter = event_counter

    async def _enforce_no_extra_lives(self, ctx: "BizHawkClientContext") -> None:
        if not self._no_extra_lives_enabled(ctx):
            return

        lives_addr = data.native_ram_addresses.get("kirby_lives_native")
        if lives_addr is None:
            return

        current_lives_raw = (await runtime.read(ctx.bizhawk_ctx, [(lives_addr, 1, "System Bus")]))[0]
        current_lives = int.from_bytes(current_lives_raw[:1], "little", signed=False)
        if current_lives == 0:
            return

        await runtime.write(ctx.bizhawk_ctx, [(lives_addr, (0).to_bytes(1, "little"), "System Bus")])

        self._log_verbose(
            "info",
            "KirbyAM debug: no-extra-lives clamped native lives from %s to 0",
            current_lives,
        )

    async def _enforce_health_range(self, ctx: "BizHawkClientContext") -> None:
        """Reconcile connected post-tutorial health using the canonical bounds.

        Defaults leave native behavior untouched. The current payload uses the
        same health bounds and mailbox layout.
        """
        if not await self._health_protocol_ready(ctx):
            return
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return
        try:
            health_range = _slot_vitality_plan(slot_data)
        except ValueError:
            # Invalid/unrecognized slot data must never produce unsafe HP writes.
            return
        if health_range == resolve_vitality_plan():
            return

        vitality_addr = data.native_ram_addresses.get(_KIRBY_VITALITY_COUNTER_ADDR_KEY)
        hp_addr = data.native_ram_addresses.get(_KIRBY_HP_ADDR_KEY)
        max_hp_addr = data.native_ram_addresses.get(_KIRBY_MAX_HP_ADDR_KEY)
        if vitality_addr is None or hp_addr is None or max_hp_addr is None:
            return

        results = await runtime.read(ctx.bizhawk_ctx, [
            (vitality_addr, _KIRBY_VITALITY_COUNTER_READ_WIDTH, "System Bus"),
            (hp_addr, _KIRBY_HP_READ_WIDTH, "System Bus"),
            (max_hp_addr, _KIRBY_MAX_HP_READ_WIDTH, "System Bus"),
        ])
        vitality_raw, hp_raw, max_hp_raw = results

        vitality_count = int.from_bytes(vitality_raw[:2], "little", signed=False)
        current_hp = self._s8(hp_raw)
        current_max_hp = self._s8(max_hp_raw)

        desired_vitality_count, desired_hp, desired_max_hp = reconcile_health(
            health_range, vitality_count, current_hp, current_max_hp,
        )
        writes: list[tuple[int, bytes, str]] = []
        if vitality_count != desired_vitality_count:
            writes.append((vitality_addr, desired_vitality_count.to_bytes(2, "little"), "System Bus"))
        if current_max_hp != desired_max_hp:
            writes.append((max_hp_addr, bytes([desired_max_hp]), "System Bus"))
        if current_hp != desired_hp:
            writes.append((hp_addr, bytes([desired_hp]), "System Bus"))

        if writes:
            # Guard the snapshot atomically: a hit/death/respawn or vitality
            # delivery between read and write must not be overwritten or revived.
            applied = await runtime.guarded_write(ctx.bizhawk_ctx, writes, [
                (vitality_addr, vitality_raw, "System Bus"),
                (hp_addr, hp_raw, "System Bus"),
                (max_hp_addr, max_hp_raw, "System Bus"),
            ])
            if not applied:
                return  # Re-read and reconcile on the next gameplay tick.
            self._session.damage_link_prev_hp = desired_hp
            self._color_trigger_prev_hp = desired_hp
            self._log_verbose(
                "info",
                "KirbyAM debug: health range %s..%s reconciled vitality %s->%s, max_hp %s->%s, hp %s->%s",
                health_range.minimum, health_range.maximum,
                vitality_count, desired_vitality_count,
                current_max_hp, desired_max_hp, current_hp, desired_hp,
            )

    @staticmethod
    def _s8(value: bytes) -> int:
        if not value:
            return 0
        return int.from_bytes(value[:1], "little", signed=True)

    async def _sync_challenge_runtime_config(self, ctx: "BizHawkClientContext") -> None:
        """Derive trap policy from health bounds; retain the native mailbox ABI."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return

        if not any(key in slot_data for key in ("minimum_health", "maximum_health", "no_extra_lives")):
            return

        try:
            health_range = _slot_vitality_plan(slot_data)
        except ValueError:
            return
        suppress_health_down = int(health_range.minimum == 1)
        no_extra_lives = (1 if self._no_extra_lives_enabled(ctx) else 0) & 0xFFFFFFFF
        signature = (suppress_health_down, no_extra_lives)

        # Always synchronize explicit off values to prevent stale non-zero mailbox
        # values from previous sessions affecting runtime trap behavior.

        one_hit_addr = self._transport_addr("one_hit_mode_runtime")
        no_extra_lives_addr = self._transport_addr("no_extra_lives_runtime")
        if one_hit_addr is None or no_extra_lives_addr is None:
            return

        if self._last_challenge_runtime_config_signature == signature:
            self._challenge_runtime_config_revalidate_counter += 1
            if self._challenge_runtime_config_revalidate_counter < _CHALLENGE_RUNTIME_CONFIG_REVALIDATE_TICKS:
                return
            self._challenge_runtime_config_revalidate_counter = 0

            one_hit_raw, no_extra_lives_raw = await runtime.read(ctx.bizhawk_ctx, [
                (one_hit_addr, 4, "System Bus"),
                (no_extra_lives_addr, 4, "System Bus"),
            ])
            if (
                self._u32_le(one_hit_raw) == suppress_health_down
                and self._u32_le(no_extra_lives_raw) == no_extra_lives
            ):
                return

        self._challenge_runtime_config_revalidate_counter = 0
        await runtime.write(ctx.bizhawk_ctx, [
            (one_hit_addr, suppress_health_down.to_bytes(4, "little"), "System Bus"),
            (no_extra_lives_addr, no_extra_lives.to_bytes(4, "little"), "System Bus"),
        ])
        self._last_challenge_runtime_config_signature = signature

    # --------------------------
    # DeathLink synchronization
    # --------------------------

    def _load_death_link_flavor_templates(self) -> list[str]:
        """Load outgoing DeathLink flavor text templates from data file."""

        fallback = ["{player} was defeated."]
        try:
            loaded = load_json_data("deathlink_flavor_text.json")
        except Exception:
            self._log_verbose(
                "warning",
                "KirbyAM: failed to load DeathLink flavor text file; using fallback text",
                exc_info=True,
            )
            return fallback

        templates_raw: list[object]
        if isinstance(loaded, list):
            templates_raw = loaded
        elif isinstance(loaded, dict):
            maybe_templates = loaded.get("templates", [])
            templates_raw = maybe_templates if isinstance(maybe_templates, list) else []
        else:
            templates_raw = []

        templates: list[str] = []
        for entry in templates_raw:
            if isinstance(entry, str):
                normalized = entry.strip()
                if normalized:
                    templates.append(normalized)

        valid_templates: list[str] = []
        skipped_without_placeholder = 0
        for template in templates:
            if "{player}" in template:
                valid_templates.append(template)
            else:
                skipped_without_placeholder += 1

        if skipped_without_placeholder:
            self._log_verbose(
                "warning",
                "KirbyAM: skipped %d DeathLink flavor text template(s) without '{player}' placeholder",
                skipped_without_placeholder,
            )

        if not valid_templates:
            self._log_verbose(
                "warning",
                "KirbyAM: DeathLink flavor text pool empty; using fallback text"
            )
            return fallback

        return valid_templates

    def _build_outgoing_death_link_cause(self, ctx: "BizHawkClientContext") -> str:
        """Build randomized outgoing DeathLink cause text for remote players."""
        if not self._death_link_flavor_templates:
            self._death_link_flavor_templates = ["{player} was defeated."]
        template = random.choice(self._death_link_flavor_templates)
        sender_name = self._player_name(ctx, int(getattr(ctx, "slot", 0) or 0))
        return template.replace("{player}", sender_name)

    def _sync_death_link_event_session(self, ctx: "BizHawkClientContext") -> None:
        """Keep replay suppression across transport reconnects, not across slots."""
        session = self._authenticated_session_key(ctx)
        if session != self._death_link_event_session:
            self._death_link_event_session = session
            self._received_death_links.clear()
            self._sent_death_links.clear()
            self._incoming_death_link_pending = False
            self._last_local_alive_state = None
            self._suppress_next_local_death_send = False

    def _death_link_slot_enabled(self, ctx: "BizHawkClientContext") -> bool:
        slot = getattr(ctx, "slot_data", None)
        return isinstance(slot, dict) and self._coerce_bool(slot.get("death_link", False), False)

    def _queue_incoming_death_link(self, args: dict) -> None:
        """Queue an incoming DeathLink event for safe application during gameplay-active ticks."""
        tags = args.get("tags")
        if not isinstance(tags, (list, tuple, set)) or "DeathLink" not in tags:
            return

        payload = args.get("data")
        if not isinstance(payload, dict):
            return

        event_time_raw = payload.get("time")
        event_time: float | None = None
        if isinstance(event_time_raw, (int, float)):
            event_time = float(event_time_raw)
        elif isinstance(event_time_raw, str):
            try:
                event_time = float(event_time_raw)
            except ValueError:
                event_time = None

        source = payload.get("source")
        if event_time is None or not math.isfinite(event_time) or not isinstance(source, str) or not source:
            return

        # CommonClient forwards the raw Bounced packet even when it suppresses
        # its UI echo. Player clocks are independent: compare event identities,
        # not chronological order across peers.
        identity = (event_time, source)
        if identity in self._sent_death_links or identity in self._received_death_links:
            return
        self._received_death_links.append(identity)
        self._incoming_death_link_pending = True

    async def _death_link_snapshot(
        self, ctx: KirbyAmBizHawkClientContext,
    ) -> tuple[int, int, list[tuple[int, bytes, str]]] | None:
        """Read native gameplay and HP together, retaining the write guards."""
        guards: list[tuple[int, bytes, str]] = []
        active, reason, _ = await self._runtime_gameplay_state(ctx, evidence_guards=guards)
        hp_addr = self._native_addr(_KIRBY_HP_ADDR_KEY)
        if hp_addr is None or self._native_addr(_DEMO_PLAYBACK_FLAGS_ADDR_KEY) is None:
            return None
        hp = next((raw for addr, raw, _ in guards if addr == hp_addr), None)
        if hp is None or len(hp) != _KIRBY_HP_READ_WIDTH:
            return None
        # A zero HP value on the title screen or in credits is not a death.
        if not active and reason != "non_gameplay_kirby_dead":
            return None
        return hp_addr, self._s8(hp), guards

    def _consume_death_link_while_dead(self) -> None:
        # A link received while already dead belongs to that death, not the next life.
        self._incoming_death_link_pending = False
        self._last_local_alive_state = False
        self._suppress_next_local_death_send = False

    async def _apply_pending_death_link(self, ctx: "BizHawkClientContext") -> None:
        """Apply a queued link only while the observed gameplay is still current."""
        if self._death_link_enabled is not True or not self._incoming_death_link_pending:
            return
        snapshot = await self._death_link_snapshot(ctx)
        if snapshot is None:
            return
        hp_addr, hp, guards = snapshot
        if hp <= 0:
            self._consume_death_link_while_dead()
            return
        if not await runtime.guarded_write(ctx.bizhawk_ctx, [(hp_addr, b"\0", "System Bus")], guards):
            return
        self._incoming_death_link_pending = False
        self._suppress_next_local_death_send = True
        self._session.damage_link_suppress_until_respawn = True
        self._session.damage_link_prev_hp = 0
        self._log_verbose("info", "KirbyAM: applied incoming DeathLink (hp_addr=0x%08X)", hp_addr)

    async def _poll_and_send_local_death_link(self, ctx: "BizHawkClientContext") -> None:
        """Send DeathLink once per observed gameplay death, with loop suppression."""
        if self._death_link_enabled is not True:
            return
        snapshot = await self._death_link_snapshot(ctx)
        if snapshot is None:
            self._last_local_alive_state = None
            self._suppress_next_local_death_send = False
            return
        _, hp, _ = snapshot
        alive_now = hp > 0
        if not alive_now and self._incoming_death_link_pending:
            self._consume_death_link_while_dead()
            return

        if self._last_local_alive_state is None:
            self._last_local_alive_state = alive_now
            if not alive_now:
                # An incoming link can be applied before the first alive poll.
                # Its echo suppression belongs to that death only.
                self._suppress_next_local_death_send = False
            return

        if self._last_local_alive_state and not alive_now:
            if self._suppress_next_local_death_send:
                self._suppress_next_local_death_send = False
            else:
                cause = self._build_outgoing_death_link_cause(ctx)
                self._log_verbose("info", "KirbyAM: sending outgoing DeathLink with flavored cause")
                await self._send_local_death_link(ctx, cause)

        if not alive_now:
            # A link may kill a freshly respawned Kirby before an alive poll.
            # Consume suppression even when the prior observation was dead.
            self._suppress_next_local_death_send = False
        self._last_local_alive_state = alive_now

    async def _send_local_death_link(self, ctx: "BizHawkClientContext", cause: str) -> None:
        """Register the outbound identity before sending, even if the server echoes immediately."""
        if not ctx.server or not ctx.server.socket:
            return
        event_time = time.time()
        source = self._player_name(ctx, ctx.slot)
        self._sent_death_links.append((event_time, source))
        ctx.last_death_link = event_time  # Keep the common client's native UI suppression.
        await runtime.send_msgs(ctx, [{
            "cmd": "Bounce", "tags": ["DeathLink"],
            "data": {"time": event_time, "source": source, "cause": cause},
        }])

    # --------------------------
    # Interactive links (DamageLink, EnergyLink, KnockbackLink)
    # --------------------------

    def _effective_damage_link_enabled(self, ctx: Any) -> bool:
        """Return whether DamageLink is enabled via runtime override or slot data."""
        override = self._session.damage_link_override
        if override is not None:
            return bool(override)
        slot_data = getattr(ctx, "slot_data", None)
        return isinstance(slot_data, dict) and self._coerce_bool(slot_data.get("damage_link", False), False)

    def _effective_energy_link_enabled(self, ctx: Any) -> bool:
        """Return whether EnergyLink is enabled via runtime override or slot data."""
        override = self._session.energy_link_override
        if override is not None:
            return bool(override)
        slot_data = getattr(ctx, "slot_data", None)
        return isinstance(slot_data, dict) and self._coerce_bool(slot_data.get("energy_link", False), False)

    def _effective_knockback_link_enabled(self, ctx: Any) -> bool:
        """Return whether KnockbackLink is enabled via runtime override or slot data."""
        override = self._session.knockback_link_override
        if override is not None:
            return bool(override)
        slot_data = getattr(ctx, "slot_data", None)
        return isinstance(slot_data, dict) and self._coerce_bool(slot_data.get("knockback_link", False), False)

    def _reset_interactive_link_baselines(self) -> None:
        """Reset transient gameplay baselines for interactive links without dropping queued packets."""
        session = self._session
        session.damage_link_prev_hp = None
        session.damage_link_self_inflicted_hp = 0
        session.damage_link_suppress_until_respawn = False
        session.interactive_link_armed_trap_index = None
        session.knockback_link_in_hurt_anim = False
        session.energy_link_last_observed_battery = None
        session.energy_link_phone_owned = None

    def _sync_interactive_link_session(self, ctx: Any) -> None:
        """Reset interactive link state when switching to a different authenticated slot session."""
        session_key = self._authenticated_session_key(ctx)
        session = self._session
        if session_key == session.interactive_links_session:
            return
        session.interactive_links_session = session_key
        session.damage_link_enabled = None
        session.damage_link_override = None
        session.damage_link_buffered_points = 0
        session.damage_link_last_source = ""
        session.damage_link_last_applied_at = 0.0
        session.damage_link_prev_hp = None
        session.damage_link_self_inflicted_hp = 0
        session.damage_link_suppress_until_respawn = False
        session.interactive_link_armed_trap_index = None
        session.received_damage_links.clear()
        session.energy_link_enabled = None
        session.energy_link_override = None
        session.energy_link_subscribed_key = None
        session.energy_link_pool = None
        session.energy_link_pending_withdraw_requests.clear()
        session.energy_link_pending_refunds.clear()
        session.energy_link_queued_grants = 0
        session.energy_link_manual_commands.clear()
        session.energy_link_last_auto_withdraw_at = 0.0
        session.energy_link_drain_cooldown_until = 0.0
        session.energy_link_last_observed_battery = None
        session.energy_link_phone_owned = None
        session.knockback_link_enabled = None
        session.knockback_link_override = None
        session.knockback_link_pending = None
        session.knockback_link_last_applied_at = 0.0
        session.knockback_link_last_sent_at = 0.0
        session.knockback_link_in_hurt_anim = False
        session.received_knockback_links.clear()

    def _clear_disabled_interactive_link_state(
        self,
        *,
        damage_on: bool,
        energy_on: bool,
        knockback_on: bool,
    ) -> None:
        """Clear volatile buffers/subscriptions for any interactive link currently disabled."""
        session = self._session
        if not damage_on:
            session.damage_link_buffered_points = 0
            session.damage_link_last_source = ""
            session.damage_link_prev_hp = None
            session.damage_link_self_inflicted_hp = 0
            session.damage_link_suppress_until_respawn = False
        if not energy_on:
            session.energy_link_subscribed_key = None
            session.energy_link_manual_commands.clear()
            session.energy_link_last_observed_battery = None
            session.energy_link_phone_owned = None
            session.energy_link_pending_withdraw_requests.clear()
        if not knockback_on:
            session.knockback_link_pending = None
            session.knockback_link_in_hurt_anim = False

    def _current_energy_link_pool(self, ctx: Any) -> int | None:
        """Return the latest non-negative EnergyLink team pool balance from session or server data."""
        session = self._session
        if session.energy_link_pool is not None:
            return session.energy_link_pool
        stored = getattr(ctx, "stored_data", None)
        if isinstance(stored, dict):
            key = energy_link_storage_key(int(getattr(ctx, "team", 0) or 0))
            val = stored.get(key)
            if type(val) is int:
                return max(0, val)
        return None

    async def _sync_interactive_link_settings(self, ctx: "BizHawkClientContext") -> None:
        """Synchronize AP SharedDamage/EnergyLink/KnockbackLink tags and DataStorage subscription."""
        self._sync_interactive_link_session(ctx)
        session = self._session
        damage_on = self._effective_damage_link_enabled(ctx)
        energy_on = self._effective_energy_link_enabled(ctx)
        knockback_on = self._effective_knockback_link_enabled(ctx)
        team = int(getattr(ctx, "team", 0) or 0)
        storage_key = energy_link_storage_key(team)

        tags = getattr(ctx, "tags", None)
        current_tags = tags if isinstance(tags, set) else set()
        link_tags = {DAMAGE_LINK_TAG, ENERGY_LINK_TAG, KNOCKBACK_LINK_TAG}

        if (
            session.damage_link_enabled is damage_on
            and session.energy_link_enabled is energy_on
            and session.knockback_link_enabled is knockback_on
            and (not energy_on or session.energy_link_subscribed_key == storage_key)
        ):
            return

        if not damage_on and not energy_on and not knockback_on and not (current_tags & link_tags):
            session.damage_link_enabled = False
            session.energy_link_enabled = False
            session.knockback_link_enabled = False
            self._clear_disabled_interactive_link_state(
                damage_on=False, energy_on=False, knockback_on=False
            )
            return

        new_tags = set(current_tags)
        for enabled, tag in (
            (damage_on, DAMAGE_LINK_TAG),
            (energy_on, ENERGY_LINK_TAG),
            (knockback_on, KNOCKBACK_LINK_TAG),
        ):
            if enabled:
                new_tags.add(tag)
            else:
                new_tags.discard(tag)

        msgs: list[dict[str, Any]] = []
        if new_tags != current_tags:
            msgs.append({"cmd": "ConnectUpdate", "tags": sorted(new_tags)})
        if energy_on and session.energy_link_subscribed_key != storage_key:
            msgs.append({"cmd": "SetNotify", "keys": [storage_key]})
            msgs.append({"cmd": "Get", "keys": [storage_key]})

        if msgs:
            server = getattr(ctx, "server", None)
            socket = getattr(server, "socket", None)
            if server is None or socket is None:
                return
            session_key = self._authenticated_session_key(ctx)
            await runtime.send_msgs(ctx, msgs)
            runtime.check_poll()
            if (
                not self._server_session_ready(ctx)
                or getattr(getattr(ctx, "server", None), "socket", None) is not socket
                or self._authenticated_session_key(ctx) != session_key
            ):
                return
            if isinstance(tags, set):
                tags.clear()
                tags.update(new_tags)

        session.damage_link_enabled = damage_on
        session.energy_link_enabled = energy_on
        session.knockback_link_enabled = knockback_on
        if energy_on:
            session.energy_link_subscribed_key = storage_key
            if session.energy_link_pool is None:
                pool = self._current_energy_link_pool(ctx)
                if pool is not None:
                    session.energy_link_pool = pool
        self._clear_disabled_interactive_link_state(
            damage_on=damage_on, energy_on=energy_on, knockback_on=knockback_on
        )

    def _queue_incoming_damage_link(self, ctx: Any, args: dict[str, Any]) -> None:
        """Validate and buffer an incoming SharedDamage bounce packet."""
        if not self._effective_damage_link_enabled(ctx):
            return
        local_name = self._player_name(ctx, int(getattr(ctx, "slot", 0) or 0))
        parsed = parse_incoming_damage_link_packet(
            args,
            local_uuid=self._session.link_instance_uuid,
            local_player_name=local_name,
            seen_identities=self._session.received_damage_links,
        )
        if parsed is None:
            return
        points, source, _cause = parsed
        self._session.damage_link_buffered_points = min(
            DAMAGE_LINK_MAX_BUFFERED_POINTS,
            self._session.damage_link_buffered_points + points,
        )
        self._session.damage_link_last_source = source

    def _queue_incoming_knockback_link(self, ctx: Any, args: dict[str, Any]) -> None:
        """Validate and stage an incoming KnockbackLink bounce packet."""
        if not self._effective_knockback_link_enabled(ctx):
            return
        local_name = self._player_name(ctx, int(getattr(ctx, "slot", 0) or 0))
        now = _link_monotonic()
        parsed = parse_incoming_knockback_link_packet(
            args,
            local_uuid=self._session.link_instance_uuid,
            local_player_name=local_name,
            seen_identities=self._session.received_knockback_links,
            now=now,
        )
        if parsed is None:
            return
        vx, vy, source, cause = parsed
        self._session.knockback_link_pending = (vx, vy, source, cause, now)

    def _handle_energy_link_retrieved(self, ctx: Any, args: dict[str, Any]) -> None:
        """Update cached EnergyLink team balance from a Retrieved DataStorage reply."""
        keys = args.get("keys")
        if not isinstance(keys, dict):
            return
        storage_key = energy_link_storage_key(int(getattr(ctx, "team", 0) or 0))
        if storage_key not in keys:
            return
        value = keys[storage_key]
        self._session.energy_link_pool = max(0, value) if type(value) is int else 0

    def _handle_energy_link_set_reply(self, ctx: Any, args: dict[str, Any]) -> None:
        """Update cached EnergyLink balance and resolve any pending battery withdrawal reply."""
        storage_key = energy_link_storage_key(int(getattr(ctx, "team", 0) or 0))
        if args.get("key") != storage_key:
            return
        value = args.get("value")
        new_value = max(0, value) if type(value) is int else 0
        self._session.energy_link_pool = new_value

        req_id = args.get("kirbyam_energy_req")
        if not isinstance(req_id, str):
            return
        requested = self._session.energy_link_pending_withdraw_requests.pop(req_id, None)
        if requested is None:
            return
        orig_raw = args.get("original_value")
        orig_value = max(0, orig_raw) if type(orig_raw) is int else 0
        granted, refund = resolve_withdraw_reply(requested, orig_value, new_value)
        if granted > 0:
            self._session.energy_link_queued_grants += granted
        if refund > 0:
            self._session.energy_link_pending_refunds.append(refund)

    def _pending_delivery_item_id(self, ctx: Any) -> int | None:
        """Return the AP item ID currently pending acknowledgement in the ROM mailbox, if any."""
        if not self._delivery_pending:
            return None
        pending_index = self._delivery_pending_item_index
        items = getattr(ctx, "items_received", None)
        if (
            not isinstance(items, (list, tuple))
            or pending_index is None
            or not (0 <= pending_index < len(items))
        ):
            return None
        return self._coerce_u32(getattr(items[pending_index], "item", None))

    def _arm_trap_link_effect(self, ctx: Any, item_index: int, *, from_ack: bool) -> None:
        """Attribute local trap HP/battery effects so interactive links avoid echo or recharge races."""
        items = getattr(ctx, "items_received", None)
        if not isinstance(items, (list, tuple)) or not (0 <= item_index < len(items)):
            return
        item_id = self._coerce_u32(getattr(items[item_index], "item", None))
        if item_id is None:
            return
        session = self._session
        already_armed = session.interactive_link_armed_trap_index == item_index
        if from_ack and already_armed:
            session.interactive_link_armed_trap_index = None
            if item_id == _TRAP_BATTERY_DRAIN_ITEM_ID:
                session.energy_link_drain_cooldown_until = max(
                    session.energy_link_drain_cooldown_until,
                    _link_monotonic() + BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS,
                )
            return
        if item_id == _TRAP_HEALTH_DOWN_ITEM_ID:
            session.damage_link_self_inflicted_hp += 2
        elif item_id == _TRAP_BOMB_ITEM_ID:
            session.damage_link_suppress_until_respawn = True
        elif item_id == _TRAP_BATTERY_DRAIN_ITEM_ID:
            session.energy_link_drain_cooldown_until = max(
                session.energy_link_drain_cooldown_until,
                _link_monotonic() + BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS,
            )
        else:
            return
        session.interactive_link_armed_trap_index = None if from_ack else item_index

    def _on_delivered_item_offered(self, ctx: Any, offered_index: int) -> None:
        """Pre-arm interactive link trap suppression as soon as a trap enters the ROM mailbox."""
        self._arm_trap_link_effect(ctx, offered_index, from_ack=False)

    def _on_delivered_item_acknowledged(self, ctx: Any, delivered_index: int) -> None:
        """Finalize interactive link trap suppression when the ROM acknowledges delivery."""
        self._arm_trap_link_effect(ctx, delivered_index, from_ack=True)

    async def _send_local_damage_link(self, ctx: "BizHawkClientContext", damage_hp: int) -> None:
        """Broadcast an outbound SharedDamage bounce packet for *damage_hp* HP lost."""
        server = getattr(ctx, "server", None)
        if server is None or getattr(server, "socket", None) is None or damage_hp <= 0:
            return
        source = self._player_name(ctx, int(getattr(ctx, "slot", 0) or 0))
        packet = build_outgoing_damage_link_packet(
            damage_hp=damage_hp,
            source=source,
            local_uuid=self._session.link_instance_uuid,
            event_time=time.time(),
        )
        await runtime.send_msgs(ctx, [packet])

    async def _send_local_knockback_link(
        self, ctx: "BizHawkClientContext", snapshot: KirbyPhysicsSnapshot
    ) -> None:
        """Broadcast an outbound KnockbackLink bounce packet derived from *snapshot*."""
        server = getattr(ctx, "server", None)
        if server is None or getattr(server, "socket", None) is None:
            return
        source = self._player_name(ctx, int(getattr(ctx, "slot", 0) or 0))
        packet = build_outgoing_knockback_link_packet(
            xspeed=snapshot.xspeed,
            yspeed=snapshot.yspeed,
            facing_left=snapshot.facing_left,
            source=source,
            local_uuid=self._session.link_instance_uuid,
            event_time=time.time(),
        )
        await runtime.send_msgs(ctx, [packet])

    async def _read_kirby_physics_snapshot(
        self, ctx: "BizHawkClientContext"
    ) -> tuple[KirbyPhysicsSnapshot, int, bytes, list[tuple[int, bytes, str]]] | None:
        """Read Player 1 Kirby WRAM and global gameplay flags along with write-guard expectations."""
        profile = self._active_rom_profile(ctx)
        kirby_base = profile.ewram_addr("kirbys")
        current_room_addr = profile.ewram_addr("current_room")
        interlude_addr = profile.ewram_addr("in_game_interlude_task")
        pause_addr = profile.iwram_addr("pause_flags")
        main_flags_addr = profile.iwram_addr("main_flags")

        reads = [
            (kirby_base, KIRBY_STRUCT_SNAPSHOT_SIZE, "System Bus"),
            (current_room_addr, 2, "System Bus"),
            (interlude_addr, 4, "System Bus"),
            (pause_addr, 1, "System Bus"),
            (main_flags_addr, 4, "System Bus"),
        ]
        raw_values = await runtime.read(ctx.bizhawk_ctx, reads)
        if len(raw_values) != 5:
            return None
        kirby_raw, current_room_raw, interlude_raw, pause_raw, main_flags_raw = raw_values
        snapshot = decode_kirby_physics_snapshot(
            kirby_raw,
            current_room_raw=current_room_raw,
            interlude_raw=interlude_raw,
            pause_raw=pause_raw,
            main_flags_raw=main_flags_raw,
        )
        if snapshot is None:
            return None
        shared_guards = [
            (
                kirby_base + KIRBY_ROOM_ID_OFFSET,
                kirby_raw[KIRBY_ROOM_ID_OFFSET:KIRBY_ROOM_ID_OFFSET + 2],
                "System Bus",
            ),
            (current_room_addr, current_room_raw[:2], "System Bus"),
            (interlude_addr, interlude_raw[:4], "System Bus"),
            (pause_addr, pause_raw[:1], "System Bus"),
            (main_flags_addr, main_flags_raw[:4], "System Bus"),
        ]
        return snapshot, kirby_base, kirby_raw, shared_guards

    async def _handle_dead_tick_damage_link(self, ctx: "BizHawkClientContext") -> None:
        """Report organic HP lost on transition to 0 HP while suppressing trap/DeathLink echoes."""
        session = self._session
        if session.damage_link_enabled is not True:
            return
        if session.damage_link_suppress_until_respawn:
            session.damage_link_prev_hp = 0
            session.damage_link_self_inflicted_hp = 0
            return
        prev_hp = session.damage_link_prev_hp
        if prev_hp is not None and prev_hp > 0:
            hp_drop = prev_hp
            absorbed = min(hp_drop, session.damage_link_self_inflicted_hp)
            session.damage_link_self_inflicted_hp -= absorbed
            organic_drop = hp_drop - absorbed
            session.damage_link_prev_hp = 0
            if organic_drop > 0:
                await self._send_local_damage_link(ctx, organic_drop)
        else:
            session.damage_link_prev_hp = 0
            session.damage_link_self_inflicted_hp = 0

    async def _poll_damage_link(
        self,
        ctx: "BizHawkClientContext",
        snapshot: KirbyPhysicsSnapshot,
        kirby_base: int,
        kirby_raw: bytes,
        shared_guards: list[tuple[int, bytes, str]],
    ) -> None:
        """Broadcast organic local HP losses and apply buffered DamageLink hits non-lethally."""
        session = self._session
        hp = snapshot.hp
        if hp <= 0:
            await self._handle_dead_tick_damage_link(ctx)
            return

        prev_hp = session.damage_link_prev_hp
        pending_item_id = self._pending_delivery_item_id(ctx)
        if (
            session.damage_link_suppress_until_respawn
            and pending_item_id != _TRAP_BOMB_ITEM_ID
            and (prev_hp is None or prev_hp <= 0 or hp > prev_hp)
        ):
            session.damage_link_suppress_until_respawn = False
            session.damage_link_self_inflicted_hp = 0

        if prev_hp is not None and hp < prev_hp:
            hp_drop = prev_hp - hp
            absorbed = min(hp_drop, session.damage_link_self_inflicted_hp)
            session.damage_link_self_inflicted_hp -= absorbed
            organic_drop = hp_drop - absorbed
            if organic_drop > 0 and not session.damage_link_suppress_until_respawn:
                await self._send_local_damage_link(ctx, organic_drop)
        elif (
            prev_hp is not None
            and session.damage_link_self_inflicted_hp > 0
            and pending_item_id != _TRAP_HEALTH_DOWN_ITEM_ID
        ):
            session.damage_link_self_inflicted_hp = 0

        session.damage_link_prev_hp = hp

        if session.damage_link_buffered_points < DAMAGE_POINTS_PER_HP:
            return
        now = _link_monotonic()
        if (now - session.damage_link_last_applied_at) < DAMAGE_LINK_APPLY_COOLDOWN_SECONDS:
            return
        can_apply, _reason = can_apply_damage_link(snapshot)
        if not can_apply:
            return

        requested_hp = session.damage_link_buffered_points // DAMAGE_POINTS_PER_HP
        apply_hp = min(hp - 1, requested_hp)
        if apply_hp <= 0:
            return

        new_hp = hp - apply_hp
        hp_addr = kirby_base + KIRBY_HP_OFFSET
        guards = [*shared_guards, (hp_addr, kirby_raw[KIRBY_HP_OFFSET:KIRBY_HP_OFFSET + 1], "System Bus")]
        if not await runtime.guarded_write(ctx.bizhawk_ctx, [(hp_addr, bytes([new_hp]), "System Bus")], guards):
            return

        session.damage_link_buffered_points -= apply_hp * DAMAGE_POINTS_PER_HP
        session.damage_link_last_applied_at = now
        session.damage_link_prev_hp = new_hp
        source = session.damage_link_last_source or "an ally"
        await self._display_client_message(ctx, f"Damage Link: -{apply_hp} HP from {source}")

    async def _poll_knockback_link(
        self,
        ctx: "BizHawkClientContext",
        snapshot: KirbyPhysicsSnapshot,
        kirby_base: int,
        kirby_raw: bytes,
        shared_guards: list[tuple[int, bytes, str]],
    ) -> None:
        """Broadcast hurt-animation knockback edges and apply pending KnockbackLink impulses."""
        session = self._session
        now = _link_monotonic()
        in_hurt = snapshot.hp > 0 and snapshot.animation_index in KIRBY_HURT_ANIMATION_INDICES
        was_in_hurt = session.knockback_link_in_hurt_anim
        session.knockback_link_in_hurt_anim = in_hurt

        if (
            in_hurt
            and not was_in_hurt
            and (now - session.knockback_link_last_sent_at) >= KNOCKBACK_LINK_SEND_COOLDOWN_SECONDS
        ):
            session.knockback_link_last_sent_at = now
            await self._send_local_knockback_link(ctx, snapshot)

        pending = session.knockback_link_pending
        if pending is None:
            return
        vx_in, vy_in, source, _cause, received_at = pending
        if (now - received_at) > KNOCKBACK_LINK_LIFETIME_SECONDS:
            session.knockback_link_pending = None
            return
        if (now - session.knockback_link_last_applied_at) < KNOCKBACK_LINK_RECEIVE_COOLDOWN_SECONDS:
            return
        if not can_apply_knockback_link(snapshot):
            return

        override_x, override_y = map_knockback_to_kirby_override(
            vx_in, vy_in, facing_left=snapshot.facing_left
        )
        override_addr = kirby_base + KIRBY_MOVEMENT_OVERRIDE_OFFSET
        hp_addr = kirby_base + KIRBY_HP_OFFSET
        guards = [
            *shared_guards,
            (
                override_addr,
                kirby_raw[KIRBY_MOVEMENT_OVERRIDE_OFFSET:KIRBY_MOVEMENT_OVERRIDE_OFFSET + 4],
                "System Bus",
            ),
            (hp_addr, kirby_raw[KIRBY_HP_OFFSET:KIRBY_HP_OFFSET + 1], "System Bus"),
        ]
        payload = struct.pack("<hh", override_x, override_y)
        if not await runtime.guarded_write(ctx.bizhawk_ctx, [(override_addr, payload, "System Bus")], guards):
            return

        session.knockback_link_pending = None
        session.knockback_link_last_applied_at = now
        await self._display_client_message(ctx, f"Knockback Link from {source}")

    async def _write_energy_link_battery_count(
        self,
        ctx: "BizHawkClientContext",
        *,
        battery_addr: int,
        battery_proxy_addr: int,
        battery_guards: list[tuple[int, bytes, str]],
        new_count: int,
    ) -> bool:
        """Atomically update ``ApBatteryContext.count`` and Kirby's native battery byte."""
        clamped_proxy = min(max(0, new_count), BATTERY_MAX_SAFE_COUNT)
        writes = [
            (battery_addr + 12, new_count.to_bytes(4, "little"), "System Bus"),
            (battery_proxy_addr, bytes([clamped_proxy]), "System Bus"),
        ]
        return bool(await runtime.guarded_write(ctx.bizhawk_ctx, writes, battery_guards))

    async def _deliver_queued_energy_grants(
        self,
        ctx: "BizHawkClientContext",
        *,
        bat_count: int,
        battery_capacity: int,
        battery_addr: int,
        battery_proxy_addr: int,
        battery_guards: list[tuple[int, bytes, str]],
    ) -> bool:
        """Apply already-withdrawn EnergyLink battery charges to WRAM; return True if handled."""
        session = self._session
        if session.energy_link_queued_grants <= 0:
            return False
        headroom = max(0, min(battery_capacity, BATTERY_MAX_SAFE_COUNT) - bat_count)
        grant = min(session.energy_link_queued_grants, headroom)
        if grant <= 0:
            return True
        new_count = bat_count + grant
        if not await self._write_energy_link_battery_count(
            ctx,
            battery_addr=battery_addr,
            battery_proxy_addr=battery_proxy_addr,
            battery_guards=battery_guards,
            new_count=new_count,
        ):
            return True
        session.energy_link_queued_grants -= grant
        if session.energy_link_enabled is True:
            session.energy_link_last_observed_battery = new_count
        await self._display_client_message(ctx, f"EnergyLink: +{grant} battery charge(s)")
        return True

    async def _process_energy_link_manual_command(
        self,
        ctx: "BizHawkClientContext",
        *,
        team: int,
        phone_owned: bool,
        bat_count: int,
        battery_capacity: int,
        battery_addr: int,
        battery_proxy_addr: int,
        battery_guards: list[tuple[int, bytes, str]],
    ) -> bool:
        """Execute one queued /battery deposit or withdraw command during active gameplay."""
        session = self._session
        verb, amount = session.energy_link_manual_commands[0]
        if not phone_owned:
            session.energy_link_manual_commands.popleft()
            await self._display_client_message(
                ctx, "EnergyLink: unlock Progressive Cell Battery before transferring battery charges"
            )
            return True
        if verb == "deposit":
            actual = min(amount, bat_count)
            if actual <= 0:
                session.energy_link_manual_commands.popleft()
                return True
            new_count = bat_count - actual
            if not await self._write_energy_link_battery_count(
                ctx,
                battery_addr=battery_addr,
                battery_proxy_addr=battery_proxy_addr,
                battery_guards=battery_guards,
                new_count=new_count,
            ):
                return True
            session.energy_link_manual_commands.popleft()
            session.energy_link_last_observed_battery = new_count
            session.energy_link_request_seq += 1
            req_id = f"dep-{session.energy_link_request_seq}"
            await runtime.send_msgs(ctx, [build_energy_deposit_packet(team, actual, request_id=req_id)])
            await self._display_client_message(ctx, f"EnergyLink: deposited {actual} charge(s)")
            return True
        if verb == "withdraw":
            if session.energy_link_pending_withdraw_requests:
                return True
            room = max(0, battery_capacity - bat_count)
            pool = self._current_energy_link_pool(ctx)
            affordable = (pool // ENERGY_LINK_CHARGE_COST) if pool is not None else 0
            charges = min(amount, room, affordable)
            session.energy_link_manual_commands.popleft()
            if charges > 0:
                session.energy_link_request_seq += 1
                req_id = f"wd-{session.energy_link_request_seq}"
                session.energy_link_pending_withdraw_requests[req_id] = charges
                await runtime.send_msgs(ctx, [build_energy_withdraw_packet(team, charges, request_id=req_id)])
            else:
                await self._display_client_message(
                    ctx, "EnergyLink: withdrawal skipped (battery full or insufficient team energy)"
                )
            return True
        session.energy_link_manual_commands.popleft()
        return False

    async def _poll_energy_link(self, ctx: "BizHawkClientContext") -> None:
        """Synchronize EnergyLink battery grants, refunds, manual transfers, overflow, and auto-recharge."""
        session = self._session
        team = int(getattr(ctx, "team", 0) or 0)
        server = getattr(ctx, "server", None)
        socket = getattr(server, "socket", None)

        while session.energy_link_pending_refunds and server is not None and socket is not None:
            refund = session.energy_link_pending_refunds[0]
            await runtime.send_msgs(ctx, [build_energy_refund_packet(team, refund)])
            session.energy_link_pending_refunds.popleft()

        energy_on = session.energy_link_enabled is True
        if not energy_on and session.energy_link_queued_grants <= 0:
            return

        profile = self._active_rom_profile(ctx)
        copy_addr = profile.transport_addr("copy_room_context")
        phone_addr = profile.transport_addr("phone_context")
        battery_addr = profile.transport_addr("battery_context")
        battery_proxy_addr = profile.ewram_addr("kirbys") + KIRBY_BATTERY_OFFSET

        reads = [
            (copy_addr, AP_COPY_CONTEXT_SIZE, "System Bus"),
            (phone_addr, AP_PHONE_CONTEXT_SIZE, "System Bus"),
            (battery_addr, AP_BATTERY_CONTEXT_SIZE, "System Bus"),
            (battery_proxy_addr, 1, "System Bus"),
        ]
        raw_values = await runtime.read(ctx.bizhawk_ctx, reads)
        if len(raw_values) != len(reads):
            return
        copy_raw, phone_raw, battery_raw, proxy_raw = raw_values
        bat = decode_battery_context_snapshot(copy_raw, phone_raw, battery_raw, proxy_raw)
        if bat is None:
            return

        if energy_on:
            session.energy_link_last_observed_battery = bat.count
            session.energy_link_phone_owned = bat.phone_owned
        session.energy_link_battery_capacity = bat.battery_capacity
        battery_guards = [
            (copy_addr, copy_raw[:12], "System Bus"),
            (phone_addr, phone_raw, "System Bus"),
            (battery_addr, battery_raw, "System Bus"),
            (battery_proxy_addr, proxy_raw, "System Bus"),
        ]
        battery_capacity = bat.battery_capacity

        if await self._deliver_queued_energy_grants(
            ctx,
            bat_count=bat.count,
            battery_capacity=battery_capacity,
            battery_addr=battery_addr,
            battery_proxy_addr=battery_proxy_addr,
            battery_guards=battery_guards,
        ):
            return

        if not energy_on:
            return

        if session.energy_link_manual_commands and await self._process_energy_link_manual_command(
            ctx,
            team=team,
            phone_owned=bat.phone_owned,
            bat_count=bat.count,
            battery_capacity=battery_capacity,
            battery_addr=battery_addr,
            battery_proxy_addr=battery_proxy_addr,
            battery_guards=battery_guards,
        ):
            return

        if bat.phone_owned and bat.count > battery_capacity:
            excess = bat.count - battery_capacity
            new_count = battery_capacity
            if not await self._write_energy_link_battery_count(
                ctx,
                battery_addr=battery_addr,
                battery_proxy_addr=battery_proxy_addr,
                battery_guards=battery_guards,
                new_count=new_count,
            ):
                return
            session.energy_link_last_observed_battery = new_count
            session.energy_link_request_seq += 1
            req_id = f"ovf-{session.energy_link_request_seq}"
            await runtime.send_msgs(ctx, [build_energy_deposit_packet(team, excess, request_id=req_id)])
            return

        now = _link_monotonic()
        pool = self._current_energy_link_pool(ctx)
        if (
            bat.phone_owned
            and bat.count == 0
            and not session.energy_link_pending_withdraw_requests
            and session.energy_link_queued_grants == 0
            and now >= session.energy_link_drain_cooldown_until
            and (now - session.energy_link_last_auto_withdraw_at) >= ENERGY_LINK_AUTO_WITHDRAW_COOLDOWN_SECONDS
            and pool is not None
            and pool >= ENERGY_LINK_CHARGE_COST
        ):
            session.energy_link_last_auto_withdraw_at = now
            session.energy_link_request_seq += 1
            req_id = f"auto-{session.energy_link_request_seq}"
            session.energy_link_pending_withdraw_requests[req_id] = 1
            await runtime.send_msgs(ctx, [build_energy_withdraw_packet(team, 1, request_id=req_id)])

    async def _poll_interactive_links(self, ctx: "BizHawkClientContext") -> None:
        """Poll active DamageLink, KnockbackLink, and EnergyLink handlers for one gameplay tick."""
        session = self._session
        damage_on = session.damage_link_enabled is True
        energy_on = session.energy_link_enabled is True
        knockback_on = session.knockback_link_enabled is True
        has_energy_work = (
            energy_on
            or bool(session.energy_link_pending_refunds)
            or session.energy_link_queued_grants > 0
        )
        if not (damage_on or knockback_on or has_energy_work):
            return

        if damage_on or knockback_on:
            physics = await self._read_kirby_physics_snapshot(ctx)
            if physics is not None:
                snapshot, kirby_base, kirby_raw, shared_guards = physics
                if damage_on:
                    await self._poll_damage_link(ctx, snapshot, kirby_base, kirby_raw, shared_guards)
                if knockback_on:
                    await self._poll_knockback_link(ctx, snapshot, kirby_base, kirby_raw, shared_guards)

        if has_energy_work:
            await self._poll_energy_link(ctx)

    async def _post_clear_player_task_active(self, ctx: KirbyAmBizHawkClientContext, expected_hp: int,
                                             *, evidence_guards: list | None = None) -> bool:
        """A saved clear flag persists in gameplay; require a live player task.

        Results screens destroy this task, but replay credits can retain it.
        Validate its callback and player index, not stale HP/room values alone.
        Re-read the task and owner pointer to reject destruction/reuse mid-read.
        """
        hp_addr = self._native_addr(_KIRBY_HP_ADDR_KEY)
        room_addr = self._native_addr(_CURRENT_ROOM_ADDR_KEY)
        demo_addr = self._native_addr(_DEMO_PLAYBACK_FLAGS_ADDR_KEY)
        if hp_addr is None or room_addr is None or demo_addr is None:
            return False
        owner_addr = hp_addr + _KIRBY_TASK_OFFSET_FROM_HP
        values = await runtime.read(ctx.bizhawk_ctx, [
            (owner_addr, 4, "System Bus"),
            (room_addr, 2, "System Bus"),
            (hp_addr + _KIRBY_ROOM_OFFSET_FROM_HP, 2, "System Bus"),
        ])
        if len(values) != 3 or any(len(v) != n for v, n in zip(values, (4, 2, 2))):
            return False
        task = int.from_bytes(values[0], "little")
        room = int.from_bytes(values[1], "little")
        if not room or values[1] != values[2] or task & 3 or not 0x03000000 <= task <= 0x03007FEC:
            return False
        headers = await runtime.read(ctx.bizhawk_ctx, [(task, 20, "System Bus")])
        if len(headers) != 1 or len(headers[0]) != 20:
            return False
        header = headers[0]
        offset = int.from_bytes(header[6:8], "little")
        flags = int.from_bytes(header[18:20], "little")
        if (int.from_bytes(header[8:12], "little") != self._kirby_task_callback(ctx)
                or int.from_bytes(header[16:18], "little") != 0x3000
                or flags & 1 or not offset or header[2:4] == b"\0\0" or header[4:6] == b"\0\0"):
            return False
        if flags & 0x10:
            payload = 0x02000000 + (offset << 2)
        elif offset <= 0x7FFF:
            payload = 0x03000000 + offset
        else:
            return False
        final_reads = [
            (payload, 1, "System Bus"), (owner_addr, 4, "System Bus"), (task, 20, "System Bus"),
            (demo_addr, 4, "System Bus"), (hp_addr, 1, "System Bus"),
            (room_addr, 2, "System Bus"), (hp_addr + _KIRBY_ROOM_OFFSET_FROM_HP, 2, "System Bus"),
        ]
        final = await runtime.read(ctx.bizhawk_ctx, final_reads)
        valid = (len(final) == 7 and final[0] == b"\0" and final[1] == values[0] and final[2] == header
                 and len(final[3]) == 4 and not self._u32_le(final[3]) & _POST_CLEAR_NON_GAMEPLAY_FLAGS
                 and len(final[4]) == 1 and self._s8(final[4]) == expected_hp
                 and final[5] == values[1] and final[6] == values[2])
        if valid and evidence_guards is not None:
            evidence_guards.extend((address, value, domain)
                                   for (address, _size, domain), value in zip(final_reads, final))
        return valid

    async def _runtime_gameplay_state(
        self, ctx: KirbyAmBizHawkClientContext, *, evidence_guards: list[tuple[int, bytes, str]] | None = None,
    ) -> tuple[bool, str, int | None]:
        """
        Classify whether gameplay-active polling/delivery is safe for this frame.

        Contract update for Issue #419:
        - known non-gameplay states remain deferred (tutorial/menu, cutscene, ending/results)
        - saved goal-clear states require a live native player task before resuming gameplay
        - unknown post-300 states fail open to avoid blocking mailbox item delivery
        - fail open when native address is unavailable

        Issue #477 narrowing:
        - title-screen demo playback can also report AI state 300; treat demo playback as non-gameplay
        """
        ai_state_addr = self._native_addr("ai_kirby_state_native")
        if ai_state_addr is None:
            return True, "gate_signal_unavailable", None

        demo_flags_addr = self._native_addr(_DEMO_PLAYBACK_FLAGS_ADDR_KEY)
        reads: list[tuple[int, int, str]] = [(ai_state_addr, _AI_STATE_ADDR_WIDTH, "System Bus")]
        if demo_flags_addr is not None:
            reads.append((demo_flags_addr, _DEMO_PLAYBACK_FLAGS_WIDTH, "System Bus"))
        kirby_hp_addr = self._native_addr(_KIRBY_HP_ADDR_KEY)
        if kirby_hp_addr is not None:
            reads.append((kirby_hp_addr, _KIRBY_HP_READ_WIDTH, "System Bus"))
        heartbeat_addr = self._transport_addr("hook_heartbeat")
        if self._debug_logging_enabled and heartbeat_addr is not None:
            reads.append((heartbeat_addr, 4, "System Bus"))

        raw_values = await runtime.read(ctx.bizhawk_ctx, reads)
        if evidence_guards is not None and (
                len(raw_values) != len(reads)
                or any(len(raw) != size for (_, size, _), raw in zip(reads, raw_values))):
            return False, "gate_signal_unavailable", None
        ai_state = self._u32_le(raw_values[0])
        next_read_index = 1

        demo_flags: int | None = None
        if demo_flags_addr is not None and len(raw_values) > next_read_index:
            demo_flags = self._u32_le(raw_values[next_read_index])
            next_read_index += 1

        current_hp: int | None = None
        if kirby_hp_addr is not None and len(raw_values) > next_read_index:
            current_hp = self._s8(raw_values[next_read_index])
            next_read_index += 1

        heartbeat_counter: int | None = None
        if self._debug_logging_enabled and heartbeat_addr is not None and len(raw_values) > next_read_index:
            heartbeat_counter = self._u32_le(raw_values[next_read_index])

        reason: str
        gameplay_active: bool
        post_clear_active = False
        task_guards: list[tuple[int, bytes, str]] | None = [] if evidence_guards is not None else None
        if (ai_state in (_GOAL_STATE_DARK_MIND_CLEAR, _GOAL_STATE_FULL_CLEAR)
                and demo_flags is not None and not demo_flags & _POST_CLEAR_NON_GAMEPLAY_FLAGS
                and current_hp is not None):
            post_clear_active = await self._post_clear_player_task_active(ctx, current_hp, evidence_guards=task_guards)

        if ai_state < _AI_STATE_CUTSCENE_THRESHOLD:
            reason = "non_gameplay_tutorial_or_menu"
            gameplay_active = False
        elif ai_state < _AI_STATE_NORMAL:
            reason = "non_gameplay_cutscene"
            gameplay_active = False
        elif demo_flags is not None and bool(demo_flags & _DEMO_PLAYBACK_ACTIVE_FLAG):
            reason = "non_gameplay_title_demo"
            gameplay_active = False
        elif ai_state in (_GOAL_STATE_DARK_MIND_CLEAR, _GOAL_STATE_FULL_CLEAR) and not post_clear_active:
            reason = "non_gameplay_goal_clear"
            gameplay_active = False
        elif current_hp is not None and current_hp <= 0:
            reason = "non_gameplay_kirby_dead"
            gameplay_active = False
        else:
            reason = "gameplay_active"
            gameplay_active = True

        if self._debug_logging_enabled:
            if ai_state != self._last_logged_ai_state:
                self._log_verbose(
                    "info",
                    "KirbyAM debug: ai_kirby_state_native changed (ai_state=%s, gameplay_active=%s, reason=%s, hook_heartbeat=%s)",
                    ai_state,
                    gameplay_active,
                    reason,
                    heartbeat_counter,
                )
                self._last_logged_ai_state = ai_state

            if demo_flags is not None and demo_flags != self._last_logged_demo_flags:
                self._log_verbose(
                    "info",
                    "KirbyAM debug: demo_playback_flags_native changed (demo_flags=0x%08X, demo_active=%s, hook_heartbeat=%s)",
                    demo_flags,
                    bool(demo_flags & _DEMO_PLAYBACK_ACTIVE_FLAG),
                    heartbeat_counter,
                )
                self._last_logged_demo_flags = demo_flags

        if evidence_guards is not None:
            evidence_guards.extend((address, value, domain)
                                   for (address, _size, domain), value in zip(reads, raw_values)
                                   if address != heartbeat_addr)
            if task_guards:
                # Use the later task sample for overlapping fields (HP, demo flags).
                by_address = {(address, domain): value for address, value, domain in [*evidence_guards, *task_guards]}
                evidence_guards[:] = [(address, value, domain) for (address, domain), value in by_address.items()]
        return gameplay_active, reason, ai_state

    async def _log_boss_shard_debug_window(
        self,
        ctx: KirbyAmBizHawkClientContext,
        *,
        gameplay_active: bool,
        defer_reason: str,
        ai_state: int | None,
    ) -> None:
        """Emit per-frame shard telemetry after boss defeat until gameplay resumes."""
        if not self._debug_logging_enabled:
            return

        delay_addr = self._transport_addr("shard_scrub_delay_frames")
        temp_shard_addr = self._transport_addr("boss_temp_shard_bitfield")
        preflight_reads: list[tuple[int, int, str]] = []
        preflight_labels: list[str] = []
        for label, addr in (("delay", delay_addr), ("temp_shards", temp_shard_addr)):
            if addr is None:
                continue
            preflight_reads.append((addr, 4, "System Bus"))
            preflight_labels.append(label)

        if not preflight_reads:
            return

        values: dict[str, int] = {}
        raw_preflight = await runtime.read(ctx.bizhawk_ctx, preflight_reads)
        for label, raw in zip(preflight_labels, raw_preflight):
            values[label] = self._u32_le(raw)

        scrub_delay = values.get("delay", 0)
        temp_shards = values.get("temp_shards", 0)
        window_active = (scrub_delay > 0) or ((temp_shards & 0xFF) != 0)
        completion_pending = self._boss_shard_debug_window_active and gameplay_active

        if not window_active and not completion_pending:
            return

        boss_flags_addr = self._transport_addr("boss_defeat_flags")
        delivered_addr = self._transport_addr("delivered_shard_bitfield")
        mirror_addr = self._transport_addr("shard_bitfield")
        heartbeat_addr = self._transport_addr("hook_heartbeat")
        native_shard_addr = self._native_addr("shard_bitfield_native")

        detail_reads: list[tuple[int, int, str]] = []
        detail_labels: list[str] = []
        for label, addr, width in (
            ("boss_flags", boss_flags_addr, 4),
            ("delivered", delivered_addr, 4),
            ("mirror", mirror_addr, 4),
            ("heartbeat", heartbeat_addr, 4),
            ("native_shards", native_shard_addr, 1),
        ):
            if addr is None:
                continue
            detail_reads.append((addr, width, "System Bus"))
            detail_labels.append(label)

        if detail_reads:
            raw_details = await runtime.read(ctx.bizhawk_ctx, detail_reads)
            for label, raw in zip(detail_labels, raw_details):
                values[label] = self._u32_le(raw) if len(raw) >= 4 else int.from_bytes(raw, "little")

        boss_flags = values.get("boss_flags", 0)
        delivered = values.get("delivered", 0)
        mirror = values.get("mirror", 0)
        heartbeat = values.get("heartbeat")
        native_shards = values.get("native_shards")

        if window_active:
            self._boss_shard_debug_window_active = True
            self._log_verbose(
                "info",
                "KirbyAM debug: boss-shard window frame (hook_heartbeat=%s, ai_state=%s, gameplay_active=%s, reason=%s, boss_flags=0x%08X, temp_shards=0x%02X, scrub_delay=%s, delivered_shards=0x%02X, native_shards=0x%02X, mirror_shards=0x%02X)",
                heartbeat,
                ai_state,
                gameplay_active,
                defer_reason,
                boss_flags,
                temp_shards & 0xFF,
                scrub_delay,
                delivered & 0xFF,
                (native_shards if native_shards is not None else mirror) & 0xFF,
                mirror & 0xFF,
            )
            return

        if self._boss_shard_debug_window_active and gameplay_active:
            self._log_verbose(
                "info",
                "KirbyAM debug: boss-shard window complete (hook_heartbeat=%s, ai_state=%s, boss_flags=0x%08X, temp_shards=0x%02X, scrub_delay=%s)",
                heartbeat,
                ai_state,
                boss_flags,
                temp_shards & 0xFF,
                scrub_delay,
            )
            self._boss_shard_debug_window_active = False

    # --------------------------
    # Helpers / persistence
    # --------------------------

    @staticmethod
    def _u32_le(b: bytes) -> int:
        return int.from_bytes(b, "little")

    @staticmethod
    def _transport_addr(key: str) -> Optional[int]:
        if key in data.transport_ram_addresses:
            return data.transport_ram_addresses[key]
        return data.ram_addresses.get(key)

    @staticmethod
    def _native_addr(key: str) -> Optional[int]:
        if key in data.native_ram_addresses:
            return data.native_ram_addresses[key]
        return None

    @staticmethod
    def _coerce_u32(value: object) -> int | None:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return None
        if 0 <= parsed <= 0xFFFFFFFF:
            return parsed
        return None

    @classmethod
    def _extract_delivery_item_fields(cls, network_item: object) -> tuple[int, int] | None:
        item_value = cls._coerce_u32(getattr(network_item, "item", None))
        player_value = cls._coerce_u32(getattr(network_item, "player", None))
        if item_value is None or player_value is None:
            return None
        return item_value, player_value

    async def _sync_hub_connection_item_ownership(self, ctx: KirbyAmBizHawkClientContext) -> int | None:
        """Return the acknowledged complete ownership mask, or None while unknown."""
        mask_addr = self._transport_addr("hub_connection_item_mask")
        bizhawk_ctx = getattr(ctx, "bizhawk_ctx", None)
        if mask_addr is None or not callable(getattr(bizhawk_ctx, "_send_message", None)):
            return

        server = getattr(ctx, "server", None)
        socket = getattr(server, "socket", None)
        if not self._received_item_history_ready(ctx):
            # Clear any mask left in EWRAM by the previous connection. The
            # payload treats this sentinel as unknown and waits for a complete
            # ReceivedItems index-zero replay before applying door ownership.
            if socket is not None and self._hub_connection_unknown_mask_socket is not socket:
                await runtime.write(
                    ctx.bizhawk_ctx,
                    [(mask_addr, (0xFFFFFFFF).to_bytes(4, "little"), "System Bus")],
                )
                self._hub_connection_unknown_mask_socket = socket
            return

        combined_enabled = self._combine_area_keys_and_hub_connections_enabled(ctx)
        item_mask = 0
        for network_item in getattr(ctx, "items_received", ()):
            item_fields = self._extract_delivery_item_fields(network_item)
            if item_fields is None:
                continue
            door_index = _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX.get(item_fields[0])
            if door_index is not None and 1 <= door_index <= STARTING_MIRROR_MASK_BIT:
                item_mask |= 1 << door_index
            elif combined_enabled:
                area_id = _AREA_KEY_ITEM_ID_TO_AREA_ID.get(item_fields[0])
                if area_id is not None:
                    item_mask |= combined_hub_door_mask_for_area_id(area_id)

        await runtime.write(
            ctx.bizhawk_ctx,
            [(mask_addr, item_mask.to_bytes(4, "little"), "System Bus")],
        )
        self._hub_connection_unknown_mask_socket = socket
        return item_mask

    def _received_item_history_ready(self, ctx: KirbyAmBizHawkClientContext) -> bool:
        """Whether this authenticated socket has a complete item history (possibly empty)."""
        history = self._received_item_history
        socket = getattr(getattr(ctx, "server", None), "socket", None)
        return (
            not self._connected_slot_rejected
            and self._server_session_ready(ctx)
            and history is not None
            and socket is history[0]
            and history[1] == self._authenticated_session_key(ctx)
        )

    def _mark_received_item_history_ready(self, ctx: KirbyAmBizHawkClientContext, socket: object) -> None:
        self._received_item_history = (socket, self._authenticated_session_key(ctx))

    def _confirm_empty_received_item_history(
        self, ctx: KirbyAmBizHawkClientContext, socket: object,
        session: tuple[object, ...], slot_data: object,
    ) -> None:
        """Treat an omitted ReceivedItems packet in the completed Connect batch as empty."""
        server = getattr(ctx, "server", None)
        current_socket = getattr(server, "socket", None)
        if (not self._server_session_ready(ctx) or current_socket is not socket
                or self._connected_slot_rejected or ctx.slot_data is not slot_data
                or self._authenticated_session_key(ctx) != session):
            return
        if self._received_item_history_ready(ctx):
            # A ReceivedItems index-zero packet in the same batch already won.
            return

        # CommonClient keeps the prior socket's list until the next index-zero
        # replay. The current Connect batch contained no replay, so clear that
        # stale copy before the watcher reconciles any inventory-derived state.
        ctx.items_received = []
        self._mark_received_item_history_ready(ctx, socket)
        self._receipt_visuals.baseline(socket, session, ctx.items_received)

    async def _persist_u32(self, ctx: KirbyAmBizHawkClientContext, key: str, value: int) -> None:
        """Persist a 32-bit value to RAM by address key."""
        addr = self._transport_addr(key)
        if addr is None:
            return
        await runtime.write(ctx.bizhawk_ctx, [(addr, int(value & 0xFFFFFFFF).to_bytes(4, "little"), "System Bus")])

    async def _load_persistent_state(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Best-effort load of persistent state from our reserved mailbox RAM block.
        If addresses are missing, this simply does nothing.
        """
        reads = []
        keys_in_order = []

        # Your addresses.json defines delivered_item_index.
        for key in ("delivered_item_index", "debug_item_counter"):
            addr = self._transport_addr(key)
            if addr is not None:
                reads.append((addr, 4, "System Bus"))
                keys_in_order.append(key)

        if not reads:
            return

        raw_list = await runtime.read(ctx.bizhawk_ctx, reads)

        for key, raw in zip(keys_in_order, raw_list):
            val = self._u32_le(raw)
            if key == "delivered_item_index":
                self._delivered_item_index = val
                self._max_delivered_item_index_seen = max(self._max_delivered_item_index_seen, val)
                delivered_count = min(val, len(ctx.items_received))
                for delivered_index in range(delivered_count):
                    self._record_acknowledged_non_redeliverable_index(ctx, delivered_index)

        if "debug_item_counter" in keys_in_order:
            position = keys_in_order.index("debug_item_counter")
            if position < len(raw_list) and len(raw_list[position]) == 4:
                self._last_rom_received_count = self._u32_le(raw_list[position])
                self._delivery_counter_offset = max(
                    0, self._delivered_item_index - self._last_rom_received_count)

    # --------------------------
    # Location checking
    # --------------------------

    async def _poll_locations(self, _ctx: KirbyAmBizHawkClientContext) -> None:
        """Mirror shard bits are progression state only; they no longer emit AP location checks."""
        return

    async def _read_authenticated_area_boss_defeats(self, ctx) -> tuple[int, int] | None:
        """Read seed-authenticated area-boss defeats saved in physical native storage."""
        import base64
        from .completion import PHYSICAL_SAVE_ADDRESS, SAVE_ID_ADDRESS, saved_area_boss_defeats

        slot_data = getattr(ctx, "slot_data", None)
        if (not isinstance(slot_data, dict)
                or not area_boss_dark_mind_mode(slot_data.get("goal"), slot_data.get("require_dark_mind"))
                or not self._server_session_ready(ctx)):
            return None
        auth = self._health_rom_auth
        cookie = self._transport_addr("mailbox_init_cookie")
        if (not isinstance(auth, bytes) or len(auth) != _AUTH_TOKEN_SIZE
                or base64.b64encode(auth).decode() != ctx.auth or cookie is None):
            return None
        try:
            config = encode_area_boss_goal_config(
                slot_data["goal"],
                require_dark_mind=True,
                configured_boss_key=configured_area_boss_key(slot_data),
                required_area_bosses=(
                    required_area_boss_count(slot_data)
                    if required_area_boss_count(slot_data) is not None
                    else 1
                ),
            )
        except ValueError:
            return None
        auth_addr = self._require_auth_token_offset(ctx)
        session = self._authenticated_session_key(ctx)
        connector, server, socket = ctx.bizhawk_ctx, ctx.server, ctx.server.socket
        record = await runtime.guarded_read(
            connector,
            [(PHYSICAL_SAVE_ADDRESS, 20, "System Bus"), (SAVE_ID_ADDRESS, 2, "System Bus")],
            [
                (auth_addr, auth, "ROM"),
                (AREA_BOSS_GOAL_CONFIG_ROM_OFFSET, config, "ROM"),
                (cookie, (0x4B41504D).to_bytes(4, "little"), "System Bus"),
            ],
        )
        if (not self._server_session_ready(ctx) or ctx.server is not server
                or server.socket is not socket or ctx.bizhawk_ctx is not connector
                or ctx.slot_data is not slot_data or self._authenticated_session_key(ctx) != session
                or record is None or len(record) != 2 or len(record[1]) != 2):
            return None
        save_id = int.from_bytes(record[1], "little")
        defeats = saved_area_boss_defeats(record[0], auth)
        if save_id > 2:
            return None
        if defeats is None:
            self._observed_area_boss_defeats = 0
            return None
        self._observed_area_boss_defeats = defeats
        return defeats, save_id

    async def _dispatch_polled_locations(
        self,
        ctx: KirbyAmBizHawkClientContext,
        *,
        label: str,
        mapped_checked_locations: set[int],
        last_log_attr: str,
    ) -> None:
        delta = reconcile_polled_locations(
            mapped_checked_locations,
            ctx.checked_locations,
            getattr(self, last_log_attr),
        )
        setattr(self, last_log_attr, delta.next_log)
        if delta.log_event == "resend":
            self._log_verbose(
                "info",
                f"KirbyAM: resending {label} LocationChecks missing on server (missing=%s, acked=%s)",
                list(delta.missing),
                list(delta.acknowledged),
            )
        elif delta.log_event == "dedupe":
            self._log_verbose(
                "debug",
                f"KirbyAM: dedupe suppressed {label} LocationChecks "
                "(all RAM-derived checks already acknowledged: %s)",
                list(delta.acknowledged),
            )
        if delta.missing:
            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": list(delta.missing)}])

    async def _poll_boss_defeat_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Read boss_defeat_flags transport bitfield and map set bits to boss-defeat locations.

        When require_dark_mind is active on an Area Boss goal, boss defeats are no longer
        AP check locations (they retain native Mirror Shards), so this skips LocationChecks
        and keeps authenticated save state refreshed for /goal and goal reporting.
        """
        slot_data = getattr(ctx, "slot_data", None)
        if (isinstance(slot_data, dict)
                and area_boss_dark_mind_mode(slot_data.get("goal"), slot_data.get("require_dark_mind"))):
            await self._read_authenticated_area_boss_defeats(ctx)
            return

        boss_addr = data.transport_ram_addresses.get("boss_defeat_flags")
        if boss_addr is None:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(boss_addr, 4, "System Bus")]))[0]
        boss_bits = self._u32_le(raw)
        mapped_checked_locations = decode_bitfield_locations(boss_bits, self._boss_location_ids_by_bit)
        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="boss-defeat",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_boss_poll_log",
        )

    async def _poll_major_chest_locations(
        self,
        ctx: KirbyAmBizHawkClientContext,
        *,
        tutorial_world_map_only: bool = False,
    ) -> None:
        """
        Read transport major_chest_flags and map set bits to major-chest locations.

        Bit N corresponds to area ID N (enum AreaId): bit 3 = AREA_CABBAGE_CAVERN,
        bit 6 = AREA_OLIVE_OCEAN, bit 7 = AREA_PEPPERMINT_PALACE, etc.
        Multiple physical chest rooms in one area map to the same area-ID bit.

        Mirrors shard/boss polling semantics: RAM-derived checks are resent until
        the server acknowledges them in ctx.checked_locations.

        Source: transport major_chest_flags written by the ROM payload's big chest hook.
        Native gTreasures.bigChestField still reflects in-game map ownership and is no
        longer used as the AP check signal.
        """
        chest_addr = self._transport_addr("major_chest_flags")
        if chest_addr is None:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(chest_addr, 4, "System Bus")]))[0]
        chest_bits = self._u32_le(raw)
        bits_to_poll = (0,) if tutorial_world_map_only else None
        mapped_checked_locations = decode_bitfield_locations(
            chest_bits, self._major_chest_location_ids_by_bit, bits_to_poll=bits_to_poll
        )
        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="major-chest",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_major_chest_poll_log",
        )

    async def _poll_vitality_chest_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Read transport vitality_chest_flags and map set bits to vitality-chest locations.

        This register is written by the ROM payload's vitality chest hook, keyed by
        room ID (not area ID). Mirrors shard/boss/major polling semantics: resend
        RAM-derived checks until the server acknowledges them in ctx.checked_locations.
        """
        chest_addr = self._transport_addr("vitality_chest_flags")
        if chest_addr is None:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(chest_addr, 4, "System Bus")]))[0]
        chest_bits = self._u32_le(raw)
        mapped_checked_locations = decode_bitfield_locations(
            chest_bits, self._vitality_chest_location_ids_by_bit
        )
        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="vitality-chest",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_vitality_chest_poll_log",
        )

    @staticmethod
    def _authenticated_session_key(ctx):
        return (getattr(ctx, "server_seed_name", None), ctx.auth, ctx.team, ctx.slot)

    async def _poll_saved_chest_locations(self, ctx, *, tutorial_world_map_only=False):
        """Recover physical checks from unique USA chestFields bits, never reward ownership.

        The native save must belong to this ROM/seed; importing saves from other
        seeds or vanilla is unsupported because the native save has no seed ID.
        No client-side pending state is carried across authenticated sessions.
        """
        active = self._active_location_id_set(ctx)
        address = self._native_addr("other_chest_flags_native")
        if not self._server_session_ready(ctx) or not active or address is None:
            return
        session = self._authenticated_session_key(ctx)
        values = await runtime.read(ctx.bizhawk_ctx, [(address, 16, "System Bus")])
        if (len(values) != 1 or len(values[0]) != 16
                or session != self._authenticated_session_key(ctx)):
            return
        bits = int.from_bytes(values[0], "little")
        checks = {location for flag, location in self._saved_chest_location_by_flag.items()
                  if bits & (1 << flag)} & active
        if tutorial_world_map_only:
            checks.intersection_update(self._major_chest_location_ids_by_bit.get(0, []))
        missing = sorted(checks - ctx.checked_locations)
        if missing:
            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing}])

    async def _start_inventory_cursor_ready(self, ctx):
        """Initialize or resume the current starting-inventory mailbox format.

        Bit 31 of delivered_vitality_item_bits records the prefixed history.
        An unmarked live cursor is unsupported; never translate its indices.
        """
        if (not self._received_item_history_ready(ctx)
                or not any(self._is_precollected_item(item) for item in ctx.items_received)):
            return True
        poll = runtime.active_poll.get()
        if poll is not None and poll is self._cursor_ready_poll and poll.current():
            return True
        session = self._authenticated_session_key(ctx)
        socket = ctx.server.socket
        keys = ["delivered_vitality_item_bits", "debug_item_counter", "delivered_item_index",
                "incoming_item_flag", "mailbox_init_cookie"]
        addresses = [self._transport_addr(key) for key in keys]
        if any(address is None for address in addresses):
            return False
        raw = await runtime.read(ctx.bizhawk_ctx, [(address, 4, "System Bus") for address in addresses])
        if (len(raw) != 5 or any(len(value) != 4 for value in raw)
                or not self._received_item_history_ready(ctx) or ctx.server.socket is not socket
                or session != self._authenticated_session_key(ctx)):
            return False
        bits, received, delivered, flag, cookie = map(self._u32_le, raw)
        if cookie != 0x4B41504D:
            return False  # Wait for payload initialization before marking its format.
        if bits & _START_INVENTORY_HISTORY_BIT:
            self._cursor_ready_poll = poll
            return True
        if received or delivered or flag:
            if not self._unsupported_start_cursor_warned:
                self._log_client("warning", "KirbyAM: incompatible starting-inventory cursor. "
                                 "Regenerate the ROM patch and start without the old savestate.")
                self._unsupported_start_cursor_warned = True
            return False
        applied = await runtime.guarded_write(ctx.bizhawk_ctx, [
            (addresses[0], (bits | _START_INVENTORY_HISTORY_BIT).to_bytes(4, "little"), "System Bus")
        ], [(address, value, "System Bus") for address, value in zip(addresses, raw)])
        if applied:
            self._reset_item_delivery_state()
            self._cursor_ready_poll = poll
            self._ram_state_loaded = False
            self._unsupported_start_cursor_warned = False
        return applied

    async def _reconcile_vitality_ownership(self, ctx):
        """Rebuild unique health ownership from a complete authenticated AP history.

        Wait for an index-zero replay or confirmed empty Connect batch. An
        empty pre-sync list alone cannot authorize correcting an inflated save.
        """
        session = self._authenticated_session_key(ctx)
        if (not self._server_session_ready(ctx) or not self._received_item_history_ready(ctx)
                or not isinstance(ctx.items_received, list)):
            return
        socket = ctx.server.socket
        if not await self._health_protocol_ready(ctx) or not await self._start_inventory_cursor_ready(ctx):
            return
        mask = 0
        for item in ctx.items_received:
            item_id = getattr(item, "item", None)
            if isinstance(item_id, int):
                mask |= VITALITY_ITEM_BITS.get(item_id, 0)
        slot = ctx.slot_data
        if not isinstance(slot, dict):
            return
        try:
            plan = _slot_vitality_plan(slot)
        except ValueError:
            return
        count = plan.earned(mask)
        addresses = [self._transport_addr("delivered_vitality_item_bits"),
                     self._native_addr("kirby_vitality_counter_native"),
                     self._native_addr("kirby_hp_native"), self._native_addr("kirby_max_hp_native")]
        if any(address is None for address in addresses):
            return
        widths = [4, 2, 1, 1]
        values = await runtime.read(ctx.bizhawk_ctx, [
            (address, width, "System Bus") for address, width in zip(addresses, widths)])
        if (len(values) != 4 or any(len(value) != width for value, width in zip(values, widths))
                or not self._received_item_history_ready(ctx) or ctx.server.socket is not socket
                or session != self._authenticated_session_key(ctx)):
            return
        hp, previous_max = self._s8(values[2]), self._s8(values[3])
        maximum = plan.minimum + count
        # A genuinely new native count gets the normal Vitality heal. Saved
        # replay preserves damage; migrations clamp, and dead Kirby stays dead.
        if hp > 0:
            if count > int.from_bytes(values[1], "little"):
                hp = maximum
            elif 0 < previous_max < maximum:
                hp += maximum - previous_max
            hp = min(hp, maximum)
        mask |= int.from_bytes(values[0], "little") & ~VITALITY_MASK
        desired = [mask.to_bytes(4, "little"), count.to_bytes(2, "little"),
                   hp.to_bytes(1, "little", signed=True), bytes([maximum])]
        writes = [(address, value, "System Bus") for address, value, before
                  in zip(addresses, desired, values) if value != before]
        if writes:
            applied = await runtime.guarded_write(ctx.bizhawk_ctx, writes, [
                (address, value, "System Bus") for address, value in zip(addresses, values)])
            if applied:
                self._log_verbose("info", "KirbyAM: restored unique Vitality ownership mask=0x%X count=%s", mask, count)

    async def _poll_minor_chest_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """Report physical minor-chest checks from exact payload source events."""
        await self._poll_minor_chest_event_locations(ctx)

    async def _poll_minor_chest_event_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Read exact minor-chest collection events from the ROM payload event ring.

        The payload records each collected chest's exact ROM source pointer so the
        client can match only a verified physical location. Nearby pointer aliases
        are deliberately not accepted.
        """
        if not self._minor_chest_location_id_by_source_ptr:
            return

        # Keep observed checks across transient network/connector reconnects, but
        # never carry them into a different authenticated seed/team/slot.
        session_key = tuple(
            value if isinstance(value, (str, int)) else None
            for value in (
                getattr(ctx, "server_seed_name", None), getattr(ctx, "auth", None),
                getattr(ctx, "team", None), getattr(ctx, "slot", None),
            )
        )
        if self._minor_chest_session_key != session_key:
            if self._minor_chest_session_key is not None:
                self._pending_minor_chest_locations.clear()
                self._last_minor_chest_event_counter = None
            self._minor_chest_session_key = session_key

        counter_addr = self._transport_addr(_MINOR_CHEST_EVENT_COUNTER_ADDR_KEY)
        ring_addr = self._transport_addr(_MINOR_CHEST_EVENT_RING_BASE_ADDR_KEY)
        if counter_addr is None or ring_addr is None:
            return

        raw_values = await runtime.read(
            ctx.bizhawk_ctx,
            [
                (counter_addr, 4, "System Bus"),
                (ring_addr, _MINOR_CHEST_EVENT_RING_READ_WIDTH, "System Bus"),
            ],
        )
        if len(raw_values) != 2:
            return
        raw_counter, raw_ring = raw_values
        if len(raw_counter) != 4 or len(raw_ring) != _MINOR_CHEST_EVENT_RING_READ_WIDTH:
            return

        profile = self._active_rom_profile(ctx)

        def collect_exact_checked_locations(first_sequence: int, last_sequence_exclusive: int) -> set[int]:
            exact_checked_locations_local: set[int] = set()
            for sequence in range(first_sequence, last_sequence_exclusive):
                slot_index = sequence & (_MINOR_CHEST_EVENT_RING_SLOT_COUNT - 1)
                offset = slot_index * 4
                source_ptr_raw = self._u32_le(raw_ring[offset:offset + 4])
                source_ptr = normalize_gba_rom_address(source_ptr_raw)
                canonical_ptr = profile.minor_chest_ptr_to_canonical(source_ptr)
                if canonical_ptr is None and profile.base_region == DEFAULT_ROM_PROFILE.region:
                    canonical_ptr = source_ptr
                location_id = (
                    self._minor_chest_location_id_by_source_ptr.get(canonical_ptr)
                    if canonical_ptr is not None
                    else None
                )
                if location_id is None:
                    if source_ptr not in self._logged_unknown_minor_chest_source_ptrs:
                        self._log_verbose(
                            "warning",
                            "KirbyAM: unmapped minor-chest source ptr raw=0x%08X normalized=0x%08X sequence=%s slot=%s",
                            source_ptr_raw,
                            source_ptr,
                            sequence,
                            slot_index,
                        )
                        self._logged_unknown_minor_chest_source_ptrs.add(source_ptr)
                    continue
                exact_checked_locations_local.add(location_id)
            return exact_checked_locations_local

        event_counter = self._u32_le(raw_counter)
        window = compute_event_ring_window(
            self._last_minor_chest_event_counter,
            event_counter,
            _MINOR_CHEST_EVENT_RING_SLOT_COUNT,
            replay_on_baseline=True,
            replay_on_regression=True,
            inclusive_start=False,
        )
        if window.regressed:
            self._log_verbose(
                "info",
                "KirbyAM: exact minor-chest event counter regressed from %s to %s; resetting baseline (savestate/load).",
                self._last_minor_chest_event_counter,
                event_counter,
            )
        if window.dropped:
            self._log_verbose(
                "warning",
                "KirbyAM: dropped %s exact minor-chest events because the payload ring buffer overflowed.",
                window.dropped,
            )
        exact_checked_locations = collect_exact_checked_locations(window.start, window.end)

        # The ring is only an observation buffer, not an acknowledgment from the
        # AP server. Retain every observed check before sending: send_msgs can
        # raise, or silently return when its socket disconnected between polls.
        self._last_minor_chest_event_counter = event_counter
        self._pending_minor_chest_locations.update(exact_checked_locations)
        active_location_ids = self._active_location_id_set(ctx)
        if active_location_ids is not None:
            self._pending_minor_chest_locations.intersection_update(active_location_ids)
        self._pending_minor_chest_locations.difference_update(ctx.checked_locations)
        if self._pending_minor_chest_locations:
            await runtime.send_msgs(ctx, [{
                "cmd": "LocationChecks", "locations": sorted(self._pending_minor_chest_locations),
            }])

    async def _poll_ground_item_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """Poll EWRAM collected ground-item bits and sync server-checked bits back to ROM."""
        if not self._ground_item_location_ids_by_bit:
            return
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict) or not self._coerce_bool(slot_data.get("item_sanity", False), False):
            return

        session_key = self._authenticated_session_key(ctx)
        if self._ground_item_session_key != session_key:
            self._ground_item_session_key = session_key
            self._last_ground_item_poll_log = None
            self._last_ground_item_event_nonce = None
            self._last_ground_item_synced_bytes = None

        state_addr = self._transport_addr("ground_item_state")
        if state_addr is None:
            return

        raw_values = await runtime.read(ctx.bizhawk_ctx, [(state_addr, GROUND_ITEM_STATE_SIZE, "System Bus")])
        if len(raw_values) != 1 or len(raw_values[0]) != GROUND_ITEM_STATE_SIZE:
            return
        raw = raw_values[0]

        magic, event_nonce, sync_nonce = unpack_from("<3I", raw, 0)
        if magic != GROUND_ITEM_STATE_MAGIC:
            return

        collected_raw = raw[0x10:0x10 + GROUND_ITEM_BITFIELD_BYTES]
        synced_raw = raw[0x40:0x40 + GROUND_ITEM_BITFIELD_BYTES]
        self._last_ground_item_event_nonce = event_nonce

        collected_bits = decode_ground_item_bitfield(collected_raw)
        active_location_ids = self._active_location_id_set(ctx)
        mapped_checked_locations: set[int] = set()
        for bit in collected_bits:
            for location_id in self._ground_item_location_ids_by_bit.get(bit, ()):
                if active_location_ids is None or location_id in active_location_ids:
                    mapped_checked_locations.add(location_id)

        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="ground-item",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_ground_item_poll_log",
        )

        synced_checks = self._synced_server_checks(ctx)
        if synced_checks is None:
            return
        checked_bits = {
            bit
            for bit, loc_ids in self._ground_item_location_ids_by_bit.items()
            if any(loc_id in synced_checks for loc_id in loc_ids)
        }
        expected_synced_bytes = encode_ground_item_bitfield(checked_bits)
        if synced_raw != expected_synced_bytes:
            import base64
            auth = self._health_rom_auth
            if (
                not isinstance(auth, bytes)
                or len(auth) != _AUTH_TOKEN_SIZE
                or base64.b64encode(auth).decode() != getattr(ctx, "auth", None)
            ):
                return
            auth_addr = self._require_auth_token_offset(ctx)
            next_sync_nonce = (sync_nonce + 1) & 0xFFFFFFFF
            applied = await runtime.guarded_write(
                ctx.bizhawk_ctx,
                [
                    (state_addr + 0x40, expected_synced_bytes, "System Bus"),
                    (state_addr + 0x08, next_sync_nonce.to_bytes(4, "little"), "System Bus"),
                ],
                [
                    (state_addr, GROUND_ITEM_STATE_MAGIC.to_bytes(4, "little"), "System Bus"),
                    (state_addr + 0x08, raw[0x08:0x0C], "System Bus"),
                    (state_addr + 0x40, synced_raw, "System Bus"),
                    (auth_addr, auth, "ROM"),
                ],
            )
            if applied:
                self._last_ground_item_synced_bytes = expected_synced_bytes

    async def _poll_sound_player_chest_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Read transport sound_player_chest_flags and map set bits to Sound Player chest locations.

        This register is written by the ROM payload's Sound Player chest hook and mirrors
        the same resend/dedupe semantics used by boss, major, and vitality polling.
        """
        chest_addr = self._transport_addr("sound_player_chest_flags")
        if chest_addr is None:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(chest_addr, 4, "System Bus")]))[0]
        chest_bits = self._u32_le(raw)
        mapped_checked_locations = decode_bitfield_locations(
            chest_bits, self._sound_player_chest_location_ids_by_bit
        )
        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="sound-player-chest",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_sound_player_chest_poll_log",
        )

    async def _poll_hub_switch_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Read transport hub_switch_flags and map set bits to hub-switch locations.

        This register is written by the ROM payload when world-map big switches
        trigger a hub-door unlock callback. Polling mirrors existing resend/dedupe
        semantics used by other transport-backed location families.
        """
        switch_addr = self._transport_addr("hub_switch_flags")
        if switch_addr is None:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(switch_addr, 4, "System Bus")]))[0]
        switch_bits = self._u32_le(raw)

        # Keep baseline across AP reconnects, but re-baseline on BizHawk/ROM stream
        # identity changes (transport reconnect, core swap, or ROM resync).
        stream_marker = getattr(ctx.bizhawk_ctx, "streams", None)
        if self._hub_switch_stream_marker is None:
            self._hub_switch_stream_marker = stream_marker
        elif stream_marker is not self._hub_switch_stream_marker:
            self._hub_switch_stream_marker = stream_marker
            self._hub_switch_session_initialized = False
            self._hub_switch_baseline_mask = None

        # Capture baseline only on first hub-switch poll of a session when the server
        # has not acknowledged any checks yet. This suppresses stale cross-session
        # transport bits on truly fresh sessions without suppressing legitimate
        # reconnect resends that are missing on the server.
        has_any_server_acknowledgements = bool(ctx.checked_locations)
        # Protocol 2 restores seed-bound native saved checks. They can predate
        # the first server connection and must not be treated as stale RAM.
        if getattr(ctx, "slot_data", {}).get("hub_connection_protocol_version") == 2:
            self._hub_switch_baseline_mask = 0
        if not self._hub_switch_session_initialized:
            self._hub_switch_session_initialized = True
            if self._hub_switch_baseline_mask is None and switch_bits != 0 and not has_any_server_acknowledgements:
                self._hub_switch_baseline_mask = switch_bits
                self._log_verbose(
                    "info",
                    "KirbyAM: hub-switch baseline initialized from first-poll transport state before any server acknowledgements (baseline=0x%08X)",
                    switch_bits,
                )

        effective_switch_bits = switch_bits & ~(self._hub_switch_baseline_mask or 0)
        mapped_checked_locations = decode_bitfield_locations(
            effective_switch_bits, self._hub_switch_location_ids_by_bit
        )
        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="hub-switch",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_hub_switch_poll_log",
        )

    async def _reconcile_lever_activations(self, ctx):
        """Restore acknowledged pulls after reset, without granting wall ownership.

        Recompute from this Connected session every tick; never cache a mask or
        use received wall items. New patches save physical pulls independently.
        """
        import base64
        session = self._authenticated_session_key(ctx)
        if (not self._server_session_ready(ctx) or None in session
                or self._lever_checked_session != session):
            return
        active = self._active_location_id_set(ctx)
        checked = getattr(ctx, "checked_locations", None)
        auth = self._health_rom_auth
        if (not active or not isinstance(checked, set) or auth is None
                or len(auth) != _AUTH_TOKEN_SIZE
                or base64.b64encode(auth).decode() != ctx.auth):
            return
        mask = 0
        for bit, locations in self._lever_location_ids_by_bit.items():
            if any(location in checked and location in active for location in locations):
                mask |= 1 << bit
        lever_addr = self._transport_addr(_LEVER_ACTIVATION_FLAGS_ADDR_KEY)
        cookie_addr = self._transport_addr("mailbox_init_cookie")
        if not mask or lever_addr is None or cookie_addr is None:
            return
        connector, server = ctx.bizhawk_ctx, ctx.server
        save_version = ctx.slot_data.get("physical_check_save_version")
        if save_version is not None:
            from .completion import (
                FULL_COMPLETION_MARKER_OFFSET, PHYSICAL_SAVE_ADDRESS, SAVE_ID_ADDRESS,
                merge_acknowledged_levers, physical_check_save_marker,
            )
            marker = physical_check_save_marker(save_version)
            if marker is None:
                return
            socket = server.socket
            slot_data = ctx.slot_data
            auth_addr = self._require_auth_token_offset(ctx)
            guards = [(auth_addr, auth, "ROM"),
                      (FULL_COMPLETION_MARKER_OFFSET, marker, "ROM"),
                      (cookie_addr, (0x4B41504D).to_bytes(4, "little"), "System Bus")]
            reads = [(PHYSICAL_SAVE_ADDRESS, 20, "System Bus"), (SAVE_ID_ADDRESS, 2, "System Bus")]
            saved = await runtime.guarded_read(connector, reads, guards)
            if (saved is None or len(saved) != 2 or len(saved[0]) != 20 or len(saved[1]) != 2
                    or int.from_bytes(saved[1], "little") > 2 or not self._server_session_ready(ctx)
                    or ctx.server is not server or server.socket is not socket or ctx.bizhawk_ctx is not connector
                    or ctx.slot_data is not slot_data or session != self._authenticated_session_key(ctx)
                    or self._lever_checked_session != session):
                return
            updated = merge_acknowledged_levers(saved[0], auth, mask)
            if updated != saved[0]:
                # Update the existing native RAM save buffer, never SRAM/checksums.
                # The payload restores its volatile latches from this record.
                await runtime.guarded_write(connector, [(PHYSICAL_SAVE_ADDRESS, updated, "System Bus")],
                                            guards + [(PHYSICAL_SAVE_ADDRESS, saved[0], "System Bus"),
                                                      (SAVE_ID_ADDRESS, saved[1], "System Bus")])
            return
        raw = await runtime.read(connector, [
            (lever_addr, 4, "System Bus"), (cookie_addr, 4, "System Bus")])
        if (len(raw) != 2 or any(len(value) != 4 for value in raw)
                or self._u32_le(raw[1]) != 0x4B41504D
                or not self._server_session_ready(ctx)
                or session != self._authenticated_session_key(ctx)
                or self._lever_checked_session != session
                or ctx.server is not server or ctx.bizhawk_ctx is not connector):
            return
        bits = self._u32_le(raw[0])
        if bits | mask == bits:
            return
        # Compare-and-merge: a concurrent pull/reset causes a retry next tick.
        # ROM auth is guarded in the same request, preventing a ROM/slot swap
        # after the watcher's identity check from receiving the previous mask.
        auth_addr = self._require_auth_token_offset(ctx)
        await runtime.guarded_write(connector, [
            (lever_addr, (bits | mask).to_bytes(4, "little"), "System Bus")
        ], [(lever_addr, raw[0], "System Bus"),
            (cookie_addr, raw[1], "System Bus"), (auth_addr, auth, "ROM")])

    async def _poll_lever_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """Read ROM-latched physical lever activations and map them to LocationChecks.

        Issue #859 deliberately separates location authority from the native
        wall-unlock bits. The physical chest-collection hook writes bits 0..3 to
        lever_activation_flags and suppresses the native wall effect; AP Lever
        Wall item delivery may therefore set native wall state independently.
        """
        lever_addr = self._transport_addr(_LEVER_ACTIVATION_FLAGS_ADDR_KEY)
        if lever_addr is None or not self._lever_location_ids_by_bit:
            return

        raw = (await runtime.read(ctx.bizhawk_ctx, [(lever_addr, 4, "System Bus")]))[0]
        if len(raw) != 4:
            return
        lever_bits = self._u32_le(raw)
        active_location_ids = self._active_location_id_set(ctx)
        mapped_checked_locations = decode_bitfield_locations(
            lever_bits,
            self._lever_location_ids_by_bit,
            active_location_ids=active_location_ids,
        )
        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="lever",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_lever_poll_log",
        )

    async def _apply_dynamic_kirby_color_reroll(
        self,
        ctx: KirbyAmBizHawkClientContext,
        *,
        trigger: str,
        native_room_id: int | None = None,
    ) -> bool:
        """Choose a different supported color, write it to EWRAM, and clear the apply latch."""
        if not await self._color_catalog_ready(ctx):
            return False

        color_transport_addr = self._transport_addr("starting_kirby_color_id")
        color_applied_addr = self._transport_addr("starting_kirby_color_applied")
        if color_transport_addr is None or color_applied_addr is None:
            return False

        valid_colors = self._valid_color_ids_for_slot(ctx)
        current_color_id = self._starting_kirby_color_synced_id
        if current_color_id is None or current_color_id not in valid_colors:
            config = self._get_starting_kirby_color_config(ctx)
            if config is None:
                return False
            current_color_id = config[0]

        next_color = choose_different_kirby_color(
            current_color_id,
            self._room_transition_color_rng,
            extra_colors=self._slot_player_palettes(ctx),
        )

        try:
            await runtime.write(
                ctx.bizhawk_ctx,
                [
                    (
                        color_transport_addr,
                        int(next_color.color_id).to_bytes(4, "little"),
                        "System Bus",
                    ),
                    (
                        color_applied_addr,
                        (0).to_bytes(4, "little"),
                        "System Bus",
                    ),
                ],
            )
        except (
            bizhawk.RequestFailedError,
            bizhawk.ConnectorError,
            bizhawk.SyncError,
            TypeError,
            AttributeError,
        ):
            return False

        self._starting_kirby_color_synced_id = next_color.color_id
        self._starting_kirby_color_revalidate_counter = 0
        if native_room_id is not None:
            self._log_verbose(
                "info",
                "KirbyAM: %s requested Kirby color %s -> %s (%s) (native=0x%04X)",
                trigger,
                current_color_id,
                next_color.display_name,
                next_color.color_id,
                native_room_id,
            )
        else:
            self._log_verbose(
                "info",
                "KirbyAM: %s requested Kirby color %s -> %s (%s)",
                trigger,
                current_color_id,
                next_color.display_name,
                next_color.color_id,
            )
        return True

    async def _maybe_randomize_kirby_color_on_room_transition(
        self,
        ctx: KirbyAmBizHawkClientContext,
        native_room_id: int,
    ) -> None:
        """Change Kirby to a different supported color after a native room change."""
        if not self._room_transition_random_color_enabled(ctx):
            self._room_transition_color_last_native_room_id = None
            return

        if not await self._color_catalog_ready(ctx):
            return

        previous_room_id = self._room_transition_color_last_native_room_id
        if previous_room_id is None:
            # Establish a reconnect/startup baseline without treating connection
            # itself as a room transition.
            self._room_transition_color_last_native_room_id = native_room_id
            return
        if native_room_id == previous_room_id:
            return

        if not await self._apply_dynamic_kirby_color_reroll(
            ctx,
            trigger="room transition",
            native_room_id=native_room_id,
        ):
            # Leave the old room baseline in place so the next watcher tick can
            # retry the same transition.
            return

        self._room_transition_color_last_native_room_id = native_room_id

    async def _poll_kirby_color_damage_and_respawn_triggers(
        self,
        ctx: KirbyAmBizHawkClientContext,
    ) -> None:
        """Reroll Kirby's color once on non-lethal HP loss and/or respawn after death."""
        hit_enabled = self._hit_random_color_enabled(ctx)
        death_enabled = self._death_random_color_enabled(ctx)
        if not hit_enabled and not death_enabled:
            self._color_trigger_prev_hp = None
            self._color_trigger_was_dead = False
            return

        hp_addr = self._native_addr(_KIRBY_HP_ADDR_KEY)
        if hp_addr is None:
            return

        raw_values = await runtime.read(ctx.bizhawk_ctx, [(hp_addr, _KIRBY_HP_READ_WIDTH, "System Bus")])
        if not raw_values or len(raw_values[0]) < _KIRBY_HP_READ_WIDTH:
            return
        hp = self._s8(raw_values[0])

        if hp <= 0:
            self._color_trigger_was_dead = True
            self._color_trigger_prev_hp = 0
            return

        if self._color_trigger_was_dead:
            if death_enabled:
                applied = await self._apply_dynamic_kirby_color_reroll(ctx, trigger="respawn")
                if not applied:
                    return
            self._color_trigger_was_dead = False
            self._color_trigger_prev_hp = hp
            return

        prev_hp = self._color_trigger_prev_hp
        if prev_hp is None:
            self._color_trigger_prev_hp = hp
            return

        if hp < prev_hp and hit_enabled:
            applied = await self._apply_dynamic_kirby_color_reroll(ctx, trigger="damage")
            if not applied:
                return
        self._color_trigger_prev_hp = hp

    async def _poll_ability_decay_telemetry(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """Read Ability Decay EWRAM telemetry and dispatch countdown or expiration notices."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return
        decay_mode = int(slot_data.get("ability_decay_mode", ABILITY_DECAY_MODE_OFF))
        if decay_mode == ABILITY_DECAY_MODE_OFF:
            return
        state_addr = self._transport_addr("ability_decay_state")
        if state_addr is None:
            return
        raw_values = await runtime.read(ctx.bizhawk_ctx, [(state_addr, ABILITY_DECAY_STATE_SIZE, "System Bus")])
        if not raw_values or len(raw_values[0]) < ABILITY_DECAY_STATE_SIZE:
            return
        state = decode_ability_decay_state(raw_values[0])
        if state is None or state.mode == ABILITY_DECAY_MODE_OFF:
            return
        timer_seconds = int(slot_data.get("ability_decay_timer", ABILITY_DECAY_DEFAULT_TIMER))
        transition_limit = int(slot_data.get("ability_decay_transitions", ABILITY_DECAY_DEFAULT_TRANSITIONS))
        await self._emit_ability_decay_notice(ctx, state, timer_seconds, transition_limit)

    async def _emit_ability_decay_notice(
        self,
        ctx: KirbyAmBizHawkClientContext,
        state: Any,
        timer_seconds: int,
        transition_limit: int,
    ) -> None:
        """Emit deduplicated OSD and log notifications for one Ability Decay telemetry snapshot."""
        last_counter = self._ability_decay_last_event_counter
        if last_counter is None:
            self._ability_decay_last_event_counter = state.decay_event_counter
        elif state.decay_event_counter > last_counter:
            self._ability_decay_last_event_counter = state.decay_event_counter
            self._ability_decay_last_warning_key = None
            self._ability_decay_last_pending_key = None
            ability_name = _ABILITY_ID_TO_NAME.get(
                state.last_decayed_ability, f"Ability {state.last_decayed_ability}"
            )
            expired_msg = format_ability_decay_expired(
                ability_name,
                state.last_decay_reason,
                timer_seconds,
                transition_limit,
            )
            self._log_client("info", "KirbyAM: %s", expired_msg)
            await self._display_client_message(ctx, expired_msg)
            return

        if state.tracked_ability == 0:
            self._ability_decay_last_warning_key = None
            self._ability_decay_last_pending_key = None
            return

        ability_name = _ABILITY_ID_TO_NAME.get(state.tracked_ability, f"Ability {state.tracked_ability}")
        if state.pending_strip != 0:
            pending_key = (state.tracked_ability, state.decay_event_counter)
            if self._ability_decay_last_pending_key != pending_key:
                self._ability_decay_last_pending_key = pending_key
                pending_msg = format_ability_decay_pending(ability_name)
                self._log_client("info", "KirbyAM: %s", pending_msg)
                await self._display_client_message(ctx, pending_msg)
            return

        self._ability_decay_last_pending_key = None
        if state.warning_stage > 0:
            warning_key = (state.tracked_ability, state.decay_event_counter, state.warning_stage)
            if self._ability_decay_last_warning_key != warning_key:
                self._ability_decay_last_warning_key = warning_key
                countdown_msg = format_ability_decay_countdown(ability_name, state.mode, state.warning_stage)
                if countdown_msg is not None:
                    self._log_client("info", "KirbyAM: %s", countdown_msg)
                    await self._display_client_message(ctx, countdown_msg)
        elif self._ability_decay_last_warning_key is not None and (
            self._ability_decay_last_warning_key[0] != state.tracked_ability
            or self._ability_decay_last_warning_key[1] != state.decay_event_counter
        ):
            self._ability_decay_last_warning_key = None

    async def _poll_amnesia_telemetry(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """Read Amnesia Trap EWRAM telemetry and dispatch deduplicated OSD notices."""
        state_addr = self._transport_addr("amnesia_state")
        if state_addr is None:
            return
        raw_values = await runtime.read(ctx.bizhawk_ctx, [(state_addr, AMNESIA_STATE_SIZE, "System Bus")])
        if not raw_values or len(raw_values[0]) < AMNESIA_STATE_SIZE:
            return
        state = decode_amnesia_state(raw_values[0])
        if state is None:
            return
        await self._emit_amnesia_notice(ctx, state)

    async def _emit_amnesia_notice(
        self,
        ctx: KirbyAmBizHawkClientContext,
        state: AmnesiaState,
    ) -> None:
        """Emit deduplicated OSD and log notices for Amnesia activation, blocks, warnings, and clears."""
        if self._amnesia_last_epoch is None:
            self._amnesia_last_epoch = state.last_epoch
            self._amnesia_last_trigger_count = state.trigger_count
            self._amnesia_last_blocked_count = state.blocked_count
            self._amnesia_last_clear_count = state.clear_count
            self._amnesia_last_warning_stage = state.warning_stage
            return

        if state.last_epoch != self._amnesia_last_epoch:
            self._amnesia_last_epoch = state.last_epoch
            self._amnesia_last_warning_stage = 0

        if state.trigger_count < self._amnesia_last_trigger_count:
            self._amnesia_last_trigger_count = state.trigger_count
        if state.blocked_count < self._amnesia_last_blocked_count:
            self._amnesia_last_blocked_count = state.blocked_count
        if state.clear_count < self._amnesia_last_clear_count:
            self._amnesia_last_clear_count = state.clear_count

        if state.trigger_count > self._amnesia_last_trigger_count:
            prev_active = self._amnesia_last_trigger_count > 0 and state.frames_remaining > 20 * 60
            self._amnesia_last_trigger_count = state.trigger_count
            self._amnesia_last_warning_stage = state.warning_stage
            seconds = format_amnesia_seconds(state.frames_remaining)
            msg = (
                f"Amnesia Trap! Extended to {seconds}s"
                if prev_active
                else f"Amnesia Trap! Copy abilities blocked for {seconds}s"
            )
            self._log_client("info", "KirbyAM: %s", msg)
            await self._display_client_message(ctx, msg)

        if state.blocked_count > self._amnesia_last_blocked_count:
            self._amnesia_last_blocked_count = state.blocked_count
            if state.active:
                ability_name = _ABILITY_ID_TO_NAME.get(
                    state.last_blocked_ability, f"Ability #{state.last_blocked_ability}"
                )
                seconds = format_amnesia_seconds(state.frames_remaining)
                msg = f"Amnesia active ({seconds}s left) — cannot learn {ability_name}!"
                self._log_client("info", "KirbyAM: %s", msg)
                await self._display_client_message(ctx, msg)

        if state.active and state.warning_stage > self._amnesia_last_warning_stage:
            self._amnesia_last_warning_stage = state.warning_stage
            msg = "Amnesia wearing off (5s remaining)"
            self._log_client("info", "KirbyAM: %s", msg)
            await self._display_client_message(ctx, msg)

        if state.clear_count > self._amnesia_last_clear_count:
            self._amnesia_last_clear_count = state.clear_count
            self._amnesia_last_warning_stage = 0
            if state.last_clear_reason == AMNESIA_CLEAR_EXPIRED:
                msg = "Amnesia wore off — copy abilities restored"
                self._log_client("info", "KirbyAM: %s", msg)
                await self._display_client_message(ctx, msg)
            elif state.last_clear_reason in (AMNESIA_CLEAR_DEATH, AMNESIA_CLEAR_BOSS_EXEMPT):
                msg = "Amnesia cleared!"
                self._log_client("info", "KirbyAM: %s", msg)
                await self._display_client_message(ctx, msg)

    async def _poll_tutorial_color_room_transition(
        self,
        ctx: KirbyAmBizHawkClientContext,
    ) -> None:
        """Observe room changes during the native tutorial AI state only."""
        current_room_addr = self._native_addr(_CURRENT_ROOM_ADDR_KEY)
        if current_room_addr is None:
            return

        try:
            raw = (await runtime.read(
                ctx.bizhawk_ctx,
                [(current_room_addr, 2, "System Bus")],
            ))[0]
        except (
            bizhawk.RequestFailedError,
            bizhawk.ConnectorError,
            bizhawk.SyncError,
            TypeError,
            AttributeError,
        ):
            return
        if len(raw) != 2:
            return

        native_room_id = unpack_from("<H", raw)[0]
        # 0xFFFF is the native no-room sentinel during startup/teardown. Do not
        # establish a baseline from it or treat its replacement as a transition.
        if native_room_id == 0xFFFF:
            return
        await self._maybe_randomize_kirby_color_on_room_transition(ctx, native_room_id)

    async def _poll_room_entry_logging(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Detect native room changes, log the current room, and broadcast tracker updates.

        Reads gCurLevelInfo[0].currentRoom (u16 at current_room_native). When the
        value changes, resolves the native room ID to a doorsIdx via gRoomProps[] in
        ROM, then maps doorsIdx to room metadata from rooms.json.

        Room changes are written as file-only diagnostics (never shown in the
        AP client stream). On room change, emits a typed Bounce payload to this
        slot for tracker consumers.
        """
        current_room_addr = self._native_addr(_CURRENT_ROOM_ADDR_KEY)
        if current_room_addr is None:
            return

        try:
            raw = (await runtime.read(ctx.bizhawk_ctx, [(current_room_addr, 2, "System Bus")]))[0]
        except (bizhawk.RequestFailedError, bizhawk.ConnectorError, bizhawk.SyncError, TypeError, AttributeError):
            # Room-entry diagnostics are best-effort and must never block watcher progress.
            return
        if len(raw) != 2:
            return

        native_room_id = unpack_from("<H", raw)[0]
        await self._maybe_randomize_kirby_color_on_room_transition(ctx, native_room_id)
        room_key = self._get_current_room_key(ctx)
        if getattr(self, "_discovered_transitions_pending", None):
            discovered_key = self._get_discovered_transitions_key(ctx)
            if discovered_key and getattr(self, "_discovered_transitions_synced_key", "") == discovered_key:
                await self._flush_discovered_transitions(ctx, discovered_key)
        tracker_room_pending = self._is_tracker_room_update_pending(ctx, room_key, native_room_id)
        room_changed = native_room_id != self._last_native_room_id
        send_pending = native_room_id != self._last_sent_room_update_native_room_id

        if not room_changed and not send_pending and not tracker_room_pending:
            return

        if room_changed:
            # Clear stale room context before any lookup that may fail.
            self._last_room_region_key = ""

        # Resolve doorsIdx via gRoomProps[native_room_id].doorsIdx (ROM read).
        doors_idx_read = self._active_rom_profile(ctx).room_props_doors_idx_read(
            native_room_id,
            stride=_ROOM_PROPS_STRIDE,
            doors_idx_offset=_ROOM_PROPS_DOORS_IDX_OFFSET,
        )
        try:
            doors_raw = (await runtime.read(ctx.bizhawk_ctx, [doors_idx_read]))[0]
        except (bizhawk.RequestFailedError, bizhawk.ConnectorError, bizhawk.SyncError, TypeError, AttributeError):
            self._log_verbose(
                "info",
                "KirbyAM: room entry — native=0x%04x (doorsIdx lookup failed)",
                native_room_id,
            )
            return

        if len(doors_raw) != 2:
            return

        doors_idx = unpack_from("<H", doors_raw)[0]
        room_label = self._room_label_by_doors_idx.get(doors_idx, f"<unknown doorsIdx={doors_idx}>")
        room_region_key = self._room_region_key_by_doors_idx.get(doors_idx, "")
        self._last_room_region_key = room_region_key

        if room_changed:
            prev_native_room_id = self._last_native_room_id
            self._last_native_room_id = native_room_id
            self._log_verbose(
                "info",
                "KirbyAM: entered room %s (native=0x%04x, doorsIdx=%d)",
                room_label,
                native_room_id,
                doors_idx,
            )
            await self._maybe_record_discovered_transition(ctx, prev_native_room_id, native_room_id)

        if ctx.slot is not None and send_pending:
            try:
                await runtime.send_msgs(ctx, [{
                    "cmd": "Bounce",
                    "slots": [ctx.slot],
                    "data": {
                        "type": _ROOM_UPDATE_BOUNCE_TYPE,
                        "nativeRoomId": native_room_id,
                        "doorsIdx": doors_idx,
                        "roomRegionKey": room_region_key,
                        "roomLabel": room_label,
                    },
                }])
            except Exception as exc:
                # Tracker room updates are best-effort and must not break watcher progression.
                self._log_verbose(
                    "warning",
                    "KirbyAM: failed to send room update bounce (native=0x%04x, doorsIdx=%d): %s",
                    native_room_id,
                    doors_idx,
                    exc,
                )
                return
            self._last_sent_room_update_native_room_id = native_room_id

        if tracker_room_pending and room_key:
            try:
                await runtime.send_msgs(ctx, [{
                    "cmd": "Set",
                    "key": room_key,
                    "default": "0_S",
                    "want_reply": False,
                    "operations": [
                        {"operation": "replace", "value": native_room_id},
                    ],
                }])
            except Exception as exc:
                # Tracker room storage updates are best-effort and must not break watcher progression.
                self._log_verbose(
                    "warning",
                    "KirbyAM: failed to send tracker room storage update (key=%s, native=0x%04x): %s",
                    room_key,
                    native_room_id,
                    exc,
                )

    def _get_current_room_key(self, ctx: KirbyAmBizHawkClientContext) -> str:
        team = getattr(ctx, "team", None)
        slot = getattr(ctx, "slot", None)
        if team is None or slot is None:
            return ""

        room_key = f"{_TRACKER_ROOM_KEY_PREFIX}{team}_{slot}"
        if room_key != self._current_room_key:
            self._current_room_key = room_key
            set_notify = getattr(ctx, "set_notify", None)
            if callable(set_notify):
                set_notify(room_key)
        return room_key

    def _get_discovered_transitions_key(self, ctx: KirbyAmBizHawkClientContext) -> str:
        """Return and subscribe to the DataStorage key for discovered room transitions."""
        if not hasattr(self, "_discovered_transitions_key"):
            self._discovered_transitions_key = ""
        if not hasattr(self, "_discovered_transitions"):
            self._discovered_transitions = set()
        if not hasattr(self, "_discovered_transitions_synced_key"):
            self._discovered_transitions_synced_key = ""
        if not hasattr(self, "_discovered_transitions_pending"):
            self._discovered_transitions_pending = set()
        team = getattr(ctx, "team", None)
        slot = getattr(ctx, "slot", None)
        if team is None or slot is None:
            return ""

        key = f"{DISCOVERED_TRANSITIONS_KEY_PREFIX}{team}_{slot}"
        if key != self._discovered_transitions_key:
            if self._discovered_transitions_key:
                self._discovered_transitions.clear()
                self._discovered_transitions_pending.clear()
            self._discovered_transitions_synced_key = ""
            self._discovered_transitions_key = key
            set_notify = getattr(ctx, "set_notify", None)
            if callable(set_notify):
                set_notify(key)
        stored_data = getattr(ctx, "stored_data", None)
        if isinstance(stored_data, dict) and key in stored_data:
            self._discovered_transitions_synced_key = key
            if isinstance(stored_data[key], list):
                for entry in stored_data[key]:
                    if isinstance(entry, (list, tuple)) and len(entry) == 2:
                        self._discovered_transitions.add((int(entry[0]), int(entry[1])))
        return key

    def _sync_discovered_transitions_from_server(self, key: str, value: Any) -> None:
        """Merge server-stored discovered transition pairs from Retrieved/SetReply."""
        if not key or key != getattr(self, "_discovered_transitions_key", ""):
            return
        if not hasattr(self, "_discovered_transitions"):
            self._discovered_transitions = set()
        self._discovered_transitions_synced_key = key
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, (list, tuple)) and len(entry) == 2:
                    self._discovered_transitions.add((int(entry[0]), int(entry[1])))

    async def _flush_discovered_transitions(
        self,
        ctx: KirbyAmBizHawkClientContext,
        discovered_key: str,
    ) -> None:
        """Push locally discovered room transitions to DataStorage once server state synced."""
        if not discovered_key or getattr(self, "_discovered_transitions_synced_key", "") != discovered_key:
            return
        try:
            await runtime.send_msgs(ctx, [{
                "cmd": "Set",
                "key": discovered_key,
                "default": [],
                "want_reply": False,
                "operations": [
                    {
                        "operation": "replace",
                        "value": [[src, dst] for src, dst in sorted(self._discovered_transitions)],
                    },
                ],
            }])
            if hasattr(self, "_discovered_transitions_pending"):
                self._discovered_transitions_pending.clear()
        except Exception as exc:
            self._log_verbose(
                "warning",
                "KirbyAM: failed to send discovered transitions update (%s): %s",
                discovered_key,
                exc,
            )

    def _get_valid_transition_pairs(self, slot_data: dict[str, Any]) -> set[tuple[int, int]] | None:
        """Build cached allowed (source_room, dest_room) pairs from slot room_transitions."""
        rt = slot_data.get("room_transitions")
        if not isinstance(rt, dict):
            tracker = slot_data.get("tracker")
            rt = tracker.get("room_transitions") if isinstance(tracker, dict) else None
        if not isinstance(rt, dict):
            return None
        assignments = rt.get("portal_assignments")
        if not isinstance(assignments, dict) or not assignments:
            return None
        slot_id = id(slot_data)
        if (
            getattr(self, "_valid_transition_pairs_slot_id", None) == slot_id
            and getattr(self, "_valid_transition_pairs", None) is not None
        ):
            return self._valid_transition_pairs
        from .room_randomizer import portals_by_id
        pby_id = portals_by_id()
        pairs: set[tuple[int, int]] = set()
        for src_pid, dst_pid in assignments.items():
            src_portal = pby_id.get(str(src_pid))
            arr_portal = pby_id.get(str(dst_pid))
            if src_portal is not None and arr_portal is not None:
                pairs.add((src_portal.source_native_room, arr_portal.vanilla_dest_native_room))
        self._valid_transition_pairs = pairs
        self._valid_transition_pairs_slot_id = slot_id
        return pairs

    async def _maybe_record_discovered_transition(
        self,
        ctx: KirbyAmBizHawkClientContext,
        prev_native_room_id: int | None,
        native_room_id: int,
    ) -> None:
        """Record an observed portal room transition and queue/flush server persistence."""
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict) or not slot_data.get("experimental_room_transition_randomization", 0):
            return
        if prev_native_room_id is None or prev_native_room_id == 0xFFFF or native_room_id == 0xFFFF:
            return
        if prev_native_room_id == native_room_id:
            return
        if prev_native_room_id >= 980 or native_room_id >= 980:
            return

        pair = (int(prev_native_room_id), int(native_room_id))
        valid_pairs = self._get_valid_transition_pairs(slot_data)
        if valid_pairs is not None and pair not in valid_pairs:
            return
        if getattr(self, "_last_transition_event_counter", None) is not None:
            now = time.monotonic()
            recent = getattr(self, "_recent_portal_transition_events", None)
            if not isinstance(recent, dict):
                return
            for stale_pair in [k for k, ts in recent.items() if now - ts > 10.0]:
                del recent[stale_pair]
            event_ts = recent.get(pair)
            if event_ts is None or now - event_ts > 10.0:
                return
            recent.pop(pair, None)

        discovered_key = self._get_discovered_transitions_key(ctx)
        if pair in self._discovered_transitions:
            if (
                discovered_key
                and getattr(self, "_discovered_transitions_pending", None)
                and getattr(self, "_discovered_transitions_synced_key", "") == discovered_key
            ):
                await self._flush_discovered_transitions(ctx, discovered_key)
            return
        self._discovered_transitions.add(pair)
        if not discovered_key:
            return
        if getattr(self, "_discovered_transitions_synced_key", "") != discovered_key:
            if not hasattr(self, "_discovered_transitions_pending"):
                self._discovered_transitions_pending = set()
            self._discovered_transitions_pending.add(pair)
            return
        await self._flush_discovered_transitions(ctx, discovered_key)

    @staticmethod
    def _is_tracker_room_update_pending(
        ctx: KirbyAmBizHawkClientContext,
        room_key: str,
        native_room_id: int,
    ) -> bool:
        if not room_key:
            return False
        stored_data = getattr(ctx, "stored_data", None)
        if not isinstance(stored_data, dict):
            return False
        return stored_data.get(room_key, "") != native_room_id

    async def _poll_room_sanity_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Read native gVisitedDoors[doorsIdx] entries and map visit bit (bit 15) to room-sanity locations.

        The room-sanity location bit_index field stores the native doorsIdx value.
        Polling is level-based and reconnect-safe: checks are resent until the server
        acknowledges them in ctx.checked_locations.
        """
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return
        room_sanity_enabled = self._coerce_bool(slot_data.get("room_sanity", False), False)
        # Core landmarks are active independently of the optional room visits.
        # The local catalog identifies them; the server still limits what this slot can report.
        location_ids_by_bit = (self._room_sanity_location_ids_by_bit if room_sanity_enabled
                               else self._core_landmark_location_ids_by_bit)

        if not location_ids_by_bit:
            return

        raw_view = await self._get_room_visit_flags_view(ctx)
        if raw_view is None:
            return

        mapped_checked_locations: set[int] = set()
        for doors_idx, location_ids in location_ids_by_bit.items():
            if doors_idx < 0 or doors_idx >= _ROOM_VISIT_FLAGS_ENTRY_COUNT:
                continue
            entry_value = unpack_from("<H", raw_view, doors_idx * 2)[0]
            if entry_value & _ROOM_VISIT_FLAGS_BIT_MASK:
                mapped_checked_locations.update(location_ids)

        active_location_ids = self._active_location_id_set(ctx)
        if active_location_ids is not None:
            mapped_checked_locations &= active_location_ids

        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="room-sanity",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_room_sanity_poll_log",
        )

    async def _poll_area_visit_locations(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Map first visited rooms to area-first-visit location checks.

        Uses native gVisitedDoors[doorsIdx] bit 15 and a static doorsIdx -> area mapping
        built from rooms.json. Polling is level-based and reconnect-safe: checks are
        resent until server acknowledgement is present in ctx.checked_locations.
        """
        if not self._area_visit_location_ids_by_area_id or not self._room_area_id_by_doors_idx:
            return

        raw_view = await self._get_room_visit_flags_view(ctx)
        if raw_view is None:
            return

        visited_area_ids: set[int] = set()
        for doors_idx, area_id in self._room_area_id_by_doors_idx.items():
            if doors_idx < 0 or doors_idx >= _ROOM_VISIT_FLAGS_ENTRY_COUNT:
                continue
            entry_value = unpack_from("<H", raw_view, doors_idx * 2)[0]
            if entry_value & _ROOM_VISIT_FLAGS_BIT_MASK:
                visited_area_ids.add(area_id)

        mapped_checked_locations: set[int] = set()
        for area_id in self._area_visit_area_ids_sorted:
            if area_id in visited_area_ids:
                mapped_checked_locations.update(self._area_visit_location_ids_by_area_id.get(area_id, []))

        await KirbyAmClient._dispatch_polled_locations(
            self,
            ctx,
            label="area-first-visit",
            mapped_checked_locations=mapped_checked_locations,
            last_log_attr="_last_area_visit_poll_log",
        )

    async def _probe_boss_defeat_candidates(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Probe native candidate boss table bytes for diagnostics only.

        Boss-defeat checks are transport-authoritative via boss_defeat_flags.
        Native probe rises are logged to aid low-level debugging and telemetry.
        """
        base_addr = self._native_addr("boss_mirror_table_native")
        if base_addr is None:
            return

        # Re-baseline on BizHawk reconnect by tracking the stream object identity.
        # Use direct object reference (not id()) to prevent false negatives when CPython
        # reuses an integer ID for a newly allocated stream after the old one is GC'd.
        stream_marker = getattr(ctx.bizhawk_ctx, "streams", None)
        if self._boss_probe_stream_marker is None:
            self._boss_probe_stream_marker = stream_marker
        elif stream_marker is not self._boss_probe_stream_marker:
            self._boss_probe_stream_marker = stream_marker
            self._last_boss_probe_snapshot = None

        raw = (await runtime.read(
            ctx.bizhawk_ctx,
            [(base_addr, _BOSS_MIRROR_TABLE_PROBE_BYTES, "System Bus")],
        ))[0]

        if self._last_boss_probe_snapshot is None:
            self._last_boss_probe_snapshot = raw
            return

        old = self._last_boss_probe_snapshot
        self._last_boss_probe_snapshot = raw

        # Pad to equal width defensively if emulator returned an unexpected size.
        width = max(len(old), len(raw))
        old = old.ljust(width, b"\x00")
        raw = raw.ljust(width, b"\x00")

        rising_edges: list[str] = []
        for byte_index in range(width):
            prev_byte = old[byte_index]
            new_byte = raw[byte_index]
            rising_mask = (~prev_byte & 0xFF) & new_byte
            if rising_mask == 0:
                continue

            for bit in range(8):
                if (rising_mask >> bit) & 1:
                    absolute_addr = base_addr + byte_index
                    rising_edges.append(f"0x{absolute_addr:08X}[bit{bit}]")

        if rising_edges:
            self._log_verbose(
                "debug",
                "KirbyAM: boss candidate probe rising bits: %s",
                ", ".join(rising_edges),
            )

    async def _probe_unsafe_delivery_candidates(self, ctx: KirbyAmBizHawkClientContext) -> None:
        """
        Observe optional native counters relevant to Issue #223 unsafe delivery windows.

        This is research-only scaffolding. It does not block delivery and only logs
        counter changes for candidate miniboss signals when addresses are configured.
        """
        reads: list[tuple[int, int, str]] = []
        labels: list[str] = []
        for key, label in _OPTIONAL_UNSAFE_DELIVERY_COUNTERS:
            addr = self._native_addr(key)
            if addr is None:
                continue
            reads.append((addr, 4, "System Bus"))
            labels.append(label)

        if not reads:
            return

        stream_marker = getattr(ctx.bizhawk_ctx, "streams", None)
        if self._unsafe_delivery_probe_stream_marker is None:
            self._unsafe_delivery_probe_stream_marker = stream_marker
        elif stream_marker is not self._unsafe_delivery_probe_stream_marker:
            self._unsafe_delivery_probe_stream_marker = stream_marker
            self._last_unsafe_delivery_counter_values = {}

        raw_values = await runtime.read(ctx.bizhawk_ctx, reads)

        for label, raw in zip(labels, raw_values):
            current_value = self._u32_le(raw)
            previous_value = self._last_unsafe_delivery_counter_values.get(label)
            self._last_unsafe_delivery_counter_values[label] = current_value

            if previous_value is None or current_value == previous_value:
                continue

            self._log_verbose(
                "debug",
                "KirbyAM: unsafe-delivery candidate probe: %s changed %s -> %s",
                label,
                previous_value,
                current_value,
            )

    # --------------------------
    # Item delivery (mailbox protocol)
    # --------------------------

    async def _invincibility_candy_ready(self, ctx: KirbyAmBizHawkClientContext) -> bool:
        """Avoid reserving a transient receipt while native Candy cannot start."""
        hp_address = self._native_addr(_KIRBY_HP_ADDR_KEY)
        if hp_address is None:
            return False
        kirby = hp_address - 0x100
        room, task, flags, hp = await runtime.read(ctx.bizhawk_ctx, [
            (kirby + 0x60, 2, "System Bus"), (kirby + 0xCC, 4, "System Bus"),
            (kirby + 0x0C, 4, "System Bus"), (hp_address, 1, "System Bus"),
        ])
        return candy_delivery_ready(int.from_bytes(room, "little"), self._u32_le(task),
                                    self._u32_le(flags), self._s8(hp))

    async def _tutorial_starting_abilities_ready(self, ctx) -> bool:
        """A live tutorial, excluding title/demo/menu and dead Kirby."""
        keys = ("current_room_native", "demo_playback_flags_native", "kirby_hp_native")
        addresses = [self._native_addr(key) for key in keys]
        if any(address is None for address in addresses):
            return False
        room, demo, hp = await runtime.read(ctx.bizhawk_ctx, [
            (addresses[0], 2, "System Bus"), (addresses[1], 4, "System Bus"),
            (addresses[2], 1, "System Bus"),
        ])
        return (int.from_bytes(room, "little") in (803, 804, 805)
                and self._u32_le(demo) == 0 and self._s8(hp) > 0)

    @staticmethod
    def _is_precollected_item(item: object) -> bool:
        return getattr(item, "location", None) == -2 and getattr(item, "player", None) == 0

    @classmethod
    def _is_guaranteed_starting_ability_receipt(cls, item: object) -> bool:
        if getattr(item, "location", None) != -2 or getattr(item, "player", None) != 0:
            return False
        item_id = cls._coerce_u32(getattr(item, "item", None))
        entry = data.items.get(item_id)
        # Current explicit start_inventory permissions may be delivered in tutorial.
        return entry is not None and "Abilities" in entry.tags

    async def _restore_confirmed_file_progress(
        self, ctx: KirbyAmBizHawkClientContext, flag_addr: int,
    ) -> bool:
        """Restore only earlier, locally ACKed permanent receipts, never advance the cursor."""
        journal = self._receipt_journal
        auth = self._health_rom_auth
        if journal is None or auth is None or self._delivered_item_index <= 0:
            return True
        if not self._received_item_history_ready(ctx):
            return False
        cursor = self._delivered_item_index
        history = tuple(ctx.items_received)
        if cursor > len(history):
            return False
        socket = getattr(getattr(ctx, "server", None), "socket", None)
        streams = getattr(ctx.bizhawk_ctx, "streams", None)
        session = self._authenticated_session_key(ctx)
        keys_enabled = self._area_keys_enabled(ctx)
        combined_enabled = self._combine_area_keys_and_hub_connections_enabled(ctx)
        mask = 0
        try:
            for index in range(cursor):
                item = getattr(history[index], "item", None)
                area = _AREA_KEY_ITEM_ID_TO_AREA_ID.get(item, 0)
                if keys_enabled and 2 <= area <= 9:
                    bits = 1 << (area - 2)
                    if combined_enabled:
                        bits |= combined_hub_progress_mask_for_area_id(area)
                elif 1 <= (door := _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX.get(item, 0)) <= 15:
                    bits = 1 << (door + 7)
                else:
                    continue
                if (mask & bits) != bits and journal.acknowledged(receipt_key(history, index)):
                    mask |= bits
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._receipt_failure(f"could not verify previously received Area Keys or Hub Connections ({exc})")
            return False
        if not mask:
            return True

        auth_addr = self._require_auth_token_offset(ctx)
        ownership_addr = _OWNERSHIP_ADDR
        request_addr = PROGRESS_RESTORE_ADDRESS
        domain = "System Bus"
        raw, owned, request, rom, marker = await runtime.read(ctx.bizhawk_ctx, [
            (COPY_ROOM_CONTEXT_ADDRESS, 36, domain), (ownership_addr, 4, domain),
            (request_addr + 4, 4, domain), (auth_addr, 16, "ROM"),
            (COPY_ROOM_MARKER_OFFSET, len(COPY_ROOM_MARKER), "ROM"),
        ])
        fence = bytes(raw[:12])
        native_file = decode_copy_room_snapshot(raw, fence)

        def still_current() -> bool:
            return (journal is self._receipt_journal and auth == self._health_rom_auth
                    and session == self._authenticated_session_key(ctx)
                    and socket is getattr(getattr(ctx, "server", None), "socket", None)
                    and streams is getattr(ctx.bizhawk_ctx, "streams", None)
                    and self._received_item_history_ready(ctx)
                    and cursor == self._delivered_item_index
                    and history == tuple(ctx.items_received))

        if (native_file is None or bytes(rom) != auth or bytes(marker) != COPY_ROOM_MARKER
                or not still_current()):
            return False
        # Confirm by reading the seed-bound native save record on a later tick.
        owned_value = self._u32_le(owned)
        if owned_value & ~0x007FFFFF == (0xA8000000 | native_file.slot << 24):
            if owned_value & mask == mask:
                return True
            mask &= ~owned_value
        if self._u32_le(request):
            return False
        await runtime.guarded_write(ctx.bizhawk_ctx, [
            (request_addr, mask.to_bytes(4, "little") + fence[:4], domain),
        ], [
            (flag_addr, bytes(4), domain),
            (COPY_ROOM_CONTEXT_ADDRESS, fence, domain),
            (ownership_addr, bytes(owned), domain),
            (request_addr + 4, bytes(4), domain),
            (auth_addr, auth, "ROM"),
            (COPY_ROOM_MARKER_OFFSET, COPY_ROOM_MARKER, "ROM"),
        ])
        return False

    def _reconciled_precollect_requirement(
        self, ctx: KirbyAmBizHawkClientContext, item: object,
    ) -> tuple[str, int] | None:
        """Return (register_spec, bit_mask) if this precollect is reconciled per tick in RAM."""
        if not self._is_precollected_item(item):
            return None
        item_fields = self._extract_delivery_item_fields(item)
        if item_fields is None:
            return None
        item_id, _player_id = item_fields
        if item_id in TRANSIENT_ITEM_IDS:
            return None
        area_id = _MAP_ITEM_ID_TO_AREA_ID.get(item_id)
        if area_id is not None:
            if self._start_with_all_maps_enabled(ctx):
                return ("native:big_chest_bitfield_native", 1 << area_id)
            return None
        if item_id == _RAINBOW_ROUTE_AREA_KEY_ITEM_ID:
            if self._area_keys_enabled(ctx) and (self._starting_area_key_bits(ctx) & (1 << 1)):
                return ("transport:area_key_bitfield_runtime", 1 << 1)
            return None
        ability_name = ABILITY_UNLOCK_NAME_BY_ITEM_ID.get(item_id)
        if ability_name is not None:
            ability_id = ABILITY_NAME_TO_ID.get(ability_name)
            if ability_id is not None:
                return ("transport:ability_unlock_mask_runtime", 1 << ability_id)
            return None
        vitality_bit = VITALITY_ITEM_BITS.get(item_id, 0)
        if vitality_bit:
            return ("transport:delivered_vitality_item_bits", vitality_bit)
        return None

    async def _fast_advance_reconciled_precollects(
        self,
        ctx: KirbyAmBizHawkClientContext,
        *,
        rom_received_count: int | None,
        receipt_session: tuple[object, ...],
        delivery_socket: object,
        delivery_streams: object,
    ) -> tuple[int, bool]:
        """Advance past precollected items whose RAM state is already verified live."""
        start = self._delivered_item_index
        items = ctx.items_received
        candidates: list[tuple[object, str, int]] = []
        reg_addrs: dict[str, int] = {}

        for index in range(start, len(items)):
            itm = items[index]
            req = self._reconciled_precollect_requirement(ctx, itm)
            if req is None:
                break
            reg_spec, bit_mask = req
            if reg_spec not in reg_addrs:
                kind, key = reg_spec.split(":", 1)
                addr = self._native_addr(key) if kind == "native" else self._transport_addr(key)
                if addr is None:
                    break
                reg_addrs[reg_spec] = addr
            candidates.append((itm, reg_spec, bit_mask))

        if not candidates:
            return 0, False

        ordered_specs = list(reg_addrs.keys())
        raw_values = await runtime.read(
            ctx.bizhawk_ctx,
            [(reg_addrs[spec], 4, "System Bus") for spec in ordered_specs],
        )

        end = start + len(candidates)
        if (len(raw_values) != len(ordered_specs)
                or any(len(raw) != 4 for raw in raw_values)
                or receipt_session != (self._authenticated_session_key(ctx), getattr(self, "_health_rom_auth", None))
                or delivery_socket is not getattr(getattr(ctx, "server", None), "socket", None)
                or delivery_streams is not getattr(ctx.bizhawk_ctx, "streams", None)
                or (self._receipt_journal is not None and not self._received_item_history_ready(ctx))
                or self._delivered_item_index != start
                or len(ctx.items_received) < end
                or any(ctx.items_received[start + offset] is not item for offset, (item, _, _) in enumerate(candidates))):
            return 0, False

        observed = {spec: self._u32_le(raw) for spec, raw in zip(ordered_specs, raw_values)}
        count = 0
        for _itm, reg_spec, bit_mask in candidates:
            if (observed[reg_spec] & bit_mask) != bit_mask:
                break
            count += 1

        if count == 0:
            return 0, False

        if self._receipt_journal is not None:
            try:
                keys = [receipt_key(ctx.items_received, start + offset) for offset in range(count)]
                self._receipt_journal.acknowledge_silent_batch(keys)
            except (OSError, sqlite3.Error, ValueError) as exc:
                self._receipt_failure(f"could not record reconciled starting items ({exc})")
                return 0, True

        self._notified_receive_indices.update(range(start, start + count))
        self._delivered_item_index = start + count
        if rom_received_count is not None:
            self._delivery_counter_offset = max(0, self._delivered_item_index - rom_received_count)
        self._max_delivered_item_index_seen = max(self._max_delivered_item_index_seen, self._delivered_item_index)
        self._delivery_pending = False
        self._delivery_pending_frame = None
        self._delivery_pending_time = None
        self._delivery_pending_item_index = None
        self._delivery_timeout_streak = 0
        self._delivery_retry_not_before = 0.0
        self._delivery_payload_stall_warned = False
        self._receipt_error = None
        await self._persist_u32(ctx, "delivered_item_index", self._delivered_item_index)
        self._log_verbose(
            "info",
            "KirbyAM: fast-advanced %s reconciled starting item(s) to history index %s",
            count,
            self._delivered_item_index,
        )
        return count, False

    def _delivery_config(self) -> DeliveryConfig:
        return DeliveryConfig(
            ack_timeout_frames=_MAILBOX_ACK_TIMEOUT_FRAMES,
            ack_timeout_seconds=_MAILBOX_ACK_TIMEOUT_SECONDS,
            ack_retry_backoff_seconds=_MAILBOX_ACK_RETRY_BACKOFF_SECONDS,
            timeout_summary_every=_MAILBOX_TIMEOUT_SUMMARY_EVERY,
            burst_max_items=_DELIVERY_BURST_MAX_ITEMS,
            burst_time_budget_seconds=_DELIVERY_BURST_TIME_BUDGET_SECONDS,
            burst_max_stall_frames=_DELIVERY_BURST_MAX_STALL_FRAMES,
            burst_max_subframe_polls=_DELIVERY_BURST_MAX_SUBFRAME_POLLS,
            burst_subframe_sleep_seconds=_DELIVERY_BURST_SUBFRAME_SLEEP_SECONDS,
            deferral_item_ids=_MAILBOX_DEFERRAL_ITEM_IDS,
            area_key_item_id_to_area_id=_AREA_KEY_ITEM_ID_TO_AREA_ID,
            hub_connection_item_id_to_door_index=_HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX,
            clock=lambda: time.monotonic(),
            sleep=lambda seconds: asyncio.sleep(seconds),
        )

    async def _deliver_items(
        self,
        ctx: KirbyAmBizHawkClientContext,
        allow_new_writes: bool = True,
        *,
        allow_starting_abilities: bool = False,
        burst: bool | None = None,
    ) -> None:
        """
        Deliver items via mailbox protocol.

        When ``burst`` is enabled (explicitly or during an active ``game_watcher``
        gameplay tick) and ``allow_new_writes=True``, drains ready items in a
        bounded in-tick burst while rechecking gameplay state, DeathLink, and
        deferral boundaries on every step.
        """
        await deliver_items(
            self,
            ctx,
            allow_new_writes=allow_new_writes,
            allow_starting_abilities=allow_starting_abilities,
            burst=burst,
            config=self._delivery_config(),
        )

    async def _deliver_items_step(
        self,
        ctx: KirbyAmBizHawkClientContext,
        allow_new_writes: bool = True,
        *,
        allow_starting_abilities: bool = False,
        offer_after_ack: bool = True,
    ) -> tuple[bool, int | None, bool]:
        """Execute one poll/offer step of the mailbox delivery protocol."""
        return await deliver_items_step(
            self,
            ctx,
            allow_new_writes=allow_new_writes,
            allow_starting_abilities=allow_starting_abilities,
            offer_after_ack=offer_after_ack,
            config=self._delivery_config(),
        )

    # --------------------------
    # Goal completion condition
    # --------------------------

    async def _native_goal_signal_active(
        self,
        ctx: KirbyAmBizHawkClientContext,
        slot_goal: int,
        ai_state_override: int | None = None,
    ) -> bool:
        """Return whether native goal signal is active for the selected goal mode."""
        if ai_state_override is not None:
            ai_state = ai_state_override
        else:
            ai_state_addr = self._native_addr("ai_kirby_state_native")
            if ai_state_addr is None:
                return False

            raw = (await runtime.read(ctx.bizhawk_ctx, [(ai_state_addr, _AI_STATE_ADDR_WIDTH, "System Bus")]))[0]
            ai_state = self._u32_le(raw)

        if slot_goal != Goal.option_dark_mind:
            return False

        # Both values persist in completed saves: 9999 is ordinary victory,
        # while 10000 additionally indicates full completion.
        return ai_state in (_GOAL_STATE_DARK_MIND_CLEAR, _GOAL_STATE_FULL_CLEAR)

    def _any_area_boss_goal_signal_active(self, ctx: KirbyAmBizHawkClientContext) -> bool:
        """Return whether at least one boss-defeat location has already been acknowledged by the server."""
        checked_locations = getattr(ctx, "checked_locations", None)
        if not isinstance(checked_locations, set):
            return False
        return any(location_id in checked_locations for location_id in self._boss_location_ids_all)

    def _area_boss_count_goal_signal_active(self, ctx, required_bosses: int) -> bool:
        """Return whether the server has acknowledged enough distinct area defeats."""
        return _acknowledged_area_boss_count(ctx) >= required_bosses

    def _area_boss_goal_signal_active(self, ctx: KirbyAmBizHawkClientContext, configured_goal_key: str) -> bool:
        """Return whether the selected area-boss target has been acknowledged by the server."""
        configured_goal = data.locations.get(configured_goal_key)
        if (configured_goal is None or configured_goal.category != LocationCategory.BOSS_DEFEAT
                or configured_goal.location_id is None):
            return False

        checked_locations = getattr(ctx, "checked_locations", None)
        if not isinstance(checked_locations, set):
            return False
        return configured_goal.location_id in checked_locations

    async def _maybe_report_full_completion(self, ctx) -> None:
        """Recompute this goal from one authenticated native-save snapshot.

        Do not reuse the generic AI latch: a loaded older save must not inherit it.
        Physical AP acknowledgements and received ownership are separate evidence.
        """
        import base64
        from .completion import (
            FULL_COMPLETION_MARKER_OFFSET, FULL_COMPLETION_VERSION, NATIVE_READS, PHYSICAL_IDS,
            PHYSICAL_SAVE_ADDRESS, PHYSICAL_SAVE_MASK, native_progress, ownership_complete,
            physical_check_save_marker, saved_physical_mask,
        )
        from NetUtils import ClientStatus

        slot_data = getattr(ctx, "slot_data", None)
        version = slot_data.get("full_completion_version") if isinstance(slot_data, dict) else None
        if (type(version) is not int or version != FULL_COMPLETION_VERSION
                or not self._server_session_ready(ctx) or not self._received_item_history_ready(ctx)):
            return
        marker = physical_check_save_marker(slot_data.get("physical_check_save_version"))
        if marker is None:
            return
        auth = self._health_rom_auth
        if not isinstance(auth, bytes) or len(auth) != 16 or base64.b64encode(auth).decode() != ctx.auth:
            return
        session = self._authenticated_session_key(ctx)
        connector, server, socket = ctx.bizhawk_ctx, ctx.server, ctx.server.socket
        checked = getattr(ctx, "checked_locations", None)
        active = self._active_location_id_set(ctx)
        if not isinstance(checked, set) or not active or not PHYSICAL_IDS <= checked or not PHYSICAL_IDS <= active:
            return
        history = tuple(ctx.items_received)
        item_ids = [fields[0] for item in history if (fields := self._extract_delivery_item_fields(item)) is not None]
        if not ownership_complete(
            item_ids,
            combined_area_keys_hub=self._combine_area_keys_and_hub_connections_enabled(ctx),
        ):
            return

        def session_valid():
            return (self._server_session_ready(ctx) and ctx.server is server and ctx.server.socket is socket
                    and ctx.bizhawk_ctx is connector and ctx.slot_data is slot_data
                    and self._authenticated_session_key(ctx) == session
                    and self._received_item_history_ready(ctx)
                    and tuple(ctx.items_received) == history and PHYSICAL_IDS <= ctx.checked_locations)

        auth_addr = self._require_auth_token_offset(ctx)
        cookie_addr = self._transport_addr("mailbox_init_cookie")
        if cookie_addr is None:
            return
        guards = [(auth_addr, auth, "ROM"),
                  (FULL_COMPLETION_MARKER_OFFSET, marker, "ROM"),
                  (cookie_addr, (0x4B41504D).to_bytes(4, "little"), "System Bus")]
        hp_addr = self._native_addr(_KIRBY_HP_ADDR_KEY)
        if hp_addr is None:
            return
        reads = [*NATIVE_READS, (PHYSICAL_SAVE_ADDRESS, 20, "System Bus"), (hp_addr, 1, "System Bus")]
        raw = await runtime.guarded_read(connector, reads, guards)
        if raw is None or len(raw) != len(reads) or not session_valid():
            return
        progress = native_progress(raw[:len(NATIVE_READS)])
        if (progress is None or not progress.complete
                or saved_physical_mask(raw[7], auth) != PHYSICAL_SAVE_MASK
                or len(raw[8]) != 1 or self._s8(raw[8]) <= 0):
            return
        save_id = int.from_bytes(raw[4], "little")
        scope = (session, socket, connector, save_id)
        if self._full_completion_reported_scope == scope:
            return
        player_guards = []
        if not await self._post_clear_player_task_active(ctx, self._s8(raw[8]), evidence_guards=player_guards):
            return
        # Guard every observed byte again before reporting. No stale snapshot can
        # bridge a reset, slot change, concurrent receipt or savestate rewind.
        snapshot_guards = [(address, value, domain) for (address, _size, domain), value in zip(reads, raw)]
        verified = await runtime.guarded_read(connector, [], guards + snapshot_guards + player_guards)
        if verified is None or not session_valid():
            return
        if getattr(ctx, "finished_game", False) is not True:
            await runtime.send_msgs(ctx, [{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
            if not session_valid():
                return
            ctx.finished_game = True
        self._full_completion_reported_scope = scope
        await self._display_client_message(ctx, "Goal complete")

    async def _maybe_report_goal(
        self,
        ctx: KirbyAmBizHawkClientContext,
        ai_state_override: int | None = None,
    ) -> None:
        """Send CLIENT_GOAL for a completed addressless goal event."""
        slot_data = getattr(ctx, "slot_data", None)
        if isinstance(slot_data, dict) and type(slot_data.get("goal")) is int and slot_data["goal"] == Goal.option_full_completion:
            await self._maybe_report_full_completion(ctx)
            return
        self._full_completion_reported_scope = None
        if self._goal_reported:
            return

        if not self._all_location_ids_sorted:
            return

        slot_data = getattr(ctx, "slot_data", None)
        slot_goal = slot_data.get("goal") if isinstance(slot_data, dict) else None
        if type(slot_goal) is not int or slot_goal not in (
            Goal.option_dark_mind,
            Goal.option_defeat_any_area_boss,
            Goal.option_defeat_area_boss,
            Goal.option_defeat_area_boss_count,
            Goal.option_clear_goal_rooms,
        ):
            self._log_client("warning", "KirbyAM: missing or unsupported goal data; goal reporting disabled.")
            return

        required_bosses = None
        if slot_goal == Goal.option_defeat_area_boss_count:
            required_bosses = required_area_boss_count(slot_data)
            if required_bosses is None:
                self._log_client("warning", "KirbyAM: required_area_bosses must be an integer from 1 to 8; "
                                 "goal reporting disabled.")
                return

        required_goal_rooms = None
        if slot_goal == Goal.option_clear_goal_rooms:
            required_goal_rooms = required_goal_room_count(slot_data)
            if required_goal_rooms is None:
                self._log_client("warning", "KirbyAM: required_goal_rooms must be an integer from 1 to 16; "
                                 "goal reporting disabled.")
                return

        configured_goal_key: str | None = None
        if slot_goal == Goal.option_defeat_area_boss:
            configured_goal_key = configured_area_boss_key(slot_data)
            if configured_goal_key is None:
                self._log_client(
                    "warning",
                    "KirbyAM: area-boss target missing or invalid; goal reporting disabled.",
                )
                return
        if not self._goal_target_trace_logged:
            self._log_verbose(
                "info",
                "KirbyAM: goal target trace (goal_option=%s, configured_key=%s)",
                slot_goal,
                configured_goal_key if configured_goal_key is not None else "<none>",
            )
            self._goal_target_trace_logged = True

        dark_mind_followup = area_boss_dark_mind_mode(slot_goal, slot_data.get("require_dark_mind"))
        if not self._native_goal_signal_seen:
            if dark_mind_followup:
                saved = await self._read_authenticated_area_boss_defeats(ctx)
                if saved is None:
                    return
                defeats_mask, save_id = saved
                if not area_boss_goal_satisfied(
                    slot_goal,
                    defeats_mask,
                    configured_boss_key=configured_goal_key,
                    required_area_bosses=required_bosses,
                ):
                    return
                dark_mind_done = await self._native_goal_signal_active(
                    ctx,
                    Goal.option_dark_mind,
                    ai_state_override=ai_state_override,
                )
                if not dark_mind_done:
                    socket_id = id(ctx.server.socket) if getattr(ctx, "server", None) is not None else None
                    scope = (self._authenticated_session_key(ctx), socket_id, id(ctx.bizhawk_ctx), save_id)
                    if self._dark_mind_ready_notified_scope != scope:
                        self._dark_mind_ready_notified_scope = scope
                        self._log_client(
                            "info",
                            "KirbyAM: Area boss goal satisfied! All Mirror Shards granted — "
                            "head to the Dimension Mirror and defeat Dark Mind!",
                        )
                        await self._display_client_message(ctx, "All Mirror Shards granted! Defeat Dark Mind!")
                    return
                self._native_goal_signal_seen = True
            elif slot_goal == Goal.option_defeat_any_area_boss:
                self._native_goal_signal_seen = self._any_area_boss_goal_signal_active(ctx)
            elif slot_goal == Goal.option_defeat_area_boss_count:
                self._native_goal_signal_seen = self._area_boss_count_goal_signal_active(ctx, required_bosses)
            elif slot_goal == Goal.option_defeat_area_boss:
                self._native_goal_signal_seen = (configured_goal_key is not None
                                                 and self._area_boss_goal_signal_active(ctx, configured_goal_key))
            elif slot_goal == Goal.option_clear_goal_rooms:
                self._native_goal_signal_seen = (
                    required_goal_rooms is not None
                    and _acknowledged_goal_game_count(ctx) >= required_goal_rooms
                )
            else:
                self._native_goal_signal_seen = await self._native_goal_signal_active(
                    ctx,
                    slot_goal,
                    ai_state_override=ai_state_override,
                )
            if self._native_goal_signal_seen:
                self._log_verbose(
                    "info",
                    "KirbyAM: native goal signal seen (goal_option=%s)",
                    slot_goal,
                )

        if not self._native_goal_signal_seen:
            return

        from NetUtils import ClientStatus

        if ctx.finished_game is not True:
            self._log_verbose(
                "info", "KirbyAM: goal complete; sending CLIENT_GOAL (goal_option=%s)", slot_goal,
            )
            await runtime.send_msgs(ctx, [{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
            ctx.finished_game = True
            await self._display_client_message(ctx, "Goal complete")
        self._goal_reported = True

    def on_package(self, ctx: "BizHawkClientContext", cmd: str, args: dict) -> None:
        """Handle AP server packets (Connected, ReceivedItems, RoomUpdate) and update client state."""
        if cmd == "Connected":
            self._received_item_history = None
            self._goal_reported = False
            self._native_goal_signal_seen = False
            self._goal_target_trace_logged = False
            self._dark_mind_ready_notified_scope = None
            self._observed_area_boss_defeats = 0
            slot = getattr(ctx, "slot_data", None)
            server_locations = getattr(ctx, "server_locations", None)
            active_ids = server_locations if isinstance(server_locations, set) else None
            rejected = not _current_seed_slot(slot, active_ids=active_ids)
            if rejected and not self._connected_slot_rejected:
                self._log_verbose("debug", "KirbyAM: slot compatibility metadata rejected; ROM writes paused")
                self._log_client("error", _REGENERATE_SEED_MESSAGE)
            self._connected_slot_rejected = rejected

            ctx._kirby_connected_slot = None if rejected else runtime.ConnectedSlot.from_context(ctx)
            if not self._server_session_ready(ctx):
                return
            self._receipt_visuals = ReceiptVisuals()
            self._sync_death_link_event_session(ctx)
            self._sync_interactive_link_session(ctx)
            self._lever_checked_session = self._authenticated_session_key(ctx)
            try:
                # CommonClient processes the standard Connect batch before
                # the event loop runs this callback; omission means empty.
                asyncio.get_running_loop().call_soon(
                    self._confirm_empty_received_item_history, ctx, ctx.server.socket,
                    self._authenticated_session_key(ctx), slot,
                )
            except RuntimeError:
                # Synchronous hosts cannot confirm the end of an async batch.
                pass
        if self._connected_slot_rejected or not self._server_session_ready(ctx):
            return
        if not self._notification_settings_loaded:
            self._load_notification_settings(ctx)
        if cmd == "ReceivedItems" and args.get("index") == 0:
            # CommonClient has reset and populated the authoritative list.
            self._mark_received_item_history_ready(ctx, ctx.server.socket)
        if cmd == "ReceivedItems":
            socket = getattr(getattr(ctx, "server", None), "socket", None)
            index = args.get("index")
            items = args.get("items")
            if (self._received_item_history_ready(ctx) and type(index) is int
                    and isinstance(items, (list, tuple)) and type(ctx.slot) is int):
                # A server with an empty inventory has no journal yet. Its
                # known-empty stream can still deliver the first live item.
                known_empty = self._receipt_visuals.history_end == 0 and self._delivered_item_index == 0
                ready = self._watcher_server_ready and (self._receipt_journal is not None or known_empty)
                cursor = self._delivered_item_index if ready else None
                self._receipt_visuals.packet(socket, self._authenticated_session_key(ctx),
                                             ctx.items_received, index, len(items), cursor, ctx.slot)
        if cmd == "Bounced":
            # Reconnect sends the previous AP tags in Connect, so a live link
            # can arrive between Connected and the next watcher's tag sync.
            if self._death_link_slot_enabled(ctx):
                self._sync_death_link_event_session(ctx)
                self._queue_incoming_death_link(args)
            if self._effective_damage_link_enabled(ctx) or self._effective_knockback_link_enabled(ctx):
                self._sync_interactive_link_session(ctx)
            if self._effective_damage_link_enabled(ctx):
                self._queue_incoming_damage_link(ctx, args)
            if self._effective_knockback_link_enabled(ctx):
                self._queue_incoming_knockback_link(ctx, args)
        if cmd == "Retrieved":
            self._handle_energy_link_retrieved(ctx, args)
        if cmd == "SetReply":
            self._handle_energy_link_set_reply(ctx, args)
        if cmd == "PrintJSON":
            self._maybe_emit_send_notification(ctx, args)
        if cmd == "Retrieved" and isinstance(args.get("keys"), dict):
            for key, value in args["keys"].items():
                if isinstance(key, str):
                    self._sync_discovered_transitions_from_server(key, value)
        if cmd == "SetReply" and isinstance(args.get("key"), str):
            self._sync_discovered_transitions_from_server(args["key"], args.get("value"))
