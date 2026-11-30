"""Validate the goal catalog once and expose generation and reporting views."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from .capture_the_flag import GOAL_EVENT as FLAG_GOAL_EVENT
from .data import LocationCategory, data, load_json_data
from .options import Goal

GoalClause = tuple[str, int | str | None]

BOSS_DEFEAT_LOCATION_LABELS = tuple(
    loc.label for loc in sorted(data.locations.values(), key=lambda loc: loc.location_id)
    if loc.category == LocationCategory.BOSS_DEFEAT
)
_SIMPLE_REQUIREMENTS = frozenset({
    "all_shards", "dark_mind_prerequisite_event", "configured_boss",
    "completion_items", "completion_rooms", "completion_checks",
})


@dataclass(frozen=True)
class GoalDefinition:
    label: str
    clauses: tuple[GoalClause, ...]
    location_id: int | None  # Capture the Flag selects its check per seed.


@dataclass(frozen=True)
class GoalCatalog:
    modes: Mapping[int, GoalDefinition]
    default_mode: int
    dark_mind_event: str
    dark_mind_event_region: str
    legacy_reporting_mode: int
    legacy_reporting_location_id: int

    def reporting_ids(self) -> dict[int, int]:
        ids = {mode: goal.location_id for mode, goal in self.modes.items() if goal.location_id is not None}
        ids[self.legacy_reporting_mode] = self.legacy_reporting_location_id
        return ids


def parse_goal_catalog(payload: object) -> GoalCatalog:
    if not isinstance(payload, dict) or type(payload.get("schema")) is not int or payload["schema"] != 1:
        raise ValueError("Unsupported Kirby goal logic schema")
    goals = payload.get("goals")
    if not isinstance(goals, dict) or goals.keys() != set(Goal.name_lookup.values()):
        raise ValueError("Kirby goal logic must declare every supported mode")
    default = payload.get("default_goal")
    if not isinstance(default, str) or default not in goals:
        raise ValueError("Unknown default Kirby goal")
    event = payload.get("dark_mind_prerequisite_event")
    event_regions = [region.name for region in data.regions.values()
                     if any(item.name == event for item in region.events)]
    if not isinstance(event, str) or len(event_regions) != 1:
        raise ValueError("Dark Mind prerequisite must name a unique region event")

    modes: dict[int, GoalDefinition] = {}
    for mode, name in Goal.name_lookup.items():
        row = goals[name]
        if mode == Goal.option_capture_the_flag:
            if row != {"goal_event": FLAG_GOAL_EVENT}:
                raise ValueError("Invalid Kirby Capture the Flag goal event")
            modes[mode] = GoalDefinition(FLAG_GOAL_EVENT, (), None)
            continue
        if not isinstance(row, dict) or set(row) != {"goal_location", "all_of"}:
            raise ValueError(f"Invalid Kirby goal declaration: {name}")
        key = row["goal_location"]
        loc = data.locations.get(key) if isinstance(key, str) else None
        if loc is None or loc.category != LocationCategory.GOAL or type(loc.location_id) is not int:
            raise ValueError(f"Kirby goal declaration must name a goal location: {name}")
        requirements = row["all_of"]
        if not isinstance(requirements, list) or not requirements:
            raise ValueError(f"Kirby goal must declare requirements: {name}")
        clauses: list[GoalClause] = []
        for requirement in requirements:
            if isinstance(requirement, str) and requirement in _SIMPLE_REQUIREMENTS:
                clauses.append((requirement, None))
                continue
            if isinstance(requirement, dict) and set(requirement) == {"reachable_bosses"}:
                count = requirement["reachable_bosses"]
                if type(count) is int and 1 <= count <= len(BOSS_DEFEAT_LOCATION_LABELS):
                    clauses.append(("reachable_bosses", count))
                    continue
                if count == {"option": "required_area_bosses"}:
                    clauses.append(("reachable_bosses", "required_area_bosses"))
                    continue
            raise ValueError(f"Unknown or invalid Kirby goal requirement: {requirement!r}")
        modes[mode] = GoalDefinition(loc.label, tuple(clauses), loc.location_id)

    labels = {goal.label for goal in modes.values()}
    ids = [goal.location_id for goal in modes.values() if goal.location_id is not None]
    if len(labels) != len(modes) or len(set(ids)) != len(ids):
        raise ValueError("Kirby goal modes must bind distinct goal locations")

    legacy = payload.get("legacy_reporting_only_goals")
    if (not isinstance(legacy, list) or len(legacy) != 1 or not isinstance(row := legacy[0], dict)
            or set(row) != {"slot_option", "goal_location"}):
        raise ValueError("Invalid Kirby legacy goal reporting binding")
    mode, key = row["slot_option"], row["goal_location"]
    loc = data.locations.get(key) if isinstance(key, str) else None
    if (type(mode) is not int or mode in modes or loc is None or loc.category != LocationCategory.GOAL
            or type(loc.location_id) is not int or loc.location_id in ids):
        raise ValueError(f"Invalid Kirby legacy goal reporting binding: {mode!r} → {key!r}")
    return GoalCatalog(MappingProxyType(modes), Goal.options[default], event, event_regions[0], mode, loc.location_id)


def _goal_locations(payload: object) -> dict[int, int]:
    return parse_goal_catalog(payload).reporting_ids()


GOAL_CATALOG = parse_goal_catalog(load_json_data("goal_logic.json"))
LEGACY_HIDDEN_BOSS_GOAL_OPTION = GOAL_CATALOG.legacy_reporting_mode


def goal_location_ids_by_option() -> dict[int, int]:
    """Return an independent mapping for each client instance."""
    return GOAL_CATALOG.reporting_ids()
