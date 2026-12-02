"""Real Generate/Main rejections distinguish planning from placed progression."""

import json
import logging

import pytest

from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..generation_logging import GENERATION_DIAGNOSTIC
from .test_metal_room742 import row_for
from .test_radish_carry_cap import PROFILES
from .test_warp742_carry_replay import TARGET, _pair_outcome


@pytest.mark.parametrize("profile_name,cap,kind", [
    ("shuffle-100-fixed", True, "source_search_exhausted"),
    ("random-keys-on", True, "required_source_witness_missing"),
    ("random-99", False, "check_accessibility_failure"),
])
def test_generation_diagnostics_report_actual_profile_and_failure_stage(
    caplog, monkeypatch, tmp_path, profile_name, cap, kind,
):
    profile = PROFILES[profile_name]
    folder = tmp_path / "output"
    row = row_for(TARGET)
    error_class = KirbyAmCheckAccessibilityError if not cap else ValueError
    if kind == "check_accessibility_failure":
        from Fill import swap_location_item
        from worlds.generic.Rules import add_rule
        from .. import KirbyAmWorld

        stage_pre_output = KirbyAmWorld.stage_pre_output

        def strand_chest(cls, multiworld):
            # Keep real generation/fill, then construct the placement
            # counterfactual explicitly. The current seed no longer strands
            # this chest without help, and should stay fixed in production.
            chest = multiworld.get_location("Moonlight Mansion 2-15 - Small Chest #1", 1)
            source, = (loc for loc in multiworld.get_filled_locations(1)
                       if loc.item.name == "Hammer Ability")
            assert source.item.advancement
            if source is not chest:
                swap_location_item(source, chest)
            add_rule(chest, lambda state: state.has("Hammer Ability", 1))
            return stage_pre_output(multiworld)

        monkeypatch.setattr(KirbyAmWorld, "stage_pre_output", classmethod(strand_chest))
    with caplog.at_level(logging.INFO, logger="Kirby & The Amazing Mirror"):
        with pytest.raises(error_class) as failure:
            _pair_outcome(monkeypatch, folder, row, profile, cap, 0)
    assert not list(folder.glob("output/*.zip"))
    records = [json.loads(r.getMessage()[len(GENERATION_DIAGNOSTIC):]) for r in caplog.records
               if r.getMessage().startswith(GENERATION_DIAGNOSTIC)]
    assert len(records) == 1
    report, = records
    assert report["schema"] == 1 and report["kind"] == kind and report["player"] == 1
    assert report["seed"] == profile.seed
    assert type(report["source_policy_seed"]) is int
    assert report["profile"] == {
        "ability_randomization_mode": profile.mode, "ability_randomization_no_ability_weight": profile.weight,
        "ability_randomization_statues": profile.statues, "ability_randomization_minibosses": 1,
        "ability_randomization_boss_spawns": 1, "ability_randomization_passive_enemies": 1,
        "ability_gating": profile.gating, "advanced_logic": 0, "area_keys": profile.keys,
        "accessibility": 0 if profile.accessibility == "full" else 2, "goal": 0, "room_sanity": profile.rooms,
        "minimum_health": 6, "maximum_health": 10, "enemy_health_multiplier": 100,
    }
    if kind == "source_search_exhausted":
        assert report["stage"] == "source_planning"
        assert report["initial_unsatisfied_targets"] == report["closest_candidate_unsatisfied_targets"] == [TARGET]
        assert 0 <= report["candidate_evaluations"] <= report["candidate_limit_per_pass"]
        assert report["reservation_candidate_evaluations"] is None
        assert "global" not in report and "unreviewed routes impossible" in str(failure.value)
    elif kind == "required_source_witness_missing":
        assert report["stage"] == "source_rule_installation"
        assert report["target"] == TARGET and report["standard_carry_limit"] is True
        assert str(failure.value).startswith(f"No reviewed source witness for {TARGET} in mode 2")
    else:
        assert report["stage"] == "final_check_audit"
        assert report["unfilled_checks"] == report["without_all_inventory_route"] == []
        assert "Moonlight Mansion 2-15 - Small Chest #1" in report["stranded_by_placed_progression"]
        assert "unreachable from placed progression=" in str(failure.value)
    assert GENERATION_DIAGNOSTIC not in str(failure.value)

def test_bounded_shuffle_diagnostic_reports_missing_targets_of_closest_tested_assignment(monkeypatch):
    from .. import logic_aware_shuffle as search
    from ..enemy_ability_runtime_patch import shuffled_source_grants
    from .test_traversal import policy

    raw = policy(1).policy
    grants = shuffled_source_grants(raw, include_statues=False)
    key = "FOLEY"
    alternative = next(value for value in grants.values() if value not in {"Normal", grants[key]})
    unsolved = search.Constraint("untested_geometry", frozenset(), frozenset(), lambda _: False)
    solvable = search.Constraint(
        "misassigned_source", frozenset({key}), frozenset({alternative}),
        lambda p: p.grant(key, lambda _: True).guaranteed == {alternative},
    )
    monkeypatch.setattr(search, "_constraints", lambda *args, **kwargs: (unsolved, solvable))
    with pytest.raises(ValueError, match="untested_geometry, misassigned_source") as failure:
        search._constrain_shuffled_abilities(
            raw, include_statues=False, require_all=True, room16=False, area_keys=False,
        )
    kind, evidence = failure.value._kirby_source_planning
    assert kind == "source_search_exhausted"
    assert evidence["initial_unsatisfied_targets"] == ["untested_geometry", "misassigned_source"]
    assert evidence["closest_candidate_unsatisfied_targets"] == ["untested_geometry"]
    assert evidence["candidate_evaluations"] <= evidence["candidate_limit_per_pass"]
    assert evidence["initial_roster_shortage"] is None and evidence["exchange_audit"] == {}


def test_rolled_options_log_canonical_health(caplog):
    from test.general import setup_multiworld
    from .. import KirbyAmWorld

    with caplog.at_level(logging.INFO, logger=KirbyAmWorld.game):
        multiworld = setup_multiworld(
            KirbyAmWorld, steps=("generate_early",), seed=526,
            options={"minimum_health": 1, "maximum_health": 5},
        )
    record, = (r.getMessage() for r in caplog.records
               if r.getMessage().startswith("P1 Rolled options ("))
    profile = json.loads(record.split("): ", 1)[1])
    assert profile["game"] == KirbyAmWorld.game
    assert (profile["minimum_health"], profile["maximum_health"]) == (1, 5)
    assert profile["accessibility"] == 0
    assert multiworld.worlds[1].options.minimum_health.value == 1
