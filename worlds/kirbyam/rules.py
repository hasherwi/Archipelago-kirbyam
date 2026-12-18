# mypy: ignore-errors
# TODO(typing): retain strict checks in CI while this rules module transitions
# from dynamic rule construction helpers to precise static types.

"""Logic rules for Kirby & The Amazing Mirror.

Installs completion conditions and region/location access predicates in ``set_rules``:
    - Starting mirror and directed Area Key entrance gates.
    - Dimension Mirror ingress gates (8 Mirror Shards by default, or Area Boss
      defeats when ``goal`` is an Area Boss mode with ``require_dark_mind``).
    - Compact room requirements (Normal movement tokens, Lever Walls, and
      non-overlaid room/location prerequisites, with ability tokens stripped on
      surfaces owned by source-backed traversal overlays).
    - Post-clear Central Master Sword return rule and specialized traversal
      overlays in fixed order: Mini, Peg, Wheel, Extra Targets (plus Phone
      alternative switches), and Phone cooperation / Heave-Ho Hammer.
    - Completion condition over the selected locked goal event across all 6
      supported goal modes (Dark Mind, 100% Completion, Clear Goal Rooms,
      Defeat Any Area Boss, Defeat Area Boss, and Defeat a Number of Area Bosses).
"""

from __future__ import annotations

from functools import lru_cache, partial
from typing import TYPE_CHECKING

from BaseClasses import CollectionState
from worlds.generic.Rules import add_rule, forbid_items_for_player, set_rule

from .area_boss_goal import area_boss_dark_mind_mode
from .area_keys import (
    AREA_KEY_LABEL_BY_AREA_ID,
    area_key_entrance_area_ids,
    dimension_mirror_entrance_names,
)
from .data import LocationCategory, data, format_entrance_label, format_region_label, load_json_data
from .generation_logging import logger
from .goal_reporting_data import (
    BOSS_DEFEAT_LOCATION_LABELS as _BOSS_DEFEAT_LOCATION_LABELS,
    GOAL_CATALOG,
    GOAL_GAME_LOCATION_LABELS as _GOAL_GAME_LOCATION_LABELS,
)
from .groups import resolve_item_group
from .options import Goal, require_supported_goal
from .completion import PHYSICAL_KEYS, ROOM_REGIONS, required_completion_items
from .traversal import CAPABILITY_ABILITIES

if TYPE_CHECKING:
    from . import KirbyAmWorld


# Stable order matches canonical shard item identity.
_SHARD_ITEM_LABELS = [item.label for item in sorted(data.items.values(), key=lambda item: item.item_id)
                      if "Shards" in item.tags]
_GOAL_LOGIC = {value: (goal.label, goal.clauses) for value, goal in GOAL_CATALOG.modes.items()}
_DMK_DIMENSION_MIRROR_EVENT = GOAL_CATALOG.dark_mind_event
_DMK_EVENT_REGION = GOAL_CATALOG.dark_mind_event_region
_GOAL_LOCATION_LABELS = {value: label for value, (label, _) in _GOAL_LOGIC.items()}

_ABILITY_GATE_STATUS_VALUES = frozenset({"confirmed", "semantic_candidate", "unconfirmed"})


def _read_room_requirement_catalog():
    payload = load_json_data("room_requirements.json")
    if not isinstance(payload, dict) or type(payload.get("schema")) is not int or payload["schema"] != 1:
        raise ValueError("Unsupported Kirby room requirements schema")
    return payload


def _load_compact_room_logic(payload):

    def tokens(field):
        values = payload[field]
        if not isinstance(values, list) or not values or any(
            not isinstance(token, str) or not token for token in values
        ) or len(set(values)) != len(values):
            raise ValueError(f"Invalid Kirby compact room token list: {field}")
        return frozenset(values)

    normal = tokens("normal_movement_tokens")
    unreviewed = tokens("legacy_unreviewed_tokens")
    occupied = set(normal | unreviewed)
    if normal & unreviewed:
        raise ValueError("Normal and unreviewed Kirby room tokens overlap")
    canonical_by_alias = {}
    providers_by_gate = {}
    for canonical, row in payload["legacy_capability_aliases"].items():
        room_token, capabilities = row["room_token"], row["provider_capabilities"]
        if (not isinstance(room_token, str) or not room_token or room_token == canonical
                or canonical in occupied or room_token in occupied
                or not isinstance(capabilities, list) or not capabilities
                or any(not isinstance(key, str) or key not in CAPABILITY_ABILITIES for key in capabilities)):
            raise ValueError(f"Invalid Kirby legacy capability alias: {canonical!r}")
        canonical_by_alias.update({canonical: canonical, room_token: canonical})
        providers_by_gate[canonical] = frozenset().union(*(CAPABILITY_ABILITIES[key] for key in capabilities))
        occupied.update((canonical, room_token))
    stake = payload["stake_transition_gate"]
    if stake not in providers_by_gate:
        raise ValueError("Kirby stake transition must name a legacy capability gate")
    return normal, unreviewed, canonical_by_alias, providers_by_gate, stake


def _load_lever_wall_items(payload) -> dict[str, str]:
    mapping = payload.get("required_item_by_wall_token")
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("Kirby lever wall logic must declare required items")
    labels = {}
    for token, item_key in mapping.items():
        if not isinstance(token, str) or not token.endswith("_lever") or not isinstance(item_key, str):
            raise ValueError(f"Invalid Kirby lever wall requirement: {token!r}")
        item_id = data.item_key_to_id.get(item_key)
        item = data.items.get(item_id) if item_id is not None else None
        if item is None or "Levers" not in item.tags:
            raise ValueError(f"Kirby lever wall requirement must name a catalog Lever Wall item: {item_key!r}")
        if item.label in labels.values():
            raise ValueError(f"Duplicate Kirby Lever Wall item: {item_key!r}")
        labels[token] = item.label
    return labels


_ROOM_REQUIREMENT_CATALOG = _read_room_requirement_catalog()
(_NORMAL_MOVEMENT_REQUIREMENTS, _PENDING_ROOM_ABILITY_REQUIREMENTS, _ROOM_ABILITY_GATE_ALIASES,
 _ABILITY_GATE_PLACEHOLDER_SOURCES, _STAKE_TRANSITION_GATE_NAME) = _load_compact_room_logic(_ROOM_REQUIREMENT_CATALOG)

_PENDING_OR_ALIAS_TOKENS = _PENDING_ROOM_ABILITY_REQUIREMENTS | _ROOM_ABILITY_GATE_ALIASES.keys()


@lru_cache(maxsize=1)
def _overlaid_surface_identities() -> frozenset[tuple[str, str, str]]:
    from .traversal_data import _room_catalog

    return frozenset(
        (row["region"], "exit" if row.get("exit") else "location", row.get("exit") or row["location"])
        for row in _room_catalog()[0]
    )


def _strip_overlaid_ability_tokens(requirement):
    if isinstance(requirement, str):
        return None if requirement in _PENDING_OR_ALIAS_TOKENS else requirement
    if isinstance(requirement, dict) and list(requirement) == ["all"]:
        kept = [item for item in requirement["all"]
                if not (isinstance(item, str) and item in _PENDING_OR_ALIAS_TOKENS)]
        if not kept:
            return None
        if len(kept) == 1:
            return kept[0]
        return {"all": kept}
    return requirement


# Physical lever events report checks; only received AP items unlock walls.
_ROOM_LEVER_WALL_ITEMS = _load_lever_wall_items(_ROOM_REQUIREMENT_CATALOG)


_BOSS_PARENT_REGIONS = tuple(
    sorted({format_region_label(loc.parent_region) for loc in data.locations.values()
            if loc.category == LocationCategory.BOSS_DEFEAT})
)


def _has_all_shards(state: CollectionState, player: int) -> bool:
    return state.has_from_list_unique(_SHARD_ITEM_LABELS, player, len(_SHARD_ITEM_LABELS))


def _require_dark_mind_option(world: KirbyAmWorld) -> bool:
    option = getattr(getattr(world, "options", None), "require_dark_mind", None)
    value = getattr(option, "value", option)
    return True if value is None else bool(value)


def _boss_reachable(state: CollectionState, boss_label: str, player: int) -> bool:
    return state.has(boss_label, player) or state.can_reach_location(boss_label, player)


def _area_boss_objective_rule(world: KirbyAmWorld, goal_value: int):
    player = world.player
    if goal_value == Goal.option_defeat_any_area_boss:
        return lambda state: any(_boss_reachable(state, boss, player) for boss in _BOSS_DEFEAT_LOCATION_LABELS)
    if goal_value == Goal.option_defeat_area_boss:
        key = getattr(world, "_resolved_configured_area_boss_goal_key", None)
        target = data.locations.get(key) if isinstance(key, str) else None
        if target is None or target.category != LocationCategory.BOSS_DEFEAT:
            raise ValueError(
                f"[P{player}] Configured area-boss goal target was not resolved "
                f"for goal location {_GOAL_LOCATION_LABELS[goal_value]!r}"
            )
        return lambda state, boss=target.label: _boss_reachable(state, boss, player)
    if goal_value == Goal.option_defeat_area_boss_count:
        count = getattr(world.options, "required_area_bosses").value
        return lambda state, required=count: (
            sum(_boss_reachable(state, boss, player) for boss in _BOSS_DEFEAT_LOCATION_LABELS) >= required
        )
    raise ValueError(f"Unsupported Area Boss goal value {goal_value!r}")


def _dimension_mirror_gate_rule(world: KirbyAmWorld, goal_value: int):
    if area_boss_dark_mind_mode(goal_value, _require_dark_mind_option(world)):
        return _area_boss_objective_rule(world, goal_value)
    return lambda state: _has_all_shards(state, world.player)


def can_complete_dark_mind_sequence(
    state: CollectionState, player: int, *, world: KirbyAmWorld | None = None
) -> bool:
    """Existing reached-boss model, never selected/unselected-goal shortcuts.

    Actual native victory and ordinary Continue are still needed in game. This
    predicate models the opportunity, not a client receipt or equipped Master.
    """
    if world is not None:
        goal_value = getattr(getattr(world.options, "goal", None), "value", Goal.option_dark_mind)
        dm_gate = _dimension_mirror_gate_rule(world, goal_value)(state)
    else:
        dm_gate = _has_all_shards(state, player)
    return (dm_gate
            and state.can_reach_region(format_region_label(_DMK_EVENT_REGION), player)
            and state.has(_DMK_DIMENSION_MIRROR_EVENT, player))


def install_central_return_rule(world: KirbyAmWorld) -> None:
    """Gate ``CENTRAL_RETURN_EVENT`` on ``can_complete_dark_mind_sequence``."""
    from .master_source import CENTRAL_RETURN_EVENT

    # Missing declared event is a schema defect, not an optional goal.
    event = world.multiworld.get_location(CENTRAL_RETURN_EVENT, world.player)
    set_rule(event, lambda state: can_complete_dark_mind_sequence(state, world.player, world=world))


def _allow_pending_ability_gate(_state: CollectionState, _player: int, _gate_name: str) -> bool:
    return True


def _legacy_gate_rule(state: CollectionState, player: int, *, name: str) -> bool:
    # The catalog describes provider possibilities, not access to an equipped copy.
    # Source-backed route overlays, not these aliases, enforce reviewed witnesses.
    return _allow_pending_ability_gate(state, player, name)


ABILITY_GATE_RULES = {name: partial(_legacy_gate_rule, name=name)
                      for name in _ABILITY_GATE_PLACEHOLDER_SOURCES}
_ROOM_ABILITY_GATE_RULES = {alias: ABILITY_GATE_RULES[canonical]
                            for alias, canonical in _ROOM_ABILITY_GATE_ALIASES.items()}


def normal_movement_satisfies_requirement(requirement) -> bool:
    """Recognize existing Boolean Normal alternatives without invoking ability gates.

    This proves only the authored compact requirement, not physical geometry,
    equipment carry, or a separately installed traversal target.
    """
    if requirement is None:
        return True
    if isinstance(requirement, str):
        return requirement in _NORMAL_MOVEMENT_REQUIREMENTS
    if isinstance(requirement, dict) and len(requirement) == 1:
        operator, operands = next(iter(requirement.items()))
        if isinstance(operands, list):
            if operator == "all":
                return all(normal_movement_satisfies_requirement(item) for item in operands)
            if operator == "any":
                return any(normal_movement_satisfies_requirement(item) for item in operands)
    return False


def evaluate_room_logic_requirement(
    requirement,
    state: CollectionState,
    player: int,
    *,
    combine_area_keys_hub: bool = False,
) -> bool:
    """Evaluate the compact condition values used by room exits and locations.

    Normal movement needs no Copy Ability acquisition. Other ability-related
    tokens intentionally retain the existing permissive behavior
    until their source-backed predicates are finalized. Every lever token
    requires its matching Lever Wall progression item, not a physical event.
    """
    from .area_keys import effective_hub_connection_item_label

    if requirement is None:
        return True
    if isinstance(requirement, str):
        if requirement in _NORMAL_MOVEMENT_REQUIREMENTS:
            return True
        if requirement in _ROOM_LEVER_WALL_ITEMS:
            return state.has(_ROOM_LEVER_WALL_ITEMS[requirement], player)
        if requirement in _ROOM_ABILITY_GATE_RULES:
            return _ROOM_ABILITY_GATE_RULES[requirement](state, player)
        if requirement in _PENDING_ROOM_ABILITY_REQUIREMENTS:
            return _allow_pending_ability_gate(state, player, requirement)
        raise ValueError(f"Unknown KirbyAM room logic requirement token: {requirement!r}")
    if isinstance(requirement, dict) and len(requirement) == 1:
        operator, operands = next(iter(requirement.items()))
        if operator == "item" and isinstance(operands, str) and operands:
            return state.has(
                effective_hub_connection_item_label(operands, combined=combine_area_keys_hub),
                player,
            )
        if isinstance(operands, list):
            if operator == "all":
                return all(
                    evaluate_room_logic_requirement(
                        item, state, player, combine_area_keys_hub=combine_area_keys_hub,
                    )
                    for item in operands
                )
            if operator == "any":
                # A declared Normal alternative must not consult an unrelated
                # pending equipment branch just because it appears first.
                return (
                    normal_movement_satisfies_requirement(requirement)
                    or any(
                        evaluate_room_logic_requirement(
                            item, state, player, combine_area_keys_hub=combine_area_keys_hub,
                        )
                        for item in operands
                    )
                )
    raise TypeError(f"Invalid KirbyAM room logic requirement: {requirement!r}")


def _requirement_contains_token(requirement, token: str) -> bool:
    if requirement == token or (isinstance(requirement, str)
                                and _ROOM_ABILITY_GATE_ALIASES.get(requirement) == token):
        return True
    if isinstance(requirement, dict):
        return any(
            _requirement_contains_token(operand, token)
            for operands in requirement.values()
            if isinstance(operands, list)
            for operand in operands
        )
    return False


def get_stake_breaking_abilities() -> tuple[str, ...]:
    """Return the reusable hammer peg/stake ability group in deterministic order."""
    return tuple(sorted(_ABILITY_GATE_PLACEHOLDER_SOURCES[_STAKE_TRANSITION_GATE_NAME]))


def get_stake_gated_transition_entrance_names() -> tuple[str, ...]:
    """List directed graph edges whose canonical requirement mentions the stake gate."""
    return tuple(sorted(
        format_entrance_label(source, destination)
        for source, region in data.regions.items()
        for destination, requirement in region.exit_requirements.items()
        if _requirement_contains_token(requirement, _STAKE_TRANSITION_GATE_NAME)
    ))


def _compile_goal_requirements(world: KirbyAmWorld, goal_value: int):
    player = world.player
    label, clauses = _GOAL_LOGIC[goal_value]
    compiled = []
    for kind, argument in clauses:
        if kind == "all_shards":
            compiled.append(lambda state: _has_all_shards(state, player))
        elif kind == "dark_mind_prerequisite_event":
            compiled.append(lambda state: state.has(_DMK_DIMENSION_MIRROR_EVENT, player))
        elif kind == "completion_items":
            required_items = required_completion_items(
                combined_area_keys_hub=bool(
                    getattr(world, "_combine_area_keys_and_hub_connections_enabled", lambda: False)()
                )
            )
            compiled.append(
                lambda state, items=required_items: all(state.has(item.label, player) for item in items)
            )
        elif kind == "completion_rooms":
            compiled.append(lambda state: all(any(state.can_reach_region(format_region_label(region), player)
                                                  for region in regions)
                                              for regions in ROOM_REGIONS))
        elif kind == "completion_checks":
            compiled.append(lambda state: all(state.can_reach_location(data.locations[key].label, player)
                                              for key in PHYSICAL_KEYS))
        elif kind == "reachable_bosses":
            count = getattr(world.options, argument).value if isinstance(argument, str) else argument
            if count == 1:
                compiled.append(lambda state: any(_boss_reachable(state, boss, player)
                                                  for boss in _BOSS_DEFEAT_LOCATION_LABELS))
            else:
                compiled.append(lambda state, required=count: sum(_boss_reachable(state, boss, player)
                                                                  for boss in _BOSS_DEFEAT_LOCATION_LABELS)
                                >= required)
        elif kind == "reachable_goal_games":
            count = getattr(world.options, argument).value if isinstance(argument, str) else argument
            compiled.append(lambda state, required=count: sum(state.can_reach_location(game, player)
                                                              for game in _GOAL_GAME_LOCATION_LABELS)
                            >= required)
        elif kind == "configured_boss":
            key = getattr(world, "_resolved_configured_area_boss_goal_key", None)
            target = data.locations.get(key) if isinstance(key, str) else None
            if target is None or target.category != LocationCategory.BOSS_DEFEAT:
                raise ValueError(f"[P{player}] Configured area-boss goal target was not resolved "
                                 f"for goal location {label!r}")
            compiled.append(lambda state, boss=target.label: _boss_reachable(state, boss, player))
        else:
            raise ValueError(f"Uncompiled Kirby goal requirement: {kind!r}")
    if area_boss_dark_mind_mode(goal_value, _require_dark_mind_option(world)):
        compiled.append(lambda state: state.has(_DMK_DIMENSION_MIRROR_EVENT, player))
    return lambda state: all(pred(state) for pred in compiled)


def apply_area_key_rules(world: KirbyAmWorld) -> None:
    """Install directional destination Area Key gates (vanilla or post-ER live)."""
    from .area_keys import AREA_KEY_LABEL_BY_AREA_ID, area_key_entrance_area_ids_for_world

    area_keys_option = getattr(world.options, "area_keys", None)
    area_keys_value = getattr(area_keys_option, "value", area_keys_option)
    if area_keys_value is not None and not bool(area_keys_value):
        return

    area_key_gates = area_key_entrance_area_ids_for_world(world)
    if not area_key_gates:
        raise ValueError("Area Key entrance contract is empty; refusing to generate an ungated world")

    applied_area_key_gates = 0
    for entrance_name, destination_area_id in area_key_gates.items():
        try:
            entrance = world.multiworld.get_entrance(entrance_name, world.player)
        except KeyError as exc:
            raise ValueError(
                f"[P{world.player}] Canonical Area Key entrance {entrance_name!r} "
                "was not created; refusing to generate a partially gated world"
            ) from exc

        area_key_label = AREA_KEY_LABEL_BY_AREA_ID[destination_area_id]
        add_rule(
            entrance,
            lambda state, required_key=area_key_label: state.has(required_key, world.player),
        )
        applied_area_key_gates += 1

    logger.debug(
        "[P%s] Applied %s directed Area-Key entrance rule(s)",
        world.player,
        applied_area_key_gates,
    )


def set_base_rules(world: KirbyAmWorld) -> None:  # noqa: C901
    """Install static base completion, gate, and room-edge rules before entrance randomization."""
    # Completion condition
    selected_goal = require_supported_goal(world.options.goal.value)
    goal_label = _GOAL_LOCATION_LABELS[selected_goal]
    logger.debug("[P%s] Goal mode %s: require %s", world.player, selected_goal, goal_label)
    bosses_are_events = area_boss_dark_mind_mode(selected_goal, _require_dark_mind_option(world))
    shard_gate_rule = _dimension_mirror_gate_rule(world, selected_goal)

    # Forbid random placement of Mirror Shards on fillable BOSS_DEFEAT checks
    # so vanilla boss shard locking stays unambiguous.
    item_name_groups = getattr(world, "item_name_groups", {})
    shard_items = resolve_item_group(item_name_groups, "Shards", default=_SHARD_ITEM_LABELS)
    get_locations = getattr(world.multiworld, "get_locations", None)
    if callable(get_locations):
        for location in get_locations(world.player):
            if getattr(location, "address", None) is None:
                continue
            key = getattr(location, "key", None)
            if key is None:
                continue
            loc_meta = data.locations.get(key)
            if loc_meta is None or loc_meta.category != LocationCategory.BOSS_DEFEAT:
                continue
            forbid_items_for_player(location, shard_items, world.player)

    # Every current goal is represented by a locked event location. The access
    # rule below determines when that event can be collected; completion itself
    # consistently requires the selected goal event item.
    world.multiworld.completion_condition[world.player] = (
        lambda state, required_goal=goal_label: state.has(required_goal, world.player)
    )

    from .starting_mirror import STARTING_MIRROR_ENTRANCE, STARTING_MIRROR_ITEM, random_starting_mirror_enabled
    if random_starting_mirror_enabled(world):
        entrance = world.multiworld.get_entrance(STARTING_MIRROR_ENTRANCE, world.player)
        add_rule(entrance, lambda state: state.has(STARTING_MIRROR_ITEM, world.player))

    # Gate every ingress into the Dimension Mirror on either the 8 Mirror Shards
    # or the Area Boss objective (when require_dark_mind is active).
    dimension_mirror_gates = dimension_mirror_entrance_names()
    if not dimension_mirror_gates:
        raise ValueError(
            "Dimension Mirror entrance contract is empty; refusing to generate without shard gates"
        )

    applied_dimension_mirror_gates = 0
    for entrance_name in dimension_mirror_gates:
        try:
            entrance = world.multiworld.get_entrance(entrance_name, world.player)
        except KeyError as exc:
            raise ValueError(
                f"[P{world.player}] Canonical Dimension Mirror entrance {entrance_name!r} "
                "was not created; refusing to generate without every shard gate"
            ) from exc
        add_rule(entrance, shard_gate_rule)
        if bosses_are_events:
            # Area Boss events live in boss parent regions; register indirect links
            # so AP re-evaluates Dimension Mirror access when a boss becomes reachable.
            for boss_region_name in _BOSS_PARENT_REGIONS:
                world.multiworld.register_indirect_condition(
                    world.multiworld.get_region(boss_region_name, world.player),
                    entrance,
                )
        applied_dimension_mirror_gates += 1

    logger.debug(
        "[P%s] Applied %s Dimension Mirror shard gate(s)",
        world.player,
        applied_dimension_mirror_gates,
    )

    # Apply compact room-edge and location requirements after region creation.
    # For overlaid surfaces, strip legacy/pending ability tokens while keeping
    # orthogonal Lever Wall and Hub Connection terms intact before add_rule.
    from .traversal_rules import matching_entrances
    combine_area_keys_hub = bool(
        getattr(world, "_combine_area_keys_and_hub_connections_enabled", lambda: False)()
    )
    overlaid_surfaces = (_overlaid_surface_identities()
                         if isinstance(getattr(world, "_enemy_copy_ability_policy", None), dict)
                         else frozenset())
    applied_room_requirements = 0
    for source_name, region_data in data.regions.items():
        for destination_name, requirement in region_data.exit_requirements.items():
            if (source_name, "exit", destination_name) in overlaid_surfaces:
                requirement = _strip_overlaid_ability_tokens(requirement)
                if requirement is None:
                    continue
            requirement_entrance_name = format_entrance_label(source_name, destination_name)
            try:
                entrances = matching_entrances(world, source_name, destination_name)
                for requirement_entrance in entrances:
                    add_rule(
                        requirement_entrance,
                        lambda state, required=requirement, combined=combine_area_keys_hub: (
                            evaluate_room_logic_requirement(
                                required,
                                state,
                                world.player,
                                combine_area_keys_hub=combined,
                            )
                        ),
                    )
                    applied_room_requirements += 1
            except KeyError:
                logger.debug(
                    "[P%s] Required room entrance %r not found; skipping",
                    world.player,
                    requirement_entrance_name,
                )

        for location_key, requirement in region_data.location_requirements.items():
            if (source_name, "location", location_key) in overlaid_surfaces:
                requirement = _strip_overlaid_ability_tokens(requirement)
                if requirement is None:
                    continue
            location_data = data.locations[location_key]
            try:
                required_location = world.multiworld.get_location(location_data.label, world.player)
                set_rule(
                    required_location,
                    lambda state, required=requirement, combined=combine_area_keys_hub: (
                        evaluate_room_logic_requirement(
                            required,
                            state,
                            world.player,
                            combine_area_keys_hub=combined,
                        )
                    ),
                )
                applied_room_requirements += 1
            except KeyError:
                logger.debug(
                    "[P%s] Required room location %r not found; skipping",
                    world.player,
                    location_data.label,
                )

    logger.debug(
        "[P%s] Applied %s compact room logic requirement(s)",
        world.player,
        applied_room_requirements,
    )

    # Install source-backed traversal overlays in fixed order (Phone switch
    # alternatives are folded inside install_extra_traversal_rules).
    install_central_return_rule(world)

    for goal_location_name in _GOAL_LOCATION_LABELS.values():
        try:
            goal_location = world.multiworld.get_location(goal_location_name, world.player)

            # Non-selected goal locations remain as inert runtime events and
            # must not gate accessibility for seeds using a different goal mode.
            if goal_location_name != goal_label:
                set_rule(goal_location, lambda _state: True)
                continue

            set_rule(goal_location, _compile_goal_requirements(world, selected_goal))
        except KeyError:
            logger.warning(
                "[P%s] Goal location %s not found; goal-specific rule was not applied",
                world.player,
                goal_location_name,
            )


def set_post_er_rules(world: KirbyAmWorld) -> None:
    """Install destination-dependent Area Keys and traversal/phone witness rules."""
    apply_area_key_rules(world)

    from .mini_traversal import install_mini_rules
    install_mini_rules(world)
    from .peg_traversal import install_peg_rules
    install_peg_rules(world)
    from .wheel_traversal import install_wheel_rules
    install_wheel_rules(world)
    from .traversal_rules import install_extra_traversal_rules
    install_extra_traversal_rules(world)
    from .phone_traversal import install_phone_rules
    install_phone_rules(world)
    from .item_sanity import install_ground_item_rules
    install_ground_item_rules(world)


def set_rules(world: KirbyAmWorld) -> None:
    set_base_rules(world)
    opt = getattr(getattr(world, "options", None), "experimental_room_transition_randomization", None)
    if getattr(opt, "value", 0) == 0:
        set_post_er_rules(world)
