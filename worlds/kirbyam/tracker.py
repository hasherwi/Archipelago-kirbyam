"""Seed-exact Universal Tracker reconstruction, independent of UT imports."""
from collections import Counter
from collections.abc import Set
from copy import deepcopy
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from BaseClasses import Item
from Options import Choice, Range, Toggle
from .area_keys import AREA_KEY_AREA_ID_BY_LABEL, area_key_bitfield_from_labels
from .completion import PHYSICAL_CHECK_SAVE_VERSION
from .conditional_routes import CANDY_FUSE as candy912_fuse
from .copy_room_protocol import COPY_ROOM_PROTOCOL_VERSION
from .enemy_ability_data import resolve_slot_gateable_abilities, validate_slot_ability_gates
from .goal_game_protocol import GOAL_PROTOCOL_VERSION
from .goal_reporting_data import CONFIGURED_AREA_BOSS_KEY, validate_tracker_goal_binding
from .hub_protocol import HUB_PROTOCOL_VERSION
from .items import ABILITY_UNLOCK_ITEM_LABEL_BY_NAME
from .options import (
    ExcludeTrapTypes, KirbyAmOptions, RANDOM_AREA_BOSS_SLOT_KEY, RandomStartingAbilities,
)
from .phone_protocol import PHONE_PROTOCOL_VERSION
from .starting_mirror import starting_mirror_candidates
from .vitality import HEALTH_PROTOCOL_VERSION

# Generation and live admission use exactly the same wire versions.
SEED_PROTOCOL_VERSIONS = MappingProxyType({
    "health_protocol_version": HEALTH_PROTOCOL_VERSION,
    "physical_check_save_version": PHYSICAL_CHECK_SAVE_VERSION,
    "goal_game_protocol_version": GOAL_PROTOCOL_VERSION,
    "hub_connection_protocol_version": HUB_PROTOCOL_VERSION,
    "copy_ability_room_protocol_version": COPY_ROOM_PROTOCOL_VERSION,
    "phone_protocol_version": PHONE_PROTOCOL_VERSION,
})

# These rolled options are also encoded in the resolved enemy source policy.
# Keys derived later (route overrides, exchanges, mappings) are not options.
ENEMY_SOURCE_OPTION_NAMES = (
    "ability_randomization_mode",
    "ability_randomization_boss_spawns",
    "ability_randomization_minibosses",
    "ability_randomization_passive_enemies",
    "ability_randomization_no_ability_weight",
)
SLOT_OPTION_NAMES = (
    "goal",
    "require_dark_mind",
    "skip_to_dark_mind_eye",
    "configured_area_boss",
    "required_area_bosses",
    "required_goal_rooms",
    "shards",
    "start_with_all_maps",
    "retain_ability_on_hit",
    "random_starting_mirror",
    "starting_kirby_color",
    "no_extra_lives",
    "ability_gating",
    "gate_master_ability",
    "advanced_logic",
    "enable_traps",
    "trap_fill_percentage",
    "enemy_health_multiplier",
    "minimum_health",
    "maximum_health",
    "death_link",
    "damage_link",
    "energy_link",
    "knockback_link",
    *ENEMY_SOURCE_OPTION_NAMES,
    "ability_randomization_statues",
    "room_sanity",
    "item_sanity",
    "combine_area_keys_and_hub_connections",
    "ability_decay_mode",
    "ability_decay_timer",
    "ability_decay_transitions",
    "experimental_room_transition_randomization",
    "experimental_room_transition_hub_mirrors",
    "experimental_room_transition_bosses",
    "experimental_room_transition_warp_stars",
    "experimental_room_transition_cannons",
)

TRACKER_SCHEMA_VERSION = 3
TRACKER_TRAP_CATALOG_VERSION = 4

_ROOM_TRANSITION_OPTION_NAMES = (
    "experimental_room_transition_randomization",
    "experimental_room_transition_hub_mirrors",
    "experimental_room_transition_bosses",
    "experimental_room_transition_warp_stars",
    "experimental_room_transition_cannons",
)

_NON_TRACKER_OPTIONS = frozenset({"user_provided_color"})
TRACKER_OPTIONS = (
    *(name for name in KirbyAmOptions.__annotations__ if name not in _NON_TRACKER_OPTIONS),
    "accessibility",
    "exclude_locations",
)
# Retained optional for schema-3 seeds generated before these options were added.
_OPTIONAL_TRACKER_OPTIONS = {
    "gate_master_ability",
    "skip_to_dark_mind_eye",
    "random_starting_abilities",
    "retain_ability_on_hit",
    "damage_link",
    "energy_link",
    "knockback_link",
    "item_sanity",
    "combine_area_keys_and_hub_connections",
    "ability_decay_mode",
    "ability_decay_timer",
    "ability_decay_transitions",
    *_ROOM_TRANSITION_OPTION_NAMES,
}
# Only options that also appear as the same setting in the public slot. Resolved
# runtime data (e.g. the color ID and enemy-source policy) is not a copy of YAML.
_MIRRORED_GRAPH_OPTIONS = (
    "require_dark_mind",
    "room_sanity", "area_keys", "ability_gating", "advanced_logic",
    "random_starting_mirror", "start_with_all_maps", "shards",
    *ENEMY_SOURCE_OPTION_NAMES, "ability_randomization_statues",
)

if TYPE_CHECKING:
    from . import KirbyAmWorld


def _matches_slot_option(name: str, public: object, resolved: object, *, tracker: bool) -> bool:
    """Check the same option across bool-valued slot and numeric Tracker encodings."""
    option_type = KirbyAmOptions.type_hints[name]
    if issubclass(option_type, Toggle):
        if tracker:
            return type(public) is bool and type(resolved) is int and resolved in (0, 1) and public == bool(resolved)
        return type(public) is bool and type(resolved) is bool and public == resolved
    if type(public) is not int or type(resolved) is not int or public != resolved:
        return False
    if issubclass(option_type, Choice):
        return public in option_type.name_lookup
    if issubclass(option_type, Range):
        return option_type.range_start <= public <= option_type.range_end
    raise AssertionError(f"Unsupported mirrored Kirby option: {name}")


def validate_tracker_option_binding(
    slot_data: Mapping[str, object], options: Mapping[str, object], *, active_ids: Set[int] | None = None,
) -> None:
    """Keep the live client and Tracker bound to the same generated graph."""
    # active_ids is retained for external caller signature compatibility.
    validate_tracker_goal_binding(slot_data, options)
    for name in _MIRRORED_GRAPH_OPTIONS:
        if not _matches_slot_option(name, slot_data.get(name), options.get(name), tracker=True):
            raise ValueError(f"Invalid Kirby tracker {name}: it must match the generated slot option. "
                             "Use the matching KirbyAM APWorld and regenerate the seed if needed.")
    if "gate_master_ability" in slot_data or "gate_master_ability" in options:
        if not _matches_slot_option(
            "gate_master_ability",
            slot_data.get("gate_master_ability", False),
            options.get("gate_master_ability", 0),
            tracker=True,
        ):
            raise ValueError(
                "Invalid Kirby tracker gate_master_ability: it must match the generated slot option. "
                "Use the matching KirbyAM APWorld and regenerate the seed if needed."
            )

    if "item_sanity" in slot_data or "item_sanity" in options:
        if not _matches_slot_option(
            "item_sanity",
            slot_data.get("item_sanity", False),
            options.get("item_sanity", 0),
            tracker=True,
        ):
            raise ValueError("Invalid Kirby tracker item_sanity: it must match the generated slot option. "
                             "Use the matching KirbyAM APWorld and regenerate the seed if needed.")

    if "combine_area_keys_and_hub_connections" in slot_data or "combine_area_keys_and_hub_connections" in options:
        if not _matches_slot_option(
            "combine_area_keys_and_hub_connections",
            slot_data.get("combine_area_keys_and_hub_connections", False),
            options.get("combine_area_keys_and_hub_connections", 0),
            tracker=True,
        ):
            raise ValueError(
                "Invalid Kirby tracker combine_area_keys_and_hub_connections: it must match the "
                "generated slot option. Use the matching KirbyAM APWorld and regenerate the seed if needed."
            )

    if "experimental_room_transition_randomization" in slot_data:
        for name in _ROOM_TRANSITION_OPTION_NAMES:
            if name in slot_data or name in options:
                if not _matches_slot_option(name, slot_data.get(name), options.get(name), tracker=True):
                    raise ValueError(
                        f"Invalid Kirby tracker {name}: it must match the generated slot option."
                    )


def validate_seed_enemy_source_policy(slot_data: Mapping[str, object]) -> None:
    """Bind generated source settings to the same resolved policy in both consumers."""
    policy = slot_data.get("enemy_copy_ability_policy")
    if not isinstance(policy, dict):
        raise ValueError("Missing Kirby enemy copy-ability policy.")
    for option_name in ENEMY_SOURCE_OPTION_NAMES:
        policy_key = "mode" if option_name == "ability_randomization_mode" else option_name
        if not _matches_slot_option(option_name, slot_data.get(option_name), policy.get(policy_key), tracker=False):
            raise ValueError(f"Invalid Kirby enemy copy-ability policy: {policy_key} must match {option_name}.")


def validate_seed_start_contract(slot_data: Mapping[str, object],
                                 tracker: Mapping[str, object] | None) -> None:
    """Validate starting state identically in the generator and both consumers."""
    validate_slot_ability_gates(slot_data)
    if tracker is None:
        return
    inventory = tracker.get("precollected_items")
    if not isinstance(inventory, dict):
        raise ValueError("Missing Kirby tracker starting inventory.")
    keys = {name: count for name, count in inventory.items() if name in AREA_KEY_AREA_ID_BY_LABEL}
    if any(type(count) is not int or count <= 0 for count in keys.values()):
        raise ValueError("Invalid Kirby starting Area Keys: counts must be positive integers.")
    expected = area_key_bitfield_from_labels(keys) if slot_data.get("area_keys") is True else 0
    actual = slot_data.get("starting_area_key_bitfield")
    if type(actual) is not int or actual != expected:
        raise ValueError("Invalid Kirby starting Area Keys: slot mask must match the starting inventory.")
    from .battery_capacity import BATTERY_CAPACITY_MAX, PROGRESSIVE_CELL_BATTERY_ITEM_LABEL
    raw_phone_count = inventory.get(PROGRESSIVE_CELL_BATTERY_ITEM_LABEL, 0)
    if type(raw_phone_count) is not int or raw_phone_count < 0:
        raise ValueError("Invalid Kirby starting Progressive Cell Battery count.")
    expected_cap = min(BATTERY_CAPACITY_MAX, raw_phone_count)
    actual_access = slot_data.get("starting_phone_access")
    if type(actual_access) is not bool or actual_access != (expected_cap >= 1):
        raise ValueError("Invalid Kirby starting Phone access: slot flag must match the starting inventory.")
    if "starting_battery_capacity" in slot_data:
        actual_cap = slot_data.get("starting_battery_capacity")
        if type(actual_cap) is not int or actual_cap != expected_cap:
            raise ValueError(
                "Invalid Kirby starting battery capacity: slot value must match the starting inventory."
            )


def validate_tracker_data(slot_data: dict[str, Any]) -> dict[str, Any]:
    """Validate ``slot_data['tracker']`` schema, option bindings, policy, and start contract."""
    tracker = slot_data.get("tracker")
    if (not isinstance(tracker, dict)
            or type(version := tracker.get("version")) is not int or version != TRACKER_SCHEMA_VERSION):
        raise ValueError(
            "This Kirby seed does not support tracking with the current rules. "
            "Update the KirbyAM APWorld and generate a new seed for Universal Tracker."
        )
    required = set(TRACKER_OPTIONS) - _OPTIONAL_TRACKER_OPTIONS
    options = tracker.get("options")
    if not isinstance(options, dict) or not required.issubset(options):
        raise ValueError("Incomplete Kirby tracker options; refusing to reroll the seed.")
    version = tracker.get("trap_catalog_version")
    if type(version) is not int or version != TRACKER_TRAP_CATALOG_VERSION:
        raise ValueError("Unsupported Kirby tracker trap catalog; regenerate with the matching APWorld.")
    exclusions = options["exclude_trap_types"]
    if not isinstance(exclusions, list) or any(
        not isinstance(name, str) or name not in ExcludeTrapTypes.valid_keys for name in exclusions
    ):
        raise ValueError("Invalid Kirby tracker exclude_trap_types; expected a list of known trap names.")
    for key in ("enemy_copy_ability_policy", CONFIGURED_AREA_BOSS_KEY,
                "starting_kirby_color", "starting_kirby_color_name"):
        if key not in slot_data:
            raise ValueError(f"Missing Kirby tracker field: {key}")
    validate_tracker_option_binding(slot_data, options)
    validate_seed_enemy_source_policy(slot_data)
    candy912_fuse.enabled(slot_data)  # Reject invalid explicit seed intent.
    validate_seed_start_contract(slot_data, tracker)
    count = options.get("random_starting_abilities", RandomStartingAbilities.default)
    selected = tracker.get("random_starting_ability_items", [])
    if type(count) is not int or not 0 <= count <= RandomStartingAbilities.range_end:
        raise ValueError("Invalid Kirby tracker Random Starting Abilities count.")
    if (not isinstance(selected, list) or len(selected) != count
            or any(not isinstance(name, str) for name in selected)
            or len(set(selected)) != count):
        raise ValueError("Missing or invalid Kirby tracker random starting ability unlocks.")
    if selected:
        gateable_items = {ABILITY_UNLOCK_ITEM_LABEL_BY_NAME[name] for name in resolve_slot_gateable_abilities(
            slot_data.get("ability_gateable_abilities"))}
        inventory = tracker["precollected_items"]
        if (not (options["ability_gating"] or options.get("gate_master_ability", False))
                or not set(selected) <= gateable_items
                or any(type(inventory.get(name)) is not int or inventory[name] != 1 for name in selected)):
            raise ValueError("Kirby tracker random starting unlocks do not match the seed's starting inventory.")
    if options["random_starting_mirror"]:
        hub_mirrors_shuffled = (
            bool(options.get("experimental_room_transition_randomization", 0))
            and bool(options.get("experimental_room_transition_hub_mirrors", False))
        )
        valid_tutorial_items = starting_mirror_candidates(
            bool(options["area_keys"]),
            hub_mirrors_shuffled=hub_mirrors_shuffled,
        )
        if tracker.get("starting_mirror_tutorial_item") not in valid_tutorial_items:
            raise ValueError("Missing or invalid Kirby tracker tutorial Hub Connection.")
    raw_plan = slot_data.get("room_transitions")
    if raw_plan is None:
        raw_plan = tracker.get("room_transitions")
    if options.get("experimental_room_transition_randomization", 0):
        if not isinstance(raw_plan, dict):
            raise ValueError("Missing Kirby tracker room_transitions plan.")
        from .room_randomizer import validate_room_transition_plan
        validate_room_transition_plan(raw_plan, options)
    elif raw_plan is not None:
        raise ValueError("Unexpected Kirby room_transitions plan when Room Transition Randomization is off.")
    return tracker


def export_tracker_data(world: "KirbyAmWorld", items: Iterable[Item]) -> dict[str, Any]:
    """Serialize rolled options, resolved starting grants, and precollected items for UT."""
    # Keep resolved Option values separate from client fields, and encode
    # sets in a stable JSON form without changing their generation semantics.
    options = {}
    for name in TRACKER_OPTIONS:
        value = getattr(world.options, name).value
        if name == "random_starting_abilities" and value == RandomStartingAbilities.default:
            continue
        options[name] = sorted(value) if isinstance(value, (set, frozenset)) else deepcopy(value)
    return {
        "version": TRACKER_SCHEMA_VERSION,
        "trap_catalog_version": TRACKER_TRAP_CATALOG_VERSION,
        # Keep original options separate from resolved client fields.
        "options": options,
        **({"starting_mirror_tutorial_item": reward}
           if (reward := getattr(world, "_starting_mirror_tutorial_item", None)) else {}),
        **({"random_starting_ability_items": list(selected)}
           if (selected := getattr(world, "_random_starting_ability_items", ())) else {}),
        "precollected_items": dict(Counter(item.name for item in items)),
    }


def restore_tracker_data(world: "KirbyAmWorld", slot_data: dict[str, Any]) -> None:
    """Rehydrate *world* options and resolved starting state from *slot_data* without RNG."""
    tracker = validate_tracker_data(slot_data)
    world._random_starting_ability_items = tuple(tracker.get("random_starting_ability_items", ()))
    for name, option_type in KirbyAmOptions.type_hints.items():
        if name in TRACKER_OPTIONS:
            # Values were already rolled by generation. Do not call from_any,
            # which permits random choice strings to consume fresh randomness.
            value = deepcopy(tracker["options"].get(name, option_type.default))
            raw_value = set(value) if name in {"exclude_locations", "exclude_trap_types"} else value
            setattr(world.options, name, option_type(raw_value))
    raw_plan = slot_data.get("room_transitions")
    if raw_plan is None:
        raw_plan = tracker.get("room_transitions")
    if isinstance(raw_plan, dict):
        from .room_randomizer import validate_room_transition_plan
        world._restored_room_transition_plan = validate_room_transition_plan(raw_plan, tracker["options"])
    else:
        world._restored_room_transition_plan = None
    world._starting_mirror_tutorial_item = tracker.get("starting_mirror_tutorial_item")
    world._enemy_copy_ability_policy = deepcopy(slot_data["enemy_copy_ability_policy"])
    world._seed_gateable_abilities = resolve_slot_gateable_abilities(slot_data.get("ability_gateable_abilities"))
    world._candy912_linked_west_fuse = candy912_fuse.enabled(slot_data)
    world._resolved_configured_area_boss_goal_key = slot_data[CONFIGURED_AREA_BOSS_KEY]
    world.options.configured_area_boss.was_random = slot_data.get(RANDOM_AREA_BOSS_SLOT_KEY) is True
    world._resolved_starting_kirby_color_id = slot_data["starting_kirby_color"]
    world._resolved_starting_kirby_color_name = slot_data["starting_kirby_color_name"]
    world._resolved_starting_kirby_color_key = slot_data.get("starting_kirby_color_key", "")
    world._resolved_starting_kirby_color_source = slot_data.get("starting_kirby_color_source", "")
    world._resolved_player_palettes = ()
    world._player_palettes_resolved = True
    # Needed while building conditional permission rules. UT removes coded
    # precollects after generation and uses the server's ReceivedItems history.
    # Do not also apply automatic starting abilities/maps or a local YAML inventory.
    world.options.start_inventory.value = deepcopy(tracker["precollected_items"])
    for name, count in tracker["precollected_items"].items():
        for _ in range(count):
            world.push_precollected(world.create_item(name))
