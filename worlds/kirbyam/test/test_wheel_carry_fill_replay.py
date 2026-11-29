"""Wheel Race rollout evidence using real fill and exact archived placements."""

import pytest

from .. import KirbyAmWorld
from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..traversal import SourcePolicy, TraversalGraph
from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
from ..wheel_traversal import RACE
from .test_cutter_progression import _generate
from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state, _target_reach


def _stage_wheel_only_cap(monkeypatch, keys):
    # For Standard test profiles only, opt the candidate into the real source
    # solver and apply the same limit to the installed Wheel graph evaluations.
    # Nothing about the ability source, fill engine, layout, or timer is faked.
    monkeypatch.setitem(RACE, "enforce_standard_carry_limit", True)
    capped = [room_traversal_graph(RACE["id"], witness, keys) for witness in RACE["graphs"]]
    evaluate = TraversalGraph.evaluate

    def apply_cap(graph, *args, **kwargs):
        if any(graph is candidate for candidate in capped):
            kwargs["advanced_logic"] = False
        return evaluate(graph, *args, **kwargs)

    monkeypatch.setattr(TraversalGraph, "evaluate", apply_cap)


def _wheel_options(mode, weight, keys, statues):
    return dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys,
                ability_randomization_mode=mode, ability_randomization_no_ability_weight=weight,
                ability_randomization_statues=statues, ability_gating=1, room_sanity=0,
                accessibility="minimal")


def _checked_archive(monkeypatch, output, seed, options):
    original, decoded, _ = _generate(monkeypatch, output, seed, [options])
    rebuilt = _rebuild_filled_archive(decoded, original)
    states = []
    for world in (original, rebuilt):
        swept = _swept_state(world)
        reached = _target_reach(world, RACE, swept)
        assert reached.checks == frozenset(decoded["locations"][1])
        assert reached.goal and reached.target and 3960567 in reached.checks
        assert world.worlds[1].options.accessibility == "minimal"
        states.append(swept[0])
    return zip((original, rebuilt), states)


@pytest.mark.parametrize("keys", [0, 1])
def test_standard_shuffle_wheel_candidate_uses_local_wheelie_and_reachable_fill(monkeypatch, tmp_path, keys):
    opts = _wheel_options(1, 0, keys, 0) | dict(
        ability_randomization_passive_enemies=0, ability_randomization_minibosses=0,
        ability_randomization_boss_spawns=0,
    )
    _stage_wheel_only_cap(monkeypatch, keys)
    if keys:
        without_fill = tmp_path / "no-restrictive-fill"
        without_fill.mkdir()
        with monkeypatch.context() as control:
            control.setattr(KirbyAmWorld, "fill_hook", lambda *args: None)
            with pytest.raises(KirbyAmCheckAccessibilityError) as error:
                _generate(control, without_fill, 105100, [opts])
        assert "unfilled=[]; unavailable even with all inventory=[]" in str(error.value)
        assert "unreachable from placed progression=['Area 4 - Hub Room'" in str(error.value)
        assert not list(without_fill.glob("output/*.zip"))

    with_fill = tmp_path / "production-fill"
    with_fill.mkdir()
    for world, state in _checked_archive(monkeypatch, with_fill, 105100, opts):
        kirby = world.worlds[1]
        graph = room_traversal_graph(RACE["id"], "local", keys)
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        wheelie, = graph.placements
        assert wheelie.source_key == "WHEELIE" and wheelie.identity.endswith("0x088B765C")
        assert policy.grant("WHEELIE", lambda _: True, native_room=140).guaranteed == {"Wheel"}
        assert has_graph_access(kirby, state, graph) and state.has("Wheel Ability", 1)
        owned = graph_items(graph) | {"Wheel Ability"}
        assert graph.evaluate(policy, owned, True, advanced_logic=False).reaches("chest")


def test_random_100_wheel_candidate_is_a_source_gap_not_fill(monkeypatch, tmp_path):
    opts = _wheel_options(2, 100, 0, 1)
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    for world, _ in _checked_archive(monkeypatch, baseline, 1197, opts):
        kirby = world.worlds[1]
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        grant = policy.grant("WHEELIE", lambda _: True, native_room=140)
        assert not grant.abilities and grant.can_fail

    candidate = tmp_path / "capped"
    candidate.mkdir()
    _stage_wheel_only_cap(monkeypatch, 0)
    with pytest.raises(KirbyAmCheckAccessibilityError) as error:
        _generate(monkeypatch, candidate, 1197, [opts])
    assert ("unavailable even with all inventory=['Rainbow Route 1-06 (Lower) - Small Chest']; "
            "unreachable from placed progression=[]") in str(error.value)
    assert not list(candidate.glob("output/*.zip"))



@pytest.mark.parametrize("keys", [0, 1])
def test_proven_direct_stock_wheelie_generation_and_tracker(monkeypatch, tmp_path, keys):
    opts = _wheel_options(0, 0, keys, 0)
    for world, state in _checked_archive(monkeypatch, tmp_path, 105100, opts):
        kirby = world.worlds[1]
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        graph = room_traversal_graph(RACE["id"], "local", keys)
        assert has_graph_access(kirby, state, graph)
        assert state.has("Wheel Ability", 1)
        owned = graph_items(graph) | {"Wheel Ability"}
        positions = graph.evaluate(policy, owned, True, advanced_logic=False).positions
        assert {p.carried_room_transitions for p in positions if p.node == "chest" and p.equipped == "Wheel"} == {1, 3}
        assert not graph.evaluate(policy, owned - {"Wheel Ability"}, True).reaches("chest")
