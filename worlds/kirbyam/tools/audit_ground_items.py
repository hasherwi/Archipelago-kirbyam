#!/usr/bin/env python3
"""Generate, validate, and audit the static ground-item manifest (Issue #382).

Excludes dynamic spawns (Shadow Kirby drops, enemy drops, Mini/Prank drops)
and non-AP rooms (804, 911, 913, 915, 951). Standalone stdlib script with no
runtime dependency on Archipelago's ``worlds`` loader.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
import sys
from typing import Any


KIRBYAM_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = KIRBYAM_DIR / "data"
MANIFEST_PATH = DATA_DIR / "ground_item_manifest.json"
INVENTORY_PATH = DATA_DIR / "ability_source_inventory.json"
LOCATIONS_PATH = DATA_DIR / "locations.json"
ROOMS_PATH = DATA_DIR / "regions" / "rooms.json"
WIKIRBY_MAP_PATH = KIRBYAM_DIR / "dev-docs" / "native-room-wikirby-map.json"

GROUND_ITEM_LOCATION_ID_BASE = 3962000
EXPECTED_GROUND_ITEM_COUNT = 371
EXCLUDED_ROOMS = frozenset({804, 911, 913, 915, 951})
SHADOW_KIRBY_ROOMS = frozenset({102, 142, 214, 315, 416, 733, 912})

GROUND_ITEM_TYPES: dict[int, tuple[str, str, str]] = {
    0x5E: ("SMALL_FOOD", "Small Food", "SMALL_FOOD"),
    0x5F: ("ENERGY_DRINK", "Energy Drink", "ENERGY_DRINK"),
    0x60: ("HUNK_OF_MEAT", "Hunk of Meat", "HUNK_OF_MEAT"),
    0x61: ("MAX_TOMATO", "Max Tomato", "MAX_TOMATO"),
    0x62: ("BATTERY", "Cell Phone Battery", "BATTERY"),
    0x63: ("1_UP", "1-Up", "1_UP"),
    0x64: ("INVINCIBILITY_CANDY", "Invincibility Candy", "INVINCIBILITY_CANDY"),
}

_ROOM_PARENT_OVERRIDES: dict[int, str] = {
    133: "REGION_OLIVE_OCEAN/ROOM_6_05__LOGIC__ENTRY_FROM_6_04_OR_6_06",
}

_LOCATION_PARENT_OVERRIDES: dict[str, str] = {
    "GROUND_ITEM_RAINBOW_ROUTE_1_24_ENERGY_DRINK": "REGION_RAINBOW_ROUTE/ROOM_1_24_UPPER",
    "GROUND_ITEM_RAINBOW_ROUTE_1_24_BATTERY": "REGION_RAINBOW_ROUTE/ROOM_1_24_UPPER",
    "GROUND_ITEM_RAINBOW_ROUTE_1_41_MAX_TOMATO": "REGION_RAINBOW_ROUTE/ROOM_1_41_UPPER",
    "GROUND_ITEM_RAINBOW_ROUTE_1_42_ENERGY_DRINK_2": "REGION_RAINBOW_ROUTE/ROOM_1_42_CUT",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_GOAL_2_1_UP_1": "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2_UPPER_LEFT",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_GOAL_2_1_UP_2": "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2_UPPER_LEFT",
    "GROUND_ITEM_RAINBOW_ROUTE_1_18_BATTERY": "REGION_RAINBOW_ROUTE/ROOM_1_18_UPPER",
    "GROUND_ITEM_PEPPERMINT_PALACE_7_10_1_UP": "REGION_PEPPERMINT_PALACE/ROOM_7_10__LOGIC__CENTER_WARP",
    "GROUND_ITEM_PEPPERMINT_PALACE_7_10_SMALL_FOOD": "REGION_PEPPERMINT_PALACE/ROOM_7_10__LOGIC__CENTER_WARP",
    "GROUND_ITEM_MUSTARD_MOUNTAIN_4_05_SMALL_FOOD": "REGION_MUSTARD_MOUNTAIN/ROOM_4_05__LOGIC__RIGHT_ENTRY",
    "GROUND_ITEM_CANDY_CONSTELLATION_9_13_MAX_TOMATO_1": "REGION_CANDY_CONSTELLATION/ROOM_9_13__LOGIC__UPPER_WARP",
    "GROUND_ITEM_CANDY_CONSTELLATION_9_13_SMALL_FOOD_2": "REGION_CANDY_CONSTELLATION/ROOM_9_13__LOGIC__UPPER_WARP",
    "GROUND_ITEM_RAINBOW_ROUTE_1_16_SMALL_FOOD": "REGION_RAINBOW_ROUTE/ROOM_1_16_MID",
    "GROUND_ITEM_RAINBOW_ROUTE_1_16_MAX_TOMATO": "REGION_RAINBOW_ROUTE/ROOM_1_16_MID",
    "GROUND_ITEM_CABBAGE_CAVERN_3_13_SMALL_FOOD": "REGION_CABBAGE_CAVERN/ROOM_3_13_LOWER",
    "GROUND_ITEM_CABBAGE_CAVERN_3_13_BATTERY": "REGION_CABBAGE_CAVERN/ROOM_3_13_LOWER",
    "GROUND_ITEM_CABBAGE_CAVERN_3_12_1_UP": "REGION_CABBAGE_CAVERN/ROOM_3_12_UPPER",
    "GROUND_ITEM_RAINBOW_ROUTE_1_27_ENERGY_DRINK_1": "REGION_RAINBOW_ROUTE/ROOM_1_27_UPPER_LEFT",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_04_BATTERY": "REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_04_SMALL_FOOD": "REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_01_BATTERY_2": "REGION_MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_RIGHT",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_01_BATTERY_3": "REGION_MOONLIGHT_MANSION/ROOM_2_01__LOGIC__RIGHT_TOP",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_07_UPPER_LEFT_1_UP_1": "REGION_MOONLIGHT_MANSION/ROOM_2_07_LOWER",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_07_UPPER_LEFT_1_UP_2": "REGION_MOONLIGHT_MANSION/ROOM_2_07_LOWER",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_07_UPPER_LEFT_MAX_TOMATO": "REGION_MOONLIGHT_MANSION/ROOM_2_07_UPPER_RIGHT",
    "GROUND_ITEM_MOONLIGHT_MANSION_2_02_MAX_TOMATO": "REGION_MOONLIGHT_MANSION/ROOM_2_02_RIGHT",
}

_AUDITED_SPLIT_ROOMS: frozenset[int] = frozenset({
    108, 117, 127, 133, 139, 141, 143, 148, 173, 209, 210,
    227, 229, 317, 321, 419, 504, 509, 512, 513, 515, 528,
    529, 532, 570, 704, 707, 708, 709, 740, 741, 742, 814,
})

_LOCATION_OBSTACLE_RULES: dict[str, dict[str, str]] = {
    # Shared source-backed traversal targets (reuse existing rooms.json witnesses)
    "GROUND_ITEM_RAINBOW_ROUTE_1_42_MAX_TOMATO": {
        "kind": "shared_traversal_target",
        "target_id": "rope_143_23_14",
        "evidence": (
            "docs/traversal-logic.md#rope_143_23_14 "
            "(left rope platform 0x088B7BC4 at (11,14) on same ROOM_1_42 floor)"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_06_HUNK_OF_MEAT": {
        "kind": "shared_traversal_target",
        "target_id": "rope_227_20_12",
        "evidence": (
            "docs/traversal-logic.md#rope_227_20_12 + WiKirby "
            "(left item shaft reached via bomb (15,18) after cutting rope (20,12))"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_06_ENERGY_DRINK_1": {
        "kind": "shared_traversal_target",
        "target_id": "rope_227_20_12",
        "evidence": (
            "docs/traversal-logic.md#rope_227_20_12 + WiKirby "
            "(left item shaft reached via bomb (15,18) after cutting rope (20,12))"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_06_SMALL_FOOD": {
        "kind": "shared_traversal_target",
        "target_id": "rope_227_20_12",
        "evidence": (
            "docs/traversal-logic.md#rope_227_20_12 + WiKirby "
            "(left item shaft reached via bomb (15,18) after cutting rope (20,12))"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_06_BATTERY": {
        "kind": "shared_traversal_target",
        "target_id": "rope_227_20_12",
        "evidence": (
            "docs/traversal-logic.md#rope_227_20_12 + WiKirby "
            "(left item shaft reached via bomb (15,18) after cutting rope (20,12))"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_06_ENERGY_DRINK_2": {
        "kind": "shared_traversal_target",
        "target_id": "rope_227_20_12",
        "evidence": (
            "docs/traversal-logic.md#rope_227_20_12 + WiKirby "
            "(left item shaft reached via bomb (15,18) after cutting rope (20,12))"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_09_ENERGY_DRINK_1": {
        "kind": "shared_traversal_target",
        "target_id": "rope_228_11_21",
        "evidence": (
            "docs/traversal-logic.md#rope_228_11_21 "
            "(lower-left chamber below rope (11,21) above chest (15,28))"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_09_ENERGY_DRINK_2": {
        "kind": "shared_traversal_target",
        "target_id": "metal_228_chest",
        "evidence": "docs/traversal-logic.md#metal_228_chest (right-hand metal chamber past F5 (27,23..24))",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_16_ENERGY_DRINK": {
        "kind": "shared_traversal_target",
        "target_id": "rope_553_26_7",
        "evidence": (
            "docs/traversal-logic.md#rope_553_26_7 "
            "(rope platform 0x088CC3C8 at (19,12) approached from same ROOM_6_16 entry)"
        ),
    },
    # Phone cooperation or Advanced Hammer Large Heave-Ho 0x7E gates
    "GROUND_ITEM_MUSTARD_MOUNTAIN_4_11_1_UP_1": {
        "kind": "heave_ho_phone_or_advanced_hammer",
        "evidence": (
            "dev-docs/mustard-4-11-heave-ho-acceptance.md "
            "(Large Heave-Ho 0x7E at (54,2) over lava 0x76; Phone + Goal Game refill or Advanced solo Hammer)"
        ),
    },
    "GROUND_ITEM_MUSTARD_MOUNTAIN_4_11_1_UP_2": {
        "kind": "heave_ho_phone_or_advanced_hammer",
        "evidence": (
            "dev-docs/mustard-4-11-heave-ho-acceptance.md "
            "(Large Heave-Ho 0x7E at (54,2) over lava 0x76; Phone + Goal Game refill or Advanced solo Hammer)"
        ),
    },
    # Conservative Copy-Ability-Room-backed obstacle gates (pegs)
    "GROUND_ITEM_PEPPERMINT_PALACE_7_23_ENERGY_DRINK": {
        "kind": "conservative_obstacle",
        "obstacle": "peg",
        "evidence": "peg_218_9_33 (docs/traversal-logic.md#peg_218_9_33)",
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_23_HUNK_OF_MEAT_2": {
        "kind": "conservative_obstacle",
        "obstacle": "peg",
        "evidence": "peg_218_9_33 (docs/traversal-logic.md#peg_218_9_33)",
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_23_BATTERY": {
        "kind": "conservative_obstacle",
        "obstacle": "peg",
        "evidence": "peg_218_9_33 (docs/traversal-logic.md#peg_218_9_33)",
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_23_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "peg",
        "evidence": "peg_218_9_33 (docs/traversal-logic.md#peg_218_9_33)",
    },
    "GROUND_ITEM_CABBAGE_CAVERN_3_10_BATTERY": {
        "kind": "conservative_obstacle",
        "obstacle": "peg",
        "evidence": "peg_509_32_2 (docs/traversal-logic.md#peg_509_32_2)",
    },
    "GROUND_ITEM_CABBAGE_CAVERN_3_10_HUNK_OF_MEAT": {
        "kind": "conservative_obstacle",
        "obstacle": "peg",
        "evidence": "peg_509_32_2 (docs/traversal-logic.md#peg_509_32_2)",
    },
    "GROUND_ITEM_MOONLIGHT_MANSION_2_14_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "peg_after_metal",
        "evidence": "peg_741_27_13 behind mandatory upstream metal_707_to_712 (excludes Stone)",
    },
    # Conservative Copy-Ability-Room-backed obstacle gates (ropes)
    "GROUND_ITEM_MOONLIGHT_MANSION_2_19_1_UP": {
        "kind": "rope_with_upstream_entry",
        "rope_entry_region": "REGION_RAINBOW_ROUTE/ROOM_1_42_CUT",
        "evidence": (
            "rope 0x088BBDAC at (14,9); requires Smash if entering only via "
            "metal_141_right_forward without ROOM_1_42_CUT"
        ),
    },
    "GROUND_ITEM_PEPPERMINT_PALACE_7_01_MAX_TOMATO": {
        "kind": "conservative_obstacle",
        "obstacle": "rope",
        "evidence": "rope 0x088BF90C at (18,16) (docs/traversal-logic.md#complete-platform-census)",
    },
    # Conservative Copy-Ability-Room-backed obstacle gates (dry metal wall barriers)
    "GROUND_ITEM_MUSTARD_MOUNTAIN_4_09_1_UP_2": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 308:38,8",
    },
    "GROUND_ITEM_MUSTARD_MOUNTAIN_4_17_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 317:4,5",
    },
    "GROUND_ITEM_CANDY_CONSTELLATION_9_09_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_after_peg",
        "evidence": "horizontal wall 405:49,6 behind mandatory upstream peg_411_4_3 (excludes Burning and Stone)",
    },
    "GROUND_ITEM_CANDY_CONSTELLATION_9_11_SMALL_FOOD": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json clusters 414:46,5 & 414:49,5",
    },
    "GROUND_ITEM_CANDY_CONSTELLATION_9_13_MAX_TOMATO_2": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json clusters 419:45,13 & 419:59,13",
    },
    "GROUND_ITEM_CANDY_CONSTELLATION_9_18_MAX_TOMATO": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json clusters 421:43,6 & 421:47,6",
    },
    "GROUND_ITEM_CABBAGE_CAVERN_3_04_ENERGY_DRINK": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json clusters 512:6,5 & 512:13,5",
    },
    "GROUND_ITEM_CABBAGE_CAVERN_3_04_BATTERY": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json clusters 512:6,5 & 512:13,5",
    },
    "GROUND_ITEM_RADISH_RUINS_8_08_MAX_TOMATO": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 606:11,26",
    },
    "GROUND_ITEM_RADISH_RUINS_8_18_HUNK_OF_MEAT": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 609:38,7",
    },
    "GROUND_ITEM_CARROT_CASTLE_5_10_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_floor",
        "evidence": "dev-docs/ordinary-metal-coverage.json floor pocket 736:32,18 above (33,19)",
    },
    "GROUND_ITEM_MOONLIGHT_MANSION_2_14_MAX_TOMATO": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": (
            "dev-docs/ordinary-metal-coverage.json cluster 741:14,22 (upstream metal_707_to_712 excludes Stone)"
        ),
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_20_HUNK_OF_MEAT": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 802:13,38",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_20_BATTERY_1": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 802:13,38",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_20_SMALL_FOOD_2": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json cluster 802:13,38",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_12_ENERGY_DRINK": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_wall",
        "evidence": "dev-docs/ordinary-metal-coverage.json clusters 814:11,24, 814:13,24, 814:19,23",
    },
    # Conservative Copy-Ability-Room-backed obstacle gates (underwater metal barriers)
    "GROUND_ITEM_OLIVE_OCEAN_6_22_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_underwater",
        "evidence": (
            "dev-docs/ordinary-metal-coverage.json clusters 821:60,5 & 821:64,5 "
            "below Glunk (63,2) (dev-docs/wikirby-room-crosscheck-followup.md)"
        ),
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_21_1_UP": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_underwater",
        "evidence": "dev-docs/ordinary-metal-coverage.json Room 819 underwater F5 clusters",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_21_BATTERY_1": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_underwater",
        "evidence": "dev-docs/ordinary-metal-coverage.json Room 819 underwater F5 clusters",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_21_SMALL_FOOD_1": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_underwater",
        "evidence": "dev-docs/ordinary-metal-coverage.json Room 819 underwater F5 clusters",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_21_SMALL_FOOD_2": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_underwater",
        "evidence": "dev-docs/ordinary-metal-coverage.json Room 819 underwater F5 clusters",
    },
    "GROUND_ITEM_OLIVE_OCEAN_6_21_MAX_TOMATO": {
        "kind": "conservative_obstacle",
        "obstacle": "metal_underwater",
        "evidence": "dev-docs/ordinary-metal-coverage.json Room 819 underwater F5 clusters",
    },
}

_REGION_NAMES: dict[str, str] = {
    "REGION_RAINBOW_ROUTE": "Rainbow Route",
    "REGION_MOONLIGHT_MANSION": "Moonlight Mansion",
    "REGION_CABBAGE_CAVERN": "Cabbage Cavern",
    "REGION_MUSTARD_MOUNTAIN": "Mustard Mountain",
    "REGION_CARROT_CASTLE": "Carrot Castle",
    "REGION_OLIVE_OCEAN": "Olive Ocean",
    "REGION_PEPPERMINT_PALACE": "Peppermint Palace",
    "REGION_RADISH_RUINS": "Radish Ruins",
    "REGION_CANDY_CONSTELLATION": "Candy Constellation",
    "REGION_DIMENSION_MIRROR": "Dimension Mirror",
    "REGION_GAME_START": "Game Start",
    "REGION_COPY_ABILITY_ROOM": "Copy Ability Room",
}


def format_room_region_label(region_key: str) -> str:
    """Pure-stdlib mirror of ``data.format_room_region_label``."""
    base = region_key.split("__", 1)[0]
    if "/" not in base:
        return _REGION_NAMES.get(base, base)
    area_key, sub_key = base.split("/", 1)
    area_name = _REGION_NAMES.get(area_key, area_key)
    if sub_key == "MAIN":
        return area_name
    if sub_key == "ROOM_1_CENTRAL_CIRCLE":
        return f"{area_name} - Central Circle"
    tokens = sub_key.split("_")
    if len(tokens) >= 3 and tokens[0] == "ROOM":
        rest = tokens[2:]
        if rest and rest[0] == "CHEST":
            suffix = " ".join(rest[1:])
            room_name = f"Chest Room {suffix}" if suffix else "Chest Room"
            return f"{area_name} - {room_name}"
        if rest and rest[0] == "WARP":
            return f"{area_name} - Warp Room"
        if rest and rest[0] == "GOAL":
            if len(rest) > 1 and rest[1].isdigit():
                room_name = f"Goal Room {rest[1]}"
                extra = rest[2:]
            else:
                room_name = "Goal Room"
                extra = rest[1:]
            if extra:
                room_name += f" ({' '.join(t.title() for t in extra)})"
            return f"{area_name} - {room_name}"
        if rest and rest[0] == "HUB":
            return f"{area_name} - Hub"
        if rest:
            room_num = rest[0]
            extra = rest[1:]
            room_name = f"Room {room_num}"
            if extra:
                room_name += f" ({' '.join(t.title() for t in extra)})"
            return f"{area_name} - {room_name}"
    return f"{area_name} - {sub_key.replace('_', ' ').title()}"


def _room_slug(base_region_key: str) -> str:
    """Convert a base region key into an area_room slug for ground-item keys."""
    area_key, room_key = base_region_key.split("/", 1)
    area_slug = area_key.removeprefix("REGION_")
    room_slug = room_key.removeprefix("ROOM_")
    return f"{area_slug}_{room_slug}"


def _load_wikirby_candidates() -> dict[int, list[str]]:
    """Map native room IDs to candidate non-room-check AP subroom keys."""
    wikimap = json.loads(WIKIRBY_MAP_PATH.read_text(encoding="utf-8"))
    by_nr: dict[int, list[str]] = {}
    for row in wikimap["rooms"]:
        nr = int(row["native_id"])
        keys = [k for k in row["ap_keys"] if not k.endswith("__ROOM_CHECK")]
        if keys:
            by_nr[nr] = keys
    return by_nr


def _derive_candidate_regions(
    rooms_json: dict[str, Any],
    base_key: str,
    *,
    native_room: int | None = None,
    wikirby_candidates: dict[int, list[str]] | None = None,
) -> list[str]:
    """Return all candidate AP compartment region keys belonging to *base_key*."""
    if native_room is not None and wikirby_candidates is not None and native_room in wikirby_candidates:
        return list(wikirby_candidates[native_room])
    candidates: list[str] = []
    if base_key in rooms_json:
        candidates.append(base_key)
    prefix = f"{base_key}_"
    logic_targets: set[str] = set()
    for reg_key, reg_data in rooms_json.items():
        if reg_key == base_key or reg_key.startswith(prefix):
            if reg_key not in candidates:
                candidates.append(reg_key)
        exits = reg_data.get("exits") if isinstance(reg_data, dict) else None
        if isinstance(exits, dict):
            for dst, cond in exits.items():
                if (
                    isinstance(dst, str)
                    and dst.startswith(base_key)
                    and isinstance(cond, str)
                    and cond.startswith("ENTRY_")
                ):
                    logic_targets.add(f"{base_key}__LOGIC__{cond}")
                if (
                    isinstance(cond, dict)
                    and isinstance(cond.get("exit"), str)
                    and cond["exit"].startswith(f"{base_key}__LOGIC__")
                ):
                    logic_targets.add(cond["exit"])
    for lt in sorted(logic_targets):
        if lt not in candidates:
            candidates.append(lt)
    return candidates


def _collect_installed_target_ids(rooms_json: dict[str, Any]) -> set[str]:
    """Collect all traversal target IDs installed directly on rooms.json regions."""
    target_ids: set[str] = set()
    for reg_data in rooms_json.values():
        if not isinstance(reg_data, dict):
            continue
        trav = reg_data.get("traversal")
        if not isinstance(trav, dict):
            continue
        for target in trav.get("targets", ()):
            if isinstance(target, dict) and isinstance(target.get("id"), str):
                target_ids.add(target["id"])
    return target_ids


def build_manifest() -> dict[str, Any]:
    """Build the deterministic static ground-item manifest from extracted inventory data."""
    inventory = json.loads(INVENTORY_PATH.read_text(encoding="utf-8"))
    rooms_json = json.loads(ROOMS_PATH.read_text(encoding="utf-8"))
    locations_json = json.loads(LOCATIONS_PATH.read_text(encoding="utf-8"))
    wikirby_candidates = _load_wikirby_candidates()
    installed_targets = _collect_installed_target_ids(rooms_json)
    existing_labels = {
        v["label"] for v in locations_json.values() if isinstance(v, dict) and "label" in v
    }

    rooms_by_id = {int(r["native_room"]): r for r in inventory["rooms"]}

    raw_items: list[dict[str, Any]] = []
    for p in inventory["placements"]:
        type_id = int(p["type_id"])
        subtype2 = int(p["subtype2"])
        native_room = int(p["native_room"])
        if native_room in EXCLUDED_ROOMS:
            continue
        if type_id in GROUND_ITEM_TYPES and subtype2 == 0:
            raw_items.append(p)

    # Sort deterministically by US ROM template offset.
    raw_items.sort(key=lambda p: int(p["template_address"], 16))

    if len(raw_items) != EXPECTED_GROUND_ITEM_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_GROUND_ITEM_COUNT} static ground items, found {len(raw_items)}"
        )

    # Group by (base_room_key, type_id) in spatial order for stable, human-friendly disambiguators.
    by_room_type: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for p in raw_items:
        nr = int(p["native_room"])
        base_key = rooms_by_id[nr]["ap_room_keys"][0]
        by_room_type.setdefault((base_key, int(p["type_id"])), []).append(p)

    ordinals: dict[str, int] = {}
    counts: dict[tuple[str, int], int] = {}
    for group_key, items in by_room_type.items():
        items_sorted = sorted(
            items,
            key=lambda p: (
                int(p["position_pixels"][0]),
                int(p["position_pixels"][1]),
                int(p["template_address"], 16),
            ),
        )
        counts[group_key] = len(items_sorted)
        for idx, p in enumerate(items_sorted, start=1):
            ordinals[p["template_address"]] = idx

    entries: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_labels: set[str] = set()
    matched_parent_overrides: set[str] = set()
    matched_obstacle_rules: set[str] = set()

    for bit_index, p in enumerate(raw_items):
        nr = int(p["native_room"])
        type_id = int(p["type_id"])
        type_slug, type_label, vanilla_item_key = GROUND_ITEM_TYPES[type_id]
        base_key = rooms_by_id[nr]["ap_room_keys"][0]
        candidates = _derive_candidate_regions(
            rooms_json, base_key, native_room=nr, wikirby_candidates=wikirby_candidates
        )

        group_count = counts[(base_key, type_id)]
        ordinal = ordinals[p["template_address"]]
        room_slug = _room_slug(base_key)
        room_label = format_room_region_label(base_key)

        if group_count > 1:
            location_key = f"GROUND_ITEM_{room_slug}_{type_slug}_{ordinal}"
            label = f"{room_label} - {type_label} {ordinal}"
        else:
            location_key = f"GROUND_ITEM_{room_slug}_{type_slug}"
            label = f"{room_label} - {type_label}"

        if location_key in seen_keys:
            raise RuntimeError(f"Duplicate generated location_key: {location_key}")
        if label in seen_labels or label in existing_labels:
            raise RuntimeError(f"Duplicate or colliding generated label: {label}")
        seen_keys.add(location_key)
        seen_labels.add(label)

        if location_key in _LOCATION_PARENT_OVERRIDES:
            parent_region = _LOCATION_PARENT_OVERRIDES[location_key]
            matched_parent_overrides.add(location_key)
        else:
            parent_region = _ROOM_PARENT_OVERRIDES.get(nr, base_key)
        if parent_region not in candidates:
            raise RuntimeError(
                f"{location_key}: parent_region {parent_region!r} not in candidate_regions {candidates!r}"
            )

        obstacle_rule = _LOCATION_OBSTACLE_RULES.get(location_key)
        if obstacle_rule is not None:
            matched_obstacle_rules.add(location_key)
            kind = obstacle_rule["kind"]
            if kind == "shared_traversal_target":
                if obstacle_rule["target_id"] not in installed_targets:
                    raise RuntimeError(
                        f"{location_key}: unknown shared_traversal_target {obstacle_rule['target_id']!r}"
                    )
                audit_status = "audited_source_backed"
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
                    raise RuntimeError(
                        f"{location_key}: unknown conservative obstacle {obstacle_rule.get('obstacle')!r}"
                    )
                audit_status = "audited_obstacle_conservative"
            elif kind == "heave_ho_phone_or_advanced_hammer":
                audit_status = "audited_obstacle_conservative"
            elif kind == "rope_with_upstream_entry":
                rope_entry_region = obstacle_rule.get("rope_entry_region")
                if not isinstance(rope_entry_region, str) or rope_entry_region not in rooms_json:
                    raise RuntimeError(
                        f"{location_key}: invalid rope_entry_region {rope_entry_region!r}"
                    )
                audit_status = "audited_obstacle_conservative"
            else:
                raise RuntimeError(f"{location_key}: unknown obstacle_rule kind {kind!r}")
        elif len(candidates) > 1 or nr in _ROOM_PARENT_OVERRIDES:
            audit_status = "audited_compartment" if nr in _AUDITED_SPLIT_ROOMS else "needs_subroom_audit"
        else:
            audit_status = "single_region"

        us_addr = int(p["template_address"], 16)
        us_offset = us_addr - 0x08000000
        entries.append({
            "bit_index": bit_index,
            "location_id": GROUND_ITEM_LOCATION_ID_BASE + bit_index,
            "location_key": location_key,
            "label": label,
            "native_room": nr,
            "parent_region": parent_region,
            "candidate_regions": candidates,
            "audit_status": audit_status,
            "logic_requirement": None,
            "obstacle_rule": obstacle_rule,
            "item_type_id": type_id,
            "item_type_name": type_label,
            "vanilla_item_key": vanilla_item_key,
            "subtype1": int(p["subtype1"]),
            "x": int(p["position_pixels"][0]),
            "y": int(p["position_pixels"][1]),
            "template_flags_22": int(p.get("template_flags_22", 0)),
            "us_rom_offset": f"0x{us_offset:06X}",
            "us_template_address": f"0x{us_addr:08X}",
        })

    unused_parent_overrides = set(_LOCATION_PARENT_OVERRIDES) - matched_parent_overrides
    if unused_parent_overrides:
        raise RuntimeError(f"Unused _LOCATION_PARENT_OVERRIDES: {sorted(unused_parent_overrides)}")
    unused_obstacle_rules = set(_LOCATION_OBSTACLE_RULES) - matched_obstacle_rules
    if unused_obstacle_rules:
        raise RuntimeError(f"Unused _LOCATION_OBSTACLE_RULES: {sorted(unused_obstacle_rules)}")

    return {
        "schema_version": 1,
        "issue": 382,
        "source_inventory": "ability_source_inventory.json",
        "excluded_rooms": sorted(EXCLUDED_ROOMS),
        "shadow_kirby_rooms": sorted(SHADOW_KIRBY_ROOMS),
        "shadow_kirby_excluded_rationale": (
            "Shadow Kirby spawns dynamic RAM templates (subtype2=2) with randomized "
            "Tomato/1UP/Candy types, a 6-second despawn timer, permanent gShadowKirbyEncounters "
            "lockout, and HP/lives spawn gates incompatible with no_extra_lives."
        ),
        "location_id_base": GROUND_ITEM_LOCATION_ID_BASE,
        "count": len(entries),
        "entries": entries,
    }


def check_manifest(manifest_path: Path = MANIFEST_PATH) -> list[str]:
    """Verify the checked-in manifest matches deterministic regeneration."""
    errors: list[str] = []
    if not manifest_path.exists():
        return [f"Missing manifest: {manifest_path}"]
    actual = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = build_manifest()
    if actual != expected:
        if actual.get("count") != expected["count"]:
            errors.append(f"Count mismatch: actual={actual.get('count')} expected={expected['count']}")
        actual_entries = actual.get("entries", [])
        expected_entries = expected["entries"]
        if len(actual_entries) != len(expected_entries):
            errors.append(f"Entry count mismatch: {len(actual_entries)} != {len(expected_entries)}")
        else:
            for i, (a, e) in enumerate(zip(actual_entries, expected_entries)):
                if a != e:
                    diffs = sorted(k for k in set(a) | set(e) if a.get(k) != e.get(k))
                    actual_vals = {k: a.get(k) for k in diffs}
                    expected_vals = {k: e.get(k) for k in diffs}
                    errors.append(
                        f"Entry {i} ({e['location_key']}) differs on fields {diffs}: "
                        f"actual={actual_vals!r} != expected={expected_vals!r}"
                    )
                    if len(errors) >= 20:
                        return errors
            if not errors:
                errors.append("Top-level manifest metadata differs from deterministic build")
    return errors


def verify_against_rom(rom_path: Path, region: str) -> list[str]:
    """Cross-check manifest entries against raw ROM object template bytes for *region*."""
    shift_by_region = {"us": 0, "us-vc": 0, "eu": 0xA464, "eu-vc": 0xA464, "jp-rev1": -0x2FE74}
    if region not in shift_by_region:
        return [f"Unsupported region: {region}"]
    shift = shift_by_region[region]
    rom = rom_path.read_bytes()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    errors: list[str] = []
    for entry in manifest["entries"]:
        off = int(entry["us_rom_offset"], 16) + shift
        if off < 0 or off + 0x24 > len(rom):
            errors.append(f"{entry['location_key']}: offset 0x{off:X} out of ROM bounds")
            continue
        x, y = struct.unpack_from("<hh", rom, off + 6)
        obj_type = rom[off + 0x0C]
        subtype1 = rom[off + 0x0E]
        subtype2 = rom[off + 0x10]
        if (obj_type, subtype1, subtype2, x, y) != (
            entry["item_type_id"],
            entry["subtype1"],
            0,
            entry["x"],
            entry["y"],
        ):
            errors.append(
                f"{entry['location_key']} @ 0x{off:06X}: "
                f"ROM={(obj_type, subtype1, subtype2, x, y)} != "
                f"manifest={(entry['item_type_id'], entry['subtype1'], 0, entry['x'], entry['y'])}"
            )
    return errors


def print_report() -> None:
    """Print summary counts and any unresolved subroom audit entries."""
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entries = manifest["entries"]
    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for e in entries:
        by_type[e["item_type_name"]] = by_type.get(e["item_type_name"], 0) + 1
        by_status[e["audit_status"]] = by_status.get(e["audit_status"], 0) + 1
    print(f"Total ground items: {len(entries)} across {len({e['native_room'] for e in entries})} rooms")
    print("By type:")
    for k, v in sorted(by_type.items()):
        print(f"  {k}: {v}")
    print("By audit_status:")
    for k, v in sorted(by_status.items()):
        print(f"  {k}: {v}")
    flagged = [e for e in entries if e["audit_status"] == "needs_subroom_audit"]
    if flagged:
        print(f"Entries needing subroom audit ({len(flagged)}):")
        for e in flagged[:25]:
            print(
                f"  [{e['bit_index']:03d}] room {e['native_room']} {e['location_key']} "
                f"-> {e['parent_region']} candidates={e['candidate_regions']}"
            )
        if len(flagged) > 25:
            print(f"  ... ({len(flagged) - 25} more)")
    else:
        print("All multi-compartment rooms audited (0 needs_subroom_audit).")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point to write, check, report, or ROM-verify the ground-item manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Write ground_item_manifest.json")
    parser.add_argument(
        "--check", action="store_true", help="Verify ground_item_manifest.json matches deterministic generation",
    )
    parser.add_argument("--report", action="store_true", help="Print summary and subroom audit report")
    parser.add_argument("--rom", type=Path, help="Optional clean retail GBA ROM path to verify template bytes against")
    parser.add_argument("--region", default="us", help="ROM region for --rom check (us, eu, jp-rev1, us-vc, eu-vc)")
    args = parser.parse_args(argv)

    if args.write:
        manifest = build_manifest()
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote {manifest['count']} entries to {MANIFEST_PATH}")

    if args.check:
        errors = check_manifest()
        if errors:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
        print(f"OK: {MANIFEST_PATH} matches deterministic build ({EXPECTED_GROUND_ITEM_COUNT} entries).")

    if args.report:
        print_report()

    if args.rom is not None:
        errors = verify_against_rom(args.rom, args.region)
        if errors:
            for err in errors:
                print(f"ROM ERROR: {err}", file=sys.stderr)
            return 1
        print(f"OK: verified all {EXPECTED_GROUND_ITEM_COUNT} templates against {args.rom} ({args.region}).")

    if not (args.write or args.check or args.report or args.rom is not None):
        parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
