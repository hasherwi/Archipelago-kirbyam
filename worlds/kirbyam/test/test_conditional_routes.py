"""Shared room-authored route guards keep their exact scope and physical weld."""
from copy import deepcopy

import pytest

from .. import conditional_routes as rules
from ..traversal_data import _validate_conditional_routes


@pytest.mark.parametrize("name, count", [
    ("candy_9_12_linked_fuse", 2),
    ("mustard_room_4_16_timer", 1),
    ("mustard_room_4_16_stock_statue_bomb", 1),
    ("mustard_room_4_16_stock_statue_ufo", 2),
    ("carrot_yellow_cupid", 1),
])
def test_route_contracts_attached_and_validate_once(name, count):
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


def test_unknown_condition_ability_cannot_be_silently_ignored():
    row, _ = rules.contract(rules.CANDY_FUSE.CONTRACT)
    bad = deepcopy(row)
    bad["conditional_routes"][0]["witnesses"][1]["guaranteed_source"]["ability"] = "PossiblyFire"
    with pytest.raises(ValueError, match="grant"):
        _validate_conditional_routes(bad, set())


@pytest.mark.parametrize("mutation,match", [
    ("wrong_existing_region", "Detached"),
    ("ambiguous_fixture_option", "activation"),
    ("nonrepresentable_timer", "activation"),
])
def test_authoring_rejects_ambiguous_or_detached_conditions(mutation, match):
    name = "mustard_room_4_16_timer" if mutation == "nonrepresentable_timer" else "carrot_yellow_cupid"
    row, _ = rules.contract(name)
    bad = deepcopy(row)
    activation = next(profile["activation"] for profile in bad["conditional_routes"] if profile["contract"] == name)
    if mutation == "nonrepresentable_timer":
        activation["source_policy_values"]["room16_switch_timer_frames"] = 65536
    elif mutation == "wrong_existing_region":
        activation["source_region"] = "REGION_GAME_START"
    else:
        activation["fixture_only_options"].extend(activation["any_boolean_options"])
    with pytest.raises(ValueError, match=match):
        _validate_conditional_routes(bad, set())


def test_wheel_live_statue_keeps_exact_recorded_fixture():
    _, profile = rules.contract("rainbow_wheel_race_west_live_statue")
    assert profile["activation"]["fixture_options"] == {
        "ability_randomization_mode": 2, "ability_randomization_statues": 1,
        "ability_randomization_no_ability_weight": 100, "area_keys": 0,
        "ability_gating": 1, "room_sanity": 0, "enemy_health_multiplier": 100,
        "minimum_health": 6, "one_hit_mode": 0,
    }


@pytest.mark.parametrize("option,value", [
    ("ability_randomization_no_ability_weight", 101),
    ("ability_gating", 2), ("one_hit_mode", True),
    ("minimum_health", 0), ("enemy_health_multiplier", 0),
])
def test_wheel_live_statue_rejects_out_of_range_fixture_options(option, value):
    row, _ = rules.contract("rainbow_wheel_race_west_live_statue")
    bad = deepcopy(row)
    bad["conditional_routes"][0]["activation"]["fixture_options"][option] = value
    with pytest.raises(ValueError, match="Invalid conditional"):
        _validate_conditional_routes(bad, set())


@pytest.mark.parametrize("mutation", ["east_statue", "remove_hub_approach", "reroute"])
def test_wheel_live_statue_keeps_exact_physical_scope(mutation):
    row, _ = rules.contract("rainbow_wheel_race_west_live_statue")
    bad = deepcopy(row)
    graph = bad["conditional_routes"][0]["witnesses"][0]["graph"]
    if mutation == "east_statue":
        graph["sources"][0]["inventory_id"] = "room:190/template:0x088B7CEC"
    elif mutation == "remove_hub_approach":
        graph["routes"].pop(0)
    else:
        graph["nodes"][2]["native_room"] = 110
    with pytest.raises(ValueError, match="Invalid conditional statue"):
        _validate_conditional_routes(bad, set())



@pytest.mark.parametrize("mutation,match", [
    ("live_mode", "activation"), ("unfixed", "fixed source"),
    ("target_side_start", "independent access"), ("behind_exit", "independent access"),
])
def test_mode_scoped_graph_rejects_live_roll_and_self_lock(mutation, match):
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
