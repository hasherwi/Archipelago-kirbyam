"""Seed-exact Universal Tracker reconstruction, independent of UT imports."""
from collections import Counter
from collections.abc import Set
from copy import deepcopy
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from BaseClasses import Item
from Options import Choice, Range, Toggle
from .area_keys import AREA_KEY_AREA_ID_BY_LABEL, area_key_bitfield_from_labels
from .capture_the_flag import flag_location_id, validate_flag_target
from .conditional_routes import CANDY_FUSE as candy912_fuse
from .enemy_ability_data import resolve_slot_gateable_abilities, validate_slot_ability_gates
from .goal_reporting_data import CONFIGURED_AREA_BOSS_KEY, validate_tracker_goal_binding
from .item_pool_policy import ITEM_POOL_POLICY
from .options import (
    ExcludeTrapTypes, Goal, KirbyAmOptions, RANDOM_AREA_BOSS_SLOT_KEY, RandomStartingAbilities,
)
from .starting_mirror import starting_mirror_candidates

TRACKER_SCHEMA_VERSION = 2

TRACKER_OPTIONS = (*KirbyAmOptions.__annotations__, "accessibility", "exclude_locations")
_OPTIONAL_TRACKER_OPTIONS = {"exclude_trap_types", "random_starting_mirror", "random_starting_abilities"}
# Only options that also appear as the same setting in the public slot. Resolved
# runtime data (e.g. the color ID and enemy-source policy) is not a copy of YAML.
_MIRRORED_GRAPH_OPTIONS = (
    "room_sanity", "area_keys", "ability_gating", "advanced_logic",
    "random_starting_mirror", "start_with_all_maps", "shards",
    "ability_randomization_mode", "ability_randomization_statues",
    "ability_randomization_boss_spawns", "ability_randomization_minibosses",
    "ability_randomization_passive_enemies", "ability_randomization_no_ability_weight",
)

if TYPE_CHECKING:
    from . import KirbyAmWorld


def validate_tracker_option_binding(
    slot_data: Mapping[str, object], options: Mapping[str, object], *, active_ids: Set[int] | None = None,
) -> None:
    """Keep the live client and Tracker bound to the same generated graph."""
    validate_tracker_goal_binding(slot_data, options)
    for name in _MIRRORED_GRAPH_OPTIONS:
        option_type = KirbyAmOptions.type_hints[name]
        # Older schema-2 seeds can omit the starting mirror option; preserve
        # the existing off fallback rather than supplying the current YAML default.
        default = False if name == "random_starting_mirror" else None
        public = slot_data.get(name, default)
        resolved = options.get(name, 0 if name == "random_starting_mirror" else None)
        if issubclass(option_type, Toggle):
            valid = type(public) is bool and type(resolved) is int and resolved in (0, 1) and public == bool(resolved)
        elif issubclass(option_type, Choice):
            valid = type(public) is int and type(resolved) is int and public in option_type.name_lookup and public == resolved
        elif issubclass(option_type, Range):
            valid = (type(public) is int and type(resolved) is int
                     and option_type.range_start <= public <= option_type.range_end and public == resolved)
        else:
            raise AssertionError(f"Unsupported mirrored Kirby graph option: {name}")
        if not valid:
            raise ValueError(f"Invalid Kirby tracker {name}: it must match the generated slot option. "
                             "Use the matching KirbyAM APWorld and regenerate the seed if needed.")

    validate_flag_target(slot_data, options, active_ids=active_ids)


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


def validate_tracker_data(slot_data: dict[str, Any]) -> dict[str, Any]:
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
    version = tracker.get("trap_catalog_version", 0)
    if "trap_catalog_version" in tracker:
        if type(version) is not int or version not in ITEM_POOL_POLICY.supported_trap_catalog_versions:
            raise ValueError("Unsupported Kirby tracker trap catalog; use the matching APWorld.")
        if "exclude_trap_types" not in options:
            raise ValueError("Missing Kirby tracker exclude_trap_types for this trap catalog.")
    if "exclude_trap_types" in options:
        exclusions = options["exclude_trap_types"]
        if not isinstance(exclusions, list) or any(
            not isinstance(name, str) or name not in ExcludeTrapTypes.valid_keys for name in exclusions
        ):
            raise ValueError("Invalid Kirby tracker exclude_trap_types; expected a list of known trap names.")
        unavailable = ITEM_POOL_POLICY.unavailable_trap_labels(version).intersection(exclusions)
        if unavailable:
            raise ValueError(f"Kirby tracker lists {', '.join(sorted(unavailable))} without its trap catalog version.")
    for key in ("enemy_copy_ability_policy", CONFIGURED_AREA_BOSS_KEY,
                "starting_kirby_color", "starting_kirby_color_name"):
        if key not in slot_data:
            raise ValueError(f"Missing Kirby tracker field: {key}")
    validate_tracker_option_binding(slot_data, options)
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
        gateable_items = {f"{name} Ability" for name in resolve_slot_gateable_abilities(
            slot_data.get("ability_gateable_abilities"))}
        inventory = tracker["precollected_items"]
        if (not options["ability_gating"] or not set(selected) <= gateable_items
                or any(type(inventory.get(name)) is not int or inventory[name] != 1 for name in selected)):
            raise ValueError("Kirby tracker random starting unlocks do not match the seed's starting inventory.")
    mirror = options.get("random_starting_mirror", 0)
    if type(mirror) is not int or mirror not in (0, 1):
        raise ValueError("Invalid Kirby tracker Random Starting Mirror option.")
    if mirror and tracker.get("starting_mirror_tutorial_item") not in starting_mirror_candidates(bool(options["area_keys"])):
        raise ValueError("Missing or invalid Kirby tracker tutorial Hub Connection.")
    return tracker


def export_tracker_data(world: "KirbyAmWorld", items: Iterable[Item]) -> dict[str, Any]:
    # Keep resolved Option values separate from client fields, and encode
    # sets in a stable JSON form without changing their generation semantics.
    options = {}
    for name in TRACKER_OPTIONS:
        value = getattr(world.options, name).value
        if name == "random_starting_abilities" and value == RandomStartingAbilities.default:
            continue
        options[name] = sorted(value) if isinstance(value, (set, frozenset)) else deepcopy(value)
    version = getattr(world, "_tracker_trap_catalog_version", ITEM_POOL_POLICY.current_trap_catalog_version)
    return {
        "version": TRACKER_SCHEMA_VERSION,
        **({"trap_catalog_version": version} if version else {}),
        # Keep original options separate from resolved client fields.
        "options": options,
        **({"starting_mirror_tutorial_item": reward}
           if (reward := getattr(world, "_starting_mirror_tutorial_item", None)) else {}),
        **({"random_starting_ability_items": list(selected)}
           if (selected := getattr(world, "_random_starting_ability_items", ())) else {}),
        "precollected_items": dict(Counter(item.name for item in items)),
    }


def restore_tracker_data(world: "KirbyAmWorld", slot_data: dict[str, Any]) -> None:
    tracker = validate_tracker_data(slot_data)
    world._tracker_trap_catalog_version = tracker.get("trap_catalog_version", 0)
    world._random_starting_ability_items = tuple(tracker.get("random_starting_ability_items", ()))
    for name, option_type in KirbyAmOptions.type_hints.items():
        if name in TRACKER_OPTIONS:
            # Values were already rolled by generation. Do not call from_any,
            # which permits random choice strings to consume fresh randomness.
            value = deepcopy(tracker["options"].get(name, 0 if name == "random_starting_mirror" else option_type.default))
            setattr(world.options, name, option_type(set(value) if name in {"exclude_locations", "exclude_trap_types"} else value))
    world._starting_mirror_tutorial_item = tracker.get("starting_mirror_tutorial_item")
    world._enemy_copy_ability_policy = deepcopy(slot_data["enemy_copy_ability_policy"])
    world._seed_gateable_abilities = resolve_slot_gateable_abilities(slot_data.get("ability_gateable_abilities"))
    world._candy912_linked_west_fuse = candy912_fuse.enabled(slot_data)
    world._resolved_configured_area_boss_goal_key = slot_data[CONFIGURED_AREA_BOSS_KEY]
    world.options.configured_area_boss.was_random = slot_data.get(RANDOM_AREA_BOSS_SLOT_KEY) is True
    if world.options.goal.value == Goal.option_capture_the_flag:
        target = flag_location_id(slot_data)
        assert target is not None  # validate_tracker_data checked this field above.
        world._flag_location_id = target
    world._resolved_starting_kirby_color_id = slot_data["starting_kirby_color"]
    world._resolved_starting_kirby_color_name = slot_data["starting_kirby_color_name"]
    # Needed while building conditional permission rules. UT removes coded
    # precollects after generation and uses the server's ReceivedItems history.
    # Do not also apply automatic starting abilities/maps or a local YAML inventory.
    world.options.start_inventory.value = deepcopy(tracker["precollected_items"])
    for name, count in tracker["precollected_items"].items():
        for _ in range(count):
            world.push_precollected(world.create_item(name))
