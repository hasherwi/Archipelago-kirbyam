"""Validated generation-only item policy. Runtime receipts are not defined here."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from BaseClasses import ItemClassification

from .data import LocationCategory, data, load_json_data


@dataclass(frozen=True)
class ItemPoolPolicy:
    """Validated pool weights, conditional exclusions, and vanilla shard bindings."""

    weighted_filler: tuple[tuple[int, int], ...]
    filler_exclusions: Mapping[str, frozenset[int]]
    trap_exclusions: Mapping[str, frozenset[int]]
    pool_exclusions: Mapping[str, frozenset[int]]
    vanilla_boss_shards: tuple[tuple[str, int], ...]

    @property
    def filler_labels(self) -> tuple[str, ...]:
        """Catalog labels for all configured filler items in policy order."""
        return tuple(data.items[code].label for code, _ in self.weighted_filler)

    @property
    def filler_weights_by_label(self) -> dict[str, int]:
        """Mapping from filler label to positive generation weight."""
        return {data.items[code].label: weight for code, weight in self.weighted_filler}

    @property
    def shard_codes(self) -> tuple[int, ...]:
        """Ordered AP item IDs for the eight vanilla Mirror Shards."""
        return tuple(code for _, code in self.vanilla_boss_shards)

    @property
    def shard_labels(self) -> tuple[str, ...]:
        """Ordered item labels for the eight vanilla Mirror Shards."""
        return tuple(data.items[code].label for code in self.shard_codes)

    @property
    def weighted_item_codes(self) -> frozenset[int]:
        """Item IDs excluded from fixed non-filler construction (filler and traps)."""
        return frozenset(code for code, _ in self.weighted_filler) | frozenset(
            code for code, item in data.items.items() if item.classification == ItemClassification.trap
        )

    def filler_for(self, *, maximum_health_is_one: bool,
                   no_extra_lives: bool) -> tuple[tuple[str, ...], tuple[int, ...]]:
        """Return active filler ``(labels, weights)`` filtered by health/extra-life options."""
        excluded = self._active_exclusions(
            self.filler_exclusions, maximum_health_is_one=maximum_health_is_one, no_extra_lives=no_extra_lives,
        )
        candidates = tuple((data.items[code].label, weight) for code, weight in self.weighted_filler
                           if code not in excluded)
        if not candidates:
            raise ValueError("KirbyAM active filler pool resolved empty")
        return tuple(label for label, _ in candidates), tuple(weight for _, weight in candidates)

    def traps_for(self, *, minimum_health_is_one: bool, no_extra_lives: bool,
                  player_excluded_labels: set[str]) -> tuple[str, ...]:
        """Return eligible trap labels in catalog order after option and YAML exclusions."""
        excluded = self._active_exclusions(
            self.trap_exclusions, minimum_health_is_one=minimum_health_is_one, no_extra_lives=no_extra_lives,
        )
        # Keep catalog order and the established option's external label representation.
        return tuple(item.label for code, item in data.items.items()
                     if item.classification == ItemClassification.trap and code not in excluded
                     and item.label not in player_excluded_labels)

    @staticmethod
    def _active_exclusions(exclusions: Mapping[str, frozenset[int]], **active: bool) -> frozenset[int]:
        return frozenset(code for condition, applies in active.items() if applies for code in exclusions[condition])


def _item_id(key: object) -> int:
    if not isinstance(key, str) or key not in data.item_key_to_id:
        raise ValueError(f"Item pool policy references unknown item key {key!r}")
    return data.item_key_to_id[key]


def _exclusions(raw: object, fields: set[str], valid_ids: set[int] | frozenset[int], *,
                group_tags: Mapping[str, str] | None = None) -> Mapping[str, frozenset[int]]:
    if not isinstance(raw, dict) or raw.keys() != fields:
        raise ValueError(f"Item pool policy must define exclusions for {sorted(fields)}")
    result: dict[str, frozenset[int]] = {}
    for condition, selector in raw.items():
        group_tag = group_tags.get(condition) if group_tags is not None else None
        if group_tag is not None:
            if selector != {"tag": group_tag}:
                raise ValueError(f"Item pool exclusion {condition!r} must select the {group_tag!r} tag")
            codes = frozenset(code for code, item in data.items.items() if group_tag in item.tags)
        elif isinstance(selector, list) and selector:
            codes = frozenset(map(_item_id, selector))
            if len(codes) != len(selector):
                raise ValueError(f"Item pool exclusion {condition!r} contains duplicate item keys")
        else:
            raise ValueError(f"Item pool exclusion {condition!r} must list at least one item key")
        if not codes or not codes <= valid_ids:
            raise ValueError(f"Item pool exclusion {condition!r} contains no or ineligible items")
        result[condition] = codes
    return MappingProxyType(result)


def parse_item_pool_policy(raw: object) -> ItemPoolPolicy:
    """Validate schema-1 ``item_pool_policy.json`` and construct an immutable policy."""
    if not isinstance(raw, dict) or type(raw.get("schema")) is not int or raw["schema"] != 1 or raw.keys() != {
        "schema", "weighted_filler", "filler_exclusions", "trap_exclusions",
        "pool_exclusions", "vanilla_boss_shards",
    }:
        raise ValueError("Unsupported KirbyAM item pool policy")

    weighted_filler: list[tuple[int, int]] = []
    filler = raw["weighted_filler"]
    if not isinstance(filler, list):
        raise ValueError("Weighted filler policy must be an ordered list")
    for row in filler:
        if (not isinstance(row, dict) or row.keys() != {"item", "weight"}
                or type(row["weight"]) is not int or row["weight"] <= 0):
            raise ValueError("Weighted filler policy must define a positive integer weight for each item")
        weighted_filler.append((_item_id(row["item"]), row["weight"]))
    filler_ids = {code for code, item in data.items.items() if "Filler" in item.tags}
    if len(weighted_filler) != len(filler_ids) or {code for code, _ in weighted_filler} != filler_ids:
        raise ValueError("Weighted filler policy must cover every Filler-tagged item exactly once")

    trap_ids = {code for code, item in data.items.items() if item.classification == ItemClassification.trap}
    bosses = {key for key, location in data.locations.items() if location.category == LocationCategory.BOSS_DEFEAT}
    shard_ids = {code for code, item in data.items.items()
                 if "Shards" in item.tags and item.classification == ItemClassification.progression}
    bindings: list[tuple[str, int]] = []
    if not isinstance(raw["vanilla_boss_shards"], list):
        raise ValueError("Vanilla boss-shard policy must be an ordered list")
    for row in raw["vanilla_boss_shards"]:
        if (not isinstance(row, dict) or row.keys() != {"check", "item"}
                or not isinstance(row["check"], str) or row["check"] not in bosses):
            raise ValueError("Vanilla shard binding must use a boss-defeat check key")
        bindings.append((row["check"], _item_id(row["item"])))
    if (len(bindings) != len(bosses) or len(bindings) != len(shard_ids)
            or {check for check, _ in bindings} != bosses or {code for _, code in bindings} != shard_ids):
        raise ValueError("Vanilla shard policy must bind every boss check and shard exactly once")

    filler_exclusions = _exclusions(raw["filler_exclusions"], {"maximum_health_is_one", "no_extra_lives"}, filler_ids)
    if filler_ids <= set().union(*filler_exclusions.values()):
        raise ValueError("Automatic exclusions must leave at least one filler item")
    trap_exclusions = _exclusions(raw["trap_exclusions"], {"minimum_health_is_one", "no_extra_lives"}, trap_ids)
    pool_group_tags = {"start_with_all_maps": "Maps", "area_keys_off": "AreaKeys", "ability_gating_off": "Abilities"}
    pool_exclusions = _exclusions(
        raw["pool_exclusions"], {"always", "random_starting_mirror_off", *pool_group_tags},
        set(data.items) - filler_ids - trap_ids, group_tags=pool_group_tags,
    )

    return ItemPoolPolicy(tuple(weighted_filler), filler_exclusions, trap_exclusions,
                          pool_exclusions, tuple(bindings))


ITEM_POOL_POLICY = parse_item_pool_policy(load_json_data("item_pool_policy.json"))


def trap_slots(disposable_slots: int, percentage: int) -> int:
    """Round down once so pool sizing and its coverage use one policy."""
    return disposable_slots * percentage // 100
