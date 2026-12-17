"""Stable item-art variants shared by the generator and KirbyAM client."""
from collections.abc import Mapping
from enum import IntEnum

from BaseClasses import Item, ItemClassification

from .data import ItemData, data
from .rom_profile import DEFAULT_ROM_PROFILE


class RewardArt(IntEnum):
    """Stable on-wire reward art IDs shared between the generator, ROM tables, and client."""

    GEM = 0
    TRAP = 1
    ONE_UP = 2
    FOOD = 3
    DRINK = 4
    MEAT = 5
    TOMATO = 6
    CANDY = 7
    BATTERY = 8
    MAP_RAINBOW = 9
    MAP_MOONLIGHT = 10
    MAP_CABBAGE = 11
    MAP_MUSTARD = 12
    MAP_CARROT = 13
    MAP_OLIVE = 14
    MAP_PEPPERMINT = 15
    MAP_RADISH = 16
    MAP_CANDY = 17
    VITALITY = 18
    SOUND_PLAYER = 19
    PAINT_01 = 20
    PAINT_02 = 21
    PAINT_03 = 22
    PAINT_04 = 23
    PAINT_05 = 24
    PAINT_06 = 25
    PAINT_07 = 26
    PAINT_08 = 27
    PAINT_09 = 28
    PAINT_10 = 29
    PAINT_11 = 30
    PAINT_12 = 31
    PAINT_13 = 32
    PAINT_14 = 33
    SHEET_01 = 34
    SHEET_02 = 35
    SHEET_03 = 36
    SHEET_04 = 37
    SHEET_05 = 38
    SHEET_06 = 39
    SHEET_07 = 40
    SHEET_08 = 41
    SHEET_09 = 42
    SHEET_10 = 43
    SHARD = 44
    PHONE = 45
    HUB_SWITCH = 46
    LEVER_WALL = 47
    ABILITY_BEAM = 48
    ABILITY_BURNING = 49
    ABILITY_LASER = 50
    ABILITY_FIRE = 51
    ABILITY_STONE = 52
    ABILITY_FIGHTER = 53
    ABILITY_BOMB = 54
    ABILITY_TORNADO = 55
    ABILITY_WHEEL = 56
    ABILITY_ICE = 57
    ABILITY_SPARK = 58
    ABILITY_MISSILE = 59
    ABILITY_SMASH = 60
    ABILITY_THROW = 61
    ABILITY_HAMMER = 62
    ABILITY_SWORD = 63
    ABILITY_CUTTER = 64
    ABILITY_CUPID = 65
    ABILITY_PARASOL = 66
    KEY_RAINBOW = 67
    KEY_MOONLIGHT = 68
    KEY_CABBAGE = 69
    KEY_MUSTARD = 70
    KEY_CARROT = 71
    KEY_OLIVE = 72
    KEY_PEPPERMINT = 73
    KEY_RADISH = 74
    KEY_CANDY = 75
    KEY_COPY_ROOM = 76
    ABILITY_SLEEP = 77
    ABILITY_COOK = 78
    ABILITY_UFO = 79
    ABILITY_MAGIC = 80
    ABILITY_MINI = 81
    ABILITY_CRASH = 82


CUSTOM_STATUE_ART_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("custom_statue_art_table")
CUSTOM_STATUE_ART_MARKER = b"APSTA01\0"
CUSTOM_STATUE_REWARDS = frozenset(range(RewardArt.ABILITY_SLEEP, RewardArt.ABILITY_CRASH + 1))


def _catalog_reward_art(items: Mapping[int, ItemData]) -> dict[int, RewardArt]:
    """Resolve authored names to the fixed on-wire art enum."""
    result = {}
    for code, item in items.items():
        if item.reward_art is None:
            continue
        variant = RewardArt.__members__.get(item.reward_art)
        if variant is None or variant in (RewardArt.GEM, RewardArt.TRAP):
            raise ValueError(f"Invalid Kirby reward art {item.reward_art!r} for {item.label!r}")
        result[code] = variant
    return result


KIRBY_NATIVE_ART_BY_ITEM_CODE = _catalog_reward_art(data.items)


def reward_art_for_item(item: Item | None, location_player: int) -> RewardArt:
    """Choose art for the item placed at a check in the current world."""
    if item is None or item.code is None:
        return RewardArt.GEM
    # A trap stays a trap even when another slot receives it, and takes
    # precedence over an item-code match if a classification is combined.
    if item.classification & ItemClassification.trap:
        return RewardArt.TRAP
    if item.game == "Kirby & The Amazing Mirror" and item.player == location_player:
        return KIRBY_NATIVE_ART_BY_ITEM_CODE.get(item.code, RewardArt.GEM)
    return RewardArt.GEM
