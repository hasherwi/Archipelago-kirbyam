# mypy: ignore-errors

"""Staged carry rollout for Wheel Race, Moonlight Warp, and Candy Sound Player."""

import json
import logging

import pytest

from .. import KirbyAmWorld, conditional_routes, wheel_traversal
from ..check_accessibility import KirbyAmCheckAccessibilityError
from ..generation_logging import GENERATION_DIAGNOSTIC
from ..peg_traversal import PEG_ROUTES
from ..traversal import SourcePolicy, TraversalGraph
from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
from ..wheel_traversal import RACE, WEST_LIVE_STATUE
from .test_cutter_progression import _generate
from .test_standard_carry_seed_replay import _candidate_graphs, _rebuild_filled_archive, _swept_state, _target_reach

from .test_warp742_carry_replay import (
    warp_positive_control, warp_random_full_source_gap, warp_random_minimal_entrance_loss,
    warp_shuffle_100_source_search,
)


def _stage_wheel_only_cap(monkeypatch, keys):
    # For Standard test profiles only, opt the candidate into the real source
    # solver and apply the same limit to the installed Wheel graph evaluations.
    # Nothing about the ability source, fill engine, layout, or timer is faked.
    assert not RACE.get("enforce_standard_carry_limit")
    monkeypatch.setitem(RACE, "enforce_standard_carry_limit", True)
    capped = [room_traversal_graph(RACE["id"], witness, keys) for witness in RACE["graphs"]]
    capped.append(conditional_routes.graph(WEST_LIVE_STATUE))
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


def wheel_shuffle_control(monkeypatch, tmp_path, keys):
    opts = _wheel_options(1, 0, keys, 0) | dict(
        ability_randomization_passive_enemies=0, ability_randomization_minibosses=0,
        ability_randomization_boss_spawns=0,
    )
    _stage_wheel_only_cap(monkeypatch, keys)
    if keys:
        without_fill = tmp_path / "no-restrictive-fill"
        without_fill.mkdir()
        from .support.phone_activation_history import use_legacy_single_phone_pool_count

        with monkeypatch.context() as control:
            use_legacy_single_phone_pool_count(control)
            control.setattr(KirbyAmWorld, "fill_hook", lambda *args: None)
            with pytest.raises(KirbyAmCheckAccessibilityError) as error:
                _generate(control, without_fill, 105104, [opts])
        assert "unfilled=[]; unavailable even with all inventory=[]" in str(error.value)
        assert "unreachable from placed progression=['Carrot Castle Room 13 - Small Chest #1'" in str(error.value)
        assert not list(without_fill.glob("output/*.zip"))

    with_fill = tmp_path / "production-fill"
    with_fill.mkdir()
    for world, state in _checked_archive(monkeypatch, with_fill, 105100, opts):
        kirby = world.worlds[1]
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        wheelie = room_traversal_graph(RACE["id"], "local", keys)
        hot_head = room_traversal_graph(RACE["id"], "local_fixed_hot_head_wheel", keys)
        assert policy.grant("WHEELIE", lambda _: True, native_room=140).guaranteed == {"Fighter"}
        provider, = hot_head.placements
        assert (provider.source_key, provider.identity) == ("HOT_HEAD", "0x088B7144")
        assert policy.grant(provider.source_key, lambda _: True, native_room=108).guaranteed == {"Wheel"}
        assert not conditional_routes.live_statue_enabled(WEST_LIVE_STATUE, kirby, policy)
        assert has_graph_access(kirby, state, hot_head) and state.has("Wheel Ability", 1)
        owned = graph_items(hot_head) | {"Wheel Ability"}
        assert not wheelie.evaluate(policy, owned, True, advanced_logic=False).reaches("chest")
        positions = hot_head.evaluate(policy, owned, True, advanced_logic=False).positions
        assert {p.carried_room_transitions for p in positions
                if p.node == "chest" and p.equipped == "Wheel"} == {0}


def wheel_random_100_direct_statue(monkeypatch, tmp_path):
    opts = _wheel_options(2, 100, 0, 1)
    _stage_wheel_only_cap(monkeypatch, 0)
    with_statue = tmp_path / "capped_with_west_statue"
    with_statue.mkdir()
    for world, state in _checked_archive(monkeypatch, with_statue, 1197, opts):
        kirby = world.worlds[1]
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert not policy.grant("WHEELIE", lambda _: True, native_room=140).abilities
        assert conditional_routes.live_statue_enabled(WEST_LIVE_STATUE, kirby, policy)
        graph = conditional_routes.graph(WEST_LIVE_STATUE)
        statue, = graph.placements
        assert statue.source_key == "STATUE:3538FC" and statue.identity.endswith("0x088B7DA0")
        assert has_graph_access(kirby, state, graph) and state.has("Wheel Ability", 1)
        owned = graph_items(graph) | {"Wheel Ability"}
        result = graph.evaluate(policy, owned, True, allow_documented_retries=True, advanced_logic=False)
        assert {p.carried_room_transitions for p in result.positions
                if p.node == "chest" and p.equipped == "Wheel"} == {2}
        for missing in ("Wheel Ability", "Rainbow Route East - Hub Connection"):
            assert not graph.evaluate(policy, owned - {missing}, True, allow_documented_retries=True).reaches("chest")
        no_wheel = SourcePolicy({**policy.policy, "allowed_abilities": ["Sword"]}, True)
        assert not conditional_routes.live_statue_enabled(WEST_LIVE_STATUE, kirby, no_wheel)
        assert not graph.evaluate(no_wheel, owned, True, allow_documented_retries=True).reaches("chest")
        fixed = SourcePolicy(policy.policy, False)
        assert not conditional_routes.live_statue_enabled(WEST_LIVE_STATUE, kirby, fixed)
        assert not graph.evaluate(fixed, owned, True, allow_documented_retries=True).reaches("chest")

    candidate = tmp_path / "capped_without_west_statue"
    candidate.mkdir()
    with monkeypatch.context() as control:
        control.setattr(wheel_traversal, "live_statue_enabled", lambda *_: False)
        with pytest.raises(KirbyAmCheckAccessibilityError) as error:
            _generate(control, candidate, 1197, [opts])
    assert ("unavailable even with all inventory=['Rainbow Route Room 06 (Lower) - Small Chest']; "
            "unreachable from placed progression=[]") in str(error.value)
    assert not list(candidate.glob("output/*.zip"))


def wheel_stock_control(monkeypatch, tmp_path, keys):
    opts = _wheel_options(0, 0, keys, 0)
    _stage_wheel_only_cap(monkeypatch, keys)
    for world, state in _checked_archive(monkeypatch, tmp_path, 105100, opts):
        kirby = world.worlds[1]
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert not conditional_routes.live_statue_enabled(WEST_LIVE_STATUE, kirby, policy)
        graph = room_traversal_graph(RACE["id"], "local", keys)
        assert has_graph_access(kirby, state, graph)
        assert state.has("Wheel Ability", 1)
        owned = graph_items(graph) | {"Wheel Ability"}
        positions = graph.evaluate(policy, owned, True, advanced_logic=False).positions
        assert {p.carried_room_transitions for p in positions if p.node == "chest" and p.equipped == "Wheel"} == {1, 3}
        assert not graph.evaluate(policy, owned - {"Wheel Ability"}, True).reaches("chest")


@pytest.mark.parametrize("replay,inputs,wheel_failure", [
    pytest.param(wheel_stock_control, (0,), None, id="wheel-off-keys-off-pass"),
    pytest.param(wheel_stock_control, (1,), None, id="wheel-off-keys-on-pass"),
    pytest.param(wheel_shuffle_control, (0,), None, id="wheel-shuffle-keys-off-pass"),
    pytest.param(wheel_shuffle_control, (1,), "placed_fill", id="wheel-shuffle-keys-on-fill-control"),
    pytest.param(wheel_random_100_direct_statue, (), "source", id="wheel-random-100-live-west-statue"),
    pytest.param(warp_positive_control, ("off-keys-off", "Burning"), None, id="warp-off-keys-off-pass"),
    pytest.param(warp_positive_control, ("off-completion", "Burning"), None, id="warp-off-full-completion-pass"),
    pytest.param(warp_positive_control, ("shuffle-keys-off", "Stone"), None, id="warp-shuffle-keys-off-pass"),
    pytest.param(warp_positive_control, ("shuffle-keys-on", "Stone"), None, id="warp-shuffle-keys-on-pass"),
    pytest.param(warp_positive_control, ("shuffle-99", "UFO"), None, id="warp-shuffle-99-pass"),
    pytest.param(warp_shuffle_100_source_search, ("shuffle-100-fixed",), None, id="warp-shuffle-100-fixed-search"),
    pytest.param(warp_shuffle_100_source_search, ("shuffle-100-live",), None, id="warp-shuffle-100-live-search"),
    pytest.param(warp_random_minimal_entrance_loss, ("random-keys-off", 25), None,
                 id="warp-random-minimal-entrance-loss"),
    pytest.param(warp_random_minimal_entrance_loss, ("random-100-live", 0), None,
                 id="warp-random-100-live-minimal-entrance-loss"),
    pytest.param(warp_random_full_source_gap, (), None, id="warp-random-full-source-gap"),
])
def test_standard_carry_rollout_matrix(monkeypatch, tmp_path, caplog, replay, inputs, wheel_failure):
    with caplog.at_level(logging.INFO, logger="Kirby & The Amazing Mirror"):
        replay(monkeypatch, tmp_path, *inputs)

    # These two profiles reach the same final audit but fail for different reasons.
    # The helper proves baseline/candidate zip availability separately.
    if wheel_failure is not None:
        records = [json.loads(record.getMessage()[len(GENERATION_DIAGNOSTIC):])
                   for record in caplog.records if record.getMessage().startswith(GENERATION_DIAGNOSTIC)]
        report, = records
        assert report["kind"] == "check_accessibility_failure"
        assert report["stage"] == "final_check_audit"
        assert report["unfilled_checks"] == []
        if wheel_failure == "source":
            assert report["seed"] == 1197
            assert report["without_all_inventory_route"] == ["Rainbow Route Room 06 (Lower) - Small Chest"]
            assert report["stranded_by_placed_progression"] == []
        else:
            assert report["seed"] == 105104
            assert report["without_all_inventory_route"] == []
            assert "Carrot Castle Room 13 - Small Chest #1" in report["stranded_by_placed_progression"]


@pytest.mark.parametrize("mode,weight,keys,statues,verify_fixed_hub_carry", [
    pytest.param(0, 0, 0, 0, False, id="off"),
    pytest.param(1, 0, 1, 0, False, id="shuffle-fixed"),
    pytest.param(1, 100, 0, 1, False, id="shuffle-100-randomized-statues"),
    pytest.param(2, 0, 1, 1, False, id="random-live"),
    pytest.param(2, 100, 0, 1, False, id="random-100-live"),
    pytest.param(2, 100, 1, 0, True, id="random-100-fixed"),
])
def test_candy_sound_player_carry_candidate(monkeypatch, tmp_path, mode, weight, keys, statues, verify_fixed_hub_carry):
    row, = (row for row in PEG_ROUTES if row["id"] == "peg_401_28_30")
    assert not row.get("enforce_standard_carry_limit")
    options = _wheel_options(mode, weight, keys, statues)
    seed = 1197 if weight == 100 else 517
    graph_ids = _candidate_graphs(row, bool(keys)) | _candidate_graphs(row, False)
    evaluate = TraversalGraph.evaluate
    observed = set()

    def observe(graph, *args, **kwargs):
        if id(graph) in graph_ids:
            carry_limited = kwargs.get("enforce_carry_limit")
            if carry_limited is None:
                carry_limited = not kwargs.get("advanced_logic", True)
            observed.add(not carry_limited)
        return evaluate(graph, *args, **kwargs)

    monkeypatch.setattr(TraversalGraph, "evaluate", observe)

    def generate_and_replay(patch, directory, cap):
        observed.clear()
        original, decoded, _ = _generate(patch, directory, seed, [options])
        assert observed == {not cap}
        observed.clear()
        reached = _target_reach(original, row, _swept_state(original))
        assert observed == {not cap}
        observed.clear()
        rebuilt = _rebuild_filled_archive(decoded, original)
        assert _target_reach(rebuilt, row, _swept_state(rebuilt)) == reached
        assert observed == {not cap}
        assert reached.checks == frozenset(decoded["locations"][1]) and reached.goal
        assert reached.target and 3960304 in reached.checks

    baseline = tmp_path / "baseline"
    baseline.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit_modes", [])
        generate_and_replay(patch, baseline, cap=False)

    capped = tmp_path / "capped"
    capped.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(row, "enforce_standard_carry_limit", True)
        generate_and_replay(patch, capped, cap=True)
        if verify_fixed_hub_carry:
            capped_no_master = tmp_path / "capped_no_master"
            capped_no_master.mkdir()
            patch.delitem(row["graphs"], "central_master")
            generate_and_replay(patch, capped_no_master, cap=True)

            capped_no_hub_carry = tmp_path / "capped_no_hub_carry"
            capped_no_hub_carry.mkdir()
            patch.delitem(row["graphs"], "carry")
            with pytest.raises(KirbyAmCheckAccessibilityError) as error:
                _generate(patch, capped_no_hub_carry, seed, [options])
            assert ("unavailable even with all inventory=['Candy Constellation Chest Room 1 - Big Chest']; "
                    "unreachable from placed progression=[]") in str(error.value)
            assert not list(capped_no_hub_carry.glob("output/*.zip"))
