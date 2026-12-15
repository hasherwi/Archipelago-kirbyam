"""Contracts for reviewed room-owned traversal data, separate from ability providers."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from ..data import format_entrance_label, format_region_label
from ..traversal import CAPABILITY_ABILITIES, Grant, SourcePolicy
from ..traversal_data import (
    compile_room_graph, load_room_traversal, room_traversal_graph, room_traversal_target, room_traversal_targets,
)

OWNER = "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_MID"
HUB = "REGION_RAINBOW_ROUTE/ROOM_1_HUB_1"
CENTRAL = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"


@pytest.fixture
def payload() -> dict[str, Any]:
    return {
        "version": 1, "status": "reviewed",
        "nodes": [{"id": "pre", "native_room": 108}, {"id": "post", "native_room": 108}],
        "routes": [{"from": "pre", "to": "post", "capability": "wheel_race", "evidence": "reviewed route"}],
        "sources": [{"id": "test-wheelie", "node": "pre", "source_key": "WHEELIE",
                     "acquisition_evidence": "reviewed acquisition"}],
        "starts": ["pre"], "required_targets": ["post"],
    }


@pytest.fixture
def rooms(payload: dict[str, Any]) -> dict[str, Any]:
    return {OWNER: {"traversal": {"version": 1, "targets": [{
        "id": "test-wheel", "kind": "wheel", "native_room": 108,
        "exit": "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_CHEST",
        "graphs": {"local": payload},
    }]}}}


def test_minimal_reviewed_schema_loads_without_mutation(rooms: dict[str, Any]) -> None:
    original = deepcopy(rooms)
    targets, sources, parts = load_room_traversal(rooms)
    assert len(targets) == 1
    assert targets[0]["region"] == OWNER
    assert sources == {}
    assert parts == {}
    assert rooms == original


@pytest.mark.parametrize("version", [0, 2, "1", None])
def test_unknown_room_schema_version(rooms: dict[str, Any], version: Any) -> None:
    rooms[OWNER]["traversal"]["version"] = version
    with pytest.raises(ValueError):
        load_room_traversal(rooms)


def test_unknown_owner(rooms: dict[str, Any]) -> None:
    rooms["UNKNOWN_REGION"] = rooms.pop(OWNER)
    with pytest.raises(ValueError):
        load_room_traversal(rooms)


@pytest.mark.parametrize("field,value", [
    ("kind", "unknown"), ("exit", "UNKNOWN_EXIT"),
    ("native_room", 99999), ("graphs", {}),
])
def test_invalid_target(rooms: dict[str, Any], field: str, value: Any) -> None:
    rooms[OWNER]["traversal"]["targets"][0][field] = value
    with pytest.raises(ValueError):
        load_room_traversal(rooms)


def test_unknown_location(rooms: dict[str, Any]) -> None:
    target = rooms[OWNER]["traversal"]["targets"][0]
    target.pop("exit")
    target["location"] = "UNKNOWN_LOCATION"
    with pytest.raises(ValueError):
        load_room_traversal(rooms)


def test_duplicate_targets(rooms: dict[str, Any]) -> None:
    targets = rooms[OWNER]["traversal"]["targets"]
    targets.append(deepcopy(targets[0]))
    with pytest.raises(ValueError, match="Duplicate.*target"):
        load_room_traversal(rooms)


def test_duplicate_source_sets(rooms: dict[str, Any], payload: dict[str, Any]) -> None:
    definition = {"native_room": 108, "sources": payload["sources"]}
    rooms[OWNER]["traversal"]["source_sets"] = {"duplicate": definition}
    rooms[HUB] = {"traversal": {"version": 1, "source_sets": {"duplicate": definition}}}
    with pytest.raises(ValueError, match="Duplicate.*source set"):
        load_room_traversal(rooms)


@pytest.mark.parametrize("field,value", [
    ("version", 2), ("status", "unreviewed"),
    ("starts", ["unknown"]), ("required_targets", ["unknown"]),
    ("access", {"region": "UNKNOWN_REGION"}),
    ("access", {"region": HUB, "all_hub_switches": "yes"}),
])
def test_invalid_graph(payload: dict[str, Any], field: str, value: Any) -> None:
    payload[field] = value
    with pytest.raises(ValueError):
        compile_room_graph(payload, {})


@pytest.mark.parametrize("field,value", [
    ("source_key", "UNKNOWN_SOURCE"), ("node", "unknown"),
    ("acquisition_evidence", ""), ("renewable", True),
    ("retry_evidence", "not renewable"),
])
def test_invalid_acquisition(payload: dict[str, Any], field: str, value: Any) -> None:
    payload["sources"][0][field] = value
    with pytest.raises(ValueError):
        compile_room_graph(payload, {})


@pytest.mark.parametrize("update", [
    {"evidence": ""}, {"room_instance": "reset"},
    {"from": "unknown"}, {"to": "unknown"},
    {"capability": "unknown"}, {"allowed_abilities": ["Stone"]},
    {"allowed_abilities": []},
])
def test_invalid_route_or_missing_proof(payload: dict[str, Any], update: dict[str, Any]) -> None:
    payload["routes"][0].update(update)
    with pytest.raises(ValueError):
        compile_room_graph(payload, {})


def test_source_set_must_exist_and_match_native_room(payload: dict[str, Any]) -> None:
    payload["source_sets"] = [{"id": "shared", "node": "pre"}]
    with pytest.raises(ValueError, match="Unknown.*source set"):
        compile_room_graph(payload, {})
    with pytest.raises(ValueError, match="native room"):
        compile_room_graph(payload, {"shared": {"native_room": 190, "sources": payload["sources"]}})


def test_source_set_expansion_preserves_identity_and_inputs(payload: dict[str, Any]) -> None:
    placement = payload.pop("sources")[0]
    placement.pop("node")
    sets = {"shared": {"native_room": 108, "sources": [placement]}}
    payload["source_sets"] = [{"id": "shared", "node": "pre"}]
    original = deepcopy((payload, sets))
    graph = compile_room_graph(payload, sets)
    assert graph.placements[0].identity == "test-wheelie"
    assert graph.placements[0].node == "pre"
    assert not graph.placements[0].renewable
    assert graph.placements[0].retry_evidence is None
    assert (payload, sets) == original


def test_target_id_index_returns_the_validated_catalog_rows() -> None:
    from ..traversal_data import _room_catalog

    targets, _, _ = _room_catalog()
    assert all(room_traversal_target(row["id"]) is row for row in targets)
    with pytest.raises(KeyError, match="missing_target"):
        room_traversal_target("missing_target")


def test_target_catalog_counts_and_provider_separation() -> None:
    assert {kind: len(room_traversal_targets(kind)) for kind in ("mini", "peg", "wheel")} == {
        "mini": 6, "peg": 11, "wheel": 1,
    }
    assert {row["native_room"] for row in room_traversal_targets("mini")} == {134, 312, 321, 736}
    assert CAPABILITY_ABILITIES == {
        "mini_corridor": frozenset({"Mini"}), "wheel_race": frozenset({"Wheel"}),
        "peg": frozenset({"Stone", "Hammer", "Smash", "Master"}),
        "fuse": frozenset({"Fire", "Burning", "Bomb", "Laser", "UFO", "Master", "Hammer", "Crash"}),
        "rope": frozenset({"Cutter", "Sword", "Cupid", "Smash", "Master"}),
        "metal": frozenset({"Hammer", "Stone", "Burning", "Missile", "UFO", "Smash", "Master"}),
        "metal_throw": frozenset({"Throw"}),
        "ordinary_block_hit": frozenset({"Burning"}),
        "bomb_110_room9": frozenset({"Spark"}),
        "bomb_110_room9_underwater_sword": frozenset({"Sword"}),
        "bomb_110_upper_normal_spit": frozenset({"Normal"}),
        "bomb_110_room9_underwater_normal_spray": frozenset({"Normal"}),
        "bomb_617_normal_puff_slide": frozenset({"Normal"}),
        "mirra_141_top_normal_puff": frozenset({"Normal"}),
        "mirra_141_east_normal_puff": frozenset({"Normal"}),
        "mirra_117_upper_payload": frozenset({"Normal"}),
        "mirra_117_lower_payload": frozenset({"Normal"}),
        "mirra_117_normal_clearance": frozenset({"Normal"}),
        "mirra_811_normal_puff": frozenset({"Normal"}),
        "normal_815_vitality_sequence": frozenset({"Normal"}),
        "normal_534_twister_payload": frozenset({"Normal"}),
        "normal_534_dee_payload": frozenset({"Normal"}),

        "bomb_138_green": frozenset({"Spark"}),
        "bomb_138_green_normal_lower_slide": frozenset({"Normal"}),
        "bomb_402_candy_chest": frozenset({"Beam"}),
        "bomb_402_candy_chest_ufo": frozenset({"UFO"}),
        "bomb_402_candy_chest_spark": frozenset({"Spark"}),
        "bomb_402_candy_chest_missile": frozenset({"Missile"}),
        "bomb_402_candy_chest_sword": frozenset({"Sword"}),
        "bomb_402_candy_chest_smash": frozenset({"Smash"}),
        "bomb_538_beam_left_crossover": frozenset({"Beam"}),
        "bomb_733_yellow_ufo_top_charge": frozenset({"UFO"}),
        "bomb_733_cupid_upper_from_below": frozenset({"Cupid"}),
        "bomb_733_cupid_lower_from_corridor": frozenset({"Cupid"}),
        "bomb_517_chocolate": frozenset({"Beam", "Spark", "Ice", "Smash"}),
        "bomb_517_fire_breath": frozenset({"Fire"}),
        "bomb_517_missile_blast": frozenset({"Missile"}),
        "bomb_517_parasol_swing": frozenset({"Parasol"}),
        "bomb_517_sword_first_slash": frozenset({"Sword"}),
        "bomb_517_fighter_first_combo": frozenset({"Fighter"}),
        "bomb_517_ufo_top_charge": frozenset({"UFO"}),
        "bomb_719_room13": frozenset({"Beam"}),
        "bomb_719_fighter_first_combo": frozenset({"Fighter"}),
        "bomb_719_sword_repeated_slash": frozenset({"Sword"}),
        "bomb_719_fire_breath": frozenset({"Fire"}),
        "bomb_719_master_charged_wave": frozenset({"Master"}),
        "switch_533_bomb_placement": frozenset({"Bomb"}),
        "switch_533_ufo_top_charge": frozenset({"UFO"}),
        "switch_533_crash_viewport": frozenset({"Crash"}),
        "switch_533_magic_meta_knight": frozenset({"Magic"}),
        "switch_310_ufo_top_charge": frozenset({"UFO"}),
        "switch_310_crash_viewport": frozenset({"Crash"}),
        "switch_310_cupid_up_left_q0": frozenset({"Cupid"}),
        "switch_310_cutter_five_roof_returns": frozenset({"Cutter"}),
        "switch_310_kibble_cutter_roof_returns": frozenset({"Cutter"}),
        "switch_310_kibble_fire_breath": frozenset({"Fire"}),
        "switch_310_hub4_live_cutter_return": frozenset({"Cutter"}),
        "switch_825_ufo_top_charge": frozenset({"UFO"}),
        "switch_825_fire_breath": frozenset({"Fire"}),
        "switch_825_crash_viewport": frozenset({"Crash"}),
        "switch_825_fighter_1hp_force_blast": frozenset({"Fighter"}),
        "switch_310_ice_breath": frozenset({"Ice"}),
        "switch_310_master_beam": frozenset({"Master"}),
        "switch_310_fighter_1hp_force_blast": frozenset({"Fighter"}),
        "bomb_517_master_beam": frozenset({"Master"}),
        "bomb_719_ufo_shot": frozenset({"UFO"}),
        "bomb_719_ice_breath": frozenset({"Ice"}),
        "bomb_719_smash_attack": frozenset({"Smash"}),
        "metal_master_slash": frozenset({"Master"}),
        "peg_master_pound": frozenset({"Master"}),
        "rope_master_slash": frozenset({"Master"}),
        "fuse_master_ignite": frozenset({"Master"}),
        "bomb_402_master_beam": frozenset({"Master"}),
        "bomb_708_right_c_burning": frozenset({"Burning"}),
        "frozen_enemy_hit": frozenset({"Ice"}),
        "heave_ho_pull": frozenset({"Normal"}),
        "heave_ho_146_hammer_quake": frozenset({"Hammer"}),
        "underwater_block_hit": frozenset({"Normal", "Parasol", "Hammer", "Sword", "Master"}),
    }


@pytest.mark.parametrize("target_id,native_room", [
    ("mini_321_lower", 321), ("mini_312_warp", 312),
    ("mini_736_chest", 736), ("mini_134_ocean_spray", 134),
    ("mini_321_cross_to_right", 321), ("mini_321_right_lower", 321),
])
def test_mini_exact_directed_topology(target_id: str, native_room: int) -> None:
    graph = room_traversal_graph(target_id, "local")
    assert {(node.key, node.room) for node in graph.nodes} == {
        (f"{target_id}:{part}", native_room) for part in ("arrival", "source", "target", "bypass")
    }
    assert {(r.source, r.target, r.capability) for r in graph.routes} == {
        (f"{target_id}:arrival", f"{target_id}:source", None),
        (f"{target_id}:source", f"{target_id}:target", "mini_corridor"),
        (f"{target_id}:arrival", f"{target_id}:bypass", None),
    }
    assert graph.required_targets == {f"{target_id}:target"}
    assert graph.access_region is None
    assert not graph.requires_all_hub_switches


@pytest.mark.parametrize("witness,rooms,access,switches", [
    ("local", [140, 108, 110, 108], "REGION_RAINBOW_ROUTE/ROOM_1_07", False),
    ("statues", [970, 801, 190, 140, 108, 110, 108], "REGION_COPY_ABILITY_ROOM/MAIN", False),
])
def test_wheel_exact_directed_topology_and_access(
    witness: str, rooms: list[int], access: str, switches: bool,
) -> None:
    graph = room_traversal_graph("wheel_108_chest", witness)
    names = [f"step{i}" for i in range(len(rooms))] + ["chest"]
    assert [(node.key, node.room) for node in graph.nodes] == list(zip(names, rooms + [108]))
    detour = graph.routes
    if witness == "local":
        direct = graph.routes[-1]
        assert (direct.source, direct.target, direct.capability) == ("step1", "chest", "wheel_race")
        assert not direct.room_transition and not direct.resets_room_instance
        detour = graph.routes[:-1]
    assert [(r.source, r.target) for r in detour] == list(zip(names, names[1:]))
    assert [r.capability for r in detour] == [None] * (len(rooms) - 1) + ["wheel_race"]
    assert [r.resets_room_instance for r in detour] == [False] * (len(rooms) - 2) + [True, False]
    assert graph.required_targets == {"chest"}
    assert graph.access_region == access
    assert graph.requires_all_hub_switches is switches
    assert all(start.equipped == "Normal" for start in graph.starts)


def test_area_keys_are_option_dependent_without_losing_hub_requirements() -> None:
    hubs = {"Candy Constellation - Hub Connection", "Rainbow Route East - Hub Connection"}
    for enabled in (False, True):
        graph = room_traversal_graph("peg_411_4_3", "carry", area_keys=enabled)
        assert [(r.source, r.target) for r in graph.routes] == [
            ("190", "801"), ("801", "490"), ("490", "411"), ("411", "target"),
        ]
        for route in graph.routes[:-1]:
            assert route.items == hubs | ({"Candy Constellation - Area Key"} if enabled else set())
        assert graph.routes[-1].items == frozenset()
        assert graph.routes[-1].allowed_abilities == frozenset({"Hammer", "Smash", "Stone"})
        assert graph.access_region == HUB
        assert not graph.requires_all_hub_switches


def test_shared_statues_keep_physical_identity_across_witnesses() -> None:
    wheel = room_traversal_graph("wheel_108_chest", "statues")
    peg = room_traversal_graph("peg_149_35_18", "statues")
    expected_wheel = ("0x088D6078", "STATUE:353904")
    for graph in (wheel, peg):
        identities = {(p.identity, p.source_key) for p in graph.placements}
        assert len(identities) == 19
        assert expected_wheel in identities
        assert all(p.renewable and p.retry_evidence for p in graph.placements)
    assert {(p.identity, p.source_key) for p in wheel.placements} == {
        (p.identity, p.source_key) for p in peg.placements
    }


def test_documented_retries_are_false_by_default() -> None:
    class RandomWheelPolicy:
        def grant(self, key: Any, permitted: Any) -> Grant:
            return Grant(frozenset({"Wheel", "Stone"}), randomized=True, can_fail=True)

    graph = room_traversal_graph("wheel_108_chest", "hub_statues")
    owned = frozenset(item for route in graph.routes for item in route.items)
    wheel_policy = cast(SourcePolicy, RandomWheelPolicy())
    result = graph.evaluate(wheel_policy, owned, False)
    assert not result.reaches("chest")
    assert not result.retry_assumptions
    conditional = graph.evaluate(wheel_policy, owned, False, allow_documented_retries=True)
    assert conditional.reaches("chest")
    assert conditional.retry_assumptions


@pytest.mark.parametrize("target_id,path", [
    ("peg_149_35_18", [190, 143, 145, 146, 147, 148, 149]),
    ("peg_510_7_7", [592, 528, 513, 509, 510]),
    ("peg_513_4_7", [592, 528, 513]),
    ("peg_527_56_16", [592, 528, 527]),
    ("peg_527_18_13", [592, 528, 527]),
    ("peg_816_26_3", [592, 801, 191, 890, 811, 830, 810, 802, 816]),
    ("peg_204_62_4", [190, 801, 290, 210, 227, 204]),
    ("peg_221_41_12", [190, 801, 290, 291, 215, 212, 216, 217, 221]),
    ("peg_605_12_24", [592, 690, 611, 601, 605]),
    ("peg_401_28_30", [190, 801, 490, 407, 401]),
    ("peg_411_4_3", [190, 801, 490, 411]),
])
def test_peg_carry_and_local_exact_directed_topology(target_id: str, path: list[int]) -> None:
    graph = room_traversal_graph(target_id, "carry")
    names = [str(room) for room in path] + ["target"]
    assert [(node.key, node.room) for node in graph.nodes] == list(zip(names, path + [path[-1]]))
    assert [(r.source, r.target) for r in graph.routes] == list(zip(names, names[1:]))
    assert [r.capability for r in graph.routes] == [None] * (len(path) - 1) + ["peg"]
    assert graph.routes[-1].opens == target_id
    assert graph.required_targets == {"target"}
    assert graph.access_region == (HUB if path[0] == 190 else "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3")
    assert not graph.requires_all_hub_switches
    local = room_traversal_graph(target_id, "local")
    assert {(node.key, node.room) for node in local.nodes} == {
        ("approach", path[-1]), ("target", path[-1]),
    }
    assert [(r.source, r.target, r.capability, r.opens) for r in local.routes] == [
        ("approach", "target", "peg", target_id),
    ]
    assert local.access_region is None
    assert not local.requires_all_hub_switches


@pytest.mark.parametrize("access", [None, [], {"region": HUB, "unexpected": True}, {"all_hub_switches": True}])
def test_access_schema_rejects_unsupported_prerequisites(payload: dict[str, Any], access: Any) -> None:
    payload["access"] = access
    with pytest.raises(ValueError):
        compile_room_graph(payload, {})


def test_source_set_retry_override_requires_renewability(payload: dict[str, Any]) -> None:
    placement = payload.pop("sources")[0]
    placement.pop("node")
    payload["source_sets"] = [{"id": "shared", "node": "pre", "retry_evidence": "unproved retry"}]
    with pytest.raises(ValueError, match="renewable"):
        compile_room_graph(payload, {"shared": {"native_room": 108, "sources": [placement]}})


@pytest.mark.parametrize("kind,target_id", [("mini", "mini_312_warp"), ("peg", "peg_401_28_30")])
def test_local_installers_honor_access_metadata_and_dependencies(
    monkeypatch: pytest.MonkeyPatch, kind: str, target_id: str,
) -> None:
    from .. import mini_traversal, peg_traversal
    from ..traversal_data import HUB_SWITCH_LABELS, graph_access_regions

    row = next(row for row in room_traversal_targets(kind) if row["id"] == target_id)
    graph = replace(room_traversal_graph(target_id, "local"),
                    access_region=CENTRAL, requires_all_hub_switches=True)
    target = SimpleNamespace(access_rule=lambda state: True)
    dependencies: set[Any] = set()
    reached = {"region": False, "switches": False}
    switch = SimpleNamespace(can_reach=lambda state: reached["switches"])
    multiworld = SimpleNamespace(
        get_entrance=lambda name, player: target,
        get_region=lambda name, player: name,
        get_location=lambda name, player: switch,
        register_indirect_condition=lambda region, entrance: dependencies.add(region),
    )
    world = cast(Any, SimpleNamespace(
        player=1, multiworld=multiworld, _enemy_copy_ability_policy={"mode": 0},
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        _ability_gating_enabled=lambda: False, _area_keys_enabled=lambda: False,
    ))
    if kind == "mini":
        monkeypatch.setattr(mini_traversal, "mini_routes", lambda: ((row, graph),))
        mini_traversal.install_mini_rules(world)
    else:
        monkeypatch.setattr(peg_traversal, "PEG_ROUTES", (row,))
        monkeypatch.setattr(peg_traversal, "peg_graph", lambda row: graph)
        monkeypatch.setattr(peg_traversal, "carry_graphs", lambda row, keys: ())
        peg_traversal.install_peg_rules(world)
    state = cast(Any, SimpleNamespace(
        has=lambda name, player: True,
        can_reach_region=lambda name, player: reached["region"],
    ))
    assert len(HUB_SWITCH_LABELS) == 15
    assert dependencies == graph_access_regions(graph)
    assert not target.access_rule(state)
    reached["region"] = True
    assert not target.access_rule(state)
    reached["switches"] = True
    assert target.access_rule(state)


@pytest.mark.parametrize("key", ["room_transition", "recover_dropped_ability"])
def test_transition_flags_require_real_booleans(payload: dict[str, Any], key: str) -> None:
    payload["routes"][0][key] = "false"
    with pytest.raises(ValueError, match="boolean"):
        compile_room_graph(payload, {})


def test_renewability_requires_real_boolean(payload: dict[str, Any]) -> None:
    payload["sources"][0].update(renewable="false", renewable_evidence="not actually renewable")
    with pytest.raises(ValueError, match="boolean"):
        compile_room_graph(payload, {})


@pytest.mark.parametrize("value", [None, 0, 1, "false"])
def test_optional_route_flag_requires_boolean(rooms: dict[str, Any], value: Any) -> None:
    rooms[OWNER]["traversal"]["targets"][0]["required_for_generation"] = value
    with pytest.raises(ValueError, match="required_for_generation"):
        load_room_traversal(rooms)


def test_optional_route_requires_bypass_evidence(rooms: dict[str, Any]) -> None:
    target = rooms[OWNER]["traversal"]["targets"][0]
    target["required_for_generation"] = False
    with pytest.raises(ValueError, match="independent bypass"):
        load_room_traversal(rooms)
    target["optional_route_evidence"] = "Reviewed independent ordinary bypass to all AP targets"
    load_room_traversal(rooms)


@pytest.mark.parametrize(("target", "witness", "source", "ability", "carry"), [
    ("peg_510_7_7", "short_bonkers_hammer", "room:515/template:0x088C9FB4", "Hammer", 3),
    ("peg_411_4_3", "short_401_rocky", "room:401/template:0x088C5864", "Stone", 3),
    ("rope_228_11_21", "short_sword_knight", "0x088BF658", "Sword", 2),
    ("rope_217_6_5", "short_225_sword_knight", "0x088C2514", "Sword", 2),
    ("rope_316_35_5", "short_308_cupie", "0x088C3DEC", "Cupid", 1),
])
def test_sheet_verified_short_carriers_require_exact_source_and_unlock(
    target: str, witness: str, source: str, ability: str, carry: int,
) -> None:
    from dataclasses import replace
    from ..traversal import SourcePolicy
    from ..traversal_data import graph_items, room_traversal_graph

    graph = room_traversal_graph(target, witness, area_keys=True)
    placement, = graph.placements
    assert placement.identity == source and not placement.renewable
    assert graph.access_region
    rooms = {node.key: node.room for node in graph.nodes}
    after_acquisition = graph.routes[next(i for i, r in enumerate(graph.routes) if r.source == placement.node):]
    assert sum(rooms[r.source] != rooms[r.target] for r in after_acquisition) == carry
    keys = graph_items(graph)
    owned = keys | {f"{ability} Ability"}
    stock = SourcePolicy({"mode": 0})
    goal, = graph.required_targets
    assert graph.evaluate(stock, owned, gating=True, advanced_logic=False).reaches(goal)
    assert not graph.evaluate(stock, keys, gating=True, advanced_logic=False).reaches(goal)
    assert not replace(graph, placements=()).evaluate(
        stock, owned, gating=True, advanced_logic=False).reaches(goal)


@pytest.mark.parametrize(("target_id", "crossings"), [
    ("peg_411_4_3", [(490, 411)]),
    ("peg_401_28_30", [(490, 407), (407, 401)]),
])
def test_candy_east_smash_witness_requires_real_statue_and_independent_hub(
    target_id: str, crossings: list[tuple[int, int]],
) -> None:
    from types import SimpleNamespace

    from ..traversal import SourcePolicy
    from ..traversal_data import room_traversal_graph
    from ..traversal_rules import witness_access_rule

    hub = "REGION_CANDY_CONSTELLATION/ROOM_9_HUB"
    graph = room_traversal_graph(target_id, "hub_490_east_smash")
    statue, = graph.placements
    assert (statue.identity, statue.source_key, graph.access_region) == ("0x088C8C60", "STATUE:35390E", hub)
    rooms = {node.key: node.room for node in graph.nodes}
    assert [(rooms[route.source], rooms[route.target]) for route in graph.routes if route.room_transition] == crossings
    policy: dict[str, Any] = {"mode": 2, "allowed_abilities": ["Smash"], "ability_randomization_no_ability_weight": 100}
    for sources, statues, permission, hub_access, expected in (
        (policy, True, True, True, True),
        (policy, True, False, True, False),
        (policy, True, True, False, False),
        (policy, False, True, True, False),
        ({"mode": 0}, True, True, True, False),
        (policy | {"allowed_abilities": ["Hammer"]}, True, True, True, False),
    ):
        state = cast(Any, SimpleNamespace(
            has=lambda item, player: permission and item == "Smash Ability",
            can_reach_region=lambda name, player: hub_access and name == format_region_label(hub),
        ))
        rule = witness_access_rule(
            SimpleNamespace(player=1), SourcePolicy(sources, include_statues=statues),
            (graph,), True, retries=True, advanced=False,
        )
        assert rule(state) is expected


@pytest.mark.parametrize(("approach_room", "destination"), [
    ("ROOM_9_08", "ROOM_9_09"),
    ("ROOM_9_06", "ROOM_9_CHEST_1"),
])
def test_candy_east_smash_peg_matches_tracker(approach_room: str, destination: str) -> None:
    import json
    from types import SimpleNamespace

    from BaseClasses import CollectionState
    from test.general import setup_multiworld
    from .. import KirbyAmWorld
    from .test_universal_tracker import reconstruct

    prefix = "REGION_CANDY_CONSTELLATION/"
    hub = prefix + "ROOM_9_HUB"
    approach = prefix + approach_room
    generated = cast(KirbyAmWorld, setup_multiworld(KirbyAmWorld, seed=303, options={
        "ability_randomization_mode": 2, "ability_randomization_statues": 1,
        "ability_randomization_no_ability_weight": 100, "ability_gating": 1,
        "advanced_logic": 0, "room_sanity": 0, "random_starting_mirror": 0,
    }).worlds[1])
    rebuilt = cast(
        KirbyAmWorld,
        reconstruct(json.loads(json.dumps(generated.fill_slot_data()))).worlds[1],  # type: ignore[no-untyped-call]
    )

    for world in (generated, rebuilt):
        peg = next(entrance for entrance in world.multiworld.get_region(format_region_label(approach), 1).exits
                   if entrance.connected_region is not None
                   and entrance.connected_region.name == format_region_label(prefix + destination))
        for items, hub_access, expected in (
            (("Smash Ability",), True, True),
            ((), True, False),
            (("Smash Ability",), False, False),
        ):
            state = CollectionState(world.multiworld)
            for item in items:
                state.collect(world.create_item(item), prevent_sweep=True)
            # Isolate the witnessed Candy source from external Stone/Hub routes.
            state_at_peg = cast(Any, SimpleNamespace(
                has=state.has,
                can_reach_region=lambda name, player: name == format_region_label(hub) and hub_access,
            ))
            assert peg.access_rule(state_at_peg) is expected


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_candy_east_fixed_hammer_reaches_sound_player_and_vitality_sides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gating: int, keys: int,
) -> None:
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 175, [options])
    tracker = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    locations = frozenset(decoded["locations"][1])
    assert {3960303, 3960304} <= locations
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)  # type: ignore[no-untyped-call]

    worlds = (original, tracker)
    _assert_candy_east_sound_player_side(worlds, monkeypatch, gating, keys)
    _assert_candy_east_vitality_side(worlds, monkeypatch, gating, keys)


def _assert_candy_east_sound_player_side(
    worlds: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, gating: int, keys: int,
) -> None:
    from types import SimpleNamespace

    from ..traversal import SourcePolicy
    from ..traversal_data import graph_items, room_traversal_graph
    from .test_standard_carry_seed_replay import _swept_state
    from .test_traversal import policy

    prefix = "REGION_CANDY_CONSTELLATION/"
    hub = prefix + "ROOM_9_HUB"
    target = "peg_401_28_30"
    hammer = room_traversal_graph(target, "hub_490_east_hammer", area_keys=bool(keys))
    smash = room_traversal_graph(target, "hub_490_east_smash", area_keys=bool(keys))
    assert hammer.access_region == smash.access_region == hub
    statue, = hammer.placements
    assert (statue.identity, statue.source_key) == ("0x088C8C60", "STATUE:35390E")
    assert hammer.required_guaranteed_source == (statue.source_key, "Hammer") and hammer.requires_fixed_grant
    rooms = {node.key: node.room for node in hammer.nodes}
    assert [(rooms[edge.source], rooms[edge.target], edge.required_equipment) for edge in hammer.routes
            if edge.room_transition] == [(490, 407, frozenset({"Hammer"})), (407, 401, frozenset({"Hammer"}))]
    peg_press, = (edge for edge in hammer.routes if edge.capability)
    assert peg_press.capability == "peg" and peg_press.allowed_abilities == frozenset({"Hammer"})
    assert peg_press.opens == target and peg_press.target in hammer.required_targets
    assert not graph_items(hammer)

    def reach(items: frozenset[str], room: str | None = None) -> Any:
        resolved_room = format_region_label(hub) if room is None else room
        return SimpleNamespace(has=lambda name, player: name in items,
                               can_reach_region=lambda name, player: name == resolved_room)

    owned = frozenset({"Hammer Ability"})
    for multiworld in worlds:
        world = multiworld.worlds[1]
        state, _, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert resolver.grant(statue.source_key, lambda _: True).guaranteed == {"Hammer"}
        chest = next(loc for loc in multiworld.get_locations(1) if loc.address == 3960304)
        assert chest.parent_region is not None
        assert chest.parent_region.name == format_region_label(prefix + "ROOM_9_CHEST_1")
        peg = multiworld.get_entrance(
            format_entrance_label(prefix + "ROOM_9_06", prefix + "ROOM_9_CHEST_1"), 1,
        )
        assert peg.can_reach(state) and chest.can_reach(state)
        assert peg.access_rule(reach(owned))
        assert not peg.access_rule(reach(owned, chest.parent_region.name))
        assert peg.access_rule(reach(frozenset())) is not bool(gating)
        crossed = hammer.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(pos.node == peg_press.target and pos.equipped == "Hammer" and pos.carried_room_transitions == 2
                   for pos in crossed.positions)

        with monkeypatch.context() as cut:
            cut.setattr(peg, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
            assert independent.can_reach_region(format_region_label(hub), 1)
            assert 3960304 not in checks and not chest.can_reach(independent)

        for wrong in (SourcePolicy(raw, include_statues=False), policy(1, statues=True, pool=["Smash"]),
                      policy(2, statues=True, pool=["Hammer"]), policy(2, statues=True, pool=["Hammer"], weight=100)):
            assert not hammer.evaluate(
                wrong, owned, bool(gating), allow_documented_retries=True,
            ).reaches(peg_press.target)

    smash_policy = policy(1, statues=True, pool=["Smash"])
    assert smash.evaluate(smash_policy, frozenset({"Smash Ability"}), bool(gating),
                          advanced_logic=False).reaches("target")


@pytest.mark.parametrize("gating", [0, 1], ids=["native-profile", "gated-control"])
def test_candy_lower_fixed_cupie_hammer_reaches_sound_player(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gating: int,
) -> None:
    from ..traversal import SourcePolicy
    from ..traversal_data import graph_items
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    options = dict(random_starting_mirror=0, advanced_logic=0, goal="defeat_any_area_boss",
                   area_keys=0, ability_gating=gating, ability_randomization_mode=1,
                   ability_randomization_no_ability_weight=0, ability_randomization_statues=0,
                   ability_randomization_passive_enemies=0, ability_randomization_minibosses=1,
                   room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 460, [options])
    tracker = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    locations = frozenset(decoded["locations"][1])
    assert 3960304 in locations

    prefix = "REGION_CANDY_CONSTELLATION/"
    hub = prefix + "ROOM_9_HUB"
    target = "peg_401_28_30"
    graph = room_traversal_graph(target, "lower_401_fixed_cupie_hammer")
    assert graph.access_region == hub and not graph_items(graph)
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable) == ("0x088C5A80", "CUPIE", False)
    assert graph.required_guaranteed_source == ("CUPIE", "Hammer") and graph.requires_fixed_grant
    rooms = {node.key: node.room for node in graph.nodes}
    assert [(rooms[edge.source], rooms[edge.target], edge.required_equipment) for edge in graph.routes
            if edge.room_transition] == [(490, 407, frozenset({"Normal"})), (407, 401, frozenset({"Normal"}))]
    peg_press, = (edge for edge in graph.routes if edge.capability)
    assert rooms[source.node] == rooms[peg_press.source] == rooms[peg_press.target] == 401
    assert peg_press.capability == "peg" and peg_press.allowed_abilities == frozenset({"Hammer"})
    assert peg_press.opens == target and peg_press.target in graph.required_targets

    def reach(items: frozenset[str], room: str | None = None) -> Any:
        resolved_room = format_region_label(hub) if room is None else room
        return SimpleNamespace(has=lambda name, player: name in items,
                               can_reach_region=lambda name, player: name == resolved_room)

    owned = frozenset({"Hammer Ability"})
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        state, checks, goal = _swept_state(multiworld)  # type: ignore[no-untyped-call]
        assert (checks, goal) == (locations, True)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("CUPIE", lambda _: True).guaranteed == {"Hammer"}
        assert resolver.grant("STATUE:35390E", lambda _: True).guaranteed == {"Cupid"}
        chest = next(loc for loc in multiworld.get_locations(1) if loc.address == 3960304)
        assert chest.parent_region is not None
        assert chest.parent_region.name == format_region_label(prefix + "ROOM_9_CHEST_1")
        peg = multiworld.get_entrance(
            format_entrance_label(prefix + "ROOM_9_06", prefix + "ROOM_9_CHEST_1"), 1,
        )
        assert peg.can_reach(state) and chest.can_reach(state)
        # Seed 460 can also have a usable Rocky in the main room. Suppress
        # other grants here to isolate the actual installed Cupie branch.
        original_grant = SourcePolicy.grant

        def cupie_only(
            self: Any, key: Any, permitted: Any, native_grants: Any = (), *, native_room: Any = None,
        ) -> Grant:
            if key == "CUPIE":
                return original_grant(self, key, permitted, native_grants, native_room=native_room)
            return Grant(frozenset())

        with monkeypatch.context() as isolate:
            isolate.setattr(SourcePolicy, "grant", cupie_only)
            assert peg.access_rule(reach(owned))
            assert not peg.access_rule(reach(owned, chest.parent_region.name))
            assert peg.access_rule(reach(frozenset())) is not bool(gating)
            isolate.setattr(SourcePolicy, "grant", lambda *args, **kwargs: Grant(frozenset()))
            assert not peg.access_rule(reach(owned))

        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(pos.node == peg_press.target and pos.equipped == "Hammer" and pos.carried_room_transitions == 0
                   for pos in result.positions)
        assert not replace(graph, placements=()).evaluate(
            resolver, owned, bool(gating), advanced_logic=False).reaches(peg_press.target)
        for wrong in (policy(0), policy(1, pool=["Smash"]), policy(1, pool=["Hammer"], weight=100),
                      policy(2, pool=["Hammer"])):
            assert not graph.evaluate(
                wrong, owned, bool(gating), allow_documented_retries=True,
            ).reaches(peg_press.target)

        with monkeypatch.context() as cut:
            cut.setattr(peg, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
            assert independent.can_reach_region(format_region_label(hub), 1)
            assert 3960304 not in checks and not chest.can_reach(independent)


def _assert_candy_east_vitality_side(
    worlds: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, gating: int, keys: int,
) -> None:
    from types import SimpleNamespace

    from ..traversal import SourcePolicy
    from ..traversal_data import graph_items, room_traversal_graph
    from .test_standard_carry_seed_replay import _swept_state
    from .test_traversal import policy

    prefix = "REGION_CANDY_CONSTELLATION/"
    central = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE_UPPER_PLATFORMS"
    graph = room_traversal_graph("peg_411_4_3", "hub_490_east_hammer", area_keys=bool(keys))
    assert graph.access_region == central
    statue, = graph.placements
    assert (statue.identity, statue.source_key) == ("0x088C8C60", "STATUE:35390E")
    assert graph.required_guaranteed_source == (statue.source_key, "Hammer") and graph.requires_fixed_grant
    rooms = {node.key: node.room for node in graph.nodes}
    after_copy = graph.routes[1:next(i for i, route in enumerate(graph.routes) if route.capability)]
    assert [(rooms[r.source], rooms[r.target]) for r in after_copy] == [(490, 411)]
    assert rooms[graph.routes[-1].target] == 405
    items = graph_items(graph)
    assert items == ({"Candy Constellation - Hub Connection", "Candy Constellation - Area Key"} if keys
                     else {"Candy Constellation - Hub Connection"})
    for multiworld in worlds:
        world = multiworld.worlds[1]
        state, _, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert resolver.grant(statue.source_key, lambda _: True).guaranteed == {"Hammer"}
        peg = multiworld.get_entrance(
            format_entrance_label(prefix + "ROOM_9_08", prefix + "ROOM_9_09"), 1,
        )
        chest = next(loc for loc in multiworld.get_locations(1) if loc.address == 3960303)
        assert chest.parent_region is not None
        assert chest.parent_region.name == format_region_label(
            prefix + "ROOM_9_CHEST_2__LOGIC__ENTRY_FROM_9_09"
        )
        assert peg.can_reach(state) and chest.can_reach(state)
        owned = items | {"Hammer Ability"}

        def reach(items: frozenset[str], room: str | None = None) -> Any:
            resolved_room = format_region_label(central) if room is None else room
            return SimpleNamespace(
                has=lambda name, player: name in items,
                can_reach_region=lambda name, player: name == resolved_room,
            )
        assert peg.access_rule(reach(owned))
        for missing in items:
            assert not peg.access_rule(reach(owned - {missing}))
        assert not peg.access_rule(reach(owned, chest.parent_region.name))
        if gating:
            assert not peg.access_rule(reach(items))
        for wrong in (
            SourcePolicy(raw, include_statues=False), policy(0, statues=True),
            policy(1, statues=True, pool=["Smash"]), policy(2, statues=True, pool=["Hammer"], weight=100),
        ):
            assert not graph.evaluate(wrong, owned, bool(gating),
                                      allow_documented_retries=True).reaches(graph.routes[-1].target)
        with monkeypatch.context() as cut:
            cut.setattr(peg, "access_rule", lambda _: False)
            isolated, checks, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
            assert isolated.can_reach_region(format_region_label(central), 1)
            other_side = prefix + "ROOM_9_CHEST_2__LOGIC__ENTRY_FROM_9_01"
            assert isolated.can_reach_region(format_region_label(other_side), 1)
            assert 3960303 not in checks and not chest.can_reach(isolated)


@pytest.mark.parametrize("fallback,advanced", [
    ("new", []),
    (["absent"], []),
    (["new", "new"], []),
    (["new"], ["new"]),
    (["local", "new"], []),
])
def test_shuffle_search_fallback_never_excludes_an_unknown_or_all_standard_graphs(
    rooms: dict[str, Any], payload: dict[str, Any], fallback: Any, advanced: list[str],
) -> None:
    from ..traversal_data import _validate_graphs

    row = rooms[OWNER]["traversal"]["targets"][0]
    row.update(kind="metal", repair_fallback_excludes=fallback, advanced_graphs=advanced)
    row["graphs"]["new"] = deepcopy(payload)
    with pytest.raises(ValueError, match="Invalid Shuffle repair fallback graph list"):
        _validate_graphs(row, {}, {})


@pytest.mark.parametrize("gating,keys,rooms", [(0, 0, 0), (0, 0, 1), (1, 1, 1)])
def test_candy_east_fixed_smash_room_visit_does_not_require_sound_player_award(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gating: int, keys: int, rooms: int,
) -> None:
    from dataclasses import replace
    from types import SimpleNamespace

    from ..data import load_json_data
    from ..traversal import SourcePolicy
    from ..traversal_data import room_traversal_graph
    from ..traversal_rules import witness_access_rule
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys,
                   ability_gating=gating, ability_randomization_mode=1,
                   ability_randomization_no_ability_weight=0, ability_randomization_statues=1,
                   ability_randomization_passive_enemies=0, ability_randomization_minibosses=1,
                   ability_randomization_minny=0, goal="defeat_any_area_boss",
                   room_sanity=rooms, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 176, [options])
    tracker = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    checks = frozenset(decoded["locations"][1])
    visit_id, sound_id = 3961236, 3960304
    assert (visit_id in checks) is bool(rooms)
    assert sound_id in checks

    hub = "REGION_CANDY_CONSTELLATION/ROOM_9_HUB"
    approach = "REGION_CANDY_CONSTELLATION/ROOM_9_06"
    destination = "REGION_CANDY_CONSTELLATION/ROOM_9_CHEST_1"
    rooms_json = cast(dict[str, Any], load_json_data("regions/rooms.json"))
    metadata = rooms_json[destination]["locations"]
    assert metadata["room_sanity"]["location_id"] == visit_id
    assert metadata["room_sanity"]["bit_index"] == 148 and "SOUND_PLAYER_CHEST" in metadata
    graph = room_traversal_graph("peg_401_28_30", "hub_490_east_smash", bool(keys))
    node_rooms = {node.key: node.room for node in graph.nodes}
    assert [(node_rooms[r.source], node_rooms[r.target]) for r in graph.routes if r.room_transition] == [
        (490, 407), (407, 401),
    ]
    assert graph.access_region == hub
    source, = graph.placements
    assert (source.identity, source.source_key) == ("0x088C8C60", "STATUE:35390E")
    terminal, = graph.required_targets

    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert policy.grant(source.source_key, lambda _: True).guaranteed == {"Smash"}
        state, reached, goal = _swept_state(multiworld)  # type: ignore[no-untyped-call]
        assert (reached, goal) == (checks, True)
        assert state.can_reach_region(format_region_label(hub), 1)
        entrance = multiworld.get_entrance(format_entrance_label(approach, destination), 1)
        assert entrance.can_reach(state)
        named = {loc.address: loc for loc in multiworld.get_locations(1)}
        sound = named[sound_id]
        assert sound.parent_region is not None and sound.parent_region.name == format_region_label(destination)
        if rooms:
            visit = named[visit_id]
            assert visit.parent_region is not None and visit.parent_region.name == format_region_label(destination) and visit is not sound
            with monkeypatch.context() as no_chest:
                no_chest.setattr(sound, "access_rule", lambda _: False)
                assert visit.can_reach(state) and not sound.can_reach(state)
            with monkeypatch.context() as no_peg:
                no_peg.setattr(entrance, "access_rule", lambda _: False)
                separate, blocked, _ = _swept_state(multiworld)  # type: ignore[no-untyped-call]
                assert separate.can_reach_region(format_region_label(hub), 1)
                assert not {visit_id, sound_id} & blocked
        rule = witness_access_rule(world, policy, (graph,), bool(gating), retries=False, advanced=False)
        proxy = cast(Any, SimpleNamespace(
            has=lambda item, _: item == "Smash Ability",
            can_reach_region=lambda region, _: region == format_region_label(hub),
        ))
        assert rule(proxy)
        proxy.can_reach_region = lambda region, _: region == format_region_label(destination)
        assert not rule(proxy)
        proxy.can_reach_region = lambda region, _: region == format_region_label(hub)
        proxy.has = lambda *_: False
        assert rule(proxy) is not bool(gating)
        for edge in graph.routes:
            omitted = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not omitted.evaluate(policy, frozenset({"Smash Ability"}), bool(gating),
                                        advanced_logic=False).reaches(terminal)
