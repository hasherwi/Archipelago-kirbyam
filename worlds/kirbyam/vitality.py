"""Format-2 Vitality policy (#946/#947).

The generator, client and native payload share this identity contract.
These helpers never infer ownership from physical chest flags.
"""

from dataclasses import dataclass
from typing import Iterable

from .data import data
from .health import (
    HealthRange, MAXIMUM_HEALTH_DEFAULT, MINIMUM_HEALTH_DEFAULT,
    VITALITY_COUNTER_COUNT,
)
from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile


# Index order is the native bit ABI, not the order of entries in the catalog.
VITALITY_ITEM_IDS = tuple(data.item_key_to_id[f"VITALITY_COUNTER_{index}"]
                          for index in range(1, VITALITY_COUNTER_COUNT + 1))
VITALITY_ITEM_BITS = {item: 1 << index for index, item in enumerate(VITALITY_ITEM_IDS)}
VITALITY_MASK = (1 << len(VITALITY_ITEM_IDS)) - 1
HEALTH_PROTOCOL_VERSION = 2
HEALTH_CONFIG_MAGIC = 0xA9020000
HEALTH_CONFIG_OFFSET = DEFAULT_ROM_PROFILE.linker.health_config_offset
HEALTH_ROM_TITLE = b"KIRBYAM APV2"


def health_config_offset(profile: RomProfile = DEFAULT_ROM_PROFILE) -> int:
    """Return the Vitality config word ROM file offset for *profile*."""
    return profile.linker.health_config_offset


@dataclass(frozen=True)
class VitalityPlan(HealthRange):
    """Health configuration and Vitality-bit arithmetic derived from HealthRange."""

    @property
    def count(self) -> int:
        """Number of Vitality Counter upgrades available for this seed."""
        return self.vitality_count

    @property
    def item_ids(self) -> tuple[int, ...]:
        """Tuple of Vitality Counter item IDs enabled by this seed."""
        return VITALITY_ITEM_IDS[:self.count]

    @property
    def config_word(self) -> int:
        """Encode ``HEALTH_CONFIG_MAGIC | (maximum << 8) | minimum`` for ROM patching."""
        return HEALTH_CONFIG_MAGIC | self.maximum << 8 | self.minimum

    def earned(self, mask: int) -> int:
        """Return earned Vitality count clamped to this plan's maximum."""
        return min((mask & VITALITY_MASK).bit_count(), self.count)

    def capacity(self, saved_count: int) -> int:
        """Return Kirby's max HP capacity for *saved_count* Vitality upgrades."""
        return self.minimum + min(max(saved_count, 0), self.count)


def resolve_vitality_plan(minimum: int = MINIMUM_HEALTH_DEFAULT,
                          maximum: int = MAXIMUM_HEALTH_DEFAULT) -> VitalityPlan:
    """Validate and construct a ``VitalityPlan`` from inclusive HP bounds."""
    return VitalityPlan(minimum, maximum)


def decode_health_config(word: int) -> VitalityPlan:
    """Decode a patched ROM health config word into its validated ``VitalityPlan``."""
    if type(word) is not int or word >> 16 != HEALTH_CONFIG_MAGIC >> 16:
        raise ValueError("unsupported health ROM config; regenerate/update")
    return VitalityPlan(word & 0xFF, (word >> 8) & 0xFF)


def validate_health_protocol(title: bytes, config: int, slot_version: int,
                             plan: VitalityPlan) -> None:
    """Require the current ROM, slot version, and configured bounds before writes."""
    if title != HEALTH_ROM_TITLE or type(slot_version) is not int or slot_version != HEALTH_PROTOCOL_VERSION:
        raise ValueError("health ROM/client protocol mismatch; regenerate/update")
    if decode_health_config(config) != plan:
        raise ValueError("health ROM/slot bounds mismatch; regenerate/update")


def history_mask(item_ids: Iterable[int]) -> int:
    """Only call with authenticated complete history, including precollects."""
    mask = 0
    for item_id in item_ids:
        mask |= VITALITY_ITEM_BITS.get(item_id, 0)
    return mask


def replace_owned_bits(previous: int, owned: int) -> int:
    """Preserve the prefixed-history marker and reserved high bits."""
    return (previous & ~VITALITY_MASK) | (owned & VITALITY_MASK)


def partial_receipt(plan: VitalityPlan, previous_mask: int, saved_count: int,
                    item_id: int) -> tuple[int, int, bool]:
    """No shrinking a loaded count during replay; full history does that later.

    A new volatile bit already represented by a saved count must not heal again.
    Return whether earned capacity actually increased, not whether a bit changed.
    """
    bit = VITALITY_ITEM_BITS.get(item_id, 0)
    retained = min(max(saved_count, 0), plan.count)
    mask = previous_mask | bit
    count = max(retained, plan.earned(mask))
    return mask, count, count > retained


def authoritative_health(plan: VitalityPlan, owned_mask: int, hp: int,
                         previous_capacity: int, previous_count: int) -> tuple[int, int, int]:
    """Reconcile complete ownership without repeat healing or death revival."""
    count = plan.earned(owned_mask)
    capacity = plan.minimum + count
    if hp > 0:
        if count > previous_count:
            hp = capacity
        elif 0 < previous_capacity < capacity:
            hp += capacity - previous_capacity
        hp = min(hp, capacity)
    return count, hp, capacity


def remaining_pool(plan: VitalityPlan, locations: int, other_items: int,
                   trap_percent: int = 0) -> tuple[int, int]:
    """Filler/trap arithmetic after selecting non-filler items, not precollect removal."""
    if any(type(value) is not int for value in (locations, other_items, trap_percent)):
        raise ValueError("pool sizes and trap percentage must be integers")
    if min(locations, other_items) < 0 or not 0 <= trap_percent <= 100:
        raise ValueError("invalid pool size or trap percentage")
    disposable = locations - other_items - plan.count
    if disposable < 0:
        raise ValueError("Vitality upgrades exceed unfilled location capacity")
    traps = disposable * trap_percent // 100
    return disposable - traps, traps
