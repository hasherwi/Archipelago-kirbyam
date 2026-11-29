"""Failure-only source and final accessibility diagnostics."""

from contextlib import contextmanager
import json
from typing import Iterator

from .generation_logging import logger


_DIAGNOSTIC_OPTIONS = (
    "ability_randomization_mode", "ability_randomization_no_ability_weight",
    "ability_randomization_statues", "ability_randomization_minibosses",
    "ability_randomization_boss_spawns", "ability_randomization_passive_enemies",
    "ability_gating", "advanced_logic", "area_keys", "accessibility", "goal", "room_sanity",
)
GENERATION_DIAGNOSTIC = "KirbyAM generation diagnostic: "


def log_generation_diagnostic(world, kind: str, **evidence) -> None:
    # Emit a separate line so existing validation messages and fuzz signatures
    # remain intact. Do not infer a configuration from generic failure text.
    options = getattr(world, "options", None)
    profile = {}
    for name in _DIAGNOSTIC_OPTIONS:
        value = getattr(getattr(options, name, None), "value", None)
        if type(value) in (bool, int, str):
            profile[name] = value
    policy = getattr(world, "_enemy_copy_ability_policy", None)
    logger.info(GENERATION_DIAGNOSTIC + "%s", json.dumps({
        "schema": 1, "kind": kind, "player": world.player,
        "seed": getattr(world.multiworld, "seed", None),
        "source_policy_seed": policy.get("seed") if isinstance(policy, dict) else None,
        "profile": profile, **evidence,
    }, sort_keys=True, separators=(",", ":")))


def source_planning_failure(error: ValueError, kind: str, **evidence) -> ValueError:
    # Preserve the original class, text and traceback for callers. The world
    # that owns generation adds the exact rolled options to this evidence.
    setattr(error, "_kirby_source_planning", (kind, evidence))
    return error


@contextmanager
def log_source_planning_failures(world) -> Iterator[None]:
    try:
        yield
    except ValueError as error:
        planning = getattr(error, "_kirby_source_planning", None)
        if planning is not None:
            kind, evidence = planning
            log_generation_diagnostic(world, kind, stage="source_planning", **evidence)
        raise
