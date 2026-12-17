"""Validate the goal catalog once and expose generation and reporting views."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .data import LocationCategory, data, load_json_data
from .options import ConfiguredAreaBoss, Goal, RequiredAreaBosses, RequiredGoalRooms

GoalClause = tuple[str, int | str | None]

_AREA_BOSS_LOCATIONS = {
    key: loc for key, loc in data.locations.items() if loc.category == LocationCategory.BOSS_DEFEAT
}
BOSS_DEFEAT_LOCATION_LABELS = tuple(
    loc.label for loc in sorted(_AREA_BOSS_LOCATIONS.values(), key=lambda loc: loc.location_id)
)
BOSS_DEFEAT_LOCATION_IDS = frozenset(loc.location_id for loc in _AREA_BOSS_LOCATIONS.values())
_GOAL_GAME_LOCATIONS = {
    key: loc for key, loc in data.locations.items() if loc.category == LocationCategory.GOAL_GAME
}
GOAL_GAME_LOCATION_LABELS = tuple(
    loc.label for loc in sorted(_GOAL_GAME_LOCATIONS.values(), key=lambda loc: loc.location_id)
)
GOAL_GAME_LOCATION_IDS = frozenset(loc.location_id for loc in _GOAL_GAME_LOCATIONS.values())
_SIMPLE_REQUIREMENTS = frozenset({
    "all_shards", "dark_mind_prerequisite_event", "configured_boss",
    "completion_items", "completion_rooms", "completion_checks",
})


@dataclass(frozen=True)
class GoalDefinition:
    """Authored logic clauses and reported location ID for one goal mode."""

    label: str
    clauses: tuple[GoalClause, ...]
    location_id: int


@dataclass(frozen=True)
class AreaBossTarget:
    """Location key and display name for one selectable ConfiguredAreaBoss target."""

    location_key: str
    name: str


@dataclass(frozen=True)
class GoalCatalog:
    """Validated read-only catalog of goal modes, Dark Mind event, and area bosses."""

    modes: Mapping[int, GoalDefinition]
    dark_mind_event: str
    dark_mind_event_region: str
    retired_slot_option: int
    area_boss_targets: Mapping[int, AreaBossTarget]

    def reporting_ids(self) -> dict[int, int]:
        """Return a fresh ``goal_option -> location_id`` mapping for client reporting."""
        return {mode: goal.location_id for mode, goal in self.modes.items() if goal.location_id is not None}


def _parse_goal_clauses(name: str, requirements: object) -> tuple[GoalClause, ...]:
    if not isinstance(requirements, list) or not requirements:
        raise ValueError(f"Kirby goal must declare requirements: {name}")
    clauses: list[GoalClause] = []
    for requirement in requirements:
        if isinstance(requirement, str) and requirement in _SIMPLE_REQUIREMENTS:
            clauses.append((requirement, None))
            continue
        if isinstance(requirement, dict) and len(requirement) == 1:
            field, count = next(iter(requirement.items()))
            max_by_field = {
                "reachable_bosses": (len(BOSS_DEFEAT_LOCATION_LABELS), "required_area_bosses"),
                "reachable_goal_games": (len(GOAL_GAME_LOCATION_LABELS), "required_goal_rooms"),
            }
            if field in max_by_field:
                max_count, option_name = max_by_field[field]
                if (type(count) is int and 1 <= count <= max_count) or count == {"option": option_name}:
                    clauses.append((field, option_name if isinstance(count, dict) else count))
                    continue
        raise ValueError(f"Unknown or invalid Kirby goal requirement: {requirement!r}")
    return tuple(clauses)


def _parse_area_boss_targets(targets: object) -> dict[int, AreaBossTarget]:
    if not isinstance(targets, dict) or targets.keys() != set(ConfiguredAreaBoss.name_lookup.values()):
        raise ValueError("Kirby goal logic must declare every configured area boss")
    area_bosses: dict[int, AreaBossTarget] = {}
    for value, option_name in ConfiguredAreaBoss.name_lookup.items():
        row = targets[option_name]
        if not isinstance(row, dict) or row.keys() != {"location", "name"}:
            raise ValueError(f"Invalid Kirby area boss declaration: {option_name}")
        key, name = row["location"], row["name"]
        if not isinstance(key, str) or key not in _AREA_BOSS_LOCATIONS or not isinstance(name, str) or not name.strip():
            raise ValueError(f"Invalid Kirby area boss target: {option_name}")
        area_bosses[value] = AreaBossTarget(key, name)
    if ({boss.location_key for boss in area_bosses.values()} != _AREA_BOSS_LOCATIONS.keys()
            or len({boss.name for boss in area_bosses.values()}) != len(area_bosses)):
        raise ValueError("Kirby area boss targets must uniquely cover the area boss locations")
    return area_bosses


def parse_goal_catalog(payload: object) -> GoalCatalog:
    """Validate raw ``goal_logic.json`` data and build the immutable ``GoalCatalog``."""
    if not isinstance(payload, dict) or type(payload.get("schema")) is not int or payload["schema"] != 1:
        raise ValueError("Unsupported Kirby goal logic schema")
    goals = payload.get("goals")
    if not isinstance(goals, dict) or goals.keys() != set(Goal.name_lookup.values()):
        raise ValueError("Kirby goal logic must declare every supported mode")
    if set(payload) != {
        "schema", "goals", "dark_mind_prerequisite_event", "retired_goal", "area_boss_targets",
    }:
        raise ValueError("Unexpected field in Kirby goal catalog")
    event = payload.get("dark_mind_prerequisite_event")
    event_regions = [region.name for region in data.regions.values()
                     if any(item.name == event for item in region.events)]
    if not isinstance(event, str) or len(event_regions) != 1:
        raise ValueError("Dark Mind prerequisite must name a unique region event")

    area_bosses = _parse_area_boss_targets(payload["area_boss_targets"])

    modes: dict[int, GoalDefinition] = {}
    for mode, name in Goal.name_lookup.items():
        row = goals[name]
        if not isinstance(row, dict) or set(row) != {"goal_location", "all_of"}:
            raise ValueError(f"Invalid Kirby goal declaration: {name}")
        key = row["goal_location"]
        loc = data.locations.get(key) if isinstance(key, str) else None
        if loc is None or loc.category != LocationCategory.GOAL or type(loc.location_id) is not int:
            raise ValueError(f"Kirby goal declaration must name a goal location: {name}")
        modes[mode] = GoalDefinition(loc.label, _parse_goal_clauses(name, row["all_of"]), loc.location_id)

    labels = {goal.label for goal in modes.values()}
    ids = [goal.location_id for goal in modes.values()]
    if len(labels) != len(modes) or len(set(ids)) != len(ids):
        raise ValueError("Kirby goal modes must bind distinct goal locations")

    # Retain the old protocol identity for rejection, never for reporting.
    retired = payload.get("retired_goal")
    if not isinstance(retired, dict) or set(retired) != {"slot_option", "goal_location"}:
        raise ValueError("Invalid Kirby retired goal reservation")
    mode, key = retired["slot_option"], retired["goal_location"]
    loc = data.locations.get(key) if isinstance(key, str) else None
    if (type(mode) is not int or mode in modes or loc is None or loc.category != LocationCategory.GOAL
            or type(loc.location_id) is not int or loc.location_id in ids):
        raise ValueError(f"Invalid Kirby retired goal reservation: {mode!r} → {key!r}")
    return GoalCatalog(MappingProxyType(modes), event, event_regions[0], mode, MappingProxyType(area_bosses))


GOAL_CATALOG = parse_goal_catalog(load_json_data("goal_logic.json"))
LEGACY_HIDDEN_BOSS_GOAL_OPTION = GOAL_CATALOG.retired_slot_option
AREA_BOSS_NAMES = MappingProxyType({boss.location_key: boss.name for boss in GOAL_CATALOG.area_boss_targets.values()})
CONFIGURED_AREA_BOSS_KEY = "goal_configured_area_boss_key"


def configured_area_boss_target(value: object) -> AreaBossTarget | None:
    """Resolve a ``ConfiguredAreaBoss`` option integer to its ``AreaBossTarget``."""
    return GOAL_CATALOG.area_boss_targets.get(value) if type(value) is int else None


def configured_area_boss_key(slot_data: Mapping[str, object]) -> str | None:
    """Extract and validate the configured area boss location key from *slot_data*."""
    key = slot_data.get(CONFIGURED_AREA_BOSS_KEY)
    return key if isinstance(key, str) and key in AREA_BOSS_NAMES else None


def required_area_boss_count(slot_data: Mapping[str, object]) -> int | None:
    """Extract and range-check ``required_area_bosses`` from *slot_data*."""
    count = slot_data.get("required_area_bosses")
    if type(count) is int and RequiredAreaBosses.range_start <= count <= RequiredAreaBosses.range_end:
        return count
    return None


def required_goal_room_count(slot_data: Mapping[str, object]) -> int | None:
    """Extract and range-check ``required_goal_rooms`` from *slot_data*."""
    count = slot_data.get("required_goal_rooms")
    if type(count) is int and RequiredGoalRooms.range_start <= count <= RequiredGoalRooms.range_end:
        return count
    return None


def validate_tracker_goal_binding(slot_data: Mapping[str, object], options: Mapping[str, object]) -> None:
    """Tracker rebuilds rules from options; the live client reads the public fields."""
    goal = slot_data.get("goal")
    tracker_goal = options.get("goal")
    if type(goal) is not int or goal not in GOAL_CATALOG.modes or type(tracker_goal) is not int or tracker_goal != goal:
        raise ValueError("Invalid Kirby tracker goal: it must match the slot goal.")
    if goal == Goal.option_defeat_area_boss:
        target = configured_area_boss_target(slot_data.get("configured_area_boss"))
        tracker_target = configured_area_boss_target(options.get("configured_area_boss"))
        if target is None or target != tracker_target or target.location_key != configured_area_boss_key(slot_data):
            raise ValueError("Invalid Kirby tracker configured area boss: the option and target must match the slot.")
    if goal == Goal.option_defeat_area_boss_count:
        count = required_area_boss_count(slot_data)
        if count is None or count != required_area_boss_count(options):
            raise ValueError("Invalid Kirby tracker required area boss count: it must match the slot.")
    if goal == Goal.option_clear_goal_rooms:
        count = required_goal_room_count(slot_data)
        if count is None or count != required_goal_room_count(options):
            raise ValueError("Invalid Kirby tracker required goal room count: it must match the slot.")


def goal_location_ids_by_option() -> dict[int, int]:
    """Return an independent mapping for each client instance."""
    return GOAL_CATALOG.reporting_ids()
