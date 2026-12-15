"""Beginning Notes requires an actual source and the accepted directed Stone carrier."""

import json
from dataclasses import replace
from random import Random
from types import SimpleNamespace
from typing import Any

import pytest
from BaseClasses import CollectionState, ItemClassification
from test.general import setup_multiworld

from .. import KirbyAmWorld
from .. import traversal_rules as rules
from ..ability_randomization import build_enemy_copy_ability_policy
from ..ability_source_inventory import source_inventory
from ..data import data, format_region_label, load_json_data
from ..traversal import METAL_BREAKING_ABILITIES, Position, SourcePolicy, TraversalGraph
from ..traversal_data import compile_room_graph, graph_items, room_traversal_graph, room_traversal_targets
from .test_metal_room205_statues import simulate_stone_gating
from .test_mini_traversal import make_world
from .test_traversal import policy
from .test_universal_tracker import reconstruct


TARGET = "metal_537_beginning_notes"
OWNER = "REGION_RAINBOW_ROUTE/ROOM_1_39"
LOCATION = "MINOR_CHEST_MUSIC_NOTE_01"
END = "metal_537:chest"
MUSTARD = "REGION_MUSTARD_MOUNTAIN/ROOM_4_01"
CENTRAL = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"
HUB190 = "REGION_RAINBOW_ROUTE/ROOM_1_HUB_1"
CONNECTION = "Rainbow Route East - Hub Connection"
PERMISSION = "Stone Ability"


def target_row() -> dict[str, Any]:
    return next(row for row in room_traversal_targets("metal") if row["id"] == TARGET)


@pytest.mark.parametrize("witness,access,start", [
    ("central_statues", CENTRAL, "hub_801"), ("rainbow190_statues", HUB190, "hub_190"),
])
@pytest.mark.parametrize("area_keys", [False, True])
def test_exact_native190_source_and_minimal_independent_access(
    monkeypatch: pytest.MonkeyPatch, witness: str, access: str, start: str, area_keys: bool,
) -> None:
    simulate_stone_gating(monkeypatch)
    graph = room_traversal_graph(TARGET, witness, area_keys)
    owned = frozenset({PERMISSION, CONNECTION} if witness == "central_statues" else {PERMISSION})
    native = SourcePolicy({"mode": 0})
    assert graph.access_region == access and graph.starts == (Position(start),)
    assert graph.evaluate(native, owned, True).reaches(END)
    for missing in owned:
        assert not graph.evaluate(native, owned - {missing}, True).reaches(END), missing
    source = next(s for s in graph.placements if s.identity == "0x088B7CEC")
    assert source.source_key == "STATUE:353900" and source.node == "hub_190"
    assert native.grant(source.source_key, lambda _: True).guaranteed == {"Stone"}
    assert source.renewable and source.retry_evidence
    assert graph.placements == room_traversal_graph("metal_205_to_209_top", "central_statues").placements
    assert all(s.source_key.startswith("STATUE:") for s in graph.placements)
    assert not any(s.node.startswith("metal_537:") for s in graph.placements)
    # Keep all legitimate hub outcomes; no special-case permission-to-equipment bridge.
    for bad in (replace(graph, placements=()),
                replace(graph, placements=(replace(source, node=END),)),
                replace(graph, starts=(Position("metal_537:537_left_arrival"),))):
        assert not bad.evaluate(native, graph_items(graph) | owned, True).reaches(END)


@pytest.mark.parametrize("mode,statues,pool,weight,finite,retry", [
    (0, False, None, 0, True, True), (1, False, ["Burning"], 0, True, True),
    (1, True, ["Stone"], 0, True, True), (1, True, ["Burning"], 0, False, False),
    (2, False, ["Burning"], 100, True, True), (2, True, ["Stone"], 100, True, True),
    (2, True, ["Stone", "Burning"], 100, False, True),
    (2, True, ["Burning"], 0, False, False),
])
def test_policy_is_actual_statue_grant_not_inventory_or_finite_rng(
    mode: int, statues: bool, pool: list[str] | None, weight: int, finite: bool, retry: bool,
) -> None:
    graph = room_traversal_graph(TARGET, "rainbow190_statues")
    resolver = policy(mode, statues=statues, pool=pool, weight=weight)  # type: ignore[no-untyped-call]
    owned = frozenset({PERMISSION, "Burning Ability"})
    assert graph.evaluate(resolver, owned, True).reaches(END) is finite
    result = graph.evaluate(resolver, owned, True, allow_documented_retries=True)
    assert result.reaches(END) is retry
    if retry and not finite:
        assert result.retry_assumptions
    assert rules.target_applies(target_row(), resolver)
    assert "requires_guaranteed_source" not in target_row()


@pytest.mark.parametrize("ability", sorted(METAL_BREAKING_ABILITIES | {"Normal"}))
def test_six_door_carrier_requires_retained_stone_and_exports_no_room_state(ability: str) -> None:
    graph = room_traversal_graph(TARGET, "central_statues")
    suffix = tuple(r for r in graph.routes if r.target.startswith("metal_537:"))
    assert len(suffix) == 7
    isolated = replace(graph, placements=(), routes=suffix, starts=(Position("hub_190", ability),))
    assert isolated.evaluate(SourcePolicy({"mode": 0}), frozenset(), True).reaches(END) is (ability == "Stone")
    rooms = {n.key: n.room for n in graph.nodes}
    assert {(rooms[r.source], rooms[r.target]) for r in suffix if r.room_transition} == {
        (190, 143), (143, 141), (141, 543), (543, 542), (542, 536), (536, 537)}
    final, = (r for r in suffix if r.capability)
    assert final.allowed_abilities == frozenset({"Stone"}) and final.water_state == "dry"
    assert not any(r.source == END for r in graph.routes)
    assert all(r.opens is None and not r.resets_room_instance and not r.preserves_room_instance
               and not r.recover_dropped_ability and r.uses_object is None for r in suffix)
    wet = replace(isolated, routes=tuple(replace(r, water_state="swimming") if r.capability else r for r in suffix))
    assert not wet.evaluate(SourcePolicy({"mode": 0}), frozenset(), True).reaches(END)


@pytest.mark.parametrize("advanced", [0, 1])
@pytest.mark.parametrize("access", [CENTRAL, HUB190, MUSTARD, OWNER, None])
def test_location_rule_ors_independent_access_without_gating_room_or_exits(
    monkeypatch: pytest.MonkeyPatch, advanced: int, access: str | None,
) -> None:
    simulate_stone_gating(monkeypatch)
    row = target_row()
    assert row["region"] == OWNER and row["location"] == LOCATION
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    target = SimpleNamespace(access_rule=lambda state: state.base)
    indirect: list[str] = []
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy={"mode": 0},
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False),
                                advanced_logic=SimpleNamespace(value=advanced)),
        multiworld=SimpleNamespace(get_location=lambda name, player: target, get_region=lambda name, player: name,
                                   register_indirect_condition=lambda name, entrance: indirect.append(name)),
    )
    rules.install_extra_traversal_rules(world)
    owned = {CONNECTION, PERMISSION}
    state = SimpleNamespace(
        base=True,
        has=lambda name, player: name in owned,
        can_reach_region=lambda name, player: access is not None and name == format_region_label(access),
    )
    assert target.access_rule(state) is (access in {CENTRAL, HUB190} and bool(advanced))
    if advanced:
        owned.remove(PERMISSION)
        assert not target.access_rule(state)
        owned.add(PERMISSION)
    else:
        owned |= {"Missile Ability", "Rainbow Route - Area Key"}
        assert target.access_rule(state) is (access == MUSTARD)
    state.base = False
    assert not target.access_rule(state)
    rooms = load_json_data("regions/rooms.json")
    assert isinstance(rooms, dict)
    assert rooms[OWNER]["exits"] == {
        "REGION_RAINBOW_ROUTE/ROOM_1_38": None,
        "REGION_RAINBOW_ROUTE/ROOM_1_36_HORIZONTAL": None,
    }
    assert data.locations[LOCATION].location_id == 3960514
    assert rooms[OWNER]["locations"]["room_sanity"] == {
        "included": True, "location_id": 3961005, "bit_index": 14}


@pytest.mark.parametrize("advanced,access_region,required_items,missing", [
    (1, CENTRAL, (CONNECTION, PERMISSION), CONNECTION),
    (1, CENTRAL, (CONNECTION, PERMISSION), PERMISSION),
    (0, MUSTARD, ("Missile Ability", "Rainbow Route - Area Key"), "Rainbow Route - Area Key"),
    (0, MUSTARD, ("Missile Ability", "Rainbow Route - Area Key"), "Missile Ability"),
])
def test_required_item_at_beginning_notes_cannot_unlock_itself(
    monkeypatch: pytest.MonkeyPatch,
    advanced: int,
    access_region: str,
    required_items: tuple[str, str],
    missing: str,
) -> None:
    simulate_stone_gating(monkeypatch)
    world = make_world(0, 1, advanced_logic=advanced)  # type: ignore[no-untyped-call]
    mw = world.multiworld
    for region in mw.get_regions(1):
        region.exits.clear()
    mw.get_region("Menu", 1).connect(mw.get_region(format_region_label(OWNER), 1))
    mw.get_region("Menu", 1).connect(mw.get_region(format_region_label(access_region), 1))
    state = CollectionState(mw)
    for name in set(required_items) - {missing}:
        state.collect(world.create_item(name), prevent_sweep=True)
    while state.has(missing, 1):
        state.remove(world.create_item(missing))
    chest = mw.get_location(data.locations[LOCATION].label, 1)
    item = world.create_item(missing)
    item.classification = ItemClassification.progression
    chest.place_locked_item(item)
    state.sweep_for_advancements(locations=[chest])
    assert not chest.can_reach(state) and not state.has(missing, 1)
    state.collect(world.create_item(missing), prevent_sweep=True)
    assert chest.can_reach(state)


@pytest.mark.parametrize("area_keys", [False, True])
def test_stock_bombar_missile_uses_direct_parent_and_exact_rainbow_key(area_keys: bool) -> None:
    graph = room_traversal_graph(TARGET, "stock_bombar_short_missile", area_keys)
    stock = SourcePolicy({"mode": 0})
    permission = "Missile Ability"
    key = "Rainbow Route - Area Key"
    owned = frozenset({permission, key} if area_keys else {permission})
    assert graph.access_region == "REGION_MUSTARD_MOUNTAIN/ROOM_4_01"
    assert [(s.source_key, s.identity, s.renewable) for s in graph.placements] == [
        ("BOMBAR", "0x088C2914", False)]
    assert graph.evaluate(stock, owned, True, advanced_logic=False).reaches(END)
    assert not graph.evaluate(stock, owned - {permission}, True, advanced_logic=False).reaches(END)
    assert graph.evaluate(stock, owned - {key}, True, advanced_logic=False).reaches(END) is not area_keys
    assert not graph.evaluate(policy(1, pool=["Bomb"]), owned, True, advanced_logic=False).reaches(END)
    assert not replace(graph, placements=()).evaluate(stock, owned, True, advanced_logic=False).reaches(END)


@pytest.mark.parametrize("mode,pool,weight,minibosses,boss_spawns,direct,projectile", [
    pytest.param(0, None, 0, True, True, True, True, id="off"),
    pytest.param(1, ["Missile"], 0, True, True, True, True, id="shuffle-matching"),
    pytest.param(1, ["Bomb"], 0, True, True, False, False, id="shuffle-wrong-grant"),
    pytest.param(1, ["Bomb"], 0, False, True, True, False, id="shuffle-excluded-parent-keeps-vanilla"),
    pytest.param(2, ["Missile"], 0, True, True, True, True, id="random-guaranteed"),
    pytest.param(2, ["Missile"], 100, True, True, False, False, id="random-normal"),
    pytest.param(2, ["Bomb"], 100, True, False, False, True, id="random-excluded-projectile-keeps-vanilla"),
])
def test_bombar_direct_grant_and_projectile_use_different_logic_tiers(
    monkeypatch: pytest.MonkeyPatch, mode: int, pool: list[str] | None, weight: int,
    minibosses: bool, boss_spawns: bool, direct: bool, projectile: bool,
) -> None:
    options = {} if pool is None else {"whitelist": pool}
    source_policy = SourcePolicy(build_enemy_copy_ability_policy(
        Random(427), mode, boss_spawns, minibosses, no_ability_weight=weight, **options,
    ))
    permission = frozenset({"Missile Ability"})
    assert "stock_bombar_short_missile" not in target_row().get("advanced_graphs", ())
    whole_route = room_traversal_graph(TARGET, "stock_bombar_short_missile")

    # This is an eligibility fixture, not a physical swallow witness. The real
    # inventory IDs are the defeated parent and one of its documented launch
    # callsites. A zero-crossing graph isolates source tier from carry distance.
    parent_id = "room:539/template:0x088C2914"
    missile_id = f"{parent_id}/encounter:63/src/bombar.c:1260/type:179"
    inventory = source_inventory()
    assert inventory[missile_id]["parent_placement"] == parent_id
    assert inventory[parent_id]["native_grant"] == inventory[missile_id]["native_grant"] == "Missile"
    assert [(source.source_key, source.identity) for source in whole_route.placements] == [
        ("BOMBAR", "0x088C2914")
    ]
    fixture = {
        "version": 1, "status": "reviewed",
        "nodes": [{"id": node, "native_room": 539} for node in ("before_launch", "source", "finish")],
        "starts": ["before_launch"], "required_targets": ["finish"],
        "routes": [
            {"from": "before_launch", "to": "source", "activates_lifetimes": [missile_id],
             "activation_evidence": "Fixture supplies one launched missile in its original room",
             "evidence": "Synthetic zero-carry grant eligibility test"},
            {"from": "source", "to": "finish", "required_equipment": ["Missile"],
             "evidence": "Synthetic zero-carry grant eligibility test"},
        ],
        "sources": [{"node": "source", "inventory_id": missile_id,
                     "acquisition_evidence": "Fixture assumes contact; no physical acquisition claim",
                     "generation_evidence": "Fixture instantiates documented sub_080D9764 launch output",
                     "lifetime_evidence": "Fixture assumes one live finite instance"}],
    }
    assert not any(edge.get("room_transition", False) for edge in fixture["routes"])
    with pytest.raises(ValueError, match="requires Advanced Logic"):
        compile_room_graph(fixture, {}, require_inventory=True)
    launched = compile_room_graph(fixture, {}, advanced=True, require_inventory=True)
    assert [(source.source_key, source.renewable) for source in launched.placements] == [
        ("BOMBAR_MISSILE", False)
    ]

    row = {
        "id": TARGET,
        "graphs": {"stock_bombar_short_missile": {}, "projectile_fixture": fixture},
        "advanced_graphs": ["projectile_fixture"],
    }
    real_graph = rules.room_traversal_graph

    def with_projectile_fixture(target_id: str, witness: str, area_keys: bool = False) -> TraversalGraph:
        if target_id == TARGET and witness == "projectile_fixture":
            return launched
        return real_graph(target_id, witness, area_keys)

    monkeypatch.setattr(rules, "room_traversal_graph", with_projectile_fixture)
    assert rules.target_graphs(row, False, advanced=False) == (whole_route,)
    assert rules.target_graphs(row, False, advanced=True) == (whole_route, launched)
    assert rules.graph_succeeds(whole_route, source_policy, permission, True,
                                retries=False, advanced=False) is direct
    assert rules.graph_succeeds(launched, source_policy, permission, True,
                                retries=False, advanced=True) is projectile
    unlaunched = replace(launched, starts=(Position("source"),))
    assert not rules.graph_succeeds(unlaunched, source_policy, permission, True,
                                    retries=False, advanced=True)
    for graph in (whole_route, launched):
        assert not rules.graph_succeeds(graph, source_policy, frozenset(), True,
                                        retries=False, advanced=True)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_three_crossing_candidate_distinguishes_two_bombar_crossings_from_six_statue_crossings(
    mode: int,
) -> None:
    row = {**target_row(), "enforce_standard_carry_limit": True}
    raw = {"mode": 0} if mode == 0 else build_enemy_copy_ability_policy(
        Random(427), mode, True, False,
    )
    source_policy = SourcePolicy(raw)
    owned = frozenset({PERMISSION, CONNECTION, "Missile Ability", "Rainbow Route - Area Key"})
    for advanced in (False, True):
        carry_limit = rules.target_uses_standard_carry_limit(row, advanced=advanced)
        for witness, reachable in (("central_statues", advanced), ("rainbow190_statues", advanced),
                                   ("stock_bombar_short_missile", True)):
            graph = room_traversal_graph(TARGET, witness, True)
            assert rules.graph_succeeds(graph, source_policy, owned, True, retries=True,
                                        advanced=not carry_limit) is reachable


def enable_candidate_carry_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = rules.extra_traversal_targets()
    candidate = tuple({**row, "enforce_standard_carry_limit": True} if row["id"] == TARGET else row
                      for row in rows)
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: candidate)


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("advanced", [False, True])
def test_candidate_generation_and_tracker_agree_with_native_parent_grant(
    monkeypatch: pytest.MonkeyPatch, mode: int, advanced: bool,
) -> None:
    enable_candidate_carry_limit(monkeypatch)
    original = setup_multiworld(KirbyAmWorld, seed=517, options={
        "ability_randomization_mode": mode, "ability_randomization_minibosses": 0,
        "ability_gating": 1, "advanced_logic": int(advanced), "area_keys": 1,
    })
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))

    def check(world: Any, access: str, names: tuple[str, ...]) -> bool:
        state = SimpleNamespace(has=lambda name, player: name in names,
                                can_reach_region=lambda region, player: region == format_region_label(access))
        return world.get_location(data.locations[LOCATION].label, 1).access_rule(state)

    for mw in (original, reconstruct(slot)):
        assert check(mw, MUSTARD, ("Missile Ability", "Rainbow Route - Area Key"))
        assert not check(mw, MUSTARD, ("Missile Ability",))
        assert check(mw, HUB190, (PERMISSION,)) is advanced
        assert not check(mw, HUB190, ())


def test_random_defaults_need_a_new_standard_witness_before_enforcing_rainbow_carry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options = {"ability_randomization_mode": 2, "ability_gating": 1,
               "advanced_logic": 0, "area_keys": 1}
    original = setup_multiworld(KirbyAmWorld, seed=517, options=options)
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    for mw in (original, reconstruct(slot)):
        chest = mw.get_location(data.locations[LOCATION].label, 1)
        owned = {PERMISSION, "Missile Ability", "Rainbow Route - Area Key"}
        state = SimpleNamespace(has=lambda name, player: name in owned,
                                can_reach_region=lambda region, player: region == format_region_label(HUB190))
        assert chest.access_rule(state)
        state.can_reach_region = lambda region, player: region == format_region_label(MUSTARD)
        assert not chest.access_rule(state)

    enable_candidate_carry_limit(monkeypatch)
    with pytest.raises(ValueError, match=f"No reviewed source witness for {TARGET} in mode 2"):
        setup_multiworld(KirbyAmWorld, seed=517, options=options)



@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_fixed_local_sparky_stone_uses_the_west_feeder_generation_and_tracker(tmp_path, monkeypatch, gating, keys):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 171, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert 3960514 in locations
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)
    graph = room_traversal_graph(TARGET, "local_fixed_sparky_stone", bool(keys))
    expected_access = "REGION_RAINBOW_ROUTE/ROOM_1_38"
    assert graph.access_region == expected_access
    assert not graph_items(graph)  # Both native rooms are in Rainbow Route.
    assert [(source.source_key, source.identity, source.renewable) for source in graph.placements] == [
        ("SPARKY", "0x088B5ED0", False)]
    assert graph.required_guaranteed_source == ("SPARKY", "Stone") and graph.requires_fixed_grant
    nodes = {node.key: node.room for node in graph.nodes}
    assert [(nodes[r.source], nodes[r.target]) for r in graph.routes if r.room_transition] == [(536, 537)]
    assert not any(r.room_transition and r.source == graph.placements[0].node for r in graph.routes)
    assert not any(r.opens or r.source == END for r in graph.routes)
    assert graph.routes[-1].water_state == "dry" and graph.required_targets == {END}
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert resolver.grant("SPARKY", lambda _: True).guaranteed == {"Stone"}
        assert graph.evaluate(resolver, frozenset({PERMISSION}), bool(gating),
                              advanced_logic=False).reaches(END)
        state, _, _ = _swept_state(multiworld)
        chest = multiworld.get_location(data.locations[LOCATION].label, 1)
        assert chest.can_reach(state) and state.can_reach_region(format_region_label(expected_access), 1)
        near = SimpleNamespace(has=lambda name, player: name == PERMISSION,
                               can_reach_region=lambda name, player: name == format_region_label(expected_access))
        assert chest.access_rule(near)
        near.can_reach_region = lambda name, player: name == format_region_label(OWNER)
        assert not chest.access_rule(near)
        near.can_reach_region = lambda name, player: name == format_region_label(expected_access)
        near.has = lambda *args: False
        assert chest.access_rule(near) is not bool(gating)
        for wrong in (policy(0), policy(1, pool=["Spark"]), policy(2, pool=["Stone"]),
                      policy(2, pool=["Stone"], weight=100)):
            assert not graph.evaluate(wrong, frozenset({PERMISSION}), bool(gating),
                                      allow_documented_retries=True).reaches(END)
        with monkeypatch.context() as withheld:
            withheld.setattr(chest, "access_rule", lambda _: False)
            separate, checks, _ = _swept_state(multiworld)
            assert separate.can_reach_region(format_region_label(expected_access), 1)
            assert 3960514 not in checks


def assert_fixed_local_cookin_smash_uses_only_the_west_feeder(worlds, expected, monkeypatch, gating, keys):
    """Check the distinct west-side bank using the shared seed-234 archive."""
    from .test_standard_carry_seed_replay import _swept_state
    from ..traversal_data import has_graph_access

    graph = room_traversal_graph(TARGET, "local_fixed_cookin_smash", bool(keys))
    assert graph.access_region == "REGION_RAINBOW_ROUTE/ROOM_1_38" and not graph_items(graph)
    assert graph.required_guaranteed_source == ("COOKIN", "Smash") and graph.requires_fixed_grant
    source, = graph.placements
    assert (source.source_key, source.identity, source.renewable) == ("COOKIN", "room:537/template:0x088B5F18", False)
    assert [route.room_transition for route in graph.routes] == [True, False, False]
    assert graph.routes[0].required_equipment == {"Normal"}
    bank = graph.routes[-1]
    assert bank.allowed_abilities == {"Smash"} and bank.water_state == "dry" and bank.target == END
    assert all(route.source != END and route.opens is None for route in graph.routes)
    assert 3960514 in expected
    owned = frozenset({"Smash Ability"})

    for multiworld in worlds:
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (expected, True)
        world = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("COOKIN", lambda _: True).guaranteed == {"Smash"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node == END and p.carried_room_transitions == 0 for p in result.positions)
        assert graph.evaluate(resolver, frozenset(), bool(gating)).reaches(END) is not bool(gating)
        assert not replace(graph, placements=()).evaluate(resolver, owned, bool(gating)).reaches(END)
        assert has_graph_access(world, state, graph)
        with monkeypatch.context() as no_target:
            chest = multiworld.get_location(data.locations[LOCATION].label, 1)
            no_target.setattr(chest, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, graph) and 3960514 not in checks

    for bad in (policy(), policy(1, pool=["Stone"]), policy(2, pool=["Smash"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(END)


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_local_sparky_ufo_checks_exact_beginning_notes_from_independent_west(tmp_path, monkeypatch, gating, keys):
    from ..traversal_data import has_graph_access
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, goal="defeat_any_area_boss",
                   area_keys=keys, ability_gating=gating, ability_randomization_mode=1,
                   ability_randomization_no_ability_weight=0, ability_randomization_statues=0,
                   ability_randomization_passive_enemies=0, ability_randomization_minibosses=1,
                   room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 252, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    expected = frozenset(decoded["locations"][1])
    assert 3960514 in expected
    g = room_traversal_graph(TARGET, "local_fixed_sparky_ufo", bool(keys))
    assert g.access_region == "REGION_RAINBOW_ROUTE/ROOM_1_38"
    assert g.requires_fixed_grant and g.required_guaranteed_source == ("SPARKY", "UFO")
    assert not graph_items(g)
    src, = g.placements
    assert (src.identity, src.source_key, src.renewable) == ("0x088B5ED0", "SPARKY", False)
    assert g.routes[0].room_transition and g.routes[0].movement == "ladder"
    assert g.routes[0].required_equipment == {"Normal"}
    assert g.routes[1].required_equipment == {"Normal"}
    bank = g.routes[-1]
    assert bank.allowed_abilities == {"UFO"} and bank.water_state == "dry" and bank.target == END
    assert all(edge.opens is None and edge.source != END for edge in g.routes)
    assert not bank.room_transition and bank.movement is None
    permission = frozenset({"UFO Ability"})

    for multiworld in (original, tracker):
        state, checks, goal = _swept_state(multiworld)
        assert (checks, goal) == (expected, True)
        world = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("SPARKY", lambda _: True).guaranteed == {"UFO"}
        result = g.evaluate(resolver, permission, bool(gating))
        assert any(p.node == END and p.equipped == "UFO" and p.carried_room_transitions == 0
                   for p in result.positions)
        assert g.evaluate(resolver, frozenset(), bool(gating)).reaches(END) is not bool(gating)
        for route in g.routes:
            scoped = replace(g, routes=tuple(edge for edge in g.routes if edge != route))
            assert not scoped.evaluate(resolver, permission, False).reaches(END)
        with monkeypatch.context() as no_target:
            chest = multiworld.get_location(data.locations[LOCATION].label, 1)
            no_target.setattr(chest, "access_rule", lambda _: False)
            independent, without_chest, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, g) and 3960514 not in without_chest

    for wrong in (policy(), policy(1, pool=["Stone"]), policy(2, pool=["UFO"], weight=0)):
        assert not g.evaluate(wrong, permission, False, allow_documented_retries=True).reaches(END)
