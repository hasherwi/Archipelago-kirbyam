"""Structured logging utilities for KirbyAM generation."""

import json
import logging
from time import perf_counter
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from Options import Option, OptionError

# Get or create logger for Kirby & The Amazing Mirror
logger = logging.getLogger("Kirby & The Amazing Mirror")

TERMINAL_REJECTION = "KirbyAM terminal generation rejection: "
TERMINAL_REJECTION_SCHEMA = 1


class GenerationStageLogger:
    """Context manager for logging individual generation stages."""

    def __init__(self, stage_name: str, player: int, player_name: str):
        """Initialize stage logger."""
        self.stage_name = stage_name
        self.player = player
        self.player_name = player_name
        self.start_time: Optional[float] = None

    def __enter__(self) -> "GenerationStageLogger":
        """Log stage start."""
        self.start_time = perf_counter()
        logger.info(
            f"[P{self.player}] Generation stage: {self.stage_name} (player: {self.player_name})"
        )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Log stage completion."""
        if self.start_time is None:
            return

        elapsed = perf_counter() - self.start_time

        if exc_type is not None:
            # For these reviewed failures the source-planning guard emits proof
            # and the caller logs the authoritative terminal traceback. Do not
            # emit a second traceback that a reader must match against this one.
            terminal_logged = getattr(exc_val, "_kirby_terminal_logged", False)
            logger.error(
                f"[P{self.player}] Generation stage '{self.stage_name}' failed after {elapsed:.2f}s: "
                f"{exc_type.__name__}: {exc_val}",
                exc_info=None if terminal_logged else (exc_type, exc_val, exc_tb),
            )
        else:
            logger.info(
                f"[P{self.player}] Generation stage '{self.stage_name}' completed in {elapsed:.2f}s"
            )


@contextmanager
def generation_stage(
    stage_name: str, player: int, player_name: str
) -> Iterator[GenerationStageLogger]:
    """
    Context manager to log generation stage execution.

    Usage:
        with generation_stage("create_items", self.player, self.player_name):
            # do work
            logger.debug("Item created: Shard_1")
    """
    stage_logger = GenerationStageLogger(stage_name, player, player_name)
    with stage_logger:
        yield stage_logger


def _rolled_option_value(value: Any) -> Any:
    if isinstance(value, Option):
        return _rolled_option_value(value.value)
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, dict):
        return {key: _rolled_option_value(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rolled_option_value(entry) for entry in value]
    return value


def log_rolled_options(world) -> None:
    """Emit a single-line JSON snapshot of rolled Option values before generation mutates state."""
    # The fuzzer uses this independently of the terminal rejection proof.
    # Emit before Kirby changes resolved player options for runtime generation.
    options = {
        name: _rolled_option_value(option)
        for name, option in vars(world.options).items()
        if isinstance(option, Option)
    }
    options["game"] = world.game
    logger.info(
        "P%s Rolled options (%s/%s): %s",
        world.player, world.player_name, world.game,
        json.dumps(options, sort_keys=True, ensure_ascii=True, default=str),
    )


def log_generation_start(player: int, player_name: str, options: dict) -> None:
    """Log the start of world generation."""
    logger.info(f"[P{player}] === KirbyAM Generation Start ===")
    logger.info(f"[P{player}] Player: {player_name}")
    logger.info(f"[P{player}] Options: goal={options.get('goal')}, shards={options.get('shards')}")


def log_generation_complete(player: int, player_name: str, elapsed: float) -> None:
    """Log successful generation completion."""
    logger.info(f"[P{player}] === KirbyAM Generation Complete for player {player_name} ===")
    logger.info(f"[P{player}] Total generation time: {elapsed:.2f}s")


def log_generation_error(player: int, player_name: str, error: str) -> None:
    """Log generation error."""
    logger.error(f"[P{player}] === KirbyAM Generation Failed for player {player_name} ===")
    logger.error(f"[P{player}] Error for player {player_name}: {error}")


def log_regions_created(player: int, region_count: int, item_count: int) -> None:
    """Log created region count and fillable location count."""
    logger.info(f"[P{player}] Created {region_count} regions with {item_count} fillable locations")


def log_items_created(player: int, item_count: int, shard_count: int, other_count: int) -> None:
    """Log item pool creation."""
    logger.info(f"[P{player}] Item pool created: {item_count} randomized items")
    logger.debug(f"[P{player}]   - Shards: {shard_count}")
    logger.debug(f"[P{player}]   - Other items: {other_count}")


def log_rules_set(player: int, rule_count: int) -> None:
    """Log rule setting."""
    logger.info(f"[P{player}] Progression rules established: {rule_count} rules defined")


def log_patch_created(player: int, patch_file: str, size: int) -> None:
    """Log patch file creation."""
    logger.info(f"[P{player}] Patch file created: {patch_file} ({size} bytes)")


def log_slot_data(player: int, slot_data: dict) -> None:
    """Log slot data."""
    logger.debug(f"[P{player}] Slot data: {slot_data}")


_DIAGNOSTIC_OPTIONS = (
    "ability_randomization_mode", "ability_randomization_no_ability_weight",
    "ability_randomization_statues", "ability_randomization_minibosses",
    "ability_randomization_boss_spawns", "ability_randomization_passive_enemies",
    "ability_gating", "advanced_logic", "area_keys", "accessibility", "goal", "room_sanity",
    "minimum_health", "maximum_health", "enemy_health_multiplier",
)
GENERATION_DIAGNOSTIC = "KirbyAM generation diagnostic: "


def log_generation_diagnostic(world, kind: str, **evidence) -> None:
    """Emit a structured JSON generation diagnostic with rolled profile context."""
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


def log_terminal_rejection(world, stage: str, kind: str, **evidence) -> None:
    """Log proof only where generation will actually propagate this rejection."""
    logger.info(TERMINAL_REJECTION + "%s", json.dumps({
        "schema": TERMINAL_REJECTION_SCHEMA,
        "stage": stage,
        "kind": kind,
        "player": world.player,
        "seed": getattr(world.multiworld, "seed", None),
        "evidence": evidence,
    }, sort_keys=True, separators=(",", ":")))


@contextmanager
def log_option_validation_rejections(world) -> Iterator[None]:
    """Log structured diagnostics and terminal rejection proofs on OptionError."""
    try:
        yield
    except OptionError as error:
        unsupported_profile = getattr(error, "_kirby_unsupported_options", False)
        reason = "full_completion_live_random_no_ability" if unsupported_profile else "invalid_option_value"
        log_generation_diagnostic(world, "invalid_settings", stage="option_validation", reason=reason)
        if unsupported_profile:
            log_terminal_rejection(world, "option_validation", reason)
        raise


def source_planning_failure(error: ValueError, kind: str, **evidence) -> ValueError:
    """Attach structured source-planning failure metadata to *error* before re-raising."""
    # Preserve the original class, text and traceback for callers. The world
    # that owns generation adds the exact rolled options to this evidence.
    setattr(error, "_kirby_source_planning", (kind, evidence))
    return error


@contextmanager
def log_source_planning_failures(world) -> Iterator[None]:
    """Emit structured diagnostics and terminal proofs for tagged source-planning ValueErrors."""
    try:
        yield
    except ValueError as error:
        planning = getattr(error, "_kirby_source_planning", None)
        if planning is not None:
            kind, evidence = planning
            log_generation_diagnostic(world, kind, stage="source_planning", **evidence)
            if kind == "reviewed_roster_shortage":
                log_terminal_rejection(world, "source_planning", kind,
                                       source_policy=world._enemy_copy_ability_policy,
                                       shortage=evidence["roster_shortage"])
                setattr(error, "_kirby_terminal_logged", True)
            elif kind in {"room16_live_random_unsupported", "room16_shuffled_no_ability"}:
                log_terminal_rejection(world, "source_planning", kind, **evidence)
                setattr(error, "_kirby_terminal_logged", True)
        raise
