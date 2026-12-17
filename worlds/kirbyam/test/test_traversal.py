"""Traversal contracts: equipment, source policy and room-instance state."""

from collections.abc import Iterable

from dataclasses import replace
import random
from typing import Any

import pytest

from ..ability_randomization import build_enemy_copy_ability_policy
from ..enemy_ability_data import ABILITY_NAME_TO_ID, ABILITY_SOURCES
from ..enemy_ability_runtime_patch import build_enemy_copy_runtime_patch_writes
from ..traversal import (
    Node, Placement, Position, Route, SourcePolicy, compile_traversal_graph,
    reachable_positions, validated_assignment, TraversalResult,
)


def policy(mode: int = 0, minibosses: bool = True, statues: bool = False,
           weight: int = 0, pool: list[str] | None = None) -> SourcePolicy:
    kwargs: dict[str, Any] = {} if pool is None else {"whitelist": pool}
    raw = build_enemy_copy_ability_policy(
        random.Random(427), mode, True, minibosses, 
        include_passive_enemies=True, no_ability_weight=weight, **kwargs,
    )
    return SourcePolicy(raw, statues)


def run(routes: Iterable[Route], sources: Iterable[Placement] = (),
        starts: Iterable[Position] = (Position("pre"),), owned: frozenset[str] = frozenset(), gating: bool = True,
        source_policy: SourcePolicy | None = None, retry: bool = False) -> TraversalResult:
    return reachable_positions(
        [Node("pre", 1), Node("post", 1), Node("other", 2)], routes, sources, starts,
        source_policy or policy(), owned, gating, retry,
    )


PEG = Route("pre", "post", "peg", "peg_1")


@pytest.mark.parametrize("mode", [0, 1])
@pytest.mark.parametrize("minibosses", [False, True])
def test_sources_match_actual_rom_writes(mode: int, minibosses: bool) -> None:
    resolver = policy(mode, minibosses=minibosses)
    writes = build_enemy_copy_runtime_patch_writes(resolver.policy)
    for source in ABILITY_SOURCES:
        if not source.can_be_swallowed:
            continue
        actual = resolver.grant(source.key, lambda _: True)
        expected = writes.get(source.addresses[0], source.default_ability_id)
        assert actual.guaranteed == frozenset(
            name for name, ability_id in ABILITY_NAME_TO_ID.items() if ability_id == expected and name != "Normal"
        )


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_minny_always_grants_native_mini(mode: int) -> None:
    assert policy(mode).grant("MINNY", lambda _: True).guaranteed == {"Mini"}


def test_unlock_is_not_equipment_or_a_source() -> None:
    assert not run([PEG], owned=frozenset({"Hammer Ability"})).reaches("post")


def test_source_behind_peg_cannot_bootstrap_itself() -> None:
    assert not run([PEG], [Placement("post", "ROCKY")], owned=frozenset({"Stone Ability"})).reaches("post")


def test_source_before_peg_and_carried_source_work() -> None:
    assert not run([PEG], [Placement("pre", "ROCKY")]).reaches("post")
    assert run([PEG], [Placement("pre", "ROCKY")], owned=frozenset({"Stone Ability"})).reaches("post")
    assert run([PEG], starts=[Position("pre", "Stone")]).reaches("post")


@pytest.mark.parametrize("gating", [False, True])
def test_hammer_permission_applies_at_acquisition(gating: bool) -> None:
    sources = [Placement("pre", "BONKERS")]
    assert run([PEG], sources, gating=gating).reaches("post") == (not gating)
    assert run([PEG], sources, owned=frozenset({"Hammer Ability"}), gating=gating).reaches("post")


def test_acquisition_requirements_not_just_object_presence() -> None:
    sources = [Placement("pre", "BONKERS", frozenset({"Defeat local miniboss"}))]
    assert not run([PEG], sources, gating=False).reaches("post")
    assert run([PEG], sources, owned=frozenset({"Defeat local miniboss"}), gating=False).reaches("post")


def test_reverse_bypass_and_unaffected_exit() -> None:
    routes = [PEG, Route("post", "pre"), Route("pre", "other")]
    result = run(routes)
    assert result.reaches("other") and not result.reaches("post")
    assert run(routes, starts=[Position("post")]).reaches("pre")


def test_mini_clears_on_native_room_transition_not_compartment_change() -> None:
    routes = [Route("pre", "post", "mini_corridor"), Route("post", "other")]
    result = run(routes, [Placement("pre", "MINNY")], owned=frozenset({"Mini Ability"}))
    assert any(p.node == "post" and p.equipped == "Mini" for p in result.positions)
    assert Position("other", "Mini") not in result.positions
    assert any(p.node == "other" and p.equipped == "Normal" for p in result.positions)


def test_one_equipped_ability_and_open_peg_persists_only_in_room() -> None:
    routes = [PEG, Route("post", "pre", "peg", "peg_1"), Route("post", "other")]
    result = run(routes, [Placement("post", "WHEELIE")], starts=[Position("pre", "Stone")],
                 owned=frozenset({"Wheel Ability"}))
    assert any(p.node == "pre" and p.equipped == "Wheel" and p.opened == {"peg_1"} for p in result.positions)
    assert any(p.node == "other" and p.equipped == "Wheel" for p in result.positions)
    assert all(not p.opened for p in result.positions if p.node == "other")
    # A fresh room instance has no inherited peg event.
    assert not run([PEG], starts=[Position("pre", "Wheel")]).reaches("post")


def test_random_pool_is_not_a_deterministic_grant() -> None:
    resolver = policy(2, pool=["Hammer", "Stone"])
    grant = resolver.grant("ROCKY", lambda _: True)
    assert grant.abilities == {"Hammer", "Stone"}
    assert grant.randomized and not grant.guaranteed
    result = run([PEG], [Placement("pre", "ROCKY")], source_policy=resolver, gating=False)
    assert result.reaches("post")  # Every outcome solves this capability.
    assert not any(p.node == "pre" and p.equipped == "Hammer" for p in result.positions)
    assert not any(p.node == "pre" and p.equipped == "Stone" for p in result.positions)


def test_uncertain_equipment_is_not_simultaneous_or_chosen_equipment() -> None:
    resolver = policy(2, pool=["Hammer", "Stone"])
    routes = [PEG, Route("post", "other", "peg", allowed_abilities=frozenset({"Hammer"}))]
    result = run(routes, [Placement("pre", "ROCKY")], source_policy=resolver, gating=False)
    assert result.reaches("post")
    assert not result.reaches("other")


def test_mixed_peg_and_wheel_outputs_cannot_be_union_planned() -> None:
    resolver = policy(2, pool=["Stone", "Wheel"])
    routes = [PEG, Route("post", "other", "wheel_race")]
    result = run(routes, [Placement("pre", "ROCKY")], source_policy=resolver, gating=False)
    assert not result.reaches("post")
    assert not result.reaches("other")


def test_runtime_gate_filter_does_not_create_monotone_finite_guarantee() -> None:
    resolver = policy(2, pool=["Hammer", "Stone"])
    assert resolver.grant("ROCKY", lambda a: a == "Stone").guaranteed == frozenset({"Stone"})
    result = run([PEG], [Placement("pre", "ROCKY")], source_policy=resolver,
                 owned=frozenset({"Stone Ability"}))
    assert not result.reaches("post")
    # Full permissions retain the common capability without choosing an outcome.
    result = run([PEG], [Placement("pre", "ROCKY")], source_policy=resolver,
                 owned=frozenset({"Stone Ability", "Hammer Ability"}))
    assert result.reaches("post")


def test_cannon_selftransition_clears_mini_and_room_local_state() -> None:
    result = run([Route("pre", "post", room_transition=True)],
                 starts=[Position("pre", "Mini", frozenset({"peg_1"}))])
    assert Position("post", "Normal") in result.positions
    assert not any(p.equipped == "Mini" or p.opened for p in result.positions if p.node == "post")


def test_retry_requires_both_opt_in_and_placement_evidence() -> None:
    resolver = policy(2, pool=["Stone", "Wheel"])
    source = Placement("pre", "ROCKY", renewable=True,
                       retry_evidence="Fixture: safe renewable source, conditional eventual roll")
    assert not run([PEG], [source], source_policy=resolver,
                   owned=frozenset({"Wheel Ability", "Stone Ability"})).reaches("post")
    assert not run([PEG], [Placement("pre", "ROCKY")], source_policy=resolver, retry=True,
                   owned=frozenset({"Wheel Ability", "Stone Ability"})).reaches("post")
    result = run([PEG], [source], source_policy=resolver, retry=True,
                 owned=frozenset({"Wheel Ability", "Stone Ability"}))
    assert result.reaches("post")
    assert result.retry_assumptions == {source.retry_evidence}


def test_weight_100_cannot_acquire_an_initial_ability_even_with_retries() -> None:
    resolver = policy(2, weight=100, pool=["Stone"])
    assert not run([PEG], [Placement("pre", "ROCKY", retry_evidence="Repeatable")],
                   source_policy=resolver, retry=True, owned=frozenset({"Stone Ability"})).reaches("post")


def test_random_statue_ignores_enemy_weight_and_filters_locked_pool() -> None:
    resolver = policy(2, statues=True, weight=100, pool=["Stone", "Hammer"])
    assert resolver.grant("STATUE:353900", lambda ability: ability == "Stone").guaranteed == {"Stone"}
    assert not resolver.grant("STATUE:353900", lambda _: False).guaranteed


def test_statue_toggle_off_is_vanilla_even_in_random_mode() -> None:
    assert policy(2, statues=False).grant("STATUE:353900", lambda _: True).guaranteed == {"Stone"}


def test_invalid_cross_room_peg_event_is_rejected() -> None:
    with pytest.raises(ValueError, match="room-local"):
        run([Route("pre", "other", "peg", "peg_1")])


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_olive_drop_inhale_recover_sequence(mode: int) -> None:
    route = Route("pre", "post", "mini_corridor", recover_dropped_ability=True)
    result = run([route], [Placement("pre", "MINNY")], source_policy=policy(mode),
                 owned=frozenset({"Mini Ability"}))
    assert result.reaches("post")


def test_only_raw_mini_star_ignores_weight_100_and_is_not_an_initial_source() -> None:
    resolver = policy(2, weight=100, pool=["Mini"])
    assert not resolver.dropped_star_grant("Normal", lambda _: True).abilities
    assert not resolver.dropped_star_grant("Stone", lambda _: True).guaranteed
    assert resolver.dropped_star_grant("Mini", lambda _: True).guaranteed == {"Mini"}
    assert not resolver.dropped_star_grant("Mini", lambda _: False).guaranteed


def mini_fixture() -> dict[str, Any]:
    return {
        "version": 1, "status": "reviewed",
        "nodes": [{"id": "local", "native_room": 321}, {"id": "lower", "native_room": 321}],
        "routes": [{"from": "local", "to": "lower", "capability": "mini_corridor",
                    "evidence": "Fixture based on native 0x59 corridor: 321 (12,26)-(13,26)"}],
        "sources": [{"node": "local", "source_key": "MINNY",
                     "acquisition_evidence": "Fixture: local canonical Minny approach"}],
        "starts": ["local"], "required_targets": ["lower"],
    }


def test_compiler_rejects_unreviewed_research() -> None:
    payload = mini_fixture()
    payload["status"] = "unresolved"
    with pytest.raises(ValueError, match="reviewed"):
        compile_traversal_graph(payload)


def test_compiler_requires_acquisition_evidence() -> None:
    payload = mini_fixture()
    del payload["sources"][0]["acquisition_evidence"]
    with pytest.raises(ValueError, match="acquisition evidence"):
        compile_traversal_graph(payload)


def test_assignment_retries_use_factory_without_forcing_source_outputs() -> None:
    graph = compile_traversal_graph(mini_fixture())
    rng = random.Random(713)
    produced = []

    def candidate() -> SourcePolicy:
        resolver = SourcePolicy(build_enemy_copy_ability_policy(
            rng, 1, True, True, whitelist=["Mini", "Stone"], no_ability_weight=0,
        ))
        produced.append(resolver)
        return resolver

    resolver, attempts = validated_assignment(graph, candidate, frozenset({"Mini Ability"}), True)
    assert resolver is produced[-1] and attempts == len(produced)
    assert resolver.grant("MINNY", lambda _: True).guaranteed == {"Mini"}
    assert resolver.writes == build_enemy_copy_runtime_patch_writes(resolver.policy)


def test_live_random_is_not_retried_using_fallback_assignments() -> None:
    payload = mini_fixture()
    payload["sources"][0]["source_key"] = "ROCKY"
    graph = compile_traversal_graph(payload)
    calls = []

    def candidate() -> SourcePolicy:
        calls.append(1)
        return policy(2)

    with pytest.raises(ValueError, match="source-backed"):
        validated_assignment(graph, candidate, frozenset({"Mini Ability"}), True)
    assert len(calls) == 1


def test_spent_source_cannot_be_reused_while_peg_stays_open() -> None:
    nodes = [Node(key, 1) for key in ("a", "b", "c", "d")]
    routes = [Route("a", "b", "peg", "first"), Route("b", "c", "wheel_race"),
              Route("c", "d", "peg", "second")]
    sources = [Placement("a", "ROCKY", identity="physical_rocky"), Placement("b", "WHEELIE"),
               Placement("c", "ROCKY", identity="physical_rocky")]
    result = reachable_positions(nodes, routes, sources, [Position("a")], policy(),
                                 owned=frozenset({"Wheel Ability", "Stone Ability"}))
    assert result.reaches("c") and not result.reaches("d")


def test_transition_does_not_renew_sources_without_reset_evidence() -> None:
    initial = Position("pre", "Mini", frozenset({"peg_1"}), frozenset({"physical_rocky"}))
    for route, opened, consumed in [
        (Route("pre", "post", room_transition=True, preserves_room_instance=True),
         {"peg_1"}, {"physical_rocky"}),
        (Route("pre", "post", room_transition=True), set(), {"physical_rocky"}),
        (Route("pre", "post", room_transition=True, resets_room_instance=True), set(), set()),
    ]:
        result = run([route], [Placement("post", "ROCKY", identity="physical_rocky")], starts=[initial])
        assert Position("post", "Normal", frozenset(opened), frozenset(consumed)) in result.positions


def test_compiler_requires_renewable_evidence() -> None:
    payload = mini_fixture()
    payload["sources"][0]["renewable"] = True
    with pytest.raises(ValueError, match="repeatability"):
        compile_traversal_graph(payload)


@pytest.mark.parametrize("renewable", [False, True])
def test_equipment_loss_requires_a_live_reacquisition_source(renewable):
    source = Placement("pre", "ROCKY", identity="rock", renewable=renewable, lifetime="encounter")
    routes = [Route("pre", "post", loses_equipment=True),
              Route("post", "other", required_equipment=frozenset({"Stone"}))]
    assert not run(routes, [source], gating=False, starts=[Position("pre", active=frozenset({"encounter"}))]).reaches("other")
    at_destination = Placement("post", "ROCKY", identity="next-rock", renewable=renewable,
                               lifetime="encounter")
    assert run(routes, [source, at_destination], gating=False, starts=[Position("pre", active=frozenset({"encounter"}))]).reaches("other")
    expired = [Route("pre", "post", loses_equipment=True,
                     ends_lifetimes=frozenset({"encounter"})), routes[1]]
    assert not run(expired, [source, at_destination], gating=False, starts=[Position("pre", active=frozenset({"encounter"}))]).reaches("other")


@pytest.mark.parametrize("revive", [False, True])
@pytest.mark.parametrize("renewable", [False, True])
def test_room_reset_does_not_implicitly_revive_encounter(revive, renewable):
    source = Placement("post", "ROCKY", identity="rock", renewable=renewable, lifetime="encounter")
    routes = [Route("pre", "post", room_transition=True, resets_room_instance=True,
                    revives_lifetimes=frozenset({"encounter"}) if revive else frozenset(),
                    activates_lifetimes=frozenset({"encounter"}) if revive else frozenset()),
              Route("post", "other", required_equipment=frozenset({"Stone"}))]
    result = run(routes, [source], starts=[Position("pre", consumed=frozenset({"rock"}), expired=frozenset({"encounter"}))], gating=False)
    assert result.reaches("other") == revive


def test_lifetime_effects_reject_unknown_or_unevidenced_reset():
    with pytest.raises(ValueError, match="Invalid source lifetime"):
        run([Route("pre", "post", ends_lifetimes=frozenset({"unknown"}))])
    with pytest.raises(ValueError, match="explicit room-instance reset"):
        run([Route("pre", "post", revives_lifetimes=frozenset({"encounter"}))],
            [Placement("pre", "ROCKY", lifetime="encounter")])



def test_revival_cannot_use_a_reset_annotation_without_a_transition():
    with pytest.raises(ValueError, match='actual room-reset transition'):
        run([Route('pre', 'post', resets_room_instance=True,
                   revives_lifetimes=frozenset({'encounter'}))],
            [Placement('pre', 'ROCKY', lifetime='encounter')])


def test_ending_source_lifetime_preserves_equipment_already_acquired():
    result = run([Route('pre', 'post', ends_lifetimes=frozenset({'encounter'})),
                  Route('post', 'other', required_equipment=frozenset({'Stone'}))],
                 [Placement('pre', 'ROCKY', identity='rock', lifetime='encounter')], gating=False,
                 starts=[Position('pre', active=frozenset({'encounter'}))])
    assert result.reaches('other')


@pytest.mark.parametrize("invalid", ["duplicate_ability", "wait", "missing_water", "bad_room", "wrong_consumption"])
def test_json_capability_catalog_rejects_invalid_facts(invalid):
    from ..data import load_json_data
    from ..traversal import load_capability_catalog

    payload = load_json_data("traversal_capabilities.json")
    row = payload["capabilities"]["switch_533_crash_viewport"]
    if invalid == "duplicate_ability":
        row["allowed_abilities"] = ["Crash", "Crash"]
    elif invalid == "wait":
        row["allowed_abilities"] = ["Wait"]
    elif invalid == "missing_water":
        del row["attack_medium"]
    elif invalid == "bad_room":
        row["native_room"] = True
    else:
        row["consumed_abilities"] = ["Bomb"]
    with pytest.raises(ValueError):
        load_capability_catalog(payload)


@pytest.mark.parametrize("bad_hubs", [[], [-1], [801, 801], [True], "801", None])
def test_logic_tiers_rejects_invalid_hub_rooms(bad_hubs):
    from ..data import load_json_data
    from ..traversal import _load_logic_tiers

    tiers = dict(load_json_data("traversal_capabilities.json")["logic_tiers"])
    tiers["hub_rooms"] = bad_hubs
    with pytest.raises(ValueError):
        _load_logic_tiers(tiers)


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("crossings", [3, 4])
def test_standard_carry_limit_counts_native_rooms_in_every_mode(mode, crossings):
    rooms = [100, 101, 102, 102, 103, 104][:crossings + 2]
    nodes = [Node(str(i), room) for i, room in enumerate(rooms)] + [Node("target", rooms[-1])]
    routes = [Route(a.key, b.key, room_transition=(a.room == b.room)) for a, b in zip(nodes, nodes[1:-1])]
    routes += [Route(nodes[-2].key, "target", "wheel_race")]
    start = (Position("0", "Wheel"),)
    for advanced in (False, True):
        result = reachable_positions(nodes, routes, (), start, policy(mode), advanced_logic=advanced)
        assert result.reaches("target") is (advanced or crossings == 3)


@pytest.mark.parametrize("equipment", ["Crash", "Magic"])
def test_crash_and_magic_are_advanced_even_without_carry(equipment):
    nodes = (Node("start", 100), Node("target", 100))
    route = Route("start", "target", required_equipment=frozenset({equipment}))
    start = (Position("start", equipment),)
    assert not reachable_positions(nodes, (route,), (), start, policy(), advanced_logic=False).reaches("target")
    assert reachable_positions(nodes, (route,), (), start, policy(), advanced_logic=True).reaches("target")
    normal_alternative = Route("start", "target", required_equipment=frozenset({"Normal"}))
    assert reachable_positions(nodes, (route, normal_alternative), (), start, policy(),
                               advanced_logic=False).reaches("target")


@pytest.mark.parametrize(("equipment", "capability"), [
    ("Crash", "switch_533_crash_viewport"), ("Magic", "switch_533_magic_meta_knight"),
])
def test_advanced_only_attacks_are_checked_before_consumption(equipment, capability):
    nodes = (Node("start", 533), Node("target", 533))
    route = Route("start", "target", capability)
    start = (Position("start", equipment),)
    assert not reachable_positions(nodes, (route,), (), start, policy(), advanced_logic=False).reaches("target")
    result = reachable_positions(nodes, (route,), (), start, policy(), advanced_logic=True)
    assert any(p.node == "target" and p.equipped == "Normal" for p in result.positions)


def test_new_physical_acquisition_restarts_carry_not_merely_returning_to_a_room():
    nodes = (Node("start", 100), Node("a", 101), Node("b", 102), Node("c", 103), Node("d", 104),
             Node("target", 104))
    routes = tuple(Route(a.key, b.key) for a, b in zip(nodes, nodes[1:-1])) + (Route("d", "target", "wheel_race"),)
    start = (Position("start", "Wheel"),)
    assert not reachable_positions(nodes, routes, (), start, policy(), advanced_logic=False).reaches("target")
    assert reachable_positions(nodes, routes, (Placement("d", "WHEELIE"),), start, policy(),
                               gating=False, advanced_logic=False).reaches("target")


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_directed_carry_counts_all_four_hub_detour_crossings_and_requires_retention(mode):
    # Abstract fixture: the one-way short edge is back to the source, not
    # from it. The forward route crosses into the central hub area and back
    # out, and includes a non-door transport with explicit equipment loss.
    nodes = (Node("source", 111), Node("egress", 112), Node("central_circle", 801),
             Node("area_entry", 211), Node("obstacle", 212), Node("same_room_bank", 212),
             Node("target", 212))
    reverse = Route("obstacle", "source")
    warp_star = Route("egress", "central_circle", room_transition=True)
    routes = (reverse, Route("source", "egress"), warp_star, Route("central_circle", "area_entry"),
              Route("area_entry", "obstacle"), Route("obstacle", "same_room_bank", room_transition=True),
              Route("same_room_bank", "target", "wheel_race"))
    from dataclasses import replace
    starts = (Position("source", "Wheel"),)
    resolver = policy(mode)
    bounded = reachable_positions(nodes, routes, (), starts, resolver, advanced_logic=False)
    arrivals = {n.key: min(p.carried_room_transitions for p in bounded.positions
                           if p.node == n.key and p.equipped == "Wheel")
                for n in nodes if any(p.node == n.key and p.equipped == "Wheel" for p in bounded.positions)}
    assert arrivals == {"source": 0, "egress": 1, "central_circle": 2,
                        "area_entry": 3, "obstacle": 4, "same_room_bank": 4}
    assert not bounded.reaches("target")
    assert reachable_positions(nodes, routes, (), starts, resolver, advanced_logic=True).reaches("target")
    for broken in (tuple(r for r in routes if r is not warp_star),
                   tuple(replace(r, loses_equipment=True) if r is warp_star else r for r in routes)):
        assert not reachable_positions(nodes, broken, (), starts, resolver, advanced_logic=True).reaches("target")


@pytest.mark.parametrize("movement", ["ladder", "standing_crumble_floor"])
@pytest.mark.parametrize("advanced", [False, True])
@pytest.mark.parametrize(("equipment", "can_keep"), [
    ("Normal", True), ("Hammer", True), ("UFO", False), (frozenset({"UFO", "Hammer"}), False),
])
def test_movement_checks_equipment_not_attack_or_unlock(movement, advanced, equipment, can_keep):
    graph = compile_traversal_graph({
        "version": 1, "status": "reviewed",
        "nodes": [{"id": node, "native_room": 1} for node in ("pre", "post", "bypass")],
        "starts": ["pre"], "required_targets": ["post"],
        "routes": [
            {"from": "pre", "to": "post", "movement": movement, "evidence": "Required crossing."},
            {"from": "pre", "to": "bypass", "evidence": "Separate clear flight path."},
        ],
    })
    result = replace(graph, starts=(Position("pre", equipment),)).evaluate(
        policy(), frozenset({"UFO Ability"}), gating=True, advanced_logic=advanced,
    )
    assert result.reaches("post")  # Dropping an ability still lets Normal pass.
    assert any(p.node == "post" and p.equipped == equipment for p in result.positions) is can_keep
    assert any(p.node == "bypass" and p.equipped == equipment for p in result.positions)


@pytest.mark.parametrize("movement,equipment,error", [
    ("unknown", ["Normal"], "Unknown traversal movement"),
    (None, ["Normal"], "Unknown traversal movement"),
    ("ladder", ["UFO"], "Required equipment conflicts"),
    ("standing_crumble_floor", ["Hammer", "UFO"], "Required equipment conflicts"),
])
def test_movement_data_rejects_invalid_or_conflicting_requirements(movement, equipment, error):
    with pytest.raises(ValueError, match=error):
        compile_traversal_graph({
            "version": 1, "status": "reviewed",
            "nodes": [{"id": node, "native_room": 1} for node in ("pre", "post")],
            "starts": ["pre"], "required_targets": ["post"],
            "routes": [{"from": "pre", "to": "post", "movement": movement,
                        "required_equipment": equipment, "evidence": "Required crossing."}],
        })


@pytest.mark.parametrize("advanced", [False, True])
def test_verified_cabbage_ladder_keeps_arena_reachable_but_not_with_ufo(advanced):
    from ..traversal_data import room_traversal_graph

    graph = room_traversal_graph("metal_557_goal1_tomato", "local")
    edge = graph.routes[0]
    assert edge.movement == "ladder" and edge.target.endswith(":arena")
    prefix = replace(graph, routes=(edge,), placements=(), starts=(Position(edge.source, "UFO"),))
    result = prefix.evaluate(policy(), frozenset({"UFO Ability"}), gating=True, advanced_logic=advanced)
    assert any(p.node == edge.target and p.equipped == "Normal" for p in result.positions)
    assert not any(p.node == edge.target and p.equipped == "UFO" for p in result.positions)
