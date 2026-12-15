"""Focused AP-world tests for Area Key catalog and generation behavior."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from BaseClasses import CollectionState, Item, ItemClassification, MultiWorld
from test.general import setup_multiworld
from worlds.AutoWorld import call_all

from .. import KirbyAmWorld
from ..area_keys import (
    AREA_KEY_BITFIELD_MASK,
    AREA_KEY_LABEL_BY_AREA_ID,
    AREA_KEY_LABELS,
    EARLY_REACHABLE_CHECK_THRESHOLD,
    FALLBACK_STARTING_AREA_KEY_LABEL,
    area_key_bitfield_from_items,
    area_key_entrance_area_ids,
)
from ..data import data, format_entrance_label
from ..data import LocationCategory
from ..groups import ITEM_GROUPS


_PRE_GENERATE_BASIC_STEPS = (
    "generate_early",
    "create_regions",
    "create_items",
    "set_rules",
)


def _setup_before_starting_area_key(worlds, *, seed: int, options=None) -> MultiWorld:
    # Boundary tests need to adjust access before the item-stage fallback runs.
    # Separate lifecycle tests below exercise the real stage without this seam.
    # Keep the vanilla initial route while exercising only the Area Key fallback.
    if isinstance(options, list):
        options = [{"random_starting_mirror": 0, **player} for player in options]
    else:
        options = {"random_starting_mirror": 0, **(options or {})}
    with patch.object(KirbyAmWorld, "stage_create_items"):
        return setup_multiworld(worlds, steps=_PRE_GENERATE_BASIC_STEPS, seed=seed, options=options)


def _limit_reachable_checks(multiworld: MultiWorld, player: int, count: int) -> None:
    # Boundary fixtures enable RoomSanity to supply enough real reachable checks.
    state = CollectionState(multiworld)
    numeric_locations = [
        location
        for location in multiworld.get_locations(player)
        if location.address is not None
    ]
    initially_reachable = [
        location
        for location in numeric_locations
        if location.can_reach(state)
    ]
    assert len(initially_reachable) >= count

    for location in numeric_locations:
        location.access_rule = lambda _state: False
    for location in initially_reachable[:count]:
        location.access_rule = lambda _state: True


def _owned_pool_items(multiworld: MultiWorld, player: int, label: str) -> list[Item]:
    return [
        item
        for item in multiworld.itempool
        if item.player == player and item.name == label
    ]


def test_area_key_catalog_preserves_stable_ids_and_progression_tags() -> None:
    area_keys = sorted(
        (item for item in data.items.values() if "AreaKeys" in item.tags),
        key=lambda item: item.item_id,
    )

    assert [item.item_id for item in area_keys] == [*range(3860041, 3860049), 3860056]
    assert {item.label for item in area_keys} == set(AREA_KEY_LABELS)
    assert all(item.classification == ItemClassification.progression for item in area_keys)
    assert all("Unique" in item.tags for item in area_keys)
    assert ITEM_GROUPS["AreaKeys"] == set(AREA_KEY_LABELS)


def test_keyed_area_hubs_are_the_eight_always_on_core_landmarks() -> None:
    core_landmarks = sorted(
        (
            location
            for location in data.locations.values()
            if "CoreLandmark" in location.tags
        ),
        key=lambda location: location.location_id,
    )

    assert len(core_landmarks) == 8
    assert {location.category for location in core_landmarks} == {LocationCategory.ROOM_SANITY}
    assert {location.location_id for location in core_landmarks} == {
        3961070,
        3961094,
        3961119,
        3961126,
        3961163,
        3961188,
        3961221,
        3961256,
    }
    assert {location.bit_index for location in core_landmarks} == {
        80,
        104,
        141,
        169,
        189,
        211,
        240,
        253,
    }


def test_core_landmarks_fill_default_capacity_without_duplicating_room_sanity() -> None:
    off_world = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items"),
        seed=40,
        options={"room_sanity": 0},
    )
    on_world = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions"),
        seed=41,
        options={"room_sanity": 1},
    )

    off_room_locations = [
        location
        for location in off_world.get_locations(1)
        if location.address is not None
        and location.name in {
            metadata.label
            for metadata in data.locations.values()
            if metadata.category == LocationCategory.ROOM_SANITY
        }
    ]
    on_room_locations = [
        location
        for location in on_world.get_locations(1)
        if location.address is not None
        and location.name in {
            metadata.label
            for metadata in data.locations.values()
            if metadata.category == LocationCategory.ROOM_SANITY
        }
    ]

    assert len(off_room_locations) == 8
    assert len(on_room_locations) == sum(
        location.category == LocationCategory.ROOM_SANITY
        for location in data.locations.values()
    )
    assert len({location.address for location in on_room_locations}) == len(on_room_locations)
    assert all(
        len(_owned_pool_items(off_world, 1, label))
        + sum(item.name == label for item in off_world.precollected_items[1]) == 1
        for label in AREA_KEY_LABELS
    )


def test_area_key_bits_are_destination_area_ids_1_through_9() -> None:
    items = [type("Item", (), {"name": label})() for label in AREA_KEY_LABELS]
    assert area_key_bitfield_from_items(items) == AREA_KEY_BITFIELD_MASK == 0x3FE

    moonlight = type("Item", (), {"name": AREA_KEY_LABEL_BY_AREA_ID[2]})()
    candy = type("Item", (), {"name": AREA_KEY_LABEL_BY_AREA_ID[9]})()
    assert area_key_bitfield_from_items([moonlight, candy]) == (1 << 2) | (1 << 9)


def test_directed_area_key_contract_includes_rainbow_return_mirrors_but_not_escape_routes() -> None:
    gated = area_key_entrance_area_ids()
    assert gated[format_entrance_label(
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE", "REGION_MOONLIGHT_MANSION/ROOM_2_HUB"
    )] == 2
    assert any(" - Room " in entrance_name or " - Hub Room" in entrance_name for entrance_name in gated)
    assert all(area_id in range(1, 10) for area_id in gated.values())
    rainbow = [edge for edge, area in gated.items() if area == 1]
    assert len(rainbow) == 19
    assert format_entrance_label(
        "REGION_MOONLIGHT_MANSION/ROOM_2_HUB", "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"
    ) in rainbow
    assert not any(any(token in edge.split(" -> ")[0]
                       for token in ("Goal Room", "Boss Room", "Tutorial", "Dimension Mirror"))
                   for edge in rainbow)
    assert format_entrance_label(
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE", "REGION_RAINBOW_ROUTE/ROOM_1_01"
    ) not in gated
    assert format_entrance_label(
        "REGION_MOONLIGHT_MANSION/MAIN", "REGION_RAINBOW_ROUTE/MAIN"
    ) not in gated
    assert format_entrance_label(
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE", "REGION_DIMENSION_MIRROR/MAIN"
    ) not in gated


def test_item_stage_precollects_moonlight_below_viability_threshold(
    caplog: pytest.LogCaptureFixture,
) -> None:
    multiworld = _setup_before_starting_area_key(
        KirbyAmWorld,
        seed=42,
        options={"room_sanity": 1},
    )
    world = multiworld.worlds[1]
    _limit_reachable_checks(multiworld, 1, EARLY_REACHABLE_CHECK_THRESHOLD - 1)
    state_without_key = CollectionState(multiworld)
    fourth_reachable_location = next(
        location
        for location in multiworld.get_locations(1)
        if location.address is not None and not location.can_reach(state_without_key)
        and location.parent_region is not None
        and location.parent_region.can_reach(state_without_key)
    )
    fourth_reachable_location.access_rule = (
        lambda state: state.has(FALLBACK_STARTING_AREA_KEY_LABEL, 1)
    )

    original_pool_size = len(multiworld.itempool)
    assert len(_owned_pool_items(multiworld, 1, FALLBACK_STARTING_AREA_KEY_LABEL)) == 1

    with caplog.at_level(logging.INFO):
        world._ensure_starting_area_key()

    assert len(multiworld.itempool) == original_pool_size
    assert _owned_pool_items(multiworld, 1, FALLBACK_STARTING_AREA_KEY_LABEL) == []
    assert [
        item.name
        for item in multiworld.precollected_items[1]
        if item.name == FALLBACK_STARTING_AREA_KEY_LABEL
    ] == [FALLBACK_STARTING_AREA_KEY_LABEL]
    assert "precollected Moonlight Mansion - Area Key" in caplog.text
    assert world._early_reachable_check_count == EARLY_REACHABLE_CHECK_THRESHOLD - 1
    state_with_key = CollectionState(multiworld)
    assert sum(
        location.address is not None and location.can_reach(state_with_key)
        for location in multiworld.get_locations(1)
    ) == EARLY_REACHABLE_CHECK_THRESHOLD


def test_item_stage_does_not_precollect_at_viability_threshold() -> None:
    multiworld = _setup_before_starting_area_key(
        KirbyAmWorld,
        seed=43,
        options={"room_sanity": 1},
    )
    world = multiworld.worlds[1]
    _limit_reachable_checks(multiworld, 1, EARLY_REACHABLE_CHECK_THRESHOLD)

    original_pool_size = len(multiworld.itempool)
    world._ensure_starting_area_key()

    assert len(multiworld.itempool) == original_pool_size
    assert len(_owned_pool_items(multiworld, 1, FALLBACK_STARTING_AREA_KEY_LABEL)) == 1
    assert not any(
        item.name == FALLBACK_STARTING_AREA_KEY_LABEL
        for item in multiworld.precollected_items[1]
    )


def test_item_stage_does_not_duplicate_an_existing_starting_moonlight_key() -> None:
    multiworld = _setup_before_starting_area_key(
        KirbyAmWorld,
        seed=46,
    )
    world = multiworld.worlds[1]
    _limit_reachable_checks(multiworld, 1, EARLY_REACHABLE_CHECK_THRESHOLD - 1)
    multiworld.push_precollected(world.create_item(FALLBACK_STARTING_AREA_KEY_LABEL))

    original_pool_size = len(multiworld.itempool)
    original_pool_key_count = len(
        _owned_pool_items(multiworld, 1, FALLBACK_STARTING_AREA_KEY_LABEL)
    )
    world._ensure_starting_area_key()

    assert len(multiworld.itempool) == original_pool_size
    assert len(_owned_pool_items(multiworld, 1, FALLBACK_STARTING_AREA_KEY_LABEL)) == original_pool_key_count
    assert [
        item.name
        for item in multiworld.precollected_items[1]
        if item.name == FALLBACK_STARTING_AREA_KEY_LABEL
    ] == [FALLBACK_STARTING_AREA_KEY_LABEL]


def test_existing_non_moonlight_key_uses_real_state_reachability_to_avoid_fallback() -> None:
    multiworld = _setup_before_starting_area_key(
        KirbyAmWorld,
        seed=47,
        options={"room_sanity": 1},
    )
    world = multiworld.worlds[1]
    initially_reachable = [
        location
        for location in multiworld.get_locations(1)
        if location.address is not None and location.can_reach(CollectionState(multiworld))
    ]
    assert len(initially_reachable) >= EARLY_REACHABLE_CHECK_THRESHOLD
    for location in multiworld.get_locations(1):
        if location.address is not None:
            location.access_rule = lambda _state: False
    cabbage_key = AREA_KEY_LABEL_BY_AREA_ID[3]

    def requires_cabbage_key(state: CollectionState, key: str = cabbage_key) -> bool:
        return state.has(key, 1)

    for location in initially_reachable[:EARLY_REACHABLE_CHECK_THRESHOLD]:
        location.access_rule = requires_cabbage_key
    multiworld.push_precollected(world.create_item(cabbage_key))

    world._ensure_starting_area_key()

    assert world._early_reachable_check_count == EARLY_REACHABLE_CHECK_THRESHOLD
    assert not any(
        item.name == FALLBACK_STARTING_AREA_KEY_LABEL
        for item in multiworld.precollected_items[1]
    )


def test_item_stage_fallback_is_isolated_per_player() -> None:
    multiworld = _setup_before_starting_area_key(
        [KirbyAmWorld, KirbyAmWorld],
        seed=44,
        options={"room_sanity": 1},
    )
    _limit_reachable_checks(multiworld, 1, EARLY_REACHABLE_CHECK_THRESHOLD - 1)
    _limit_reachable_checks(multiworld, 2, EARLY_REACHABLE_CHECK_THRESHOLD)

    KirbyAmWorld.stage_create_items(multiworld)

    assert len(_owned_pool_items(multiworld, 1, FALLBACK_STARTING_AREA_KEY_LABEL)) == 0
    assert len(_owned_pool_items(multiworld, 2, FALLBACK_STARTING_AREA_KEY_LABEL)) == 1
    assert area_key_bitfield_from_items(multiworld.precollected_items[1]) == (1 << 1) | (1 << 2)
    assert area_key_bitfield_from_items(multiworld.precollected_items[2]) == 1 << 1


@pytest.mark.parametrize("room_sanity", [0, 1])
def test_two_player_restrictive_fill_keeps_every_area_key_out_of_its_own_lock(room_sanity: int) -> None:
    from Fill import distribute_items_restrictive

    multiworld = setup_multiworld(
        [KirbyAmWorld, KirbyAmWorld],
        seed=50,
        options={"room_sanity": room_sanity, "random_starting_mirror": 0},
    )
    distribute_items_restrictive(multiworld)

    assert multiworld.can_beat_game(CollectionState(multiworld))
    area_key_locations = [
        location
        for location in multiworld.get_filled_locations()
        if location.item is not None and location.item.name in AREA_KEY_LABELS
    ]
    precollected_keys = [item for items in multiworld.precollected_items.values()
                         for item in items if item.name in AREA_KEY_LABELS]
    # The lower-cave chest is no longer a starting check. With RoomSanity off,
    # Item creation legitimately moves each player's Moonlight key out of fill.
    assert len(area_key_locations) + len(precollected_keys) == 18
    assert len(precollected_keys) == (4 if not room_sanity else 2)
    for player in (1, 2):
        for label in AREA_KEY_LABELS:
            assert sum(item.player == player and item.name == label
                       for item in [*(location.item for location in area_key_locations),
                                    *precollected_keys] if item is not None) == 1
    assert any(
        location.item is not None and location.player != location.item.player
        for location in area_key_locations
    )

    filled_locations = multiworld.get_filled_locations()
    for area_key_location in area_key_locations:
        area_key_item = area_key_location.item
        assert area_key_item is not None
        state_without_this_key = CollectionState(multiworld)
        for other_location in filled_locations:
            other_item = other_location.item
            if other_item is not None and other_item is not area_key_item:
                state_without_this_key.collect(other_item, True)
        state_without_this_key.sweep_for_advancements()
        assert area_key_location.can_reach(state_without_this_key), (
            f"{area_key_location.item} self-locked at {area_key_location}"
        )


def test_slot_data_encodes_only_this_players_precollected_area_keys() -> None:
    multiworld = _setup_before_starting_area_key(
        [KirbyAmWorld, KirbyAmWorld],
        seed=45,
    )
    world_one = multiworld.worlds[1]
    world_two = multiworld.worlds[2]
    multiworld.push_precollected(world_one.create_item(AREA_KEY_LABEL_BY_AREA_ID[2]))
    multiworld.push_precollected(world_two.create_item(AREA_KEY_LABEL_BY_AREA_ID[9]))

    assert world_one.fill_slot_data()["starting_area_key_bitfield"] == (1 << 1) | (1 << 2)
    assert world_two.fill_slot_data()["starting_area_key_bitfield"] == (1 << 1) | (1 << 9)
    assert world_one.fill_slot_data()["core_landmark_location_ids"] == [
        3961070,
        3961094,
        3961119,
        3961126,
        3961163,
        3961188,
        3961221,
        3961256,
    ]


@pytest.mark.parametrize("room_sanity", [0, 1])
def test_starting_key_finalizes_pool_during_create_items(room_sanity: int) -> None:
    multiworld = setup_multiworld(
        KirbyAmWorld, seed=1032, steps=("generate_early", "create_regions", "create_items"),
        options={"room_sanity": room_sanity, "random_starting_mirror": 0},
    )
    created = list(multiworld.itempool)
    world = multiworld.worlds[1]
    assert sum(item.name == FALLBACK_STARTING_AREA_KEY_LABEL
               for item in multiworld.precollected_items[1]) == (0 if room_sanity else 1)
    entrance = multiworld.get_entrance(
        format_entrance_label(
            "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_MID", "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_CHEST"
        ), 1)
    rule = entrance.access_rule
    for step in ("set_rules", "connect_entrances", "generate_basic", "pre_fill"):
        call_all(multiworld, step)
        assert multiworld.itempool == created
    assert entrance.access_rule is rule
    assert len(world.auth) == 16
