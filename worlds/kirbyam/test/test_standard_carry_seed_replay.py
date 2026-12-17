# mypy: ignore-errors

"""Replay actual archived placements with one candidate carry cap at a time."""

import json
from collections import Counter
from dataclasses import dataclass

import pytest

from BaseClasses import CollectionState

from .. import conditional_routes, traversal
from ..data import data, format_entrance_label
from ..peg_traversal import carry_graphs, peg_graph
from ..traversal import TraversalGraph
from ..traversal_data import _room_catalog, room_traversal_graph
from .test_cutter_progression import _generate
from .test_standard_carry_coverage import _UNCAPPED_STOCK_WITNESSES
from .test_universal_tracker import reconstruct


@dataclass(frozen=True)
class Reach:
    checks: frozenset[int]
    target: bool
    goal: bool


def _swept_state(world):
    state = CollectionState(world)
    state.sweep_for_advancements()
    checks = frozenset(loc.address for loc in world.get_reachable_locations(state, 1)
                       if loc.address is not None)
    return state, checks, world.completion_condition[1](state)


def _target_reach(world, row, swept) -> Reach:
    state, checks, goal = swept
    if row.get("exit"):
        target = world.get_entrance(format_entrance_label(row["region"], row["exit"]), 1).can_reach(state)
    else:
        name = data.locations[row["location"]].label
        try:
            target = world.get_location(name, 1).address in checks
        except KeyError:
            target = False  # This check category is disabled by the seed.
    return Reach(checks, target, goal)


def _candidate_graphs(row, area_keys):
    graphs = [room_traversal_graph(row["id"], name, area_keys) for name in row["graphs"]]
    if row["kind"] == "peg":
        graphs.extend((peg_graph(row), *carry_graphs(row, area_keys)))
    for contract in row.get("conditional_routes", ()):
        graphs.extend(conditional_routes.graph(contract["contract"], i)
                      for i in range(len(contract["witnesses"])))
    return {id(graph) for graph in graphs}


def _rebuild_filled_archive(decoded, original):
    rebuilt = reconstruct(json.loads(json.dumps(decoded["slot_data"][1])))
    assert Counter(i.code for i in original.precollected_items[1]) == Counter(decoded["precollected_items"][1])
    # The slot tracks options, not the server's placed rewards. Replay the
    # actual placements, not itempool or hypothetical all-items inventory.
    # Copy the real classification as it can depend on seed-specific logic.
    made = rebuilt.worlds[1]
    by_address = {loc.address: loc for loc in rebuilt.get_locations(1) if loc.address is not None}
    assert set(by_address) == set(decoded["locations"][1])
    assert Counter(i.code for i in rebuilt.precollected_items[1]) == Counter(decoded["precollected_items"][1])
    placed = {loc.address: loc.item for loc in original.get_locations(1) if loc.address is not None}
    for address, (code, recipient, flags) in decoded["locations"][1].items():
        item = placed[address]
        assert item is not None and (item.code, item.player, item.flags) == (code, recipient, flags)
        assert recipient == 1
        restored_location = by_address[address]
        if restored_location.item is not None:
            # Tracker may already have installed a vanilla boss reward or a
            # fixed starting check. Match that intrinsic placement to the archive.
            locked = restored_location.item
            assert (locked.code, locked.player, locked.flags) == (code, recipient, flags)
        else:
            restored = made.create_item(item.name)
            assert restored.code == code
            restored.classification = item.classification
            restored_location.place_locked_item(restored)
    return rebuilt


PROFILES = (
    (105100, 0, 0, 0),
    (105100, 0, 0, 1),
    (105100, 1, 0, 0),
    (105100, 1, 0, 1),
    (517, 2, 0, 1),
    (1197, 2, 100, 0),
)


@pytest.mark.parametrize("seed,mode,weight,keys", PROFILES)
def test_replay_stock_carry_candidates_on_filled_seed(monkeypatch, tmp_path, record_property, seed, mode, weight, keys):
    original, decoded, _ = _generate(monkeypatch, tmp_path, seed, [{
        "random_starting_mirror": 0,
        "ability_randomization_mode": mode, "ability_randomization_no_ability_weight": weight,
        "ability_randomization_statues": 1, "ability_gating": 1,
        "advanced_logic": 0, "area_keys": keys, "room_sanity": 0, "accessibility": "full" if seed == 517 else "minimal",
    }])
    rebuilt = _rebuild_filled_archive(decoded, original)
    replay_targets = set(_UNCAPPED_STOCK_WITNESSES) | {"wheel_108_chest", "metal_537_beginning_notes"}
    rows = {row["id"]: row for row in _room_catalog()[0] if row["id"] in replay_targets}
    assert set(rows) == replay_targets
    evaluate = TraversalGraph.evaluate
    capped = set()
    observed = set()

    def evaluate_in_replay(graph, *args, **kwargs):
        if id(graph) in capped:
            observed.add(id(graph))
            kwargs["advanced_logic"] = False
            kwargs["enforce_carry_limit"] = True
        return evaluate(graph, *args, **kwargs)

    monkeypatch.setattr(TraversalGraph, "evaluate", evaluate_in_replay)
    baseline = _swept_state(original)
    tracker_baseline = _swept_state(rebuilt)
    assert baseline[1:] == tracker_baseline[1:] == (frozenset(decoded["locations"][1]), True)
    results = {}
    for target, row in rows.items():
        before = _target_reach(original, row, baseline)
        assert before == _target_reach(rebuilt, row, tracker_baseline), f"baseline Tracker disagrees for {target}"
        # Change only the witnessed graphs of this target; do not re-fill or
        # repair the roster. Another target can still provide an alternate path.
        capped = _candidate_graphs(row, bool(keys))
        observed.clear()
        after = _target_reach(original, row, _swept_state(original))
        generated_graphs = frozenset(observed)
        observed.clear()
        assert after == _target_reach(rebuilt, row, _swept_state(rebuilt)), f"capped Tracker disagrees for {target}"
        assert generated_graphs == observed, f"Tracker evaluated a different graph set for {target}"
        assert after.checks <= before.checks
        restored_by_carry = None
        if after != before:
            # Keep the Standard-only restrictions but raise the distance
            # ceiling. This separates carry effects from other tier restrictions.
            with monkeypatch.context() as probe:
                probe.setattr(traversal, "STANDARD_CARRY_LIMIT", 12)
                relaxed = _target_reach(original, row, _swept_state(original))
                assert relaxed == _target_reach(rebuilt, row, _swept_state(rebuilt))
            restored_by_carry = relaxed == before
        results[target] = {"lost": sorted(before.checks - after.checks),
                           "lost_target": before.target and not after.target,
                           "lost_goal": before.goal and not after.goal,
                           "evaluated": bool(generated_graphs), "restored_by_carry": restored_by_carry}
        capped = set()
    record_property("standard_carry_replay", json.dumps(results, sort_keys=True))
    losses = {target: result for target, result in results.items()
              if result["lost"] or result["lost_target"] or result["lost_goal"]}
    print(f"CARRY_REPLAY {seed}/{mode}/{weight}/{keys}: {losses}", flush=True)
    wheel = results["wheel_108_chest"]
    rainbow = results["metal_537_beginning_notes"]
    assert wheel["evaluated"] and rainbow["evaluated"]
    # The exact 1197 live-profile west statue now supplies the two-crossing lane.
    wheel_lost = mode == 1
    assert wheel["lost_target"] is wheel_lost
    assert (3960567 in wheel["lost"]) is wheel_lost
    assert not wheel["lost_goal"]
    assert rainbow["lost_target"] is (mode != 0)
    assert (3960514 in rainbow["lost"]) is (mode != 0)
    assert wheel["restored_by_carry"] is (True if wheel_lost else None)
    assert rainbow["restored_by_carry"] is (True if mode else None)
