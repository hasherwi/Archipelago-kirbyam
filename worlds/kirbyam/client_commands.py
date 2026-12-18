"""Pure status/diagnostic formatting helpers for KirbyAM client chat commands."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .area_boss_goal import area_boss_dark_mind_mode
from .enemy_ability_data import (
    ABILITY_NAME_TO_ID,
    resolve_slot_gateable_abilities,
    validate_slot_ability_gates,
)
from .goal_reporting_data import (
    AREA_BOSS_NAMES,
    BOSS_DEFEAT_LOCATION_IDS,
    GOAL_GAME_LOCATION_IDS,
    LEGACY_HIDDEN_BOSS_GOAL_OPTION,
    configured_area_boss_key,
    required_area_boss_count,
    required_goal_room_count,
)
from .items import ABILITY_UNLOCK_NAME_BY_ITEM_ID
from .options import Goal, RANDOM_AREA_BOSS_SLOT_KEY

REGENERATE_SEED_MESSAGE = (
    "KirbyAM: This seed is not compatible with this client. "
    "Regenerate the seed and ROM patch; game writes are paused."
)
DISCOVERED_TRANSITIONS_KEY_PREFIX = "kirbyam_discovered_transitions_"
_NATIVE_ROOM_LABEL_CACHE: dict[int, str] | None = None


def _resolve_client_cls(client_cls: type[Any] | None) -> type[Any]:
    if client_cls is not None:
        return client_cls
    from .client import KirbyAmClient

    return KirbyAmClient


def acknowledged_area_boss_count(ctx: Any) -> int:
    """Count distinct canonical area defeats acknowledged for this slot, not items or raw bits."""
    checked_locations = getattr(ctx, "checked_locations", None)
    if not isinstance(checked_locations, set):
        return 0
    return len(BOSS_DEFEAT_LOCATION_IDS & checked_locations)


def acknowledged_goal_game_count(ctx: Any) -> int:
    """Count distinct Goal Game clears acknowledged for this slot."""
    checked_locations = getattr(ctx, "checked_locations", None)
    if not isinstance(checked_locations, set):
        return 0
    return len(GOAL_GAME_LOCATION_IDS & checked_locations)


def _handle_goal_reveal(
    processor: Any,
    slot_data: dict[str, Any],
    *,
    arguments: tuple[str, ...],
    dark_mind_followup: bool,
    client_cls: type[Any],
) -> bool:
    if arguments != ("reveal",):
        processor.output("Usage: /goal (use /goal reveal only for a hidden target).")
        return False
    if not client_cls._server_session_ready(processor.ctx):
        processor.output("Spoiler unavailable: waiting for the current KirbyAM slot to connect.")
        return False
    key = configured_area_boss_key(slot_data)
    boss = AREA_BOSS_NAMES[key] if key is not None else None
    if boss is None:
        processor.output("Boss target unavailable: missing or unsupported in slot data.")
        return False
    suffix = ", then defeat Dark Mind." if dark_mind_followup else "."
    processor.output(f"Goal: Defeat {boss}{suffix}")
    return True


def _format_full_completion_status(ctx: Any, client_cls: type[Any]) -> str | None:
    from .completion import PHYSICAL_CHECK_NAMES, PHYSICAL_IDS

    checked = client_cls._synced_server_checks(ctx)
    if checked is None or not (PHYSICAL_IDS <= ctx.server_locations):
        return None
    missing = sorted(
        (PHYSICAL_CHECK_NAMES[location] for location in PHYSICAL_IDS - checked),
        key=str.casefold,
    )
    message = f"{len(PHYSICAL_IDS) - len(missing)}/{len(PHYSICAL_IDS)} checks done."
    if len(missing) > 10:
        message += f" Have you checked {missing[0]}?"
    elif missing:
        message += " Here's what's left: " + ", ".join(missing)
    return message


def _format_boss_count_description(
    processor: Any,
    slot_data: dict[str, Any],
    *,
    dark_mind_followup: bool,
) -> str | None:
    count = required_area_boss_count(slot_data)
    if count is None:
        processor.output("Goal unavailable: required_area_bosses must be an integer from 1 to 8 in slot data.")
        return None
    noun = "boss" if count == 1 else "bosses"
    if dark_mind_followup:
        handler = getattr(processor.ctx, "client_handler", None)
        defeated = bin(getattr(handler, "_observed_area_boss_defeats", 0)).count("1")
        return (
            f"Defeat any {count} distinct area {noun}, then defeat Dark Mind. "
            f"Bosses defeated: {defeated}/{count}."
        )
    defeated = acknowledged_area_boss_count(processor.ctx)
    return f"Defeat any {count} distinct area {noun}. Bosses defeated: {defeated}/{count}."


def _format_goal_description(
    processor: Any,
    goal: int,
    slot_data: dict[str, Any],
    *,
    dark_mind_followup: bool,
) -> str | None:
    if goal == Goal.option_dark_mind:
        return "Defeat Dark Mind."
    if goal == Goal.option_full_completion:
        return (
            "100% Game Completion: explore all 272 native rooms, open every chest, "
            "activate all levers and Big Switches, obtain all shards and native unlocks, "
            "and finish Dark Mind. Vitality ownership and Goal Games are not required."
        )
    if goal == Goal.option_defeat_any_area_boss:
        return (
            "Defeat any one area boss, then defeat Dark Mind."
            if dark_mind_followup
            else "Defeat any one area boss."
        )
    if goal == Goal.option_defeat_area_boss:
        key = configured_area_boss_key(slot_data)
        boss = AREA_BOSS_NAMES[key] if key is not None else None
        if boss is None:
            processor.output("Goal: Defeat the configured area boss; target missing or unsupported in slot data.")
            return None
        return f"Defeat {boss}, then defeat Dark Mind." if dark_mind_followup else f"Defeat {boss}."
    if goal == Goal.option_defeat_area_boss_count:
        return _format_boss_count_description(
            processor, slot_data, dark_mind_followup=dark_mind_followup
        )
    if goal == Goal.option_clear_goal_rooms:
        count = required_goal_room_count(slot_data)
        if count is None:
            processor.output("Goal unavailable: required_goal_rooms must be an integer from 1 to 16 in slot data.")
            return None
        noun = "room" if count == 1 else "rooms"
        cleared = acknowledged_goal_game_count(processor.ctx)
        return f"Clear any {count} distinct goal {noun}. Goal rooms cleared: {cleared}/{count}."
    processor.output("Goal unavailable: unsupported or malformed KirbyAM goal data.")
    return None


def _handle_goal_command(
    processor: Any,
    arguments: tuple[str, ...],
    *,
    client_cls: type[Any],
) -> bool:
    if getattr(processor.ctx, "game", None) != client_cls.game:
        processor.output("Goal unavailable: no KirbyAM slot is active.")
        return False

    slot_data = getattr(processor.ctx, "slot_data", None)
    if not isinstance(slot_data, dict) or "goal" not in slot_data:
        processor.output("Goal unavailable: waiting for KirbyAM slot data from the server.")
        return False

    goal = slot_data["goal"]
    if type(goal) is not int:
        processor.output("Goal unavailable: unsupported or malformed KirbyAM goal data.")
        return False
    if goal == LEGACY_HIDDEN_BOSS_GOAL_OPTION:
        processor.output(REGENERATE_SEED_MESSAGE)
        return False

    hidden_boss = (
        goal == Goal.option_defeat_area_boss
        and slot_data.get(RANDOM_AREA_BOSS_SLOT_KEY) is True
    )
    dark_mind_followup = area_boss_dark_mind_mode(goal, slot_data.get("require_dark_mind"))
    if arguments:
        if not hidden_boss:
            processor.output("Usage: /goal (use /goal reveal only for a hidden target).")
            return False
        return _handle_goal_reveal(
            processor,
            slot_data,
            arguments=arguments,
            dark_mind_followup=dark_mind_followup,
            client_cls=client_cls,
        )
    if hidden_boss:
        suffix = ", then defeat Dark Mind" if dark_mind_followup else ""
        processor.output(
            f"Goal: Defeat the randomly selected hidden area boss{suffix}. "
            "Use /goal reveal to see which boss (spoiler)."
        )
        return True
    if goal == Goal.option_full_completion:
        status_message = _format_full_completion_status(processor.ctx, client_cls)
        if status_message is not None:
            processor.output(status_message)
            return True

    description = _format_goal_description(
        processor, goal, slot_data, dark_mind_followup=dark_mind_followup
    )
    if description is None:
        return False
    processor.output(f"Goal: {description}")
    return True


def _resolve_server_locations(ctx: Any) -> set[int] | None:
    server_locations = getattr(ctx, "server_locations", None)
    if isinstance(server_locations, set):
        return server_locations
    missing_locations = getattr(ctx, "missing_locations", None)
    checked_locations = getattr(ctx, "checked_locations", None)
    if isinstance(missing_locations, set) and isinstance(checked_locations, set):
        return missing_locations | checked_locations
    return None


def _resolve_active_location_labels(
    ctx: Any,
    slot_locations: dict[Any, Any],
) -> dict[int, str] | None:
    server_locations = _resolve_server_locations(ctx)
    if not server_locations:
        return None

    location_names_lookup = getattr(ctx, "location_names", None)
    try:
        location_names = location_names_lookup[ctx.game] if location_names_lookup is not None else {}
    except (KeyError, TypeError):
        location_names = {}

    active_labels: dict[int, str] = {}
    for location_meta in slot_locations.values():
        if not isinstance(location_meta, dict):
            continue
        location_id = location_meta.get("location_id")
        label = location_meta.get("label")
        if isinstance(location_id, int) and location_id in server_locations and isinstance(label, str):
            active_labels[location_id] = label

    if not active_labels:
        for location_id in server_locations:
            if location_id < 0:
                continue
            label = location_names.get(location_id)
            if isinstance(label, str):
                active_labels[location_id] = label

    return active_labels or None


def _handle_locations_command(
    processor: Any,
    fallback: Callable[[Any], bool],
    *,
    client_cls: type[Any],
) -> bool:
    if getattr(processor.ctx, "game", None) != client_cls.game:
        return fallback(processor)

    slot_data = getattr(processor.ctx, "slot_data", None)
    slot_locations = slot_data.get("locations") if isinstance(slot_data, dict) else None
    if not isinstance(slot_locations, dict):
        return fallback(processor)

    active_labels = _resolve_active_location_labels(processor.ctx, slot_locations)
    if not active_labels:
        return fallback(processor)

    processor.output(f"Active Locations for {processor.ctx.game}")
    for location_id in sorted(active_labels):
        processor.output(active_labels[location_id])
    return True


def _handle_abilities_command(processor: Any, *, client_cls: type[Any]) -> bool:
    if getattr(processor.ctx, "game", None) != client_cls.game:
        return False

    slot_data = getattr(processor.ctx, "slot_data", None)
    try:
        validate_slot_ability_gates(slot_data if isinstance(slot_data, dict) else {})
    except ValueError:
        processor.output("Unlocked abilities unavailable: waiting for valid KirbyAM slot data from the server.")
        return True
    assert isinstance(slot_data, dict)
    ability_gating_enabled = bool(slot_data["ability_gating"])
    gate_master_enabled = bool(slot_data.get("gate_master_ability", False))
    gateable_abilities = resolve_slot_gateable_abilities(slot_data["ability_gateable_abilities"])

    # Wait is an internal native state, not a player-facing copy ability.
    all_abilities = set(ABILITY_NAME_TO_ID) - {"Wait"}
    unlocked_abilities = all_abilities.copy()
    if ability_gating_enabled or gate_master_enabled:
        unlocked_abilities.difference_update(gateable_abilities)

    for item in getattr(processor.ctx, "items_received", ()):
        item_id = client_cls._coerce_u32(getattr(item, "item", None))
        if item_id is None:
            continue
        ability_name = ABILITY_UNLOCK_NAME_BY_ITEM_ID.get(item_id)
        if ability_name is not None and ability_name in all_abilities:
            unlocked_abilities.add(ability_name)

    processor.output(f"Unlocked Abilities for {client_cls.game}")
    if unlocked_abilities:
        for ability_name in sorted(unlocked_abilities):
            processor.output(ability_name)
    else:
        processor.output("None")
    return True


def _handle_receipt_command(
    processor: Any,
    decision: str,
    *,
    client_cls: type[Any],
) -> bool:
    client = getattr(processor.ctx, "client_handler", None)
    if not isinstance(client, client_cls) or not client._receipt_blocked:
        processor.output("No interrupted KirbyAM receipt awaits resolution.")
        return False
    if decision not in ("received", "retry"):
        processor.output(
            "Restart the ROM from its native save first. Use /receipt received if the effect "
            "already happened, or /receipt retry to apply it (which can duplicate an uncertain effect)."
        )
        return False
    client._receipt_resolution = (*client._receipt_blocked, decision)
    processor.output("Receipt decision queued; delivery resumes only with an empty mailbox.")
    return True


def _native_room_labels() -> dict[int, str]:
    """Lazily build native room ID to human-readable room label map."""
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
    """Format a native room ID with its human-readable label when known."""
    label = _native_room_labels().get(native_room_id)
    if label:
        return f"{label} ({native_room_id})"
    return f"Room {native_room_id}"


def _handle_entrances_command(
    processor: Any,
    filter_words: tuple[str, ...],
    *,
    client_cls: type[Any],
) -> bool:
    """List discovered randomized room transitions, optionally filtered by substring."""
    if getattr(processor.ctx, "game", None) != client_cls.game:
        return False

    slot_data = getattr(processor.ctx, "slot_data", None)
    if not isinstance(slot_data, dict):
        processor.output("Entrances unavailable: waiting for KirbyAM slot data from the server.")
        return True
    if not slot_data.get("experimental_room_transition_randomization", 0):
        processor.output("Room Transition Randomization is not enabled for this slot.")
        return True

    pairs: set[tuple[int, int]] = set()
    client = getattr(processor.ctx, "client_handler", None)
    if isinstance(client, client_cls):
        pairs.update(getattr(client, "_discovered_transitions", ()))
        discovered_key = client._get_discovered_transitions_key(processor.ctx)
    else:
        team = getattr(processor.ctx, "team", None)
        slot = getattr(processor.ctx, "slot", None)
        discovered_key = (
            f"{DISCOVERED_TRANSITIONS_KEY_PREFIX}{team}_{slot}"
            if team is not None and slot is not None
            else ""
        )
    stored_data = getattr(processor.ctx, "stored_data", None)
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

    processor.output(f"Discovered Room Transitions ({len(lines)})")
    if not lines:
        processor.output("None discovered yet." if not needle else f"No discovered transitions match '{needle}'.")
        return True
    for line in lines:
        processor.output(line)
    return True


def _resolve_kirby_command_client(processor: Any, *, client_cls: type[Any]) -> Any | None:
    """Return the active KirbyAM client handler for *processor*, or None if inactive."""
    if getattr(processor.ctx, "game", None) != client_cls.game:
        return None
    handler = getattr(processor.ctx, "client_handler", None)
    if isinstance(handler, client_cls):
        return handler
    return None


def _handle_link_toggle_command(
    processor: Any,
    *,
    link_label: str,
    override_attr: str,
    slot_key: str,
    arg: str,
    client_cls: type[Any],
) -> bool:
    """Toggle or report status for a runtime interactive link override."""
    client = _resolve_kirby_command_client(processor, client_cls=client_cls)
    if client is None:
        processor.output(f"{link_label} unavailable: no active KirbyAM client.")
        return False

    slot_data = getattr(processor.ctx, "slot_data", None)
    if not isinstance(slot_data, dict):
        processor.output(f"{link_label} unavailable: waiting for KirbyAM slot data from the server.")
        return False

    session = client._session
    default_enabled = bool(client._coerce_bool(slot_data.get(slot_key, False), False))
    current_override = getattr(session, override_attr, None)
    current_effective = default_enabled if current_override is None else bool(current_override)

    normalized = arg.strip().lower()
    if normalized in ("status", "?"):
        processor.output(f"{link_label} is currently {'enabled' if current_effective else 'disabled'}.")
        return True
    if not normalized:
        next_value = not current_effective
    elif normalized in ("on", "true", "1", "enable", "enabled"):
        next_value = True
    elif normalized in ("off", "false", "0", "disable", "disabled"):
        next_value = False
    else:
        processor.output(f"Usage: /{link_label.lower().replace(' ', '')} [on|off|status]")
        return False

    setattr(session, override_attr, next_value)
    processor.output(f"{link_label} {'enabled' if next_value else 'disabled'}.")
    return True


def _resolve_energy_pool(ctx: Any, session: Any) -> int:
    """Return the latest known non-negative EnergyLink team pool value in joules."""
    pool = session.energy_link_pool
    if pool is None and isinstance(getattr(ctx, "stored_data", None), dict):
        raw_pool = ctx.stored_data.get(f"EnergyLink{getattr(ctx, 'team', 0)}")
        if type(raw_pool) is int:
            pool = raw_pool
    return max(0, int(pool or 0))


def _parse_battery_amount(processor: Any, amount_raw: str) -> int | None:
    """Parse a positive integer charge count for /battery, defaulting empty input to 1."""
    stripped = amount_raw.strip()
    if not stripped:
        return 1
    try:
        amount = int(stripped)
    except ValueError:
        processor.output("Amount must be a positive integer.")
        return None
    if amount <= 0:
        processor.output("Amount must be a positive integer.")
        return None
    return amount


def _handle_battery_command(
    processor: Any,
    action: str,
    amount_raw: str,
    *,
    client_cls: type[Any],
) -> bool:
    """Handle /battery [status|deposit [n]|withdraw [n]] EnergyLink commands."""
    from .client_links import (
        BATTERY_STANDARD_CAPACITY,
        ENERGY_LINK_CHARGE_COST,
        ENERGY_LINK_DEPOSIT_VALUE,
        format_energy_joules,
    )

    client = _resolve_kirby_command_client(processor, client_cls=client_cls)
    if client is None:
        processor.output("EnergyLink battery status unavailable: no active KirbyAM client.")
        return False

    session = client._session
    enabled = client._effective_energy_link_enabled(processor.ctx)
    pool_value = _resolve_energy_pool(processor.ctx, session)
    available_charges = pool_value // ENERGY_LINK_CHARGE_COST
    observed_battery = session.energy_link_last_observed_battery
    battery_capacity = int(
        getattr(client, "_effective_battery_capacity", lambda _ctx: BATTERY_STANDARD_CAPACITY)(processor.ctx)
    )

    verb = action.strip().lower()
    if not verb or verb == "status":
        battery_text = str(observed_battery) if observed_battery is not None else "unknown"
        processor.output(
            f"EnergyLink is {'enabled' if enabled else 'disabled'}. "
            f"Team pool: {format_energy_joules(pool_value)} ({available_charges} battery charge(s)). "
            f"Kirby battery: {battery_text}/{battery_capacity}."
        )
        return True

    if verb not in ("deposit", "withdraw"):
        processor.output("Usage: /battery [deposit [amount] | withdraw [amount]]")
        return False

    if not enabled:
        processor.output("EnergyLink is disabled. Enable it with /energylink on first.")
        return False

    if session.energy_link_phone_owned is False:
        processor.output("Progressive Cell Battery must be unlocked before transferring battery charges via EnergyLink.")
        return False

    server = getattr(processor.ctx, "server", None)
    socket = getattr(server, "socket", None)
    if server is None or socket is None or getattr(socket, "closed", False):
        processor.output("Must be connected to an Archipelago server to transfer EnergyLink charges.")
        return False

    amount = _parse_battery_amount(processor, amount_raw)
    if amount is None:
        return False

    if verb == "withdraw" and available_charges <= 0:
        processor.output(
            f"EnergyLink pool has {format_energy_joules(pool_value)} "
            f"(need {format_energy_joules(ENERGY_LINK_CHARGE_COST)} per battery charge)."
        )
        return False
    if (
        verb == "withdraw"
        and session.energy_link_phone_owned is True
        and observed_battery is not None
        and observed_battery >= battery_capacity
    ):
        processor.output(
            f"Kirby's cell phone battery is already full ({observed_battery}/{battery_capacity})."
        )
        return False
    if verb == "deposit" and observed_battery is not None and observed_battery <= 0:
        processor.output("Kirby's cell phone battery is empty; nothing to deposit.")
        return False

    session.energy_link_manual_commands.append((verb, amount))
    if verb == "deposit":
        taxed = format_energy_joules(amount * ENERGY_LINK_DEPOSIT_VALUE)
        processor.output(
            f"Queued deposit of up to {amount} battery charge(s) (up to {taxed} after 25% tax) during active gameplay."
        )
    else:
        processor.output(f"Queued withdrawal of up to {amount} battery charge(s) during active gameplay.")
    return True


def _should_suppress_toggle_text_off(
    ctx: Any,
    category: str | None,
    toggle: str | None,
    *,
    client_cls: type[Any] | None,
) -> bool:
    """Return True when KirbyAM should suppress base /toggle_text off for non-passthrough categories."""
    from worlds._bizhawk.context import TextCategory

    resolved = _resolve_client_cls(client_cls)
    return (
        getattr(ctx, "game", None) == resolved.game
        and category is not None
        and toggle is not None
        and toggle.lower() in ("off", "false")
        and category.lower() in {value.value for value in TextCategory if value != TextCategory.ALL}
        and category.lower() not in ctx.text_passthrough_categories
    )


def _build_interactive_link_commands(client_cls: type[Any] | None) -> dict[str, Any]:
    """Construct slash-command method bindings for DamageLink, EnergyLink, KnockbackLink, and /battery."""
    def _cmd_damagelink(self: Any, mode: str = "") -> bool:
        """Toggle or inspect DamageLink: /damagelink [on|off|status]."""
        return _handle_link_toggle_command(
            self,
            link_label="DamageLink",
            override_attr="damage_link_override",
            slot_key="damage_link",
            arg=mode,
            client_cls=_resolve_client_cls(client_cls),
        )

    def _cmd_energylink(self: Any, mode: str = "") -> bool:
        """Toggle or inspect EnergyLink: /energylink [on|off|status]."""
        return _handle_link_toggle_command(
            self,
            link_label="EnergyLink",
            override_attr="energy_link_override",
            slot_key="energy_link",
            arg=mode,
            client_cls=_resolve_client_cls(client_cls),
        )

    def _cmd_knockbacklink(self: Any, mode: str = "") -> bool:
        """Toggle or inspect KnockbackLink: /knockbacklink [on|off|status]."""
        return _handle_link_toggle_command(
            self,
            link_label="KnockbackLink",
            override_attr="knockback_link_override",
            slot_key="knockback_link",
            arg=mode,
            client_cls=_resolve_client_cls(client_cls),
        )

    def _cmd_battery(self: Any, action: str = "", amount: str = "") -> bool:
        """Inspect or transfer cell phone battery charges via EnergyLink: /battery [deposit|withdraw [n]]."""
        return _handle_battery_command(
            self, action, amount, client_cls=_resolve_client_cls(client_cls)
        )

    def _cmd_energy(self: Any, action: str = "", amount: str = "") -> bool:
        """Alias for /battery."""
        return _handle_battery_command(
            self, action, amount, client_cls=_resolve_client_cls(client_cls)
        )

    return {
        "_cmd_damagelink": _cmd_damagelink,
        "_cmd_energylink": _cmd_energylink,
        "_cmd_knockbacklink": _cmd_knockbacklink,
        "_cmd_battery": _cmd_battery,
        "_cmd_energy": _cmd_energy,
    }


def build_kirbyam_command_processor(
    base_command_processor: type[Any],
    *,
    client_cls: type[Any] | None = None,
) -> type[Any]:
    """Wrap *base_command_processor* with KirbyAM's slash commands and safe fallbacks."""
    _base_toggle_text: Any = getattr(
        base_command_processor,
        "_kirbyam_original__cmd_toggle_text",
        getattr(base_command_processor, "_cmd_toggle_text", None),
    )
    _base_missing: Any = getattr(
        base_command_processor,
        "_kirbyam_original__cmd_missing",
        getattr(base_command_processor, "_cmd_missing", None),
    )
    _base_locations: Any = getattr(
        base_command_processor,
        "_kirbyam_original__cmd_locations",
        getattr(base_command_processor, "_cmd_locations", None),
    )

    def _fallback_locations(processor: Any) -> bool:
        return bool(_base_locations(processor)) if callable(_base_locations) else False

    def _cmd_missing(self: Any, *filter_words: str) -> Any:
        """List missing checks, optionally filtered by a location name."""
        resolved = _resolve_client_cls(client_cls)
        if getattr(self.ctx, "game", None) == resolved.game and filter_words:
            return _base_missing(self, " ".join(filter_words))
        return _base_missing(self, *filter_words)

    def _cmd_toggle_text(self: Any, category: str | None = None, toggle: str | None = None) -> Any:
        """Sets types of incoming messages to forward to the emulator."""
        from worlds._bizhawk import context as bizhawk_context

        if _should_suppress_toggle_text_off(self.ctx, category, toggle, client_cls=client_cls):
            getattr(bizhawk_context, "logger").info(
                f"Currently Showing Categories: {', '.join(self.ctx.text_passthrough_categories)}"
            )
            return None
        return _base_toggle_text(self, category, toggle)

    def _cmd_goal(self: Any, *arguments: str) -> bool:
        """Show your victory condition. Use /goal reveal to spoil a hidden target."""
        return _handle_goal_command(self, arguments, client_cls=_resolve_client_cls(client_cls))

    def _cmd_locations(self: Any) -> bool:
        """List active location names for the current KirbyAM seed when available."""
        return _handle_locations_command(
            self, _fallback_locations, client_cls=_resolve_client_cls(client_cls)
        )

    def _cmd_abilities(self: Any) -> bool:
        """List abilities currently unlocked for the KirbyAM slot."""
        return _handle_abilities_command(self, client_cls=_resolve_client_cls(client_cls))

    def _cmd_receipt(self: Any, decision: str = "") -> bool:
        """Resolve an interrupted consumable: /receipt received or /receipt retry."""
        return _handle_receipt_command(self, decision, client_cls=_resolve_client_cls(client_cls))

    def _cmd_entrances(self: Any, *filter_words: str) -> bool:
        """List discovered randomized room transitions, optionally filtered by name."""
        return _handle_entrances_command(self, filter_words, client_cls=_resolve_client_cls(client_cls))

    return type(
        "KirbyAmCommandProcessor",
        (base_command_processor,),
        {
            "_cmd_locations": _cmd_locations,
            "_cmd_goal": _cmd_goal,
            "_cmd_abilities": _cmd_abilities,
            "_cmd_receipt": _cmd_receipt,
            "_cmd_entrances": _cmd_entrances,
            **_build_interactive_link_commands(client_cls),
            "_cmd_toggle_text": _cmd_toggle_text,
            "_cmd_missing": _cmd_missing,
            "_kirbyam_original__cmd_locations": _base_locations,
            "_kirbyam_original__cmd_missing": _base_missing,
            "_is_kirbyam_wrapper": True,
        },
    )


def patch_kirbyam_command_processor(
    base_command_processor: type[Any],
    *,
    client_cls: type[Any] | None = None,
) -> type[Any]:
    """Patch *base_command_processor* in-place with KirbyAM's command handlers."""
    if getattr(base_command_processor, "_kirbyam_runtime_patched", False):
        return base_command_processor

    wrapped_command_processor = build_kirbyam_command_processor(
        base_command_processor, client_cls=client_cls
    )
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
