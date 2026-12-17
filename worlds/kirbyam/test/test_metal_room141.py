"""Native141 arrival sides and independently sourced, directed metal passages."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from BaseClasses import CollectionState

from ..data import data, format_region_label, load_json_data
from ..traversal import METAL_BREAKING_ABILITIES, Position, SourcePolicy
from ..traversal_data import room_traversal_graph, room_traversal_targets
from .test_metal_goal2 import simulate_burning_gating
from .test_mini_traversal import make_world


LOWER = "REGION_RAINBOW_ROUTE/ROOM_1_41"
INNER = LOWER + "_UPPER"
TOP = LOWER + "__LOGIC__TOP_MUSTARD"
EAST = LOWER + "__LOGIC__EAST_MOONLIGHT"
CHECK = LOWER + "__ROOM_CHECK"
SIDES = {LOWER, INNER, TOP, EAST, CHECK}
TARGETS = {
    "metal_141_left_forward": ("local", LOWER, INNER, "0x088B78E8", "metal_141:inner"),
    "metal_141_right_forward": ("lower_carry", INNER, EAST, "0x088B78E8", "metal_141:east"),
    "metal_141_left_reverse": ("local", INNER, LOWER, "0x088B7810", "metal_141:lower_return"),
}


def row_for(identity: str) -> dict[str, Any]:
    return next(row for row in room_traversal_targets("metal") if row["id"] == identity)


@pytest.mark.parametrize("identity", TARGETS)
def test_no_free_equipment_inaccessible_source_or_persistent_opening(
    monkeypatch: pytest.MonkeyPatch, identity: str,
) -> None:
    simulate_burning_gating(monkeypatch)
    witness, owner, destination, source_id, endpoint = TARGETS[identity]
    row = row_for(identity)
    assert (row["region"], row["exit"]) == (owner, destination)
    graph = room_traversal_graph(identity, witness)
    source, = graph.placements
    assert source.identity == source_id and source.source_key == "FLAMER"
    assert not source.renewable and not source.retry_evidence
    assert all(position.equipped == "Normal" for position in graph.starts)
    assert {node.room for node in graph.nodes} == {141}
    assert all(not edge.room_transition and edge.opens is None for edge in graph.routes)
    resolver = SourcePolicy({"mode": 0})
    owned = frozenset({"Burning Ability"})
    assert not graph.evaluate(resolver, frozenset(), True).reaches(endpoint)
    assert graph.evaluate(resolver, owned, True).reaches(endpoint)
    assert not replace(graph, placements=()).evaluate(resolver, owned, True).reaches(endpoint)
    behind = replace(graph, placements=(replace(source, node=endpoint),))
    assert not behind.evaluate(resolver, owned, True).reaches(endpoint)
    backwards = replace(graph, starts=(Position(endpoint),))
    assert not backwards.evaluate(resolver, owned, True).reaches(graph.starts[0].node)


def test_forward_carry_part_reuses_the_same_finite_lower_object() -> None:
    first = room_traversal_graph("metal_141_left_forward", "local")
    second = room_traversal_graph("metal_141_right_forward", "lower_carry")
    assert second.placements == first.placements
    assert second.routes[-len(first.routes):] == first.routes
    assert second.starts == first.starts
    assert second.access_region == LOWER and first.access_region is None
    assert len(first.nodes) == 4 and len(second.nodes) == 6
    assert sum(edge.capability == "metal" for edge in second.routes) == 2


@pytest.mark.parametrize("identity", TARGETS)
@pytest.mark.parametrize("ability", sorted(METAL_BREAKING_ABILITIES))
def test_no_unreviewed_provider_or_swimming_activation(identity: str, ability: str) -> None:
    witness, _, _, _, endpoint = TARGETS[identity]
    graph = room_traversal_graph(identity, witness)
    final = next(edge for edge in graph.routes if edge.target == endpoint)
    assert final.capability == "metal" and final.allowed_abilities == frozenset({"Burning"})
    isolated = replace(graph, placements=(), starts=(Position(final.source, ability),))
    resolver = SourcePolicy({"mode": 0})
    assert isolated.evaluate(resolver, frozenset(), True).reaches(endpoint) is (ability == "Burning")
    wet = replace(isolated, routes=tuple(
        replace(route, water_state="swimming") if route.capability else route for route in isolated.routes))
    assert not wet.evaluate(resolver, frozenset(), True).reaches(endpoint)


@pytest.mark.parametrize("start,without_burning", [
    (LOWER, {LOWER, CHECK}), (INNER, {INNER, TOP, CHECK}),
    (TOP, {TOP, INNER, CHECK}), (EAST, {EAST, TOP, INNER, CHECK}),
])
def test_entry_sides_do_not_grant_lower_source_or_duplicate_room_check(
    monkeypatch: pytest.MonkeyPatch, start: str, without_burning: set[str],
) -> None:
    simulate_burning_gating(monkeypatch)
    world = make_world(0, 1, room_sanity=1)  # type: ignore[no-untyped-call]
    multiworld = world.multiworld
    # Isolate this physical room so unrelated external loops cannot mask a bad
    # internal direction. The actual installed traversal rules remain intact.
    formatted_sides = {format_region_label(side): side for side in SIDES}
    for side in SIDES:
        region = multiworld.get_region(format_region_label(side), 1)
        region.exits = [edge for edge in region.exits
                        if edge.connected_region and edge.connected_region.name in formatted_sides]
    menu = multiworld.get_region("Menu", 1)
    menu.exits.clear()
    menu.connect(multiworld.get_region(format_region_label(start), 1))
    state = CollectionState(multiworld)
    while state.has("Burning Ability", 1):
        state.remove(world.create_item("Burning Ability"))
    assert {side for side in SIDES if state.can_reach_region(format_region_label(side), 1)} == without_burning
    checks = [location for location in multiworld.get_locations(1) if location.address == 3961020]
    assert len(checks) == 1 and checks[0].parent_region.name == format_region_label(CHECK)
    assert checks[0].can_reach(state)
    assert not multiworld.get_region(format_region_label(CHECK), 1).exits
    state.collect(world.create_item("Burning Ability"), prevent_sweep=True)
    assert all(state.can_reach_region(format_region_label(side), 1) for side in SIDES)


def test_native_incoming_overrides_and_unaccepted_door_boundaries() -> None:
    rooms = load_json_data("regions/rooms.json")
    assert isinstance(rooms, dict)
    assert rooms["REGION_MOONLIGHT_MANSION/ROOM_2_16"]["logical_exit_overrides"][LOWER] == "EAST_MOONLIGHT"
    assert rooms["REGION_MUSTARD_MOUNTAIN/ROOM_4_07"]["logical_exit_overrides"][LOWER] == "TOP_MUSTARD"
    assert EAST in data.regions["REGION_MOONLIGHT_MANSION/ROOM_2_16"].exits
    assert TOP in data.regions["REGION_MUSTARD_MOUNTAIN/ROOM_4_07"].exits
    assert LOWER not in data.regions["REGION_MOONLIGHT_MANSION/ROOM_2_16"].exits
    assert LOWER not in data.regions["REGION_MUSTARD_MOUNTAIN/ROOM_4_07"].exits
    assert LOWER in data.regions["REGION_RAINBOW_ROUTE/ROOM_1_40"].exits
    assert LOWER in data.regions["REGION_RAINBOW_ROUTE/ROOM_1_42"].exits
    assert EAST not in data.regions[TOP].exits  # No unproved downward0x0F route.
    assert data.regions[INNER].exit_requirements[TOP] == "can_break_floating_block"
    assert "REGION_MOONLIGHT_MANSION/ROOM_2_16" not in data.regions[EAST].exit_requirements  # Exact Normal target is installed.
    assert "REGION_MUSTARD_MOUNTAIN/ROOM_4_07" not in data.regions[TOP].exit_requirements
    assert {row_for(identity)["exit"] for identity in TARGETS} == {LOWER, INNER, EAST}


def test_native_records_separate_controlled_paths_and_known_limits() -> None:
    root = Path(__file__).parents[1] / "dev-docs"
    record = json.loads((root / "ordinary-141-directed-burning-acceptance.json").read_text())
    observations = record["tile_observations"]
    assert all(tile["tile"] == 0 for tile in observations["actualbanks141"][:8])
    assert [tile["tile"] for tile in observations["reversebank141"][:8]] == [0] * 4 + [245] * 4
    assert "No native144 transition established" in record["results"]["limits"][0]
    join = json.loads((root / "ordinary-141-lower-arrival-join.json").read_text())
    assert join["fixture"]["native_door_record_rom_offset"] == "0x879858"
    assert all(tile["tile"] == 245 for tile in join["remaining_metal"])
    doors = json.loads((root / "ordinary-141-door-topology.json").read_text())
    incoming = {row["source"]: row["spawn_tile"] for row in doors["incoming"]}
    assert incoming == {143: [43, 19], 144: [43, 9], 543: [3, 14], 545: [34, 4]}


def test_reverse_bomb_crossing_starts_with_fresh_intact_wall() -> None:
    root = Path(__file__).parents[1] / "dev-docs"
    record = json.loads((root / "ordinary-141-reverse-bomb-acceptance.json").read_text())
    observations = record["tile_observations"]
    for key in ("freshreversebomb141", "freshinnerclimb141"):
        assert [tile["tile"] for tile in observations[key]] == [241, 241, 242, 245, 245]
    assert [tile["tile"] for tile in observations["freshbombcross141"]] == [0, 0, 0, 245, 245]
    assert record["segments"][0]["parent_controller_state"] == "actualshaft141"
    assert all(not segment["writes"] for segment in record["segments"])
    end = record["segments"][-1]["checkpoints"][-1]
    assert end["room"] == 141 and end["ability"] == 0 and end["hp"] == 6
    assert (end["x"], end["y"]) == (544.9140625, 56.99609375)


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 0), (1, 1)])
def test_west_statue_smash_generation_and_tracker(monkeypatch, tmp_path, gating, keys) -> None:
    from types import SimpleNamespace

    from ..traversal_data import has_graph_access
    from ..traversal_rules import witness_access_rule
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 105100, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)
    for multiworld in (original, tracker):
        kirby = multiworld.worlds[1]
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        state = _swept_state(multiworld)[0]
        assert policy.grant("STATUE:3538FC", lambda _: True).guaranteed == {"Smash"}
        for name in ("metal_141_left_forward", "metal_141_right_forward"):
            graph = room_traversal_graph(name, "west_statue_smash", bool(keys))
            assert has_graph_access(kirby, state, graph)
            assert graph.access_region == "REGION_RAINBOW_ROUTE/ROOM_1_42"
            source, = graph.placements
            assert source.identity == "0x088B7DA0"
            target, = graph.required_targets
            owned = frozenset({"Smash Ability"})
            assert graph.evaluate(policy, owned, bool(gating), advanced_logic=False).reaches(target)
            # Inventory and even the far side cannot bootstrap the west statue.
            reachable = {format_region_label(region) for region in (LOWER, INNER, EAST)}
            control = SimpleNamespace(has=lambda item, _: item in owned,
                                      can_reach_region=lambda region, _: region in reachable)
            route = witness_access_rule(kirby, policy, (graph,), bool(gating), retries=True, advanced=False)
            assert not route(control)
            reachable.add(format_region_label(graph.access_region))
            assert route(control)
            assert graph.evaluate(policy, frozenset(), bool(gating), advanced_logic=False).reaches(target) is (not gating)
            stock = SourcePolicy({"mode": 0})
            assert not graph.evaluate(stock, owned, False, allow_documented_retries=True).reaches(target)
            assert not replace(graph, placements=(replace(source, node=target),)).evaluate(
                policy, owned, False).reaches(target)

    reverse = row_for("metal_141_left_reverse")
    assert "west_statue_smash" not in reverse["graphs"]


@pytest.mark.parametrize("mode,statues,pool", [(0, False, ["Smash"]), (1, True, ["Hammer"]), (2, False, ["Smash"]), (2, True, ["Smash"])])
def test_west_statue_smash_rejects_wrong_or_live_grant(mode, statues, pool) -> None:
    from .test_traversal import policy

    resolver = policy(mode, statues=statues, pool=pool, weight=0)
    grant = resolver.grant("STATUE:3538FC", lambda _: True)
    assert grant.randomized or grant.guaranteed != {"Smash"}
    graph = room_traversal_graph("metal_141_left_forward", "west_statue_smash")
    target, = graph.required_targets
    assert not graph.evaluate(resolver, frozenset(), False, allow_documented_retries=True).reaches(target)
