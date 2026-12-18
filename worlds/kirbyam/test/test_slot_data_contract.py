"""Protocol contract tests for KirbyAM slot_data parity (Issue #300)."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import Mock

import pytest

from .. import KirbyAmWorld
from ..conditional_routes import CANDY_FUSE
from ..options import Goal


CANDY912_FUSE_SLOT_KEY = CANDY_FUSE.SLOT_KEY

PROTOCOL_PATH = Path(__file__).resolve().parents[1] / "PROTOCOL.md"
_DOC_SLOT_DATA_HEADER = "`slot_data` currently includes:"
_DOC_SLOT_DATA_FOOTER = "DeathLink runtime behavior contract:"


def _documented_slot_data_keys() -> list[str]:
    text = PROTOCOL_PATH.read_text(encoding="utf-8")

    start = text.find(_DOC_SLOT_DATA_HEADER)
    assert start != -1, "PROTOCOL.md slot_data section header is missing"

    end = text.find(_DOC_SLOT_DATA_FOOTER, start)
    assert end != -1, "PROTOCOL.md slot_data section footer is missing"

    block = text[start:end]
    keys = re.findall(r"^- `([a-z0-9_]+)` \(", block, flags=re.MULTILINE)
    assert keys, "No documented slot_data keys were parsed from PROTOCOL.md"
    return keys


def _emit_slot_data_for_contract_test(
        goal: int = Goal.option_dark_mind, *, linked_candy_fuse: bool = False) -> dict[str, object]:
    # Use a lightweight world stub so contract tests fail only on key drift,
    # not on full world-generation dependencies.
    world = KirbyAmWorld.__new__(KirbyAmWorld)

    options = Mock()
    options.goal = Mock(value=goal)
    options.exclude_locations.value = set()
    options.exclude_trap_types.value = set()
    options.starting_kirby_color = Mock(value=0, current_key="pink")
    options.as_dict.return_value = {
        "goal": goal,
        "configured_area_boss": 7,
        "required_area_bosses": 3,
        "require_dark_mind": True,
        "skip_to_dark_mind_eye": False,
        "required_goal_rooms": 8,
        "shards": 2,
        "start_with_all_maps": False,
        "retain_ability_on_hit": False,
        "random_starting_mirror": True,
        "starting_kirby_color": 7,
        "no_extra_lives": False,
        "ability_gating": True,
        "gate_master_ability": False,
        "advanced_logic": 0,
        "enable_traps": False,
        "trap_fill_percentage": 25,
        "enemy_health_multiplier": 100,
        "minimum_health": 6,
        "maximum_health": 10,
        "death_link": True,
        "damage_link": False,
        "energy_link": False,
        "knockback_link": False,
        "ability_randomization_mode": 1,
        "ability_randomization_boss_spawns": True,
        "ability_randomization_minibosses": False,
        "ability_randomization_passive_enemies": False,
        "ability_randomization_no_ability_weight": 55,
        "ability_randomization_statues": False,
        "room_sanity": False,
        "item_sanity": False,
        "miniboss_checks": False,
        "combine_area_keys_and_hub_connections": False,
        "ability_decay_mode": 0,
        "ability_decay_timer": 60,
        "ability_decay_transitions": 5,
        "experimental_room_transition_randomization": 0,
        "experimental_room_transition_hub_mirrors": False,
        "experimental_room_transition_bosses": 0,
        "experimental_room_transition_warp_stars": True,
        "experimental_room_transition_cannons": False,
    }

    for key in (
        "ability_randomization_mode",
        "ability_gating",
        "gate_master_ability",
        "skip_to_dark_mind_eye",
        "minimum_health",
        "maximum_health",
        "enemy_health_multiplier",
        "room_sanity",
        "item_sanity",
        "miniboss_checks",
        "combine_area_keys_and_hub_connections",
    ):
        setattr(options, key, Mock(value=int(options.as_dict.return_value[key])))
    world.options = options
    world._candy912_linked_west_fuse = linked_candy_fuse
    world._resolved_starting_kirby_color_id = 7
    world._resolved_starting_kirby_color_name = "Sapphire"
    world._resolved_starting_kirby_color_key = "sapphire"
    world._resolved_starting_kirby_color_source = "native"
    world._resolved_player_palettes = ()
    world._resolved_configured_area_boss_goal_key = "BOSS_DEFEAT_3"
    import random
    from ..ability_randomization import build_enemy_copy_ability_policy
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(1086), 1, True, False,
        include_passive_enemies=False, no_ability_weight=55)

    slot_data = KirbyAmWorld.fill_slot_data(world)
    options.as_dict.assert_called_once_with(
        "goal",
        "require_dark_mind",
        "skip_to_dark_mind_eye",
        "configured_area_boss",
        "required_area_bosses",
        "required_goal_rooms",
        "shards",
        "start_with_all_maps",
        "retain_ability_on_hit",
        "random_starting_mirror",
        "starting_kirby_color",
        "no_extra_lives",
        "ability_gating",
        "gate_master_ability",
        "advanced_logic",
        "enable_traps",
        "trap_fill_percentage",
        "enemy_health_multiplier",
        "minimum_health",
        "maximum_health",
        "death_link",
        "damage_link",
        "energy_link",
        "knockback_link",
        "ability_randomization_mode",
        "ability_randomization_boss_spawns",
        "ability_randomization_minibosses",
        "ability_randomization_passive_enemies",
        "ability_randomization_no_ability_weight",
        "ability_randomization_statues",
        "room_sanity",
        "item_sanity",
        "miniboss_checks",
        "combine_area_keys_and_hub_connections",
        "ability_decay_mode",
        "ability_decay_timer",
        "ability_decay_transitions",
        "experimental_room_transition_randomization",
        "experimental_room_transition_hub_mirrors",
        "experimental_room_transition_bosses",
        "experimental_room_transition_warp_stars",
        "experimental_room_transition_cannons",
        toggles_as_bools=True,
    )
    return slot_data


@pytest.mark.parametrize(
    "goal",
    [
        Goal.option_dark_mind,
        Goal.option_defeat_any_area_boss,
        Goal.option_defeat_area_boss,
        Goal.option_defeat_area_boss_count,
        Goal.option_full_completion,
        Goal.option_clear_goal_rooms,
    ],
)
@pytest.mark.parametrize("linked_candy_fuse", [False, True])
def test_protocol_slot_data_keys_match_emitted_slot_data_keys(goal: int, linked_candy_fuse: bool) -> None:
    keys = set(_documented_slot_data_keys())
    if goal != Goal.option_full_completion:
        keys.remove("full_completion_version")
    if not linked_candy_fuse:
        keys.remove(CANDY912_FUSE_SLOT_KEY)
    keys.discard("room_transitions")
    keys.discard("player_kirby_palettes")
    slot_data = _emit_slot_data_for_contract_test(goal, linked_candy_fuse=linked_candy_fuse)
    if linked_candy_fuse:
        assert slot_data[CANDY912_FUSE_SLOT_KEY] is True
    documented = sorted(keys)
    emitted = sorted(slot_data)

    assert emitted == documented, (
        "slot_data contract drift detected between emitted fields and PROTOCOL.md. "
        f"documented={documented}, emitted={emitted}"
    )


def test_enemy_health_multiplier_contract_field_has_expected_shape() -> None:
    slot_data = _emit_slot_data_for_contract_test()

    assert isinstance(slot_data["enemy_health_multiplier"], int)
    assert 50 <= slot_data["enemy_health_multiplier"] <= 500


def test_enemy_randomization_contract_fields_present_with_expected_shapes() -> None:
    slot_data = _emit_slot_data_for_contract_test()

    assert isinstance(slot_data["ability_randomization_mode"], int)
    assert isinstance(slot_data["ability_randomization_statues"], bool)
    assert isinstance(slot_data["enemy_copy_ability_whitelist"], list)
    assert slot_data["enemy_copy_ability_whitelist"]
    assert isinstance(slot_data["enemy_copy_ability_policy"], dict)


def test_starting_kirby_color_contract_fields_present_with_expected_shapes() -> None:
    slot_data = _emit_slot_data_for_contract_test()

    assert "world_version" in slot_data
    assert isinstance(slot_data["world_version"], str)
    assert slot_data["world_version"]

    assert isinstance(slot_data["starting_kirby_color"], int)
    assert isinstance(slot_data["starting_kirby_color_name"], str)
    assert slot_data["starting_kirby_color_name"]
    assert isinstance(slot_data["starting_kirby_color_key"], str)
    assert slot_data["starting_kirby_color_key"]
    assert slot_data["starting_kirby_color_source"] in {"native", "curated", "player"}
    assert isinstance(slot_data["player_kirby_palette_count"], int)
    assert slot_data["player_kirby_palette_count"] >= 0
    assert isinstance(slot_data["starting_kirby_color_randomize_on_room_transition"], bool)
    assert isinstance(slot_data["starting_kirby_color_randomize_on_hit"], bool)
    assert isinstance(slot_data["starting_kirby_color_randomize_on_death"], bool)

    assert "goal_configured_area_boss_key" in slot_data
    assert slot_data["goal_configured_area_boss_key"] is None or isinstance(
        slot_data["goal_configured_area_boss_key"],
        str,
    )

    assert isinstance(slot_data["ability_gating"], bool)


def test_tracker_surface_contract_fields_present_with_expected_shapes() -> None:
    slot_data = _emit_slot_data_for_contract_test()

    assert isinstance(slot_data["stake_breaking_abilities"], list)
    assert slot_data["stake_breaking_abilities"]
    assert all(isinstance(name, str) for name in slot_data["stake_breaking_abilities"])

    assert isinstance(slot_data["ability_gateable_abilities"], list)
    assert all(isinstance(name, str) for name in slot_data["ability_gateable_abilities"])

    assert isinstance(slot_data["ability_unlock_items"], dict)
    assert all(isinstance(name, str) for name in slot_data["ability_unlock_items"].keys())
    assert all(isinstance(label, str) for label in slot_data["ability_unlock_items"].values())

    assert isinstance(slot_data["stake_gated_transitions"], list)
    assert slot_data["stake_gated_transitions"]
    assert all(isinstance(name, str) for name in slot_data["stake_gated_transitions"])

    assert isinstance(slot_data["locations"], dict)
    assert slot_data["locations"]
    first_location = next(iter(slot_data["locations"].values()))
    assert isinstance(first_location, dict)
    assert isinstance(first_location["label"], str)
    assert isinstance(first_location["location_id"], int)
    assert isinstance(first_location["category"], str)
    assert isinstance(first_location["tags"], list)

    assert isinstance(slot_data["rooms"], dict)
    assert slot_data["rooms"]
    first_room = next(iter(slot_data["rooms"].values()))
    assert isinstance(first_room, dict)
    assert isinstance(first_room["label"], str)
    assert isinstance(first_room["exits"], list)
    assert isinstance(first_room["parent_region"], str)

    assert isinstance(slot_data["unique_items"], list)
    assert slot_data["unique_items"]
    assert all(isinstance(item, str) for item in slot_data["unique_items"])
