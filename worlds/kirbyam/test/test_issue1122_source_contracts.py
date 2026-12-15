"""Regression contracts for Issue #1122 spawners, statues, readiness, and parity."""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from ..ability_randomization import build_enemy_copy_ability_policy
from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..tools.audit_ability_source_coverage import (
    DARK_MIND_TERMINAL_ROOMS,
    audit as audit_source_coverage,
    encounter_readiness,
)
from ..traversal import (
    CAPABILITY_CONSUMED_ABILITIES,
    Node,
    Position,
    ROOM_SCOPED_ATTACK_WATER_STATES,
    ROOM_SCOPED_CAPABILITIES,
    Route,
    SourcePolicy,
    ability_permission,
    reachable_positions,
)

ROOT = Path(__file__).resolve().parents[1]


def test_spawner_prototypes_and_room951_statue_contracts() -> None:
    inventory = json.loads((ROOT / "data/ability_source_inventory.json").read_text(encoding="utf-8"))
    spawners = inventory["spawner_outputs"]
    assert len(spawners) == 37
    assert all(row["configured_child_capacity"] == 1 for row in spawners)
    assert all(row["reclaims_destroyed_slots"] is False for row in spawners)
    assert Counter(row.get("logic") for row in spawners) == {"standard": 24, "advanced": 13}

    outside = [row for row in spawners if row.get("world_access", {}).get("status") == "outside_adventure"]
    adventure = [row for row in spawners if row.get("world_access", {}).get("status") != "outside_adventure"]
    assert len(outside) == 6
    assert len(adventure) == 31
    assert {row["native_room"] for row in adventure} == {121, 139, 148, 149, 202, 414, 526, 712, 823}

    statues_951 = [row for row in inventory["generated_statue_slots"] if row.get("native_room") == 951]
    assert len(statues_951) == 2
    assert {row["id"] for row in statues_951} == {
        "room:951/template:0x088D5BF8/statue-slot:0",
        "room:951/template:0x088D5BF8/statue-slot:1",
    }
    assert all(row["world_access"]["status"] == "outside_adventure" for row in statues_951)
    assert all(len(row["possible_source_keys"]) > 0 for row in statues_951)


def test_encounter_readiness_partition_and_dark_mind_terminal_isolation() -> None:
    inventory = json.loads((ROOT / "data/ability_source_inventory.json").read_text(encoding="utf-8"))
    rooms = json.loads((ROOT / "data/regions/rooms.json").read_text(encoding="utf-8"))
    enemies = json.loads((ROOT / "data/enemies.json").read_text(encoding="utf-8"))

    report = audit_source_coverage(inventory, rooms, include_references=True)
    readiness = encounter_readiness(inventory, report, enemies)
    groups = {group["category"]: group for group in readiness["priorities"]}
    counts = {category: group["count"] for category, group in groups.items()}
    assert sum(counts.values()) == 731
    assert counts == {
        "bounded_acquisition": 2,
        "linked_witness_review": 0,
        "acquisition_check": 28,
        "trigger_review": 6,
        "copy_review": 28,
        "roulette": 33,
        "normal_only": 45,
        "terminal_encounter": 409,
        "not_swallowable": 163,
        "outside_adventure": 17,
    }

    terminal = groups["terminal_encounter"]["candidates"]
    assert all(row["native_room"] in DARK_MIND_TERMINAL_ROOMS for row in terminal)
    assert all(row["world_carry_out"] is False for row in terminal)
    assert all(row["world_carry_out"] is False for row in groups["roulette"]["candidates"])
    assert all(row["world_carry_out"] is False for row in groups["outside_adventure"]["candidates"])
    assert all(row["world_carry_out"] is True for row in groups["bounded_acquisition"]["candidates"])
    assert counts["acquisition_check"] + counts["trigger_review"] + counts["copy_review"] == 62


def test_source_policy_negative_control_monotonicity_and_equipment_loss() -> None:
    all_owned = frozenset(f"{ability} Ability" for ability in GATEABLE_ENEMY_COPY_ABILITIES)
    partial_owned = frozenset({"Beam Ability", "Sword Ability"})

    for mode in (0, 1, 2):
        raw = build_enemy_copy_ability_policy(random.Random(42), mode, False, False, no_ability_weight=0)
        resolver = SourcePolicy(raw, include_statues=True)

        # Negative control under gating: unowned gateable abilities produce empty grants.
        minny = resolver.grant("MINNY", lambda name: ability_permission(name, frozenset(), True))
        assert not minny.randomized and minny.abilities == frozenset()
        minny_ungated = resolver.grant("MINNY", lambda _name: True)
        assert not minny_ungated.randomized and minny_ungated.guaranteed == frozenset({"Mini"})

        # Monotonicity across empty -> partial -> full owned ability items.
        for key in ("WADDLE_DOO", "SPARKY", "HOT_HEAD", "STATUE:3538FC"):
            empty_grant = resolver.grant(key, lambda name: ability_permission(name, frozenset(), True))
            partial_grant = resolver.grant(key, lambda name: ability_permission(name, partial_owned, True))
            full_grant = resolver.grant(key, lambda name: ability_permission(name, all_owned, True))
            ungated = resolver.grant(key, lambda _name: True)
            assert empty_grant.abilities <= partial_grant.abilities <= full_grant.abilities == ungated.abilities

    # Equipment loss: consuming an ability resets Kirby to Normal, blocking downstream re-use without a source.
    assert CAPABILITY_CONSUMED_ABILITIES
    for capability, consumed in CAPABILITY_CONSUMED_ABILITIES.items():
        ability = sorted(consumed)[0]
        native_room = ROOM_SCOPED_CAPABILITIES.get(capability, 730)
        water_state = ROOM_SCOPED_ATTACK_WATER_STATES.get(capability, "dry")
        nodes = (Node("a", native_room), Node("b", native_room), Node("c", native_room))
        routes = (
            Route("a", "b", capability=capability, water_state=water_state),
            Route("b", "c", required_equipment=frozenset({ability}), water_state=water_state),
        )
        result = reachable_positions(
            nodes,
            routes,
            (),
            (Position("a", ability, frozenset()),),
            SourcePolicy({"mode": 0}),
            frozenset({f"{ability} Ability"}) if ability in GATEABLE_ENEMY_COPY_ABILITIES else frozenset(),
            False,
        )
        assert result.reaches("b")
        assert {pos.equipped for pos in result.positions if pos.node == "b"} == {"Normal"}
        assert not result.reaches("c")


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("gating", [0, 1])
def test_issue1122_generator_and_tracker_parity_matrix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: int, gating: int,
) -> None:
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    out = tmp_path / f"parity-{mode}-{gating}"
    out.mkdir()
    options: dict[str, Any] = {
        "ability_randomization_mode": mode,
        "ability_randomization_no_ability_weight": 55,
        "ability_randomization_statues": 1,
        "ability_gating": gating,
        "area_keys": 0,
        "random_starting_mirror": 0,
        "room_sanity": 1,
        "goal": 1,
        "advanced_logic": 0,
        "minimum_health": 6,
        "maximum_health": 6,
        "enemy_health_multiplier": 100,
        "accessibility": "minimal",
    }
    original, decoded, archive = _generate(monkeypatch, out, 1062, [options])
    assert archive.is_file()
    rebuilt = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    expected = (frozenset(decoded["locations"][1]), True)
    assert _swept_state(original)[1:] == expected  # type: ignore[no-untyped-call]
    assert _swept_state(rebuilt)[1:] == expected  # type: ignore[no-untyped-call]
