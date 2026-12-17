# mypy: ignore-errors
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
from collections import deque
from struct import unpack_from
from typing import TYPE_CHECKING, Any, Callable, Optional

from websockets.exceptions import ConnectionClosed

import Utils
import worlds._bizhawk as bizhawk
from worlds._bizhawk.client import BizHawkClient

from . import runtime_session as runtime
from .area_keys import AREA_KEY_AREA_ID_BY_LABEL, AREA_NAME_BY_ID
from .random_teleport import (
    RANDOM_TELEPORT_CONNECTION_BITS, RANDOM_TELEPORT_EPOCH_ADDR, RANDOM_TELEPORT_ITEM_ID, RANDOM_TELEPORT_NONCE_ADDR,
    RANDOM_TELEPORT_ROM_MARKER, RANDOM_TELEPORT_ROM_MARKER_OFFSET, teleport_nonce,
)
from .receipts import (
    CANDY_ITEM_ID, NARCOLEPSY_ITEM_ID, NARCOLEPSY_ROM_MARKER, NARCOLEPSY_ROM_MARKER_OFFSET,
    ReceiptJournal, TRANSIENT_ITEM_IDS, candy_delivery_ready, receipt_key, scope_key,
)
from .receipt_sounds import ReceiptSounds
from .receipt_visuals import ReceiptVisuals
from .rom_profile import (
    DEFAULT_ROM_PROFILE,
    RomProfile,
    game_code_requires_software_version_check,
    load_rom_profile_by_game_code,
    supported_rom_md5s,
)
from .colors import (
    COLOR_CATALOG_VERSION, COLOR_EXTENSION_MARKER, choose_different_kirby_color, kirby_color_name_by_id,
)
from .phone_protocol import (
    PHONE_CONFIG_BUS_ADDRESS, sync_phone_ownership, validate_phone_pairing,
)
from .copy_room_protocol import (
    COPY_ROOM_CONTEXT_ADDRESS, COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET, PROGRESS_RESTORE_ADDRESS,
    copy_room_slot_version, decode_copy_room_snapshot, sync_copy_room_ownership,
)
from .goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET, goal_slot_version, poll_goal_games
from .starting_mirror import STARTING_MIRROR_ITEM_ID, STARTING_MIRROR_MASK_BIT
from .hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET, hub_slot_version
from .data import BASE_OFFSET, LocationCategory, data, format_room_region_label, load_json_data, normalize_gba_rom_address
from .enemy_ability_data import ABILITY_SOURCES
from .enemy_ability_data import ABILITY_NAME_TO_ID
from .enemy_ability_data import ability_source_addr_to_key
from .enemy_ability_data import resolve_slot_gateable_abilities, runtime_ability_mask, validate_slot_ability_gates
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
from .items import ABILITY_UNLOCK_NAME_BY_ITEM_ID
from .options import Goal, RANDOM_AREA_BOSS_SLOT_KEY
from .area_boss_goal import (
    AREA_BOSS_GOAL_CONFIG_ROM_OFFSET,
    area_boss_dark_mind_mode,
    area_boss_goal_satisfied,
    encode_area_boss_goal_config,
    is_area_boss_goal,
)
from .goal_reporting_data import (
    AREA_BOSS_NAMES,
    BOSS_DEFEAT_LOCATION_IDS,
    GOAL_GAME_LOCATION_IDS,
    configured_area_boss_key,
    required_area_boss_count,
    required_goal_room_count,
    LEGACY_HIDDEN_BOSS_GOAL_OPTION as _LEGACY_GOAL_DEFEAT_RANDOM_HIDDEN_AREA_BOSS,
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
_DISCOVERED_TRANSITIONS_KEY_PREFIX = "kirbyam_discovered_transitions_"
_NATIVE_ROOM_LABEL_CACHE: dict[int, str] | None = None


def _native_room_labels() -> dict[int, str]:
    """Lazily build native room ID -> human-readable room name map."""
    global _NATIVE_ROOM_LABEL_CACHE
    if _NATIVE_ROOM_LABEL_CACHE is None:
        from .data import format_region_label
        from .room_randomizer import load_transition_portals

        labels: dict[int, str] = {
            801: "Rainbow Route - Central Circle",
            803: "Tutorial Room 1",
            804: "Tutorial Room 2",
            805: "Tutorial Room 3",
            909: "Dimension Mirror",
            970: "Copy Ability Room",
        }
        for portal in load_transition_portals():
            parts = portal.human_label.split(" -> ", 1)
            src_reg = portal.source_regions[0].split("__LOGIC__", 1)[0] if portal.source_regions else ""
            src_label = (
                format_region_label(src_reg)
                if src_reg.startswith("REGION_")
                else parts[0].strip()
            )
            dst_reg = portal.vanilla_dest_region.split("__LOGIC__", 1)[0]
            dst_label = (
                format_region_label(dst_reg)
                if dst_reg.startswith("REGION_")
                else (parts[1].split(" @[", 1)[0].strip() if len(parts) == 2 else "")
            )
            if src_label and portal.source_native_room not in labels:
                labels[portal.source_native_room] = src_label
            if dst_label and portal.vanilla_dest_native_room not in labels:
                labels[portal.vanilla_dest_native_room] = dst_label
        _NATIVE_ROOM_LABEL_CACHE = labels
    return _NATIVE_ROOM_LABEL_CACHE


def _format_native_room_name(native_room_id: int) -> str:
    label = _native_room_labels().get(native_room_id)
    if label:
        return f"{label} ({native_room_id})"
    return f"Room {native_room_id}"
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
    "TRAP_HUB_TELEPORT", "INVINCIBILITY_CANDY", "BATTERY", "HUB_CONNECTION_STARTING_MIRROR",
))
_NON_REDELIVERABLE_ITEM_IDS = TRANSIENT_ITEM_IDS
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
    "required_goal_rooms",
    "shards",
    "start_with_all_maps",
    "retain_ability_on_hit",
    "starting_kirby_color",
    "starting_kirby_color_randomize_on_room_transition",
    "no_extra_lives",
    "ability_gating",
    "enable_traps",
    "trap_fill_percentage",
    "enemy_health_multiplier",
    "minimum_health",
    "maximum_health",
    "death_link",
    "ability_randomization_mode",
    "ability_randomization_boss_spawns",
    "ability_randomization_minibosses",
    "ability_randomization_passive_enemies",
    "ability_randomization_no_ability_weight",
    "ability_randomization_statues",
    "room_sanity",
    "experimental_room_transition_randomization",
    "experimental_room_transition_hub_mirrors",
    "experimental_room_transition_bosses",
    "experimental_room_transition_warp_stars",
    "experimental_room_transition_cannons",
)


_REGENERATE_SEED_MESSAGE = "KirbyAM: This seed is not compatible with this client. Regenerate the seed and ROM patch; game writes are paused."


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


def _acknowledged_area_boss_count(ctx: KirbyAmBizHawkClientContext) -> int:
    """Count distinct canonical area defeats acknowledged for this slot, not items or raw bits."""
    checked_locations = getattr(ctx, "checked_locations", None)
    if not isinstance(checked_locations, set):
        return 0
    return len(BOSS_DEFEAT_LOCATION_IDS & checked_locations)


def _acknowledged_goal_game_count(ctx: KirbyAmBizHawkClientContext) -> int:
    """Count distinct Goal Game clears acknowledged for this slot."""
    checked_locations = getattr(ctx, "checked_locations", None)
    if not isinstance(checked_locations, set):
        return 0
    return len(GOAL_GAME_LOCATION_IDS & checked_locations)


def _build_kirbyam_command_processor(base_command_processor: type) -> type:
    _base_cls = base_command_processor
    _base_toggle_text = getattr(
        base_command_processor, "_kirbyam_original__cmd_toggle_text",
        getattr(base_command_processor, "_cmd_toggle_text", None),
    )

    _base_missing = getattr(
        base_command_processor, "_kirbyam_original__cmd_missing",
        getattr(base_command_processor, "_cmd_missing", None),
    )

    def _cmd_missing(self, *filter_words: str) -> bool:
        """List missing checks, optionally filtered by a location name."""
        if getattr(self.ctx, "game", None) == KirbyAmClient.game and filter_words:
            return _base_missing(self, " ".join(filter_words))
        return _base_missing(self, *filter_words)

    def _cmd_toggle_text(self, category: str | None = None, toggle: str | None = None):
        """Sets types of incoming messages to forward to the emulator."""
        from worlds._bizhawk.context import TextCategory, logger

        # The shared command removes individual categories with set.remove().
        # An explicit disable is already satisfied when this category is absent.
        if (getattr(self.ctx, "game", None) == KirbyAmClient.game
                and category is not None and toggle is not None
                and toggle.lower() in ("off", "false")
                and category.lower() in {value.value for value in TextCategory if value != TextCategory.ALL}
                and category.lower() not in self.ctx.text_passthrough_categories):
            logger.info(f"Currently Showing Categories: {', '.join(self.ctx.text_passthrough_categories)}")
            return
        return _base_toggle_text(self, category, toggle)

    def _cmd_goal(self, *arguments: str) -> bool:
        """Show your victory condition. Use /goal reveal to spoil a hidden target."""
        if getattr(self.ctx, "game", None) != KirbyAmClient.game:
            self.output("Goal unavailable: no KirbyAM slot is active.")
            return False

        slot_data = getattr(self.ctx, "slot_data", None)
        if not isinstance(slot_data, dict) or "goal" not in slot_data:
            self.output("Goal unavailable: waiting for KirbyAM slot data from the server.")
            return False

        goal = slot_data["goal"]
        # Slot data uses JSON integers. Do not turn malformed values into a different goal.
        if type(goal) is not int:
            self.output("Goal unavailable: unsupported or malformed KirbyAM goal data.")
            return False
        if goal == _LEGACY_GOAL_DEFEAT_RANDOM_HIDDEN_AREA_BOSS:
            self.output(_REGENERATE_SEED_MESSAGE)
            return False
        hidden_boss = (goal == Goal.option_defeat_area_boss
                       and slot_data.get(RANDOM_AREA_BOSS_SLOT_KEY) is True)
        dark_mind_followup = area_boss_dark_mind_mode(goal, slot_data.get("require_dark_mind"))
        if arguments:
            if arguments != ("reveal",) or not hidden_boss:
                self.output("Usage: /goal (use /goal reveal only for a hidden target).")
                return False
            if not KirbyAmClient._server_session_ready(self.ctx):
                self.output("Spoiler unavailable: waiting for the current KirbyAM slot to connect.")
                return False
            key = configured_area_boss_key(slot_data)
            boss = AREA_BOSS_NAMES[key] if key is not None else None
            if boss is None:
                self.output("Boss target unavailable: missing or unsupported in slot data.")
                return False
            suffix = ", then defeat Dark Mind." if dark_mind_followup else "."
            self.output(f"Goal: Defeat {boss}{suffix}")
            return True
        if hidden_boss:
            suffix = ", then defeat Dark Mind" if dark_mind_followup else ""
            self.output(
                f"Goal: Defeat the randomly selected hidden area boss{suffix}. "
                "Use /goal reveal to see which boss (spoiler)."
            )
            return True
        if goal == Goal.option_dark_mind:
            description = "Defeat Dark Mind."
        elif goal == Goal.option_full_completion:
            from .completion import PHYSICAL_CHECK_NAMES, PHYSICAL_IDS
            checked = KirbyAmClient._synced_server_checks(self.ctx)
            if checked is not None and PHYSICAL_IDS <= self.ctx.server_locations:
                missing = sorted((PHYSICAL_CHECK_NAMES[location] for location in PHYSICAL_IDS - checked),
                                 key=str.casefold)
                message = f"{len(PHYSICAL_IDS) - len(missing)}/{len(PHYSICAL_IDS)} checks done."
                if len(missing) > 10:
                    message += f" Have you checked {missing[0]}?"
                elif missing:
                    message += " Here's what's left: " + ", ".join(missing)
                self.output(message)
                return True
            # Older clients/seeds or a still-syncing server can still explain the goal.
            description = ("100% Game Completion: explore all 272 native rooms, open every chest, "
                           "activate all levers and Big Switches, obtain all shards and native unlocks, "
                           "and finish Dark Mind. Vitality ownership and Goal Games are not required.")
        elif goal == Goal.option_defeat_any_area_boss:
            description = ("Defeat any one area boss, then defeat Dark Mind."
                           if dark_mind_followup else "Defeat any one area boss.")
        elif goal == Goal.option_defeat_area_boss:
            # This resolved key is also used by goal reporting, including random choices.
            key = configured_area_boss_key(slot_data)
            boss = AREA_BOSS_NAMES[key] if key is not None else None
            if boss is None:
                self.output("Goal: Defeat the configured area boss; target missing or unsupported in slot data.")
                return False
            description = f"Defeat {boss}, then defeat Dark Mind." if dark_mind_followup else f"Defeat {boss}."
        elif goal == Goal.option_defeat_area_boss_count:
            count = required_area_boss_count(slot_data)
            if count is None:
                self.output("Goal unavailable: required_area_bosses must be an integer from 1 to 8 in slot data.")
                return False
            noun = "boss" if count == 1 else "bosses"
            if dark_mind_followup:
                handler = getattr(self.ctx, "client_handler", None)
                defeated = bin(getattr(handler, "_observed_area_boss_defeats", 0)).count("1")
                description = (
                    f"Defeat any {count} distinct area {noun}, then defeat Dark Mind. "
                    f"Bosses defeated: {defeated}/{count}."
                )
            else:
                defeated = _acknowledged_area_boss_count(self.ctx)
                description = f"Defeat any {count} distinct area {noun}. Bosses defeated: {defeated}/{count}."
        elif goal == Goal.option_clear_goal_rooms:
            count = required_goal_room_count(slot_data)
            if count is None:
                self.output("Goal unavailable: required_goal_rooms must be an integer from 1 to 16 in slot data.")
                return False
            noun = "room" if count == 1 else "rooms"
            cleared = _acknowledged_goal_game_count(self.ctx)
            description = f"Clear any {count} distinct goal {noun}. Goal rooms cleared: {cleared}/{count}."
        else:
            self.output("Goal unavailable: unsupported or malformed KirbyAM goal data.")
            return False
        self.output(f"Goal: {description}")
        return True

    def _cmd_locations(self) -> bool:
        """List active location names for the current KirbyAM seed when available."""
        if getattr(self.ctx, "game", None) != KirbyAmClient.game:
            return _base_cls._cmd_locations(self)

        slot_data = getattr(self.ctx, "slot_data", None)
        slot_locations = slot_data.get("locations") if isinstance(slot_data, dict) else None
        if not isinstance(slot_locations, dict):
            return _base_cls._cmd_locations(self)

        server_locations = getattr(self.ctx, "server_locations", None)
        if not isinstance(server_locations, set):
            missing_locations = getattr(self.ctx, "missing_locations", None)
            checked_locations = getattr(self.ctx, "checked_locations", None)
            if isinstance(missing_locations, set) and isinstance(checked_locations, set):
                server_locations = missing_locations | checked_locations
            else:
                server_locations = None

        if not server_locations:
            return _base_cls._cmd_locations(self)

        location_names_lookup = getattr(self.ctx, "location_names", None)
        try:
            location_names = location_names_lookup[self.ctx.game] if location_names_lookup is not None else {}
        except (KeyError, TypeError):
            location_names = {}
        active_location_labels: dict[int, str] = {}
        for location_meta in slot_locations.values():
            if not isinstance(location_meta, dict):
                continue
            location_id = location_meta.get("location_id")
            label = location_meta.get("label")
            if isinstance(location_id, int) and location_id in server_locations and isinstance(label, str):
                active_location_labels[location_id] = label

        if not active_location_labels:
            for location_id in server_locations:
                if location_id < 0:
                    continue
                label = location_names.get(location_id)
                if isinstance(label, str):
                    active_location_labels[location_id] = label

        if not active_location_labels:
            return _base_cls._cmd_locations(self)

        self.output(f"Active Locations for {self.ctx.game}")
        for location_id in sorted(active_location_labels):
            self.output(active_location_labels[location_id])
        return True

    def _cmd_abilities(self) -> bool:
        """List abilities currently unlocked for the KirbyAM slot."""
        if getattr(self.ctx, "game", None) != KirbyAmClient.game:
            return False

        slot_data = getattr(self.ctx, "slot_data", None)
        try:
            validate_slot_ability_gates(slot_data if isinstance(slot_data, dict) else {})
        except ValueError:
            self.output("Unlocked abilities unavailable: waiting for valid KirbyAM slot data from the server.")
            return True
        ability_gating_enabled = slot_data["ability_gating"]
        gateable_abilities = resolve_slot_gateable_abilities(slot_data["ability_gateable_abilities"])

        # Wait is an internal native state, not a player-facing copy ability.
        all_abilities = set(ABILITY_NAME_TO_ID) - {"Wait"}
        unlocked_abilities = all_abilities.copy()
        if ability_gating_enabled:
            unlocked_abilities.difference_update(gateable_abilities)

        for item in getattr(self.ctx, "items_received", ()):
            item_id = KirbyAmClient._coerce_u32(getattr(item, "item", None))
            if item_id is None:
                continue
            ability_name = ABILITY_UNLOCK_NAME_BY_ITEM_ID.get(item_id)
            if ability_name is not None and ability_name in all_abilities:
                unlocked_abilities.add(ability_name)

        self.output(f"Unlocked Abilities for {KirbyAmClient.game}")
        if unlocked_abilities:
            for ability_name in sorted(unlocked_abilities):
                self.output(ability_name)
        else:
            self.output("None")
        return True

    def _cmd_receipt(self, decision: str = "") -> bool:
        """Resolve an interrupted consumable: /receipt received or /receipt retry."""
        client = getattr(self.ctx, "client_handler", None)
        if not isinstance(client, KirbyAmClient) or not client._receipt_blocked:
            self.output("No interrupted KirbyAM receipt awaits resolution.")
            return False
        if decision not in ("received", "retry"):
            self.output("Restart the ROM from its native save first. Use /receipt received if the effect "
                        "already happened, or /receipt retry to apply it (which can duplicate an uncertain effect).")
            return False
        client._receipt_resolution = (*client._receipt_blocked, decision)
        self.output("Receipt decision queued; delivery resumes only with an empty mailbox.")
        return True

    def _cmd_entrances(self, *filter_words: str) -> bool:
        """List discovered randomized room transitions, optionally filtered by name."""
        if getattr(self.ctx, "game", None) != KirbyAmClient.game:
            return False

        slot_data = getattr(self.ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            self.output("Entrances unavailable: waiting for KirbyAM slot data from the server.")
            return True
        if not slot_data.get("experimental_room_transition_randomization", 0):
            self.output("Room Transition Randomization is not enabled for this slot.")
            return True

        pairs: set[tuple[int, int]] = set()
        client = getattr(self.ctx, "client_handler", None)
        if isinstance(client, KirbyAmClient):
            pairs.update(getattr(client, "_discovered_transitions", ()))
            discovered_key = client._get_discovered_transitions_key(self.ctx)
        else:
            team = getattr(self.ctx, "team", None)
            slot = getattr(self.ctx, "slot", None)
            discovered_key = (
                f"{_DISCOVERED_TRANSITIONS_KEY_PREFIX}{team}_{slot}"
                if team is not None and slot is not None
                else ""
            )
        stored_data = getattr(self.ctx, "stored_data", None)
        if discovered_key and isinstance(stored_data, dict):
            raw_list = stored_data.get(discovered_key)
            if isinstance(raw_list, list):
                for entry in raw_list:
                    if isinstance(entry, (list, tuple)) and len(entry) == 2:
                        pairs.add((int(entry[0]), int(entry[1])))

        needle = " ".join(filter_words).strip().lower()
        lines = sorted(
            f"{_format_native_room_name(src)} -> {_format_native_room_name(dst)}"
            for src, dst in pairs
        )
        if needle:
            lines = [line for line in lines if needle in line.lower()]

        self.output(f"Discovered Room Transitions ({len(lines)})")
        if not lines:
            self.output("None discovered yet." if not needle else f"No discovered transitions match '{needle}'.")
            return True
        for line in lines:
            self.output(line)
        return True

    return type(
        "KirbyAmCommandProcessor",
        (base_command_processor,),
        {
            "_cmd_locations": _cmd_locations,
            "_cmd_goal": _cmd_goal,
            "_cmd_abilities": _cmd_abilities,
            "_cmd_receipt": _cmd_receipt,
            "_cmd_entrances": _cmd_entrances,
            "_cmd_toggle_text": _cmd_toggle_text,
            "_cmd_missing": _cmd_missing,
            "_kirbyam_original__cmd_missing": _base_missing,
            "_is_kirbyam_wrapper": True,
        },
    )


def _patch_kirbyam_command_processor(base_command_processor: type) -> type:
    if getattr(base_command_processor, "_kirbyam_runtime_patched", False):
        return base_command_processor

    wrapped_command_processor = _build_kirbyam_command_processor(base_command_processor)
    for attr_name, attr_value in wrapped_command_processor.__dict__.items():
        if attr_name in {"__dict__", "__doc__", "__module__", "__weakref__"}:
            continue
        if attr_name == "_is_kirbyam_wrapper":
            continue
        if hasattr(base_command_processor, attr_name):
            original_attr_name = f"_kirbyam_original_{attr_name}"
            if not hasattr(base_command_processor, original_attr_name):
                setattr(base_command_processor, original_attr_name, getattr(base_command_processor, attr_name))
        setattr(base_command_processor, attr_name, attr_value)

    setattr(base_command_processor, "_kirbyam_runtime_patched", True)
    return base_command_processor


def _is_exact_minor_chest_location(loc) -> bool:
    return getattr(loc, "source_rom_offset", None) is not None


class KirbyAmClient(BizHawkClient):
    game = "Kirby & The Amazing Mirror"
    system = "GBA"
    patch_suffix = ".apkirbyam"

    def _reset_item_delivery_state(self) -> None:
        # Item delivery state
        self._delivered_item_index: int = 0
        self._delivery_counter_offset: int = 0
        self._last_rom_received_count: int | None = None
        self._delivery_pending: bool = False  # True after writing mailbox until ROM clears flag
        self._delivery_pending_frame: int | None = None
        self._delivery_pending_time: float | None = None  # Monotonic time recorded when mailbox write issued
        self._delivery_pending_item_index: int | None = None
        self._receipt_offer_count: int | None = None
        self._progress_receipt_fence: list[tuple[int, bytes, str]] = []
        self._delivery_timeout_streak: int = 0
        self._delivery_retry_not_before: float = 0.0
        self._delivery_payload_stall_warned: bool = False
        self._max_delivered_item_index_seen: int = 0
        self._last_hook_heartbeat: int | None = None
        self._hook_heartbeat_stale_ticks: int = 0
        self._delivery_counter_ahead_fallback_active: bool = False
        self._delivery_counter_ahead_resume_logged: bool = False
        self._cursor_ready_poll: runtime.RuntimePoll | None = None
        self._delivery_burst_active: bool = False
        self._cached_delivered_map_bits: int = 0
        self._cached_map_bits_index: int = 0
        self._cached_map_bits_items_len: int = 0
        self._cached_delivered_shard_bits: int = 0
        self._cached_shard_bits_index: int = 0
        self._cached_shard_bits_items_len: int = 0
        self._cached_delivered_area_key_bits: int = 0
        self._cached_area_key_bits_index: int = 0
        self._cached_area_key_bits_items_len: int = 0

    def initialize_client(self) -> None:
        self._full_completion_reported_scope = None
        self._observed_area_boss_defeats: int = 0
        self._dark_mind_ready_notified_scope: tuple[object, ...] | None = None
        self._curated_color_rom_confirmed: bool | None = None
        old_journal = getattr(self, "_receipt_journal", None)
        if old_journal is not None:
            old_journal.close()
        self._receipt_journal = None
        self._receipt_scope = None
        self._receipt_sounds = ReceiptSounds()
        self._receipt_visuals = ReceiptVisuals()
        self._receipt_active = None
        self._receipt_blocked = None
        self._receipt_resolution = None
        self._receipt_error = None

        self._reset_item_delivery_state()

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

        # Major chest bitfield -> location IDs (MAJOR_CHEST category; polled from major_chest_flags)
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
        self._unsupported_start_cursor_warned = False
        self._rom_profile: RomProfile = DEFAULT_ROM_PROFILE
        self._health_rom_auth = None
        self._last_health_protocol_error = None
        self._connected_slot_rejected = False
        self._last_minor_chest_event_counter: int | None = None
        self._pending_minor_chest_locations: set[int] = set()
        self._minor_chest_session_key: tuple[object, ...] | None = None
        self._logged_unknown_minor_chest_source_ptrs: set[int] = set()

        # Vitality chest bitfield -> location IDs (VITALITY_CHEST category; dedicated transport register)
        self._vitality_chest_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.VITALITY_CHEST)

        # Sound Player chest bitfield -> location IDs (SOUND_PLAYER_CHEST category).
        self._sound_player_chest_location_ids_by_bit = self._build_location_ids_by_bit(LocationCategory.SOUND_PLAYER_CHEST)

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
        self._core_landmark_location_ids_by_bit = self._build_location_ids_by_bit(
            LocationCategory.ROOM_SANITY,
            lambda location: "CoreLandmark" in getattr(location, "tags", ()),
        )

        # Area-first-visit location map keyed by area id (1..9).
        self._area_visit_location_ids_by_area_id = self._build_location_ids_by_bit(LocationCategory.AREA_VISIT)
        self._area_visit_area_ids_sorted: list[int] = sorted(self._area_visit_location_ids_by_area_id.keys())

        # One-time RAM state load
        self._ram_state_loaded: bool = False

        # Goal reporting
        self._goal_reported: bool = False
        self._native_goal_signal_seen: bool = False
        self._goal_target_trace_logged: bool = False

        # Boss candidate probing state
        self._last_boss_probe_snapshot: bytes | None = None
        self._boss_probe_stream_marker: object = None
        # Runtime gameplay-state gate tracking
        self._last_runtime_gate_reason: str | None = None
        self._watcher_server_ready: bool = False
        self._last_runtime_poll: runtime.RuntimePoll | None = None
        self._watcher_requires_bizhawk_resync: bool = False
        self._last_watcher_transport_error: str | None = None
        # A live slot_data object and old items_received list can survive a
        # reconnect. Wait until the Connected packet batch has drained: a
        # non-empty inventory is replayed in that batch, while an omitted
        # ReceivedItems packet means the server's inventory is empty.
        self._received_item_history: tuple[object, tuple[object, ...]] | None = None
        self._hub_connection_unknown_mask_socket: object | None = None

        # Poll diagnostics de-duplication (avoid per-tick log spam)
        self._last_shard_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_boss_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_major_chest_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_vitality_chest_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_sound_player_chest_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_hub_switch_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_lever_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._lever_checked_session = None
        self._hub_switch_baseline_mask: int | None = None
        self._hub_switch_session_initialized: bool = False
        self._hub_switch_stream_marker: object = None
        self._last_room_sanity_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._last_area_visit_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
        self._transition_notice_last_at: dict[tuple[int, int], float] = {}

        # Room entry logging (always file-only via NoStream=True).
        self._last_native_room_id: int | None = None
        self._last_sent_room_update_native_room_id: int | None = None
        self._room_transition_color_last_native_room_id: int | None = None
        self._room_transition_color_rng = random.Random()
        self._current_room_key: str = ""
        self._discovered_transitions_key: str = ""
        self._discovered_transitions: set[tuple[int, int]] = set()
        self._discovered_transitions_synced_key: str = ""
        self._discovered_transitions_pending: set[tuple[int, int]] = set()
        self._recent_portal_transition_events: dict[tuple[int, int], float] = {}
        self._last_room_region_key: str = ""
        room_label_lookup, room_region_key_lookup, room_area_lookup, boss_room_lookup = self._build_room_metadata_maps()
        self._room_label_by_doors_idx: dict[int, str] = room_label_lookup
        self._room_region_key_by_doors_idx: dict[int, str] = room_region_key_lookup
        self._room_area_id_by_doors_idx: dict[int, int] = room_area_lookup
        self._boss_location_ids_by_room_region: dict[str, list[int]] = boss_room_lookup
        self._cached_room_visit_flags_view: memoryview | None = None

        # Notification pipeline state (Issue #83)
        self._notification_settings_loaded: bool = False
        self._receive_notifications_enabled: bool = True
        self._send_notifications_enabled: bool = True
        self._notified_receive_indices: set[int] = set()
        # Session ACK tracking for items that should never replay after reload.
        self._acknowledged_non_redeliverable_indices: set[int] = set()
        self._notified_send_keys: set[tuple[int, int, int, int]] = set()
        self._send_notify_window_start: float = 0.0
        self._send_notify_window_count: int = 0
        self._send_notify_window_suppressed: int = 0

        # DeathLink runtime tag synchronization state
        self._death_link_enabled: bool | None = None
        self._incoming_death_link_pending: bool = False
        self._received_death_links: deque[tuple[float, str]] = deque(maxlen=64)
        self._sent_death_links: deque[tuple[float, str]] = deque(maxlen=64)
        self._death_link_event_session: tuple[object, ...] | None = None
        self._last_local_alive_state: bool | None = None
        self._suppress_next_local_death_send: bool = False
        self._death_link_flavor_templates: list[str] = self._load_death_link_flavor_templates()

        # Research-first unsafe-delivery candidate probing state (Issue #223)
        self._unsafe_delivery_probe_stream_marker: object = None
        self._last_unsafe_delivery_counter_values: dict[str, int] = {}

        # Debug diagnostics (Issue #477 and Issue #510)
        self._debug_logging_enabled: bool = False
        self._last_logged_ai_state: int | None = None
        self._last_logged_demo_flags: int | None = None
        self._boss_shard_debug_window_active: bool = False
        self._last_ability_runtime_config_signature: tuple[int, int, int, int, int, bool, int, int] | None = None
        self._ability_runtime_config_revalidate_counter: int = 0
        self._last_ability_reroll_event_counter: int | None = None
        # Transition-attempt telemetry is replayed from the ROM ring after a
        # transient disconnect, so this counter intentionally survives reconnect.
        self._last_transition_event_counter: int | None = None
        self._delivery_timeout_total: int = 0
        self._delivery_timeout_last_reason: str = ""
        self._starting_kirby_color_synced_id: int | None = None
        self._starting_kirby_color_logged_signature: tuple[int, str] | None = None
        self._starting_kirby_color_revalidate_counter: int = 0
        self._last_challenge_runtime_config_signature: tuple[int, int] | None = None
        self._challenge_runtime_config_revalidate_counter: int = 0
        self._logged_slot_metadata_signature: str | None = None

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
        self._curated_color_rom_confirmed = None
        self._last_runtime_gate_reason = None
        self._last_native_room_id = None
        self._last_sent_room_update_native_room_id = None
        self._room_transition_color_last_native_room_id = None
        self._current_room_key = ""
        self._discovered_transitions_key = ""
        if hasattr(self, "_discovered_transitions"):
            self._discovered_transitions.clear()
        self._discovered_transitions_synced_key = ""
        if hasattr(self, "_discovered_transitions_pending"):
            self._discovered_transitions_pending.clear()
        if hasattr(self, "_recent_portal_transition_events"):
            self._recent_portal_transition_events.clear()
        self._valid_transition_pairs: set[tuple[int, int]] | None = None
        self._valid_transition_pairs_slot_id: int | None = None
        self._last_minor_chest_event_counter = None
        self._logged_unknown_minor_chest_source_ptrs.clear()
        self._last_shard_poll_log = None
        self._last_boss_poll_log = None
        self._last_major_chest_poll_log = None
        self._last_vitality_chest_poll_log = None
        self._last_sound_player_chest_poll_log = None
        self._last_hub_switch_poll_log = None
        self._last_lever_poll_log = None
        self._last_room_sanity_poll_log = None
        self._last_area_visit_poll_log = None
        self._last_boss_probe_snapshot = None
        self._boss_probe_stream_marker = None
        self._last_room_region_key = ""

        self._unsafe_delivery_probe_stream_marker = None
        self._last_unsafe_delivery_counter_values = {}
        # Incoming events belong to the authenticated slot, not an emulator
        # transport baseline. Clearing one here would also lose its replay.
        self._last_local_alive_state = None
        self._suppress_next_local_death_send = False
        self._delivery_counter_ahead_fallback_active = False
        self._delivery_counter_ahead_resume_logged = False
        self._last_logged_ai_state = None
        self._last_logged_demo_flags = None
        self._boss_shard_debug_window_active = False
        self._last_ability_runtime_config_signature = None
        self._ability_runtime_config_revalidate_counter = 0
        self._last_ability_reroll_event_counter = None
        self._starting_kirby_color_synced_id = None
        self._starting_kirby_color_logged_signature = None
        self._starting_kirby_color_revalidate_counter = 0
        self._last_challenge_runtime_config_signature = None
        self._challenge_runtime_config_revalidate_counter = 0
        self._goal_target_trace_logged = False
        self._observed_area_boss_defeats = 0
        self._delivery_timeout_total = 0
        self._delivery_timeout_last_reason = ""
        self._cached_delivered_map_bits = 0
        self._cached_map_bits_index = 0
        self._cached_map_bits_items_len = 0
        self._cached_delivered_shard_bits = 0
        self._cached_shard_bits_index = 0
        self._cached_shard_bits_items_len = 0
        self._cached_delivered_area_key_bits = 0
        self._cached_area_key_bits_index = 0
        self._cached_area_key_bits_items_len = 0
        self._cached_room_visit_flags_view = None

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

    def _get_starting_kirby_color_config(self, ctx: "BizHawkClientContext") -> tuple[int, str] | None:
        slot_data = getattr(ctx, "slot_data", None)
        if not isinstance(slot_data, dict):
            return None

        color_value = self._coerce_u32(slot_data.get("starting_kirby_color"))
        if color_value not in kirby_color_name_by_id():
            return None

        color_name_raw = slot_data.get("starting_kirby_color_name", "")
        color_name = color_name_raw.strip() if isinstance(color_name_raw, str) else ""
        if not color_name:
            color_name = f"Color {color_value}"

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

        self._log_verbose(
            "info",
            "KirbyAM: configured starting Kirby color is %s (%s)",
            color_name,
            color_id,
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
        return self._curated_color_rom_confirmed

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

        room_transition_random = self._room_transition_random_color_enabled(ctx)
        color_is_synced = (
            self._starting_kirby_color_synced_id is not None
            if room_transition_random
            else self._starting_kirby_color_synced_id == color_id
        )
        if color_is_synced:
            self._starting_kirby_color_revalidate_counter += 1
            if self._starting_kirby_color_revalidate_counter < _STARTING_KIRBY_COLOR_REVALIDATE_TICKS:
                return
        self._starting_kirby_color_revalidate_counter = 0

        # Read back the current mailbox value so soft resets are handled correctly.
        # In per-room random mode, any supported live color is authoritative until
        # the next room change; only an invalid/reset sentinel restores the generated
        # initial color.
        current_raw = (
            await runtime.read(ctx.bizhawk_ctx, [(color_transport_addr, 4, "System Bus")])
        )[0]
        current_color_id = int.from_bytes(current_raw, "little")
        if (
            room_transition_random
            and current_color_id in kirby_color_name_by_id()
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
                self._receipt_sounds = ReceiptSounds()
                self._receipt_journal = ReceiptJournal(Utils.user_path("kirbyam", "receipts.sqlite3"), scope)
                self._receipt_scope = scope
            return True
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._receipt_failure(f"receipt journal unavailable ({exc}); restore access before continuing")
            return False

    def _receipts_ready(self, flag):
        if self._receipt_journal is None:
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
            return True
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._receipt_failure(f"receipt journal unavailable ({exc})")
            return False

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

    async def validate_rom(self, ctx: "BizHawkClientContext") -> bool:
        """Validate ROM is Kirby & The Amazing Mirror and initialize client."""
        async def _fail(reason: str, popup_message: str | None = None) -> bool:
            if popup_message is not None and getattr(self, "_last_validation_failure_reason", None) != reason:
                await self._display_client_message(ctx, popup_message)
            self._last_validation_failure_reason = reason
            return False

        rom_hash = getattr(ctx, "rom_hash", None)
        if isinstance(rom_hash, str) and rom_hash.lower() in _SUPPORTED_ROM_MD5S_LOWER:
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
        """
        Read the per-seed auth token from ROM and use it to authenticate.
        Requires addresses.json to define rom.gArchipelagoInfo (16 bytes).
        """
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
        """Main watcher loop: polls locations, delivers items, reports goal."""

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
                    await self._poll_and_send_local_death_link(ctx)
                else:
                    self._last_local_alive_state = None
                    self._suppress_next_local_death_send = False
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

            # Vitality chest location polling via dedicated vitality_chest_flags transport register
            await self._poll_vitality_chest_locations(ctx)

            # Sound Player chest location polling via dedicated sound_player_chest_flags register
            await self._poll_sound_player_chest_locations(ctx)

            # Hub switch location polling via dedicated hub_switch_flags register
            await self._poll_hub_switch_locations(ctx)

            await self._reconcile_lever_activations(ctx)
            await poll_goal_games(ctx)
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
        gateable_abilities = (resolve_slot_gateable_abilities(slot_data.get("ability_gateable_abilities"))
                              if ability_gating_enabled else ())
        gated_mask = runtime_ability_mask(gateable_abilities)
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
        if self._last_transition_event_counter is None:
            # Establish the current baseline; don't replay events from before
            # this client session. Transient reconnects preserve the counter.
            self._last_transition_event_counter = event_counter
            return
        if event_counter == self._last_transition_event_counter:
            return
        if event_counter < self._last_transition_event_counter:
            # ROM reset or counter wrap. Rebaseline without replaying stale RAM.
            self._last_transition_event_counter = event_counter
            return

        pending = event_counter - self._last_transition_event_counter
        first = max(self._last_transition_event_counter + 1, event_counter - 7)
        if pending > 8:
            self._log_verbose(
                "info",
                "KirbyAM: transition telemetry ring overran; %d attempt(s) are no longer available.",
                pending - 8,
            )
        for sequence in range(first, event_counter + 1):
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
                room_props_addr = self._room_props_rom_base(ctx) + destination_room * _ROOM_PROPS_STRIDE
                try:
                    doors_idx_raw = (await runtime.read(ctx.bizhawk_ctx, [
                        (room_props_addr + _ROOM_PROPS_DOORS_IDX_OFFSET, 2, "System Bus"),
                    ]))[0]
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
        if self._last_ability_reroll_event_counter is None:
            self._last_ability_reroll_event_counter = event_counter
            return
        if event_counter == self._last_ability_reroll_event_counter:
            return
        if event_counter < self._last_ability_reroll_event_counter:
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

        delta = (event_counter - self._last_ability_reroll_event_counter) & 0xFFFFFFFF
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


        if delta > 1:
            self._log_verbose(
                "info",
                "KirbyAM: %d reroll event(s) occurred between polls; only the most recent is available.",
                delta - 1,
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

        item_mask = 0
        for network_item in getattr(ctx, "items_received", ()):
            item_fields = self._extract_delivery_item_fields(network_item)
            if item_fields is None:
                continue
            door_index = _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX.get(item_fields[0])
            if door_index is not None and 1 <= door_index <= STARTING_MIRROR_MASK_BIT:
                item_mask |= 1 << door_index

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
        if save_id > 2 or defeats is None:
            return None
        self._observed_area_boss_defeats = defeats
        return defeats, save_id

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

        mapped_checked_locations: set[int] = set()
        for bit in sorted(self._boss_location_ids_by_bit.keys()):
            if (boss_bits >> bit) & 1:
                mapped_checked_locations.update(self._boss_location_ids_by_bit.get(bit, []))

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:
            boss_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if boss_log_state != self._last_boss_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending boss-defeat LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_boss_poll_log = boss_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            boss_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if boss_log_state != self._last_boss_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed boss-defeat LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_boss_poll_log = boss_log_state
        else:
            self._last_boss_poll_log = None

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

        mapped_checked_locations: set[int] = set()
        bits_to_poll = (0,) if tutorial_world_map_only else sorted(self._major_chest_location_ids_by_bit.keys())
        for bit in bits_to_poll:
            if (chest_bits >> bit) & 1:
                mapped_checked_locations.update(self._major_chest_location_ids_by_bit.get(bit, []))

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:

            chest_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if chest_log_state != self._last_major_chest_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending major-chest LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_major_chest_poll_log = chest_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            chest_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if chest_log_state != self._last_major_chest_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed major-chest LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_major_chest_poll_log = chest_log_state
        else:
            self._last_major_chest_poll_log = None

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

        mapped_checked_locations: set[int] = set()
        for bit in sorted(self._vitality_chest_location_ids_by_bit.keys()):
            if (chest_bits >> bit) & 1:
                mapped_checked_locations.update(self._vitality_chest_location_ids_by_bit.get(bit, []))

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:

            chest_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if chest_log_state != self._last_vitality_chest_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending vitality-chest LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_vitality_chest_poll_log = chest_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            chest_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if chest_log_state != self._last_vitality_chest_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed vitality-chest LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_vitality_chest_poll_log = chest_log_state
        else:
            self._last_vitality_chest_poll_log = None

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

        def collect_exact_checked_locations(first_sequence: int, last_sequence_exclusive: int) -> set[int]:
            exact_checked_locations_local: set[int] = set()
            for sequence in range(first_sequence, last_sequence_exclusive):
                slot_index = sequence & (_MINOR_CHEST_EVENT_RING_SLOT_COUNT - 1)
                offset = slot_index * 4
                source_ptr_raw = self._u32_le(raw_ring[offset:offset + 4])
                source_ptr = normalize_gba_rom_address(source_ptr_raw)
                location_id = self._minor_chest_location_id_by_source_ptr.get(source_ptr)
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
        exact_checked_locations: set[int] = set()
        if self._last_minor_chest_event_counter is None:
            baseline_window = min(event_counter, _MINOR_CHEST_EVENT_RING_SLOT_COUNT)
            exact_checked_locations = collect_exact_checked_locations(
                event_counter - baseline_window, event_counter
            )
        elif event_counter < self._last_minor_chest_event_counter:
            self._log_verbose(
                "info",
                "KirbyAM: exact minor-chest event counter regressed from %s to %s; resetting baseline (savestate/load).",
                self._last_minor_chest_event_counter,
                event_counter,
            )
            # A reset/load can already contain fresh opens before this poll.
            # Replay the retained exact-source window; server ACKs below dedupe
            # checks from a restored state just as they do on first connection.
            baseline_window = min(event_counter, _MINOR_CHEST_EVENT_RING_SLOT_COUNT)
            exact_checked_locations = collect_exact_checked_locations(
                event_counter - baseline_window, event_counter
            )
        elif event_counter > self._last_minor_chest_event_counter:
            delta = event_counter - self._last_minor_chest_event_counter
            if delta > _MINOR_CHEST_EVENT_RING_SLOT_COUNT:
                self._log_verbose(
                    "warning",
                    "KirbyAM: dropped %s exact minor-chest events because the payload ring buffer overflowed.",
                    delta - _MINOR_CHEST_EVENT_RING_SLOT_COUNT,
                )
                delta = _MINOR_CHEST_EVENT_RING_SLOT_COUNT
            exact_checked_locations = collect_exact_checked_locations(event_counter - delta, event_counter)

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

        mapped_checked_locations: set[int] = set()
        for bit in sorted(self._sound_player_chest_location_ids_by_bit.keys()):
            if (chest_bits >> bit) & 1:
                mapped_checked_locations.update(self._sound_player_chest_location_ids_by_bit.get(bit, []))

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:

            chest_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if chest_log_state != self._last_sound_player_chest_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending sound-player-chest LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_sound_player_chest_poll_log = chest_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            chest_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if chest_log_state != self._last_sound_player_chest_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed sound-player-chest LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_sound_player_chest_poll_log = chest_log_state
        else:
            self._last_sound_player_chest_poll_log = None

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

        mapped_checked_locations: set[int] = set()
        for bit in sorted(self._hub_switch_location_ids_by_bit.keys()):
            if (effective_switch_bits >> bit) & 1:
                mapped_checked_locations.update(self._hub_switch_location_ids_by_bit.get(bit, []))

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:

            switch_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if switch_log_state != self._last_hub_switch_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending hub-switch LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_hub_switch_poll_log = switch_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            switch_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if switch_log_state != self._last_hub_switch_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed hub-switch LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_hub_switch_poll_log = switch_log_state
        else:
            self._last_hub_switch_poll_log = None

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
        mapped_checked_locations: set[int] = set()
        for bit in sorted(self._lever_location_ids_by_bit):
            if ((lever_bits >> bit) & 1) == 0:
                continue
            for location_id in self._lever_location_ids_by_bit[bit]:
                if active_location_ids is None or location_id in active_location_ids:
                    mapped_checked_locations.add(location_id)

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:
            lever_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if lever_log_state != self._last_lever_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending lever LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_lever_poll_log = lever_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            lever_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if lever_log_state != self._last_lever_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed lever LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_lever_poll_log = lever_log_state
        else:
            self._last_lever_poll_log = None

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

        color_transport_addr = self._transport_addr("starting_kirby_color_id")
        color_applied_addr = self._transport_addr("starting_kirby_color_applied")
        if color_transport_addr is None or color_applied_addr is None:
            return

        current_color_id = self._starting_kirby_color_synced_id
        if current_color_id is None or current_color_id not in kirby_color_name_by_id():
            config = self._get_starting_kirby_color_config(ctx)
            if config is None:
                return
            current_color_id = config[0]

        next_color = choose_different_kirby_color(
            current_color_id,
            self._room_transition_color_rng,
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
            # Leave the old room baseline in place so the next watcher tick can
            # retry the same transition.
            return

        self._room_transition_color_last_native_room_id = native_room_id
        self._starting_kirby_color_synced_id = next_color.color_id
        self._starting_kirby_color_revalidate_counter = 0
        self._log_verbose(
            "info",
            "KirbyAM: room transition requested Kirby color %s -> %s (%s) "
            "(native=0x%04X)",
            current_color_id,
            next_color.display_name,
            next_color.color_id,
            native_room_id,
        )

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
        rom_doors_idx_addr = (
            self._room_props_rom_base(ctx) + native_room_id * _ROOM_PROPS_STRIDE + _ROOM_PROPS_DOORS_IDX_OFFSET
        )
        try:
            doors_raw = (await runtime.read(ctx.bizhawk_ctx, [(rom_doors_idx_addr, 2, "ROM")]))[0]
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

        key = f"{_DISCOVERED_TRANSITIONS_KEY_PREFIX}{team}_{slot}"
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

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:
            room_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if room_log_state != self._last_room_sanity_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending room-sanity LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_room_sanity_poll_log = room_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            room_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if room_log_state != self._last_room_sanity_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed room-sanity LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_room_sanity_poll_log = room_log_state
        else:
            self._last_room_sanity_poll_log = None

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

        missing_on_server = sorted(mapped_checked_locations - ctx.checked_locations)
        already_acknowledged = sorted(mapped_checked_locations & ctx.checked_locations)
        if missing_on_server:
            area_log_state = ("resend", tuple(missing_on_server), tuple(already_acknowledged))
            if area_log_state != self._last_area_visit_poll_log:
                self._log_verbose(
                    "info",
                    "KirbyAM: resending area-first-visit LocationChecks missing on server (missing=%s, acked=%s)",
                    missing_on_server,
                    already_acknowledged,
                )
                self._last_area_visit_poll_log = area_log_state

            await runtime.send_msgs(ctx, [{"cmd": "LocationChecks", "locations": missing_on_server}])
        elif mapped_checked_locations:
            area_log_state = ("dedupe", tuple(), tuple(already_acknowledged))
            if area_log_state != self._last_area_visit_poll_log:
                self._log_verbose(
                    "debug",
                    "KirbyAM: dedupe suppressed area-first-visit LocationChecks (all RAM-derived checks already acknowledged: %s)",
                    already_acknowledged,
                )
                self._last_area_visit_poll_log = area_log_state
        else:
            self._last_area_visit_poll_log = None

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
        mask = 0
        try:
            for index in range(cursor):
                item = getattr(history[index], "item", None)
                area = _AREA_KEY_ITEM_ID_TO_AREA_ID.get(item, 0)
                if keys_enabled and 2 <= area <= 9:
                    bit = area - 2
                elif 1 <= (door := _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX.get(item, 0)) <= 15:
                    bit = door + 7
                else:
                    continue
                if not mask & (1 << bit) and journal.acknowledged(receipt_key(history, index)):
                    mask |= 1 << bit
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
        await self._persist_u32(ctx, "delivered_item_index", self._delivered_item_index)
        self._log_verbose(
            "info",
            "KirbyAM: fast-advanced %s reconciled starting item(s) to history index %s",
            count,
            self._delivered_item_index,
        )
        return count, False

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
        if burst is None:
            burst = getattr(self, "_delivery_burst_active", False)
        if not burst or not allow_new_writes:
            await self._deliver_items_step(
                ctx,
                allow_new_writes=allow_new_writes,
                allow_starting_abilities=allow_starting_abilities,
            )
            return

        burst_start = time.monotonic()
        made_progress, current_frame, mailbox_acked = await self._deliver_items_step(ctx, allow_new_writes=True)
        mailbox_burst_items = 1 if mailbox_acked else 0
        any_progress = made_progress or mailbox_acked
        subframe_polls = 0
        hit_cap = False

        def has_backlog() -> bool:
            return (self._delivered_item_index + (1 if self._delivery_pending else 0)) < len(ctx.items_received)

        while has_backlog():
            if (mailbox_burst_items >= _DELIVERY_BURST_MAX_ITEMS
                    or (time.monotonic() - burst_start) >= _DELIVERY_BURST_TIME_BUDGET_SECONDS):
                hit_cap = any_progress
                break
            if not self._delivery_pending and not made_progress:
                break
            if self._receipt_blocked is not None or self._receipt_error is not None:
                break
            if self._delivery_retry_not_before > 0.0 and time.monotonic() < self._delivery_retry_not_before:
                break
            if self._death_link_enabled is True and self._incoming_death_link_pending:
                break
            runtime.check_poll()
            if not self._received_item_history_ready(ctx):
                break

            gameplay_active, _reason, _ai_state = await self._runtime_gameplay_state(ctx)
            if not gameplay_active or (self._death_link_enabled is True and self._incoming_death_link_pending):
                if self._delivery_pending:
                    await self._deliver_items_step(ctx, allow_new_writes=False)
                break

            if self._delivery_pending:
                offer_frame = self._delivery_pending_frame
                made_progress, current_frame, mailbox_acked = await self._deliver_items_step(
                    ctx, allow_new_writes=True,
                )
                any_progress = any_progress or made_progress or mailbox_acked
                if mailbox_acked:
                    mailbox_burst_items += 1
                    subframe_polls = 0
                    continue
                if made_progress:
                    subframe_polls = 0
                    continue
                if not self._delivery_pending or current_frame is None or offer_frame is None:
                    break
                elapsed_frames = (current_frame - offer_frame) & 0xFFFFFFFF
                if elapsed_frames >= _DELIVERY_BURST_MAX_STALL_FRAMES:
                    break
                if elapsed_frames == 0:
                    subframe_polls += 1
                    if subframe_polls > _DELIVERY_BURST_MAX_SUBFRAME_POLLS:
                        break
                    await asyncio.sleep(_DELIVERY_BURST_SUBFRAME_SLEEP_SECONDS)
            else:
                made_progress, current_frame, mailbox_acked = await self._deliver_items_step(
                    ctx, allow_new_writes=True,
                )
                any_progress = any_progress or made_progress or mailbox_acked
                if mailbox_acked:
                    mailbox_burst_items += 1

        if (hit_cap and has_backlog()
                and self._receipt_blocked is None and self._receipt_error is None
                and not (self._death_link_enabled is True and self._incoming_death_link_pending)):
            watcher_event = getattr(ctx, "watcher_event", None)
            if isinstance(watcher_event, asyncio.Event):
                watcher_event.set()

    async def _deliver_items_step(self, ctx: KirbyAmBizHawkClientContext, allow_new_writes: bool = True,
                                  *, allow_starting_abilities: bool = False) -> tuple[bool, int | None, bool]:
        """
        Execute one poll/offer step of the mailbox delivery protocol.

        Protocol:
        1. Client writes item_id + player to mailbox
        2. Client sets flag=1 to signal ROM
        3. ROM reads mailbox, applies item, clears flag=0 (ACK)
        4. Client observes flag=0, advances index

        State machine:
        - If _delivery_pending: wait for ROM to ACK (flag -> 0)
        - If flag=0 and items available: write next item (set flag -> 1)
        - Otherwise: wait
        """

        if not await self._start_inventory_cursor_ready(ctx):
            return False, None, False

        if not self._prepare_receipts(ctx):
            return False, None, False

        receipt_session = (self._authenticated_session_key(ctx), getattr(self, "_health_rom_auth", None))
        delivery_socket = getattr(getattr(ctx, "server", None), "socket", None)
        delivery_streams = getattr(ctx.bizhawk_ctx, "streams", None)

        flag_addr = self._transport_addr("incoming_item_flag")
        counter_addr = self._transport_addr("debug_item_counter")
        id_addr = self._transport_addr("incoming_item_id")
        player_addr = self._transport_addr("incoming_item_player")
        if flag_addr is None or id_addr is None or player_addr is None:
            return False, None, False

        frame_addr = self._transport_addr("frame_counter")
        heartbeat_addr = self._transport_addr("hook_heartbeat")
        reads: list[tuple[int, int, str]] = [(flag_addr, 4, "System Bus")]
        if counter_addr is not None:
            reads.append((counter_addr, 4, "System Bus"))
        if frame_addr is not None:
            reads.append((frame_addr, 4, "System Bus"))
        if heartbeat_addr is not None:
            reads.append((heartbeat_addr, 4, "System Bus"))
        raw_values = await runtime.read(ctx.bizhawk_ctx, reads)

        if receipt_session != (self._authenticated_session_key(ctx), getattr(self, "_health_rom_auth", None)):
            return False, None, False

        flag = self._u32_le(raw_values[0])
        next_read_index = 1
        rom_received_count: Optional[int] = None
        if counter_addr is not None and len(raw_values) > next_read_index:
            rom_received_count = self._u32_le(raw_values[next_read_index])
            next_read_index += 1
        current_frame: Optional[int] = None
        if frame_addr is not None and len(raw_values) > next_read_index:
            current_frame = self._u32_le(raw_values[next_read_index])
            next_read_index += 1

        hook_heartbeat: Optional[int] = None
        if heartbeat_addr is not None and len(raw_values) > next_read_index:
            hook_heartbeat = self._u32_le(raw_values[next_read_index])
            if self._last_hook_heartbeat is None or hook_heartbeat != self._last_hook_heartbeat:
                self._hook_heartbeat_stale_ticks = 0
            else:
                self._hook_heartbeat_stale_ticks += 1
            self._last_hook_heartbeat = hook_heartbeat

        made_progress = False
        mailbox_acked = False

        if not self._receipts_ready(flag):
            # Consuming another ordinary receipt is unsafe, but recovery of
            # already-ACKed, permanent progression uses a separate transaction.
            if allow_new_writes and flag == 0:
                await self._restore_confirmed_file_progress(ctx, flag_addr)
            return False, current_frame, False

        # The payload counts applied requests; the history index also includes
        # skipped receipts. Compare physical counts to previous physical counts,
        # never assume they equal the AP history index after a skipped entry.
        previous_count = self._last_rom_received_count
        counter_regressed = (rom_received_count is not None and previous_count is not None
                             and rom_received_count < previous_count)
        wrapped_ack = (self._delivery_pending and flag == 0 and previous_count == 0xFFFFFFFF
                       and rom_received_count == 0)
        counter_regressed = counter_regressed and not wrapped_ack
        if rom_received_count is not None:
            self._last_rom_received_count = rom_received_count
        if counter_regressed:
            self._delivery_counter_offset = 0

        if rom_received_count is not None:
            if rom_received_count > len(ctx.items_received):
                if not self._delivery_counter_ahead_fallback_active:
                    self._log_verbose(
                        "info",
                        "KirbyAM: ROM delivery counter is ahead of received items (rom=%s, received=%s); ignoring ROM counter and continuing mailbox delivery",
                        rom_received_count,
                        len(ctx.items_received),
                    )
                self._delivery_counter_ahead_fallback_active = True
            else:
                if self._delivery_counter_ahead_fallback_active:
                    self._log_verbose(
                        "info",
                        "KirbyAM: ROM delivery counter is back in range (rom=%s, received=%s); restoring normal mailbox synchronization",
                        rom_received_count,
                        len(ctx.items_received),
                    )
                self._delivery_counter_ahead_fallback_active = False
                self._delivery_counter_ahead_resume_logged = False

        # A reset can clear the flag without applying the request, including
        # the first request where the physical counter stays at zero. Compare
        # with the count captured at offer time, not the previous poll (which
        # may already have observed an ACK whose journal commit failed).
        if self._receipt_journal is not None and self._delivery_pending and flag == 0:
            expected_count = (None if self._receipt_offer_count is None
                              else (self._receipt_offer_count + 1) & 0xFFFFFFFF)
            if expected_count in (None, 0) or rom_received_count != expected_count:
                # Even a genuine wrap to zero is indistinguishable from reset.
                # Keep transient reservations unresolved for explicit recovery.
                # Permanent ownership remains eligible for safe restoration.
                self._delivery_pending = False
                self._delivery_pending_frame = None
                self._delivery_pending_time = None
                self._delivery_pending_item_index = None
                self._receipt_active = None
                self._receipt_offer_count = None
                self._receipts_ready(flag)
                return False, current_frame, False

        # Consume a real pending ACK before any history rewind. Only that
        # request's history index is acknowledged; a raw count cannot fast-forward
        # over unrelated entries, nor can a smaller count erase this ACK.
        if self._delivery_pending and flag == 0 and not counter_regressed:
            delivered_index = self._delivery_pending_item_index
            if delivered_index is None:
                delivered_index = self._delivered_item_index
            if self._receipt_journal is not None:
                try:
                    confirmed_receipt = receipt_key(ctx.items_received, delivered_index)
                    if confirmed_receipt != self._receipt_active:
                        self._receipt_failure("item history changed during an in-flight delivery; reconnect before continuing")
                        return False, current_frame, False
                    first_ack = self._receipt_journal.acknowledge(confirmed_receipt)
                    fresh = first_ack and delivered_index >= self._max_delivered_item_index_seen
                    item = ctx.items_received[delivered_index]
                    if fresh:
                        self._receipt_sounds.enqueue(item)
                    if self._receipt_visuals.matches(getattr(getattr(ctx, "server", None), "socket", None),
                                                     self._authenticated_session_key(ctx)):
                        self._receipt_visuals.acknowledge(delivered_index, item, first=fresh)
                    self._receipt_active = None
                except (OSError, sqlite3.Error, ValueError) as exc:
                    self._receipt_failure(f"could not record item acknowledgement ({exc})")
                    return False, current_frame, False
            self._delivered_item_index = delivered_index + 1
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
            self._hook_heartbeat_stale_ticks = 0
            await self._persist_u32(ctx, "delivered_item_index", self._delivered_item_index)
            self._record_acknowledged_non_redeliverable_index(ctx, delivered_index)
            await self._emit_receive_notification(ctx, delivered_index)
            self._log_verbose("info", "KirbyAM: Mailbox delivery confirmed at history index %s (ROM count=%s)",
                              delivered_index, rom_received_count)
            made_progress = True
            mailbox_acked = True
            if rom_received_count is None:
                return made_progress, current_frame, mailbox_acked

        if rom_received_count is not None:
            history_position = rom_received_count + self._delivery_counter_offset
            if history_position < self._delivered_item_index and (counter_regressed or not self._delivery_pending):
                self._max_delivered_item_index_seen = max(self._max_delivered_item_index_seen, self._delivered_item_index)
                self._log_verbose("info", "KirbyAM: ROM delivery counter moved backward; rewinding history index %s to %s",
                                  self._delivered_item_index, history_position)
                self._delivered_item_index = history_position
                self._delivery_pending = False
                self._delivery_pending_frame = None
                self._delivery_pending_time = None
                self._delivery_pending_item_index = None
                self._delivery_timeout_streak = 0
                self._delivery_retry_not_before = 0.0
                self._delivery_payload_stall_warned = False
                await self._persist_u32(ctx, "delivered_item_index", self._delivered_item_index)

        # If an item is pending, wait for ROM to clear the flag (ACK)
        if self._delivery_pending:
            # Check for timeout via frame counter OR wall-clock time (fallback if frame_counter stuck)
            timeout_triggered = False
            timeout_reason = ""

            if current_frame is not None and self._delivery_pending_frame is not None:
                elapsed_frames = (current_frame - self._delivery_pending_frame) & 0xFFFFFFFF
                if elapsed_frames >= _MAILBOX_ACK_TIMEOUT_FRAMES:
                    timeout_triggered = True
                    timeout_reason = f"frame timeout ({elapsed_frames} frames >= {_MAILBOX_ACK_TIMEOUT_FRAMES})"

            frame_counter_stuck = (
                current_frame is None
                or self._delivery_pending_frame is None
                or current_frame == self._delivery_pending_frame
            )

            # Fallback: monotonic timeout only when frame counter is unavailable/stuck.
            if not timeout_triggered and frame_counter_stuck and self._delivery_pending_time is not None:
                elapsed_seconds = time.monotonic() - self._delivery_pending_time
                if elapsed_seconds >= _MAILBOX_ACK_TIMEOUT_SECONDS:
                    timeout_triggered = True
                    timeout_reason = f"time timeout ({elapsed_seconds:.1f}s >= {_MAILBOX_ACK_TIMEOUT_SECONDS}s)"

            # A durable transient already has a write-ahead reservation. Clearing
            # a live offer on elapsed time alone neither proves non-application nor
            # releases that reservation. Keep the same offer for the hook to consume.
            if timeout_triggered and flag == 1 and self._receipt_journal is not None:
                index = self._delivery_pending_item_index
                if (delivery_socket is not getattr(getattr(ctx, "server", None), "socket", None)
                        or delivery_streams is not getattr(ctx.bizhawk_ctx, "streams", None)):
                    return made_progress, current_frame, mailbox_acked
                try:
                    if (index is None or index != self._delivered_item_index
                            or receipt_key(ctx.items_received, index) != self._receipt_active):
                        raise ValueError("in-flight item history changed")
                except ValueError as exc:
                    self._receipt_failure(f"{exc}; reconnect before continuing")
                    return made_progress, current_frame, mailbox_acked
                if ctx.items_received[index].item in TRANSIENT_ITEM_IDS:
                    return made_progress, current_frame, mailbox_acked

            # Hub teleport, Candy and Battery deliberately leave the mailbox pending
            # through scripts, room transitions or a full/invalid battery epoch.
            # Clearing/reoffering it on a timer
            # can race its eventual acceptance; retain this receipt in order.
            pending_index = self._delivery_pending_item_index
            if (timeout_triggered and flag == 1 and pending_index is not None
                    and 0 <= pending_index < len(ctx.items_received)
                    and getattr(ctx.items_received[pending_index], "item", None) in _MAILBOX_DEFERRAL_ITEM_IDS):
                return made_progress, current_frame, mailbox_acked

            if timeout_triggered:
                clear = [(flag_addr, bytes(4), "System Bus")]
                pending_item = (getattr(ctx.items_received[pending_index], "item", None)
                                if pending_index is not None and 0 <= pending_index < len(ctx.items_received)
                                else None)
                pending_progress = (bool(self._progress_receipt_fence)
                                    or isinstance(pending_item, int) and (
                                        2 <= _AREA_KEY_ITEM_ID_TO_AREA_ID.get(pending_item, 0) <= 9
                                        or pending_item in _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX))
                if pending_progress:
                    # The native save can finish between our read and this clear.
                    # A lost guard is not a lost receipt: leave the offer pending
                    # so the next poll can account for the actual ACK or reset.
                    if (flag != 1 or counter_addr is None or rom_received_count is None
                            or rom_received_count != self._receipt_offer_count):
                        return made_progress, current_frame, mailbox_acked
                    if not await runtime.guarded_write(ctx.bizhawk_ctx, clear, [
                        (flag_addr, flag.to_bytes(4, "little"), "System Bus"),
                        (counter_addr, rom_received_count.to_bytes(4, "little"), "System Bus"),
                        *self._progress_receipt_fence,
                    ]):
                        return made_progress, current_frame, mailbox_acked
                self._delivery_timeout_streak += 1
                self._delivery_timeout_total += 1
                self._delivery_timeout_last_reason = timeout_reason
                self._log_client(
                    "warning",
                    "KirbyAM: Mailbox ACK timeout at item index %s; clearing flag and retrying (%s)",
                    self._delivered_item_index,
                    timeout_reason,
                )
                if (self._delivery_timeout_total % _MAILBOX_TIMEOUT_SUMMARY_EVERY) == 0:
                    self._log_verbose(
                        "info",
                        "KirbyAM: mailbox timeout summary total=%s, streak=%s, delivered_index=%s, last_reason=%s",
                        self._delivery_timeout_total,
                        self._delivery_timeout_streak,
                        self._delivered_item_index,
                        self._delivery_timeout_last_reason,
                    )
                if (
                    not self._delivery_payload_stall_warned
                    and self._delivery_timeout_streak >= 3
                    and current_frame == 0
                    and (self._delivery_pending_frame in (None, 0))
                ):
                    if hook_heartbeat is not None and self._hook_heartbeat_stale_ticks >= 3:
                        self._log_client(
                            "warning",
                            "KirbyAM: Repeated mailbox ACK timeouts with frame_counter stuck at 0 and hook_heartbeat not advancing (value=%s); payload hook appears inactive",
                            hook_heartbeat,
                        )
                    elif hook_heartbeat is not None:
                        self._log_client(
                            "warning",
                            "KirbyAM: Repeated mailbox ACK timeouts with frame_counter stuck at 0 while hook_heartbeat advances (value=%s); frame_counter slot may be unstable",
                            hook_heartbeat,
                        )
                    else:
                        self._log_client(
                            "warning",
                            "KirbyAM: Repeated mailbox ACK timeouts with frame_counter stuck at 0; payload hook may be inactive in the loaded ROM patch"
                        )
                    self._delivery_payload_stall_warned = True
                if not pending_progress:
                    await runtime.write(ctx.bizhawk_ctx, clear)
                self._delivery_pending = False
                self._delivery_pending_frame = None
                self._delivery_pending_time = None
                self._delivery_pending_item_index = None
                self._delivery_retry_not_before = time.monotonic() + _MAILBOX_ACK_RETRY_BACKOFF_SECONDS
            return made_progress, current_frame, mailbox_acked

        # No pending item; mailbox must be empty to write
        if flag != 0:
            return made_progress, current_frame, mailbox_acked

        # Gameplay-state gate can defer new writes while still allowing ACK/recovery handling.
        if not allow_new_writes and not allow_starting_abilities:
            return made_progress, current_frame, mailbox_acked

        if self._delivery_retry_not_before > 0.0 and time.monotonic() < self._delivery_retry_not_before:
            return made_progress, current_frame, mailbox_acked

        if allow_new_writes and not await self._restore_confirmed_file_progress(ctx, flag_addr):
            return made_progress, current_frame, mailbox_acked

        # Nothing to deliver
        if self._delivered_item_index >= len(ctx.items_received):
            return made_progress, current_frame, mailbox_acked

        if allow_new_writes:
            fast_count, fast_failed = await self._fast_advance_reconciled_precollects(
                ctx,
                rom_received_count=rom_received_count,
                receipt_session=receipt_session,
                delivery_socket=delivery_socket,
                delivery_streams=delivery_streams,
            )
            if fast_failed:
                return made_progress, current_frame, mailbox_acked
            if fast_count > 0:
                made_progress = True
                if self._delivered_item_index >= len(ctx.items_received):
                    return made_progress, current_frame, mailbox_acked

        while self._delivered_item_index < len(ctx.items_received):
            itm = ctx.items_received[self._delivered_item_index]
            if not allow_new_writes and not self._is_guaranteed_starting_ability_receipt(itm):
                # Never jump past food/maps/other precollects or reorder history.
                return made_progress, current_frame, mailbox_acked
            item_fields = self._extract_delivery_item_fields(itm)
            if item_fields is None:
                self._log_client(
                    "warning",
                    "KirbyAM: Skipping malformed ReceivedItems entry at index %s: %r",
                    self._delivered_item_index,
                    itm,
                )
                self._delivered_item_index += 1
                if rom_received_count is not None:
                    self._delivery_counter_offset = max(0, self._delivered_item_index - rom_received_count)
                self._delivery_pending = False
                self._delivery_pending_time = None
                self._delivery_pending_item_index = None
                self._delivery_timeout_streak = 0
                self._delivery_retry_not_before = 0.0
                self._delivery_payload_stall_warned = False
                await self._persist_u32(ctx, "delivered_item_index", self._delivered_item_index)
                made_progress = True
                continue

            item_id, player_id = item_fields

            durable_ack = False
            if self._receipt_journal is not None and item_id in TRANSIENT_ITEM_IDS:
                try:
                    durable_ack = self._receipt_journal.acknowledged(
                        receipt_key(ctx.items_received, self._delivered_item_index))
                except (OSError, sqlite3.Error, ValueError) as exc:
                    self._receipt_failure(f"could not read receipt ({exc})")
                    return made_progress, current_frame, mailbox_acked
            if durable_ack or (self._receipt_journal is None and
                               self._is_acknowledged_non_redeliverable_index(ctx, self._delivered_item_index)):
                # Issue #753: non-redeliverable items (traps/filler) are one-time
                # effects and must not replay on reconnect/reload after mailbox ACK.
                if rom_received_count is None:
                    self._log_verbose(
                        "info",
                        "KirbyAM: skipping session-ACKed non-redeliverable replay at item index %s (%s from %s); ROM counter unavailable",
                        self._delivered_item_index,
                        self._item_name(ctx, item_id, player_id),
                        self._player_name(ctx, player_id),
                    )
                elif self._delivery_counter_ahead_fallback_active or rom_received_count > len(ctx.items_received):
                    self._log_verbose(
                        "info",
                        "KirbyAM: skipping session-ACKed non-redeliverable replay at item index %s (%s from %s); ROM counter=%s unreliable/out-of-range",
                        self._delivered_item_index,
                        self._item_name(ctx, item_id, player_id),
                        self._player_name(ctx, player_id),
                        rom_received_count,
                    )
                else:
                    self._log_verbose(
                        "info",
                        "KirbyAM: skipping session-ACKed non-redeliverable replay at item index %s (%s from %s); ROM counter=%s",
                        self._delivered_item_index,
                        self._item_name(ctx, item_id, player_id),
                        self._player_name(ctx, player_id),
                        rom_received_count,
                    )

                self._delivered_item_index += 1
                if rom_received_count is not None:
                    self._delivery_counter_offset = max(0, self._delivered_item_index - rom_received_count)
                self._delivery_pending = False
                self._delivery_pending_time = None
                self._delivery_pending_item_index = None
                self._delivery_timeout_streak = 0
                self._delivery_retry_not_before = 0.0
                self._delivery_payload_stall_warned = False
                await self._persist_u32(ctx, "delivered_item_index", self._delivered_item_index)
                made_progress = True
                continue

            if self._delivery_counter_ahead_fallback_active and not self._delivery_counter_ahead_resume_logged:
                self._log_verbose(
                    "info",
                    "KirbyAM: ROM counter fallback active; continuing mailbox delivery at item index %s (rom=%s, received=%s)",
                    self._delivered_item_index,
                    rom_received_count,
                    len(ctx.items_received),
                )
                self._delivery_counter_ahead_resume_logged = True

            teleport_guards = None
            teleport_request = None
            if item_id in (CANDY_ITEM_ID, NARCOLEPSY_ITEM_ID, RANDOM_TELEPORT_ITEM_ID):
                delivery_index = self._delivered_item_index

                def special_offer_current() -> bool:
                    return (
                        receipt_session == (self._authenticated_session_key(ctx), self._health_rom_auth)
                        and delivery_socket is getattr(getattr(ctx, "server", None), "socket", None)
                        and delivery_streams is getattr(ctx.bizhawk_ctx, "streams", None)
                        and self._delivered_item_index == delivery_index
                        and delivery_index < len(ctx.items_received)
                        and ctx.items_received[delivery_index] is itm
                    )

                if item_id == CANDY_ITEM_ID:
                    if not await self._invincibility_candy_ready(ctx):
                        return made_progress, current_frame, mailbox_acked  # Keep history order; do not reserve or consume this receipt yet.
                else:
                    marker_offset, expected_marker, name = (
                        (NARCOLEPSY_ROM_MARKER_OFFSET, NARCOLEPSY_ROM_MARKER, "Narcolepsy")
                        if item_id == NARCOLEPSY_ITEM_ID else
                        (RANDOM_TELEPORT_ROM_MARKER_OFFSET, RANDOM_TELEPORT_ROM_MARKER, "Random Teleport")
                    )
                    marker, = await runtime.read(ctx.bizhawk_ctx, [
                        (marker_offset, len(expected_marker), "ROM"),
                    ])
                    if not special_offer_current():
                        return made_progress, current_frame, mailbox_acked
                    if bytes(marker) != expected_marker:
                        self._receipt_failure(f"this ROM does not support {name}; patch your seed with the current APWorld")
                        return made_progress, current_frame, mailbox_acked
                if not special_offer_current():
                    return made_progress, current_frame, mailbox_acked

                if item_id == RANDOM_TELEPORT_ITEM_ID:
                    auth = self._health_rom_auth
                    auth_addr = self._auth_token_offset(ctx)
                    mask_addr = self._transport_addr("hub_connection_item_mask")
                    if self._receipt_journal is None or auth_addr is None or mask_addr is None:
                        return made_progress, current_frame, mailbox_acked  # A teleport always requires authenticated, durable authority.
                    mask = await self._sync_hub_connection_item_ownership(ctx)
                    if (mask is None or not special_offer_current()
                            or not self._received_item_history_ready(ctx)):
                        return made_progress, current_frame, mailbox_acked
                    raw_file, file_fence = await runtime.read(ctx.bizhawk_ctx, [
                        (COPY_ROOM_CONTEXT_ADDRESS, 36, "System Bus"),
                        (COPY_ROOM_CONTEXT_ADDRESS, 12, "System Bus"),
                    ])
                    native_file = decode_copy_room_snapshot(bytes(raw_file), bytes(file_fence))
                    if (native_file is None or not special_offer_current()
                            or not self._received_item_history_ready(ctx)):
                        return made_progress, current_frame, mailbox_acked
                    prefix_mask = 0
                    for received in ctx.items_received[:delivery_index]:
                        fields = self._extract_delivery_item_fields(received)
                        if fields and fields[0] in RANDOM_TELEPORT_CONNECTION_BITS:
                            prefix_mask |= 1 << RANDOM_TELEPORT_CONNECTION_BITS[fields[0]]
                    try:
                        nonce = teleport_nonce(self._receipt_scope, receipt_key(ctx.items_received, delivery_index))
                    except ValueError as exc:
                        self._receipt_failure(f"could not identify Random Teleport receipt ({exc})")
                        return made_progress, current_frame, mailbox_acked
                    teleport_request = [
                        (RANDOM_TELEPORT_NONCE_ADDR, (nonce | prefix_mask).to_bytes(4, "little"), "System Bus"),
                        (RANDOM_TELEPORT_EPOCH_ADDR, native_file.epoch.to_bytes(4, "little"), "System Bus"),
                    ]
                    teleport_guards = [
                        (COPY_ROOM_CONTEXT_ADDRESS, bytes(file_fence), "System Bus"),
                        (auth_addr, auth, "ROM"),
                        (mask_addr, mask.to_bytes(4, "little"), "System Bus"),
                        (flag_addr, bytes(4), "System Bus"),
                    ]

            self._log_verbose(
                "info",
                "KirbyAM: Delivering mailbox item index %s (%s from %s)",
                self._delivered_item_index,
                self._item_name(ctx, item_id, player_id),
                self._player_name(ctx, player_id),
            )
            pending_receipt = None
            if self._receipt_journal is not None:
                try:
                    pending_receipt = receipt_key(ctx.items_received, self._delivered_item_index)
                    if item_id in TRANSIENT_ITEM_IDS and not self._receipt_journal.reserve(pending_receipt):
                        return made_progress, current_frame, mailbox_acked  # Another process/earlier attempt owns it; never double-send.
                except (OSError, sqlite3.Error, ValueError) as exc:
                    self._receipt_failure(f"could not reserve receipt ({exc})")
                    return made_progress, current_frame, mailbox_acked
            offer = [
                (id_addr, item_id.to_bytes(4, "little"), "System Bus"),
                (player_addr, player_id.to_bytes(4, "little"), "System Bus"),
                (flag_addr, (1).to_bytes(4, "little"), "System Bus"),
            ]
            hub_door = _HUB_CONNECTION_ITEM_ID_TO_DOOR_INDEX.get(item_id)
            native_auth = self._health_rom_auth
            durable_progress = (self._receipt_journal is not None and native_auth is not None
                                and (hub_door is not None or 2 <= _AREA_KEY_ITEM_ID_TO_AREA_ID.get(item_id, 0) <= 9))
            progress_fence: list[tuple[int, bytes, str]] = []
            if hub_door is not None or durable_progress:
                delivery_index = self._delivered_item_index

                def progress_offer_current() -> bool:
                    return (
                        receipt_session == (self._authenticated_session_key(ctx), self._health_rom_auth)
                        and delivery_socket is getattr(getattr(ctx, "server", None), "socket", None)
                        and delivery_streams is getattr(ctx.bizhawk_ctx, "streams", None)
                        and self._received_item_history_ready(ctx)
                        and self._delivered_item_index == delivery_index
                        and delivery_index < len(ctx.items_received)
                        and ctx.items_received[delivery_index] is itm
                    )

                guards = [(flag_addr, bytes(4), "System Bus")]
                if item_id == STARTING_MIRROR_ITEM_ID and native_auth is None:
                    return made_progress, current_frame, mailbox_acked
                if durable_progress or item_id == STARTING_MIRROR_ITEM_ID:
                    auth_addr = self._require_auth_token_offset(ctx)
                    read_size = 36 if item_id == STARTING_MIRROR_ITEM_ID else 12
                    native_file, auth = await runtime.read(ctx.bizhawk_ctx, [
                        (COPY_ROOM_CONTEXT_ADDRESS, read_size, "System Bus"),
                        (auth_addr, 16, "ROM"),
                    ])
                    fence = bytes(native_file[:12])
                    valid_file = (decode_copy_room_snapshot(native_file, fence) is not None
                                  if item_id == STARTING_MIRROR_ITEM_ID else
                                  len(fence) == 12 and self._u32_le(fence[:4])
                                  and self._u32_le(fence[8:12]) <= 2)
                    if not valid_file or bytes(auth) != native_auth or not progress_offer_current():
                        return made_progress, current_frame, mailbox_acked
                    guards += [(COPY_ROOM_CONTEXT_ADDRESS, fence, "System Bus"),
                               (auth_addr, bytes(auth), "ROM")]
                    progress_fence = guards[1:] + offer[:2]
                if hub_door is not None:
                    # Publish the current confirmed history as a prerequisite
                    # to the receipt, but not as native ownership authority.
                    mask = await self._sync_hub_connection_item_ownership(ctx)
                    mask_addr = self._transport_addr("hub_connection_item_mask")
                    if mask is None or mask_addr is None or not mask & (1 << hub_door):
                        return made_progress, current_frame, mailbox_acked
                    guards.append((mask_addr, mask.to_bytes(4, "little"), "System Bus"))
                if not progress_offer_current() or not await runtime.guarded_write(ctx.bizhawk_ctx, offer, guards):
                    return made_progress, current_frame, mailbox_acked
                if not progress_offer_current():
                    return made_progress, current_frame, mailbox_acked  # An in-flight offer may have committed; reconcile by readback.
            elif teleport_guards is not None and teleport_request is not None:
                if not await runtime.guarded_write(ctx.bizhawk_ctx, [*teleport_request, *offer], teleport_guards):
                    # False means a guard rejected the complete write, not a
                    # successful or ambiguous offer. Transport exceptions keep
                    # the durable reservation untouched for explicit recovery.
                    try:
                        self._receipt_journal.resolve(pending_receipt, "retry")
                    except (OSError, sqlite3.Error, ValueError) as exc:
                        self._receipt_failure(f"could not release rejected teleport offer ({exc})")
                    return made_progress, current_frame, mailbox_acked
                if not special_offer_current():
                    return made_progress, current_frame, mailbox_acked
            else:
                await runtime.write(ctx.bizhawk_ctx, offer)
            if receipt_session != (self._authenticated_session_key(ctx), getattr(self, "_health_rom_auth", None)):
                return made_progress, current_frame, mailbox_acked  # An outstanding transient reservation remains explicitly unresolved.
            self._receipt_active = pending_receipt
            self._receipt_offer_count = rom_received_count
            self._progress_receipt_fence = progress_fence
            self._delivery_pending = True
            self._delivery_pending_frame = current_frame
            self._delivery_pending_time = time.monotonic()  # Record monotonic time for timeout fallback
            self._delivery_pending_item_index = self._delivered_item_index
            return True, current_frame, mailbox_acked
        return made_progress, current_frame, mailbox_acked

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
        if not ownership_complete(item_ids):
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
            await self._display_client_message(ctx, "Goal complete")
            await runtime.send_msgs(ctx, [{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
            ctx.finished_game = True
        self._goal_reported = True

    def on_package(self, ctx: "BizHawkClientContext", cmd: str, args: dict) -> None:
        if cmd == "Connected":
            self._received_item_history = None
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
        if cmd == "Bounced" and self._death_link_slot_enabled(ctx):
            # Reconnect sends the previous AP tags in Connect, so a live link
            # can arrive between Connected and the next watcher's tag sync.
            self._sync_death_link_event_session(ctx)
            self._queue_incoming_death_link(args)
        if cmd == "PrintJSON":
            self._maybe_emit_send_notification(ctx, args)
        if cmd == "Retrieved" and isinstance(args.get("keys"), dict):
            for key, value in args["keys"].items():
                if isinstance(key, str):
                    self._sync_discovered_transitions_from_server(key, value)
        if cmd == "SetReply" and isinstance(args.get("key"), str):
            self._sync_discovered_transitions_from_server(args["key"], args.get("value"))
