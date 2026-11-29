"""Cabbage 3-09: isolate the reviewed carry routes in real generated seeds."""

import json

import pytest

from .. import traversal
from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..peg_traversal import PEG_ROUTES, short_peg_graphs
from ..traversal import SourcePolicy, TraversalGraph, ability_permission
from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
from .test_cutter_progression import _generate
from .test_standard_carry_seed_replay import _candidate_graphs, _rebuild_filled_archive, _swept_state, _target_reach


TARGET = "peg_510_7_7"
CHECK = 3960576
PROFILES = (
    (105100, 1, 0, 1, 1, "minimal"),
    (105100, 1, 0, 0, 1, "minimal"),
    (105100, 0, 0, 1, 1, "minimal"),
    (517, 2, 0, 1, 1, "full"),
    (1197, 2, 100, 0, 1, "minimal"),
    (1197, 1, 100, 1, 0, "minimal"),
    (1197, 1, 100, 0, 0, "full"),
)


def _trace(world, state, keys):
    kirby = world.worlds[1]
    policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
    gating = kirby._ability_gating_enabled()
    graphs = {name: room_traversal_graph(TARGET, name, keys) for name in ("carry", "short_bonkers_hammer")}
    graphs["short_rocky"], = short_peg_graphs(TARGET, keys)
    trace = {}
    for name, graph in graphs.items():
        owned = frozenset(item for item in graph_items(graph) |
                          {f"{ability} Ability" for ability in GATEABLE_ENEMY_COPY_ABILITIES}
                          if state.has(item, 1))
        sources = []
        for src in graph.placements:
            allowed = lambda ability: ability_permission(ability, owned, gating, policy.gateable_abilities)
            grant = policy.grant(src.source_key, allowed, src.native_grants)
            raw = policy.grant(src.source_key, lambda _: True, src.native_grants)
            sources.append((src.identity, src.source_key, sorted(grant.guaranteed), sorted(grant.abilities),
                            grant.can_fail, sorted(raw.guaranteed)))
        trace[name] = {
            "access": has_graph_access(kirby, state, graph),
            "region": graph.access_region,
            "missing_items": sorted(graph_items(graph) - owned),
            "sources": sources,
            "unlimited": graph.evaluate(policy, owned, gating, allow_documented_retries=True).reaches("target"),
            "capped": graph.evaluate(policy, owned, gating, allow_documented_retries=True,
                                      advanced_logic=False).reaches("target"),
        }
    return trace


@pytest.mark.parametrize("seed,mode,weight,keys,statues,accessibility", PROFILES)
def test_cabbage_active_cap_probe(
    monkeypatch, tmp_path, record_property, seed, mode, weight, keys, statues, accessibility,
):
    row, = (row for row in PEG_ROUTES if row["id"] == TARGET)
    assert not row.get("enforce_standard_carry_limit")
    options = {
        "random_starting_mirror": 0, "advanced_logic": 0, "area_keys": keys,
        "ability_randomization_mode": mode, "ability_randomization_no_ability_weight": weight,
        "ability_randomization_statues": statues, "ability_gating": 1, "room_sanity": 0,
        "accessibility": accessibility,
    }
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    original, decoded, _ = _generate(monkeypatch, baseline, seed, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    state = _swept_state(original)
    restored = _swept_state(tracker)
    assert state[1:] == restored[1:] == (frozenset(decoded["locations"][1]), True)
    trace = _trace(original, state[0], bool(keys))
    assert trace == _trace(tracker, restored[0], bool(keys))
    assert all(route["access"] and not route["missing_items"] for route in trace.values())
    assert trace["carry"]["unlimited"] and not trace["carry"]["capped"]
    assert trace["carry"]["sources"][0][:2] == ("0x088CEFEC", "STATUE:353900")
    assert trace["short_rocky"]["sources"][0][:2] == ("room:528/template:0x088C93A0", "ROCKY")
    assert trace["short_bonkers_hammer"]["sources"][0][:2] == ("room:515/template:0x088C9FB4", "BONKERS")
    record_property("baseline_source_trace", json.dumps(trace))
    if mode == 1 and weight == 0:
        assert trace["carry"]["sources"][0][-1] == ["Stone"]
        assert trace["short_rocky"]["sources"][0][-1] == ["Smash"]
        assert trace["short_bonkers_hammer"]["sources"][0][-1] == ["Spark"]
        assert trace["short_rocky"]["unlimited"] is (keys == 0)
        assert trace["short_rocky"]["capped"] is (keys == 0)
        assert not trace["short_bonkers_hammer"]["unlimited"]
        if keys == 0:
            for multiworld in (original, tracker):
                kirby = multiworld.worlds[1]
                assert kirby.create_item("Smash Ability").advancement
                policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
                graph, = short_peg_graphs(TARGET, False)
                assert not graph.evaluate(policy, frozenset(), True, advanced_logic=False).reaches("target")
                result = graph.evaluate(policy, frozenset({"Smash Ability"}), True, advanced_logic=False)
                assert any(pos.node == "target" and pos.equipped == "Smash" and pos.carried_room_transitions == 3
                           for pos in result.positions)
    if seed == 105100 and mode == keys == 1:
        chest = next(loc for loc in original.get_locations(1) if loc.address == CHECK)
        assert chest.item is not None and chest.item.name == "Peppermint Palace East - Hub Connection"
        graph_ids = _candidate_graphs(row, bool(keys))
        evaluate = TraversalGraph.evaluate

        def only_cabbage(graph, *args, **kwargs):
            if id(graph) in graph_ids:
                kwargs["advanced_logic"] = False
            return evaluate(graph, *args, **kwargs)

        with monkeypatch.context() as probe:
            probe.setattr(TraversalGraph, "evaluate", only_cabbage)
            capped = _target_reach(original, row, _swept_state(original))
            assert capped == _target_reach(tracker, row, _swept_state(tracker))
            assert len(state[1] - capped.checks) == 95
            assert not capped.target and not capped.goal
            probe.setattr(traversal, "STANDARD_CARRY_LIMIT", 4)
            restored_four = _target_reach(original, row, _swept_state(original))
            assert restored_four == _target_reach(tracker, row, _swept_state(tracker))
            assert restored_four == _target_reach(original, row, state)
            record_property("archived_checks_lost_at_three_crossings", sorted(state[1] - capped.checks))

    candidate = tmp_path / "candidate"
    candidate.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit", True)
        if mode == 2 or weight == 100:
            if mode == 2 and weight == 100:
                error, message = (KirbyAmCheckAccessibilityError,
                                  r"unavailable even with all inventory=\['Cabbage Cavern 3-09 - Small Chest'\]")
            elif mode == 2:
                error, message = ValueError, f"No reviewed source witness for {TARGET} in mode 2"
            else:
                error, message = (ValueError,
                                  rf"bounded assignment search \({TARGET}\)")
            with pytest.raises(error, match=message):
                _generate(patch, candidate, seed, [options])
            assert not list(candidate.glob("output/*.zip"))
            return
        regenerated, decoded_candidate, _ = _generate(patch, candidate, seed, [options])
        rebuilt = _rebuild_filled_archive(decoded_candidate, regenerated)
        candidate_state = _swept_state(regenerated)
        rebuilt_state = _swept_state(rebuilt)
        assert candidate_state[1:] == rebuilt_state[1:] == (frozenset(decoded_candidate["locations"][1]), True)
        trace = _trace(regenerated, candidate_state[0], bool(keys))
        assert trace == _trace(rebuilt, rebuilt_state[0], bool(keys))
        assert trace["short_bonkers_hammer"]["access"] and trace["short_rocky"]["access"]
        # When the proved n528 source already grants Smash in a keys-off seed,
        # fill need not repair Bonkers into Hammer to satisfy the carry cap.
        if mode == 1 and keys == 0:
            assert trace["short_rocky"]["capped"]
            assert trace["short_rocky"]["sources"][0][-1] == ["Smash"]
        else:
            assert trace["short_bonkers_hammer"]["capped"]
            assert trace["short_bonkers_hammer"]["sources"][0][-1] == ["Hammer"]
            assert trace["short_rocky"]["capped"] is (mode == 0)
        record_property("capped_source_trace", json.dumps(trace))
