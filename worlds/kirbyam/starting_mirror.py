"""AP item and directed gate for the original Central Circle exit."""
from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING

from .area_keys import area_key_entrance_area_ids
from .data import data
from .items import pool_start_counts
from .mirror_access_data import (
    STARTING_MIRROR_CATALOG_ITEM,
    STARTING_MIRROR_CONFIG,
    STARTING_MIRROR_EDGE,
    TUTORIAL_REWARD_LOCATION,
)

if TYPE_CHECKING:
    from BaseClasses import MultiWorld

    from . import KirbyAmWorld

CENTRAL_CIRCLE = STARTING_MIRROR_CONFIG["from_region"]
STARTING_MIRROR_ENTRANCE = STARTING_MIRROR_EDGE
STARTING_MIRROR_ITEM = STARTING_MIRROR_CATALOG_ITEM.label
STARTING_MIRROR_ITEM_ID = STARTING_MIRROR_CATALOG_ITEM.item_id
STARTING_MIRROR_MASK_BIT = STARTING_MIRROR_CONFIG["native_unlock_bit"]
TUTORIAL_WORLD_MAP_KEY = TUTORIAL_REWARD_LOCATION.name
TUTORIAL_WORLD_MAP_NAME = TUTORIAL_REWARD_LOCATION.label


def random_starting_mirror_enabled(world: "KirbyAmWorld") -> bool:
    option = getattr(world.options, "random_starting_mirror", False)
    return bool(getattr(option, "value", option))


def starting_mirror_candidates(area_keys_enabled: bool) -> dict[str, str]:
    """Map eligible rewards to the entrances they open, in stable item order.

    A connection needing an Area Key is not an immediate tutorial exit when
    keys are enabled. Do not rely on a particular start inventory or fallback.
    """
    candidates = {STARTING_MIRROR_ITEM: STARTING_MIRROR_ENTRANCE}
    keyed_edges = area_key_entrance_area_ids() if area_keys_enabled else {}
    for target, rule in data.regions[CENTRAL_CIRCLE].exit_requirements.items():
        edge = f"{CENTRAL_CIRCLE} -> {target}"
        item = rule.get("item") if isinstance(rule, dict) else None
        if (isinstance(item, str) and item.endswith(" - Hub Connection") and edge not in keyed_edges):
            candidates[item] = edge
    return dict(sorted(candidates.items()))


def item_link_touched_names(multiworld: "MultiWorld", player: int) -> set[str]:
    """Names AP's resolved links can consume or add to this owner's pool."""
    groups = [group for group in multiworld.groups.values() if player in group["players"]]
    names = {name for group in groups for name in group.get("item_pool", set())}
    for group in groups:
        if not group.get("link_replacement", False) and (replacement := group.get("replacement_items", {}).get(player)):
            names.add(replacement)
    return names


def deferred_tutorial_candidates(world: "KirbyAmWorld", planned: AbstractSet[str]) -> frozenset[str]:
    """Keep a pre-link whitelist when alternatives prevent an immediate draw."""
    multiworld = world.multiworld
    starts = pool_start_counts(world)
    candidates = starting_mirror_candidates(world._area_keys_enabled())
    eligible = {
        item.name for item in multiworld.itempool
        if item.player == world.player and item.name in candidates
        and item.name not in world.options.non_local_items.value and not starts.get(item.name)
    }
    if not eligible or not eligible <= planned:
        return frozenset()
    private = eligible - item_link_touched_names(multiworld, world.player)
    # Preserve AP's sampled alternatives and its opening-state selectors. AP
    # resolves early checks from the reachable placeholder state; it must
    # never need a post-link fallback if the fixed whitelist is insufficient.
    demand = 0
    fixed_destinations = set()
    has_dynamic_destinations = False
    for block in multiworld.plando_item_blocks.get(world.player, ()):
        if not block.from_pool:
            continue
        private_demand = min(block.count["max"], sum(name in private for name in block.items))
        if private_demand <= 0:
            continue
        demand += private_demand
        if {"early_locations", "non_early_locations"}.intersection(block.locations):
            has_dynamic_destinations = True
        else:
            fixed_destinations.update(block.resolved_locations)
    # Each fixed check can hold only one placement, even across blocks. Use
    # Location objects to distinguish identical check names in different slots.
    # Stock AP resolves dynamic selectors later; keep their conservative bound.
    if not has_dynamic_destinations:
        demand = min(demand, len(fixed_destinations))
    return frozenset(private) if demand < len(private) else frozenset()
