"""Stable item-art variants shared by the generator and KirbyAM client."""
from enum import IntEnum

from BaseClasses import Item, ItemClassification

from .data import data
from .vitality import VITALITY_ITEM_IDS


class RewardArt(IntEnum):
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


CUSTOM_STATUE_ART_ROM_OFFSET = 0x100C600
CUSTOM_STATUE_ART_MARKER = b"APSTA01\0"
CUSTOM_STATUE_REWARDS = frozenset(range(RewardArt.ABILITY_SLEEP, RewardArt.ABILITY_CRASH + 1))


KIRBY_CONSUMABLE_ART_BY_ITEM_CODE = {
    data.item_key_to_id["1_UP"]: RewardArt.ONE_UP,
    data.item_key_to_id["SMALL_FOOD"]: RewardArt.FOOD,
    data.item_key_to_id["ENERGY_DRINK"]: RewardArt.DRINK,
    data.item_key_to_id["HUNK_OF_MEAT"]: RewardArt.MEAT,
    data.item_key_to_id["MAX_TOMATO"]: RewardArt.TOMATO,
    data.item_key_to_id["INVINCIBILITY_CANDY"]: RewardArt.CANDY,
    data.item_key_to_id["BATTERY"]: RewardArt.BATTERY,
}


# Native statue subtype order: CopyAbilityObject1 (0x92), then 2/3/4.
# Baseline ROM inventory for room 970 contains each of these 19 variants.
KIRBY_STATUE_ART_BY_ITEM_CODE = {
    data.item_key_to_id["ABILITY_UNLOCK_BEAM"]: RewardArt.ABILITY_BEAM,
    data.item_key_to_id["ABILITY_UNLOCK_BURNING"]: RewardArt.ABILITY_BURNING,
    data.item_key_to_id["ABILITY_UNLOCK_LASER"]: RewardArt.ABILITY_LASER,
    data.item_key_to_id["ABILITY_UNLOCK_FIRE"]: RewardArt.ABILITY_FIRE,
    data.item_key_to_id["ABILITY_UNLOCK_STONE"]: RewardArt.ABILITY_STONE,
    data.item_key_to_id["ABILITY_UNLOCK_FIGHTER"]: RewardArt.ABILITY_FIGHTER,
    data.item_key_to_id["ABILITY_UNLOCK_BOMB"]: RewardArt.ABILITY_BOMB,
    data.item_key_to_id["ABILITY_UNLOCK_TORNADO"]: RewardArt.ABILITY_TORNADO,
    data.item_key_to_id["ABILITY_UNLOCK_WHEEL"]: RewardArt.ABILITY_WHEEL,
    data.item_key_to_id["ABILITY_UNLOCK_ICE"]: RewardArt.ABILITY_ICE,
    data.item_key_to_id["ABILITY_UNLOCK_SPARK"]: RewardArt.ABILITY_SPARK,
    data.item_key_to_id["ABILITY_UNLOCK_MISSILE"]: RewardArt.ABILITY_MISSILE,
    data.item_key_to_id["ABILITY_UNLOCK_SMASH"]: RewardArt.ABILITY_SMASH,
    data.item_key_to_id["ABILITY_UNLOCK_THROW"]: RewardArt.ABILITY_THROW,
    data.item_key_to_id["ABILITY_UNLOCK_HAMMER"]: RewardArt.ABILITY_HAMMER,
    data.item_key_to_id["ABILITY_UNLOCK_SWORD"]: RewardArt.ABILITY_SWORD,
    data.item_key_to_id["ABILITY_UNLOCK_CUTTER"]: RewardArt.ABILITY_CUTTER,
    data.item_key_to_id["ABILITY_UNLOCK_CUPID"]: RewardArt.ABILITY_CUPID,
    data.item_key_to_id["ABILITY_UNLOCK_PARASOL"]: RewardArt.ABILITY_PARASOL,
}



KIRBY_AREA_KEY_ART_BY_ITEM_CODE = {
    data.item_key_to_id[f"AREA_KEY_{area}"]: RewardArt(RewardArt.KEY_RAINBOW + area - 1)
    for area in range(1, 10)
}


KIRBY_CUSTOM_STATUE_ART_BY_ITEM_CODE = {
    data.item_key_to_id["ABILITY_UNLOCK_SLEEP"]: RewardArt.ABILITY_SLEEP,
    data.item_key_to_id["ABILITY_UNLOCK_COOK"]: RewardArt.ABILITY_COOK,
    data.item_key_to_id["ABILITY_UNLOCK_UFO"]: RewardArt.ABILITY_UFO,
    data.item_key_to_id["ABILITY_UNLOCK_MAGIC"]: RewardArt.ABILITY_MAGIC,
    data.item_key_to_id["ABILITY_UNLOCK_MINI"]: RewardArt.ABILITY_MINI,
    data.item_key_to_id["ABILITY_UNLOCK_CRASH"]: RewardArt.ABILITY_CRASH,
}


def _numbered_art(prefix: str, count: int, first: RewardArt) -> dict[int, RewardArt]:
    return {data.item_key_to_id[f"{prefix}{index + 1:02}"]: RewardArt(first + index) for index in range(count)}


KIRBY_NATIVE_ART_BY_ITEM_CODE = {
    **KIRBY_CONSUMABLE_ART_BY_ITEM_CODE,
    **KIRBY_STATUE_ART_BY_ITEM_CODE,
    **KIRBY_AREA_KEY_ART_BY_ITEM_CODE,
    data.item_key_to_id["COPY_ABILITY_ROOM_ACCESS"]: RewardArt.KEY_COPY_ROOM,
    **KIRBY_CUSTOM_STATUE_ART_BY_ITEM_CODE,
    data.item_key_to_id["MAP_RAINBOW_ROUTE"]: RewardArt.MAP_RAINBOW,
    data.item_key_to_id["MAP_MOONLIGHT_MANSION"]: RewardArt.MAP_MOONLIGHT,
    data.item_key_to_id["MAP_CABBAGE_CAVERN"]: RewardArt.MAP_CABBAGE,
    data.item_key_to_id["MAP_MUSTARD_MOUNTAIN"]: RewardArt.MAP_MUSTARD,
    data.item_key_to_id["MAP_CARROT_CASTLE"]: RewardArt.MAP_CARROT,
    data.item_key_to_id["MAP_OLIVE_OCEAN"]: RewardArt.MAP_OLIVE,
    data.item_key_to_id["MAP_PEPPERMINT_PALACE"]: RewardArt.MAP_PEPPERMINT,
    data.item_key_to_id["MAP_RADISH_RUINS"]: RewardArt.MAP_RADISH,
    data.item_key_to_id["MAP_CANDY_CONSTELLATION"]: RewardArt.MAP_CANDY,
    data.item_key_to_id["SOUND_PLAYER"]: RewardArt.SOUND_PLAYER,
    **dict.fromkeys(VITALITY_ITEM_IDS, RewardArt.VITALITY),
    **_numbered_art("SPRAY_PAINT_", 14, RewardArt.PAINT_01),
    **_numbered_art("MUSIC_SHEET_", 10, RewardArt.SHEET_01),
    **dict.fromkeys((data.item_key_to_id[f"SHARD_{area}"] for area in range(1, 9)), RewardArt.SHARD),
    data.item_key_to_id["PHONE_A_FRIEND"]: RewardArt.PHONE,
    # Hub Connections all share the native Big Switch asset, including optional connections.
    **{code: RewardArt.HUB_SWITCH for code, item in data.items.items() if "HubConnections" in item.tags},
    **dict.fromkeys((data.item_key_to_id[key] for key in (
        "LEVER_WALL_MOONLIGHT_MANSION_2_11", "LEVER_WALL_OLIVE_OCEAN_6_13",
        "LEVER_WALL_CARROT_CASTLE_5_12", "LEVER_WALL_RADISH_RUINS_8_12",
    )), RewardArt.LEVER_WALL),
}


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
