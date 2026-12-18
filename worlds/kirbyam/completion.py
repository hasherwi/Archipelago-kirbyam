"""Versioned physical 100% contract (canonical USA defaults, relocated via RomProfile).

Native percentage/AI 10000 alone cannot prove AP physical lever/switch actions.
Keep native completion, acknowledged checks and AP item ownership independent.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .data import LocationCategory, data, load_json_data
from .rom_profile import DEFAULT_ROM_PROFILE
from .starting_mirror import STARTING_MIRROR_ITEM_ID

FULL_COMPLETION_VERSION = 1
FULL_COMPLETION_MARKER_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("full_completion_info")
PHYSICAL_CHECK_SAVE_VERSION = 2
FULL_COMPLETION_MARKER = b"APFULL02"
PHYSICAL_SAVE_ADDRESS = DEFAULT_ROM_PROFILE.ewram_addr("world_props_saved_checks")
# Authenticated 32-bit physical save word layout (low bits + versioned high tag):
# - bits 0..14:  hub switch checks (_HUB_ONLY_SAVE_TAG, 15 bits)
# - bits 15..18: lever checks (PHYSICAL_SAVE_TAG, 19 bits total)
# - bits 19..26: 8 area-boss defeat history bits (PHYSICAL_SAVE_AREA_BOSS_TAG, 27 bits)
# PHYSICAL_SAVE_V3_TAG covers the 27-bit mask when high bits beyond 18 are set
# without the area-boss tag; keep the shipped read ABI until native saves rebuild.
PHYSICAL_SAVE_TAG = 0x48400000
PHYSICAL_SAVE_MASK = 0x7FFFF
PHYSICAL_SAVE_V3_TAG = 0x50000000
PHYSICAL_SAVE_V3_MASK = 0x07FFFFFF
PHYSICAL_SAVE_AREA_BOSS_TAG = 0x58000000
_HUB_ONLY_SAVE_TAG = 0x48530000
_HUB_ONLY_SAVE_MASK = 0x7FFF
MANIFEST: dict[str, Any] = dict(load_json_data("full_completion.json"))
ROOM_INDICES = tuple(room["doors_idx"] for room in MANIFEST["rooms"])
CHEST_MASK = sum(1 << bit for bit in MANIFEST["chest_flags"])
SHARD_MASK = int(MANIFEST["required_shard_mask"])
# The native switch array uses one little-endian u32 per one-based switch ID.
_SWITCH_WORD_BYTES = 4
_SWITCH_OFFSETS = tuple((switch_id - 1) * _SWITCH_WORD_BYTES
                        for switch_id in MANIFEST["native_world_switch_ids"])
# Resolve the same physical visit owner used by RoomSanity, including every
# compartment of a shared native room. The owner region exists even when the
# optional AP check itself is disabled. The ten final-encounter rooms are
# handled by the separate Dark Mind sequence obligation.
_VISIT_OWNER_BY_BIT = {
    data.locations[key].bit_index: region.name
    for region in data.regions.values()
    for key in region.locations
    if data.locations[key].category == LocationCategory.ROOM_SANITY
}
ROOM_REGIONS = tuple((_VISIT_OWNER_BY_BIT[room["doors_idx"]],)
                     for room in MANIFEST["rooms"] if room["region_keys"])
PHYSICAL_KEYS = tuple(MANIFEST["physical_location_keys"])
PHYSICAL_IDS = frozenset(data.locations[key].location_id for key in PHYSICAL_KEYS)
PHYSICAL_CHECK_NAMES = {data.locations[key].location_id: data.locations[key].label for key in PHYSICAL_KEYS}
# The optional starting mirror has no native switch. Its route can gate a
# required room, but it must not expand the fixed native completion catalog.
REQUIRED_ITEMS = tuple(item for item in data.items.values()
                       if item.item_id != STARTING_MIRROR_ITEM_ID
                       and item.tags & {"Shards", "Levers", "HubConnections"})
REQUIRED_ITEM_IDS = frozenset(item.item_id for item in REQUIRED_ITEMS)
READ_KEYS = ("chest_flags", "shards", "room_visits", "world_switches", "save_id", "ai_state", "demo_flags")
NATIVE_READS = tuple((int(MANIFEST["native_addresses"][key]["address"], 16),
                      MANIFEST["native_addresses"][key]["width"], "System Bus") for key in READ_KEYS)
SAVE_ID_ADDRESS = int(MANIFEST["native_addresses"]["save_id"]["address"], 16)


def physical_check_save_marker(version: object) -> bytes | None:
    """Negotiated ROM marker for shared native save reads and writes."""
    if type(version) is not int:
        return None
    return FULL_COMPLETION_MARKER if version == PHYSICAL_CHECK_SAVE_VERSION else None


def _saved_physical_bits(raw: bytes, auth: bytes) -> int | None:
    """None means a missing/foreign/unsupported save record; never infer checks."""
    if len(raw) != 20 or len(auth) != 16 or raw[:16] != auth:
        return None
    word = int.from_bytes(raw[16:], "little")
    if word & ~PHYSICAL_SAVE_V3_MASK in (PHYSICAL_SAVE_V3_TAG, PHYSICAL_SAVE_AREA_BOSS_TAG):
        return word & PHYSICAL_SAVE_V3_MASK
    if word & ~PHYSICAL_SAVE_MASK == PHYSICAL_SAVE_TAG:
        return word & PHYSICAL_SAVE_MASK
    if word & ~_HUB_ONLY_SAVE_MASK == _HUB_ONLY_SAVE_TAG:
        return word & _HUB_ONLY_SAVE_MASK
    return None


def saved_physical_mask(raw: bytes, auth: bytes) -> int | None:
    """Return only true Hub Switch/lever checks, not the cosmetic boss history."""
    bits = _saved_physical_bits(raw, auth)
    return bits & PHYSICAL_SAVE_MASK if bits is not None else None


def saved_area_boss_defeats(raw: bytes, auth: bytes) -> int | None:
    """Return the 8-bit authenticated area-boss defeat mask, or None if invalid/foreign."""
    if _saved_physical_bits(raw, auth) is None:
        return None
    word = int.from_bytes(raw[16:], "little")
    if word & ~PHYSICAL_SAVE_V3_MASK != PHYSICAL_SAVE_AREA_BOSS_TAG:
        return 0
    return (word >> 19) & 0xFF


def merge_acknowledged_levers(raw: bytes, auth: bytes, levers: int) -> bytes:
    """Merge server-confirmed pulls into native RAM; native code owns save timing."""
    existing = _saved_physical_bits(raw, auth) or 0
    if _saved_physical_bits(raw, auth) is not None and (
        int.from_bytes(raw[16:], "little") & ~PHYSICAL_SAVE_V3_MASK == PHYSICAL_SAVE_AREA_BOSS_TAG
    ):
        tag = PHYSICAL_SAVE_AREA_BOSS_TAG
    else:
        tag = PHYSICAL_SAVE_V3_TAG if existing & ~PHYSICAL_SAVE_MASK else PHYSICAL_SAVE_TAG
    return auth + (tag | existing | ((levers & 15) << 15)).to_bytes(4, "little")


@dataclass(frozen=True)
class CompletionProgress:
    """Snapshot of in-game physical completion counters read from GBA WRAM."""

    chests: int
    rooms: int
    switches: int
    shards: int
    final_clear: bool

    @property
    def complete(self) -> bool:
        """Return True when all physical chests, rooms, switches, shards, and Dark Mind are cleared."""
        return self.final_clear and (self.chests, self.rooms, self.switches, self.shards) == (
            CHEST_MASK.bit_count(), len(ROOM_INDICES), len(_SWITCH_OFFSETS), SHARD_MASK.bit_count(),
        )


def native_progress(values: list[bytes]) -> CompletionProgress | None:
    """Exact obligations, never a rounded percentage or compensating spare bit."""
    if len(values) != len(NATIVE_READS) or any(len(value) != spec[1] for value, spec in zip(values, NATIVE_READS)):
        return None
    chests, shards, visits, switches, save, ai, demo = values
    state = int.from_bytes(ai, "little")
    # Reject out-of-range save slots (>2), active demo/title-screen bits (0x70),
    # and uninitialized/title AI states (<300) before interpreting RAM counters.
    if int.from_bytes(save, "little") > 2 or int.from_bytes(demo, "little") & 0x70 or state < 300:
        return None
    return CompletionProgress(
        (int.from_bytes(chests, "little") & CHEST_MASK).bit_count(),
        sum(bool(int.from_bytes(visits[index * 2:index * 2 + 2], "little") & 0x8000) for index in ROOM_INDICES),
        sum(bool(int.from_bytes(switches[offset:offset + _SWITCH_WORD_BYTES], "little"))
            for offset in _SWITCH_OFFSETS),
        (int.from_bytes(shards, "little") & SHARD_MASK).bit_count(),
        # Native AI states 9999 and 10000 indicate the final Dark Mind clear sequence.
        state in (9999, 10000),
    )


def ownership_complete(item_ids: Iterable[int], *, combined_area_keys_hub: bool = False) -> bool:
    """Return True when *item_ids* includes every Shards, Levers, and HubConnections item."""
    return required_completion_item_ids(combined_area_keys_hub=combined_area_keys_hub).issubset(item_ids)


def required_completion_items(*, combined_area_keys_hub: bool = False) -> tuple[Any, ...]:
    """Return required progression items for 100% Completion under the active pool mode."""
    if not combined_area_keys_hub:
        return REQUIRED_ITEMS
    from .area_keys import COMBINED_HUB_CONNECTION_EXCLUDED_ITEM_IDS
    from .mirror_access_data import AREA_KEY_ITEMS

    kept = tuple(item for item in REQUIRED_ITEMS if item.item_id not in COMBINED_HUB_CONNECTION_EXCLUDED_ITEM_IDS)
    combined_keys = tuple(AREA_KEY_ITEMS[area_id] for area_id in sorted(AREA_KEY_ITEMS) if area_id >= 2)
    return kept + combined_keys


def required_completion_item_ids(*, combined_area_keys_hub: bool = False) -> frozenset[int]:
    """Return item IDs required for 100% Completion under the active pool mode."""
    if not combined_area_keys_hub:
        return REQUIRED_ITEM_IDS
    return frozenset(item.item_id for item in required_completion_items(combined_area_keys_hub=True))
