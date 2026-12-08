# mypy: ignore-errors

"""Validate Radish's Standard carry cap through generation, fill, and Tracker."""
from dataclasses import dataclass

import pytest
from Options import OptionError

from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..peg_traversal import PEG_ROUTES
from ..traversal import TraversalGraph
from .test_cutter_progression import _generate
from .test_standard_carry_seed_replay import (
    _candidate_graphs, _rebuild_filled_archive, _swept_state, _target_reach,
)


@dataclass(frozen=True)
class Profile:
    seed: int
    mode: int
    keys: int
    weight: int = 0
    statues: int = 1
    gating: int = 1
    accessibility: str = "minimal"
    goal: str = "dark_mind"
    rooms: int = 0
    advanced: int = 0


PROFILES = {
    "off-keys-off": Profile(105100, 0, 0),
    "off-keys-on": Profile(105100, 0, 1),
    "off-completion": Profile(517, 0, 1, accessibility="full", goal="full_completion", rooms=1),
    "off-100-fixed": Profile(1197, 0, 0, 100, 0, 0, "full"),
    "shuffle-keys-off": Profile(105100, 1, 0),
    "shuffle-keys-on": Profile(105100, 1, 1),
    "shuffle-full": Profile(517, 1, 1, accessibility="full"),
    "shuffle-completion": Profile(517, 1, 0, accessibility="full", goal="full_completion", rooms=1),
    "shuffle-99": Profile(1197, 1, 1, 99),
    "shuffle-100-live": Profile(1197, 1, 0, 100),
    "shuffle-100-fixed": Profile(1197, 1, 1, 100, 0),
    "shuffle-100-full-live": Profile(105101, 1, 1, 100, accessibility="full"),
    "random-keys-off": Profile(517, 2, 0),
    "random-keys-on": Profile(517, 2, 1, accessibility="full"),
    "random-ungated": Profile(105100, 2, 1, gating=0),
    "random-99": Profile(1197, 2, 1, 99),
    "random-100-live": Profile(1197, 2, 0, 100),
    "random-100-fixed": Profile(1197, 2, 1, 100, 0),
    "random-100-completion": Profile(1197, 2, 1, 100, goal="full_completion"),
    # Short goals exercise the current restrictive-fill hook, including optional
    # progression. The paired Advanced runs must ignore the Radish flag.
    "off-capture-the-flag": Profile(517, 0, 1, goal="capture_the_flag", rooms=1),
    "shuffle-area-boss": Profile(105100, 1, 1, goal="defeat_any_area_boss"),
    "random-capture-the-flag": Profile(517, 2, 1, goal="capture_the_flag"),
    "advanced-off": Profile(105100, 0, 0, advanced=1),
    "advanced-shuffle": Profile(105100, 1, 1, advanced=1),
    "advanced-random": Profile(517, 2, 1, accessibility="full", advanced=1),
}


# This option combination is refused before generation, independently of
# the Radish cap. The formerly refused Minimal 99% and fixed 100% profiles
# now generate; they are regular archive/Tracker cases above.
UNSUPPORTED_COMPLETION = "random-100-completion"


@pytest.mark.parametrize("case", PROFILES)
def test_radish_cap_generation_and_tracker(monkeypatch, tmp_path, case):
    profile = PROFILES[case]
    row, = (row for row in PEG_ROUTES if row["id"] == "peg_605_12_24")
    assert row["enforce_standard_carry_limit"] is True
    observed = set()
    graph_ids = _candidate_graphs(row, bool(profile.keys)) | _candidate_graphs(row, False)
    original_evaluate = TraversalGraph.evaluate

    def evaluate(graph, *args, **kwargs):
        if id(graph) in graph_ids:
            carry_limited = kwargs.get("enforce_carry_limit")
            if carry_limited is None:
                carry_limited = not kwargs.get("advanced_logic", True)
            observed.add(not carry_limited)
        return original_evaluate(graph, *args, **kwargs)

    monkeypatch.setattr(TraversalGraph, "evaluate", evaluate)
    options = {
        "random_starting_mirror": 0, "advanced_logic": profile.advanced, "goal": profile.goal,
        "ability_randomization_mode": profile.mode, "area_keys": profile.keys,
        "ability_randomization_no_ability_weight": profile.weight,
        "ability_randomization_statues": profile.statues, "ability_gating": profile.gating,
        "accessibility": profile.accessibility, "room_sanity": profile.rooms,
    }

    def generate(cap):
        directory = tmp_path / ("capped" if cap else "baseline")
        directory.mkdir()
        observed.clear()
        expected_graph_modes = {bool(profile.advanced) or not cap}
        with monkeypatch.context() as patch:
            if not cap:
                patch.setitem(row, "enforce_standard_carry_limit", False)
            try:
                original, decoded, _ = _generate(patch, directory, profile.seed, [options])
            except (OptionError, KirbyAmCheckAccessibilityError) as error:
                assert not list(directory.glob("output/*.zip"))
                return None, (type(error).__name__, str(error))
            assert observed == expected_graph_modes, "Generation did not exercise the intended Radish cap"
            observed.clear()
            generated = _target_reach(original, row, _swept_state(original))
            assert observed == expected_graph_modes
            observed.clear()
            rebuilt = _rebuild_filled_archive(decoded, original)
            tracker = _target_reach(rebuilt, row, _swept_state(rebuilt))
            assert observed == expected_graph_modes, "Tracker did not exercise the intended Radish cap"
            assert tracker == generated
            assert generated.target and generated.goal
            assert generated.checks == frozenset(decoded["locations"][1])
            assert 3960302 in generated.checks
            if profile.rooms:
                assert 3961206 in generated.checks
            return decoded, None

    baseline, baseline_error = generate(False)
    candidate, candidate_error = generate(True)
    if case == UNSUPPORTED_COMPLETION:
        assert baseline_error is not None and baseline_error[0] == OptionError.__name__
        assert candidate_error == baseline_error
    else:
        assert baseline_error is None and candidate_error is None, (baseline_error, candidate_error)
        assert baseline is not None and candidate is not None
        for field in ("locations", "slot_data", "precollected_items"):
            assert baseline[field] == candidate[field], field
