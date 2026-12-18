"""Grouped mutable client state containers and attribute-forwarding descriptors."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar, overload
import uuid

from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile

_T = TypeVar("_T")


class StateField(Generic[_T]):
    """Descriptor forwarding an attribute onto a grouped client state container."""

    def __init__(
        self,
        container_attr: str,
        field_name: str,
        factory: Callable[[], Any],
    ) -> None:
        self.container_attr = container_attr
        self.field_name = field_name
        self.factory = factory

    def _ensure_container(self, instance: object) -> Any:
        container = getattr(instance, self.container_attr, None)
        if container is None:
            container = self.factory()
            setattr(instance, self.container_attr, container)
        return container

    @overload
    def __get__(self, instance: None, owner: type[Any]) -> StateField[_T]: ...

    @overload
    def __get__(self, instance: object, owner: type[Any]) -> _T: ...

    def __get__(self, instance: object | None, owner: type[Any]) -> StateField[_T] | _T:
        if instance is None:
            return self
        container = self._ensure_container(instance)
        return getattr(container, self.field_name)  # type: ignore[no-any-return]

    def __set__(self, instance: object, value: _T) -> None:
        container = self._ensure_container(instance)
        setattr(container, self.field_name, value)


@dataclass
class ClientSessionState:
    """Slot authentication, completion, notification, and DeathLink session state."""

    rom_profile: RomProfile = DEFAULT_ROM_PROFILE
    health_rom_auth: object | None = None
    last_health_protocol_error: str | None = None
    connected_slot_rejected: bool = False
    curated_color_rom_confirmed: bool | None = None
    full_completion_reported_scope: tuple[object, ...] | None = None
    dark_mind_ready_notified_scope: tuple[object, ...] | None = None
    observed_area_boss_defeats: int = 0
    unsupported_start_cursor_warned: bool = False
    ram_state_loaded: bool = False
    goal_reported: bool = False
    native_goal_signal_seen: bool = False
    goal_target_trace_logged: bool = False
    last_runtime_gate_reason: str | None = None
    watcher_server_ready: bool = False
    last_runtime_poll: Any | None = None
    watcher_requires_bizhawk_resync: bool = False
    last_watcher_transport_error: str | None = None
    received_item_history: tuple[object, tuple[object, ...]] | None = None
    hub_connection_unknown_mask_socket: object | None = None
    logged_slot_metadata_signature: str | None = None
    notification_settings_loaded: bool = False
    receive_notifications_enabled: bool = True
    send_notifications_enabled: bool = True
    notified_receive_indices: set[int] = field(default_factory=set)
    acknowledged_non_redeliverable_indices: set[int] = field(default_factory=set)
    notified_send_keys: set[tuple[int, int, int, int]] = field(default_factory=set)
    send_notify_window_start: float = 0.0
    send_notify_window_count: int = 0
    send_notify_window_suppressed: int = 0
    death_link_enabled: bool | None = None
    incoming_death_link_pending: bool = False
    received_death_links: deque[tuple[float, str]] = field(
        default_factory=lambda: deque(maxlen=64)
    )
    sent_death_links: deque[tuple[float, str]] = field(
        default_factory=lambda: deque(maxlen=64)
    )
    death_link_event_session: tuple[object, ...] | None = None
    last_local_alive_state: bool | None = None
    suppress_next_local_death_send: bool = False
    link_instance_uuid: str = field(default_factory=lambda: uuid.uuid4().hex)
    interactive_links_session: tuple[object, ...] | None = None
    damage_link_enabled: bool | None = None
    damage_link_override: bool | None = None
    damage_link_buffered_points: int = 0
    damage_link_last_source: str = ""
    damage_link_last_applied_at: float = 0.0
    damage_link_prev_hp: int | None = None
    damage_link_self_inflicted_hp: int = 0
    damage_link_suppress_until_respawn: bool = False
    interactive_link_armed_trap_index: int | None = None
    received_damage_links: deque[tuple[str, str, float]] = field(
        default_factory=lambda: deque(maxlen=64)
    )
    energy_link_enabled: bool | None = None
    energy_link_override: bool | None = None
    energy_link_subscribed_key: str | None = None
    energy_link_pool: int | None = None
    energy_link_pending_withdraw_requests: dict[str, int] = field(default_factory=dict)
    energy_link_pending_refunds: deque[int] = field(default_factory=deque)
    energy_link_queued_grants: int = 0
    energy_link_manual_commands: deque[tuple[str, int]] = field(default_factory=deque)
    energy_link_last_auto_withdraw_at: float = 0.0
    energy_link_drain_cooldown_until: float = 0.0
    energy_link_last_observed_battery: int | None = None
    energy_link_battery_capacity: int = 0
    energy_link_phone_owned: bool | None = None
    energy_link_request_seq: int = 0
    knockback_link_enabled: bool | None = None
    knockback_link_override: bool | None = None
    knockback_link_pending: tuple[float, float, str, str | None, float] | None = None
    knockback_link_last_applied_at: float = 0.0
    knockback_link_last_sent_at: float = 0.0
    knockback_link_in_hurt_anim: bool = False
    received_knockback_links: dict[tuple[str, str, float], float] = field(default_factory=dict)
    debug_logging_enabled: bool = False

    def reset_reconnect_baselines(self) -> None:
        """Reset volatile emulator-handshake baselines when reconnecting to a slot."""
        self.curated_color_rom_confirmed = None
        self.last_runtime_gate_reason = None
        self.last_local_alive_state = None
        self.suppress_next_local_death_send = False
        self.goal_target_trace_logged = False
        self.observed_area_boss_defeats = 0
        self.damage_link_prev_hp = None
        self.damage_link_self_inflicted_hp = 0
        self.damage_link_suppress_until_respawn = False
        self.interactive_link_armed_trap_index = None
        self.knockback_link_in_hurt_anim = False
        self.energy_link_last_observed_battery = None
        self.energy_link_battery_capacity = 0
        self.energy_link_phone_owned = None
        self.energy_link_subscribed_key = None


@dataclass
class ClientDeliveryState:
    """Item delivery cursor, retry fences, heartbeat, and progressive bit caches."""

    delivered_item_index: int = 0
    delivery_counter_offset: int = 0
    last_rom_received_count: int | None = None
    delivery_pending: bool = False
    delivery_pending_frame: int | None = None
    delivery_pending_time: float | None = None
    delivery_pending_item_index: int | None = None
    receipt_offer_count: int | None = None
    progress_receipt_fence: list[tuple[int, bytes, str]] = field(default_factory=list)
    delivery_timeout_streak: int = 0
    delivery_retry_not_before: float = 0.0
    delivery_payload_stall_warned: bool = False
    max_delivered_item_index_seen: int = 0
    last_hook_heartbeat: int | None = None
    hook_heartbeat_stale_ticks: int = 0
    delivery_counter_ahead_fallback_active: bool = False
    delivery_counter_ahead_resume_logged: bool = False
    cursor_ready_poll: Any | None = None
    delivery_burst_active: bool = False
    cached_delivered_map_bits: int = 0
    cached_map_bits_index: int = 0
    cached_map_bits_items_len: int = 0
    cached_delivered_shard_bits: int = 0
    cached_shard_bits_index: int = 0
    cached_shard_bits_items_len: int = 0
    cached_delivered_area_key_bits: int = 0
    cached_area_key_bits_index: int = 0
    cached_area_key_bits_items_len: int = 0
    delivery_timeout_total: int = 0
    delivery_timeout_last_reason: str = ""
    deferred_candy_indices: set[int] = field(default_factory=set)
    deferred_candy_logged_indices: set[int] = field(default_factory=set)

    def reset_reconnect_baselines(self) -> None:
        """Clear connection-scoped delivery counters and cached bitfields on reconnect."""
        self.delivery_counter_ahead_fallback_active = False
        self.delivery_counter_ahead_resume_logged = False
        self.delivery_timeout_total = 0
        self.delivery_timeout_last_reason = ""
        self.deferred_candy_logged_indices.clear()
        self.cached_delivered_map_bits = 0
        self.cached_map_bits_index = 0
        self.cached_map_bits_items_len = 0
        self.cached_delivered_shard_bits = 0
        self.cached_shard_bits_index = 0
        self.cached_shard_bits_items_len = 0
        self.cached_delivered_area_key_bits = 0
        self.cached_area_key_bits_index = 0
        self.cached_area_key_bits_items_len = 0


@dataclass
class ClientPollState:
    """Emulator polling cursors, room/boss probes, and diagnostic de-duplication."""

    last_minor_chest_event_counter: int | None = None
    pending_minor_chest_locations: set[int] = field(default_factory=set)
    minor_chest_session_key: tuple[object, ...] | None = None
    logged_unknown_minor_chest_source_ptrs: set[int] = field(default_factory=set)
    last_boss_probe_snapshot: bytes | None = None
    boss_probe_stream_marker: object = None
    last_shard_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_boss_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_major_chest_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_vitality_chest_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_sound_player_chest_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_hub_switch_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_lever_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    lever_checked_session: object = None
    hub_switch_baseline_mask: int | None = None
    hub_switch_session_initialized: bool = False
    hub_switch_stream_marker: object = None
    last_room_sanity_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_area_visit_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    transition_notice_last_at: dict[tuple[int, int], float] = field(default_factory=dict)
    last_native_room_id: int | None = None
    last_sent_room_update_native_room_id: int | None = None
    room_transition_color_last_native_room_id: int | None = None
    current_room_key: str = ""
    last_room_region_key: str = ""
    discovered_transitions_key: str = ""
    discovered_transitions: set[tuple[int, int]] = field(default_factory=set)
    discovered_transitions_synced_key: str = ""
    discovered_transitions_pending: set[tuple[int, int]] = field(default_factory=set)
    recent_portal_transition_events: dict[tuple[int, int], float] = field(default_factory=dict)
    valid_transition_pairs: set[tuple[int, int]] | None = None
    valid_transition_pairs_slot_id: int | None = None
    cached_room_visit_flags_view: memoryview | None = None
    unsafe_delivery_probe_stream_marker: object = None
    last_unsafe_delivery_counter_values: dict[str, int] = field(default_factory=dict)
    last_logged_ai_state: int | None = None
    last_logged_demo_flags: int | None = None
    boss_shard_debug_window_active: bool = False
    last_ability_runtime_config_signature: tuple[int, int, int, int, int, bool, int, int] | None = None
    ability_runtime_config_revalidate_counter: int = 0
    last_ability_reroll_event_counter: int | None = None
    last_transition_event_counter: int | None = None
    starting_kirby_color_synced_id: int | None = None
    starting_kirby_color_logged_signature: tuple[int, str] | None = None
    starting_kirby_color_revalidate_counter: int = 0
    player_palette_rom_confirmed: bool | None = None
    master_gate_rom_confirmed: bool | None = None
    color_trigger_prev_hp: int | None = None
    color_trigger_was_dead: bool = False
    last_challenge_runtime_config_signature: tuple[int, int] | None = None
    challenge_runtime_config_revalidate_counter: int = 0
    ground_item_session_key: tuple[object, ...] | None = None
    last_ground_item_poll_log: tuple[str, tuple[int, ...], tuple[int, ...]] | None = None
    last_ground_item_event_nonce: int | None = None
    last_ground_item_synced_bytes: bytes | None = None
    ability_decay_last_event_counter: int | None = None
    ability_decay_last_warning_key: tuple[int, int, int] | None = None
    ability_decay_last_pending_key: tuple[int, int] | None = None
    amnesia_last_trigger_count: int = 0
    amnesia_last_blocked_count: int = 0
    amnesia_last_clear_count: int = 0
    amnesia_last_warning_stage: int = 0
    amnesia_last_epoch: int | None = None

    def reset_reconnect_baselines(self) -> None:
        """Reset all WRAM polling baselines, cached buffers, and config signatures."""
        self.last_native_room_id = None
        self.last_sent_room_update_native_room_id = None
        self.room_transition_color_last_native_room_id = None
        self.current_room_key = ""
        self.discovered_transitions_key = ""
        self.discovered_transitions.clear()
        self.discovered_transitions_synced_key = ""
        self.discovered_transitions_pending.clear()
        self.recent_portal_transition_events.clear()
        self.valid_transition_pairs = None
        self.valid_transition_pairs_slot_id = None
        self.last_minor_chest_event_counter = None
        self.logged_unknown_minor_chest_source_ptrs.clear()
        self.last_shard_poll_log = None
        self.last_boss_poll_log = None
        self.last_major_chest_poll_log = None
        self.last_vitality_chest_poll_log = None
        self.last_sound_player_chest_poll_log = None
        self.last_hub_switch_poll_log = None
        self.last_lever_poll_log = None
        self.last_room_sanity_poll_log = None
        self.last_area_visit_poll_log = None
        self.last_ground_item_poll_log = None
        self.last_ground_item_event_nonce = None
        self.last_ground_item_synced_bytes = None
        self.ability_decay_last_event_counter = None
        self.ability_decay_last_warning_key = None
        self.ability_decay_last_pending_key = None
        self.amnesia_last_trigger_count = 0
        self.amnesia_last_blocked_count = 0
        self.amnesia_last_clear_count = 0
        self.amnesia_last_warning_stage = 0
        self.amnesia_last_epoch = None
        self.last_boss_probe_snapshot = None
        self.boss_probe_stream_marker = None
        self.last_room_region_key = ""
        self.unsafe_delivery_probe_stream_marker = None
        self.last_unsafe_delivery_counter_values = {}
        self.last_logged_ai_state = None
        self.last_logged_demo_flags = None
        self.boss_shard_debug_window_active = False
        self.last_ability_runtime_config_signature = None
        self.ability_runtime_config_revalidate_counter = 0
        self.last_ability_reroll_event_counter = None
        self.starting_kirby_color_synced_id = None
        self.starting_kirby_color_logged_signature = None
        self.starting_kirby_color_revalidate_counter = 0
        self.player_palette_rom_confirmed = None
        self.master_gate_rom_confirmed = None
        self.color_trigger_prev_hp = None
        self.color_trigger_was_dead = False
        self.last_challenge_runtime_config_signature = None
        self.challenge_runtime_config_revalidate_counter = 0
        self.cached_room_visit_flags_view = None


def session_field(name: str) -> StateField[Any]:
    """Bind a descriptor attribute to ``client._session.<name>``."""
    return StateField("_session", name, ClientSessionState)


def delivery_field(name: str) -> StateField[Any]:
    """Bind a descriptor attribute to ``client._delivery.<name>``."""
    return StateField("_delivery", name, ClientDeliveryState)


def poll_field(name: str) -> StateField[Any]:
    """Bind a descriptor attribute to ``client._poll.<name>``."""
    return StateField("_poll", name, ClientPollState)
