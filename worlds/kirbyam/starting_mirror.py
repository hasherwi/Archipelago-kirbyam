"""AP item and directed gate for the original Central Circle exit."""
from collections import Counter, deque
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import TYPE_CHECKING

from Options import OptionError

from .area_keys import area_key_entrance_area_ids
from .data import data
from .mirror_access_data import (
    STARTING_MIRROR_CATALOG_ITEM,
    STARTING_MIRROR_CONFIG,
    STARTING_MIRROR_EDGE,
    TUTORIAL_REWARD_LOCATION,
)

if TYPE_CHECKING:
    from BaseClasses import Location, MultiWorld, PlandoItemBlock
    from worlds.AutoWorld import World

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


def pool_start_counts(world: "World") -> dict[str, int]:
    return getattr(getattr(world.options, "start_inventory_from_pool", None), "value", {})


def pool_plando_requests(blocks: "Iterable[PlandoItemBlock]") -> set[str]:
    """Names any active from-pool block can request, regardless of warning mode."""
    return {name for block in blocks if block.from_pool and block.count["max"] > 0 for name in block.items}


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
    demand = sum(
        min(block.count["max"], sum(name in private for name in block.items))
        for block in multiworld.plando_item_blocks.get(world.player, ()) if block.from_pool
    )
    return frozenset(private) if demand < len(private) else frozenset()


# Pool-backed planned names paired with each owner's pool count before Item Link.
HubReservation = dict[str, int]


def capture_hub_plando(multiworld: "MultiWorld", player: int, hub_connections: AbstractSet[str]) -> HubReservation:
    names = pool_plando_requests(multiworld.plando_item_blocks.get(player, ())) & hub_connections
    if not names:
        return {}
    # Include unlinked names: stock plando can synthesize missing items even
    # without Item Link, and a late tutorial draw relies on the real pool.
    owned = Counter(item.name for item in multiworld.itempool if item.player == player and item.name in names)
    starts = pool_start_counts(multiworld.worlds[player])
    locked = Counter(
        location.item.name for location in multiworld.get_filled_locations()
        if location.address is not None and location.item is not None
        and location.item.player == player and location.item.name in names
    )
    return {name: locked[name] + max(0, owned[name] - starts.get(name, 0)) for name in names}


def _uncovered_partial_replacement(
    demand: Counter[tuple[int, str]],
    partial_rounds: list[tuple[int, set[tuple[int, str]]]],
) -> tuple[int, str] | None:
    """Match demanded private copies to stock AP's limited partial-round slots."""
    allocations: list[set[tuple[int, str]]] = [set() for _ in partial_rounds]
    for key, copies in sorted(demand.items()):
        for _ in range(copies):
            # Find a free slot, allowing an already assigned claim to move to
            # another group. One player can receive at most one copy per round.
            queue = deque([key])
            seen = {key}
            parents: dict[int, tuple[int, str]] = {}
            previous_group: dict[tuple[int, str], int] = {}
            while queue:
                claim = queue.popleft()
                for group, (slots, eligible) in enumerate(partial_rounds):
                    if claim not in eligible or claim in allocations[group] or group in parents:
                        continue
                    parents[group] = claim
                    if len(allocations[group]) < slots:
                        break
                    for assigned in sorted(allocations[group] - seen):
                        seen.add(assigned)
                        previous_group[assigned] = group
                        queue.append(assigned)
                else:
                    continue
                while True:
                    claim = parents[group]
                    allocations[group].add(claim)
                    if claim == key:
                        break
                    group = previous_group[claim]
                    allocations[group].remove(claim)
                break
            else:
                return key
    return None


def placed_and_pooled_item_count(multiworld: "MultiWorld", game: str) -> int:
    """Count real items by owner, without counting Item Link's event grants."""
    owners = set(multiworld.get_game_players(game))
    owners.update(group_id for group_id, group in multiworld.groups.items() if group["game"] == game)
    return sum(item.player in owners and item.code is not None for item in multiworld.itempool) + sum(
        location.address is not None and location.item is not None
        and location.item.code is not None and location.item.player in owners
        for location in multiworld.get_filled_locations()
    )


@dataclass(frozen=True)
class HubPlandoBaseline:
    item_count: int
    occupied: frozenset["Location"]


def capture_hub_plando_baseline(multiworld: "MultiWorld", game: str) -> HubPlandoBaseline:
    return HubPlandoBaseline(
        placed_and_pooled_item_count(multiworld, game), frozenset(multiworld.get_filled_locations()),
    )


def _proven_off_pool_items(multiworld: "MultiWorld", game: str,
                           baseline: HubPlandoBaseline) -> Counter[tuple[int, str]]:
    """Credit observed extra placements only when stock AP proves their source.

    Failed optional blocks leave no item. A new lock compatible with both
    block types is ambiguous unless a forced off-pool minimum proves at least
    one placement. Never infer provenance from a rolled target count.
    """
    actual = {
        location: (item.player, item.name)
        for location in multiworld.get_filled_locations()
        if location not in baseline.occupied and location.locked and location.address is not None
        and (item := location.item) is not None and item.code is not None
    }
    guaranteed: Counter[tuple[int, str]] = Counter()
    extra_targets: set[Location] = set()
    pool_targets: set[Location] = set()
    for player in multiworld.get_game_players(game):
        coded_names = multiworld.worlds[player].item_name_to_id
        for block in multiworld.plando_item_blocks.get(player, ()):
            counts = Counter(block.items)
            targets = pool_targets if block.from_pool else extra_targets
            targets.update(
                location for location in block.resolved_locations
                if (key := actual.get(location)) is not None and key[0] == player and key[1] in counts
            )
            if block.from_pool or block.force is not True:
                continue
            # AP would have aborted if it didn't place its minimum. The
            # other candidates cap how many of this name it could skip.
            for name, count in counts.items():
                if name in coded_names:
                    guaranteed[player, name] += max(0, block.count["min"] - (len(block.items) - count))
    exclusive = Counter(actual[location] for location in extra_targets - pool_targets)
    # Forced minima and exclusive observations may prove the same placement.
    return exclusive | guaranteed


def verify_linked_hub_plando(
    multiworld: "MultiWorld", reservations: dict[int, HubReservation], game: str, baseline: HubPlandoBaseline,
) -> None:
    """Reject private copies that AP could not have obtained from the pool.

    Item Link preserves its donated items as addressless events. Its refill
    can mint private copies, but only of the explicitly configured item and
    at most once per complete replacement round (plus a possible partial round).
    Count both placed and leftover copies: stock AP may mint a missing plando
    item even if it chose silent mode or couldn't place it.
    """
    if not reservations:
        return
    wanted = {(player, name) for player, counts in reservations.items() for name in counts}
    granted: Counter[tuple[int, str]] = Counter()
    full_replacements: Counter[tuple[int, str]] = Counter()
    partial_rounds: list[tuple[int, set[tuple[int, str]]]] = []
    donor_group: dict[tuple[int, str], str] = {}
    for group_id, group in multiworld.groups.items():
        grants = [
            location.item for location in multiworld.get_filled_locations(group_id)
            if location.address is None and location.parent_region is not None
            and location.parent_region.hint_text == "ItemLink" and location.item is not None
        ]
        per_player = Counter(item.player for item in grants)
        if not per_player:
            continue
        shared = next(iter(per_player.values()))
        added = len(grants) - shared
        for item in grants:
            key = (item.player, item.name)
            if key in wanted:
                granted[key] += 1
                donor_group[key] = group["name"]
        if not group.get("link_replacement", False):
            members = len(group["players"])
            if members:
                rounds, slots = divmod(added, members)
                eligible = {
                    (player, name) for player, name in group.get("replacement_items", {}).items()
                    if player in group["players"] and name is not None and (player, name) in wanted
                }
                for key in eligible:
                    full_replacements[key] += rounds
                if slots and eligible:
                    partial_rounds.append((slots, eligible))

    private = Counter((item.player, item.name) for item in multiworld.itempool
                      if (item.player, item.name) in wanted)
    for location in multiworld.get_filled_locations():
        item = location.item
        if location.address is not None and item is not None and (item.player, item.name) in wanted:
            private[item.player, item.name] += 1

    demand: Counter[tuple[int, str]] = Counter()
    explicit = _proven_off_pool_items(multiworld, game, baseline)
    for player, initial in reservations.items():
        for name, count in sorted(initial.items()):
            key = (player, name)
            guaranteed = count - granted[key] + full_replacements[key] + explicit[key]
            if private[key] > guaranteed:
                demand[key] = private[key] - guaranteed

    missing = _uncovered_partial_replacement(demand, partial_rounds)
    if missing is None and demand:
        # A feasible allocation above is not proof AP selected that owner in
        # a partial round. Replacements conserve the combined real item total;
        # synthesized from-pool items raise it. Credit only verified extras.
        extra = placed_and_pooled_item_count(multiworld, game) - baseline.item_count - explicit.total()
        if extra > 0:
            raise OptionError(
                f"{game}: Item Link and from-pool plando left {extra} unexpected item(s) after "
                "partial replacements. Ensure every pool-backed plando item remains private, "
                "or exclude the planned items from Item Link. Use distinct targets for optional "
                "off-pool plans so their placements can be verified."
            )
    if missing is not None:
        player, name = missing
        label = f"{multiworld.get_player_name(player)} (P{player})"
        if group_name := donor_group.get(missing):
            raise OptionError(
                f"{label}: Item Link {group_name!r} would take {name!r} needed by from-pool plando. "
                f"Add {name!r} to the exclude list for Item Link {group_name!r}. "
                "Use distinct targets for optional off-pool plans if both plan types use this item."
            )
        raise OptionError(f"{label}: from-pool plando needs another private copy of {name!r}.")
