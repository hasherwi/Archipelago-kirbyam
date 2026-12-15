"""708 source-backed terminal plans must not union C's two sides or fresh arrivals."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from BaseClasses import CollectionState, ItemClassification

from .support import source_policy as permission_probe
from .. import traversal_rules as rules
from ..data import data, format_entrance_label, format_region_label, load_json_data
from ..traversal import METAL_BREAKING_ABILITIES, Node, Position, SourcePolicy
from ..traversal_data import graph_items, room_traversal_graph, room_traversal_targets
from .test_metal_goal2 import simulate_burning_gating
from .test_metal_room707 import CENTRAL, CABBAGE, CONNECTIONS, KEYS, PERMISSION
from .test_mini_traversal import make_world
from .test_traversal import policy


LEFT = "REGION_MOONLIGHT_MANSION/ROOM_2_01"
UPPER, RIGHT = LEFT + "_UPPER_PLATFORM", LEFT + "_PAST_METAL_BLOCKS"
BOTTOM_LEFT, BOTTOM_RIGHT = LEFT + "_BOTTOM_LEFT", LEFT + "_BOTTOM_RIGHT"
RIGHT_TOP, CHECK = LEFT + "__LOGIC__RIGHT_TOP", LEFT + "__ROOM_CHECK"
LOWER706 = "REGION_MOONLIGHT_MANSION/ROOM_2_03_LOWER"
MAIN743 = "REGION_MOONLIGHT_MANSION/ROOM_2_11"
DEAD743 = MAIN743 + "_DEAD_END"
SIDES = {LEFT, UPPER, RIGHT, BOTTOM_LEFT, BOTTOM_RIGHT, RIGHT_TOP, CHECK}
TARGETS = {
    "metal_708_forward": (LEFT, RIGHT, "metal_708:706_lower_door"),
    "metal_708_743_main": (RIGHT, BOTTOM_LEFT, "metal_708:743_main_door"),
    "metal_708_743_dead_end": (RIGHT, BOTTOM_RIGHT, "metal_708:743_dead_end_door"),
}


def target_row(identity: str) -> dict[str, Any]:
    return next(row for row in room_traversal_targets("metal") if row["id"] == identity)


@pytest.mark.parametrize("identity", TARGETS)
@pytest.mark.parametrize("witness,access", [("central_statues", CENTRAL), ("cabbage592_statues", CABBAGE)])
@pytest.mark.parametrize("area_keys", [False, True])
def test_actual_source_and_independent_hub_guards(
    monkeypatch: pytest.MonkeyPatch, identity: str, witness: str, access: str, area_keys: bool,
) -> None:
    simulate_burning_gating(monkeypatch)
    graph = room_traversal_graph(identity, witness, area_keys)
    endpoint = TARGETS[identity][2]
    owned = CONNECTIONS | PERMISSION
    if area_keys:
        owned |= KEYS if witness == "central_statues" else KEYS - {"Cabbage Cavern - Area Key"}
    native = SourcePolicy({"mode": 0})
    assert graph.access_region == access
    assert graph.starts == (Position("hub_801" if witness == "central_statues" else "hub_592"),)
    assert graph.evaluate(native, owned, True).reaches(endpoint)
    for missing in owned:
        assert not graph.evaluate(native, owned - {missing}, True).reaches(endpoint), missing
    prefix = room_traversal_graph("metal_707_to_712", witness, area_keys)
    assert graph.placements == prefix.placements
    assert all(not source.node.startswith("metal_708:") for source in graph.placements)
    source = next(source for source in graph.placements if source.identity == "0x088CEFC8")
    assert source.source_key == "STATUE:3538FD" and source.renewable
    assert native.grant("STATUE:353902", lambda _: True).guaranteed == {"Bomb"}
    for bad in (replace(graph, placements=()),
                replace(graph, placements=(replace(source, node=endpoint),)),
                replace(graph, starts=(Position("metal_708:upper_left_arrival"),))):
        assert not bad.evaluate(native, graph_items(graph) | PERMISSION, True).reaches(endpoint)


@pytest.mark.parametrize("identity", TARGETS)
@pytest.mark.parametrize("mode,statues,pool,weight,finite,retry", [
    (0, False, None, 0, True, True), (1, False, ["Hammer"], 0, True, True),
    (1, True, ["Burning"], 0, True, True), (1, True, ["Hammer"], 0, False, False),
    (2, False, ["Hammer"], 100, True, True), (2, True, ["Burning"], 100, True, True),
    (2, True, ["Burning", "Hammer"], 50, False, True),
    (2, True, ["Hammer"], 0, False, False),
])
def test_actual_statue_policy_without_legacy_fallback(
    identity: str, mode: int, statues: bool, pool: list[str] | None,
    weight: int, finite: bool, retry: bool,
) -> None:
    graph = room_traversal_graph(identity, "central_statues")
    resolver = policy(mode, statues=statues, pool=pool, weight=weight)  # type: ignore[no-untyped-call]
    owned = CONNECTIONS | PERMISSION | {"Hammer Ability"}
    assert graph.evaluate(resolver, owned, True).reaches(TARGETS[identity][2]) is finite
    result = graph.evaluate(resolver, owned, True, allow_documented_retries=True)
    assert result.reaches(TARGETS[identity][2]) is retry
    if retry and not finite:
        assert result.retry_assumptions
    assert rules.target_applies(target_row(identity), resolver)


@pytest.mark.parametrize("identity", TARGETS)
@pytest.mark.parametrize("ability", sorted(METAL_BREAKING_ABILITIES | {"Normal"}))
def test_entire_branch_keeps_burning_and_is_terminal(identity: str, ability: str) -> None:
    graph = room_traversal_graph(identity, "central_statues")
    endpoint = TARGETS[identity][2]
    suffix = tuple(route for route in graph.routes if route.target.startswith("metal_708:"))
    assert len(suffix) == 3
    isolated = replace(graph, placements=(), routes=suffix, starts=(Position("hub_790", ability),))
    assert isolated.evaluate(SourcePolicy({"mode": 0}), frozenset(), True).reaches(endpoint) is (ability == "Burning")
    final, = (r for r in suffix if r.capability)
    assert final.source == "metal_708:upper_left_arrival" and final.target == endpoint
    assert final.capability == "metal" and final.allowed_abilities == frozenset({"Burning"})
    assert not any(r.source == endpoint for r in graph.routes)
    assert all(r.opens is None and not r.resets_room_instance and not r.preserves_room_instance
               and not r.recover_dropped_ability and r.uses_object is None for r in suffix)


@pytest.mark.parametrize("identity", TARGETS)
@pytest.mark.parametrize("access", [CENTRAL, CABBAGE, RIGHT_TOP, None])
def test_installed_branch_uses_one_or_target_not_generic_room_access(
    monkeypatch: pytest.MonkeyPatch, identity: str, access: str | None,
) -> None:
    simulate_burning_gating(monkeypatch)
    row = target_row(identity)
    assert (row["region"], row["exit"]) == TARGETS[identity][:2]
    assert "requires_guaranteed_source" not in row
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    target = SimpleNamespace(access_rule=lambda state: state.base)
    indirect: list[str] = []
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy={"mode": 0},
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        multiworld=SimpleNamespace(get_entrance=lambda name, player: target, get_region=lambda name, player: name,
                                   register_indirect_condition=lambda name, entrance: indirect.append(name)),
    )
    rules.install_extra_traversal_rules(world)
    owned = set(CONNECTIONS | KEYS | PERMISSION)
    state = SimpleNamespace(base=True, has=lambda name, player: name in owned,
                            can_reach_region=lambda name, player: access is not None and name == format_region_label(access))
    assert target.access_rule(state) is (access in {CENTRAL, CABBAGE})
    assert set(indirect) == {format_region_label(region) for region in (CENTRAL, CABBAGE, "REGION_MOONLIGHT_MANSION/ROOM_2_ENTRY")}
    owned.remove("Burning Ability")
    assert not target.access_rule(state)
    owned.add("Burning Ability")
    state.base = False
    assert not target.access_rule(state)


@pytest.mark.parametrize("start", sorted(SIDES - {CHECK}))
def test_room_check_sink_cannot_restore_closed_or_unreviewed_routes(start: str) -> None:
    world = make_world(0, 1, room_sanity=1)  # type: ignore[no-untyped-call]
    mw = world.multiworld
    formatted_sides = {format_region_label(side): side for side in SIDES}
    for name in SIDES:
        region = mw.get_region(format_region_label(name), 1)
        region.exits = [edge for edge in region.exits if edge.connected_region.name in formatted_sides]
    mw.get_region("Menu", 1).exits.clear()
    mw.get_region("Menu", 1).connect(mw.get_region(format_region_label(start), 1))
    state = CollectionState(mw)
    expected = {LEFT, UPPER, CHECK} if start in {LEFT, UPPER} else {start, CHECK}
    if start == BOTTOM_RIGHT:
        expected.add(RIGHT_TOP)  # independent Normal ascent, never an exit from the check sink
    assert {name for name in SIDES if state.can_reach_region(format_region_label(name), 1)} == expected
    check, = (loc for loc in mw.get_locations(1) if loc.address == 3961062)
    assert check.can_reach(state) and check.parent_region.name == format_region_label(CHECK)
    assert not mw.get_region(format_region_label(CHECK), 1).exits


def test_exact_arrival_and_return_edges_do_not_cross_c_divider() -> None:
    rooms = load_json_data("regions/rooms.json")
    assert isinstance(rooms, dict)
    assert rooms[LOWER706]["logical_exit_overrides"] == {LEFT: "RIGHT_TOP"}
    assert RIGHT_TOP in data.regions[LOWER706].exits and LEFT not in data.regions[LOWER706].exits
    assert set(data.regions[RIGHT_TOP].exits) == {LOWER706, CHECK, MAIN743, DEAD743}
    assert set(data.regions[BOTTOM_LEFT].exits) == {MAIN743, CHECK}
    assert set(data.regions[BOTTOM_RIGHT].exits) == {DEAD743, RIGHT_TOP, CHECK}
    assert BOTTOM_LEFT in data.regions[MAIN743].exits
    assert BOTTOM_RIGHT in data.regions[DEAD743].exits
    # The new native join uses retained Burning. Do not export it as a generic
    # Normal shortcut from arbitrary main-room or after-lever access.
    assert DEAD743 not in data.regions[MAIN743].exits
    assert not data.regions[DEAD743].locations
    assert not data.regions[DEAD743].events
    assert set(rooms[MAIN743]["locations"]) == {"room_sanity", "LEVER_MOONLIGHT_MANSION_2_11"}
    assert rooms[MAIN743]["locations"]["room_sanity"] == {
        "included": True, "location_id": 3961072, "bit_index": 82,
        "additional_visit_compartments": [DEAD743, MAIN743 + "_AFTER_LEVER"],
    }
    assert rooms[MAIN743]["events"] == ["Activate Lever - Moonlight Mansion Room 11"]
    assert rooms[MAIN743 + "_AFTER_LEVER"]["locations"] == {}
    assert LEFT not in data.regions[RIGHT].exits
    assert rooms[LEFT]["locations"]["room_sanity"] == {
        "included": True, "location_id": 3961062, "bit_index": 72,
        "additional_visit_compartments": [BOTTOM_LEFT, BOTTOM_RIGHT, RIGHT, UPPER],
    }


@pytest.mark.parametrize("start", [MAIN743, MAIN743 + "_AFTER_LEVER"])
def test_arbitrary_main_or_after_lever_access_does_not_grant_dead_end(start: str) -> None:
    world = make_world(0, 1, room_sanity=1)  # type: ignore[no-untyped-call]
    mw = world.multiworld
    allowed = {format_region_label(name) for name in SIDES | {MAIN743, DEAD743, MAIN743 + "_AFTER_LEVER"}}
    for region in mw.get_regions(1):
        region.exits = [edge for edge in region.exits
                        if region.name in allowed and edge.connected_region.name in allowed]
    mw.get_region("Menu", 1).connect(mw.get_region(format_region_label(start), 1))
    state = CollectionState(mw)
    assert state.can_reach_region(format_region_label(start), 1)
    assert not state.can_reach_region(format_region_label(DEAD743), 1)
    assert not state.can_reach_region(format_region_label(BOTTOM_RIGHT), 1)


@pytest.mark.parametrize("missing", [
    "Burning Ability", "Moonlight Mansion - Hub Connection", "Cabbage Cavern West - Hub Connection",
])
def test_required_permission_or_hub_item_cannot_be_borrowed_from743(
    monkeypatch: pytest.MonkeyPatch, missing: str,
) -> None:
    simulate_burning_gating(monkeypatch)
    world = make_world(0, 1)  # type: ignore[no-untyped-call]
    mw = world.multiworld
    allowed = {format_region_label(name) for name in SIDES | {MAIN743, DEAD743, LOWER706}}
    for region in mw.get_regions(1):
        region.exits = [edge for edge in region.exits
                        if region.name in allowed and edge.connected_region.name in allowed]
    menu = mw.get_region("Menu", 1)
    menu.connect(mw.get_region(format_region_label(LEFT), 1))
    menu.connect(mw.get_region(format_region_label(CENTRAL), 1))
    state = CollectionState(mw)
    for name in CONNECTIONS | KEYS | PERMISSION:
        if name != missing:
            state.collect(world.create_item(name), prevent_sweep=True)
    while state.has(missing, 1):
        state.remove(world.create_item(missing))
    downstream = mw.get_location(data.locations["LEVER_MOONLIGHT_MANSION_2_11"].label, 1)
    item = world.create_item(missing)
    item.classification = ItemClassification.progression
    downstream.place_locked_item(item)
    state.sweep_for_advancements(locations=[downstream])
    assert not state.can_reach_region(format_region_label(MAIN743), 1)
    assert not state.has(missing, 1) and downstream not in state.advancements
    state.collect(world.create_item(missing), prevent_sweep=True)
    assert state.can_reach_region(format_region_label(MAIN743), 1) and downstream.can_reach(state)


@pytest.mark.parametrize(("identity", "destination"), [
    ("bomb_708_right_c_main", MAIN743), ("bomb_708_right_c_dead_end", DEAD743),
])
def test_right_top_c_branches_use_exact_local_finite_flamer(
    monkeypatch: pytest.MonkeyPatch, identity: str, destination: str,
) -> None:
    simulate_burning_gating(monkeypatch)
    source_room = "REGION_MOONLIGHT_MANSION/ROOM_2_05"
    row = next(row for row in room_traversal_targets("block") if row["id"] == identity)
    assert (row["region"], row["exit"]) == (RIGHT_TOP, destination)
    assert row["new_connection"] and not row["required_for_generation"]
    for area_keys in (False, True):
        graph = room_traversal_graph(identity, "stock_west_flamer", area_keys)
        assert graph.access_region == source_room
        assert len(graph.placements) == 1
        assert graph.placements[0].source_key == "FLAMER"
        assert graph.placements[0].identity == "0x088BDE80"
        assert sum(r.room_transition for r in graph.routes) == 2
        assert graph.routes[-1].capability == "bomb_708_right_c_burning"
        assert graph.required_targets == {identity + ":c_door"}
        assert rules.graph_succeeds(graph, SourcePolicy({"mode": 0}), PERMISSION, True, retries=False)
        assert not rules.graph_succeeds(graph, SourcePolicy({"mode": 0}), frozenset(), True, retries=False)
        assert rules.graph_succeeds(graph, SourcePolicy({"mode": 0}), frozenset(), False, retries=False)
        assert not rules.graph_succeeds(graph, policy(2, pool=["Beam"]), PERMISSION, True, retries=False)

    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    target = SimpleNamespace(access_rule=lambda state: state.base)
    registered: list[str] = []
    world = SimpleNamespace(
        player=1,
        _enemy_copy_ability_policy={"mode": 0},
        _ability_gating_enabled=lambda: True,
        _area_keys_enabled=lambda: False,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        multiworld=SimpleNamespace(get_entrance=lambda name, player: target,
                                   get_region=lambda name, player: name,
                                   register_indirect_condition=lambda name, entrance: registered.append(name)),
    )
    rules.install_extra_traversal_rules(world)
    state = SimpleNamespace(base=True, has=lambda name, player: name in PERMISSION,
                            can_reach_region=lambda name, player: name == format_region_label(RIGHT_TOP))
    assert registered == [format_region_label(source_room)]
    assert target.access_rule(state) is (destination == DEAD743)
    state.can_reach_region = lambda name, player: name == format_region_label(source_room)
    assert target.access_rule(state)
    state.base = False
    assert not target.access_rule(state)
    state.base = True
    world._enemy_copy_ability_policy = None
    rules.install_extra_traversal_rules(world)
    assert not target.access_rule(state)


@pytest.mark.parametrize("identity", ["bomb_708_right_c_main", "bomb_708_right_c_dead_end"])
@pytest.mark.parametrize("advanced", [False, True])
@pytest.mark.parametrize(("mode", "pool", "weight", "allowed"), [
    (0, None, 0, True),
    (1, ["Burning"], 0, True), (1, ["Fire"], 0, False),
    (2, ["Burning"], 0, True), (2, ["Burning", "Fire"], 0, False),
    (2, ["Burning"], 100, False),
])
def test_installed_right_c_copy_carry_cap(
    monkeypatch: pytest.MonkeyPatch, identity: str, advanced: bool, mode: int,
    pool: list[str] | None, weight: int, allowed: bool,
) -> None:
    rows = tuple(row for row in rules.extra_traversal_targets() if row["native_room"] == 708)
    row = next(row for row in rows if row["id"] == identity)
    assert {r["id"] for r in rows if r.get("enforce_standard_carry_limit")} == {
        "bomb_708_right_c_main", "bomb_708_right_c_dead_end"
    }
    graph = room_traversal_graph(identity, "stock_west_flamer")
    assert len(graph.routes) == 3 and sum(r.room_transition for r in graph.routes) == 2

    # Inject two additional native crossings before the exact capability in
    # the same installed rule. This is a guard test, not a claimed game route.
    first, middle, action = graph.routes
    detour = replace(graph, nodes=graph.nodes + (Node("detour-a", 120), Node("detour-b", 121)),
                     routes=(first, replace(middle, target="detour-a"),
                             replace(middle, source="detour-a", target="detour-b"),
                             replace(middle, source="detour-b"), action))
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    # Isolate the copy witness here; the independent Normal witness is
    # exercised by test_right_top_c_branches_use_exact_local_finite_flamer.
    monkeypatch.setattr(rules, "target_graphs", lambda *args, **kwargs: (graph,))
    target = SimpleNamespace(access_rule=lambda state: True)
    world = SimpleNamespace(
        player=1,
        _enemy_copy_ability_policy=policy(mode, pool=pool, weight=weight).policy,
        _ability_gating_enabled=lambda: True,
        _area_keys_enabled=lambda: False,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False),
                                advanced_logic=SimpleNamespace(value=advanced)),
        multiworld=SimpleNamespace(get_entrance=lambda name, player: target,
                                   get_region=lambda name, player: name,
                                   register_indirect_condition=lambda *_: None),
    )
    state = SimpleNamespace(has=lambda name, player: name in PERMISSION | {"Fire Ability"},
                            can_reach_region=lambda name, player: name == format_region_label(graph.access_region))
    rules.install_extra_traversal_rules(world)
    assert target.access_rule(state) is allowed
    state.has = lambda name, player: False
    assert not target.access_rule(state)
    state.has = lambda name, player: name in PERMISSION | {"Fire Ability"}
    state.can_reach_region = lambda name, player: name == format_region_label(RIGHT_TOP)
    assert not target.access_rule(state)
    state.can_reach_region = lambda name, player: name == format_region_label(graph.access_region)
    target.access_rule = lambda state: True
    monkeypatch.setattr(rules, "target_graphs", lambda *args, **kwargs: (detour,))
    rules.install_extra_traversal_rules(world)
    assert target.access_rule(state) is (allowed and advanced)


@pytest.mark.parametrize("identity", TARGETS)
def test_short_shuffled_golem_missile_distinguishes_all_three_destinations(identity: str) -> None:
    graph = room_traversal_graph(identity, "short_golem_missile")
    resolver = policy(1, pool=["Missile"])
    endpoint = TARGETS[identity][2]
    permission = frozenset({"Missile Ability"})
    assert graph.access_region == "REGION_MOONLIGHT_MANSION/ROOM_2_ENTRY"
    assert [(s.source_key, s.identity) for s in graph.placements] == [("GOLEM", "0x088BC580")]
    assert graph.required_targets == {endpoint}
    result = graph.evaluate(resolver, permission, True, advanced_logic=False)
    assert result.reaches(endpoint)
    assert not any(result.reaches(other) for _, _, other in TARGETS.values() if other != endpoint)
    assert not graph.evaluate(resolver, frozenset(), True, advanced_logic=False).reaches(endpoint)
    assert not graph.evaluate(SourcePolicy({"mode": 0}), permission, True, advanced_logic=False).reaches(endpoint)
    assert sum(r.room_transition for r in graph.routes) == 1
    assert any(r.loses_equipment for r in graph.routes) is (identity == "metal_708_743_dead_end")


@pytest.mark.parametrize("seed,mode,keys,weight,advanced,accessibility", [
    (105100, 0, 0, 0, 0, "minimal"),
    (105100, 1, 1, 0, 0, "minimal"),
    (517, 2, 1, 0, 0, "full"),
    (1197, 2, 0, 100, 0, "minimal"),
    (105100, 0, 1, 0, 1, "full"),
])
def test_right_c_dead_end_carry_cap_preserves_generated_seed_and_tracker(
    monkeypatch, tmp_path, seed, mode, keys, weight, advanced, accessibility,
):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state, _target_reach

    row = next(row for row in rules.extra_traversal_targets() if row["id"] == "bomb_708_right_c_dead_end")
    assert row["region"] == RIGHT_TOP and row["exit"] == DEAD743
    assert row["enforce_standard_carry_limit"] is True
    options = {
        "random_starting_mirror": 0, "ability_randomization_mode": mode,
        "ability_randomization_no_ability_weight": weight, "ability_randomization_statues": 1,
        "ability_gating": 1, "area_keys": keys, "room_sanity": 0,
        "advanced_logic": advanced, "accessibility": accessibility,
    }

    def generate(cap):
        run = tmp_path / ("capped" if cap else "baseline")
        run.mkdir()
        with monkeypatch.context() as patch:
            if not cap:
                patch.setitem(row, "enforce_standard_carry_limit", False)
            original, decoded, _ = _generate(patch, run, seed, [options])
            tracker = _rebuild_filled_archive(decoded, original)
            generated = _target_reach(original, row, _swept_state(original))
            assert generated == _target_reach(tracker, row, _swept_state(tracker))
            assert generated.checks == frozenset(decoded["locations"][1]) and generated.goal
            assert generated.target
            return generated, decoded

    original, base = generate(False)
    capped, verified = generate(True)
    assert capped == original
    for field in ("locations", "slot_data", "precollected_items"):
        assert base[field] == verified[field], field


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 0), (1, 1)])
def test_east_statue_hammer_generation_and_tracker(monkeypatch, tmp_path, gating, keys) -> None:
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 174, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    expected = (frozenset(decoded["locations"][1]), True)
    for world in (original, tracker):
        kirby = world.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        state, checks, goal = _swept_state(world)
        assert (checks, goal) == expected
        assert state.can_reach_region(format_region_label(CENTRAL), 1)
        assert resolver.grant("STATUE:353901", lambda _: True).guaranteed == {"Hammer"}

        for name in ("metal_708_forward", "metal_708_743_dead_end"):
            graph = room_traversal_graph(name, "east_statue_hammer", bool(keys))
            assert graph.access_region == CENTRAL
            source, = graph.placements
            assert source.identity == "0x088BDE14"
            assert sum(route.room_transition for route in graph.routes) == 3  # 2 after the statue
            target, = graph.required_targets
            owned = graph_items(graph) | {"Hammer Ability"}
            rule = rules.witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=True, advanced=False)
            assert graph.evaluate(resolver, owned, bool(gating), advanced_logic=False).reaches(target)
            access = {format_region_label(region) for region in (LEFT, RIGHT, BOTTOM_RIGHT, DEAD743)}
            control = SimpleNamespace(has=lambda item, _: item in owned,
                                      can_reach_region=lambda region, _: region in access)
            assert not rule(control)
            access.add(format_region_label(CENTRAL))
            assert rule(control)
            blocked = graph_items(graph) | {"Hammer Ability"}
            for missing in blocked:
                assert graph.evaluate(resolver, blocked - {missing}, bool(gating), advanced_logic=False).reaches(target) is (
                    not gating and missing == "Hammer Ability"
                ), missing
            assert not replace(graph, placements=(replace(source, node=target),)).evaluate(
                resolver, owned, False).reaches(target)
            no_capability = replace(graph, routes=tuple(route for route in graph.routes if route.capability != "metal"))
            assert not no_capability.evaluate(resolver, owned, False).reaches(target)
            if name == "metal_708_743_dead_end":
                omit_c = replace(graph, routes=tuple(route for route in graph.routes
                                                     if route.target != "metal_708:east_hammer_c_right"))
                assert not omit_c.evaluate(resolver, owned, False).reaches(target)

    assert "east_statue_hammer" not in target_row("metal_708_743_main")["graphs"]


@pytest.mark.parametrize("mode,statues,pool", [(0, False, ["Hammer"]), (1, True, ["Sword"]),
                                              (2, False, ["Hammer"]), (2, True, ["Hammer"])])
def test_east_statue_hammer_fails_for_wrong_or_live_grant(mode, statues, pool) -> None:
    resolver = policy(mode, statues=statues, pool=pool, weight=0)
    grant = resolver.grant("STATUE:353901", lambda _: True)
    assert grant.randomized or grant.guaranteed != {"Hammer"}
    graph = room_traversal_graph("metal_708_743_dead_end", "east_statue_hammer")
    target, = graph.required_targets
    assert not graph.evaluate(resolver, graph_items(graph), False, allow_documented_retries=True).reaches(target)


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_short_frosty_missile_generation_and_tracker(monkeypatch, tmp_path, gating, keys) -> None:
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    identity = "metal_708_743_main"
    name = "short_frosty_missile"
    graph = room_traversal_graph(identity, name, bool(keys))
    endpoint, = graph.required_targets
    assert endpoint == TARGETS[identity][2]
    assert graph.access_region == CENTRAL
    source, = graph.placements
    assert (source.identity, source.source_key) == ("0x088BD6F8", "MR_FROSTY")
    assert sum(route.room_transition for route in graph.routes) == 3  # one after the parent
    assert all(name not in target_row(other)["graphs"] for other in TARGETS if other != identity)
    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_passive_enemies=0, ability_randomization_minibosses=1,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 283, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    owned = graph_items(graph) | {"Missile Ability"}
    for world in (original, tracker):
        kirby = world.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        state, checks, goal = _swept_state(world)
        assert (checks, goal) == (frozenset(decoded["locations"][1]), True)
        assert resolver.grant("MR_FROSTY", lambda _: True).guaranteed == {"Missile"}
        code = data.item_key_to_id["ABILITY_UNLOCK_MISSILE"]
        assert rules.permission_is_progression(kirby, code) is bool(gating)
        rule = rules.witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=True, advanced=False)
        assert state.can_reach_region(format_region_label(MAIN743), 1)
        # Minimal can finish with another MAIN route and skip Missile. Test
        # this exact route on each reconstructed world independently of fill.
        if gating and not state.has("Missile Ability", 1):
            assert not rule(state)
            unlock = kirby.create_item("Missile Ability")
            assert unlock.advancement
            state.collect(unlock, prevent_sweep=True)
        assert rule(state)
        blocked_regions = {format_region_label(region) for region in SIDES | {MAIN743, DEAD743}}
        blocked = SimpleNamespace(has=lambda item, _: item in owned,
                                  can_reach_region=lambda region, _: region in blocked_regions)
        assert not rule(blocked)
        for missing in owned:
            assert graph.evaluate(resolver, owned - {missing}, bool(gating), advanced_logic=False).reaches(endpoint) is (
                not gating and missing == "Missile Ability"
            ), missing
        for omitted in graph.routes:
            reduced = replace(graph, routes=tuple(route for route in graph.routes if route is not omitted))
            assert not reduced.evaluate(resolver, owned, False, advanced_logic=False).reaches(endpoint)
        assert not replace(graph, placements=()).evaluate(resolver, owned, False).reaches(endpoint)


@pytest.mark.parametrize("resolver", [policy(0), policy(1, minibosses=False, pool=["Missile"]),
                                       policy(1, pool=["Hammer"]), policy(2, pool=["Missile"])])
def test_short_frosty_missile_rejects_stock_wrong_and_live_source(resolver) -> None:
    graph = room_traversal_graph("metal_708_743_main", "short_frosty_missile")
    endpoint, = graph.required_targets
    assert not graph.evaluate(resolver, graph_items(graph), False, allow_documented_retries=True).reaches(endpoint)

@pytest.mark.parametrize("mode,minibosses,grant,gating,main_exists,expected", [
    (1, True, "Missile", True, True, True),
    (1, True, "Missile", False, True, False),
    (1, True, "Missile", True, False, False),
    (1, False, "Missile", True, True, False),
    (1, True, "Hammer", True, True, False),
    (2, True, "Missile", True, True, False),
    (0, True, "Missile", True, True, False),
])
def test_frosty_missile_promotion_is_exact(mode, minibosses, grant, gating, main_exists, expected):
    resolver = policy(mode, minibosses=minibosses, pool=[grant])
    called = []

    def get_entrance(name, player):
        called.append((name, player))
        if not main_exists:
            raise KeyError(name)

    world = SimpleNamespace(player=1, _enemy_copy_ability_policy=resolver.policy,
                            _ability_gating_enabled=lambda: gating,
                            multiworld=SimpleNamespace(get_entrance=get_entrance))
    assert permission_probe._route_is_progression(world, "Missile", "moonlight_2_01_frosty_missile",
                                       require_binding=True) is expected
    assert called == ([(format_entrance_label(RIGHT, BOTTOM_LEFT), 1)] if gating else [])
