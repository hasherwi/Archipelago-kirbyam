"""AP item and directed gate for the original Central Circle exit."""
from collections import Counter, defaultdict
from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING

from .area_keys import area_key_entrance_area_ids
from .data import data, format_entrance_key, format_entrance_label
from .items import pool_start_counts, unmatched_placement_claims
from .mirror_access_data import (
    STARTING_MIRROR_CATALOG_ITEM,
    STARTING_MIRROR_CONFIG,
    STARTING_MIRROR_EDGE,
    TUTORIAL_REWARD_LOCATION,
)

if TYPE_CHECKING:
    from BaseClasses import Location, MultiWorld

    from . import KirbyAmWorld

CENTRAL_CIRCLE = STARTING_MIRROR_CONFIG["from_region"]
STARTING_MIRROR_ENTRANCE = format_entrance_key(STARTING_MIRROR_EDGE)
STARTING_MIRROR_ITEM = STARTING_MIRROR_CATALOG_ITEM.label
STARTING_MIRROR_ITEM_ID = STARTING_MIRROR_CATALOG_ITEM.item_id
STARTING_MIRROR_MASK_BIT = STARTING_MIRROR_CONFIG["native_unlock_bit"]
TUTORIAL_WORLD_MAP_KEY = TUTORIAL_REWARD_LOCATION.name
TUTORIAL_WORLD_MAP_NAME = TUTORIAL_REWARD_LOCATION.label


def random_starting_mirror_enabled(world: "KirbyAmWorld") -> bool:
    """Return True when random_starting_mirror is enabled on *world*."""
    option = getattr(world.options, "random_starting_mirror", False)
    return bool(getattr(option, "value", option))


def starting_mirror_candidates(area_keys_enabled: bool, *, hub_mirrors_shuffled: bool = False) -> dict[str, str]:
    """Map eligible rewards to the entrances they open, in stable item order.

    A connection needing an Area Key is not an immediate tutorial exit when
    keys are enabled. When hub mirrors themselves are randomized under Area Keys,
    only the fixed Central Circle exit to Room 1-01 is guaranteed to remain in
    Rainbow Route before ER runs.
    """
    candidates = {STARTING_MIRROR_ITEM: STARTING_MIRROR_ENTRANCE}
    if area_keys_enabled and hub_mirrors_shuffled:
        return candidates
    keyed_edges = area_key_entrance_area_ids() if area_keys_enabled else {}
    for target, rule in data.regions[CENTRAL_CIRCLE].exit_requirements.items():
        edge = format_entrance_label(CENTRAL_CIRCLE, target)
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
    """Return unlinked candidate names safe to defer into AP's pre-link early draw.

    When at least one private (non-ItemLink) candidate survives pool plando
    demand without requiring a fallback, AP's early-location placement can draw
    from that whitelist rather than pre-committing a fixed reward before links
    resolve. Returns an empty set if deferral is unsafe.
    """
    multiworld = world.multiworld
    starts = pool_start_counts(world)
    opts = getattr(world, "options", None)
    hub_mirrors_shuffled = (
        bool(getattr(getattr(opts, "experimental_room_transition_randomization", None), "value", 0))
        and bool(getattr(getattr(opts, "experimental_room_transition_hub_mirrors", None), "value", False))
    )
    candidates = starting_mirror_candidates(
        world._area_keys_enabled(),
        hub_mirrors_shuffled=hub_mirrors_shuffled,
    )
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
    fixed_claims: Counter[int] = Counter()
    fixed_destinations: dict[Location, set[int]] = defaultdict(set)
    dynamic_demand = 0
    for index, block in enumerate(multiworld.plando_item_blocks.get(world.player, ())):
        if not block.from_pool:
            continue
        private_demand = min(block.count["max"], sum(name in private for name in block.items))
        if private_demand <= 0:
            continue
        if {"early_locations", "non_early_locations"}.intersection(block.locations):
            # AP does not resolve these selectors until after this stage.
            dynamic_demand += private_demand
            continue
        fixed_claims[index] = private_demand
        for location in block.resolved_locations:
            fixed_destinations[location].add(index)

    # A block can consume only its own targets, and a check can hold only one
    # placement. Distinct slots' checks remain distinct Location objects.
    demand = dynamic_demand + fixed_claims.total()
    if not dynamic_demand:
        unplaced = unmatched_placement_claims(
            fixed_claims, [(1, fixed_destinations[location]) for location in sorted(fixed_destinations)],
        )
        demand -= unplaced.total()
    return frozenset(private) if demand < len(private) else frozenset()
