# mypy: ignore-errors

import json
import random
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from BaseClasses import ItemClassification
from Options import OptionError

from .. import KirbyAmWorld
from ..data import BASE_OFFSET, LocationCategory, data, load_json_data
from ..items import get_item_classification
from ..locations import KirbyAmLocation
from ..options import RandomizeShards
from ..starting_mirror import STARTING_MIRROR_ITEM_ID
from .support.integration_generation import generate_from_player_yamls, load_multidata_from_archive


class _DummyMultiWorld:
    def __init__(self, locations):
        self._locations = locations
        self.itempool = []

    def get_locations(self, player):
        return self._locations

    def get_location(self, name, player):
        for location in self.get_locations(player):
            if location.player == player and location.name == name:
                return location
        raise KeyError((name, player))

    def get_entrance(self, name, player):
        # This fixture builds only checks/items, not the world topology.
        raise KeyError((name, player))

    def get_player_name(self, player):
        return "KirbyAM-Test"


def _build_fill_locations() -> list[KirbyAmLocation]:
    locations: list[KirbyAmLocation] = []
    for key, meta in data.locations.items():
        if meta.category == LocationCategory.GOAL:
            continue
        if meta.category == LocationCategory.MINOR_CHEST and meta.source_rom_offset is None:
            continue
        locations.append(
            KirbyAmLocation(
                1,
                meta.label,
                meta.location_id,
                None,
                key=key,
                default_item_code=meta.default_item,
            )
        )
    return locations


def _build_world_for_create_items(
    shard_mode: int,
    *,
    minimum_health: int = 6,
    maximum_health: int = 10,
    start_with_all_maps: int = 0,
    enable_traps: int = 0,
    trap_fill_percentage: int = 25,
) -> tuple[KirbyAmWorld, list[KirbyAmLocation]]:
    locations = _build_fill_locations()
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.player = 1
    world.random = random.Random(7)
    world.multiworld = _DummyMultiWorld(locations)
    world.options = SimpleNamespace(
        shards=SimpleNamespace(value=shard_mode, current_key={
            RandomizeShards.option_vanilla: "vanilla",
            RandomizeShards.option_completely_random: "completely_random",
        }[shard_mode]),
        no_extra_lives=SimpleNamespace(value=False),
        enable_traps=SimpleNamespace(value=enable_traps),
        trap_fill_percentage=SimpleNamespace(value=trap_fill_percentage),
        minimum_health=SimpleNamespace(value=minimum_health),
        maximum_health=SimpleNamespace(value=maximum_health),
        start_with_all_maps=SimpleNamespace(value=start_with_all_maps),
    )
    return world, locations


def test_useful_item_catalog_includes_map_and_vitality() -> None:
    useful_items = [item for item in data.items.values() if item.classification & ItemClassification.useful]

    assert useful_items, "Expected at least one useful item in KirbyAM item data"
    map_items = [item for item in useful_items if "Maps" in item.tags]
    assert map_items, "Expected at least one useful map item"
    assert any("Vitality" in item.tags for item in useful_items), "Expected at least one useful vitality item"
    assert len(map_items) >= 8, "Expected full eight-area map catalog in useful items"


def test_boss_defeat_default_items_are_useful_maps() -> None:
    boss_locations = [loc for loc in data.locations.values() if loc.category == LocationCategory.BOSS_DEFEAT]
    assert boss_locations, "Expected boss defeat locations to exist"

    for location in boss_locations:
        assert location.default_item is not None, f"Expected default_item for {location.name}"
        item = data.items[location.default_item]
        assert item.classification & ItemClassification.useful, (
            f"Expected useful classification for {location.name} default item"
        )
        assert "Maps" in item.tags, f"Expected map default for {location.name}"


def test_vitality_chest_default_items_are_useful_vitality() -> None:
    vitality_locations = [loc for loc in data.locations.values() if loc.category == LocationCategory.VITALITY_CHEST]
    assert len(vitality_locations) == 4

    for location in vitality_locations:
        assert location.default_item is not None, f"Expected default_item for {location.name}"
        item = data.items[location.default_item]
        assert item.classification & ItemClassification.useful, (
            f"Expected useful classification for {location.name} default item"
        )
        assert "Vitality" in item.tags, f"Expected vitality default for {location.name}"


def test_sound_player_chest_default_item_is_useful_sound_player() -> None:
    sound_player_locations = [
        loc for loc in data.locations.values()
        if loc.category == LocationCategory.SOUND_PLAYER_CHEST
    ]
    assert len(sound_player_locations) == 1

    location = sound_player_locations[0]
    assert location.default_item is not None, f"Expected default_item for {location.name}"
    item = data.items[location.default_item]
    assert item.classification & ItemClassification.useful
    assert "SoundPlayer" in item.tags


def test_filler_catalog_includes_current_filler_set() -> None:
    filler_items = [item for item in data.items.values() if "Filler" in item.tags]
    filler_by_label = {item.label: item for item in filler_items}
    filler_labels = set(filler_by_label)

    assert filler_labels == {
        "1-Up",
        "Small Food",
        "Energy Drink",
        "Hunk of Meat",
        "Cell Phone Battery",
        "Max Tomato",
        "Invincibility Candy",
    }
    assert all("Filler" in item.tags for item in filler_items)
    assert "Life" in filler_by_label["1-Up"].tags
    assert "Consumable" in filler_by_label["Small Food"].tags
    assert "Health" in filler_by_label["Small Food"].tags
    assert "Health" in filler_by_label["Energy Drink"].tags
    assert "Health" in filler_by_label["Hunk of Meat"].tags
    assert "Battery" in filler_by_label["Cell Phone Battery"].tags
    assert filler_by_label["Cell Phone Battery"].classification == ItemClassification.useful
    assert "Health" in filler_by_label["Max Tomato"].tags
    assert "Invincibility" in filler_by_label["Invincibility Candy"].tags


def test_consumable_filler_item_ids_are_stable() -> None:
    labels_to_ids = {item.label: item.item_id for item in data.items.values()}
    shard_ids = sorted(
        item.item_id
        for item in data.items.values()
        if "Shards" in item.tags
    )

    assert labels_to_ids["1-Up"] == 3860001
    assert shard_ids == list(range(3860002, 3860010))

    assert labels_to_ids["Small Food"] == 3860026
    assert labels_to_ids["Cell Phone Battery"] == 3860027
    assert labels_to_ids["Max Tomato"] == 3860028
    assert labels_to_ids["Invincibility Candy"] == 3860029
    assert labels_to_ids["Energy Drink"] == 3860030
    assert labels_to_ids["Hunk of Meat"] == 3860031
    assert labels_to_ids["Health Down Trap"] == 3860032
    assert labels_to_ids["Life Down Trap"] == 3860033
    assert labels_to_ids["Bomb Trap"] == 3860034
    assert labels_to_ids["Battery Drain Trap"] == 3860035
    assert labels_to_ids["Life Wipeout Trap"] == 3860036
    assert labels_to_ids["Hub Teleport Trap"] == 3860300
    assert labels_to_ids["Amnesia Trap"] == 3860303
    assert "2 Up" not in labels_to_ids
    assert "3 Up" not in labels_to_ids


def test_hub_connection_item_ids_match_native_door_order() -> None:
    contract = load_json_data("hub_switch_contract.json")
    entries = sorted(contract["entries"], key=lambda entry: int(entry["native_world_map_door_index"]))
    assert len(entries) == 15

    for door_index, entry in enumerate(entries, start=1):
        door_name = str(entry["native_world_map_door_name"]).removeprefix("WORLDMAP_")
        # Native enum aliases 1/2 predate the physical destination audit.
        # Preserve those ABI aliases while checking the corrected item catalog.
        door_name = {1: "RAINBOW_ROUTE_EAST", 2: "MOONLIGHT_MANSION"}.get(door_index, door_name)
        item_key = f"HUB_CONNECTION_{door_name}"
        item_id = data.item_key_to_id[item_key]
        item = data.items[item_id]

        assert item.item_id == BASE_OFFSET + 400 + door_index
        assert item.label == f"{door_name.replace('_', ' ').title()} - Hub Connection"
        assert item.classification == ItemClassification.progression
        assert {"HubConnections", "Progression", "Unique"} <= set(item.tags)


def test_hub_connection_items_are_in_the_randomized_progression_pool() -> None:
    world, _locations = _build_world_for_create_items(RandomizeShards.option_completely_random)

    world.create_items()

    expected_ids = {
        item.item_id for item in data.items.values()
        if "HubConnections" in item.tags and item.item_id != STARTING_MIRROR_ITEM_ID
    }
    pooled_ids = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert expected_ids <= pooled_ids
    assert STARTING_MIRROR_ITEM_ID not in pooled_ids


@pytest.mark.parametrize("gating", [0, 1])
@pytest.mark.parametrize("traps", [0, 1])
def test_sleep_is_unique_filler_not_a_weighted_consumable(gating, traps):
    sleep_id = 3860111
    world, locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random, enable_traps=traps, trap_fill_percentage=100,
    )
    world.options.ability_gating = SimpleNamespace(value=gating)
    world.create_items()

    sleep = [item for item in world.multiworld.itempool if item.code == sleep_id]
    assert len(sleep) == gating
    if gating:
        assert sleep[0].classification == ItemClassification.filler
        assert sleep[0].tags == {"Abilities", "Unique"}
    assert get_item_classification(sleep_id) == ItemClassification.filler
    assert "Sleep Ability" not in world.ACTIVE_FILLER_POOL
    assert len(world.multiworld.itempool) == sum(loc.item is None for loc in locations)


def test_generated_seed_places_one_sleep_unlock(tmp_path):
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    player = tmp_path / "Kirby.yaml"
    player.write_text(
        "name: Kirby\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        "  ability_gating: true\n  random_starting_mirror: false\n  accessibility: full\n",
        encoding="utf-8",
    )
    archive = generate_archive_from_fixture(player, tmp_path / "output", seed=1086)
    payload = load_multidata_from_archive(archive)
    sleep_id = 3860111
    assert sum(code == sleep_id for code, *_ in payload["locations"][1].values()) == 1
    assert sleep_id not in payload["precollected_items"][1]


def test_ability_unlock_items_are_explicit_and_match_runtime_catalog() -> None:
    abilities_json = load_json_data("abilities.json")
    ability_items = sorted(
        (item for item in data.items.values() if "Abilities" in item.tags),
        key=lambda item: item.item_id,
    )

    expected_runtime_ids = sorted(
        int(attrs["runtime_ability_id"])
        for ability_name, attrs in abilities_json.items()
        if isinstance(attrs, dict)
        and attrs.get("runtime_ability_id") is not None
        and (bool(attrs.get("safe_to_gate", False)) or bool(attrs.get("optional_gate", False)))
    )
    expected_labels = [
        f"{ability_name} Ability"
        for ability_name, attrs in sorted(
            (
                (ability_name, attrs)
                for ability_name, attrs in abilities_json.items()
                if isinstance(ability_name, str)
                and isinstance(attrs, dict)
                and attrs.get("runtime_ability_id") is not None
                and (bool(attrs.get("safe_to_gate", False)) or bool(attrs.get("optional_gate", False)))
            ),
            key=lambda entry: (int(entry[1]["runtime_ability_id"]), entry[0]),
        )
    ]

    assert [item.item_id for item in ability_items] == [
        3860000 + 100 + runtime_id for runtime_id in expected_runtime_ids
    ]
    assert [item.label for item in ability_items] == expected_labels
    progression_abilities = {f"{name} Ability" for name in (
        "Mini", "Wheel", "Hammer", "Smash", "Fire", "Bomb", "Laser", "UFO", "Sword", "Cupid", "Cutter",
        "Stone", "Burning", "Beam", "Master",
    )}
    def expected_classification(label):
        if label == "Sleep Ability":
            return "FILLER"
        return "PROGRESSION" if label in progression_abilities else "USEFUL"

    assert all(item.classification == ItemClassification[expected_classification(item.label).lower()]
               for item in ability_items)

    # A tracker can read every unlock directly, without importing AP/Python.
    raw_items = load_json_data("items.json")
    raw_abilities = {key: attrs for key, attrs in raw_items.items() if key.startswith("ABILITY_UNLOCK_")}
    assert len(raw_abilities) == 26
    assert {attrs["item_id"] for attrs in raw_abilities.values()} == set(range(3860101, 3860127))
    for runtime_id, label in zip(expected_runtime_ids, expected_labels):
        key = f"ABILITY_UNLOCK_{label.removesuffix(' Ability').upper()}"
        expected_entry: dict[str, object] = {
            "label": label,
            "classification": expected_classification(label),
            "item_id": 3860100 + runtime_id,
            "tags": ["Abilities", "Unique"],
        }
        if key != "ABILITY_UNLOCK_MASTER":
            expected_entry["reward_art"] = f"ABILITY_{label.removesuffix(' Ability').upper()}"
        assert raw_abilities[key] == expected_entry
        assert data.item_key_to_id[key] == raw_abilities[key]["item_id"]
    assert not {"ABILITY_UNLOCK_NORMAL", "ABILITY_UNLOCK_WAIT"} & raw_items.keys()


def test_items_json_lists_every_tracker_item() -> None:
    raw_items = load_json_data("items.json")
    # Existing shard records keep their automatic IDs; ability IDs are explicit.
    explicit_ids = [attrs["item_id"] for attrs in raw_items.values() if "item_id" in attrs]
    assert len(explicit_ids) == len(set(explicit_ids))
    assert set(raw_items) == set(data.item_key_to_id)
    assert {attrs["label"] for attrs in raw_items.values()} == set(KirbyAmWorld.item_name_to_id)
    for key, attrs in raw_items.items():
        loaded = data.items[data.item_key_to_id[key]]
        assert attrs.get("item_id", loaded.item_id) == loaded.item_id
        assert loaded.label == attrs["label"]
        assert loaded.tags == frozenset(attrs["tags"])


def test_trap_metadata_is_embedded_in_items_json() -> None:
    items_json = load_json_data("items.json")

    assert items_json["TRAP_HEALTH_DOWN"]["_comment"] == (
        "This trap reduces the player's health by 2, but never kills Kirby (minimum HP is 1). "
        "Disabled by one-hit mode runtime."
    )
    assert items_json["TRAP_LIFE_DOWN"]["_comment"] == (
        "This trap reduces the player's life by 1 if lives > 0. Disabled by no-extra-lives runtime."
    )
    assert items_json["TRAP_BOMB"]["_comment"] == "This trap sets the player's health to 0, killing them."
    assert items_json["TRAP_BATTERY_DRAIN"]["_comment"] == "This trap sets the player's battery to 0."
    assert items_json["TRAP_LIFE_WIPEOUT"]["_comment"] == "This trap sets the player's lives to 0."


def test_available_trap_item_labels_include_all_traps_from_items_json() -> None:
    assert data.available_trap_item_labels == (
        "Health Down Trap",
        "Life Down Trap",
        "Bomb Trap",
        "Battery Drain Trap",
        "Life Wipeout Trap",
        "Hub Teleport Trap",
        "Sleep Trap",
        "Random Teleport Trap",
        "Amnesia Trap",
    )


def test_get_trap_item_name_can_return_life_wipeout_trap() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    seen_pool: dict[str, tuple[str, ...]] = {}

    def _choose(pool: tuple[str, ...]) -> str:
        seen_pool["pool"] = pool
        return pool[pool.index("Life Wipeout Trap")]

    world.random = SimpleNamespace(choice=_choose)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=False),
    )

    assert world.get_trap_item_name() == "Life Wipeout Trap"
    assert seen_pool["pool"] == world._active_trap_pool()


def test_no_extra_lives_removes_life_traps_from_active_trap_pool() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
    )

    assert world._active_trap_pool() == (
        "Health Down Trap",
        "Bomb Trap",
        "Battery Drain Trap",
        "Hub Teleport Trap",
        "Sleep Trap",
        "Random Teleport Trap",
        "Amnesia Trap",
    )


def test_one_hp_removes_health_down_from_active_trap_pool() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=False),
        minimum_health=SimpleNamespace(value=1),
        maximum_health=SimpleNamespace(value=5),
    )

    assert world._active_trap_pool() == (
        "Life Down Trap",
        "Bomb Trap",
        "Battery Drain Trap",
        "Life Wipeout Trap",
        "Hub Teleport Trap",
        "Sleep Trap",
        "Random Teleport Trap",
        "Amnesia Trap",
    )


def test_combined_modes_remove_life_and_health_traps_from_active_trap_pool() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
        minimum_health=SimpleNamespace(value=1),
        maximum_health=SimpleNamespace(value=5),
    )

    assert world._active_trap_pool() == (
        "Bomb Trap",
        "Battery Drain Trap",
        "Hub Teleport Trap",
        "Sleep Trap",
        "Random Teleport Trap",
        "Amnesia Trap",
    )


def test_trap_filler_percentage_replaces_eligible_filler_slots() -> None:
    world, _ = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        enable_traps=1,
        trap_fill_percentage=100,
    )

    world.create_items()

    trap_items = [item for item in world.multiworld.itempool if item.trap]
    assert trap_items, "Expected traps in pool when trap_fill_percentage is 100"


def test_active_filler_selection_is_seed_stable() -> None:
    world_a = KirbyAmWorld.__new__(KirbyAmWorld)
    world_a.random = random.Random(41)
    world_a.options = SimpleNamespace(no_extra_lives=SimpleNamespace(value=False))

    world_b = KirbyAmWorld.__new__(KirbyAmWorld)
    world_b.random = random.Random(41)
    world_b.options = SimpleNamespace(no_extra_lives=SimpleNamespace(value=False))

    picks_a = [world_a.get_filler_item_name() for _ in range(64)]
    picks_b = [world_b.get_filler_item_name() for _ in range(64)]

    assert picks_a == picks_b
    assert all(pick in KirbyAmWorld.ACTIVE_FILLER_POOL for pick in picks_a)
    assert len(KirbyAmWorld.ACTIVE_FILLER_POOL) > 1, "Expanded filler pool should contain multiple filler labels"


def test_filler_selection_respects_active_pool() -> None:
    """Verify that all filler picks are from the configured active filler pool."""
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.random = random.Random(12345)
    world.options = SimpleNamespace(no_extra_lives=SimpleNamespace(value=False))

    picks = [world.get_filler_item_name() for _ in range(50)]

    # All picks must be from the active pool, regardless of specific pool contents.
    assert all(pick in KirbyAmWorld.ACTIVE_FILLER_POOL for pick in picks), (
        f"Filler picks must be from ACTIVE_FILLER_POOL, got {set(picks)}"
    )


def test_active_filler_pool_contents() -> None:
    """Issue #295: active filler generation includes the shipped consumable set."""
    assert KirbyAmWorld.ACTIVE_FILLER_POOL == (
        "1-Up",
        "Small Food",
        "Energy Drink",
        "Hunk of Meat",
        "Cell Phone Battery",
        "Max Tomato",
        "Invincibility Candy",
    )


def test_active_filler_weights_match_whole_number_policy() -> None:
    assert KirbyAmWorld.ACTIVE_FILLER_WEIGHTS == {
        "1-Up": 15,
        "Small Food": 14,
        "Energy Drink": 17,
        "Hunk of Meat": 9,
        "Cell Phone Battery": 25,
        "Max Tomato": 15,
        "Invincibility Candy": 5,
    }


def test_no_extra_lives_excludes_1_up_from_active_filler_pool() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
    )

    assert world._active_filler_pool() == (
        "Small Food",
        "Energy Drink",
        "Hunk of Meat",
        "Cell Phone Battery",
        "Max Tomato",
        "Invincibility Candy",
    )


def test_no_extra_lives_excludes_1_up_from_weighted_pool() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
    )

    labels, weights = world._active_filler_weighted_pool()

    assert labels == (
        "Small Food",
        "Energy Drink",
        "Hunk of Meat",
        "Cell Phone Battery",
        "Max Tomato",
        "Invincibility Candy",
    )
    assert weights == (14, 17, 9, 25, 15, 5)


def test_no_extra_lives_filler_selection_never_picks_1_up() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.random = random.Random(12345)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
    )

    picks = [world.get_filler_item_name() for _ in range(50)]

    assert "1-Up" not in picks
    assert all(pick in world._active_filler_pool() for pick in picks)


def test_one_hp_exclude_vitality_counters_excludes_food_from_active_filler_pool() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=False),
        minimum_health=SimpleNamespace(value=1),
        maximum_health=SimpleNamespace(value=1),
    )

    assert world._active_filler_pool() == (
        "1-Up",
        "Cell Phone Battery",
        "Invincibility Candy",
    )


def test_one_hp_exclude_vitality_counters_and_no_extra_lives_stack_filler_exclusions() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
        minimum_health=SimpleNamespace(value=1),
        maximum_health=SimpleNamespace(value=1),
    )

    assert world._active_filler_pool() == (
        "Cell Phone Battery",
        "Invincibility Candy",
    )


def test_one_hit_and_no_extra_lives_stack_weighted_pool_exclusions() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=True),
        minimum_health=SimpleNamespace(value=1),
        maximum_health=SimpleNamespace(value=1),
    )

    labels, weights = world._active_filler_weighted_pool()

    assert labels == (
        "Cell Phone Battery",
        "Invincibility Candy",
    )
    assert weights == (25, 5)


def test_one_hp_exclude_vitality_counters_filler_selection_never_picks_healing_fillers() -> None:
    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.random = random.Random(12345)
    world.options = SimpleNamespace(
        no_extra_lives=SimpleNamespace(value=False),
        minimum_health=SimpleNamespace(value=1),
        maximum_health=SimpleNamespace(value=1),
    )

    picks = [world.get_filler_item_name() for _ in range(50)]

    assert "Small Food" not in picks
    assert "Energy Drink" not in picks
    assert "Hunk of Meat" not in picks
    assert "Max Tomato" not in picks
    assert all(pick in world._active_filler_pool() for pick in picks)


def test_payload_supports_consumable_and_life_fillers() -> None:
    payload_path = Path(__file__).resolve().parents[1] / "kirby_ap_payload" / "ap_payload.c"
    with payload_path.open("r", encoding="utf-8") as payload_file:
        payload = payload_file.read()

    assert "static void ap_grant_lives(uint8_t amount)" in payload
    assert "static void ap_grant_small_food(void)" in payload
    assert "static void ap_grant_energy_drink(void)" in payload
    assert "static void ap_grant_hunk_of_meat(void)" in payload
    assert "static uint32_t ap_grant_battery(void)" in payload
    assert "static void ap_grant_max_tomato(void)" in payload
    assert "static void ap_grant_invincibility_candy(void)" in payload
    assert "static void ap_trap_lives_wipeout(void)" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 26u" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 27u" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 28u" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 29u" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 30u" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 31u" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 36u" in payload
    assert "KIRBY_GIVE_INVINCIBILITY_FN" in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 22u" not in payload
    assert "KIRBY_ITEM_ID_BASE_OFFSET + 23u" not in payload


def test_goal_locations_remain_locked_addressless_events_after_item_creation() -> None:
    from test.general import setup_multiworld

    mw = setup_multiworld(KirbyAmWorld, steps=("generate_early", "create_regions", "create_items"))
    goals = [mw.get_location(meta.label, 1) for meta in data.locations.values()
             if meta.category == LocationCategory.GOAL]
    assert goals
    for goal in goals:
        assert goal.locked and goal.address is None
        assert goal.item is not None and goal.item.name == goal.name and goal.item.code is None
        assert all(item is not goal.item for item in mw.itempool)


def test_vanilla_shards_are_locked_to_boss_defeats() -> None:
    world, locations = _build_world_for_create_items(RandomizeShards.option_vanilla)

    world.create_items()

    boss_locations = [loc for loc in locations if data.locations[loc.key].category == LocationCategory.BOSS_DEFEAT]
    chest_locations = [loc for loc in locations if data.locations[loc.key].category == LocationCategory.MAP_CHEST]

    key_to_boss_location = {loc.key: loc for loc in boss_locations}
    ordered_boss_locations = [key_to_boss_location[f"BOSS_DEFEAT_{n}"] for n in range(1, 9)]
    locked_boss_shards = [loc.item.name for loc in ordered_boss_locations if loc.item is not None]
    assert len(locked_boss_shards) == 8
    assert all("Mirror Shard" in item_name for item_name in locked_boss_shards)
    assert locked_boss_shards == list(KirbyAmWorld._SHARD_ITEM_LABEL_ORDER)
    assert all(loc.item is None for loc in chest_locations)
    _map_chest_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.MAP_CHEST)
    _vitality_chest_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.VITALITY_CHEST)
    _sound_player_chest_count = sum(
        1 for m in data.locations.values()
        if m.category == LocationCategory.SOUND_PLAYER_CHEST
    )
    _minor_chest_count = sum(
        1 for m in data.locations.values()
        if m.category == LocationCategory.MINOR_CHEST and m.source_rom_offset is not None
    )
    assert _minor_chest_count == 65
    _hub_switch_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.HUB_SWITCH)
    _lever_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.LEVER)
    _room_sanity_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.ROOM_SANITY)
    _area_visit_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.AREA_VISIT)
    _ground_item_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.GROUND_ITEM)
    _miniboss_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.MINIBOSS_DEFEAT)
    _expected_pool_size = (
        _map_chest_count
        + _vitality_chest_count
        + _sound_player_chest_count
        + _minor_chest_count
        + _hub_switch_count
        + _lever_count
        + _room_sanity_count
        + _area_visit_count
        + _ground_item_count
        + _miniboss_count
        + sum(1 for m in data.locations.values() if m.category == LocationCategory.GOAL_GAME)
    )
    assert len(world.multiworld.itempool) == _expected_pool_size
    assert all("Mirror Shard" not in item.name for item in world.multiworld.itempool)


def test_completely_random_pool_contains_all_shards_but_bosses_are_unlocked() -> None:
    world, locations = _build_world_for_create_items(RandomizeShards.option_completely_random)

    world.create_items()

    boss_locations = [loc for loc in locations if data.locations[loc.key].category == LocationCategory.BOSS_DEFEAT]
    assert all(loc.item is None for loc in boss_locations)

    shard_items = [item for item in world.multiworld.itempool if "Shards" in item.tags]
    _boss_defeat_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.BOSS_DEFEAT)
    _major_chest_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.MAP_CHEST)
    _vitality_chest_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.VITALITY_CHEST)
    _sound_player_chest_count = sum(
        1 for m in data.locations.values()
        if m.category == LocationCategory.SOUND_PLAYER_CHEST
    )
    _minor_chest_count = sum(
        1 for m in data.locations.values()
        if m.category == LocationCategory.MINOR_CHEST and m.source_rom_offset is not None
    )
    _hub_switch_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.HUB_SWITCH)
    _lever_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.LEVER)
    _room_sanity_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.ROOM_SANITY)
    _area_visit_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.AREA_VISIT)
    _ground_item_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.GROUND_ITEM)
    _miniboss_count = sum(1 for m in data.locations.values() if m.category == LocationCategory.MINIBOSS_DEFEAT)
    _shard_item_count = len(KirbyAmWorld._SHARD_ITEM_LABEL_ORDER)
    _open_non_goal_location_count = (
        _boss_defeat_count
        + _major_chest_count
        + _vitality_chest_count
        + _sound_player_chest_count
        + _minor_chest_count
        + _hub_switch_count
        + _lever_count
        + _room_sanity_count
        + _area_visit_count
        + _ground_item_count
        + _miniboss_count
        + sum(1 for m in data.locations.values() if m.category == LocationCategory.GOAL_GAME)
    )
    _expected_pool_size = _open_non_goal_location_count
    assert len(world.multiworld.itempool) == _expected_pool_size
    assert len(shard_items) == _shard_item_count


def test_completely_random_pool_contains_each_non_filler_item_exactly_once() -> None:
    world, _locations = _build_world_for_create_items(RandomizeShards.option_completely_random)

    world.create_items()

    expected_non_filler_codes = {
        item.item_id
        for item in data.items.values()
        if "Filler" not in item.tags and item.classification != ItemClassification.trap
    }
    expected_non_filler_codes.discard(STARTING_MIRROR_ITEM_ID)  # Fixture has Random Starting Mirror off.
    expected_non_filler_codes.discard(3860126)  # Gate Master Ability is off by default.
    expected_non_filler_codes.discard(data.item_key_to_id["AREA_KEY_1"])  # Always precollected, never randomized.
    expected_non_filler_codes -= set(range(3860224, 3860229))  # Default 6..10 uses four identities.
    assert 3860501 not in expected_non_filler_codes
    assert 3860502 in expected_non_filler_codes  # Progressive Cell Battery is always active (3 copies).
    pool_codes = [item.code for item in world.multiworld.itempool if item.code is not None]
    pool_non_filler_codes = [code for code in pool_codes
                             if "Filler" not in data.items[code].tags
                             and get_item_classification(code) != ItemClassification.trap]

    assert set(pool_non_filler_codes) == expected_non_filler_codes
    assert pool_non_filler_codes.count(3860502) == 3
    assert len(pool_non_filler_codes) == len(expected_non_filler_codes) + 2
    assert len(pool_codes) >= len(expected_non_filler_codes)


def test_vanilla_pool_contains_each_non_shard_non_filler_item_exactly_once() -> None:
    world, _locations = _build_world_for_create_items(RandomizeShards.option_vanilla)

    world.create_items()

    shard_codes = {
        item.item_id for item in data.items.values() if "Shards" in item.tags
    }
    expected_non_filler_codes = {
        item.item_id
        for item in data.items.values()
        if (
            "Filler" not in item.tags and item.classification != ItemClassification.trap
            and item.item_id not in shard_codes
        )
    }
    expected_non_filler_codes.discard(STARTING_MIRROR_ITEM_ID)  # Fixture has Random Starting Mirror off.
    expected_non_filler_codes.discard(3860126)  # Gate Master Ability is off by default.
    expected_non_filler_codes.discard(data.item_key_to_id["AREA_KEY_1"])  # Always precollected, never randomized.
    expected_non_filler_codes -= set(range(3860224, 3860229))  # Default 6..10 uses four identities.
    assert 3860501 not in expected_non_filler_codes
    assert 3860502 in expected_non_filler_codes  # Progressive Cell Battery is always active (3 copies).
    pool_codes = [item.code for item in world.multiworld.itempool if item.code is not None]
    pool_non_filler_codes = [code for code in pool_codes
                             if "Filler" not in data.items[code].tags
                             and get_item_classification(code) != ItemClassification.trap]

    assert set(pool_non_filler_codes) == expected_non_filler_codes
    assert pool_non_filler_codes.count(3860502) == 3
    assert len(pool_non_filler_codes) == len(expected_non_filler_codes) + 2
    assert shard_codes.isdisjoint(set(pool_codes)), "Vanilla shard mode should not randomize shard items"


def test_create_items_fails_when_non_filler_count_exceeds_open_locations() -> None:
    boss_only_locations = [
        KirbyAmLocation(
            1,
            meta.label,
            meta.location_id,
            None,
            key=key,
            default_item_code=meta.default_item,
        )
        for key, meta in data.locations.items()
        if meta.category == LocationCategory.BOSS_DEFEAT
    ]

    world = KirbyAmWorld.__new__(KirbyAmWorld)
    world.player = 1
    world.random = random.Random(7)
    world.multiworld = _DummyMultiWorld(boss_only_locations)
    world.options = SimpleNamespace(
        shards=SimpleNamespace(
            value=RandomizeShards.option_completely_random,
            current_key="completely_random",
        )
    )

    with pytest.raises(ValueError, match="non-filler item count"):
        world.create_items()


# ── One-Hit Mode item pool tests ────────────────────────────────────────────


def _vitality_item_codes() -> set[int]:
    return {item.item_id for item in data.items.values() if "Vitality" in item.tags}


def test_one_hp_vanilla_includes_all_vitality_items() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
    )
    world.create_items()

    vitality_codes = set(sorted(_vitality_item_codes())[:4])
    pool_codes = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert vitality_codes.issubset(pool_codes), (
        "Vanilla one-hit mode should not remove vitality counter items from the pool"
    )


def test_one_hp_include_vitality_counters_includes_all_vitality_items() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        minimum_health=1, maximum_health=5,
    )
    world.create_items()

    vitality_codes = set(sorted(_vitality_item_codes())[:4])
    pool_codes = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert vitality_codes.issubset(pool_codes), (
        "include_vitality_counters mode should keep all vitality counter items in the pool"
    )


def test_vitality_items_appear_exactly_once_in_vanilla_pool() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
    )
    world.create_items()

    vitality_codes = set(sorted(_vitality_item_codes())[:4])
    pool_codes = [item.code for item in world.multiworld.itempool if item.code is not None]
    counts = Counter(code for code in pool_codes if code in vitality_codes)

    assert counts, "Expected vitality counters in vanilla pool"
    assert all(count == 1 for count in counts.values()), (
        f"Vitality counter items must be unique in pool, got counts={dict(counts)}"
    )
    assert counts.keys() == vitality_codes, (
        "Vanilla pool must contain each vitality counter exactly once"
    )


def test_vitality_items_appear_exactly_once_in_include_mode_pool() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        minimum_health=1, maximum_health=5,
    )
    world.create_items()

    vitality_codes = set(sorted(_vitality_item_codes())[:4])
    pool_codes = [item.code for item in world.multiworld.itempool if item.code is not None]
    counts = Counter(code for code in pool_codes if code in vitality_codes)

    assert counts, "Expected vitality counters in include_vitality_counters pool"
    assert all(count == 1 for count in counts.values()), (
        f"Vitality counter items must be unique in pool, got counts={dict(counts)}"
    )
    assert counts.keys() == vitality_codes, (
        "include_vitality_counters pool must contain each vitality counter exactly once"
    )


def test_one_hp_exclude_vitality_counters_removes_vitality_items() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        minimum_health=1, maximum_health=1,
    )
    world.create_items()

    vitality_codes = _vitality_item_codes()
    pool_codes = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert vitality_codes.isdisjoint(pool_codes), (
        "exclude_vitality_counters mode should have no vitality counter items in the pool"
    )


def test_one_hp_exclude_vitality_counters_pool_size_unchanged() -> None:
    """Total pool size should not change; filler fills the slots vacated by vitality items."""
    world_vanilla, _locs_v = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
    )
    world_vanilla.create_items()

    world_exclude, _locs_e = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        minimum_health=1, maximum_health=1,
    )
    world_exclude.create_items()

    assert len(world_exclude.multiworld.itempool) == len(world_vanilla.multiworld.itempool), (
        "Pool size should be the same in exclude_vitality_counters mode as in vanilla"
    )


def test_one_hp_exclude_vitality_counters_vitality_chest_locations_exist() -> None:
    """Vitality Chest locations remain in the pool; pool has enough items to fill them (with filler)."""
    world, locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        minimum_health=1, maximum_health=1,
    )
    world.create_items()

    vitality_locs = [
        loc for loc in locations
        if data.locations[loc.key].category == LocationCategory.VITALITY_CHEST
    ]
    assert len(vitality_locs) == 4, "Expected 4 vitality chest locations"

    # All vitality chest locations are open (no locked item); the pool covers them with filler.
    for loc in vitality_locs:
        assert loc.item is None, (
            f"Vitality chest location {loc.name} should be open (no locked item) in exclude mode"
        )

    # The pool size equals the number of open locations, confirming filler fills the vitality slots.
    open_count = sum(
        1 for loc in locations
        if data.locations.get(loc.key) is not None
        and data.locations[loc.key].category != LocationCategory.GOAL
        and loc.item is None
    )
    assert len(world.multiworld.itempool) == open_count, (
        "Pool size should equal the number of open non-goal locations"
    )


# ── Start-With-All-Maps item pool tests ─────────────────────────────────────


def _map_item_codes() -> set[int]:
    return {item.item_id for item in data.items.values() if "Maps" in item.tags}


def test_start_with_all_maps_excludes_map_items_from_pool() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        start_with_all_maps=1,
    )
    world.create_items()

    map_codes = _map_item_codes()
    pool_codes = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert map_codes.isdisjoint(pool_codes), (
        "start_with_all_maps mode should have no map items in the randomized pool"
    )


def test_start_with_all_maps_pool_size_unchanged() -> None:
    """Total pool size should not change; filler fills the slots vacated by map items."""
    world_baseline, _locs_b = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        start_with_all_maps=0,
    )
    world_baseline.create_items()

    world_maps, _locs_m = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        start_with_all_maps=1,
    )
    world_maps.create_items()

    assert len(world_maps.multiworld.itempool) == len(world_baseline.multiworld.itempool), (
        "Pool size should be the same with start_with_all_maps enabled as without"
    )


def test_start_with_all_maps_vanilla_shards_excludes_map_items_from_pool() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_vanilla,
        start_with_all_maps=1,
    )
    world.create_items()

    map_codes = _map_item_codes()
    pool_codes = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert map_codes.isdisjoint(pool_codes), (
        "start_with_all_maps mode should have no map items in the pool (vanilla shard mode)"
    )


def test_start_with_all_maps_off_includes_all_map_items_in_pool() -> None:
    world, _locations = _build_world_for_create_items(
        RandomizeShards.option_completely_random,
        start_with_all_maps=0,
    )
    world.create_items()

    map_codes = _map_item_codes()
    pool_codes = {item.code for item in world.multiworld.itempool if item.code is not None}
    assert map_codes.issubset(pool_codes), (
        "When start_with_all_maps is off, all map items should remain in the pool"
    )



@pytest.mark.parametrize("split_restrictions", [False, True])
def test_linked_filler_respects_all_kirby_members(tmp_path, split_restrictions):
    from .support.integration_generation import generate_from_player_yamls

    def yaml(name, *, one_hp, no_lives):
        challenge = "  minimum_health: 1\n  maximum_health: 1\n" if one_hp else ""
        lives = "  no_extra_lives: true\n" if no_lives else ""
        return (
            f"name: {name}\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
            + challenge + lives +
            "  item_links:\n"
            "    - name: Shared abilities\n"
            "      item_pool: [Abilities]\n"
            "      replacement_item: null\n"
            "      link_replacement: true\n"
        )

    multiworld = generate_from_player_yamls(
        tmp_path, 526,
        yaml("First", one_hp=True, no_lives=not split_restrictions),
        yaml("Second", one_hp=not split_restrictions, no_lives=True),
    )
    group, = multiworld.groups
    replacements = {
        loc.item.name for loc in multiworld.get_filled_locations()
        if loc.item is not None and loc.item.player == group and loc.item.name in KirbyAmWorld.ACTIVE_FILLER_POOL
    }
    assert replacements and replacements <= {"Cell Phone Battery", "Invincibility Candy"}


def _plando_kirby_yaml(name, *, links=None, planned=None, **overrides):
    game = KirbyAmWorld.game
    options = {"area_keys": True, "room_sanity": True, "ability_gating": True, **overrides}
    if links is not None:
        options["item_links"] = [links]
    if planned is not None:
        options["plando_items"] = planned
    return json.dumps({"name": name, "game": game, game: options})


@pytest.mark.parametrize("plan_type", ["missing_private", "excluded_from_link", "explicit_extra"])
def test_pool_plando_checks_linked_stone_in_stock_generation(tmp_path, caplog, plan_type):
    stone = "Stone Ability"
    link = {"name": "Copy Abilities", "item_pool": [stone], "replacement_item": None}
    if plan_type == "excluded_from_link":
        link.update(item_pool=[stone, "Sword Ability"], exclude=[stone])
    plan = {"item": stone, "location": "Rainbow Route - Central Circle", "force": True}
    if plan_type == "explicit_extra":
        plan["from_pool"] = False
    players = (
        _plando_kirby_yaml("First", links=link, planned=[plan]),
        _plando_kirby_yaml("Second", links=link),
    )
    if plan_type == "missing_private":
        with pytest.raises(OptionError, match=r"Item Link 'Copy Abilities'.*'Stone Ability'.*from-pool plando"):
            generate_from_player_yamls(tmp_path, 526, *players)
        assert not list((tmp_path / "output").glob("*.zip"))
        return

    mw = generate_from_player_yamls(tmp_path, 526, *players)
    assert not mw.get_unfilled_locations()
    assert "Could not remove" not in caplog.text
    archive, = (tmp_path / "output").glob("*.zip")
    locations = load_multidata_from_archive(archive)["locations"]
    code = KirbyAmWorld.item_name_to_id[stone]
    owners = Counter(award[1] for checks in locations.values() for award in checks.values() if award[0] == code)
    check = mw.get_location(plan["location"], 1).address
    assert tuple(locations[1][check]) == (code, 1, ItemClassification.progression)
    group, = mw.groups
    if plan_type == "explicit_extra":
        assert owners == {1: 1, group: 1}
    else:
        assert owners == {1: 1, 2: 1}
        sword_code = KirbyAmWorld.item_name_to_id["Sword Ability"]
        assert any(award[:2] == (sword_code, group) for checks in locations.values() for award in checks.values())


@pytest.mark.parametrize("explicit_extra", [False, True])
def test_pool_plando_distinguishes_real_and_extra_area_keys_without_links(tmp_path, caplog, explicit_extra):
    key = "Moonlight Mansion - Area Key"
    plans = [
        {"item": key, "location": "Rainbow Route - Central Circle", "force": True},
        {"item": key, "location": "Rainbow Route - Room 01", "force": True, "from_pool": not explicit_extra},
    ]
    player = _plando_kirby_yaml("First", planned=plans)
    if not explicit_extra:
        with pytest.raises(OptionError, match=r"from-pool plando needs another private copy of .*Moonlight Mansion"):
            generate_from_player_yamls(tmp_path, 526, player)
        assert not list((tmp_path / "output").glob("*.zip"))
        return

    mw = generate_from_player_yamls(tmp_path, 526, player)
    assert not mw.get_unfilled_locations()
    assert "Could not remove" not in caplog.text
    archive, = (tmp_path / "output").glob("*.zip")
    locations = load_multidata_from_archive(archive)["locations"][1]
    code = KirbyAmWorld.item_name_to_id[key]
    assert {check for check, award in locations.items() if award[:2] == (code, 1)} == {
        mw.get_location(plan["location"], 1).address for plan in plans
    }


@pytest.mark.parametrize("case", ["disjoint", "overlapping_forced", "synthetic"])
def test_pool_plando_credits_distinct_extra_locks_only_once(tmp_path, caplog, case):
    stone = "Stone Ability"
    first, second, third, fourth = "Rainbow Route - Central Circle", "Rainbow Route - Room 01", "Rainbow Route - Room 02", "Rainbow Route - Room 10"
    if case == "disjoint":
        plans = [
            {"item": stone, "locations": [first, second], "force": True},
            {"item": stone, "location": second, "force": True, "from_pool": False},
            {"item": stone, "location": third, "from_pool": False},
        ]
        expected = {first, second, third}
    elif case == "overlapping_forced":
        # Both minima could match the same exclusive check, but only one may claim it.
        plans = [
            {"item": stone, "locations": [first, second, third], "force": True},
            {"item": stone, "location": fourth, "force": True, "from_pool": False},
            {"item": stone, "locations": [third, fourth], "force": True, "from_pool": False},
        ]
        expected = None
    else:
        plans = [
            {"item": stone, "location": first, "force": True},
            {"item": stone, "location": second, "force": True, "from_pool": False},
            {"item": stone, "location": third, "force": True},
        ]
        expected = None

    if case == "synthetic":
        with pytest.raises(OptionError, match=r"from-pool plando needs another private copy of 'Stone Ability'"):
            generate_from_player_yamls(tmp_path, 526, _plando_kirby_yaml("First", planned=plans))
        assert not list((tmp_path / "output").glob("*.zip"))
        return

    mw = generate_from_player_yamls(tmp_path, 526, _plando_kirby_yaml("First", planned=plans))
    checks = {
        loc.name for loc in mw.get_filled_locations()
        if loc.address is not None and loc.item is not None and loc.item.name == stone
    }
    assert len(checks) == 3
    if expected is not None:
        assert checks == expected
    else:
        assert fourth in checks and checks <= {first, second, third, fourth}
    assert "Could not remove" not in caplog.text
    assert not mw.get_unfilled_locations()


@pytest.mark.parametrize(("linked", "seed", "first_player_refills"), [
    (False, 526, False), (True, 526, True), (True, 7, False),
])
def test_pool_plando_checks_actual_random_refill(tmp_path, caplog, monkeypatch, linked, seed, first_player_refills):
    battery = "Cell Phone Battery"
    location = "Rainbow Route - Central Circle"
    trap_only = {"enable_traps": True, "trap_fill_percentage": 100}
    plan = {"item": battery, "location": location, "force": True}
    links = {"name": "Stone link", "item_pool": ["Stone Ability"], "replacement_item": None,
             "link_replacement": False} if linked else None
    generated_refills = []
    create_filler = KirbyAmWorld.create_filler

    def record_refill(world):
        item = create_filler(world)
        generated_refills.append((item.player, item.name))
        return item

    monkeypatch.setattr(KirbyAmWorld, "create_filler", record_refill)
    players = [_plando_kirby_yaml("First", links=links, planned=[plan], **trap_only)]
    if linked:
        players.append(_plando_kirby_yaml("Second", links=links, **trap_only))
    if not first_player_refills:
        with pytest.raises(OptionError, match=r"from-pool plando needs another private copy of 'Cell Phone Battery'"):
            generate_from_player_yamls(tmp_path, seed, *players)
        assert not list((tmp_path / "output").glob("*.zip"))
        if linked:
            # Both players draw a battery, but stock Item Link selects only the second player's.
            assert generated_refills == [(1, battery), (2, battery)]
        else:
            assert not generated_refills
        return

    mw = generate_from_player_yamls(tmp_path, seed, *players)
    item = mw.get_location(location, 1).item
    assert item is not None and item.name == battery and item.player == 1 and item.random_pool_refill
    assert "Could not remove" not in caplog.text
    assert not mw.get_unfilled_locations()


def test_pool_plando_does_not_double_count_starting_key_fallback(tmp_path, monkeypatch):
    from worlds import kirbyam as world_module

    battery = "Cell Phone Battery"
    # Exercise the real early fallback and keep its one refill deterministic.
    monkeypatch.setattr(world_module, "EARLY_REACHABLE_CHECK_THRESHOLD", 10_000)
    monkeypatch.setattr(KirbyAmWorld, "get_filler_item_name", lambda _world: battery)
    plans = [
        {"item": battery, "location": check, "force": True}
        for check in ("Rainbow Route - Central Circle", "Rainbow Route - Room 01")
    ]
    player = _plando_kirby_yaml("First", planned=plans, enable_traps=True, trap_fill_percentage=100)
    with pytest.raises(OptionError, match=r"from-pool plando needs another private copy of 'Cell Phone Battery'"):
        generate_from_player_yamls(tmp_path, 526, player)
    assert not list((tmp_path / "output").glob("*.zip"))


@pytest.mark.parametrize("pooled_copies", [1, 2])
@pytest.mark.parametrize("failed_pool_plans", [0, 1, 2])
def test_pool_plando_distinguishes_optional_extra_with_identical_targets(
    tmp_path, caplog, pooled_copies, failed_pool_plans,
):
    stone = "Stone Ability"
    targets = ["Rainbow Route - Central Circle", "Rainbow Route - Room 01"]
    pool = {"item": stone} if pooled_copies == 1 else {"items": {stone: pooled_copies}}
    plans = [
        {**pool, "locations": targets, "force": True},
        {"item": stone, "locations": targets, "force": False, "from_pool": False},
    ]
    options = {}
    if failed_pool_plans:
        # An optional plan can draw its candidate from the pool and return it
        # when its only target is excluded. It places no lock of its own.
        excluded_check = "Rainbow Route - Room 02"
        options["exclude_locations"] = [excluded_check]
        plans.extend(
            {"item": stone, "location": excluded_check, "force": False} for _ in range(failed_pool_plans)
        )
    player = _plando_kirby_yaml("First", planned=plans, **options)
    if pooled_copies == 2:
        # The forced plan fills both targets, one with a synthetic Stone.
        # A matching optional plan does not prove that it placed anything.
        with pytest.raises(OptionError, match=r"from-pool plando needs another private copy of 'Stone Ability'"):
            generate_from_player_yamls(tmp_path, 526, player)
        assert "Could not remove Stone Ability" in caplog.text
        assert not list((tmp_path / "output").glob("*.zip"))
        return

    mw = generate_from_player_yamls(tmp_path, 526, player)
    archive, = (tmp_path / "output").glob("*.zip")
    locations = load_multidata_from_archive(archive)["locations"][1]
    code = KirbyAmWorld.item_name_to_id[stone]
    assert {check for check, award in locations.items() if award[:2] == (code, 1)} == {
        mw.get_location(target, 1).address for target in targets
    }
    assert not mw.get_unfilled_locations()
    assert "Could not remove" not in caplog.text


def test_plando_capacity_counts_a_shared_observed_lock_once():
    from ..items import _unmatched_plando_claims

    stone = "Stone Ability"
    shared, *other = [KirbyAmLocation(1, f"Check {index}", index) for index in range(1, 5)]
    targets = [{shared}, {shared}, set(other)]
    observed = {location: (1, stone) for location in [shared, *other]}
    claims = Counter({(index, stone): 1 for index in range(len(targets))})

    # Three blocks can name four locks, but only two simultaneous placements
    # are possible: the first pair competes for the same physical check.
    assert _unmatched_plando_claims(claims, targets, observed, set(observed)).total() == 1


@pytest.mark.parametrize("seed", [4, 526])
@pytest.mark.parametrize("synthetic", [False, True])
@pytest.mark.parametrize("dead_pool_plan", [False, True])
def test_pool_plando_mixed_names_share_one_block_budget(tmp_path, caplog, seed, synthetic, dead_pool_plan):
    stone, sword = "Stone Ability", "Sword Ability"
    targets = ["Rainbow Route - Central Circle", "Rainbow Route - Room 01", "Rainbow Route - Room 02", "Rainbow Route - Room 10"]
    plans = [
        {"items": {stone: 2 if synthetic else 1, sword: 1}, "count": 3 if synthetic else 1,
         "locations": targets, "force": True},
        *({"item": item, "locations": targets, "force": False, "from_pool": False} for item in (stone, sword)),
    ]
    options = {}
    if dead_pool_plan:
        check = "Rainbow Route - Room 17"
        options["exclude_locations"] = [check]
        plans.append({"items": {stone: 1, sword: 1}, "count": 1, "location": check, "force": False})
    player = _plando_kirby_yaml("First", planned=plans, **options)
    if synthetic:
        with pytest.raises(OptionError, match=r"from-pool plando needs another private copy of 'Stone Ability'"):
            generate_from_player_yamls(tmp_path, seed, player)
        assert "Could not remove Stone Ability" in caplog.text
        assert not list((tmp_path / "output").glob("*.zip"))
        return

    mw = generate_from_player_yamls(tmp_path, seed, player)
    archive, = (tmp_path / "output").glob("*.zip")
    locations = load_multidata_from_archive(archive)["locations"][1]
    codes = {KirbyAmWorld.item_name_to_id[name] for name in (stone, sword)}
    assert Counter(award[0] for award in locations.values() if award[0] in codes) == dict.fromkeys(codes, 2)
    assert sum(locations[mw.get_location(check, 1).address][0] in codes for check in targets) == 3
    assert "Could not remove" not in caplog.text
    assert not mw.get_unfilled_locations()


def test_plando_pool_capacity_can_reassign_required_locks_and_respects_name_caps():
    from ..items import _PoolPlandoBlock, _max_optional_pool_locks

    sword, stone = "Sword Ability", "Stone Ability"
    required, first, second = [KirbyAmLocation(1, f"Check {index}", index) for index in range(1, 4)]
    observed = {required: (1, sword), first: (1, stone), second: (1, stone)}
    blocks = [
        _PoolPlandoBlock(2, Counter({sword: 1, stone: 1}), set(observed)),
        _PoolPlandoBlock(1, Counter({sword: 1}), {required}),
    ]
    # A Stone name quota still caps the two optional locks, even with two total
    # places left. A tighter first block then has to move the required Sword.
    assert _max_optional_pool_locks(blocks, observed, {required}, {first, second}) == 1
    blocks[0] = _PoolPlandoBlock(1, blocks[0].offered, blocks[0].locations)
    assert _max_optional_pool_locks(blocks, observed, {required}, {first, second}) == 1
    assert _max_optional_pool_locks(blocks[:1], observed, {required}, {first, second}) == 0
