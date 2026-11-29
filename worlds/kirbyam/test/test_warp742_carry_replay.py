"""Paired generation/Tracker audit of the n742 lower-to-Warp carry cutoff."""

import pytest

from ..traversal import SourcePolicy
from .test_cutter_progression import _generate
from .test_metal_room742 import row_for
from .test_radish_carry_cap import PROFILES
from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state, _target_reach


TARGET = "metal_742_lower_to_warp"


def _pair_outcome(monkeypatch, directory, row, profile, cap, advanced):
    directory.mkdir()
    options = {
        "random_starting_mirror": 0, "advanced_logic": advanced, "goal": profile.goal,
        "ability_randomization_mode": profile.mode, "area_keys": profile.keys,
        "ability_randomization_no_ability_weight": profile.weight,
        "ability_randomization_statues": profile.statues, "ability_gating": profile.gating,
        "accessibility": profile.accessibility, "room_sanity": profile.rooms,
    }
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit", cap)
        generated, decoded, _ = _generate(patch, directory, profile.seed, [options])
        tracker = _rebuild_filled_archive(decoded, generated)
        reached = _target_reach(generated, row, _swept_state(generated))
        assert reached == _target_reach(tracker, row, _swept_state(tracker))
        assert reached.checks == frozenset(decoded["locations"][1]) and reached.goal
        grants = []
        for world in (generated, tracker):
            kirby = world.worlds[1]
            policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
            grants.append(policy.grant("FLAMER", lambda _: True, native_room=741))
        assert grants[0] == grants[1]
        return reached, grants[0], decoded


@pytest.mark.parametrize("case,baseline_copy", [
    ("off-keys-off", "Burning"),
    ("off-completion", "Burning"),
    ("shuffle-keys-off", "Stone"),
    ("shuffle-keys-on", "Stone"),
    ("shuffle-99", "UFO"),
])
def test_warp742_generated_standard_positive_controls(monkeypatch, tmp_path, case, baseline_copy):
    row = row_for(TARGET)
    assert not row.get("enforce_standard_carry_limit")
    profile = PROFILES[case]
    before, original_grant, old = _pair_outcome(monkeypatch, tmp_path / "baseline", row, profile, False, 0)
    after, capped_grant, capped = _pair_outcome(monkeypatch, tmp_path / "candidate", row, profile, True, 0)
    assert before == after and before.target
    assert original_grant.guaranteed == {baseline_copy}
    assert capped_grant.guaranteed == {"Burning"}
    for key in ("slot_data", "locations", "precollected_items"):
        if profile.mode == 0:
            assert old[key] == capped[key]


@pytest.mark.parametrize("case", ["shuffle-100-fixed", "shuffle-100-live"])
def test_warp742_100_percent_shuffle_has_no_eligible_short_grant(monkeypatch, tmp_path, case):
    row = row_for(TARGET)
    profile = PROFILES[case]
    before, grant, _ = _pair_outcome(monkeypatch, tmp_path / "baseline", row, profile, False, 0)
    assert before.target and not grant.abilities
    capped = tmp_path / "candidate"
    with pytest.raises(ValueError, match=rf"Standard Shuffle sources .*{TARGET}"):
        _pair_outcome(monkeypatch, capped, row, profile, True, 0)
    assert not list(capped.glob("output/*.zip"))

@pytest.mark.parametrize("case,pool_size", [
    ("random-keys-off", 25),
    ("random-100-live", 0),
])
def test_warp742_random_minimal_loses_the_directed_entrance_but_not_the_archive_checks(
    monkeypatch, tmp_path, case, pool_size,
):
    row = row_for(TARGET)
    profile = PROFILES[case]
    before, grant, old = _pair_outcome(monkeypatch, tmp_path / "baseline", row, profile, False, 0)
    after, capped_grant, capped = _pair_outcome(monkeypatch, tmp_path / "candidate", row, profile, True, 0)
    assert before.target and not after.target
    assert before.checks == after.checks and before.goal == after.goal
    assert grant == capped_grant and not grant.guaranteed and len(grant.abilities) == pool_size
    assert ("Burning" in grant.abilities) is bool(pool_size)
    for key in ("slot_data", "locations", "precollected_items"):
        assert old[key] == capped[key]


def test_warp742_random_full_newly_refuses_when_short_source_is_only_a_chance(monkeypatch, tmp_path):
    row = row_for(TARGET)
    profile = PROFILES["random-keys-on"]
    before, grant, _ = _pair_outcome(monkeypatch, tmp_path / "baseline", row, profile, False, 0)
    assert before.target and len(grant.abilities) == 25 and not grant.guaranteed
    assert "Burning" in grant.abilities
    capped = tmp_path / "candidate"
    with pytest.raises(ValueError, match=f"No reviewed source witness for {TARGET} in mode 2"):
        _pair_outcome(monkeypatch, capped, row, profile, True, 0)
    assert not list(capped.glob("output/*.zip"))

def test_warp742_advanced_archive_is_unchanged(monkeypatch, tmp_path):
    row = row_for(TARGET)
    profile = PROFILES["off-completion"]
    before, grant, old = _pair_outcome(monkeypatch, tmp_path / "baseline", row, profile, False, 1)
    after, capped_grant, capped = _pair_outcome(monkeypatch, tmp_path / "candidate", row, profile, True, 1)
    assert before == after and before.target
    assert grant == capped_grant and old == capped
