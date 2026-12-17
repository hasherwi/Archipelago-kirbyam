import json
from pathlib import Path

import pytest

from ..data import LocationCategory, normalize_gba_rom_address, data as kirby_data, format_room_region_label


@pytest.mark.parametrize(
    "raw_addr, expected_offset",
    [
        (0x08000000, 0x00000000),
        (0x08F00000, 0x00F00000),
        (0x0A000000, 0x00000000),
        (0x0AF00000, 0x00F00000),
    ],
)
def test_normalize_gba_rom_address_mapped_ranges(raw_addr: int, expected_offset: int) -> None:
    assert normalize_gba_rom_address(raw_addr) == expected_offset


def test_normalize_gba_rom_address_passthrough_for_non_mapped_values() -> None:
    assert normalize_gba_rom_address(0x00F00000) == 0x00F00000


@pytest.mark.parametrize(
    "region_key, expected_label",
    [
        ("REGION_MOONLIGHT_MANSION/ROOM_2_BOSS", "Moonlight Mansion - Boss Room"),
        ("REGION_MOONLIGHT_MANSION/ROOM_2_HUB", "Moonlight Mansion - Hub Room"),
        ("REGION_RAINBOW_ROUTE/ROOM_1_HUB_1", "Rainbow Route - Hub Room - East"),
        ("REGION_RAINBOW_ROUTE/ROOM_1_HUB_2", "Rainbow Route - Hub Room - South"),
        ("REGION_RAINBOW_ROUTE/ROOM_1_HUB_3", "Rainbow Route - Hub Room - West"),
        ("REGION_RAINBOW_ROUTE/ROOM_1_HUB_4", "Rainbow Route - Hub Room - North"),
        ("REGION_CABBAGE_CAVERN/ROOM_3_HUB_1", "Cabbage Cavern - Hub Room - East"),
        ("REGION_CABBAGE_CAVERN/ROOM_3_HUB_2", "Cabbage Cavern - Hub Room - Center"),
        ("REGION_CABBAGE_CAVERN/ROOM_3_HUB_3", "Cabbage Cavern - Hub Room - West"),
        ("REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1", "Peppermint Palace - Hub Room - East"),
        ("REGION_PEPPERMINT_PALACE/ROOM_7_HUB_2", "Peppermint Palace - Hub Room - West"),
        ("REGION_MOONLIGHT_MANSION/ROOM_2_18", "Moonlight Mansion - Room 18"),
        ("REGION_MOONLIGHT_MANSION/MAIN", "Moonlight Mansion"),
    ],
)
def test_format_room_region_label(region_key: str, expected_label: str) -> None:
    assert format_room_region_label(region_key) == expected_label


def test_hub_switch_moonlight_and_peppermint_east_mapping() -> None:
    moonlight = kirby_data.locations["HUB_SWITCH_MOONLIGHT"]
    peppermint_east = kirby_data.locations["HUB_SWITCH_PEPPERMINT_EAST"]

    assert moonlight.bit_index == 1
    assert moonlight.location_id == 3960401
    assert peppermint_east.bit_index == 10
    assert peppermint_east.location_id == 3960410


def test_hub_switch_labels_match_expected_location_ids() -> None:
    expected_labels_by_location_id = {
        3960401: "Moonlight Mansion - Big Switch",
        3960402: "Rainbow Route South - Big Switch",
        3960404: "Rainbow Route West - Big Switch",
        3960409: "Radish Ruins - Big Switch",
        3960410: "Peppermint Palace East - Big Switch",
        3960411: "Rainbow Route East - Big Switch",
        3960412: "Cabbage Cavern East - Big Switch",
        3960414: "Candy Constellation - Big Switch",
    }

    labels_by_location_id = {
        location.location_id: location.label
        for location in kirby_data.locations.values()
        if location.location_id in expected_labels_by_location_id
    }

    assert labels_by_location_id == expected_labels_by_location_id


def test_all_hub_switches_have_expected_unique_transport_mapping() -> None:
    expected_hub_switch_keys = {
        "HUB_SWITCH_MOONLIGHT",
        "HUB_SWITCH_RAINBOW_ROUTE_EAST",
        "HUB_SWITCH_RAINBOW_ROUTE_SOUTH",
        "HUB_SWITCH_CABBAGE_CAVERN_CENTER",
        "HUB_SWITCH_RAINBOW_ROUTE_WEST",
        "HUB_SWITCH_CARROT",
        "HUB_SWITCH_RAINBOW_ROUTE_NORTH",
        "HUB_SWITCH_MUSTARD",
        "HUB_SWITCH_CABBAGE_CAVERN_WEST",
        "HUB_SWITCH_RADISH",
        "HUB_SWITCH_PEPPERMINT_EAST",
        "HUB_SWITCH_PEPPERMINT_WEST",
        "HUB_SWITCH_CABBAGE_CAVERN_EAST",
        "HUB_SWITCH_OLIVE",
        "HUB_SWITCH_CANDY",
    }

    hub_switches = {
        key: location
        for key, location in kirby_data.locations.items()
        if key.startswith("HUB_SWITCH_")
    }

    assert set(hub_switches) == expected_hub_switch_keys
    assert len({location.location_id for location in hub_switches.values()}) == len(hub_switches)
    assert len({location.bit_index for location in hub_switches.values()}) == len(hub_switches)
    assert {location.location_id for location in hub_switches.values()} == set(range(3960400, 3960415))
    assert {location.bit_index for location in hub_switches.values()} == set(range(15))


def test_generated_hub_switch_contract_matches_locations_data() -> None:
    world_dir = Path(__file__).resolve().parents[1]
    contract_path = world_dir / "data" / "hub_switch_contract.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))

    entries = contract["entries"]
    assert len(entries) == 15
    assert {int(entry["native_world_map_door_index"]) for entry in entries} == set(range(1, 16))
    assert {int(entry["ap_bit_index"]) for entry in entries} == set(range(15))
    assert {int(entry["world_props_unlock_index"]) for entry in entries} == set(range(1, 16))

    for entry in entries:
        location_key = str(entry["location_key"])
        location = kirby_data.locations[location_key]
        assert location.bit_index == int(entry["ap_bit_index"])


def test_all_lever_locations_have_expected_unique_mapping() -> None:
    expected_lever_keys = {
        "LEVER_MOONLIGHT_MANSION_2_11",
        "LEVER_OLIVE_OCEAN_6_13",
        "LEVER_CARROT_CASTLE_5_12",
        "LEVER_RADISH_RUINS_8_12",
    }

    levers = {
        key: location
        for key, location in kirby_data.locations.items()
        if key.startswith("LEVER_")
    }

    assert set(levers) == expected_lever_keys
    assert all(location.category == LocationCategory.LEVER for location in levers.values())
    assert {location.location_id for location in levers.values()} == set(range(3960415, 3960419))


def test_all_goal_locations_are_explicitly_region_claimed() -> None:
    claimed_locations = {
        location_key
        for region in kirby_data.regions.values()
        for location_key in region.locations
    }
    goal_location_keys = {
        location_key
        for location_key, location in kirby_data.locations.items()
        if location.category == LocationCategory.GOAL
    }

    assert goal_location_keys
    assert goal_location_keys.issubset(claimed_locations)


@pytest.mark.parametrize("removed_field", ["exit_requirements", "transitions"])
def test_directional_requirements_have_one_json_owner(removed_field: str) -> None:
    from ..data import normalize_region_exits

    assert normalize_region_exits("A", {"exits": ["B", "C"]}) == (["B", "C"], {})
    assert normalize_region_exits("A", {
        "exits": {"B": "can_pound_pegs", "C": None},
    }) == (["B", "C"], {"B": "can_pound_pegs"})
    with pytest.raises(ValueError, match="put directional requirements directly in exits"):
        normalize_region_exits("A", {"exits": ["B"], removed_field: {}})


@pytest.mark.parametrize("duplicate", [False, True], ids=["unknown", "duplicate"])
def test_region_catalog_rejects_invalid_exit_destinations(monkeypatch, duplicate: bool) -> None:
    from importlib import import_module

    data_module = import_module("worlds.kirbyam.data")
    load_json_data = data_module.load_json_data
    source = "REGION_GAME_START"
    destination = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE" if duplicate else "REGION_MISSING"

    def load_with_invalid_exit(name):
        payload = load_json_data(name)
        if name == "regions/areas.json":
            payload[source]["exits"].append(destination)
        return payload

    monkeypatch.setattr(data_module, "data", data_module.KirbyAmData())
    monkeypatch.setattr(data_module, "load_json_data", load_with_invalid_exit)
    problem = "has duplicate exit to" if duplicate else "exit references unknown region"
    with pytest.raises(ValueError) as caught:
        data_module._init()
    assert str(caught.value) == f"Region [{source}] {problem} [{destination}]"


def test_authored_location_rows_preserve_catalog_order_and_identities() -> None:
    from ..data import load_json_data

    authored = load_json_data("locations.json")
    assert isinstance(authored, dict)
    assert list(kirby_data.locations)[:len(authored)] == list(authored)
    for key, row in authored.items():
        location = kirby_data.locations[key]
        assert (location.location_id, location.category.name, location.parent_region) == (
            row["location_id"], row["category"], row["parent_region"],
        )
        assert location.label == row["label"]
        assert key in kirby_data.regions[location.parent_region].locations


_MISSING = object()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("location_id", _MISSING), ("location_id", None), ("location_id", 0),
        ("location_id", -1), ("location_id", True), ("location_id", "3960401"),
        ("location_id", 3960401.0),
        ("category", _MISSING), ("category", "SHARDS"), ("category", 0),
        ("category", True), ("category", []),
        ("parent_region", _MISSING), ("parent_region", None), ("parent_region", 1),
        ("parent_region", " "), ("parent_region", "REGION_MISSING"),
    ],
)
def test_authored_location_requires_explicit_id_category_and_owner(
    monkeypatch: pytest.MonkeyPatch, field: str, value: object,
) -> None:
    from importlib import import_module

    data_module = import_module("worlds.kirbyam.data")
    load_json_data = data_module.load_json_data
    key = "HUB_SWITCH_MOONLIGHT"

    def load_with_invalid_location(name: str):
        payload = load_json_data(name)
        if name == "locations.json":
            if value is _MISSING:
                del payload[key][field]
            else:
                payload[key][field] = value
        return payload

    monkeypatch.setattr(data_module, "data", data_module.KirbyAmData())
    monkeypatch.setattr(data_module, "load_json_data", load_with_invalid_location)
    with pytest.raises(ValueError, match=rf"{key}.*locations\.json.*{field}"):
        data_module._init()
