"""Regression tests for KirbyAM user-facing item, location, region, entrance, and event naming."""

from __future__ import annotations

from collections import defaultdict
import re

from BaseClasses import ItemClassification
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..data import (
    data,
    format_entrance_label,
    format_region_label,
    format_room_region_label,
    load_json_data,
)
from ..regions import create_regions


def _build_minimal_world() -> KirbyAmWorld:
    return setup_multiworld(KirbyAmWorld, steps=("generate_early",), seed=1).worlds[1]


def test_map_items_use_area_then_map_naming() -> None:
    expected = {
        "Rainbow Route - Map",
        "Mustard Mountain - Map",
        "Moonlight Mansion - Map",
        "Candy Constellation - Map",
        "Olive Ocean - Map",
        "Peppermint Palace - Map",
        "Cabbage Cavern - Map",
        "Carrot Castle - Map",
        "Radish Ruins - Map",
    }
    actual = {
        item.label
        for item in data.items.values()
        if "Maps" in item.tags
    }
    assert actual == expected


def test_vitality_items_use_uniform_numbered_naming() -> None:
    expected = {f"Vitality Counter #{index}" for index in range(1, 10)}
    actual = {
        item.label
        for item in data.items.values()
        if "Vitality" in item.tags
    }
    assert actual == expected


def test_consumable_and_trap_items_use_standardized_naming() -> None:
    item_labels = {item.label for item in data.items.values()}
    assert "1-Up" in item_labels
    assert "1 Up" not in item_labels

    trap_labels = {
        item.label
        for item in data.items.values()
        if item.classification == ItemClassification.trap
    }
    assert len(trap_labels) == 9
    assert "Sleep Trap" in trap_labels
    assert "Amnesia Trap" in trap_labels
    assert all(label.endswith(" Trap") for label in trap_labels)


def test_spray_paint_items_match_native_colors() -> None:
    raw = load_json_data("colors.json")
    assert isinstance(raw, dict)
    native_colors = [
        color
        for color in raw["colors"]
        if 0 <= color["id"] < 14
    ]
    assert len(native_colors) == 14
    expected = {f"Spray Paint: {color['name']}" for color in native_colors}
    actual = {
        item.label
        for item in data.items.values()
        if "SprayPaint" in item.tags
    }
    assert actual == expected


def test_lever_and_hub_connection_items_have_no_redundant_area_digits() -> None:
    expected_levers = {
        "Moonlight Mansion Room 11 - Lever Wall",
        "Olive Ocean Room 13 - Lever Wall",
        "Carrot Castle Room 05 - Lever Wall",
        "Radish Ruins Room 12 - Lever Wall",
    }
    actual_levers = {
        item.label
        for item in data.items.values()
        if "Levers" in item.tags
    }
    assert actual_levers == expected_levers

    hub_labels = {
        item.label
        for item in data.items.values()
        if "HubConnections" in item.tags
    }
    assert "Rainbow Route Room 01 - Hub Connection" in hub_labels
    assert all(not re.search(r"\b[1-9]-\d", label) for label in hub_labels)

    assert data.items[data.item_key_to_id["COPY_ABILITY_ROOM_ACCESS"]].label == "Copy Ability Room"
    assert "Copy Ability Room Access" not in {item.label for item in data.items.values()}


def test_physical_big_chest_locations_use_size_and_location_naming() -> None:
    expected = {
        "Tutorial - Big Chest",
        "Rainbow Route Hub Room (East) - Big Chest",
        "Moonlight Mansion Entry Room - Big Chest",
        "Cabbage Cavern Goal Room - Big Chest",
        "Mustard Mountain Chest Room - Big Chest",
        "Carrot Castle Chest Room 1 - Big Chest",
        "Carrot Castle Chest Room 2 - Big Chest",
        "Olive Ocean Chest Room 1 - Big Chest",
        "Olive Ocean Chest Room 2 - Big Chest",
        "Peppermint Palace Chest Room - Big Chest",
        "Radish Ruins Chest Room 1 - Big Chest",
        "Radish Ruins Chest Room 2 - Big Chest",
        "Candy Constellation Chest Room 1 - Big Chest",
        "Candy Constellation Chest Room 2 - Big Chest",
        "Candy Constellation Chest Room 3 - Big Chest",
    }
    actual = {
        location.label
        for location in data.locations.values()
        if location.category.name in {"MAP_CHEST", "VITALITY_CHEST", "SOUND_PLAYER_CHEST"}
    }
    assert actual == expected


def test_boss_defeat_locations_use_defeat_boss_name() -> None:
    expected = {
        "Defeat Kracko",
        "Defeat King Golem",
        "Defeat Master Hand and Crazy Hand",
        "Defeat Gobbler",
        "Defeat Wiz",
        "Defeat Moley",
        "Defeat Mega Titan",
        "Defeat Dark Meta Knight",
    }
    actual = {
        location.label
        for location in data.locations.values()
        if location.category.name == "BOSS_DEFEAT"
    }
    assert actual == expected


def test_lever_locations_have_no_redundant_area_digits() -> None:
    expected = {
        "Moonlight Mansion - Lever",
        "Olive Ocean - Lever",
        "Carrot Castle - Lever",
        "Radish Ruins - Lever",
    }
    actual = {
        location.label
        for location in data.locations.values()
        if location.category.name == "LEVER"
    }
    assert actual == expected


def test_minor_chest_locations_use_clean_size_and_location_naming() -> None:
    minor = [
        location
        for location in data.locations.values()
        if location.category.name == "MINOR_CHEST"
    ]
    assert len(minor) == 65
    pattern = re.compile(r"^.+ - Small Chest(?: #([1-9]\d*))?$")
    phys_pattern = re.compile(
        r"^(REGION_[A-Z_]+/ROOM_\d+_(?:\d+|GOAL_\d+|GOAL|CHEST_\d+|CHEST|HUB_\d+|HUB|WARP|ENTRY|BOSS|CENTRAL_CIRCLE))"
    )
    grouped: dict[str, list[int | None]] = defaultdict(list)
    by_phys_room: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
    for location in minor:
        label = location.label
        assert not re.search(r"\b[1-9]-\d", label), label
        assert "Spray Paint" not in label and "Music Sheet" not in label, label
        assert not re.search(r"\((?:LOWER|UPPER|LEFT|RIGHT|CHEST|GOAL)\b", label), label
        match = pattern.match(label)
        assert match is not None, label
        base, _, _ = label.partition(" - Small Chest")
        suffix = int(match.group(1)) if match.group(1) is not None else None
        grouped[base].append(suffix)
        phys_match = phys_pattern.match(location.parent_region.split("__LOGIC__", 1)[0])
        assert phys_match is not None, location.parent_region
        by_phys_room[phys_match.group(1)].append((base, suffix))

    for base, suffixes in grouped.items():
        if len(suffixes) == 1:
            assert suffixes == [None], f"Solo chest should not be numbered: {base}"
        else:
            assert sorted(suffixes) == list(range(1, len(suffixes) + 1)), f"Non-contiguous numbering: {base}"

    for phys_room, entries in by_phys_room.items():
        bases = {base for base, _ in entries}
        suffixes = [suffix for _, suffix in entries]
        if len(entries) == 1:
            assert suffixes == [None], f"Solo room chest should not be numbered: {phys_room}"
        else:
            assert len(bases) == 1, f"Inconsistent base labels in multi-chest room {phys_room}: {bases}"
            base = next(iter(bases))
            assert "(" not in base, f"Multi-chest room should not keep compartment qualifier in base: {base}"
            assert sorted(suffixes) == list(range(1, len(suffixes) + 1)), (
                f"Non-contiguous numbering in {phys_room}: {entries}"
            )

    goal2_key = "MINOR_CHEST_MOONLIGHT_MANSION_2_GOAL_2_OBJECT_01"
    assert data.locations[goal2_key].label == "Moonlight Mansion Goal Room 2 - Small Chest #1"
    assert data.locations["MINOR_CHEST_SPRAY_PAINT_14"].label == "Moonlight Mansion Goal Room 2 - Small Chest #2"
    assert data.locations["MINOR_CHEST_MUSIC_NOTE_02"].label == "Peppermint Palace Room 06 - Small Chest #3"
    assert data.locations["MINOR_CHEST_SPRAY_PAINT_09"].label == "Peppermint Palace Room 10 - Small Chest #3"
    assert data.locations["MINOR_CHEST_CARROT_CASTLE_5_13_OBJECT_02"].label == "Carrot Castle Room 13 - Small Chest #1"
    assert data.locations["MINOR_CHEST_MUSIC_NOTE_06"].label == "Carrot Castle Room 13 - Small Chest #2"


def test_room_sanity_locations_match_room_labels_without_redundant_digits() -> None:
    room_sanity = [
        location
        for location in data.locations.values()
        if location.category.name == "ROOM_SANITY"
    ]
    assert len(room_sanity) == 263
    for location in room_sanity:
        base_room_label = format_room_region_label(location.parent_region.split("__", 1)[0]).split(" (", 1)[0]
        assert location.label == base_room_label
        assert not re.search(r"\b[1-9]-\d", location.label), location.label
        assert not location.label.endswith("(Room Visit)"), location.label
        assert "(" not in location.label, location.label


def test_ap_regions_entrances_and_events_use_standardized_names() -> None:
    world = _build_minimal_world()
    regions = create_regions(world)
    assert len(regions) == len(data.regions) + 1
    assert world.origin_region_name in regions

    bad_tokens = re.compile(r"REGION_|ROOM_|__LOGIC__|__ROOM_CHECK|\b[1-9]-\d|\bHub Room [1-9]\b| - Boss Defeat\b")
    content_words = re.compile(r"Spray Paint|Music Sheet|Lower Map", re.IGNORECASE)

    for loc in data.locations.values():
        assert not bad_tokens.search(loc.label), loc.label

    expected_hub_regions = {
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_1": "Rainbow Route - Hub Room - East",
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_2": "Rainbow Route - Hub Room - South",
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_3": "Rainbow Route - Hub Room - West",
        "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4": "Rainbow Route - Hub Room - North",
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_1": "Cabbage Cavern - Hub Room - East",
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_2": "Cabbage Cavern - Hub Room - Center",
        "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3": "Cabbage Cavern - Hub Room - West",
        "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1": "Peppermint Palace - Hub Room - East",
        "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_2": "Peppermint Palace - Hub Room - West",
        "REGION_MOONLIGHT_MANSION/ROOM_2_HUB": "Moonlight Mansion - Hub Room",
        "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB": "Mustard Mountain - Hub Room",
        "REGION_CARROT_CASTLE/ROOM_5_HUB": "Carrot Castle - Hub Room",
        "REGION_OLIVE_OCEAN/ROOM_6_HUB": "Olive Ocean - Hub Room",
        "REGION_RADISH_RUINS/ROOM_8_HUB": "Radish Ruins - Hub Room",
        "REGION_CANDY_CONSTELLATION/ROOM_9_HUB": "Candy Constellation - Hub Room",
    }
    for region_key, expected_label in expected_hub_regions.items():
        assert format_region_label(region_key) == expected_label
        assert expected_label in regions
        room_sanity_loc = next(
            loc for loc in data.locations.values()
            if loc.category.name == "ROOM_SANITY" and loc.parent_region == region_key
        )
        assert room_sanity_loc.label == expected_label

    for key in data.regions:
        formatted = format_region_label(key)
        assert formatted in regions
        assert not bad_tokens.search(formatted), formatted
        assert not content_words.search(formatted), formatted

    for region_name, region in regions.items():
        assert region.name == region_name
        assert not bad_tokens.search(region.name), region.name
        assert not content_words.search(region.name), region.name
        for exit_edge in region.exits:
            assert not bad_tokens.search(exit_edge.name), exit_edge.name
            assert not content_words.search(exit_edge.name), exit_edge.name
        for loc in region.locations:
            if loc.address is None:
                assert not bad_tokens.search(loc.name), loc.name
                assert not loc.name.endswith("."), loc.name

    for source_key, region_data in data.regions.items():
        for destination_key in region_data.exits:
            entrance_name = format_entrance_label(source_key, destination_key)
            assert not bad_tokens.search(entrance_name), entrance_name
            assert not content_words.search(entrance_name), entrance_name
