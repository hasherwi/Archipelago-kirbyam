# mypy: ignore-errors

"""Audit the independently proved short Peppermint 7-09 Hammer source in actual seeds."""
import json
from dataclasses import replace

import pytest

from .. import traversal
from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..traversal import SourcePolicy, TraversalGraph, TraversalResult, ability_permission
from ..traversal_data import graph_items, has_graph_access, room_traversal_graph, room_traversal_targets
from .test_cutter_progression import _generate
from .test_standard_carry_seed_replay import (
    _candidate_graphs, _rebuild_filled_archive, _swept_state, _target_reach,
)


TARGET = "metal_228_chest"
CHECK = 3960571
PROFILES = (
    (105100, 0, 0, 0, 1, 1, "minimal"),
    (105100, 1, 0, 0, 1, 1, "minimal"),
    (105100, 1, 0, 1, 1, 1, "minimal"),
    (517, 2, 0, 1, 1, 1, "full"),
    (1197, 2, 100, 0, 1, 1, "minimal"),
    (1197, 1, 100, 1, 0, 1, "minimal"),
    (517, 2, 0, 1, 1, 0, "full"),
    (1197, 2, 100, 0, 1, 0, "minimal"),
)


def _source_trace(world, state, row, keys, monkeypatch):
    kirby = world.worlds[1]
    resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
    gating = kirby._ability_gating_enabled()
    report = {}
    for name in row["graphs"]:
        graph = room_traversal_graph(TARGET, name, keys)
        rooms = {node.key: node.room for node in graph.nodes}
        sources = graph.placements
        if name == "copy_room_statues":
            sources = tuple(source for source in sources if resolver.grant(
                source.source_key, lambda _: True, source.native_grants, native_room=rooms[source.node]
            ).guaranteed == {"Hammer"})
        source, = sources
        graph = replace(graph, placements=(source,))
        access = has_graph_access(kirby, state, graph)
        owned = frozenset(item for item in graph_items(graph)
                          | {f"{ability} Ability" for ability in resolver.gateable_abilities}
                          if state.has(item, 1))

        def permitted(ability):
            return ability_permission(ability, owned, gating, resolver.gateable_abilities)
        room = next(n.room for n in graph.nodes if n.key == source.node)
        grant = resolver.grant(source.source_key, permitted, source.native_grants, native_room=room)
        raw = resolver.grant(source.source_key, lambda _: True, source.native_grants, native_room=room)
        end, = graph.required_targets
        minimum = None
        if access and graph.evaluate(resolver, owned, gating, allow_documented_retries=True).reaches(end):
            for crossings in range(16):
                with monkeypatch.context() as probe:
                    probe.setattr(traversal, "STANDARD_CARRY_LIMIT", crossings)
                    if graph.evaluate(resolver, owned, gating, allow_documented_retries=True,
                                      advanced_logic=False).reaches(end):
                        minimum = crossings
                        break
            assert minimum is not None
        report[name] = {
            "source": source.identity,
            "native_room": room,
            "region": graph.access_region,
            "access": access,
            "grant": sorted(grant.guaranteed),
            "raw_grant": sorted(raw.guaranteed),
            "raw_pool_size": len(raw.abilities),
            "can_roll_hammer": "Hammer" in raw.abilities,
            "minimum": minimum,
        }
    return report


@pytest.mark.parametrize("seed,mode,weight,keys,statues,minibosses,accessibility", PROFILES)
def test_peppermint_709_generation_and_tracker(
    monkeypatch, tmp_path, record_property, seed, mode, weight, keys, statues, minibosses, accessibility,
):
    row, = (row for row in room_traversal_targets("metal") if row["id"] == TARGET)
    assert not row.get("enforce_standard_carry_limit")
    options = {
        "random_starting_mirror": 0, "advanced_logic": 0, "area_keys": keys,
        "ability_randomization_mode": mode, "ability_randomization_no_ability_weight": weight,
        "ability_randomization_statues": statues, "ability_randomization_minibosses": minibosses,
        "ability_gating": 1, "room_sanity": 0, "accessibility": accessibility,
    }
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    world, decoded, _ = _generate(monkeypatch, baseline, seed, [options])
    tracker = _rebuild_filled_archive(decoded, world)
    filled = _swept_state(world)
    restored = _swept_state(tracker)
    assert filled[1:] == restored[1:] == (frozenset(decoded["locations"][1]), True)
    assert CHECK in filled[1]
    trace = _source_trace(world, filled[0], row, bool(keys), monkeypatch)
    assert trace == _source_trace(tracker, restored[0], row, bool(keys), monkeypatch)
    record_property("baseline_source_trace", json.dumps(trace))

    short = trace["bonkers_stock_short"]
    assert short["source"] == "0x088BF730" and short["access"]
    assert trace["copy_room_statues"]["source"] == "0x088D5FA0"
    assert trace["copy_room_statues"]["raw_grant"] == ["Hammer"]
    assert trace["copy_room_statues"]["minimum"] == 8
    assert trace["central_master"]["minimum"] == 3
    if mode == 0 or not minibosses:
        assert short["raw_grant"] == ["Hammer"] and short["minimum"] == 2
        assert trace["bonkers_joint"]["minimum"] == 4
    else:
        assert short["minimum"] is None and trace["bonkers_joint"]["minimum"] is None
        assert short["raw_grant"] == (["Spark"] if mode == 1 and weight == 0 else [])
        if mode == 2 and weight == 0:
            assert short["raw_pool_size"] == 25 and short["can_roll_hammer"]
        elif weight == 100:
            assert not short["raw_pool_size"] and not short["can_roll_hammer"]

    if minibosses and (mode == 2 or mode == 1 and weight == 0):
        graph_ids = _candidate_graphs(row, bool(keys))
        master_id = id(room_traversal_graph(TARGET, "central_master", bool(keys)))
        assert master_id in graph_ids
        evaluate = TraversalGraph.evaluate

        def only_peppermint(graph, *args, **kwargs):
            if id(graph) in graph_ids:
                kwargs["advanced_logic"] = False
                kwargs["enforce_carry_limit"] = True
            return evaluate(graph, *args, **kwargs)

        def only_peppermint_no_master(graph, *args, **kwargs):
            if id(graph) == master_id:
                return TraversalResult(frozenset(), ())
            return only_peppermint(graph, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(TraversalGraph, "evaluate", only_peppermint)
            capped = _target_reach(world, row, _swept_state(world))
            assert capped == _target_reach(tracker, row, _swept_state(tracker))
            assert filled[1] - capped.checks == frozenset() and capped.target and capped.goal

            patch.setattr(TraversalGraph, "evaluate", only_peppermint_no_master)
            capped_no_master = _target_reach(world, row, _swept_state(world))
            assert capped_no_master == _target_reach(tracker, row, _swept_state(tracker))
            lost = filled[1] - capped_no_master.checks
            assert CHECK in lost and not capped_no_master.target
            expected_lost = 7 if (mode == 2 and weight == 100) else (1 if (mode == 1 or weight == 0) else 2)
            assert (len(lost), capped_no_master.goal) == (expected_lost, True)
            patch.setattr(TraversalGraph, "evaluate", only_peppermint)
            patch.setattr(traversal, "STANDARD_CARRY_LIMIT", 8)
            assert _target_reach(world, row, _swept_state(world)) == _target_reach(world, row, filled)
            assert _target_reach(tracker, row, _swept_state(tracker)) == _target_reach(tracker, row, restored)
            record_property("archived_checks_lost_at_three_crossings", sorted(lost))

    candidate = tmp_path / "capped"
    candidate.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit", True)
        capped, capped_data, _ = _generate(patch, candidate, seed, [options])
        capped_tracker = _rebuild_filled_archive(capped_data, capped)
        capped_state = _swept_state(capped)
        rebuilt_state = _swept_state(capped_tracker)
        assert capped_state[1:] == rebuilt_state[1:] == (frozenset(capped_data["locations"][1]), True)
        trace = _source_trace(capped, capped_state[0], row, bool(keys), patch)
        assert trace == _source_trace(capped_tracker, rebuilt_state[0], row, bool(keys), patch)
        assert trace["central_master"]["minimum"] == 3 and trace["central_master"]["raw_grant"] == ["Master"]
        if mode == 0 or not minibosses:
            assert trace["bonkers_stock_short"]["minimum"] == 2
            assert trace["bonkers_stock_short"]["raw_grant"] == ["Hammer"]
        elif minibosses:
            candidate_no_master = tmp_path / "capped_no_master"
            candidate_no_master.mkdir()
            patch.delitem(row["graphs"], "central_master")
            if mode == 2 or weight == 100:
                if mode == 2 and weight == 100:
                    error, message = (KirbyAmCheckAccessibilityError,
                                      r"unavailable even with all inventory=\['Peppermint Palace Room 09 - Small Chest #1'\]")
                elif mode == 2:
                    error, message = ValueError, f"No reviewed source witness for {TARGET} in mode 2"
                else:
                    error, message = (ValueError, rf"bounded assignment search \({TARGET}\)")
                with pytest.raises(error, match=message):
                    _generate(patch, candidate_no_master, seed, [options])
                assert not list(candidate_no_master.glob("output/*.zip"))
            else:
                no_master, no_master_data, _ = _generate(patch, candidate_no_master, seed, [options])
                no_master_tracker = _rebuild_filled_archive(no_master_data, no_master)
                no_master_state = _swept_state(no_master)
                assert no_master_state[1:] == _swept_state(no_master_tracker)[1:] == (
                    frozenset(no_master_data["locations"][1]), True
                )
                no_master_trace = _source_trace(no_master, no_master_state[0], row, bool(keys), patch)
                assert any(
                    no_master_trace[witness]["minimum"] == 2 and no_master_trace[witness]["raw_grant"] == [ability]
                    for witness, ability in (
                        ("bonkers_stock_short", "Hammer"),
                        ("bonkers_short_burning", "Burning"),
                        ("bonkers_short_missile", "Missile"),
                        ("bonkers_short_smash", "Smash"),
                        ("bonkers_short_ufo", "UFO"),
                    )
                )
        record_property("capped_source_trace", json.dumps(trace))
