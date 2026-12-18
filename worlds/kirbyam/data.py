"""
Pulls static game data from JSON files in ``worlds/kirbyam/data/`` into typed models.

All authored AP identities, item/location catalogs, and region ownership are
validated at import time when the singleton ``data`` container initializes.
"""
from __future__ import annotations

import pkgutil
import re
from dataclasses import dataclass
from enum import IntEnum
from importlib import resources
from pathlib import Path
from typing import Any, Iterable, NamedTuple, cast

import orjson

from BaseClasses import ItemClassification


# Base of the stable KirbyAM AP item ID range.
BASE_OFFSET = 3_860_000
_ROOM_REGION_KEY_PATTERN = re.compile(r"^REGION_([A-Z_]+)/ROOM_(\d+)_([A-Z0-9_]+)$")
_AREA_MAIN_REGION_KEY_PATTERN = re.compile(r"^REGION_([A-Z_]+)/MAIN$")

_AREA_NAME_BY_TOKEN: dict[str, str] = {
    "GAME_START": "Tutorial",
    "TUTORIAL": "Tutorial",
    "COPY_ABILITY_ROOM": "Copy Ability Room",
    "DIMENSION_MIRROR": "Dimension Mirror",
    "RAINBOW_ROUTE": "Rainbow Route",
    "MOONLIGHT_MANSION": "Moonlight Mansion",
    "CABBAGE_CAVERN": "Cabbage Cavern",
    "MUSTARD_MOUNTAIN": "Mustard Mountain",
    "CARROT_CASTLE": "Carrot Castle",
    "OLIVE_OCEAN": "Olive Ocean",
    "PEPPERMINT_PALACE": "Peppermint Palace",
    "RADISH_RUINS": "Radish Ruins",
    "CANDY_CONSTELLATION": "Candy Constellation",
}

_AREA_NAME_BY_NUMBER: dict[int, str] = {
    0: "Tutorial",
    1: "Rainbow Route",
    2: "Moonlight Mansion",
    3: "Cabbage Cavern",
    4: "Mustard Mountain",
    5: "Carrot Castle",
    6: "Olive Ocean",
    7: "Peppermint Palace",
    8: "Radish Ruins",
    9: "Candy Constellation",
}

_DIRECTIONAL_HUB_LABELS: dict[tuple[str, int], str] = {
    ("RAINBOW_ROUTE", 1): "East",
    ("RAINBOW_ROUTE", 2): "South",
    ("RAINBOW_ROUTE", 3): "West",
    ("RAINBOW_ROUTE", 4): "North",
    ("CABBAGE_CAVERN", 1): "East",
    ("CABBAGE_CAVERN", 2): "Center",
    ("CABBAGE_CAVERN", 3): "West",
    ("PEPPERMINT_PALACE", 1): "East",
    ("PEPPERMINT_PALACE", 2): "West",
}

_SUBROOM_QUALIFIER_OVERRIDES: dict[str, str] = {
    "TOP_MUSTARD": "Top to Mustard Mountain",
    "EAST_MOONLIGHT": "East to Moonlight Mansion",
    "ENTRY_FROM_MOONLIGHT": "Entry from Moonlight Mansion",
    "CARROT_SIDE": "Carrot Castle Side",
    "CUT": "Past Rope",
    "SUB": "Subroom",
    "SUBROOM": "Subroom",
    "MID": "Middle",
    "LOWER_MID": "Lower Middle",
    "BOTTOM_MINOR": "Bottom Chest",
    "HAPPY_NOTES_ENTRY": "Entry from Room 12",
    "RIGHT_SPRAY": "Right Entry",
    "LOWER_MAP": "Lower Big Chest",
}

_ENTRY_FROM_OR_PATTERN = re.compile(r"^ENTRY_FROM_(\d+)_(\d+)_OR_(\d+)_(\d+)$")
_ENTRY_FROM_PATTERN = re.compile(r"^ENTRY_FROM_(\d+)_(\d+)$")
_FROM_ROOM_PATTERN = re.compile(r"^FROM_(\d+)_(\d+)$")
_SPECIAL_PREFIX_ROOM_PATTERN = re.compile(r"^(HUB|GOAL|CHEST)_(\d+)(?:_(.+))?$")
_NUMERIC_ROOM_CODE_PATTERN = re.compile(r"^(\d+)(?:_(.+))?$")


def load_json_data(data_name: str) -> list[Any] | dict[str, Any]:
    """Load and parse UTF-8-SIG JSON from ``worlds/kirbyam/data/<data_name>``."""
    raw = pkgutil.get_data(__name__, "data/" + data_name)
    if raw is None:
        raise FileNotFoundError(f"Missing data file: worlds/kirbyam/data/{data_name}")
    return cast(list[Any] | dict[str, Any], orjson.loads(raw.decode("utf-8-sig")))


# Evidence-backed source scopes and fixtures shared by traversal and generation.
def _load_traversal_source_scopes() -> dict[str, Any]:
    catalog = load_json_data("traversal_source_scopes.json")
    if (not isinstance(catalog, dict) or type(catalog.get("schema")) is not int
            or catalog["schema"] != 1 or not isinstance(catalog.get("special_route_profiles"), dict)
            or any(not isinstance(catalog.get(key), list) for key in
                   ("single_source_scopes", "alternative_source_scopes", "directed_source_scopes"))):
        raise ValueError("Unsupported Kirby traversal source scopes schema")
    return catalog


SOURCE_SCOPE_CATALOG = _load_traversal_source_scopes()
SPECIAL_ROUTE_PROFILES = SOURCE_SCOPE_CATALOG["special_route_profiles"]


def load_carry_exempt_hub_rooms(raw: Any) -> frozenset[int]:
    """Validate and return native room IDs forming the safe hub network."""
    if (not isinstance(raw, list) or not raw
            or any(type(room) is not int or room < 0 for room in raw)
            or len(set(raw)) != len(raw)):
        raise ValueError("Invalid carry-exempt hub rooms")
    return frozenset(raw)


def _load_traversal_capability_catalog() -> dict[str, Any]:
    catalog = load_json_data("traversal_capabilities.json")
    if not isinstance(catalog, dict) or not isinstance(catalog.get("logic_tiers"), dict):
        raise ValueError("Unsupported traversal capability catalog")
    return catalog


TRAVERSAL_CAPABILITY_CATALOG = _load_traversal_capability_catalog()
HUB_CARRY_ROOMS: frozenset[int] = load_carry_exempt_hub_rooms(
    TRAVERSAL_CAPABILITY_CATALOG["logic_tiers"].get("hub_rooms")
)


def counts_as_carry_transition(source_room: int, target_room: int) -> bool:
    """Return True when crossing from *source_room* to *target_room* counts toward carry distance.

    Hub-to-hub transitions inside the safe hub network (Central Circle, Copy Ability Room,
    and the 15 area hubs) do not consume the Standard carry budget. Stepping into or out of
    the hub network from/to a gameplay room still counts as one transition.
    """
    return source_room != target_room and not (
        source_room in HUB_CARRY_ROOMS and target_room in HUB_CARRY_ROOMS
    )


def _list_data_files(subdir: str) -> list[str]:
    """
    Lists files under worlds/kirbyam/data/<subdir>/ in a way that works both:
      - from source checkout
      - from packaged .apworld (zip)

    Returns file names only (not full paths).
    """
    source_dir = Path(__file__).with_name("data") / subdir
    if source_dir.is_dir():
        return sorted(path.name for path in source_dir.iterdir() if path.is_file())

    try:
        # Python 3.11 requires a package anchor; this module is not a package.
        base = resources.files(__package__).joinpath("data", subdir)
        if not base.is_dir():
            return []
        return sorted(p.name for p in base.iterdir() if p.is_file())
    except Exception:
        # Be tolerant: missing dir, unsupported loader, etc.
        return []


def _maybe_load_json_data(data_name: str) -> list[Any] | dict[str, Any] | None:
    try:
        raw = pkgutil.get_data(__name__, "data/" + data_name)
    except FileNotFoundError:
        return None

    if raw is None:
        return None

    return cast(list[Any] | dict[str, Any], orjson.loads(raw.decode("utf-8-sig")))


def _validate_logic_requirement(requirement: Any, *, context: str) -> None:
    """Validate the JSON shape used for conditional exits and locations."""
    if requirement is None:
        return
    if isinstance(requirement, str):
        if requirement:
            return
        raise ValueError(f"{context} requirement tokens must not be empty")
    if not isinstance(requirement, dict) or len(requirement) != 1:
        raise TypeError(f"{context} requirement must be null, a token, an item, or one all/any object")

    operator, operands = next(iter(requirement.items()))
    if operator == "item":
        if not isinstance(operands, str) or not operands:
            raise TypeError(f"{context} item requirement must name a non-empty item label")
        return
    if operator not in {"all", "any"}:
        raise ValueError(f"{context} requirement operator must be 'item', 'all', or 'any', got {operator!r}")
    if not isinstance(operands, list) or not operands:
        raise TypeError(f"{context} requirement {operator!r} operands must be a non-empty list")
    for operand in operands:
        _validate_logic_requirement(operand, context=context)


def normalize_region_exits(region_name: str, region_def: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """Read unconditional exit lists or canonical destination-to-requirement maps."""
    if "exit_requirements" in region_def or "transitions" in region_def:
        raise ValueError(f"Region [{region_name}] must put directional requirements directly in exits")

    exits = region_def.get("exits", [])
    if not isinstance(exits, (list, dict)):
        raise TypeError(f"Region [{region_name}] exits must be a list or object")

    normalized_exits: list[str] = []
    normalized_requirements: dict[str, Any] = {}
    for destination in exits:
        if not isinstance(destination, str) or not destination:
            raise TypeError(f"Region [{region_name}] exit names must be non-empty strings")
        normalized_exits.append(destination)
        if isinstance(exits, dict):
            requirement = exits[destination]
            _validate_logic_requirement(requirement, context=f"Region [{region_name}] exit [{destination}]")
            if requirement is not None:
                normalized_requirements[destination] = requirement

    return normalized_exits, normalized_requirements


def _format_subroom_qualifier(raw: str) -> str:
    if raw in _SUBROOM_QUALIFIER_OVERRIDES:
        return _SUBROOM_QUALIFIER_OVERRIDES[raw]
    if match := _ENTRY_FROM_OR_PATTERN.match(raw):
        return f"Entry from Room {match.group(2)} or Room {match.group(4)}"
    if match := _ENTRY_FROM_PATTERN.match(raw):
        return f"Entry from Room {match.group(2)}"
    if match := _FROM_ROOM_PATTERN.match(raw):
        return f"From Room {match.group(2)}"
    return " ".join(part.capitalize() for part in raw.split("_") if part)


def _split_room_code_label(room_code: str, area_token: str | None = None) -> tuple[str, str | None]:
    """Split a canonical room code into (base_room_label, optional_compartment_qualifier)."""
    if room_code == "CENTRAL_CIRCLE":
        return "Central Circle", None
    if room_code.startswith("CENTRAL_CIRCLE_"):
        return "Central Circle", _format_subroom_qualifier(room_code[len("CENTRAL_CIRCLE_"):])
    if room_code == "ENTRY":
        return "Entry Room", None
    if room_code == "BOSS":
        return "Boss Room", None
    if room_code == "WARP":
        return "Warp Room", None
    for prefix, base in (("HUB", "Hub Room"), ("GOAL", "Goal Room"), ("CHEST", "Chest Room")):
        if room_code == prefix:
            return base, None
        if room_code.startswith(f"{prefix}_"):
            match = _SPECIAL_PREFIX_ROOM_PATTERN.match(room_code)
            if match and match.group(1) == prefix:
                index = int(match.group(2))
                qual = _format_subroom_qualifier(match.group(3)) if match.group(3) else None
                if prefix == "HUB" and area_token is not None:
                    direction = _DIRECTIONAL_HUB_LABELS.get((area_token, index))
                    if direction is not None:
                        return f"{base} - {direction}", qual
                return f"{base} {index}", qual
    if match := _NUMERIC_ROOM_CODE_PATTERN.match(room_code):
        qual = _format_subroom_qualifier(match.group(2)) if match.group(2) else None
        return f"Room {match.group(1)}", qual
    raise ValueError(f"Unrecognized KirbyAM room code {room_code!r}")


def format_region_label(region_key: str) -> str:
    """Convert any internal KirbyAM region/subregion key into a player-facing AP region label."""
    if region_key == "Menu":
        return "Menu"
    if region_key == "REGION_GAME_START":
        return "Tutorial"
    if main_match := _AREA_MAIN_REGION_KEY_PATTERN.match(region_key):
        area_token = main_match.group(1)
        if area_token in _AREA_NAME_BY_TOKEN:
            return _AREA_NAME_BY_TOKEN[area_token]
        raise ValueError(f"Unrecognized KirbyAM area token {area_token!r} in {region_key!r}")

    is_room_check = region_key.endswith("__ROOM_CHECK")
    base_key = region_key[:-len("__ROOM_CHECK")] if is_room_check else region_key
    logic_key: str | None = None
    if "__LOGIC__" in base_key:
        base_key, logic_key = base_key.split("__LOGIC__", 1)

    match = _ROOM_REGION_KEY_PATTERN.match(base_key)
    if not match:
        return region_key

    area_token = match.group(1)
    area_name = _AREA_NAME_BY_TOKEN.get(area_token)
    if area_name is None:
        raise ValueError(f"Unrecognized KirbyAM area token {area_token!r} in {region_key!r}")
    room_code = match.group(3)
    room_base, compartment_qual = _split_room_code_label(room_code, area_token)
    if is_room_check:
        return f"{area_name} - {room_base} (Room Visit)"
    qualifiers: list[str] = []
    if compartment_qual is not None:
        qualifiers.append(compartment_qual)
    if logic_key is not None:
        qualifiers.append(_format_subroom_qualifier(logic_key))
    if qualifiers:
        return f"{area_name} - {room_base} ({', '.join(qualifiers)})"
    return f"{area_name} - {room_base}"


def format_room_region_label(region_key: str) -> str:
    """Convert a room region key into its player-facing label for client and tracker output."""
    return format_region_label(region_key)


def format_entrance_label(source_key: str, destination_key: str) -> str:
    """Format a directed AP entrance label from internal region keys."""
    return f"{format_region_label(source_key)} -> {format_region_label(destination_key)}"


def format_entrance_key(edge: str) -> str:
    """Format a 'source -> destination' entrance key using player-facing region labels."""
    if " -> " not in edge:
        return format_region_label(edge)
    source, destination = edge.split(" -> ", 1)
    return format_entrance_label(source, destination)


def _room_visit_metadata(region: dict[str, Any]) -> dict[str, Any] | None:
    room_meta = region.get("room_sanity")
    if not isinstance(room_meta, dict):
        locations = region.get("locations")
        room_meta = locations.get("room_sanity") if isinstance(locations, dict) else None
    return room_meta if isinstance(room_meta, dict) else None


def _load_room_sanity_locations_from_room_subareas(
    room_subareas: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Build ROOM_SANITY location definitions from authored room metadata."""
    generated_locations: dict[str, dict[str, Any]] = {}
    for region_name, region_def in room_subareas.items():
        if not isinstance(region_name, str) or not isinstance(region_def, dict):
            continue

        room_meta = _room_visit_metadata(region_def)
        if room_meta is None or not room_meta.get("included", False):
            continue

        match = _ROOM_REGION_KEY_PATTERN.match(region_name)
        if not match:
            raise ValueError(
                "room_sanity metadata is only valid on ROOM regions; "
                f"got region [{region_name}]"
            )

        area_token = match.group(1)
        area_num = int(match.group(2))
        room_code = match.group(3)
        location_key = f"ROOM_SANITY_{area_num}_{room_code}"
        area_name = _AREA_NAME_BY_NUMBER.get(area_num) or _AREA_NAME_BY_TOKEN.get(area_token)
        if area_name is None:
            raise ValueError(f"Unknown area for room_sanity region [{region_name}]")
        room_base, _ = _split_room_code_label(room_code, area_token)
        room_label = f"{area_name} - {room_base}"

        bit_index_raw = room_meta.get("bit_index")
        location_id_raw = room_meta.get("location_id")
        if bit_index_raw in (None, "", "null") or location_id_raw in (None, "", "null"):
            raise ValueError(
                f"room_sanity metadata missing bit_index/location_id for region [{region_name}]"
            )

        core_landmark = room_meta.get("core_landmark", False)
        if not isinstance(core_landmark, bool):
            raise TypeError(
                f"room_sanity core_landmark must be a boolean for region [{region_name}]"
            )

        location_tags = ["RoomSanity"]
        if core_landmark:
            location_tags.append("CoreLandmark")

        generated_locations[location_key] = {
            "label": room_label,
            "parent_region": region_name,
            "tags": location_tags,
            "bit_index": _parse_int(bit_index_raw),
            "category": "ROOM_SANITY",
            "location_id": _parse_int(location_id_raw),
        }

    return generated_locations


def _parse_int(value: Any) -> int:
    """
    Accept ints or hex strings like "0x0203ABCD".
    """
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        v = value.strip()
        if v.lower().startswith("0x"):
            return int(v, 16)
        return int(v)
    raise TypeError(f"Expected int/str for integer field, got {type(value)}")


def _logical_subregion_region_name(parent_room_region: str, logical_key: str) -> str:
    return f"{parent_room_region}__LOGIC__{logical_key}"


def normalize_gba_rom_address(value: int) -> int:
    """
    Convert a GBA cartridge bus address to a ROM file/domain offset.

    BizHawk's ROM domain APIs expect zero-based offsets, while reverse-engineering notes
    and payload symbols are typically expressed as mapped bus addresses.

    The GBA exposes cartridge ROM in two mirrored windows:
    - 0x08000000..0x09FFFFFF (waitstate 0)
    - 0x0A000000..0x0BFFFFFF (waitstate 1)
    Both map to the same underlying ROM bytes and are normalized to zero-based offsets.
    """
    if 0x08000000 <= value < 0x0A000000:
        return value - 0x08000000
    if 0x0A000000 <= value < 0x0C000000:
        return value - 0x0A000000
    return value


class LocationCategory(IntEnum):
    """Location check families; integer values are ABI-coupled to ``reward_art_config``."""

    SHARD = 0
    GOAL = 1
    BOSS_DEFEAT = 2
    MAP_CHEST = 9
    VITALITY_CHEST = 10
    SOUND_PLAYER_CHEST = 11
    ROOM_SANITY = 12
    HUB_SWITCH = 13
    MINOR_CHEST = 14
    AREA_VISIT = 15
    LEVER = 16
    GOAL_GAME = 17
    GROUND_ITEM = 18
    MINIBOSS_DEFEAT = 19


class ItemData(NamedTuple):
    """Validated ``items.json`` item definition."""

    label: str
    item_id: int
    classification: ItemClassification
    tags: frozenset[str]
    transient_receipt: bool = False
    reward_art: str | None = None


class LocationData(NamedTuple):
    """Validated location record linking an AP ``location_id`` to category and optional ROM offset."""

    name: str
    label: str
    parent_region: str
    default_item: int | None
    # Optional: when the game exposes a bitfield for location checks, this is the bit index within it.
    # For example, shard locations can map cleanly to bits 0..7.
    bit_index: int | None
    location_id: int
    category: LocationCategory
    tags: frozenset[str]
    # Exact ROM file offset of a source object for event-driven checks.
    source_rom_offset: int | None = None
    big_switch_event: str | None = None


class EventData(NamedTuple):
    """Addressless region progression event, optionally tied to a Big Switch check."""

    name: str
    parent_region: str
    source_check: str | None = None


@dataclass
class RegionData:
    """Normalized region graph definition loaded from ``data/regions/*.json``."""

    name: str
    exits: list[str]
    exit_requirements: dict[str, Any]
    locations: list[str]
    location_requirements: dict[str, Any]
    events: list[EventData]
    traversal: dict[str, Any]

    def __init__(self, name: str) -> None:
        self.name = name
        self.exits = []
        self.exit_requirements = {}
        self.locations = []
        self.location_requirements = {}
        self.events = []
        self.traversal = {}


class AuthoredRoom(NamedTuple):
    """Physical room metadata used by the client and tracker before synthetic graph rewrites."""

    label: str
    exits: tuple[str, ...]
    parent_region: str
    room_sanity_location_id: int | None
    visit_bit_index: int | None

    def slot_data(self) -> dict[str, Any]:
        """Serialize physical room fields exposed to client/tracker ``slot_data``."""
        return {
            "label": self.label,
            "exits": list(self.exits),
            "parent_region": self.parent_region,
            "room_sanity_location_id": self.room_sanity_location_id,
        }


class KirbyAmData:
    """
    Central loaded data container.
    """
    ram_addresses: dict[str, int]
    transport_ram_addresses: dict[str, int]
    native_ram_addresses: dict[str, int]
    rom_addresses: dict[str, int]

    regions: dict[str, RegionData]
    authored_rooms: dict[str, AuthoredRoom]
    locations: dict[str, LocationData]
    items: dict[int, ItemData]
    item_key_to_id: dict[str, int]
    available_trap_item_labels: tuple[str, ...]

    def __init__(self) -> None:
        self.ram_addresses = {}
        self.transport_ram_addresses = {}
        self.native_ram_addresses = {}
        self.rom_addresses = {}
        self.regions = {}
        self.authored_rooms = {}
        self.locations = {}
        self.items = {}
        self.item_key_to_id = {}
        self.available_trap_item_labels = tuple()


def _classification_from_string(s: str) -> ItemClassification:
    s = s.upper().strip()
    if s == "PROGRESSION":
        return ItemClassification.progression
    if s == "USEFUL":
        return ItemClassification.useful
    if s == "FILLER":
        return ItemClassification.filler
    if s == "TRAP":
        return ItemClassification.trap
    raise ValueError(f"Unknown classification: {s}")


def _parse_item_catalog(
    raw: object,
) -> tuple[dict[int, ItemData], dict[str, int], tuple[str, ...]]:
    """Read stable AP item identities without allocating IDs or defaulting bad data."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("items.json must be a nonempty JSON object mapping item keys to attributes")

    items: dict[int, ItemData] = {}
    key_to_id: dict[str, int] = {}
    id_owners: dict[int, str] = {}
    label_owners: dict[str, str] = {}
    traps: list[str] = []
    for key, attrs in raw.items():
        if not isinstance(key, str) or not key or not isinstance(attrs, dict):
            raise ValueError(f"Invalid KirbyAM item record in items.json: {key!r}")
        label = attrs.get("label")
        if not isinstance(label, str) or not label or label != label.strip():
            raise ValueError(f"Invalid label for KirbyAM item {key!r} in items.json")
        if label in label_owners:
            raise ValueError(f"Duplicate KirbyAM item label {label!r}: {label_owners[label]!r} and {key!r}")
        class_name = attrs.get("classification")
        if not isinstance(class_name, str):
            raise ValueError(f"Missing or invalid classification for KirbyAM item {key!r}")
        classification = _classification_from_string(class_name)
        tags = attrs.get("tags")
        if not isinstance(tags, list) or any(
            not isinstance(tag, str) or not tag or tag != tag.strip() for tag in tags
        ):
            raise ValueError(f"Invalid tags for KirbyAM item {key!r} in items.json")
        if len(tags) != len(set(tags)):
            raise ValueError(f"Duplicate tags for KirbyAM item {key!r} in items.json")
        item_id = attrs.get("item_id")
        if type(item_id) is not int or item_id <= 0:
            raise ValueError(f"A positive explicit item_id is required for KirbyAM item {key!r}")
        if item_id in id_owners:
            raise ValueError(f"Duplicate KirbyAM item_id {item_id}: {id_owners[item_id]!r} and {key!r}")

        transient_receipt = attrs.get("transient_receipt", False)
        if type(transient_receipt) is not bool:
            raise ValueError(f"Invalid transient_receipt for KirbyAM item {key!r}; expected a boolean")
        reward_art = attrs.get("reward_art")
        if "reward_art" in attrs and (not isinstance(reward_art, str) or not reward_art):
            raise ValueError(f"Invalid reward_art for KirbyAM item {key!r}; expected a symbolic variant name")

        items[item_id] = ItemData(label=label, item_id=item_id, classification=classification, tags=frozenset(tags),
                                  transient_receipt=transient_receipt, reward_art=reward_art)
        key_to_id[key] = item_id
        id_owners[item_id] = key
        label_owners[label] = key
        if classification == ItemClassification.trap:
            traps.append(label)
    return items, key_to_id, tuple(traps)


def _parse_address_catalog(raw: object) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    if not isinstance(raw, dict) or set(raw) != {"ram", "rom"}:
        raise ValueError("addresses.json must declare ram and rom maps")
    ram, rom = raw["ram"], raw["rom"]
    if not isinstance(ram, dict) or set(ram) != {"transport", "native"}:
        raise ValueError("addresses.json ram must declare transport and native maps")

    def parse_map(values: object) -> dict[str, int]:
        if not isinstance(values, dict):
            raise ValueError("addresses.json address maps must be objects")
        return {name: _parse_int(value) for name, value in values.items()}

    transport, native = parse_map(ram["transport"]), parse_map(ram["native"])
    if transport.keys() & native.keys():
        raise ValueError("addresses.json repeats a key in transport and native RAM")
    normalized_rom = {name: normalize_gba_rom_address(value) for name, value in parse_map(rom).items()}
    return transport, native, normalized_rom


def _load_addresses_into(catalog: KirbyAmData) -> None:
    transport, native, rom = _parse_address_catalog(load_json_data("addresses.json"))
    catalog.transport_ram_addresses.update(transport)
    catalog.native_ram_addresses.update(native)
    catalog.ram_addresses.update(transport)
    catalog.ram_addresses.update(native)
    catalog.rom_addresses.update(rom)


def _parse_default_item_id(catalog: KirbyAmData, default_item_raw: Any) -> int | None:
    if not isinstance(default_item_raw, (int, str)):
        return None
    if isinstance(default_item_raw, str) and default_item_raw in catalog.item_key_to_id:
        return catalog.item_key_to_id[default_item_raw]
    try:
        return _parse_int(default_item_raw)
    except Exception:
        return None


def _parse_optional_bit_index(raw: Any) -> int | None:
    if raw in (None, "", "null"):
        return None
    try:
        return _parse_int(raw)
    except Exception:
        return None


def _parse_location_entry(
    catalog: KirbyAmData,
    loc_key: Any,
    attrs: Any,
    *,
    source: str,
) -> LocationData:
    context = f"KirbyAM location {loc_key!r} in {source}"
    if not isinstance(loc_key, str) or not loc_key or loc_key != loc_key.strip() or not isinstance(attrs, dict):
        raise ValueError(f"Invalid {context}: expected a nonempty key and a row object")

    location_id = attrs.get("location_id")
    if type(location_id) is not int or location_id <= 0:
        raise ValueError(f"{context} requires an explicit positive integer location_id, got {location_id!r}")
    category_name = attrs.get("category")
    if not isinstance(category_name, str) or category_name not in LocationCategory.__members__:
        raise ValueError(f"{context} requires a valid named category, got {category_name!r}")
    category = LocationCategory[category_name]
    parent_region = attrs.get("parent_region")
    if not isinstance(parent_region, str) or not parent_region or parent_region != parent_region.strip():
        raise ValueError(f"{context} requires an explicit parent_region, got {parent_region!r}")

    source_rom_offset_raw = attrs.get("source_rom_offset")
    source_rom_offset = (
        _parse_int(source_rom_offset_raw) if source_rom_offset_raw not in (None, "", "null") else None
    )
    return LocationData(
        name=loc_key,
        label=attrs.get("label", loc_key),
        parent_region=parent_region,
        default_item=_parse_default_item_id(catalog, attrs.get("default_item")),
        bit_index=_parse_optional_bit_index(attrs.get("bit_index")),
        location_id=location_id,
        category=category,
        tags=frozenset(attrs.get("tags", [])),
        source_rom_offset=source_rom_offset,
        big_switch_event=_parse_big_switch_event(loc_key, category, attrs),
    )


def _load_locations_into(catalog: KirbyAmData, authored_rooms: dict[str, Any]) -> dict[str, Any]:
    locations_json = load_json_data("locations.json")
    if not isinstance(locations_json, dict) or not locations_json:
        raise ValueError("locations.json must be a nonempty JSON object mapping location keys to attributes")

    merged_locations_json: dict[str, Any] = dict(locations_json)
    room_sanity_locations = _load_room_sanity_locations_from_room_subareas(authored_rooms)
    duplicate_room_sanity = set(merged_locations_json.keys()) & set(room_sanity_locations.keys())
    if duplicate_room_sanity:
        dup_list = sorted(duplicate_room_sanity)
        raise ValueError(
            "Room-sanity location keys are defined in multiple sources. "
            f"Keep them only in regions/rooms.json metadata: {dup_list}"
        )
    merged_locations_json.update(room_sanity_locations)
    for loc_key, attrs in merged_locations_json.items():
        source = "locations.json" if loc_key in locations_json else "regions/rooms.json"
        catalog.locations[loc_key] = _parse_location_entry(catalog, loc_key, attrs, source=source)

    ground_item_manifest = load_json_data("ground_item_manifest.json")
    ground_entries = ground_item_manifest.get("entries")
    if not isinstance(ground_entries, list) or not ground_entries:
        raise ValueError("ground_item_manifest.json must contain a nonempty 'entries' list")
    for entry in ground_entries:
        loc_key = entry["location_key"]
        if loc_key in catalog.locations:
            raise ValueError(f"Duplicate ground-item location key {loc_key!r}")
        catalog.locations[loc_key] = LocationData(
            name=loc_key,
            label=entry["label"],
            parent_region=entry["parent_region"],
            default_item=_parse_default_item_id(catalog, entry["vanilla_item_key"]),
            bit_index=int(entry["bit_index"]),
            location_id=int(entry["location_id"]),
            category=LocationCategory.GROUND_ITEM,
            tags=frozenset({"GroundItem"}),
            source_rom_offset=int(entry["us_rom_offset"], 16),
        )

    miniboss_manifest = load_json_data("miniboss_manifest.json")
    if not isinstance(miniboss_manifest, dict):
        raise ValueError("miniboss_manifest.json must contain a JSON object")
    miniboss_entries = miniboss_manifest.get("entries")
    if not isinstance(miniboss_entries, list) or not miniboss_entries:
        raise ValueError("miniboss_manifest.json must contain a nonempty 'entries' list")
    for entry in miniboss_entries:
        loc_key = entry["location_key"]
        if loc_key in catalog.locations:
            raise ValueError(f"Duplicate miniboss location key {loc_key!r}")
        tags = {"Miniboss"}
        if entry.get("is_goal_room"):
            tags.add("GoalRoom")
        catalog.locations[loc_key] = LocationData(
            name=loc_key,
            label=entry["label"],
            parent_region=entry["parent_region"],
            default_item=None,
            bit_index=int(entry["bit_index"]),
            location_id=int(entry["location_id"]),
            category=LocationCategory.MINIBOSS_DEFEAT,
            tags=frozenset(tags),
        )
    return locations_json


def _load_merged_region_defs(authored_rooms: dict[str, Any]) -> dict[str, Any]:
    merged_regions: dict[str, Any] = {}
    for file in _list_data_files("regions"):
        if not isinstance(file, str) or not file.lower().endswith(".json"):
            continue
        try:
            region_subset = authored_rooms if file == "rooms.json" else load_json_data("regions/" + file)
        except FileNotFoundError:
            continue
        if not isinstance(region_subset, dict):
            continue
        for region_name, region_def in region_subset.items():
            if region_name in merged_regions:
                raise ValueError(f"Region [{region_name}] was defined multiple times")
            merged_regions[region_name] = region_def
    return merged_regions


def _collect_logical_subregions(
    merged_regions: dict[str, Any],
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[tuple[str, str], str]]:
    logical_subregions_by_parent: dict[str, dict[str, dict[str, Any]]] = {}
    logical_region_names: dict[tuple[str, str], str] = {}
    for region_name, region_def in merged_regions.items():
        if not isinstance(region_name, str) or not isinstance(region_def, dict):
            continue
        logical_subregions_raw = region_def.get("logical_subregions")
        if logical_subregions_raw is None:
            continue
        if not isinstance(logical_subregions_raw, dict):
            raise TypeError(
                f"Region [{region_name}] logical_subregions must be an object mapping keys to definitions"
            )
        parent_subregions: dict[str, dict[str, Any]] = {}
        for logical_key, logical_def in logical_subregions_raw.items():
            if not isinstance(logical_key, str) or not logical_key:
                raise TypeError(f"Region [{region_name}] logical_subregions keys must be non-empty strings")
            if not isinstance(logical_def, dict):
                raise TypeError(f"Region [{region_name}] logical_subregion [{logical_key}] must be an object")
            parent_subregions[logical_key] = logical_def
            logical_region_names[(region_name, logical_key)] = _logical_subregion_region_name(region_name, logical_key)
        logical_subregions_by_parent[region_name] = parent_subregions
    return logical_subregions_by_parent, logical_region_names


def _apply_region_exits(
    region: RegionData,
    region_name: str,
    logical_exit_overrides: dict[str, Any],
    logical_region_names: dict[tuple[str, str], str],
    exits_raw: list[Any],
    exit_requirements: dict[str, Any],
) -> None:
    exit_destinations: set[str] = set()
    for exit_name in exits_raw:
        if not isinstance(exit_name, str):
            continue
        exit_destinations.add(exit_name)
        overridden_exit = exit_name
        override_target = logical_exit_overrides.get(exit_name)
        if override_target is not None:
            if not isinstance(override_target, str) or not override_target:
                raise TypeError(
                    "logical_exit_overrides values must be non-empty strings "
                    f"(region={region_name}, destination={exit_name})"
                )
            logical_region_name = logical_region_names.get((exit_name, override_target))
            if logical_region_name is None:
                raise ValueError(
                    "logical_exit_overrides references undefined logical subregion "
                    f"[{override_target}] on destination room [{exit_name}]"
                )
            overridden_exit = logical_region_name
        region.exits.append(overridden_exit)
        if (requirement := exit_requirements.get(exit_name)) is not None:
            region.exit_requirements[overridden_exit] = requirement

    for override_destination in logical_exit_overrides:
        if not isinstance(override_destination, str) or not override_destination:
            raise TypeError(f"Region [{region_name}] logical_exit_overrides keys must be non-empty strings")
        if override_destination not in exit_destinations:
            raise ValueError(
                "logical_exit_overrides references destination not present in exits "
                f"(region={region_name}, destination={override_destination})"
            )


def _claim_region_direct_locations(
    catalog: KirbyAmData,
    region: RegionData,
    region_name: str,
    locations_raw: Any,
    claimed_locations: set[str],
) -> None:
    if not isinstance(locations_raw, dict):
        return
    for loc_key, requirement in locations_raw.items():
        if loc_key == "room_sanity":
            continue
        if not isinstance(loc_key, str) or not loc_key:
            raise TypeError(f"Region [{region_name}] location keys must be non-empty strings")
        if loc_key not in catalog.locations:
            raise ValueError(f"Region [{region_name}] references unknown location key [{loc_key}]")
        _validate_logic_requirement(requirement, context=f"Region [{region_name}] location [{loc_key}]")
        region.locations.append(loc_key)
        claimed_locations.add(loc_key)
        if requirement is not None:
            region.location_requirements[loc_key] = requirement


def _build_authored_region(
    catalog: KirbyAmData,
    region_name: str,
    region_def: dict[str, Any],
    authored_rooms: dict[str, Any],
    logical_region_names: dict[tuple[str, str], str],
    claimed_locations: set[str],
) -> None:
    region = RegionData(region_name)
    traversal = region_def.get("traversal", {})
    if not isinstance(traversal, dict):
        raise TypeError(f"Region [{region_name}] traversal must be an object")
    region.traversal = traversal

    logical_exit_overrides = region_def.get("logical_exit_overrides", {})
    if not isinstance(logical_exit_overrides, dict):
        raise TypeError(
            "Region [%s] logical_exit_overrides must be an object mapping "
            "destination rooms to logical subregion keys"
            % region_name
        )
    exits_raw, exit_requirements = normalize_region_exits(region_name, region_def)
    if region_name in authored_rooms:
        room_meta = _room_visit_metadata(region_def)
        visit_bit_raw = room_meta.get("bit_index") if room_meta is not None else None
        catalog.authored_rooms[region_name] = AuthoredRoom(
            region_def.get("label") or format_room_region_label(region_name),
            tuple(exits_raw),
            region_name.split("/")[0] if "/" in region_name else "",
            room_meta.get("location_id") if room_meta is not None else None,
            _parse_int(visit_bit_raw) if visit_bit_raw is not None else None,
        )
    _apply_region_exits(
        region, region_name, logical_exit_overrides, logical_region_names, exits_raw, exit_requirements
    )
    _claim_region_direct_locations(catalog, region, region_name, region_def.get("locations"), claimed_locations)
    for ev in region_def.get("events", []):
        if isinstance(ev, str):
            region.events.append(EventData(ev, region_name))
    catalog.regions[region_name] = region


def _claim_locations_from_parent_regions(catalog: KirbyAmData, claimed_locations: set[str]) -> None:
    locations_by_parent_region: dict[str, list[str]] = {}
    for loc_key, loc in catalog.locations.items():
        if loc.category == LocationCategory.ROOM_SANITY or loc.parent_region not in catalog.regions:
            continue
        locations_by_parent_region.setdefault(loc.parent_region, []).append(loc_key)
    for region_name, loc_keys in sorted(locations_by_parent_region.items()):
        region = catalog.regions[region_name]
        for loc_key in sorted(
            loc_keys,
            key=lambda key: (
                catalog.locations[key].bit_index if catalog.locations[key].bit_index is not None else -1,
                key,
            ),
        ):
            if loc_key not in claimed_locations:
                region.locations.append(loc_key)
                claimed_locations.add(loc_key)


def _register_logical_subregions(
    catalog: KirbyAmData,
    logical_subregions_by_parent: dict[str, dict[str, dict[str, Any]]],
    logical_region_names: dict[tuple[str, str], str],
    claimed_locations: set[str],
) -> None:
    for parent_region_name, logical_subregions in logical_subregions_by_parent.items():
        for logical_key, logical_def in logical_subregions.items():
            logical_region_name = logical_region_names[(parent_region_name, logical_key)]
            logical_region = RegionData(logical_region_name)
            traversal = logical_def.get("traversal", {})
            if not isinstance(traversal, dict):
                raise TypeError(f"Region [{logical_region_name}] traversal must be an object")
            logical_region.traversal = traversal

            exits_raw, exit_requirements = normalize_region_exits(logical_region_name, logical_def)
            for exit_name in exits_raw:
                if isinstance(exit_name, str):
                    logical_region.exits.append(exit_name)
                    if exit_name in exit_requirements:
                        logical_region.exit_requirements[exit_name] = exit_requirements[exit_name]

            locations_raw = logical_def.get("locations", [])
            if not isinstance(locations_raw, list):
                raise TypeError(
                    f"Logical subregion [{logical_key}] on [{parent_region_name}] locations must be a list"
                )
            for loc_key in locations_raw:
                if not isinstance(loc_key, str):
                    continue
                if loc_key not in catalog.locations:
                    raise ValueError(
                        f"Logical subregion [{logical_region_name}] references unknown location key [{loc_key}]"
                    )
                logical_region.locations.append(loc_key)
                claimed_locations.add(loc_key)
            logical_region.locations.sort()

            events_raw = logical_def.get("events", [])
            if not isinstance(events_raw, list):
                raise TypeError(
                    f"Logical subregion [{logical_key}] on [{parent_region_name}] events must be a list"
                )
            for ev in events_raw:
                if isinstance(ev, str):
                    logical_region.events.append(EventData(ev, logical_region_name))
            catalog.regions[logical_region_name] = logical_region


def _attach_room_sanity_regions(
    catalog: KirbyAmData,
    merged_regions: dict[str, Any],
    logical_subregions_by_parent: dict[str, dict[str, dict[str, Any]]],
    logical_region_names: dict[tuple[str, str], str],
    claimed_locations: set[str],
) -> None:
    room_sanity_by_region: dict[str, list[str]] = {}
    for loc_key, loc in catalog.locations.items():
        if loc.category != LocationCategory.ROOM_SANITY or loc_key in claimed_locations:
            continue
        if loc.parent_region not in catalog.regions:
            raise ValueError(
                f"Room-sanity location [{loc_key}] references missing parent region [{loc.parent_region}]"
            )
        room_sanity_by_region.setdefault(loc.parent_region, []).append(loc_key)

    visit_aliases = _load_room_visit_aliases(room_sanity_by_region.keys(), merged_regions)
    for region_name, loc_keys in sorted(room_sanity_by_region.items()):
        region = catalog.regions[region_name]
        extra = visit_aliases.get(region_name, [])
        if region_name in logical_subregions_by_parent or extra:
            # Put the singleton visit check in a sink so compartment exits never leak traversal.
            check_region_name = f"{region_name}__ROOM_CHECK"
            if check_region_name in catalog.regions:
                raise ValueError(f"Duplicate room-check region [{check_region_name}]")
            region = RegionData(check_region_name)
            catalog.regions[check_region_name] = region
            sources = [region_name, *(
                logical_region_names[(region_name, key)]
                for key in logical_subregions_by_parent.get(region_name, {})
            ), *extra]
            for source in sources:
                if check_region_name not in catalog.regions[source].exits:
                    catalog.regions[source].exits.append(check_region_name)
        for loc_key in sorted(
            loc_keys,
            key=lambda key: (
                catalog.locations[key].bit_index if catalog.locations[key].bit_index is not None else -1,
                key,
            ),
        ):
            region.locations.append(loc_key)
            claimed_locations.add(loc_key)


def _init() -> None:
    _load_addresses_into(data)
    data.items, data.item_key_to_id, data.available_trap_item_labels = _parse_item_catalog(load_json_data("items.json"))
    rooms_payload = _maybe_load_json_data("regions/rooms.json")
    authored_rooms = rooms_payload if isinstance(rooms_payload, dict) else {}
    locations_json = _load_locations_into(data, authored_rooms)

    merged_regions = _load_merged_region_defs(authored_rooms)
    logical_subregions_by_parent, logical_region_names = _collect_logical_subregions(merged_regions)
    claimed_locations: set[str] = set()
    for region_name, region_def in merged_regions.items():
        if isinstance(region_def, dict):
            _build_authored_region(
                data, region_name, region_def, authored_rooms, logical_region_names, claimed_locations
            )

    # Pass 1: attach locations whose parent_region is a top-level authored region.
    _claim_locations_from_parent_regions(data, claimed_locations)
    for region in data.regions.values():
        region.locations.sort()
    _register_logical_subregions(data, logical_subregions_by_parent, logical_region_names, claimed_locations)
    for loc_key in locations_json:
        parent = data.locations[loc_key].parent_region
        if parent not in data.regions:
            raise ValueError(
                f"KirbyAM location {loc_key!r} in locations.json references unknown parent_region {parent!r}"
            )
    # Pass 2: attach locations whose parent_region is a __LOGIC__ subregion created above.
    _claim_locations_from_parent_regions(data, claimed_locations)
    ground_item_manifest = load_json_data("ground_item_manifest.json")
    for entry in ground_item_manifest["entries"]:
        loc_key = entry["location_key"]
        parent = data.locations[loc_key].parent_region
        if parent not in data.regions:
            raise ValueError(
                f"KirbyAM ground item {loc_key!r} references unknown parent_region {parent!r}"
            )
        requirement = entry.get("logic_requirement")
        if requirement is not None:
            _validate_logic_requirement(requirement, context=f"ground_item_manifest.json [{loc_key}]")
            data.regions[parent].location_requirements[loc_key] = requirement
        obstacle_rule = entry.get("obstacle_rule")
        if obstacle_rule is not None:
            if not isinstance(obstacle_rule, dict):
                raise ValueError(f"Invalid ground-item obstacle_rule for {loc_key!r}: expected dict")
            kind = obstacle_rule.get("kind")
            if kind == "shared_traversal_target":
                target_id = obstacle_rule.get("target_id")
                if not isinstance(target_id, str) or not target_id:
                    raise ValueError(f"Invalid shared_traversal_target in ground_item_manifest.json [{loc_key}]")
            elif kind == "conservative_obstacle":
                if obstacle_rule.get("obstacle") not in {
                    "peg",
                    "peg_after_metal",
                    "metal_wall",
                    "metal_floor",
                    "metal_after_peg",
                    "metal_underwater",
                    "rope",
                }:
                    raise ValueError(
                        f"Unknown conservative obstacle {obstacle_rule.get('obstacle')!r} "
                        f"in ground_item_manifest.json [{loc_key}]"
                    )
            elif kind == "heave_ho_phone_or_advanced_hammer":
                pass
            elif kind == "rope_with_upstream_entry":
                rope_entry_region = obstacle_rule.get("rope_entry_region")
                if not isinstance(rope_entry_region, str) or rope_entry_region not in data.regions:
                    raise ValueError(
                        f"Invalid rope_entry_region {rope_entry_region!r} in ground_item_manifest.json [{loc_key}]"
                    )
            else:
                raise ValueError(
                    f"Unknown obstacle_rule kind {kind!r} in ground_item_manifest.json [{loc_key}]"
                )
    _attach_room_sanity_regions(
        data, merged_regions, logical_subregions_by_parent, logical_region_names, claimed_locations
    )
    _validate_region_exits(data.regions)
    _bind_check_events(data)
    validate_check_placement(data)


def _validate_region_exits(regions: dict[str, RegionData]) -> None:
    """Validate destination keys after logical redirects and synthetic regions are resolved."""
    for source, region in regions.items():
        seen: set[str] = set()
        for destination in region.exits:
            if destination not in regions:
                raise ValueError(f"Region [{source}] exit references unknown region [{destination}]")
            if destination in seen:
                raise ValueError(f"Region [{source}] has duplicate exit to [{destination}]")
            seen.add(destination)


def _load_room_visit_aliases(visit_owners: Iterable[str], authored_regions: dict[str, Any]) -> dict[str, list[str]]:
    """RoomSanity owners list top-level compartments sharing their native bit."""
    mapping = {}
    for owner, definition in authored_regions.items():
        if not isinstance(definition, dict):
            continue
        room_meta = _room_visit_metadata(definition)
        if room_meta is not None and "additional_visit_compartments" in room_meta:
            mapping[owner] = room_meta["additional_visit_compartments"]
    canonical = set(visit_owners)
    authored = set(authored_regions)
    seen = set(canonical)
    for owner, aliases in mapping.items():
        if owner not in canonical or not isinstance(aliases, list) or not aliases:
            raise ValueError(f"Invalid Kirby room visit owner: {owner}")
        for alias in aliases:
            if (not isinstance(alias, str) or alias in seen or alias not in authored
                    or not alias.startswith(owner.split("/")[0] + "/ROOM_")):
                raise ValueError(f"Invalid or duplicate Kirby visit compartment: {owner} → {alias}")
            seen.add(alias)
    return mapping


def _parse_big_switch_event(loc_key: str, category: LocationCategory, attrs: dict[str, Any]) -> str | None:
    """Every physical Big Switch declares one addressless event; other checks declare none."""
    if category != LocationCategory.HUB_SWITCH:
        if "big_switch_event" in attrs:
            raise ValueError(f"Only Big Switch checks may declare big_switch_event: {loc_key}")
        return None
    label = attrs.get("big_switch_event")
    prefix = "Activate Big Switch - "
    if not isinstance(label, str) or not label.startswith(prefix) or not label[len(prefix):].strip():
        raise ValueError(f"Invalid Big Switch event for {loc_key}: {label!r}")
    return label


def _bind_check_events(catalog: KirbyAmData) -> None:
    """Bind addressless switch facts to their physical check rather than an area visit."""
    for key, loc in catalog.locations.items():
        if loc.big_switch_event is not None:
            region = catalog.regions[loc.parent_region]
            region.events.append(EventData(loc.big_switch_event, region.name, key))


def validate_check_placement(catalog: KirbyAmData) -> None:
    """Fail closed on duplicate ownership instead of picking a region by iteration order."""
    owners: dict[str, str] = {}
    ids: set[int] = set()
    names: set[str] = set()
    for key, loc in catalog.locations.items():
        if loc.location_id in ids or loc.label in names:
            raise ValueError(f"Duplicate Kirby location ID or label: {key}")
        ids.add(loc.location_id)
        names.add(loc.label)
    for region in catalog.regions.values():
        for key in region.locations:
            if key in owners:
                raise ValueError(f"Kirby location {key} has multiple owners: {owners[key]}, {region.name}")
            loc = catalog.locations[key]
            parent = loc.parent_region
            if (region.name != parent and not (
                    loc.category == LocationCategory.ROOM_SANITY and region.name == f"{parent}__ROOM_CHECK")):
                raise ValueError(f"Kirby location {key} owner {region.name} differs from {parent}")
            owners[key] = region.name
        for event in region.events:
            if event.parent_region != region.name or event.name in names:
                raise ValueError(f"Duplicate or misplaced Kirby event: {event.name} in {region.name}")
            if event.source_check is not None and event.source_check not in region.locations:
                raise ValueError(f"Kirby event {event.name} is not in the region of {event.source_check}")
            names.add(event.name)
    if missing := catalog.locations.keys() - owners.keys():
        raise ValueError(f"Kirby locations without an owner: {sorted(missing)}")
    formatted_region_owners: dict[str, str] = {}
    for region_name in catalog.regions:
        formatted = format_region_label(region_name)
        if formatted in formatted_region_owners:
            raise ValueError(
                f"Duplicate formatted Kirby region label {formatted!r}: "
                f"{formatted_region_owners[formatted]!r} and {region_name!r}"
            )
        formatted_region_owners[formatted] = region_name


# Eager import-time initialization ensures every consumer shares one validated immutable catalog.
data = KirbyAmData()
_init()
