"""Real Generate/Main rejections distinguish planning from placed progression."""

import json
import logging

import pytest

from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..generation_diagnostics import GENERATION_DIAGNOSTIC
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
    }
    if kind == "source_search_exhausted":
        assert report["stage"] == "source_planning"
        assert report["initial_unsatisfied_targets"] == [TARGET]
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
