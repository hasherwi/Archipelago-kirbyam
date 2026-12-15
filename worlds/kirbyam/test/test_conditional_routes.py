"""Shared room-authored route guards keep their exact scope and physical weld."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest

from .. import conditional_routes as rules
from ..traversal import TraversalGraph
from ..traversal_data import _room_catalog, _validate_conditional_routes

NativeTileData = tuple[dict[str, int], set[tuple[int, int]]]


@pytest.fixture(scope="module")
def native_tile_data() -> NativeTileData:
    """Use decoded retail evidence without loading dev-docs in the APWorld."""
    docs = Path(__file__).resolve().parents[1] / "dev-docs"
    doors = json.loads((docs / "native-tile-door-inventory.json").read_text(encoding="utf-8"))
    rooms = json.loads((docs / "native-room-wikirby-map.json").read_text(encoding="utf-8"))
    assert doors["schema"] == 1
    assert doors["rom_sha1"] == rooms["rom_sha1"]
    assert doors["source_commit"] == rooms["source_commit"]
    native_regions = {key: room["native_id"] for room in rooms["rooms"] for key in room["ap_keys"]}
    directed_doors = {(int(origin), door["to_native_room"])
                      for origin, entries in doors["doors_by_source_native_room"].items() for door in entries}
    return native_regions, directed_doors


def assert_retail_tile_path(
    name: str, graph: TraversalGraph, endpoint: str, native_tile_data: NativeTileData,
) -> None:
    """Check directed room adjacency, not trigger access or landing compartment."""
    native_regions, directed_doors = native_tile_data
    rooms = {node.key: node.room for node in graph.nodes}
    assert graph.access_region is not None
    assert {rooms[start.node] for start in graph.starts} == {native_regions[graph.access_region]}, name
    assert {rooms[node] for node in graph.required_targets} == {native_regions[endpoint]}, name
    for route in graph.routes:
        crossing = rooms[route.source], rooms[route.target]
        if crossing[0] != crossing[1]:
            assert crossing in directed_doors, f"{name}: no directed retail tile door {crossing[0]} -> {crossing[1]}"


def test_live_statue_route_crossings_match_retail_tile_doors(native_tile_data: NativeTileData) -> None:
    profiles = [(row, profile) for row in _room_catalog()[0]
                for profile in row.get("conditional_routes", ()) if "live_statue" in profile["activation"]]
    assert profiles, "Expected live statue conditional routes"
    for row, profile in profiles:
        name = profile["contract"]
        for index in range(len(profile["witnesses"])):
            assert_retail_tile_path(name, rules.graph(name, index), row.get("exit") or row["region"], native_tile_data)


def test_room16_live_statue_crossings_match_retail_tile_doors(native_tile_data: NativeTileData) -> None:
    _, directed_doors = native_tile_data
    _, profile = rules.contract("mustard_room_4_16_live_statue")
    for index in range(len(profile["witnesses"])):
        graph = rules.graph("mustard_room_4_16_live_statue", index)
        rooms = {node.key: node.room for node in graph.nodes}
        for route in graph.routes:
            crossing = rooms[route.source], rooms[route.target]
            if crossing[0] != crossing[1]:
                assert crossing in directed_doors, f"mustard_room_4_16_live_statue[{index}]: missing door {crossing}"


def test_retail_tile_path_rejects_an_unaudited_intermediate_room(native_tile_data: NativeTileData) -> None:
    name = "rainbow_wheel_race_west_live_statue"
    row, _ = rules.contract(name)
    graph = rules.graph(name)
    changed = replace(graph, nodes=tuple(replace(node, room=110) if node.key == "room_1_07" else node
                                         for node in graph.nodes))
    with pytest.raises(AssertionError, match="no directed retail tile door"):
        assert_retail_tile_path(name, changed, row["exit"], native_tile_data)


def test_retail_tile_path_requires_the_forward_door(native_tile_data: NativeTileData) -> None:
    name = "rainbow_wheel_race_west_live_statue"
    row, _ = rules.contract(name)
    graph = rules.graph(name)
    native_regions, directed_doors = native_tile_data
    rooms = {node.key: node.room for node in graph.nodes}
    edge = next(edge for edge in graph.routes if rooms[edge.source] != rooms[edge.target])
    origin, destination = rooms[edge.source], rooms[edge.target]
    reverse_only = (directed_doors - {(origin, destination)}) | {(destination, origin)}
    with pytest.raises(AssertionError, match=f"no directed retail tile door {origin} -> {destination}"):
        assert_retail_tile_path(name, graph, row["exit"], (native_regions, reverse_only))


@pytest.mark.parametrize("name, count", [
    ("candy_9_12_linked_fuse", 2),
    ("mustard_room_4_16_timer", 1),
    ("mustard_room_4_16_stock_statue_bomb", 1),
    ("mustard_room_4_16_stock_statue_ufo", 2),
    ("mustard_room_4_16_live_statue", 4),
])
def test_route_contracts_attached_and_validate_once(name: str, count: int) -> None:
    row, profile = rules.contract(name)
    assert len(profile["witnesses"]) == count
    seen: set[str] = set()
    _validate_conditional_routes(row, seen)
    with pytest.raises(ValueError, match="duplicate"):
        _validate_conditional_routes(row, seen)
    transplant = {**row, "native_room": row["native_room"] + 1}
    assert not rules.matches_target(name, transplant)
    with pytest.raises(ValueError, match="Detached"):
        _validate_conditional_routes(transplant, set())


def test_unknown_condition_ability_cannot_be_silently_ignored() -> None:
    row, _ = rules.contract(rules.CANDY_FUSE.CONTRACT)
    bad = deepcopy(row)
    bad["conditional_routes"][0]["witnesses"][1]["guaranteed_source"]["ability"] = "PossiblyFire"
    with pytest.raises(ValueError, match="grant"):
        _validate_conditional_routes(bad, set())


@pytest.mark.parametrize("mutation,match", [
    ("wrong_existing_region", "Detached"),
    ("ambiguous_fixture_option", "activation"),
    ("nonrepresentable_timer", "activation"),
    ("live_statue_nonzero_timer", "activation"),
    ("live_statue_wrong_mode", "activation"),
])
def test_authoring_rejects_ambiguous_or_detached_conditions(mutation: str, match: str) -> None:
    if mutation == "nonrepresentable_timer":
        name = "mustard_room_4_16_timer"
    elif mutation.startswith("live_statue_"):
        name = "mustard_room_4_16_live_statue"
    else:
        name = "mustard_map_hub4_live_cutter"
    row, _ = rules.contract(name)
    bad = deepcopy(row)
    activation = next(profile["activation"] for profile in bad["conditional_routes"] if profile["contract"] == name)
    if mutation == "nonrepresentable_timer":
        activation["source_policy_values"]["room16_switch_timer_frames"] = 65536
    elif mutation == "live_statue_nonzero_timer":
        activation["source_policy_values"]["room16_switch_timer_frames"] = 600
    elif mutation == "live_statue_wrong_mode":
        activation["live_statue_modes"] = [1]
    elif mutation == "wrong_existing_region":
        activation["source_region"] = "REGION_GAME_START"
    else:
        activation["fixture_only_options"] = ["room_sanity"]
    with pytest.raises(ValueError, match=match):
        _validate_conditional_routes(bad, set())


def test_wheel_live_statue_keeps_exact_recorded_route_and_fixture() -> None:
    name = "rainbow_wheel_race_west_live_statue"
    row, profile = rules.contract(name)
    assert tuple(row.get(key) for key in ("id", "kind", "region", "native_room", "location", "exit")) == (
        "wheel_108_chest", "wheel", "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_MID", 108,
        None, "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_CHEST",
    )
    assert profile["activation"] == {
        "source_region": "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        "live_statue": {"source_key": "STATUE:3538FC", "ability": "Wheel",
                        "inventory_id": "room:190/template:0x088B7DA0"},
        "fixture_options": {
            "ability_randomization_mode": 2, "ability_randomization_statues": 1,
            "ability_randomization_no_ability_weight": 100, "area_keys": 0,
            "ability_gating": 1, "room_sanity": 0, "enemy_health_multiplier": 100,
            "minimum_health": 6,
        },
    }
    graph = rules.graph(name)
    assert graph.access_region == "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"
    source, = graph.placements
    assert (source.node, source.source_key, source.identity) == ("west_statue", "STATUE:3538FC", "0x088B7DA0")
    assert source.renewable and source.retry_evidence
    nodes = {node.key: node.room for node in graph.nodes}
    assert [(nodes[r.source], nodes[r.target]) for r in graph.routes if r.room_transition] == [
        (801, 190), (190, 140), (140, 108),
    ]
    assert graph.routes[0].items == {"Rainbow Route East - Hub Connection"}
    assert graph.routes[-1].capability == "wheel_race"
    assert graph.required_targets == {"chest"}
    assert all(not route.resets_room_instance and route.opens is None for route in graph.routes)


@pytest.mark.parametrize("option,value", [
    ("ability_randomization_no_ability_weight", 101),
    ("ability_gating", 2),
    ("minimum_health", 0), ("enemy_health_multiplier", 0),
])
def test_wheel_live_statue_rejects_out_of_range_fixture_options(option: str, value: int) -> None:
    row, _ = rules.contract("rainbow_wheel_race_west_live_statue")
    bad = deepcopy(row)
    bad["conditional_routes"][0]["activation"]["fixture_options"][option] = value
    with pytest.raises(ValueError, match="Invalid conditional"):
        _validate_conditional_routes(bad, set())


@pytest.mark.parametrize("mutation", [
    "wrong_inventory_source", "wrong_source_node", "wrong_ability", "remove_hub_approach", "skip_action",
])
def test_live_statue_carry_requires_a_connected_route_using_the_declared_source(mutation: str) -> None:
    row, _ = rules.contract("rainbow_wheel_race_west_live_statue")
    bad = deepcopy(row)
    profile = bad["conditional_routes"][0]
    graph = profile["witnesses"][0]["graph"]
    if mutation == "wrong_inventory_source":
        graph["sources"][0]["inventory_id"] = "room:190/template:0x088B7CEC"
    elif mutation == "wrong_source_node":
        graph["sources"][0]["node"] = "lower_arrival"
    elif mutation == "wrong_ability":
        profile["activation"]["live_statue"]["ability"] = "Cutter"
    elif mutation == "remove_hub_approach":
        graph["routes"].pop(0)
    else:
        del graph["routes"][-1]["capability"]
    with pytest.raises(ValueError):
        _validate_conditional_routes(bad, set())


@pytest.mark.parametrize("mutation,match", [
    ("live_mode", "activation"), ("unfixed", "fixed source"),
    ("target_side_start", "independent access"), ("behind_exit", "independent access"),
])
def test_mode_scoped_graph_rejects_live_roll_and_self_lock(mutation: str, match: str) -> None:
    name = "mustard_room_4_16_stock_statue_bomb"
    row, _ = rules.contract(name)
    bad = deepcopy(row)
    profile = next(entry for entry in bad["conditional_routes"] if entry["contract"] == name)
    graph = profile["witnesses"][0]["graph"]
    if mutation == "live_mode":
        profile["activation"]["fixed_source_modes"] = [2]
    elif mutation == "unfixed":
        del graph["requires_guaranteed_source"]["fixed"]
    else:
        graph["access"]["region"] = row["region" if mutation == "target_side_start" else "exit"]
    with pytest.raises(ValueError, match=match):
        _validate_conditional_routes(bad, set())
