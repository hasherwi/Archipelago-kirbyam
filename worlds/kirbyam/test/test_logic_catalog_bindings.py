# mypy: ignore-errors

"""Reject invalid declarative progression and client goal bindings."""
from copy import deepcopy
import hashlib
import json

import pytest

from .. import goal_reporting_data, rules, traversal_rules
from ..data import _parse_address_catalog, data, load_json_data
from ..options import Goal


def test_client_goal_bindings_only_include_current_locations() -> None:
    ids = goal_reporting_data.goal_location_ids_by_option()
    assert ids == {
        Goal.option_dark_mind: data.locations["GOAL_DARK_MIND"].location_id,
        Goal.option_defeat_any_area_boss: data.locations["GOAL_ANY_AREA_BOSS"].location_id,
        Goal.option_defeat_area_boss: data.locations["GOAL_CONFIGURED_AREA_BOSS"].location_id,
        Goal.option_defeat_area_boss_count: data.locations["GOAL_AREA_BOSS_COUNT"].location_id,
        Goal.option_full_completion: data.locations["GOAL_100_PERCENT"].location_id,
        Goal.option_clear_goal_rooms: data.locations["GOAL_GOAL_ROOM_COUNT"].location_id,
    }
    assert goal_reporting_data.LEGACY_HIDDEN_BOSS_GOAL_OPTION == 3
    assert 3960010 not in ids.values()
    assert data.locations["GOAL_HIDDEN_AREA_BOSS"].location_id == 3960010


@pytest.mark.parametrize("field,value", [("slot_option", Goal.option_dark_mind),
                                         ("goal_location", "GOAL_DARK_MIND")])
def test_retired_goal_cannot_overlap_current_binding(field, value) -> None:
    payload = deepcopy(load_json_data("goal_logic.json"))
    assert isinstance(payload, dict)
    payload["retired_goal"][field] = value
    with pytest.raises(ValueError, match="retired goal reservation"):
        goal_reporting_data.parse_goal_catalog(payload)


def test_clear_goal_rooms_goal_has_static_location_binding() -> None:
    payload = deepcopy(load_json_data("goal_logic.json"))
    assert isinstance(payload, dict)
    goal_opt = Goal.option_clear_goal_rooms
    assert rules._GOAL_LOCATION_LABELS[goal_opt] == "Clear a Number of Goal Rooms"
    assert goal_opt in goal_reporting_data.goal_location_ids_by_option()
    assert not hasattr(Goal, "option_capture_the_flag")
    payload["goals"]["clear_goal_rooms"]["all_of"] = []
    with pytest.raises(ValueError, match="must declare requirements"):
        goal_reporting_data.parse_goal_catalog(payload)


def test_goal_catalog_drives_generation_and_reported_ids() -> None:
    catalog = goal_reporting_data.GOAL_CATALOG
    reports = goal_reporting_data.goal_location_ids_by_option()
    assert rules._GOAL_LOGIC == {mode: (goal.label, goal.clauses) for mode, goal in catalog.modes.items()}
    assert rules._GOAL_LOCATION_LABELS == {mode: goal.label for mode, goal in catalog.modes.items()}
    assert reports == {
        mode: goal.location_id for mode, goal in catalog.modes.items() if goal.location_id is not None
    }
    assert catalog.retired_slot_option not in rules._GOAL_LOGIC
    assert catalog.retired_slot_option not in reports
    reports.clear()
    assert goal_reporting_data.goal_location_ids_by_option()


def test_goal_catalog_rejects_reportable_goal_with_no_rule() -> None:
    payload = deepcopy(load_json_data("goal_logic.json"))
    assert isinstance(payload, dict)
    payload["goals"]["dark_mind"]["all_of"] = []
    with pytest.raises(ValueError, match="must declare requirements"):
        goal_reporting_data.parse_goal_catalog(payload)


def test_goal_catalog_rejects_a_second_default() -> None:
    payload = deepcopy(load_json_data("goal_logic.json"))
    assert isinstance(payload, dict)
    payload["default_goal"] = "clear_goal_rooms"
    with pytest.raises(ValueError, match="Unexpected field in Kirby goal catalog"):
        goal_reporting_data.parse_goal_catalog(payload)


@pytest.mark.parametrize(("field", "replacement", "error"), [
    ("location", "GOAL_DARK_MIND", "Invalid Kirby area boss target"),
    ("location", "BOSS_DEFEAT_5", "must uniquely cover"),
    ("name", "", "Invalid Kirby area boss target"),
])
def test_goal_catalog_rejects_invalid_area_boss_bindings(field, replacement, error) -> None:
    payload = deepcopy(load_json_data("goal_logic.json"))
    assert isinstance(payload, dict)
    payload["area_boss_targets"]["king_golem"][field] = replacement
    with pytest.raises(ValueError, match=error):
        goal_reporting_data.parse_goal_catalog(payload)


def _permission_catalogs():
    return deepcopy(load_json_data("regions/rooms.json")), deepcopy(load_json_data("abilities.json"))


def test_migrated_permissions_match_the_previous_semantic_projection() -> None:
    routes, items = traversal_rules._progression_permissions()
    # Reconstruct the exact migration baseline without the later additions.
    key = "peppermint_7_19_local_kibble"
    assert routes[key] == {"all_of": [
        {"physical_minor_check": "MINOR_CHEST_PEPPERMINT_PALACE_7_19"},
        {"reviewed_graph_sources": {"target": "metal_216_chest", "witnesses": ["peppermint291_local_missile"]}},
    ]}
    race = "rainbow_wheel_race_missile"
    assert routes[race] == {"all_of": [
        "advanced_logic",
        {"fixed_source_profile": race},
        {"guaranteed_source": "BANG_BANG"},
        {"physical_minor_check": "MINOR_CHEST_RAINBOW_ROUTE_1_06_UPPER"},
    ]}
    ufo = "peppermint_7_19_east_statue_ufo"
    bonkers_ufo = "peppermint_7_07_bonkers_ufo"
    throw = "rainbow_goal_2_giant_rocky_throw"
    frosty = "moonlight_2_01_frosty_missile"
    added_routes = {
        "mustard_map_ice", "mustard_map_fighter_1hp", "olive_goal_2_fighter_1hp",
        "olive_goal_2_crash",
        "fuse_323_crash_cannon", "fuse_502_crash_cannon", "fuse_827_crash_cannon",
        "rainbow_1_41_left_missile", "rainbow_1_41_left_ufo",
        "rainbow_1_41_right_missile", "rainbow_1_41_right_ufo", "rainbow_1_41_right_throw",
        "moonlight_2_04_doo_ufo", "moonlight_2_15_flamer_missile", "moonlight_2_15_flamer_ufo",
        "rainbow_goal_1_missile", "rainbow_goal_1_ufo", "rainbow_goal_1_throw",
        "rainbow_goal_2_batafire_missile", "rainbow_goal_2_batafire_ufo",
        "peppermint_7_07_bonkers_missile",
        "peppermint_7_09_bonkers_missile", "peppermint_7_09_bonkers_ufo",
        "peppermint_7_10_bonkers_missile", "peppermint_7_10_bonkers_ufo",
    }
    routes = {name: deepcopy(rule) for name, rule in routes.items()
              if name not in {key, race, ufo, bonkers_ufo, throw, frosty} | added_routes}
    chocolate, = (rule["reviewed_graph_sources"] for rule in
                  routes["cabbage_chocolate_carry"]["all_of"] if "reviewed_graph_sources" in rule)
    assert chocolate["target"] == "bomb_517_chocolate"
    assert chocolate["witnesses"] == [
        "hub2_entry", "hub2_missile_entry", "hub2_parasol_entry", "hub2_spark_entry",
        "hub2_ice_entry", "hub2_fighter_entry", "hub2_statues_entry",
    ]
    chocolate["witnesses"] = ["hub2_entry", "hub2_statues_entry"]
    code = next(code for code, item in data.items.items() if item.label == "Missile Ability")
    items = dict(items)
    ufo_code = next(code for code, item in data.items.items() if item.label == "UFO Ability")
    added_ufo = added_routes | {"carrot_5_13_local_source"}
    assert set(items[ufo_code]) - {ufo, bonkers_ufo} == (added_ufo & set(items[ufo_code]))
    assert items.pop(ufo_code)[:2] == (ufo, bonkers_ufo)
    throw_code = next(code for code, item in data.items.items() if item.label == "Throw Ability")
    assert items.pop(throw_code) == (throw, "rainbow_1_41_right_throw", "rainbow_goal_1_throw")
    crash_code = next(code for code, item in data.items.items() if item.label == "Crash Ability")
    items[crash_code] = tuple(name for name in items[crash_code] if name not in added_routes)
    fighter_code = next(code for code, item in data.items.items() if item.label == "Fighter Ability")
    items[fighter_code] = tuple(name for name in items[fighter_code] if name not in added_routes)
    ice_code = next(code for code, item in data.items.items() if item.label == "Ice Ability")
    items[ice_code] = tuple(
        name for name in items[ice_code] if name not in (added_routes | {"carrot_5_13_local_source"})
    )
    assert {key, race, frosty} <= set(items[code])
    items[code] = tuple(name for name in items[code] if name not in ({key, race, frosty} | added_routes))
    # Crash and Magic are now enforced directly by ADVANCED_ONLY_ABILITIES rather than JSON wrappers.
    assert "all_of" not in routes["mustard_advanced_crash"]
    routes["mustard_advanced_crash"] = {"all_of": ["advanced_logic", routes["mustard_advanced_crash"]]}
    assert "mustard_4_16_advanced_source" not in routes
    magic_code = next(item_code for item_code, item in data.items.items() if item.label == "Magic Ability")
    assert items[magic_code] == ("mustard_4_16_local_source",)
    routes["mustard_4_16_advanced_source"] = {"all_of": ["advanced_logic", {"route": "mustard_4_16_local_source"}]}
    items[magic_code] = ("mustard_4_16_advanced_source",)
    # Canonical semantic projection of the deleted standalone catalog.
    normalized = json.dumps([routes, items], sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(normalized).hexdigest() == (
        "d8927448d3662dcc2ad9117a0d0524dfa0e866fd560195387a339e3dbafe5ceb"
    )


@pytest.mark.parametrize("clause", [
    {"route": "olive_goal_2_ice"},
    {"guaranteed_source": "not_an_enemy"},
    {"fixed_source_profile": "not_a_profile"},
    {"entrance_exists": {"from_region": "REGION_GAME_START", "to_region": "REGION_WRONG"}},
    {"reviewed_graph_sources": {"target": "bomb_517_chocolate", "witnesses": ["not_a_witness"]}},
])
def test_invalid_permission_route_fails_validation(clause) -> None:
    rooms, abilities = _permission_catalogs()
    rooms["REGION_OLIVE_OCEAN/ROOM_6_GOAL_2"]["permission_progression_routes"]["olive_goal_2_ice"] = clause
    with pytest.raises(ValueError, match="Invalid Kirby permission predicate"):
        traversal_rules._compile_progression_permissions(rooms, abilities)


def test_duplicate_permission_route_across_rooms_fails_validation() -> None:
    rooms, abilities = _permission_catalogs()
    rooms["REGION_MUSTARD_MOUNTAIN/ROOM_4_16"]["permission_progression_routes"]["olive_goal_2_ice"] = (
        "advanced_logic"
    )
    with pytest.raises(ValueError, match="Duplicate or invalid Kirby permission route"):
        traversal_rules._compile_progression_permissions(rooms, abilities)


@pytest.mark.parametrize("replacement", [
    {"item": "BATTERY", "routes": ["olive_goal_2_ice"]},
    {"item": "ABILITY_UNLOCK_SPARK", "routes": ["olive_goal_2_ice"]},
    {"item": "ABILITY_UNLOCK_ICE", "routes": ["does_not_exist"]},
    {"item": "ABILITY_UNLOCK_ICE", "routes": ["olive_goal_2_ice", "olive_goal_2_ice"]},
    {"item": ["ABILITY_UNLOCK_ICE"], "routes": ["olive_goal_2_ice"]},
    {"item": "ABILITY_UNLOCK_ICE", "routes": "olive_goal_2_ice"},
    {"item": "ABILITY_UNLOCK_ICE", "routes": []},
    {},
    None,
])
def test_invalid_permission_binding_fails_validation(replacement) -> None:
    rooms, abilities = _permission_catalogs()
    abilities["Ice"]["progression_permission"] = replacement
    with pytest.raises(ValueError, match="Invalid Kirby permission promotion"):
        traversal_rules._compile_progression_permissions(rooms, abilities)


def test_ability_unlock_manifest_preserves_public_item_ids_and_labels() -> None:
    from ..enemy_ability_data import (
        ABILITY_NAME_TO_ID, ALL_GATEABLE_ABILITIES, GATEABLE_ENEMY_COPY_ABILITIES, OPTIONAL_GATEABLE_ABILITIES,
    )
    from ..items import ABILITY_UNLOCK_ITEM_ID_BY_NAME, ABILITY_UNLOCK_ITEM_LABEL_BY_NAME

    assert ALL_GATEABLE_ABILITIES == GATEABLE_ENEMY_COPY_ABILITIES + OPTIONAL_GATEABLE_ABILITIES
    assert OPTIONAL_GATEABLE_ABILITIES == ("Master",)
    assert set(ABILITY_UNLOCK_ITEM_ID_BY_NAME) == set(ALL_GATEABLE_ABILITIES)
    assert ABILITY_UNLOCK_ITEM_ID_BY_NAME == {
        name: 3860100 + ABILITY_NAME_TO_ID[name] for name in ALL_GATEABLE_ABILITIES
    }
    assert ABILITY_UNLOCK_ITEM_LABEL_BY_NAME == {name: f"{name} Ability" for name in ALL_GATEABLE_ABILITIES}


@pytest.mark.parametrize("bad_binding", [None, "NOT_AN_ITEM", "BATTERY", "ABILITY_UNLOCK_FIRE"])
def test_ability_unlock_manifest_rejects_missing_unknown_nonability_and_duplicate_bindings(bad_binding) -> None:
    from ..enemy_ability_data import ABILITY_UNLOCK_ITEM_KEY_BY_NAME
    from ..items import _resolve_ability_unlock_ids

    keys = dict(ABILITY_UNLOCK_ITEM_KEY_BY_NAME)
    if bad_binding is None:
        del keys["Ice"]
    else:
        keys["Ice"] = bad_binding
    with pytest.raises(ValueError, match="Kirby .*unlock item"):
        _resolve_ability_unlock_ids(keys)


def test_addresses_require_the_current_transport_and_native_groups() -> None:
    raw = load_json_data("addresses.json")
    transport, native, rom = _parse_address_catalog(raw)
    assert transport == data.transport_ram_addresses
    assert native == data.native_ram_addresses
    assert rom == data.rom_addresses
    assert data.ram_addresses == transport | native
    with pytest.raises(ValueError, match="transport and native maps"):
        _parse_address_catalog({"ram": {"legacy": "0x02000000"}, "rom": {}})
    with pytest.raises(ValueError, match="repeats a key"):
        _parse_address_catalog({"ram": {"transport": {"a": 1}, "native": {"a": 2}}, "rom": {}})
