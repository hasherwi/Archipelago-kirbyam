"""Peppermint 7-19 requires one exact source-backed metal chest route."""

from dataclasses import replace
import random
from types import SimpleNamespace
from typing import Any

import pytest
from BaseClasses import CollectionState, ItemClassification

from .. import traversal_rules as rules
from ..data import data
from ..traversal import METAL_BREAKING_ABILITIES, Position, SourcePolicy
from ..traversal_data import graph_items, room_traversal_graph, room_traversal_targets
from .test_metal_goal2 import simulate_burning_gating
from .test_mini_traversal import make_world
from .test_traversal import policy


TARGET = "metal_216_chest"
OWNER = "REGION_PEPPERMINT_PALACE/ROOM_7_19"
LOCATION = "MINOR_CHEST_PEPPERMINT_PALACE_7_19"
CENTRAL = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"
PEPPERMINT = "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_2"
MISSILE_WITNESS = "peppermint291_local_missile"
MISSILE_END = "metal_216_missile:chest"
MISSILE_PERMISSION = frozenset({"Missile Ability"})
END = "metal_216:chest"
CONNECTIONS = frozenset({"Peppermint Palace East - Hub Connection", "Peppermint Palace West - Hub Connection"})
KEYS = frozenset({"Peppermint Palace - Area Key"})
PERMISSION = frozenset({"Burning Ability"})
WITNESSES = {"central_statues": CENTRAL, "peppermint291_statues": PEPPERMINT}


def target_row() -> dict[str, Any]:
    return next(row for row in room_traversal_targets("metal") if row["id"] == TARGET)


@pytest.mark.parametrize("witness", WITNESSES)
@pytest.mark.parametrize("area_keys", [False, True])
def test_minimal_real291_route_and_exact_missing_guards(
    monkeypatch: pytest.MonkeyPatch, witness: str, area_keys: bool,
) -> None:
    simulate_burning_gating(monkeypatch)
    graph = room_traversal_graph(TARGET, witness, area_keys)
    required = (CONNECTIONS if witness == "central_statues" else frozenset()) | PERMISSION
    if area_keys:
        required |= KEYS if witness == "central_statues" else frozenset()
    resolver = SourcePolicy({"mode": 0})
    assert graph.evaluate(resolver, required, True).reaches(END)
    for missing in required:
        assert not graph.evaluate(resolver, required - {missing}, True).reaches(END), missing
    # No all-hub, Copy Ability Room or unrelated area item is necessary.
    assert graph.access_region == WITNESSES[witness]
    assert not graph.requires_all_hub_switches
    assert graph.starts == (Position("hub_801" if witness == "central_statues" else "hub_291"),)


@pytest.mark.parametrize("mode,statues,pool,weight,finite,retry", [
    (0, False, None, 0, True, True),
    (1, False, ["Hammer"], 0, True, True),
    (1, True, ["Burning"], 0, True, True),
    (1, True, ["Hammer"], 0, False, False),
    (2, False, ["Hammer"], 100, True, True),
    (2, True, ["Burning"], 100, True, True),
    (2, True, ["Burning", "Hammer"], 0, False, True),
    (2, True, ["Burning", "Hammer"], 100, False, True),
    (2, True, ["Hammer"], 0, False, False),
])
def test_exact_statue_policy_and_documented_retouch_only(
    monkeypatch: pytest.MonkeyPatch, mode: int, statues: bool, pool: list[str] | None,
    weight: int, finite: bool, retry: bool,
) -> None:
    simulate_burning_gating(monkeypatch)
    resolver = policy(mode, statues=statues, pool=pool, weight=weight)  # type: ignore[no-untyped-call]
    graph = room_traversal_graph(TARGET, "central_statues")
    owned = CONNECTIONS | PERMISSION | {"Hammer Ability"}
    assert graph.evaluate(resolver, owned, True).reaches(END) is finite
    result = graph.evaluate(resolver, owned, True, allow_documented_retries=True)
    assert result.reaches(END) is retry
    if retry and not finite:
        assert result.retry_assumptions
    # This target is unconditional: unsupported policies cannot fall back to a
    # legacy ungated check. Mode1 feasibility may resample whole policies.
    assert rules.target_applies(target_row(), resolver)
    row = target_row()
    statue_only = {**row, "graphs": {name: row["graphs"][name] for name in WITNESSES}}
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (statue_only,))
    assert rules.static_extra_witness(resolver) is finite


def test_source_identity_and_no_synthetic212_or_local_enemy_credit() -> None:
    graph = room_traversal_graph(TARGET, "central_statues")
    source = next(source for source in graph.placements if source.identity == "0x088C263C")
    assert source.source_key == "STATUE:3538FD" and source.node == "hub_291"
    assert source.renewable and source.retry_evidence
    native = SourcePolicy({"mode": 0})
    assert native.grant(source.source_key, lambda _: True).guaranteed == {"Burning"}
    assert all(source.source_key.startswith("STATUE:") for source in graph.placements)
    assert not any(source.node.startswith("metal_216:") for source in graph.placements)
    assert not any(source.identity == "0x088C103C" for source in graph.placements)
    owned = graph_items(graph) | PERMISSION
    assert not replace(graph, placements=()).evaluate(native, owned, True).reaches(END)
    assert not replace(graph, placements=(replace(source, node=END),)).evaluate(native, owned, True).reaches(END)
    assert not replace(graph, starts=(Position("metal_216:216_right_arrival"),)).evaluate(
        native, owned, True).reaches(END)


@pytest.mark.parametrize("ability", sorted(METAL_BREAKING_ABILITIES | {"Normal"}))
def test_suffix_requires_continuous_burning_and_never_reexports_state(ability: str) -> None:
    graph = room_traversal_graph(TARGET, "central_statues")
    routes = tuple(route for route in graph.routes if route.target.startswith("metal_216:"))
    assert len(routes) == 4
    assert {(route.source, route.target) for route in routes if route.room_transition} == {
        ("hub_291", "metal_216:215_arrival"),
        ("metal_216:215_arrival", "metal_216:212_arrival"),
        ("metal_216:212_arrival", "metal_216:216_right_arrival"),
    }
    final = next(route for route in routes if route.target == END)
    assert final.source == "metal_216:216_right_arrival"
    assert final.capability == "metal" and final.allowed_abilities == frozenset({"Burning"})
    assert all(route.opens is None and not route.recover_dropped_ability and route.uses_object is None
               and not route.preserves_room_instance and not route.resets_room_instance for route in routes)
    assert not any(route.source == END for route in graph.routes)
    isolated = replace(graph, placements=(), routes=routes, starts=(Position("hub_291", ability),))
    result = isolated.evaluate(SourcePolicy({"mode": 0}), frozenset(), True)
    assert result.reaches(END) is (ability == "Burning")
    assert {position.equipped for position in result.positions if position.node == END} <= {"Normal", "Burning"}
    assert any(p.node == END and p.equipped == "Burning" for p in result.positions) is (ability == "Burning")
    underwater = replace(isolated, routes=tuple(
        replace(route, water_state="swimming") if route.capability else route for route in routes))
    assert not underwater.evaluate(SourcePolicy({"mode": 0}), frozenset(), True).reaches(END)


@pytest.mark.parametrize("access", [CENTRAL, PEPPERMINT, None])
def test_one_installed_target_ors_access_alternatives_and_keeps_base_rule(
    monkeypatch: pytest.MonkeyPatch, access: str | None,
) -> None:
    simulate_burning_gating(monkeypatch)
    row = target_row()
    assert row["region"] == OWNER and row["location"] == LOCATION
    assert "requires_guaranteed_source" not in row
    assert len([r for r in room_traversal_targets("metal") if r.get("location") == LOCATION]) == 1
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    target = SimpleNamespace(access_rule=lambda state: state.base)
    indirect: list[str] = []
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy={"mode": 0},
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        multiworld=SimpleNamespace(
            get_location=lambda name, player: target, get_region=lambda name, player: name,
            register_indirect_condition=lambda name, entrance: indirect.append(name),
        ),
    )
    rules.install_extra_traversal_rules(world)
    owned = set(CONNECTIONS | KEYS | PERMISSION)
    state = SimpleNamespace(base=True, has=lambda name, player: name in owned,
                            can_reach_region=lambda name, player: name == access)
    assert target.access_rule(state) is (access is not None)
    assert not indirect  # Location rules are evaluated on demand, not entrance fixed-point edges.
    owned.remove("Burning Ability")
    assert not target.access_rule(state)
    owned.add("Burning Ability")
    state.base = False
    assert not target.access_rule(state)


@pytest.mark.parametrize("withheld", ["Burning Ability", "Peppermint Palace West - Hub Connection"])
def test_actual_ap_permission_and_hub_item_cannot_unlock_their_own_chest(
    monkeypatch: pytest.MonkeyPatch, withheld: str,
) -> None:
    simulate_burning_gating(monkeypatch)
    world = make_world(0, 1)  # type: ignore[no-untyped-call]
    multiworld = world.multiworld
    # Isolate independent Central access. No unrelated overland route may make
    # 291 reachable in this deliberately small self-lock fixture.
    for region in multiworld.regions:
        region.exits.clear()
    menu = multiworld.get_region("Menu", 1)
    menu.connect(multiworld.get_region(OWNER, 1))
    menu.connect(multiworld.get_region(CENTRAL, 1))
    target = multiworld.get_location(data.locations[LOCATION].label, 1)
    state = CollectionState(multiworld)
    for name in CONNECTIONS | KEYS | PERMISSION:
        while state.has(name, 1):
            state.remove(world.create_item(name))
        if name != withheld:
            state.collect(world.create_item(name), prevent_sweep=True)
    item = world.create_item(withheld)
    item.classification = ItemClassification.progression  # Future permission contract fixture only.
    target.place_locked_item(item)
    state.sweep_for_advancements(locations=[target])
    assert not target.can_reach(state) and target not in state.advancements
    assert not state.has(withheld, 1)
    state.collect(world.create_item(withheld), prevent_sweep=True)
    assert target.can_reach(state)


def test_chest_binding_keeps_both_ordinary_exits_and_room_check() -> None:
    world = make_world(0, 1, room_sanity=True)  # type: ignore[no-untyped-call]
    room = data.regions[OWNER]
    assert set(room.exits) == {"REGION_PEPPERMINT_PALACE/ROOM_7_18", "REGION_PEPPERMINT_PALACE/ROOM_7_20"}
    state = CollectionState(world.multiworld)
    for destination in room.exits:
        assert world.multiworld.get_entrance(f"{OWNER} -> {destination}", 1).access_rule(state)
    assert data.locations[LOCATION].source_rom_offset == 0x8C1380
    checks = [location for location in world.multiworld.get_region(OWNER, 1).locations
              if location.address == 3961191]
    assert len(checks) == 1 and checks[0].access_rule(state)


@pytest.mark.parametrize("ability,expected", [("Burning", True), ("Hammer", False)])
def test_gating_off_still_requires_actual_physical_burning(ability: str, expected: bool) -> None:
    graph = room_traversal_graph(TARGET, "peppermint291_statues")
    resolver = policy(1, statues=True, pool=[ability])  # type: ignore[no-untyped-call]
    assert graph.evaluate(resolver, frozenset(), False).reaches(END) is expected


def test_disabled_location_category_does_not_install_a_different_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (target_row(),))

    def missing_location(name: str, player: int) -> None:
        assert name == data.locations[LOCATION].label and player == 1
        raise KeyError(name)

    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy={"mode": 0}, _ability_gating_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        _area_keys_enabled=lambda: False,
        multiworld=SimpleNamespace(get_location=missing_location),
    )
    rules.install_extra_traversal_rules(world)


def test_shuffled_selection_resamples_whole_policy_without_rewriting_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    from .. import logic_aware_shuffle, wheel_traversal
    from ..ability_randomization import build_enemy_copy_ability_policy

    wrong, good = (build_enemy_copy_ability_policy(random.Random(seed), 1, True, True,
                                                   include_passive_enemies=True) for seed in (0, 1))
    assert {key: value for key, value in wrong.items() if key != "seed"} == {
        key: value for key, value in good.items() if key != "seed"}
    monkeypatch.setattr(logic_aware_shuffle, "PEG_ROUTES", ())
    monkeypatch.setattr(wheel_traversal, "static_wheel_witness", lambda _: True)
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (target_row(),))
    calls: list[int] = []

    def candidate() -> dict[str, Any]:
        calls.append(1)
        return good

    assert logic_aware_shuffle.select_source_assignment(wrong, candidate, True, max_attempts=2) is good
    assert calls == [1]
    with pytest.raises(ValueError, match="search budget exhausted"):
        logic_aware_shuffle.select_source_assignment(wrong, lambda: wrong, True, max_attempts=2)


@pytest.mark.parametrize("accessibility", ["full", "minimal"])
def test_unsupported_statue_policy_rejects_or_stays_closed_without_fallback(
    monkeypatch: pytest.MonkeyPatch, accessibility: str,
) -> None:
    from Options import Accessibility

    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (target_row(),))
    resolver = policy(1, statues=True, pool=["Spark"])  # type: ignore[no-untyped-call]
    target = SimpleNamespace(access_rule=lambda state: True)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: False, _area_keys_enabled=lambda: False,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=True),
                                accessibility=Accessibility.from_any(accessibility)),
        multiworld=SimpleNamespace(
            get_location=lambda name, player: target, get_region=lambda name, player: name,
            register_indirect_condition=lambda name, entrance: None,
        ),
    )
    if accessibility == "full":
        with pytest.raises(ValueError, match="No reviewed source witness for metal_216_chest"):
            rules.install_extra_traversal_rules(world)
    else:
        rules.install_extra_traversal_rules(world)
        state = SimpleNamespace(has=lambda name, player: True, can_reach_region=lambda name, player: True)
        assert not target.access_rule(state)


@pytest.mark.parametrize("area_keys", [False, True])
def test_local_kibble_requires_a_guaranteed_parent_grant_and_permission(area_keys: bool) -> None:
    graph = room_traversal_graph(TARGET, MISSILE_WITNESS, area_keys)
    assert graph.access_region == PEPPERMINT
    assert graph.required_guaranteed_source == ("SIR_KIBBLE", "Missile")
    assert len(graph.placements) == 1
    source = graph.placements[0]
    assert (source.source_key, source.identity, source.renewable) == ("SIR_KIBBLE", "0x088C13EC", False)

    missile = policy(1, statues=True, pool=["Missile"])
    assert graph.evaluate(missile, MISSILE_PERMISSION, True, advanced_logic=False).reaches(MISSILE_END)
    result = graph.evaluate(missile, frozenset(), False, advanced_logic=False)
    assert any(p.node == MISSILE_END and p.carried_room_transitions == 0 for p in result.positions)
    assert not graph.evaluate(missile, frozenset(), True).reaches(MISSILE_END)
    for unqualified in (policy(), policy(1, pool=["Cutter"]), policy(2, pool=["Missile", "Cutter"])):
        assert not graph.evaluate(unqualified, MISSILE_PERMISSION, True, True).reaches(MISSILE_END)


def test_guaranteed_peppermint_missile_is_an_independent_generation_alternative(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = policy(1, statues=True, pool=["Missile"])
    row = target_row()
    assert MISSILE_WITNESS not in row.get("advanced_graphs", ())
    assert not any(
        room_traversal_graph(TARGET, witness).evaluate(resolver, frozenset(), False).reaches(END)
        for witness in WITNESSES
    )
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    assert rules.static_extra_witness(resolver)  # No statue can supply Burning in this assignment.
    target = SimpleNamespace(access_rule=lambda state: state.base)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy, ENABLE_MINOR_CHESTS=True,
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=True)),
        multiworld=SimpleNamespace(get_location=lambda name, player: target),
    )
    rules.install_extra_traversal_rules(world)
    state = SimpleNamespace(base=True, has=lambda name, player: name in MISSILE_PERMISSION,
                            can_reach_region=lambda region, player: region == OWNER)
    assert not target.access_rule(state)  # Owning the check's region is not reaching the reviewed side.
    state.can_reach_region = lambda region, player: region == PEPPERMINT
    assert target.access_rule(state)
    state.has = lambda name, player: False
    assert not target.access_rule(state)
    assert rules._permission_predicate(
        world, "Missile", rules._progression_permissions()[0]["peppermint_7_19_local_kibble"],
        rules._progression_permissions()[0],
    )



@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 0), (1, 1)])
def test_local_smash_generator_and_tracker(tmp_path, monkeypatch, gating, keys):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 191, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (frozenset(decoded["locations"][1]), True)
    graph = room_traversal_graph(TARGET, "peppermint291_local_fixed_smash", bool(keys))
    wanted, = graph.required_targets
    owned = frozenset({"Smash Ability"})
    for multiworld in (original, tracker):
        kirby = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert resolver.grant("SIR_KIBBLE", lambda _: True).guaranteed == {"Smash"}
        assert graph.evaluate(resolver, owned, bool(gating), advanced_logic=False).reaches(wanted)
        assert not graph.evaluate(resolver, frozenset(), True).reaches(wanted)
        route = rules.witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=True, advanced=False)
        state = SimpleNamespace(has=lambda item, player: item in owned,
                                can_reach_region=lambda region, player: region == OWNER)
        assert not route(state)
        state.can_reach_region = lambda region, player: region == PEPPERMINT
        assert route(state)
    source, = graph.placements
    assert source.identity == "0x088C13EC"
    assert not graph.routes[-1].room_transition
    for bad in (policy(), policy(1, pool=["Missile"]), policy(2, pool=["Smash"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(wanted)


UFO_WITNESS = "peppermint291_east_fixed_ufo"


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 0), (1, 1)])
def test_east_ufo_matches_generator_and_tracker(tmp_path, monkeypatch, gating, keys):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 279, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (frozenset(decoded["locations"][1]), True)
    assert data.locations[LOCATION].location_id == 3960572
    graph = room_traversal_graph(TARGET, UFO_WITNESS, bool(keys))
    wanted, = graph.required_targets
    source, = graph.placements
    assert (source.identity, source.source_key) == ("0x088C263C", "STATUE:3538FD")
    assert graph.access_region == PEPPERMINT
    assert [route.room_transition for route in graph.routes] == [True, True, True, False]
    assert all(route.required_equipment == {"UFO"} and route.movement is None for route in graph.routes)
    assert graph.routes[-1].water_state == "dry"
    assert graph.routes[-1].allowed_abilities == {"UFO"}
    owned = frozenset({"UFO Ability"}) | (KEYS if keys else frozenset())
    ufo_code = next(code for code, item in data.items.items() if item.label == "UFO Ability")

    for multiworld in (original, tracker):
        kirby = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert resolver.grant(source.source_key, lambda _: True).guaranteed == {"UFO"}
        assert rules.permission_is_progression(kirby, ufo_code) is bool(gating)
        reaches = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node == wanted and p.carried_room_transitions == 3 for p in reaches.positions)
        for missing in owned:
            assert not graph.evaluate(resolver, owned - {missing}, True).reaches(wanted)
        for edge in graph.routes:
            assert not replace(graph, routes=tuple(r for r in graph.routes if r != edge)).evaluate(
                resolver, owned, bool(gating), advanced_logic=False).reaches(wanted)
        route = rules.witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=True, advanced=False)
        state = SimpleNamespace(has=lambda item, player: item in owned,
                                can_reach_region=lambda region, player: region == OWNER)
        assert not route(state)
        state.can_reach_region = lambda region, player: region == PEPPERMINT
        assert route(state)

    fixed = policy(1, statues=True, pool=["UFO"])
    assert graph.evaluate(fixed, owned, True).reaches(wanted)
    for bad in (policy(), policy(1, statues=True, pool=["Burning"]),
                policy(1, statues=False, pool=["UFO"]), policy(2, statues=True, pool=["UFO"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(wanted)


FOLEY_HAMMER_WITNESS = "peppermint291_short_fixed_foley_hammer"


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_short_foley_hammer_matches_generator_and_tracker(tmp_path, monkeypatch, gating, keys):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 176, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (frozenset(decoded["locations"][1]), True)
    check = data.locations[LOCATION]
    assert check.location_id == 3960572 and check.source_rom_offset == 0x8C1380
    graph = room_traversal_graph(TARGET, FOLEY_HAMMER_WITNESS, bool(keys))
    source, = graph.placements
    assert (source.source_key, source.identity, source.renewable) == ("FOLEY", "room:215/template:0x088C125C", False)
    assert graph.access_region == PEPPERMINT
    assert graph.required_guaranteed_source == ("FOLEY", "Hammer") and graph.requires_fixed_grant
    wanted, = graph.required_targets
    assert sum(edge.room_transition for edge in graph.routes) == 3
    assert sum(edge.room_transition and edge.required_equipment == {"Hammer"} for edge in graph.routes) == 2
    bank, = (edge for edge in graph.routes if edge.capability)
    assert bank.target == wanted and bank.allowed_abilities == {"Hammer"} and bank.water_state == "dry"
    assert not any(edge.source == wanted for edge in graph.routes)
    owned = frozenset({"Hammer Ability"}) | (KEYS if keys else frozenset())
    for world in (original, tracker):
        kirby = world.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert resolver.grant("FOLEY", lambda _: True).guaranteed == {"Hammer"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node == wanted and p.carried_room_transitions == 2 for p in result.positions)
        for missing in owned:
            assert not graph.evaluate(resolver, owned - {missing}, True).reaches(wanted)
        assert not replace(graph, placements=()).evaluate(resolver, owned, bool(gating)).reaches(wanted)
        for edge in graph.routes:
            cut = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not cut.evaluate(resolver, owned, bool(gating)).reaches(wanted)
        route = rules.witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=True, advanced=False)
        for side in (OWNER, "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1"):
            state = SimpleNamespace(has=lambda name, player: name in owned,
                                    can_reach_region=lambda region, player: region == side)
            assert not route(state)
        state.can_reach_region = lambda region, player: region == PEPPERMINT
        assert route(state)
    for bad in (policy(), policy(1, pool=["Burning"]), policy(2, pool=["Hammer"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(wanted)
