"""Golden snapshot tests for deterministic KirbyAM outputs (Issue #311)."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from unittest.mock import Mock

from .. import KirbyAmWorld
from ..ability_randomization import (
    ability_for_enemy_grant_event,
    ability_for_enemy_type,
    build_enemy_copy_ability_policy,
)
from ..options import AbilityRandomizationMode, KirbyAmOptions
from ..tracker import TRACKER_OPTIONS

SNAPSHOT_DIR = Path(__file__).resolve().parent / "data" / "snapshots"
UPDATE_SNAPSHOTS = os.environ.get("KIRBYAM_UPDATE_SNAPSHOTS") == "1"


def _write_or_assert_snapshot(snapshot_name: str, payload: dict[str, object]) -> None:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    snapshot_path = SNAPSHOT_DIR / snapshot_name
    actual = json.dumps(payload, indent=2, sort_keys=True) + "\n"

    if UPDATE_SNAPSHOTS:
        snapshot_path.write_text(actual, encoding="utf-8", newline="\n")

    if not snapshot_path.exists():
        raise AssertionError(
            f"Missing snapshot file: {snapshot_path}. "
            "Run with KIRBYAM_UPDATE_SNAPSHOTS=1 to generate it."
        )

    expected = snapshot_path.read_text(encoding="utf-8")
    assert actual == expected, (
        f"Snapshot mismatch for {snapshot_name}. "
        "If this behavior change is intentional, regenerate snapshots with "
        "KIRBYAM_UPDATE_SNAPSHOTS=1 and commit the updated files."
    )


def _normalize_slot_data_for_snapshot(slot_data: dict[str, object]) -> dict[str, object]:
    """Drop ability-gating fields that are intentionally data-driven from abilities.json."""
    normalized = dict(slot_data)
    # Keep the legacy fixture stable; test the new catalog contract explicitly.
    assert normalized.pop("kirby_color_catalog_version") == 4
    normalized.pop("ability_gateable_abilities", None)
    normalized.pop("ability_unlock_items", None)

    unique_items = normalized.get("unique_items")
    if isinstance(unique_items, list):
        normalized["unique_items"] = [
            item for item in unique_items
            if not (isinstance(item, str) and item.endswith(" Ability"))
        ]

    return normalized


def _build_representative_slot_data() -> dict[str, object]:
    world = KirbyAmWorld.__new__(KirbyAmWorld)

    options = Mock()
    options.configured_area_boss = Mock(value=7, current_key="master_hand_crazy_hand_pair")
    options.starting_kirby_color = Mock(value=0, current_key="pink")
    options.as_dict.return_value = {
        "goal": 0,
        "configured_area_boss": 7,
        "required_area_bosses": 3,
        "shards": 2,
        "random_starting_mirror": True,
        "no_extra_lives": False,
        "ability_gating": True,
        "gate_master_ability": False,
        "skip_to_dark_mind_eye": False,
        "enable_traps": False,
        "trap_fill_percentage": 25,
        "enemy_health_multiplier": 100,
        "minimum_health": 6,
        "maximum_health": 10,
        "death_link": True,
        "ability_randomization_mode": 1,
        "ability_randomization_boss_spawns": True,
        "ability_randomization_minibosses": False,
        "ability_randomization_passive_enemies": False,
        "ability_randomization_no_ability_weight": 55,
        "ability_randomization_statues": False,
        "room_sanity": False,
        "item_sanity": False,
        "miniboss_checks": False,
        "combine_area_keys_and_hub_connections": False,
        "ability_decay_mode": 0,
        "ability_decay_timer": 60,
        "ability_decay_transitions": 5,
    }

    # Tracker export reads resolved Option values, not only as_dict. Give the
    # legacy display fixture concrete defaults for fields it did not specify.
    for name in TRACKER_OPTIONS:
        option_type = KirbyAmOptions.type_hints[name]
        value = options.as_dict.return_value.get(name, option_type.default)
        setattr(options, name, option_type.from_any(value))

    world.options = options
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(20260322),
        AbilityRandomizationMode.option_shuffled,
        include_boss_spawns=True,
        include_minibosses=False,
        no_ability_weight=55,
    )
    return _normalize_slot_data_for_snapshot(KirbyAmWorld.fill_slot_data(world))


def _build_deterministic_mapping_artifacts() -> dict[str, object]:
    enemy_keys = [
        "WADDLE_DEE",
        "BLADE_KNIGHT",
        "HOT_HEAD",
        "SIR_KIBBLE",
        "SPARKY",
    ]

    shuffled_policy = build_enemy_copy_ability_policy(
        random.Random(20260322),
        AbilityRandomizationMode.option_shuffled,
        include_boss_spawns=False,
        include_minibosses=False,
        no_ability_weight=55,
    )
    shuffled_mapping = {
        key: ability_for_enemy_type(shuffled_policy, key)
        for key in enemy_keys
    }

    random_policy = build_enemy_copy_ability_policy(
        random.Random(20260322),
        AbilityRandomizationMode.option_completely_random,
        include_boss_spawns=True,
        include_minibosses=True,
        no_ability_weight=55,
    )
    random_mapping = {
        key: {
            str(event): ability_for_enemy_grant_event(random_policy, event, key)
            for event in (1, 2, 3)
        }
        for key in enemy_keys
    }

    return {
        "shuffled_policy": shuffled_policy,
        "shuffled_enemy_mapping": shuffled_mapping,
        "random_policy": random_policy,
        "random_enemy_event_mapping": random_mapping,
    }


def test_slot_data_snapshot_matches_golden() -> None:
    _write_or_assert_snapshot(
        "slot_data_representative.json",
        _build_representative_slot_data(),
    )


def test_generated_mapping_snapshot_matches_golden() -> None:
    _write_or_assert_snapshot(
        "enemy_mapping_seed_20260322.json",
        _build_deterministic_mapping_artifacts(),
    )
