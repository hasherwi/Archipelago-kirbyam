"""Reviewed local peg witnesses and full native census coverage."""

from typing import Any
from .. import KirbyAmWorld

import pytest
from pathlib import Path
import re
from BaseClasses import Entrance, Location, CollectionState

from ..data import data, format_entrance_label, format_region_label
from ..peg_traversal import PEG_ROUTES, peg_graph
from ..traversal import SourcePolicy
from .test_mini_traversal import make_world


def test_census_covers_all_fourteen_pegs_without_blanket_room_gates() -> None:
    document = Path(__file__).parents[1] / "docs" / "traversal-logic.md"
    ids = re.findall(r"^#### `(peg_[0-9_]+)`$", document.read_text(encoding="utf-8"), re.MULTILINE)
    assert len(ids) == len(set(ids)) == 14
    assert len({key.split("_")[1] for key in ids}) == 13
    assert {int(key.split("_")[1]) for key in ids} == {
        149, 204, 218, 221, 401, 411, 509, 510, 513, 527, 605, 741, 816,
    }
    assert len([key for key in ids if key.startswith("peg_527_")]) == 2
    assert len(PEG_ROUTES) == 11
    assert set(ids) - {row["id"] for row in PEG_ROUTES} == {
        "peg_218_9_33", "peg_509_32_2", "peg_741_27_13",
    }


@pytest.mark.parametrize("mode", [0, 1])
@pytest.mark.parametrize("gating", [False, True])
def test_real_peg_rules_use_same_local_assignment_as_rom(mode: int, gating: bool) -> None:
    world = make_world(mode, gating)
    resolver = SourcePolicy(world._enemy_copy_ability_policy)
    state = CollectionState(world.multiworld)
    for row in PEG_ROUTES:
        if not peg_graph(row).placements:
            continue
        graph = peg_graph(row)
        owned = frozenset(
            item.name for item in world.multiworld.precollected_items[1]
        )
        expected = graph.evaluate(resolver, owned, gating).reaches("target")
        target: Entrance | Location
        if row["exit"]:
            target = world.multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
        else:
            target = world.multiworld.get_location(data.locations[row["location"]].label, 1)
        assert target.access_rule(state) == expected
        for name in ("Hammer Ability", "Smash Ability"):
            state.collect(world.create_item(name), prevent_sweep=True)
        full_owned = owned | {"Hammer Ability", "Smash Ability"}
        assert target.access_rule(state) == graph.evaluate(resolver, full_owned, gating).reaches("target")
        for name in ("Hammer Ability", "Smash Ability"):
            state.remove(world.create_item(name))


def test_local_peg_rules_do_not_gate_unrelated_exits() -> None:
    world = make_world(0, True)
    state = CollectionState(world.multiworld)
    for source, destination in [
        ("REGION_CANDY_CONSTELLATION/ROOM_9_06", "REGION_CANDY_CONSTELLATION/ROOM_9_07"),
        ("REGION_PEPPERMINT_PALACE/ROOM_7_22", "REGION_PEPPERMINT_PALACE/ROOM_7_15"),
        ("REGION_PEPPERMINT_PALACE/ROOM_7_22", "REGION_PEPPERMINT_PALACE/ROOM_7_20"),
    ]:
        assert world.multiworld.get_entrance(format_entrance_label(source, destination), 1).access_rule(state)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_fixed_statue_carry_requires_connections_and_preserves_stone(mode: int) -> None:
    from ..peg_traversal import stone_carry_graph
    from ..ability_randomization import build_enemy_copy_ability_policy
    import random
    policy_data = build_enemy_copy_ability_policy(random.Random(773), mode, False, False)
    policy_data["ability_randomization_no_ability_weight"] = 100
    policy = SourcePolicy(policy_data, include_statues=False)
    for row in PEG_ROUTES:
        if row["native_room"] == 149:  # The reviewed hub carry through the 143 rope needs Smash, tested separately.
            continue
        graph = stone_carry_graph(row, True)
        items = frozenset(item for route in graph.routes for item in route.items) | {"Stone Ability"}
        assert not graph.evaluate(policy, frozenset(), True).reaches("target")
        assert graph.evaluate(policy, items, True).reaches("target")
        for item in items:
            assert not graph.evaluate(policy, items - {item}, True).reaches("target")


def test_happy_notes_compartment_is_one_way() -> None:
    world = make_world(0, True)
    main = world.multiworld.get_region(format_region_label("REGION_PEPPERMINT_PALACE/ROOM_7_06"), 1)
    upper = world.multiworld.get_region(
        format_region_label("REGION_PEPPERMINT_PALACE/ROOM_7_06__LOGIC__HAPPY_NOTES_ENTRY"), 1)
    assert any(exit.connected_region is main for exit in upper.exits)
    assert not any(exit.connected_region is upper for exit in main.exits)


def test_random_statue_retry_is_explicit_and_does_not_use_enemy_weight() -> None:
    from ..peg_traversal import stone_carry_graph
    from ..ability_randomization import build_enemy_copy_ability_policy
    import random
    raw = build_enemy_copy_ability_policy(random.Random(773), 2, False, False)
    raw["ability_randomization_no_ability_weight"] = 100
    policy = SourcePolicy(raw, include_statues=True)
    graph = stone_carry_graph(next(row for row in PEG_ROUTES if row["native_room"] == 411), False)
    items = frozenset(item for route in graph.routes for item in route.items) | {"Stone Ability"}
    assert not graph.evaluate(policy, items, True).reaches("target")
    result = graph.evaluate(policy, items, True, allow_documented_retries=True)
    assert result.reaches("target")
    assert result.retry_assumptions


def test_gate_side_reach_does_not_bootstrap_remote_statue() -> None:
    from unittest.mock import patch
    from ..peg_traversal import stone_carry_graph
    world = make_world(0, True)
    row = next(row for row in PEG_ROUTES if row["native_room"] == 411)  # 411 has no local source.
    graph = stone_carry_graph(row, world._area_keys_enabled())
    state = CollectionState(world.multiworld)
    for item in {item for route in graph.routes for item in route.items} | {"Stone Ability"}:
        state.collect(world.create_item(item), prevent_sweep=True)
    target = world.multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
    with patch.object(state, "can_reach_region", return_value=False):
        assert not target.access_rule(state)
    with patch.object(state, "can_reach_region", return_value=True):
        assert target.access_rule(state)


def test_weight100_static_assignments_are_resampled_without_forcing_outputs(
        request: pytest.FixtureRequest,
) -> None:
    if not request.config.getoption("--kirby-exhaustive"):
        pytest.skip("long real assignment replay (enable --kirby-exhaustive)")
    from copy import deepcopy
    import random
    from ..ability_randomization import build_enemy_copy_ability_policy
    from ..logic_aware_shuffle import select_source_assignment
    from ..peg_traversal import assignment_has_peg_witness
    rng = random.Random(939)
    draws = 0
    latest: dict[str, Any] = {}
    snapshot: dict[str, Any] = {}

    def factory() -> dict[str, Any]:
        nonlocal draws, latest, snapshot
        draws += 1
        latest = build_enemy_copy_ability_policy(rng, 1, False, False, no_ability_weight=100)
        snapshot = deepcopy(latest)
        return latest

    selected = select_source_assignment(factory(), factory, True)
    # Seed 939 selects the 4,924th stock assignment without mutating it.
    assert draws == 4924
    assert selected is latest and selected == snapshot
    policy = SourcePolicy(selected, include_statues=True)
    assert all(assignment_has_peg_witness(row, policy) for row in PEG_ROUTES)
    assert selected["ability_randomization_no_ability_weight"] == 100


def test_assignment_budget_exhaustion_is_diagnostic_not_impossibility(monkeypatch: pytest.MonkeyPatch) -> None:
    from .. import logic_aware_shuffle, wheel_traversal
    monkeypatch.setattr(wheel_traversal, "static_wheel_witness", lambda *args: True)
    initial = {"mode": 1}
    calls = []
    monkeypatch.setattr(logic_aware_shuffle, "SourcePolicy", lambda *args: type("Policy", (), {"mode": 1})())
    monkeypatch.setattr(logic_aware_shuffle, "assignment_has_peg_witness", lambda *args, **kwargs: False)

    def repeat_initial() -> dict[str, int]:
        calls.append(1)
        return initial

    with pytest.raises(ValueError, match="peg-source search budget exhausted after 3 attempts") as error:
        logic_aware_shuffle.select_source_assignment(initial, repeat_initial, False, 3)
    assert len(calls) == 2
    assert "does not prove" in str(error.value)


def test_unvalidated_wheel_seed_fails_when_search_budget_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    from .. import logic_aware_shuffle, wheel_traversal
    monkeypatch.setattr(wheel_traversal, "static_wheel_witness", lambda *args: False)
    monkeypatch.setattr(logic_aware_shuffle, "SourcePolicy", lambda *args: type("Policy", (), {"mode": 1})())
    initial = {"mode": 1, "seed": 123}
    with pytest.raises(ValueError, match="Wheel-source search budget exhausted after 3 attempts"):
        logic_aware_shuffle.select_source_assignment(initial, lambda: initial, False, 3)


@pytest.mark.parametrize("entry,gets_chest,gets_lower_exit", [
    ("_UPPER_ENTRY", False, True),
    ("_LOWER_ENTRY", True, True),
    ("__LOGIC__FROM_3_13", False, False),
])
def test_515_native_arrivals_keep_chest_and_exit_direction(entry: str, gets_chest: bool, gets_lower_exit: bool) -> None:
    from BaseClasses import MultiWorld, Region
    from .. import KirbyAmWorld
    from ..rules import evaluate_room_logic_requirement
    base = "REGION_CABBAGE_CAVERN/ROOM_3_15"
    lower_exit = "REGION_CABBAGE_CAVERN/ROOM_3_16"
    return_exit = "REGION_CABBAGE_CAVERN/ROOM_3_13_LOWER"
    names = [base + suffix for suffix in ("", "_UPPER_ENTRY", "_LOWER_ENTRY",
                                          "__LOGIC__LOWER_CHEST", "__LOGIC__FROM_3_13", "__ROOM_CHECK")]
    mw = MultiWorld(1)
    mw.worlds[1] = KirbyAmWorld(mw, 1)
    regions = {name: Region(name, 1, mw) for name in ["Menu", *names, lower_exit, return_exit]}
    mw.regions.extend(regions.values())
    for name in names:
        definition = data.regions[name]
        for destination in definition.exits:
            if destination in regions:
                requirement = definition.exit_requirements.get(destination)

                def rule(state: CollectionState, requirement: Any = requirement) -> bool:
                    return evaluate_room_logic_requirement(requirement, state, 1)

                regions[name].connect(regions[destination], rule=rule)
    regions["Menu"].connect(regions[base + entry])
    state = CollectionState(mw)
    assert regions[base + "__LOGIC__LOWER_CHEST"].can_reach(state) == gets_chest
    assert regions[lower_exit].can_reach(state) == gets_lower_exit
    assert regions[return_exit].can_reach(state)


def test_527_peg_only_gates_lower_door() -> None:
    from unittest.mock import patch
    world = make_world(0, True)
    state = CollectionState(world.multiworld)
    source = "REGION_CABBAGE_CAVERN/ROOM_3_14"
    upper = world.multiworld.get_entrance(
        format_entrance_label(source, "REGION_CABBAGE_CAVERN/ROOM_3_15_UPPER_ENTRY"), 1)
    lower = world.multiworld.get_entrance(
        format_entrance_label(source, "REGION_CABBAGE_CAVERN/ROOM_3_15_LOWER_ENTRY"), 1)
    with patch.object(state, "can_reach_region", return_value=False):
        assert upper.access_rule(state)
        assert not lower.access_rule(state)
    state.collect(world.create_item("Cabbage Cavern - Area Key"), prevent_sweep=True)
    state.collect(world.create_item("Stone Ability"), prevent_sweep=True)
    with patch.object(state, "can_reach_region", return_value=True):
        assert upper.access_rule(state) and lower.access_rule(state)


def make_isolated_fixed_peg_world(room: int) -> KirbyAmWorld:
    from unittest.mock import patch
    from .. import peg_traversal
    row = next(row for row in PEG_ROUTES if row["native_room"] == room)
    with patch.object(peg_traversal, "PEG_ROUTES", (row,)), \
            patch("worlds.kirbyam.wheel_traversal.install_wheel_rules"):
        return make_world(2, True, ability_randomization_no_ability_weight=100,
                          ability_randomization_statues=False)


@pytest.mark.parametrize("room", [204, 510, 513, 527, 605])
def test_new_carriers_cannot_bootstrap_disconnected_source_hub(room: int) -> None:
    world = make_isolated_fixed_peg_world(room)
    row = next(row for row in PEG_ROUTES if row["native_room"] == room)
    hub = ("REGION_RAINBOW_ROUTE/ROOM_1_HUB_1" if room == 204
           else "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3")
    for entrance in world.multiworld.get_region(format_region_label(hub), 1).entrances:
        entrance.access_rule = lambda state: False
    state = CollectionState(world.multiworld)
    for name in world.item_name_to_id:
        state.collect(world.create_item(name), prevent_sweep=True)
    assert not state.can_reach_region(format_region_label(hub), 1)
    target: Entrance | Location
    if row["exit"]:
        target = world.multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
    else:
        target = world.multiworld.get_location(data.locations[row["location"]].label, 1)
    assert not target.access_rule(state)


def test_513_reverse_bomb_bypass_does_not_unlock_forward_peg() -> None:
    from unittest.mock import patch
    world = make_isolated_fixed_peg_world(513)
    upper = "REGION_CABBAGE_CAVERN/ROOM_3_13"
    lower = upper + "_LOWER"
    forward = world.multiworld.get_entrance(format_entrance_label(upper, lower), 1)
    reverse = world.multiworld.get_entrance(format_entrance_label(lower, upper), 1)
    state = CollectionState(world.multiworld)
    with patch.object(state, "can_reach_region", return_value=False):
        assert reverse.access_rule(state)
        assert not forward.access_rule(state)
    state.collect(world.create_item("Cabbage Cavern - Area Key"), prevent_sweep=True)
    state.collect(world.create_item("Stone Ability"), prevent_sweep=True)
    with patch.object(state, "can_reach_region", return_value=True):
        assert forward.access_rule(state) and reverse.access_rule(state)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_149_room970_carrier_requires_access_permission_and_route_items(mode: int) -> None:
    import random
    from ..ability_randomization import build_enemy_copy_ability_policy
    from ..peg_traversal import stone_carry_graph
    from ..traversal_data import graph_items
    raw = build_enemy_copy_ability_policy(random.Random(773), mode, False, False, no_ability_weight=100)
    row = next(row for row in PEG_ROUTES if row["native_room"] == 149)
    graph = stone_carry_graph(row, True, statue_room=True)
    items = graph_items(graph) | {"Smash Ability"}
    assert graph.unavailable_reason is None
    policy = SourcePolicy(raw, False)
    assert graph.evaluate(policy, items, True).reaches("target")
    for item in items:
        assert not graph.evaluate(policy, items - {item}, True).reaches("target"), item


@pytest.mark.parametrize("mode", [1, 2])
def test_149_hub_statues_need_actual_smash_permission_and_access(
        monkeypatch: pytest.MonkeyPatch, mode: int,
) -> None:
    from unittest.mock import patch
    import worlds.kirbyam as kirby
    from ..traversal_data import graph_items, room_traversal_graph
    from .test_traversal import policy

    # Replay the successful seed-773 assignment; this test exercises the installed
    # rule, not the planner's global search for all other traversal witnesses.
    candidate = policy(mode, statues=True, weight=100).policy
    candidate["seed"] = 907056349273356545
    if mode == 1:
        candidate["shuffle_source_swaps"] = [["STATUE:3538FC", "STATUE:3538FF"]]
        candidate["shuffle_statue_reservations"] = {"STATUE:3538FE": "Laser", "STATUE:35390B": "Burning"}
    else:
        candidate["room16_switch_timer_frames"] = 600
    monkeypatch.setattr(kirby, "select_source_assignment", lambda *_args, **_kwargs: candidate)
    world = make_world(mode, True, ability_randomization_no_ability_weight=100,
                       ability_randomization_statues=True)
    graph = room_traversal_graph("peg_149_35_18", "hub_statues", True)
    owned = graph_items(graph) | {"Smash Ability"}
    resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
    assert graph.evaluate(resolver, owned, True, allow_documented_retries=True).reaches("target")
    state = CollectionState(world.multiworld)
    for name in owned:
        state.collect(world.create_item(name), prevent_sweep=True)
    target = world.multiworld.get_location(data.locations["MINOR_CHEST_MOONLIGHT_MANSION_2_20"].label, 1)
    with patch.object(state, "can_reach_region", return_value=False):
        assert not target.access_rule(state)
    with patch.object(state, "can_reach_region", return_value=True):
        assert target.access_rule(state)
        state.remove(world.create_item("Smash Ability"))
        assert not target.access_rule(state)


@pytest.mark.parametrize('first_valid_attempt', [1122, 1782])
def test_default_joint_search_preserves_stream_beyond_old_budget(
    monkeypatch: pytest.MonkeyPatch,
    first_valid_attempt: int,
) -> None:
    from copy import deepcopy
    import random
    from types import SimpleNamespace
    from .. import logic_aware_shuffle, traversal_rules, wheel_traversal

    rng = random.Random(1032)
    candidates = [{'mode': 1, 'seed': rng.getrandbits(32), 'ordinal': n}
                  for n in range(first_valid_attempt + 1)]
    original = deepcopy(candidates)
    policy_inputs = []
    wheel_checks = []
    extra_checks = []
    draws: list[int] = []

    def policy(candidate: dict[str, Any], include_statues: bool) -> SimpleNamespace:
        assert include_statues is False
        policy_inputs.append(candidate)
        return SimpleNamespace(mode=1, candidate=candidate)

    def factory() -> dict[str, Any]:
        draws.append(len(draws) + 1)
        return candidates[draws[-1]]

    def wheel_witness(policy: SimpleNamespace) -> bool:
        wheel_checks.append(policy.candidate['ordinal'])
        return bool(policy.candidate['ordinal'] >= 1024)

    def extra_witness(policy: SimpleNamespace, *, advanced: bool = False) -> bool:
        extra_checks.append(policy.candidate['ordinal'])
        return bool(policy.candidate['ordinal'] >= first_valid_attempt - 1)

    monkeypatch.setattr(logic_aware_shuffle, 'SourcePolicy', policy)
    monkeypatch.setattr(wheel_traversal, 'static_wheel_witness', wheel_witness)
    monkeypatch.setattr(logic_aware_shuffle, 'assignment_has_peg_witness', lambda row, policy, **kwargs: True)
    monkeypatch.setattr(traversal_rules, 'static_extra_witness', extra_witness)
    selected = logic_aware_shuffle.select_source_assignment(candidates[0], factory, False)
    assert selected is candidates[first_valid_attempt - 1]
    assert draws == list(range(1, first_valid_attempt))
    assert wheel_checks == list(range(first_valid_attempt))
    assert extra_checks == list(range(1024, first_valid_attempt))
    assert all(actual is expected for actual, expected in zip(policy_inputs, candidates))
    assert len(policy_inputs) == first_valid_attempt
    assert candidates == original


@pytest.mark.parametrize(("target_id", "ability", "transitions"), [
    ("peg_510_7_7", "Stone", 3),
    ("peg_204_62_4", "Hammer", 2),
    ("peg_605_12_24", "Stone", 3),
])
def test_stock_peg_short_sources_are_real_and_standard(target_id, ability, transitions):
    from dataclasses import replace
    from ..peg_traversal import short_peg_graphs
    from ..traversal_data import graph_items

    graph = short_peg_graphs(target_id, area_keys=True)[0]
    source, = graph.placements
    rooms = {node.key: node.room for node in graph.nodes}
    after_source = graph.routes[next(i for i, edge in enumerate(graph.routes) if edge.source == source.node):]
    assert sum(rooms[edge.source] != rooms[edge.target] for edge in after_source) == transitions
    policy = SourcePolicy({"mode": 0})
    keys = graph_items(graph)
    target, = graph.required_targets
    assert graph.evaluate(policy, keys, gating=False, advanced_logic=False).reaches(target)
    assert not graph.evaluate(policy, frozenset(), gating=False, advanced_logic=False).reaches(target)
    unlock = frozenset({f"{ability} Ability"})
    assert not replace(graph, placements=()).evaluate(
        policy, keys | unlock, gating=False, advanced_logic=False).reaches(target)


@pytest.mark.parametrize("target_id", ["peg_510_7_7", "peg_204_62_4", "peg_605_12_24"])
def test_stock_short_peg_graph_is_an_or_with_independent_access(target_id):
    from unittest.mock import patch
    from ..data import data, format_entrance_label, format_region_label
    from ..peg_traversal import short_peg_graphs

    world = make_world(0, False, area_keys=0)
    row = next(row for row in PEG_ROUTES if row["id"] == target_id)
    witness = short_peg_graphs(target_id, area_keys=False)[0]
    target = (world.multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1) if row["exit"]
              else world.multiworld.get_location(data.locations[row["location"]].label, 1))
    state = CollectionState(world.multiworld)
    with patch.object(state, "can_reach_region", side_effect=lambda name, _: name == format_region_label(witness.access_region)):
        assert target.access_rule(state)
    with patch.object(state, "can_reach_region", return_value=False):
        assert not target.access_rule(state)


def test_radish_bonkers_is_an_independent_standard_wheel_then_hammer_route():
    from dataclasses import replace
    from unittest.mock import patch
    from ..peg_traversal import short_peg_graphs
    from ..traversal_data import graph_items

    target_id = "peg_605_12_24"
    stone, hammer, beam = short_peg_graphs(target_id, area_keys=True)
    assert stone.access_region != hammer.access_region
    assert beam.access_region == hammer.access_region
    assert [(r.source, r.target) for r in stone.routes if r.movement == "standing_crumble_floor"] == [
        ("east_621", "east_605")]
    assert [(r.source, r.target) for r in hammer.routes if r.movement == "standing_crumble_floor"] == [
        ("west_605", "target")]
    assert [source.identity for source in hammer.placements] == [
        "room:604/template:0x088CF704", "room:623/template:0x088D0330"]
    keys = graph_items(hammer)
    policy = SourcePolicy({"mode": 0})
    assert hammer.evaluate(policy, keys, gating=False, advanced_logic=False).reaches("target")
    unlocks = frozenset({"Wheel Ability", "Hammer Ability"})
    for kept in (hammer.placements[:1], hammer.placements[1:]):
        assert not replace(hammer, placements=kept).evaluate(
            policy, keys | unlocks, gating=False, advanced_logic=False).reaches("target")
    world = make_world(0, False, area_keys=0)
    row = next(row for row in PEG_ROUTES if row["id"] == target_id)
    entry = world.multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
    state = CollectionState(world.multiworld)
    with patch.object(state, "can_reach_region", side_effect=lambda name, _: name == format_region_label(hammer.access_region)):
        assert entry.access_rule(state)
    with patch.object(state, "can_reach_region", side_effect=lambda name, _: name == format_region_label(stone.access_region)):
        assert entry.access_rule(state)


def test_cabbage_n513_upper_peg_uses_short_original_rocky_route():
    from ..traversal_data import room_traversal_graph

    graph = room_traversal_graph("peg_513_4_7", "short_rocky_stone", area_keys=True)
    source, = graph.placements
    assert source.identity == "room:528/template:0x088C93A0"
    assert source.source_key == "ROCKY"
    assert graph.access_region == "REGION_CABBAGE_CAVERN/ROOM_3_13"
    assert graph.required_targets == {"target"}
    assert [(edge.source, edge.target) for edge in graph.routes] == [
        ("north_513", "east_528_arrival"), ("east_528_arrival", "rocky"),
        ("rocky", "west_513_return"), ("west_513_return", "target"),
    ]
    keys = frozenset({"Cabbage Cavern - Area Key"})
    vanilla = SourcePolicy({"mode": 0})
    assert graph.evaluate(vanilla, keys, gating=False, advanced_logic=False).reaches("target")
    assert not graph.evaluate(vanilla, frozenset(), gating=False, advanced_logic=False).reaches("target")
    assert not graph.evaluate(vanilla, keys, gating=True, advanced_logic=False).reaches("target")
    assert graph.evaluate(vanilla, keys | {"Stone Ability"}, gating=True, advanced_logic=False).reaches("target")


@pytest.mark.parametrize("target_id", ["peg_527_18_13", "peg_527_56_16"])
@pytest.mark.parametrize(("witness", "enemy", "ability", "carry"), [
    ("local_giant_rocky_stone", "GIANT_ROCKY", "Stone", 0),
    ("short_bonkers_hammer", "BONKERS", "Hammer", 3),
])
def test_cabbage_n527_peg_sources_are_independently_reachable(target_id, witness, enemy, ability, carry):
    from ..traversal_data import graph_items, room_traversal_graph

    graph = room_traversal_graph(target_id, witness, area_keys=True)
    source, = graph.placements
    assert source.source_key == enemy and not source.renewable
    assert graph.access_region == "REGION_CABBAGE_CAVERN/ROOM_3_12_LOWER"
    nodes = {node.key: node.room for node in graph.nodes}
    after_source = graph.routes[next(i for i, edge in enumerate(graph.routes) if edge.source == source.node):]
    assert sum(nodes[edge.source] != nodes[edge.target] for edge in after_source) == carry
    keys = graph_items(graph)
    assert graph.evaluate(SourcePolicy({"mode": 0}), keys | {f"{ability} Ability"}, gating=True,
                          advanced_logic=False).reaches("target")
    assert not graph.evaluate(SourcePolicy({"mode": 0}), keys, gating=True,
                              advanced_logic=False).reaches("target")


@pytest.mark.parametrize("identity", ["peg_513_4_7", "peg_527_56_16", "peg_527_18_13"])
@pytest.mark.parametrize("area_keys", [False, True])
def test_bounded_cabbage_peg_graphs_preserve_all_reviewed_source_suffixes(identity, area_keys):
    from ..peg_traversal import PEG_ROUTES, carry_graphs, peg_graph
    from .test_traversal import policy

    row = next(row for row in PEG_ROUTES if row["id"] == identity)
    assert row["enforce_standard_carry_limit"] is True
    for witness in (peg_graph(row), *carry_graphs(row, area_keys)):
        native = {n.key: n.room for n in witness.nodes}
        forward = {r.source: r for r in witness.routes}
        assert len(forward) == len(witness.routes)
        for source in witness.placements:
            node, transitions, visited = source.node, 0, set()
            while node not in witness.required_targets:
                assert node not in visited
                visited.add(node)
                edge = forward[node]
                transitions += native[node] != native[edge.target]
                node = edge.target
            assert transitions <= 3
    # With all enemy grants suppressed, the fixed-statue fallback still
    # works in both random modes and does not require the finite sources.
    for mode in (1, 2):
        g = next(g for g in carry_graphs(row, area_keys) if g.access_region.endswith("ROOM_3_HUB_3"))
        from ..traversal_data import graph_items
        items = graph_items(g) | {"Stone Ability"}
        assert g.evaluate(policy(mode, statues=False, weight=100), items, True,
                          advanced_logic=False).reaches("target")


@pytest.mark.parametrize("mode,pool,weight", [(0, None, 0), (1, ["Stone"], 0), (2, ["Stone"], 100)])
@pytest.mark.parametrize("advanced", [False, True])
def test_installed_cabbage_peg_and_preflight_share_carry_policy(monkeypatch, mode, pool, weight, advanced):
    from dataclasses import replace
    from types import SimpleNamespace

    from .. import peg_traversal as peg
    from ..traversal import Node
    from ..traversal_data import graph_items
    from .test_traversal import policy

    row = next(row for row in PEG_ROUTES if row["id"] == "peg_527_56_16")
    graph, = [g for g in peg.carry_graphs(row, True) if g.access_region.endswith("ROOM_3_HUB_3")]
    first, second, action = graph.routes
    detour = replace(graph, nodes=graph.nodes + (Node("detour-a", 120), Node("detour-b", 121)),
                     routes=(first, replace(second, target="detour-a"),
                             replace(second, source="detour-a", target="detour-b"),
                             replace(second, source="detour-b"), action))
    resolver = policy(mode, pool=pool, weight=weight)
    items = graph_items(graph) | {"Stone Ability"}
    target = SimpleNamespace(access_rule=lambda _: True)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(advanced_logic=SimpleNamespace(value=advanced),
                                ability_randomization_statues=SimpleNamespace(value=False)),
        multiworld=SimpleNamespace(get_entrance=lambda *_: target, get_region=lambda n, _: n,
                                   register_indirect_condition=lambda *_: None),
    )
    state = SimpleNamespace(has=lambda name, _: name in items,
                            can_reach_region=lambda name, _: name == format_region_label(graph.access_region))
    monkeypatch.setattr(peg, "PEG_ROUTES", (row,))
    for g, expected in ((graph, True), (detour, advanced)):
        monkeypatch.setattr(peg, "carry_graphs", lambda *_: (g,))
        target.access_rule = lambda _: True
        assert peg.assignment_has_peg_witness(row, resolver, advanced=advanced) is expected
        if not expected:
            with pytest.raises(ValueError, match="No reviewed source witness for peg_527_56_16"):
                peg.install_peg_rules(world)
        with monkeypatch.context() as optional:
            optional.setattr(peg, "requires_all_traversal_witnesses", lambda _: False)
            peg.install_peg_rules(world)
        assert target.access_rule(state) is expected


@pytest.mark.parametrize("mode", [1, 2])
def test_cabbage_309_retains_existing_fixed_statue_fallback(mode):
    from ..peg_traversal import carry_graphs
    from ..traversal_data import graph_items
    from .test_traversal import policy

    row = next(row for row in PEG_ROUTES if row["id"] == "peg_510_7_7")
    assert not row.get("enforce_standard_carry_limit")
    resolver = policy(mode, weight=100, statues=False)
    graphs = (peg_graph(row), *carry_graphs(row, True))
    for advanced, expected in ((False, []), (True, ["REGION_CABBAGE_CAVERN/ROOM_3_HUB_3"])):
        assert [g.access_region for g in graphs
                if g.evaluate(resolver, graph_items(g) | {"Stone Ability"}, True,
                              advanced_logic=advanced).reaches("target")] == expected

@pytest.mark.parametrize("target_id", ["peg_513_4_7", "peg_527_56_16", "peg_527_18_13"])
@pytest.mark.parametrize("area_keys", [False, True])
def test_cabbage_smash_witness_needs_the_independent_rocky_grant_and_permission(target_id, area_keys):
    from ..traversal_data import graph_items, room_traversal_graph
    from .test_traversal import policy

    graph = room_traversal_graph(target_id, "short_rocky_smash", area_keys)
    source, = graph.placements
    assert source.identity == "room:528/template:0x088C93A0"
    assert source.source_key == "ROCKY" and not source.renewable
    assert graph.access_region == "REGION_CABBAGE_CAVERN/ROOM_3_13"
    carry, = (r for r in graph.routes if r.source == source.node)
    assert carry.room_transition and carry.required_equipment == {"Smash"}
    assert any(r.opens == target_id for r in graph.routes)
    keys = graph_items(graph)
    items = keys | {"Smash Ability"}
    assert bool(keys) is area_keys

    def reaches(grants, owned=items):
        return graph.evaluate(grants, owned, gating=True, advanced_logic=False).reaches("target")

    assert reaches(policy(1, pool=["Smash"]))
    assert not reaches(policy(1, pool=["Smash"]), keys)
    assert not reaches(policy(1, pool=["Hammer"]))
    assert not reaches(policy(1, pool=["Smash"], weight=100))
    assert not reaches(policy(2, pool=["Smash"], weight=67))
    assert not reaches(SourcePolicy({"mode": 0}))
    if area_keys:
        assert not reaches(policy(1, pool=["Smash"]), frozenset({"Smash Ability"}))


@pytest.mark.parametrize("area_keys", [False, True])
def test_radish_wheelie_beam_only_opens_the_concealed_door(area_keys):
    import random
    from dataclasses import replace

    from ..ability_randomization import build_enemy_copy_ability_policy
    from ..peg_traversal import short_peg_graphs
    from ..traversal import Position, SourcePolicy
    from ..traversal_data import graph_items

    _, wheel, beam = short_peg_graphs("peg_605_12_24", area_keys)
    assert beam.required_guaranteed_source == ("WHEELIE", "Beam") and beam.requires_fixed_grant
    assert beam.placements == wheel.placements
    assert beam.starts == wheel.starts and beam.required_targets == wheel.required_targets
    changed = [(old, new) for old, new in zip(wheel.routes, beam.routes) if old != new]
    (old, new), = changed
    assert (old.source, old.target) == ("wheelie", "concealed_door_open")
    assert old.required_equipment == {"Wheel"} and new.required_equipment == {"Beam"}
    assert not new.capability and not new.room_transition
    peg, = [edge for edge in beam.routes if edge.target == "target"]
    assert peg.required_equipment == {"Hammer"} and peg.movement == "standing_crumble_floor"
    assert not any(edge.room_transition and edge.required_equipment == {"Beam"} for edge in beam.routes)

    raw = build_enemy_copy_ability_policy(random.Random(427), 1, True, False,
                                         no_ability_weight=0, whitelist=["Beam"])
    resolver = SourcePolicy(raw, True)
    assert resolver.grant("WHEELIE", lambda _: True).guaranteed == {"Beam"}
    assert resolver.grant("BONKERS", lambda _: True).guaranteed == {"Hammer"}
    keys = graph_items(beam)
    unlocked = keys | {"Beam Ability", "Hammer Ability"}
    assert beam.evaluate(resolver, unlocked, True, advanced_logic=False).reaches("target")
    for missing in unlocked:
        assert not beam.evaluate(resolver, unlocked - {missing}, True, advanced_logic=False).reaches("target")
    assert not wheel.evaluate(resolver, unlocked, True, advanced_logic=False).reaches("target")
    assert not beam.evaluate(SourcePolicy({"mode": 0}), unlocked, True).reaches("target")
    live = SourcePolicy({**raw, "mode": 2}, True)
    assert live.grant("WHEELIE", lambda _: True).guaranteed == {"Beam"}
    assert live.grant("WHEELIE", lambda _: True).randomized
    assert not beam.evaluate(live, unlocked, True, allow_documented_retries=True).reaches("target")
    assert not replace(beam, placements=beam.placements[1:]).evaluate(resolver, unlocked, True).reaches("target")
    wrong_start = replace(beam, starts=(Position("west_605", "Beam"),))
    assert not wrong_start.evaluate(resolver, unlocked, True).reaches("target")


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_short_ordinary_ufo_stone_matches_generator_and_tracker(tmp_path, monkeypatch, gating, keys):
    from dataclasses import replace

    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 182, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    check = data.locations["MINOR_CHEST_SPRAY_PAINT_01"]
    assert check.location_id == 3960500 and check.source_rom_offset == 0x8C1ADC
    graph = room_traversal_graph("peg_221_41_12", "short_ordinary_ufo_stone", bool(keys))
    assert graph.access_region == "REGION_PEPPERMINT_PALACE/ROOM_7_13"
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable) == ("room:232/template:0x088C0C88", "UFO", False)
    assert graph.required_guaranteed_source == ("UFO", "Stone") and graph.requires_fixed_grant
    assert sum(edge.room_transition for edge in graph.routes) == 3
    assert sum(edge.room_transition and edge.required_equipment == {"Stone"} for edge in graph.routes) == 2
    peg, = (edge for edge in graph.routes if edge.capability == "peg")
    assert peg.allowed_abilities == {"Stone"} and peg.target in graph.required_targets
    expected = frozenset(decoded["locations"][1])
    assert check.location_id in expected
    owned = graph_items(graph) | {"Stone Ability"}

    for multiworld in (original, tracker):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (expected, True)
        world = multiworld.worlds[1]
        assert has_graph_access(world, state, graph)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("UFO", lambda _: True).guaranteed == {"Stone"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node in graph.required_targets and p.carried_room_transitions == 2 for p in result.positions)
        for missing in owned:
            assert graph.evaluate(resolver, owned - {missing}, bool(gating)).reaches(peg.target) == (
                missing == "Stone Ability" and not gating
            )
        for edge in graph.routes:
            omitted = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not omitted.evaluate(resolver, owned, bool(gating)).reaches(peg.target)
        with monkeypatch.context() as no_target:
            target = multiworld.get_location(check.label, 1)
            reverse = multiworld.get_entrance(
                format_entrance_label("REGION_PEPPERMINT_PALACE/ROOM_7_14", "REGION_PEPPERMINT_PALACE/ROOM_7_13"), 1)
            no_target.setattr(target, "access_rule", lambda _: False)
            no_target.setattr(reverse, "access_rule", lambda _: False)
            independent, _, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, graph)
    for bad in (policy(), policy(1, pool=["Hammer"]), policy(2, pool=["Stone"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(peg.target)


def assert_fixed_foley_hammer_routes(worlds, expected, monkeypatch, gating, keys):
    """Check the shared Room 4-16 archive's independent Cabbage and Radish routes."""
    _assert_foley_hammer_cabbage_lower_exit(worlds, expected, monkeypatch, gating, keys)
    _assert_foley_hammer_radish_vitality(worlds, expected, monkeypatch, gating, keys)
    _assert_foley_hammer_independent_cabbage_pegs(worlds, expected, monkeypatch, gating, keys)


def _assert_foley_hammer_cabbage_lower_exit(worlds, expected, monkeypatch, gating, keys):
    from dataclasses import replace

    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _swept_state
    from .test_traversal import policy

    target_id = "peg_513_4_7"
    row = next(row for row in PEG_ROUTES if row["id"] == target_id)
    graph = room_traversal_graph(target_id, "local_fixed_foley_hammer", bool(keys))
    assert graph.access_region == row["region"] == "REGION_CABBAGE_CAVERN/ROOM_3_13"
    assert row["exit"] == "REGION_CABBAGE_CAVERN/ROOM_3_13_LOWER" and row["location"] is None
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable) == ("room:513/template:0x088C9B50", "FOLEY", False)
    assert graph.required_guaranteed_source == ("FOLEY", "Hammer") and graph.requires_fixed_grant
    assert {n.room for n in graph.nodes} == {513, 528}
    assert sum(edge.room_transition and edge.required_equipment == {"Normal"} for edge in graph.routes) == 2
    peg, = (edge for edge in graph.routes if edge.capability == "peg")
    assert peg.allowed_abilities == {"Hammer"} and peg.target in graph.required_targets
    assert not peg.room_transition
    owned = graph_items(graph) | {"Hammer Ability"}

    for multiworld in worlds:
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (expected, True)
        world = multiworld.worlds[1]
        assert has_graph_access(world, state, graph)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("FOLEY", lambda _: True).guaranteed == {"Hammer"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node in graph.required_targets and p.carried_room_transitions == 0 for p in result.positions)
        for missing in owned:
            assert graph.evaluate(resolver, owned - {missing}, bool(gating)).reaches(peg.target) == (
                missing == "Hammer Ability" and not gating
            )
        for edge in graph.routes:
            omitted = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not omitted.evaluate(resolver, owned, bool(gating)).reaches(peg.target)
        with monkeypatch.context() as no_target:
            entrance = multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
            assert entrance.can_reach(state)
            no_target.setattr(entrance, "access_rule", lambda _: False)
            independent, _, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, graph)
    for bad in (policy(), policy(1, pool=["Stone"]), policy(2, pool=["Hammer"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(peg.target)


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_seed234_cookin_smash_opens_only_happy_notes_and_beginning_notes(tmp_path, monkeypatch, gating, keys):
    from dataclasses import replace

    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_cutter_progression import _generate
    from .test_metal_room537 import assert_fixed_local_cookin_smash_uses_only_the_west_feeder
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, ability_randomization_passive_enemies=0,
                   ability_randomization_minibosses=0, room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 234, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    target_id = "peg_204_62_4"
    row = next(row for row in PEG_ROUTES if row["id"] == target_id)
    graph = room_traversal_graph(target_id, "short_local_cookin_smash", bool(keys))
    assert graph.access_region == "REGION_PEPPERMINT_PALACE/ROOM_7_11"
    assert row["exit"] == "REGION_PEPPERMINT_PALACE/ROOM_7_06__LOGIC__HAPPY_NOTES_ENTRY"
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable) == ("room:204/template:0x088BEA6C", "COOKIN", False)
    assert graph.required_guaranteed_source == ("COOKIN", "Smash") and graph.requires_fixed_grant
    assert {n.room for n in graph.nodes} == {203, 204}
    assert sum(edge.room_transition and edge.required_equipment == {"Normal"} for edge in graph.routes) == 1
    peg, = (edge for edge in graph.routes if edge.capability == "peg")
    assert peg.allowed_abilities == {"Smash"} and peg.target in graph.required_targets
    assert not peg.room_transition
    expected = frozenset(decoded["locations"][1])
    check = data.locations["MINOR_CHEST_MUSIC_NOTE_02"]
    assert check.location_id == 3960515 and check.source_rom_offset == 0x8C026C
    assert check.location_id in expected
    owned = graph_items(graph) | {"Smash Ability"}

    for multiworld in (original, tracker):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (expected, True)
        world = multiworld.worlds[1]
        assert has_graph_access(world, state, graph)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("COOKIN", lambda _: True).guaranteed == {"Smash"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node in graph.required_targets and p.carried_room_transitions == 0 for p in result.positions)
        for missing in owned:
            assert graph.evaluate(resolver, owned - {missing}, bool(gating)).reaches(peg.target) == (
                missing == "Smash Ability" and not gating
            )
        for edge in graph.routes:
            omitted = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not omitted.evaluate(resolver, owned, bool(gating)).reaches(peg.target)
        with monkeypatch.context() as no_target:
            entrance = multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
            assert entrance.can_reach(state)
            no_target.setattr(entrance, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, graph)
            assert check.location_id not in checks
    for bad in (policy(), policy(1, pool=["Hammer"]), policy(2, pool=["Smash"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(peg.target)

    assert_fixed_local_cookin_smash_uses_only_the_west_feeder(
        (original, tracker), expected, monkeypatch, gating, keys,
    )


def _assert_foley_hammer_radish_vitality(worlds, expected, monkeypatch, gating, keys):
    from dataclasses import replace

    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _swept_state
    from .test_traversal import policy

    target_id = "peg_605_12_24"
    row = next(row for row in PEG_ROUTES if row["id"] == target_id)
    graph = room_traversal_graph(target_id, "short_lower_foley_hammer", bool(keys))
    assert graph.access_region == "REGION_RADISH_RUINS/ROOM_8_05"
    assert row["exit"] == "REGION_RADISH_RUINS/ROOM_8_CHEST_1"
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable) == ("room:606/template:0x088CFC64", "FOLEY", False)
    assert graph.required_guaranteed_source == ("FOLEY", "Hammer") and graph.requires_fixed_grant
    assert sum(edge.room_transition and edge.required_equipment == {"Normal"} for edge in graph.routes) == 3
    assert sum(edge.room_transition and edge.required_equipment == {"Hammer"} for edge in graph.routes) == 1
    peg, = (edge for edge in graph.routes if edge.capability == "peg")
    assert peg.allowed_abilities == {"Hammer"} and peg.target in graph.required_targets
    assert peg.movement == "standing_crumble_floor" and not peg.room_transition
    check = data.locations["VITALITY_CHEST_RADISH_RUINS"]
    assert check.parent_region == row["exit"] and check.location_id == 3960302
    assert check.location_id in expected
    owned = graph_items(graph) | {"Hammer Ability"}

    for multiworld in worlds:
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (expected, True)
        world = multiworld.worlds[1]
        assert has_graph_access(world, state, graph)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("FOLEY", lambda _: True).guaranteed == {"Hammer"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node in graph.required_targets and p.carried_room_transitions == 1 for p in result.positions)
        for missing in owned:
            assert graph.evaluate(resolver, owned - {missing}, bool(gating)).reaches(peg.target) == (
                missing == "Hammer Ability" and not gating
            )
        for edge in graph.routes:
            omitted = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not omitted.evaluate(resolver, owned, bool(gating)).reaches(peg.target)
        with monkeypatch.context() as no_target:
            entrance = multiworld.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
            assert entrance.can_reach(state)
            no_target.setattr(entrance, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, graph)
            assert check.location_id not in checks
    for bad in (policy(), policy(1, pool=["Stone"]), policy(2, pool=["Hammer"], weight=0)):
        assert not graph.evaluate(bad, owned, False, allow_documented_retries=True).reaches(peg.target)


def _assert_foley_hammer_independent_cabbage_pegs(worlds, expected, monkeypatch, gating, keys):
    from dataclasses import replace

    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _swept_state
    from .test_traversal import policy

    endpoints = [
        ("peg_527_56_16", "MINOR_CHEST_CABBAGE_CAVERN_3_15", 3960577, 0x8C9FFC),
        ("peg_527_18_13", "MINOR_CHEST_SPRAY_PAINT_08", 3960507, 0x8CA520),
    ]
    for target_id, chest_key, check_id, actor in endpoints:
        row = next(r for r in PEG_ROUTES if r["id"] == target_id)
        graph = room_traversal_graph(target_id, "short_upper_foley_hammer", bool(keys))
        assert graph.access_region == "REGION_CABBAGE_CAVERN/ROOM_3_13"
        assert graph.required_guaranteed_source == ("FOLEY", "Hammer") and graph.requires_fixed_grant
        source, = graph.placements
        assert (source.identity, source.renewable) == ("room:513/template:0x088C9B50", False)
        assert {n.room for n in graph.nodes} == {513, 528, 527}
        assert sum(edge.room_transition and edge.required_equipment == {"Hammer"} for edge in graph.routes) == 2
        peg, = (edge for edge in graph.routes if edge.capability == "peg")
        assert peg.opens == target_id and peg.allowed_abilities == {"Hammer"}
        assert graph.required_targets == {peg.target}
        assert not any(edge.source == peg.target for edge in graph.routes)
        owns = graph_items(graph) | {"Hammer Ability"}
        label = data.locations[chest_key].label
        assert data.locations[chest_key].source_rom_offset == actor
        assert data.locations[chest_key].location_id == check_id and check_id in expected
        for world in worlds:
            k = world.worlds[1]
            resolver = SourcePolicy.for_world(k, k._enemy_copy_ability_policy)
            assert resolver.grant("FOLEY", lambda _: True).guaranteed == {"Hammer"}
            state, checks, goal = _swept_state(world)
            assert (checks, goal) == (expected, True)
            assert has_graph_access(k, state, graph)
            result = graph.evaluate(resolver, owns, bool(gating), advanced_logic=False)
            assert any(p.node == peg.target and p.carried_room_transitions == 2 for p in result.positions)
            for item in owns:
                assert graph.evaluate(resolver, owns - {item}, bool(gating)).reaches(peg.target) == (
                    item == "Hammer Ability" and not gating
                )
            for edge in graph.routes:
                omitted = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
                assert not omitted.evaluate(resolver, owns, bool(gating)).reaches(peg.target)
            assert not replace(graph, placements=()).evaluate(resolver, owns, bool(gating)).reaches(peg.target)
            with monkeypatch.context() as locked:
                check = world.get_location(label, 1)
                if row["exit"]:
                    check = world.get_entrance(format_entrance_label(row["region"], row["exit"]), 1)
                assert check.can_reach(state)
                locked.setattr(check, "access_rule", lambda _: False)
                independent, reached, _ = _swept_state(world)
                assert has_graph_access(k, independent, graph)
                assert check_id not in reached
                assert next(i for _, _, i, _ in endpoints if i != check_id) in reached

        for bad in (policy(), policy(1, pool=["Stone"]), policy(2, pool=["Hammer"], weight=0)):
            assert not graph.evaluate(bad, owns, False, allow_documented_retries=True).reaches(peg.target)

@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_olive_map_uses_exact_local_bonkers_ufo_without_opening_its_peg(tmp_path, monkeypatch, gating, keys):
    from dataclasses import replace
    from types import SimpleNamespace

    from .. import traversal_rules
    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, ability_randomization_passive_enemies=1,
                   ability_randomization_minibosses=1, ability_randomization_minny=0,
                   room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 196, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    expected = frozenset(decoded["locations"][1])
    target = "peg_816_26_3"
    row = next(r for r in PEG_ROUTES if r["id"] == target)
    graph = room_traversal_graph(target, "local_bonkers_ufo_bomb", bool(keys))
    assert graph.access_region == "REGION_OLIVE_OCEAN/ROOM_6_20"
    assert row["location"] == "MAJOR_CHEST_OLIVE_OCEAN" and row["exit"] is None
    assert graph.required_guaranteed_source == ("BONKERS", "UFO") and graph.requires_fixed_grant
    source, = graph.placements
    assert (source.identity, source.renewable) == ("room:816/template:0x088CE8FC", False)
    assert sum(edge.room_transition for edge in graph.routes) == 1
    assert all(edge.opens is None and edge.capability != "peg" for edge in graph.routes)
    assert not any(edge.source in graph.required_targets for edge in graph.routes)
    attack = graph.routes[-1]
    assert attack.required_equipment == {"UFO"} and attack.water_state == "dry" and not attack.room_transition
    location = data.locations[row["location"]]
    assert location.location_id == 3960201 and location.location_id in expected
    owns = graph_items(graph) | {"UFO Ability"}
    endpoint, = graph.required_targets

    for world in (original, tracker):
        k = world.worlds[1]
        resolver = SourcePolicy.for_world(k, k._enemy_copy_ability_policy)
        assert resolver.grant("BONKERS", lambda _: True).guaranteed == {"UFO"}
        state, checks, goal = _swept_state(world)
        assert (checks, goal) == (expected, True)
        assert has_graph_access(k, state, graph)
        rule = traversal_rules.witness_access_rule(k, resolver, (graph,), bool(gating), retries=True, advanced=False)
        assert rule(SimpleNamespace(has=lambda item, _: item in owns,
                                    can_reach_region=lambda region, _: region == format_region_label(graph.access_region)))
        assert not rule(SimpleNamespace(has=lambda item, _: item in owns,
                                        can_reach_region=lambda region, _: region == format_region_label(row["region"])))
        result = graph.evaluate(resolver, owns, bool(gating))
        assert any(p.node == endpoint and p.carried_room_transitions == 0 for p in result.positions)
        assert graph.evaluate(resolver, owns - {"UFO Ability"}, bool(gating)).reaches(endpoint) is not bool(gating)
        for edge in graph.routes:
            reduced = replace(graph, routes=tuple(r for r in graph.routes if r != edge))
            assert not reduced.evaluate(resolver, owns, False).reaches(endpoint)
        assert not replace(graph, placements=()).evaluate(resolver, owns, False).reaches(endpoint)
        with monkeypatch.context() as locked:
            locked.setattr(world.get_location(location.label, 1), "access_rule", lambda _: False)
            independent, reached, _ = _swept_state(world)
            assert has_graph_access(k, independent, graph)
            assert location.location_id not in reached

    for bad in (policy(), policy(1, pool=["Hammer"]), policy(2, pool=["UFO"], weight=0)):
        assert not graph.evaluate(bad, owns, False, allow_documented_retries=True).reaches(endpoint)


@pytest.mark.parametrize("gating", [0, 1])
def test_527_local_lower_sword_knight_smash_opens_only_the_east_peg(tmp_path, monkeypatch, gating):
    from dataclasses import replace

    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    options = dict(random_starting_mirror=0, advanced_logic=0, goal=1, area_keys=1, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=0, ability_randomization_passive_enemies=0,
                   ability_randomization_minibosses=1, room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 199, [options])
    expected = frozenset(decoded["locations"][1])
    assert {3960507, 3960577} <= expected
    target_id, graph_name = "peg_527_56_16", "local_lower_sword_knight_smash"
    key, permission = "Cabbage Cavern - Area Key", "Smash Ability"
    graph = room_traversal_graph(target_id, graph_name, area_keys=True)
    assert graph.access_region == "REGION_CABBAGE_CAVERN/ROOM_3_12_LOWER"
    assert graph_items(graph) == {key}
    assert not graph_items(room_traversal_graph(target_id, graph_name, area_keys=False))
    assert graph.required_guaranteed_source == ("SWORD_KNIGHT", "Smash") and graph.requires_fixed_grant
    source, = graph.placements
    assert (source.identity, source.renewable, source.source_key) == ("0x088CA6D0", False, "SWORD_KNIGHT")
    peg, = (edge for edge in graph.routes if edge.capability == "peg")
    assert peg.opens == target_id and peg.allowed_abilities == {"Smash"}
    assert graph.required_targets == {peg.target}
    chest = data.locations["MINOR_CHEST_CABBAGE_CAVERN_3_15"]
    assert (chest.location_id, chest.source_rom_offset) == (3960577, 0x8C9FFC)

    owns = frozenset({key, permission})
    for multiworld in (original, _rebuild_filled_archive(decoded, original)):
        world = multiworld.worlds[1]
        state, checked, won = _swept_state(multiworld)
        assert (checked, won) == (expected, True)
        assert has_graph_access(world, state, graph)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("SWORD_KNIGHT", lambda _: True).guaranteed == {"Smash"}
        result = graph.evaluate(resolver, owns, bool(gating), advanced_logic=False)
        assert any(p.node == peg.target and p.carried_room_transitions == 0 for p in result.positions)
        assert not graph.evaluate(resolver, owns - {key}, bool(gating)).reaches(peg.target)
        assert graph.evaluate(resolver, owns - {permission}, bool(gating)).reaches(peg.target) is not bool(gating)
        assert not replace(graph, placements=()).evaluate(resolver, owns, bool(gating)).reaches(peg.target)

        with monkeypatch.context() as closed:
            source_region = "REGION_CABBAGE_CAVERN/ROOM_3_14"
            gate = multiworld.get_entrance(
                format_entrance_label(source_region, "REGION_CABBAGE_CAVERN/ROOM_3_15_LOWER_ENTRY"), 1)
            assert gate.can_reach(state)
            closed.setattr(gate, "access_rule", lambda _: False)
            isolated, reached, _ = _swept_state(multiworld)
            assert has_graph_access(world, isolated, graph)
            assert 3960577 not in reached and 3960507 in reached

    for wrong in (policy(), policy(1, pool=["Hammer"]), policy(2, pool=["Smash"])):
        assert not graph.evaluate(wrong, owns, bool(gating), allow_documented_retries=True).reaches(peg.target)


@pytest.mark.parametrize("gating", [0, 1])
@pytest.mark.parametrize("seed,room,target_id,actor,equipment,check_key,address,chest_actor,owner,upstream", [
    (191, 149, "peg_149_35_18", "0x088BC434", "Hammer", "MINOR_CHEST_MOONLIGHT_MANSION_2_20",
     3960569, 0x8BC4A0, "REGION_MOONLIGHT_MANSION/ROOM_2_20", "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2_UPPER_RIGHT"),
    (172, 221, "peg_221_41_12", "0x088C192C", "Smash", "MINOR_CHEST_SPRAY_PAINT_01",
     3960500, 0x8C1ADC, "REGION_PEPPERMINT_PALACE/ROOM_7_22", "REGION_PEPPERMINT_PALACE/ROOM_7_15"),
], ids=["moonlight149-hammer", "peppermint221-smash"])
def test_existing_local_giant_rocky_preserves_native_chest(
        tmp_path, monkeypatch, gating, seed, room, target_id, actor, equipment, check_key, address,
        chest_actor, owner, upstream):
    from dataclasses import replace

    from ..traversal_data import room_traversal_graph
    from .test_cutter_progression import _generate
    from .test_logic_aware_shuffle import _omit_gsheet_playtest_routes
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    _omit_gsheet_playtest_routes(monkeypatch)

    options = dict(random_starting_mirror=0, advanced_logic=0, goal=1, area_keys=0, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, ability_randomization_passive_enemies=0,
                   ability_randomization_minibosses=1, room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, seed, [options])
    expected = frozenset(decoded["locations"][1])
    graph = room_traversal_graph(target_id, "local")
    source, = (placement for placement in graph.placements if placement.identity == actor)
    assert source.source_key == "GIANT_ROCKY"
    assert {n.room for n in graph.nodes} == {room}
    # n221 has two original Giant Rockys. Verify the upper body on its own.
    graph = replace(graph, placements=(source,))
    edge, = graph.routes
    assert edge.opens == target_id and not edge.room_transition
    check = data.locations[check_key]
    assert (check.location_id, check.source_rom_offset, check.parent_region) == (address, chest_actor, owner)
    assert check.location_id in expected

    permission_name = f"{equipment} Ability"
    permission = frozenset({permission_name})
    for multiworld in (original, _rebuild_filled_archive(decoded, original)):
        world = multiworld.worlds[1]
        state, checked, won = _swept_state(multiworld)
        assert (checked, won) == (expected, True)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        grant = resolver.grant("GIANT_ROCKY", lambda _: True)
        assert grant.guaranteed == {equipment} and not grant.randomized
        assert world.create_item(permission_name).advancement
        result = graph.evaluate(resolver, permission, bool(gating), advanced_logic=False)
        assert any(p.node == edge.target and p.carried_room_transitions == 0 for p in result.positions)
        assert graph.evaluate(resolver, frozenset(), bool(gating)).reaches(edge.target) is not bool(gating)
        assert not replace(graph, placements=()).evaluate(resolver, permission, bool(gating)).reaches(edge.target)
        assert not graph.evaluate(policy(1, pool=["Spark"]), permission, bool(gating)).reaches(edge.target)
        location = multiworld.get_location(check.label, 1)
        ingress = multiworld.get_entrance(format_entrance_label(upstream, owner), 1)
        assert ingress.can_reach(state) and location.can_reach(state)
        with monkeypatch.context() as isolated:
            isolated.setattr(location, "access_rule", lambda _: False)
            without_chest, checked, _ = _swept_state(multiworld)
            assert ingress.can_reach(without_chest) and check.location_id not in checked
