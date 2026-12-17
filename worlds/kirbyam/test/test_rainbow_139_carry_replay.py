"""Reward 3960514: attribution and generated-seed diagnostic, not route admission."""
import json
from collections import defaultdict
from dataclasses import replace

import pytest

from .. import traversal
from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..traversal import SourcePolicy, ability_permission
from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
from .test_cutter_progression import _generate
from .test_metal_room537 import END, TARGET, target_row
from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state, _target_reach


PROFILES = (
    (105100, 1, 0, 0, "minimal"),
    (105100, 1, 0, 1, "minimal"),
    (517, 2, 0, 1, "full"),
    (1197, 2, 100, 0, "minimal"),
)


def _source_trace(world, state, row, area_keys, monkeypatch):
    kirby = world.worlds[1]
    resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
    gating = kirby._ability_gating_enabled()
    result = defaultdict(set)
    accepted = set()
    bombar = resolver.grant("BOMBAR", lambda _: True)
    for name in row["graphs"]:
        graph = room_traversal_graph(TARGET, name, area_keys)
        assert not any(source.source_choices for source in graph.placements)
        assert graph.required_targets == ({"metal_537_master:chest"} if name == "central_master" else {END})
        if not has_graph_access(kirby, state, graph):
            continue
        accepted.add(name)
        owned = frozenset(item for item in graph_items(graph)
                          | {f"{ability} Ability" for ability in resolver.gateable_abilities}
                          if state.has(item, 1))

        def permitted(ability):
            return ability_permission(ability, owned, gating, resolver.gateable_abilities)
        rooms = {node.key: node.room for node in graph.nodes}
        for source in graph.placements:
            grant = resolver.grant(source.source_key, permitted, source.native_grants,
                                   native_room=rooms[source.node])
            if not grant.abilities & {"Stone", "Missile", "UFO", "Smash"}:
                continue
            isolated = replace(graph, placements=(source,))
            reach = isolated.evaluate(resolver, owned, gating, allow_documented_retries=True)
            if not reach.reaches(END):
                continue
            # Hold the acquisition and route fixed, vary only the crossing
            # ceiling, and record the first permitting carry length.
            for crossings in range(16):
                with monkeypatch.context() as patch:
                    patch.setattr(traversal, "STANDARD_CARRY_LIMIT", crossings)
                    if isolated.evaluate(resolver, owned, gating, allow_documented_retries=True,
                                         advanced_logic=False).reaches(END):
                        break
            else:
                pytest.fail(f"Existing accepted source does not resolve under crossing-only probe: {source}")
            result[name].add((source.identity, source.source_key, rooms[source.node], crossings,
                              bool(grant.guaranteed), bool(reach.retry_assumptions)))
    return {
        "access": sorted(accepted),
        "bombar_guaranteed": sorted(bombar.guaranteed),
        "bombar_possible": sorted(bombar.abilities),
        "bombar_can_fail": bombar.can_fail,
        "sources": {name: sorted(sources) for name, sources in sorted(result.items())},
    }


@pytest.mark.parametrize("seed,mode,weight,keys,accessibility", PROFILES)
def test_rainbow_diagnose_accepted_sources_and_active_cap(
    monkeypatch, tmp_path, record_property, seed, mode, weight, keys, accessibility,
):
    row = target_row()
    assert not row.get("enforce_standard_carry_limit")
    options = {
        "random_starting_mirror": 0, "advanced_logic": 0, "area_keys": keys,
        "ability_randomization_mode": mode, "ability_randomization_no_ability_weight": weight,
        "ability_randomization_statues": 1, "ability_gating": 1, "room_sanity": 0,
        "accessibility": accessibility,
    }
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    original, decoded, _ = _generate(monkeypatch, baseline, seed, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    state, checks, goal = _swept_state(original)
    rebuilt_state, rebuilt_checks, rebuilt_goal = _swept_state(tracker)
    assert checks == rebuilt_checks == frozenset(decoded["locations"][1])
    assert goal and rebuilt_goal and 3960514 in checks
    source_trace = _source_trace(original, state, row, bool(keys), monkeypatch)
    assert source_trace == _source_trace(tracker, rebuilt_state, row, bool(keys), monkeypatch)
    assert set(source_trace["access"]) == set(row["graphs"])
    assert set(source_trace["sources"]) == {"central_statues", "rainbow190_statues"}
    for sources in source_trace["sources"].values():
        assert min(source[3] for source in sources) == 6
        assert ("0x088B7CEC", "STATUE:353900", 190, 6, mode == 1, mode == 2) in sources
        assert ("0x088CEFEC", "STATUE:353900", 592, 6, mode == 1, mode == 2) in sources
        assert len(sources) == (2 if mode == 1 else 30)
    record_property("baseline_source_trace", json.dumps(source_trace))
    if mode == 1:
        assert source_trace["bombar_guaranteed"] == source_trace["bombar_possible"] == ["Spark"]
        assert not source_trace["bombar_can_fail"]
    else:
        assert not source_trace["bombar_guaranteed"]
        assert source_trace["bombar_can_fail"] is (weight == 100)
        assert len(source_trace["bombar_possible"]) == (0 if weight == 100 else 25)
        assert ("Missile" in source_trace["bombar_possible"]) is (weight == 0)
    candidate = tmp_path / "capped"
    candidate.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit", True)
        if mode == 2:
            if weight == 100:
                with pytest.raises(KirbyAmCheckAccessibilityError, match=(
                    r"unavailable even with all inventory=\['Rainbow Route Room 39 - Small Chest'\]"
                )):
                    _generate(patch, candidate, seed, [options])
            else:
                with pytest.raises(ValueError, match=f"No reviewed source witness for {TARGET} in mode 2"):
                    _generate(patch, candidate, seed, [options])
            assert not list(candidate.glob("output/*.zip"))
            return
        capped, capped_data, _ = _generate(patch, candidate, seed, [options])
        capped_tracker = _rebuild_filled_archive(capped_data, capped)
        capped_state = _swept_state(capped)
        rebuilt_capped_state = _swept_state(capped_tracker)
        reach = _target_reach(capped, row, capped_state)
        assert reach == _target_reach(capped_tracker, row, rebuilt_capped_state)
        assert reach.target and reach.goal and reach.checks == frozenset(capped_data["locations"][1])
        trace = _source_trace(capped, capped_state[0], row, bool(keys), patch)
        assert trace == _source_trace(capped_tracker, rebuilt_capped_state[0], row, bool(keys), patch)
        # Under the staged cap, logic-aware shuffle satisfies 537 via
        # stock_bombar_short_missile (2 transitions) while the statue witnesses stay at 6.
        assert trace["bombar_guaranteed"] == ["Missile"]
        assert all(
            source[3] == 6
            for name in ("central_statues", "rainbow190_statues")
            for source in trace["sources"][name]
        )
        assert {name: sources for name, sources in trace["sources"].items()
                if any(source[3] <= 3 for source in sources)} == {
            "stock_bombar_short_missile": [("0x088C2914", "BOMBAR", 539, 2, True, False)],
        }
        record_property("candidate_source_trace", json.dumps(trace))
