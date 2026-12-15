"""Cabbage 3-09: isolate the reviewed carry routes in real generated seeds."""

import json
from pathlib import Path
from typing import Any, Callable, cast

import pytest

from BaseClasses import CollectionState
from .. import traversal
from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..data import format_region_label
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


def _trace(world: Any, state: CollectionState, keys: bool) -> dict[str, dict[str, Any]]:
    kirby = world.worlds[1]
    policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
    gating = kirby._ability_gating_enabled()
    graphs = {
        name: room_traversal_graph(TARGET, name, keys)
        for name in ("carry", "short_bonkers_hammer", "short_flamer_burning")
    }
    graphs["short_rocky"], = short_peg_graphs(TARGET, keys)
    trace: dict[str, dict[str, Any]] = {}
    for name, graph in graphs.items():
        owned = frozenset(item for item in graph_items(graph) |
                          {f"{ability} Ability" for ability in GATEABLE_ENEMY_COPY_ABILITIES}
                          if state.has(item, 1))
        sources = []
        for src in graph.placements:
            def allowed(ability: str) -> bool:
                return ability_permission(ability, owned, gating, policy.gateable_abilities)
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
            "capped": graph.evaluate(
                policy, owned, gating, allow_documented_retries=True, advanced_logic=False,
            ).reaches("target"),
        }
    return trace


@pytest.mark.parametrize("seed,mode,weight,keys,statues,accessibility", PROFILES)
def test_cabbage_active_cap_probe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Callable[[str, object], None],
    seed: int,
    mode: int,
    weight: int,
    keys: int,
    statues: int,
    accessibility: str,
) -> None:
    row, = (row for row in PEG_ROUTES if row["id"] == TARGET)
    assert not row.get("enforce_standard_carry_limit")
    options: dict[str, Any] = {
        "random_starting_mirror": 0, "advanced_logic": 0, "area_keys": keys,
        "ability_randomization_mode": mode, "ability_randomization_no_ability_weight": weight,
        "ability_randomization_statues": statues, "ability_gating": 1, "room_sanity": 0,
        "accessibility": accessibility,
    }
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    original, decoded, _ = _generate(monkeypatch, baseline, seed, [options])
    tracker = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    state = _swept_state(original)  # type: ignore[no-untyped-call]
    restored = _swept_state(tracker)  # type: ignore[no-untyped-call]
    assert state[1:] == restored[1:] == (frozenset(decoded["locations"][1]), True)
    trace = _trace(original, state[0], bool(keys))
    assert trace == _trace(tracker, restored[0], bool(keys))
    assert all(route["access"] and not route["missing_items"] for route in trace.values())
    assert trace["carry"]["unlimited"] and not trace["carry"]["capped"]
    assert trace["carry"]["sources"][0][:2] == ("0x088CEFEC", "STATUE:353900")
    assert trace["short_rocky"]["sources"][0][:2] == ("room:528/template:0x088C93A0", "ROCKY")
    assert trace["short_bonkers_hammer"]["sources"][0][:2] == ("room:515/template:0x088C9FB4", "BONKERS")
    assert trace["short_flamer_burning"]["sources"][0][:2] == ("0x088C95C4", "FLAMER")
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
        assert chest.item is not None and chest.item.name == "Energy Drink"
        graph_ids = _candidate_graphs(row, bool(keys))  # type: ignore[no-untyped-call]
        evaluate = TraversalGraph.evaluate

        def only_cabbage(graph: TraversalGraph, *args: Any, **kwargs: Any) -> Any:
            if id(graph) in graph_ids:
                kwargs["advanced_logic"] = False
                kwargs["enforce_carry_limit"] = True
            return evaluate(graph, *args, **kwargs)

        with monkeypatch.context() as probe:
            probe.setattr(TraversalGraph, "evaluate", only_cabbage)
            capped = _target_reach(original, row, _swept_state(original))  # type: ignore[no-untyped-call]
            assert capped == _target_reach(tracker, row, _swept_state(tracker))  # type: ignore[no-untyped-call]
            assert state[1] - capped.checks == {CHECK}
            assert not capped.target and capped.goal
            probe.setattr(traversal, "STANDARD_CARRY_LIMIT", 4)
            restored_four = _target_reach(original, row, _swept_state(original))  # type: ignore[no-untyped-call]
            assert restored_four == _target_reach(tracker, row, _swept_state(tracker))  # type: ignore[no-untyped-call]
            assert restored_four == _target_reach(original, row, state)
            record_property("archived_checks_lost_at_three_crossings", sorted(state[1] - capped.checks))

    candidate = tmp_path / "candidate"
    candidate.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit", True)
        if mode == 2 or weight == 100:
            error: type[Exception]
            if mode == 2 and weight == 100:
                error, message = (KirbyAmCheckAccessibilityError,
                                  r"unavailable even with all inventory=\['Cabbage Cavern Room 09 - Small Chest'\]")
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
        rebuilt = _rebuild_filled_archive(decoded_candidate, regenerated)  # type: ignore[no-untyped-call]
        candidate_state = _swept_state(regenerated)  # type: ignore[no-untyped-call]
        rebuilt_state = _swept_state(rebuilt)  # type: ignore[no-untyped-call]
        assert candidate_state[1:] == rebuilt_state[1:] == (frozenset(decoded_candidate["locations"][1]), True)
        trace = _trace(regenerated, candidate_state[0], bool(keys))
        assert trace == _trace(rebuilt, rebuilt_state[0], bool(keys))
        assert trace["short_bonkers_hammer"]["access"] and trace["short_rocky"]["access"]
        # When the proved n528 source already grants Smash in a keys-off seed,
        # fill need not repair Bonkers into Hammer to satisfy the carry cap.
        if mode == 1 and keys == 0:
            assert trace["short_rocky"]["capped"]
            assert trace["short_rocky"]["sources"][0][-1] == ["Smash"]
        elif mode == 1 and keys:
            # The present bounded repair can supply the new one-room Burning
            # witness instead of changing the unrelated Bonkers output.
            assert trace["short_flamer_burning"]["capped"]
            assert trace["short_flamer_burning"]["sources"][0][-1] == ["Burning"]
            assert not trace["short_bonkers_hammer"]["capped"]
        else:
            assert trace["short_flamer_burning"]["capped"]
            assert trace["short_bonkers_hammer"]["capped"] and trace["short_rocky"]["capped"]
        record_property("capped_source_trace", json.dumps(trace))


@pytest.mark.parametrize("name,seed,mode,source_id,family", [
    ("short_flamer_burning", 105100, 0, "0x088C95C4", "FLAMER"),
    ("short_sparky_burning", 183, 1, "0x088C9654", "SPARKY"),
])
@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_short_fixed_burning_branch_is_independent_in_generator_and_tracker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gating: int,
    keys: int,
    name: str,
    seed: int,
    mode: int,
    source_id: str,
    family: str,
) -> None:
    from types import SimpleNamespace

    from .test_traversal import policy

    options: dict[str, Any] = dict(
        random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
        ability_randomization_mode=mode, room_sanity=0, accessibility="minimal",
    )
    if mode:
        options.update(ability_randomization_no_ability_weight=0, ability_randomization_statues=1,
                       start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, seed, [options])
    tracker = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    locations = frozenset(decoded["locations"][1])
    assert CHECK in locations
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)  # type: ignore[no-untyped-call]
    graph = room_traversal_graph(TARGET, name, bool(keys))
    feeder = "REGION_CABBAGE_CAVERN/ROOM_3_07"
    target_side = "REGION_CABBAGE_CAVERN/ROOM_3_09"
    permission = "Burning Ability"
    assert graph.access_region == feeder
    assert [(s.source_key, s.identity, s.renewable) for s in graph.placements] == [(family, source_id, False)]
    assert graph.required_guaranteed_source == (family, "Burning") and graph.requires_fixed_grant
    assert not graph_items(graph)  # The entire carrier lies within Cabbage after its entry/key.
    nodes = {n.key: n.room for n in graph.nodes}
    transitions = {(nodes[r.source], nodes[r.target]): r for r in graph.routes if r.room_transition}
    assert transitions.keys() == {(514, 501), (501, 510)}
    assert transitions[(501, 510)].required_equipment == frozenset({"Burning"})
    bank, = (r for r in graph.routes if r.capability == "metal")
    assert bank.water_state == "dry" and bank.target in graph.required_targets
    assert not any(r.opens or r.source == "target" for r in graph.routes)
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert resolver.grant(family, lambda _: True).guaranteed == {"Burning"}
        carried = graph.evaluate(resolver, frozenset({permission}), bool(gating), advanced_logic=False)
        assert any(pos.node == "target" and pos.equipped == "Burning" and pos.carried_room_transitions == 1
                   for pos in carried.positions)
        chest = next(loc for loc in multiworld.get_locations(1) if loc.address == CHECK)
        state, _, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
        assert chest.can_reach(state) and state.can_reach_region(format_region_label(feeder), 1)
        if keys:
            no_key = state.copy()
            key = "Cabbage Cavern - Area Key"
            assert no_key.has(key, 1)
            while no_key.has(key, 1):
                no_key.remove(world.create_item(key))
            assert not no_key.can_reach_region(format_region_label(feeder), 1) and not chest.can_reach(no_key)
        simulated = SimpleNamespace(has=lambda name, player: name == permission,
                                    can_reach_region=lambda name, player: name == format_region_label(feeder))
        assert chest.access_rule(cast(CollectionState, simulated))
        simulated.can_reach_region = lambda name, player: name == format_region_label(target_side)
        assert not chest.access_rule(cast(CollectionState, simulated))
        simulated.can_reach_region = lambda name, player: name == format_region_label(feeder)
        simulated.has = lambda *args: False
        assert chest.access_rule(cast(CollectionState, simulated)) is not bool(gating)
        for wrong in (policy(1, pool=["Fire"]), policy(2, pool=["Burning"]), policy(2, pool=["Burning"], weight=100)):
            assert not graph.evaluate(wrong, frozenset({permission}), bool(gating),
                                      allow_documented_retries=True).reaches("target")
        with monkeypatch.context() as cut:
            cut.setattr(chest, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
            assert independent.can_reach_region(format_region_label(feeder), 1)
            assert CHECK not in checks
