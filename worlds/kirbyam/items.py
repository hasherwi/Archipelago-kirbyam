"""
Classes and functions related to AP items for Kirby & The Amazing Mirror
"""
from collections import Counter, deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

from BaseClasses import Item, ItemClassification
from Options import OptionError

from .data import data
from .enemy_ability_data import ABILITY_UNLOCK_ITEM_KEY_BY_NAME

if TYPE_CHECKING:
    from BaseClasses import Location, MultiWorld, PlandoItemBlock
    from Options import PlandoItem
    from worlds.AutoWorld import World

    from . import KirbyAmWorld


def _resolve_ability_unlock_ids(bindings: dict[str, str]) -> dict[str, int]:
    """Bind the authored ability/item relationship to the public AP item catalog."""
    by_name: dict[str, int] = {}
    for ability, item_key in bindings.items():
        item_id = data.item_key_to_id.get(item_key)
        if item_id is None or "Abilities" not in data.items[item_id].tags:
            raise ValueError(f"Invalid Kirby unlock item for {ability}: {item_key}")
        by_name[ability] = item_id
    ability_ids = {item_id for item_id, item in data.items.items() if "Abilities" in item.tags}
    if set(by_name.values()) != ability_ids or len(by_name) != len(ability_ids):
        raise ValueError("Kirby ability unlock items must bind each Ability item exactly once")
    return by_name


ABILITY_UNLOCK_ITEM_ID_BY_NAME = _resolve_ability_unlock_ids(ABILITY_UNLOCK_ITEM_KEY_BY_NAME)
ABILITY_UNLOCK_NAME_BY_ITEM_ID = {item_id: name for name, item_id in ABILITY_UNLOCK_ITEM_ID_BY_NAME.items()}
ABILITY_UNLOCK_ITEM_LABEL_BY_NAME = {name: data.items[item_id].label
                                     for name, item_id in ABILITY_UNLOCK_ITEM_ID_BY_NAME.items()}


class KirbyAmItem(Item):
    """Archipelago Item subclass carrying catalog ``tags`` and pool-refill tracking."""

    game: str = "Kirby & The Amazing Mirror"
    tags: frozenset[str]
    random_pool_refill: bool = False

    def __init__(self, name: str, classification: ItemClassification, code: int | None, player: int) -> None:
        super().__init__(name, classification, code, player)

        if code is None:
            self.tags = frozenset(["Event"])
        else:
            # data.items is keyed by the final AP item id (code).
            self.tags = data.items[code].tags


def create_item_label_to_code_map() -> dict[str, int]:
    """
    Creates a map from item labels to their AP item id (code)
    """
    label_to_code_map: dict[str, int] = {}
    for item_id, attributes in data.items.items():
        label_to_code_map[attributes.label] = item_id

    return label_to_code_map


def get_item_classification(item_code: int) -> ItemClassification:
    """
    Returns the item classification for a given AP item id (code)
    """
    return data.items[item_code].classification


def pool_start_counts(world: "World") -> dict[str, int]:
    """Return configured ``start_inventory_from_pool`` item counts for *world*."""
    return getattr(getattr(world.options, "start_inventory_from_pool", None), "value", {})


# 3-stage plando & Item Link accounting:
# 1) stage_generate_basic calls capture_pool_plando and capture_pool_plando_baseline
#    before Item Link mutates pools;
# 2) stage_pre_fill runs _proven_off_pool_items (bipartite capacity matching via
#    unmatched_placement_claims) and verify_pool_plando against that baseline.
def raw_pool_plando_requests(blocks: "Iterable[PlandoItem]") -> set[str]:
    """Possible pool requests before AP has resolved target locations or counts."""
    names: set[str] = set()
    for block in blocks:
        # A raw scalar 0 (including False) tells AP to infer the count. An
        # explicit range capped at zero cannot request anything.
        if not block.from_pool or (isinstance(block.count, dict) and block.count.get("max") == 0):
            continue
        if isinstance(block.items, dict):
            names.update(name for name, quantity in block.items.items() if quantity > 0)
        else:
            names.update(block.items)
    return names


def pool_plando_requests(blocks: "Iterable[PlandoItemBlock]") -> set[str]:
    """Names any active from-pool block can request, regardless of warning mode."""
    return {name for block in blocks if block.from_pool and block.count["max"] > 0 for name in block.items}


# Pool-backed planned names paired with each owner's pool count before Item Link.
PoolPlandoCounts = dict[str, int]


def capture_pool_plando(world: "KirbyAmWorld", planned: set[str]) -> PoolPlandoCounts:
    """Snapshot coded plans, including names that AP might otherwise synthesize."""
    multiworld, player = world.multiworld, world.player
    names = planned & world.item_name_to_id.keys()
    if not names:
        return {}
    # Include unlinked names: stock plando can synthesize missing items even
    # without Item Link, and a late tutorial draw relies on the real pool.
    owned = Counter(item.name for item in multiworld.itempool if item.player == player and item.name in names)
    starts = pool_start_counts(world)
    locked = Counter(
        location.item.name for location in multiworld.get_filled_locations()
        if location.address is not None and location.item is not None
        and location.item.player == player and location.item.name in names
    )
    return {name: locked[name] + max(0, owned[name] - starts.get(name, 0)) for name in names}


_Claim = TypeVar("_Claim", int, tuple[int, str])


def unmatched_placement_claims(
    demand: Counter[_Claim],
    capacity: list[tuple[int, set[_Claim]]],
) -> Counter[_Claim]:
    """Match *demand* claims against *capacity* ``[(slot_count, eligible_claims)]``.

    Uses BFS augmenting paths so a distinct claim occupies at most one slot in
    any capacity group; returns a ``Counter`` of unplaceable claim counts.
    """
    allocations: list[set[_Claim]] = [set() for _ in capacity]
    unmatched: Counter[_Claim] = Counter()
    for key, copies in sorted(demand.items()):
        for _ in range(copies):
            # Find a free slot, allowing an already assigned claim to move to another group.
            queue = deque([key])
            seen = {key}
            parents: dict[int, _Claim] = {}
            previous_group: dict[_Claim, int] = {}
            while queue:
                claim = queue.popleft()
                for group, (slots, eligible) in enumerate(capacity):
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
                unmatched[key] += 1
    return unmatched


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
class PoolPlandoBaseline:
    """Pre-Item-Link snapshot used to detect synthesized or displaced plando items."""

    item_count: int
    occupied: frozenset["Location"]
    existing_items: tuple[KirbyAmItem, ...]


def capture_pool_plando_baseline(multiworld: "MultiWorld", game: str) -> PoolPlandoBaseline:
    """Capture baseline item counts, filled locations, and live item identity references."""
    filled = frozenset(multiworld.get_filled_locations())
    # Hold references: AP can remove items during Link or pooled starts, and
    # their identities must not be reused by newly created plando items.
    existing = (*multiworld.itempool, *(location.item for location in filled))
    items = tuple(item for item in existing if isinstance(item, KirbyAmItem))
    return PoolPlandoBaseline(placed_and_pooled_item_count(multiworld, game), filled, items)


def _unmatched_plando_claims(
    claims: Counter[tuple[int, str]],
    targets: list[set["Location"]],
    observed: dict["Location", tuple[int, str]],
    available: set["Location"],
) -> Counter[tuple[int, str]]:
    """Match each observed physical lock at most once across plan blocks."""
    eligible: dict[Location, set[tuple[int, str]]] = {}
    for index, compatible in enumerate(targets):
        for location in compatible & available:
            key = (index, observed[location][1])
            if claims[key] > 0:
                eligible.setdefault(location, set()).add(key)
    return unmatched_placement_claims(claims, [(1, eligible[location]) for location in sorted(eligible)])


@dataclass(frozen=True)
class _PoolPlandoBlock:
    target: int
    offered: Counter[str]
    locations: set["Location"]


def _max_optional_pool_locks(
    blocks: list[_PoolPlandoBlock],
    observed: dict["Location", tuple[int, str]],
    required: set["Location"],
    optional: set["Location"],
) -> int:
    """Upper bound optional pooled locks after explaining known real pool objects."""
    source, sink = 0, 1
    residual: list[dict[int, int]] = [{}, {}]

    def node() -> int:
        residual.append({})
        return len(residual) - 1

    def edge(start: int, end: int, capacity: int) -> None:
        residual[start][end] = capacity
        residual[end][start] = 0

    # Each lock is distinct, each block/name has its offered multiplicity,
    # and all its names share the same rolled target capacity.
    lock_nodes = {location: node() for location in sorted(required | optional)}
    for block in blocks:
        compatible = sorted(block.locations & lock_nodes.keys())
        if not compatible:
            continue
        block_node = node()
        edge(block_node, sink, block.target)
        names: dict[str, int] = {}
        for location in compatible:
            name = observed[location][1]
            if name not in names:
                names[name] = node()
                edge(names[name], block_node, block.offered[name])
            edge(lock_nodes[location], names[name], 1)

    def augment(locations: set["Location"]) -> int:
        for location in sorted(locations):
            edge(source, lock_nodes[location], 1)
        matched = 0
        while True:
            parents = {source: source}
            queue = deque([source])
            while queue and sink not in parents:
                current = queue.popleft()
                for destination, capacity in residual[current].items():
                    if capacity and destination not in parents:
                        parents[destination] = current
                        queue.append(destination)
            if sink not in parents:
                return matched
            current = sink
            while current != source:
                previous = parents[current]
                residual[previous][current] -= 1
                residual[current][previous] += 1
                current = previous
            matched += 1

    # Saturate observed real locks first. The optional search can reassign
    # their downstream paths but cannot undo the saturated source edges.
    if augment(required) != len(required):
        return len(optional)  # No new provenance claim if this model cannot explain the required locks.
    return augment(optional)


def _proven_off_pool_items(multiworld: "MultiWorld", game: str,
                           baseline: PoolPlandoBaseline, original_ids: set[int]) -> Counter[tuple[int, str]]:
    """Credit observed extra placements only when stock AP proves their source.

    Failed optional blocks leave no item. A new lock compatible with both
    block types is ambiguous unless a forced off-pool minimum or the limit
    on pooled placements proves an extra. A rolled target is only a ceiling.
    """
    actual: dict[Location, tuple[int, str]] = {}
    real_pool_locations: set[Location] = set()
    for location in multiworld.get_filled_locations():
        item = location.item
        if (location in baseline.occupied or not location.locked or location.address is None
                or not isinstance(item, KirbyAmItem) or item.code is None):
            continue
        actual[location] = (item.player, item.name)
        # Off-pool plans use create_item(), so they cannot create either
        # an existing object or an item built by the separate refill hook.
        if id(item) in original_ids or item.random_pool_refill:
            real_pool_locations.add(location)

    pool_blocks: dict[int, list[_PoolPlandoBlock]] = {}
    minima: Counter[tuple[int, str]] = Counter()
    forced_blocks: list[tuple[int, set[Location]]] = []
    extra_targets: set[Location] = set()
    pool_targets: set[Location] = set()
    for player in multiworld.get_game_players(game):
        coded_names = multiworld.worlds[player].item_name_to_id
        for block in multiworld.plando_item_blocks.get(player, ()):
            target = block.count["target"]
            if not target:
                continue
            counts = Counter(block.items)
            compatible = {
                location for location in block.resolved_locations
                if (key := actual.get(location)) is not None and key[0] == player and key[1] in counts
            }
            if block.from_pool:
                pool_targets.update(compatible)
                if compatible:
                    pool_blocks.setdefault(player, []).append(_PoolPlandoBlock(target, counts, compatible))
                continue
            compatible.difference_update(real_pool_locations)
            extra_targets.update(compatible)
            if block.force is not True:
                continue
            # AP would have aborted if it didn't place its minimum. Only
            # observed compatible locks can satisfy it, up to the name counts
            # allowed by the block, even when the plan offers several names.
            observed = Counter(actual[location][1] for location in compatible) & counts
            index = len(forced_blocks)
            forced_blocks.append((player, compatible))
            observed_total = observed.total()
            for name, copies in observed.items():
                minimum = block.count["min"] - (observed_total - copies)
                if name in coded_names and minimum > 0:
                    minima[index, name] = minimum

    exclusive = extra_targets - pool_targets
    exclusive_counts = Counter(actual[location] for location in exclusive)
    proven = exclusive_counts.copy()
    if minima and exclusive:
        # To avoid crediting the same lock twice, maximize the possible overlap
        # between forced minima and exclusive locks in their own target sets.
        minima = _unmatched_plando_claims(minima, [targets for _, targets in forced_blocks], actual, exclusive)
    for (index, name), quantity in minima.items():
        player, _ = forced_blocks[index]
        proven[player, name] += quantity

    # Real locks for every name consume the same block budgets. For each
    # ambiguous name, maximize only its possible pooled placements; anything
    # left over must have come from an off-pool block.
    required_pool: dict[int, set[Location]] = {}
    for location in pool_targets & real_pool_locations:
        required_pool.setdefault(actual[location][0], set()).add(location)
    ambiguous: dict[tuple[int, str], set[Location]] = {}
    for location in extra_targets & pool_targets:
        ambiguous.setdefault(actual[location], set()).add(location)
    for key, locations in ambiguous.items():
        player, _ = key
        max_pooled = _max_optional_pool_locks(pool_blocks[player], actual, required_pool.get(player, set()), locations)
        exclusive_counts[key] += len(locations) - max_pooled
    # Both independent proofs can account for the same placement.
    return proven | exclusive_counts


def verify_pool_plando(
    multiworld: "MultiWorld", reservations: dict[int, PoolPlandoCounts], game: str, baseline: PoolPlandoBaseline,
) -> None:
    """Reject private copies that AP could not have obtained from the pool.

    Item Link preserves its donated items as addressless events. Its refill
    can mint random filler or explicitly configured private copies. Observe
    surviving random filler objects; configured copies have a per-round limit.
    Count both placed and leftover copies: stock AP may mint a missing plando
    item even if it chose silent mode or couldn't place it.
    """
    if not reservations:
        return
    wanted = {(player, name) for player, counts in reservations.items() for name in counts}
    granted: Counter[tuple[int, str]] = Counter()
    random_refills: Counter[tuple[int, str]] = Counter()
    original_ids = {id(item) for item in baseline.existing_items}

    def count_random_refill(item: Item) -> None:
        # Unused partial-round candidates are never attached to this world.
        if (isinstance(item, KirbyAmItem) and item.random_pool_refill and id(item) not in original_ids
                and (key := (item.player, item.name)) in wanted):
            random_refills[key] += 1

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
                count_random_refill(item)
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

    private: Counter[tuple[int, str]] = Counter()
    for item in multiworld.itempool:
        if (key := (item.player, item.name)) in wanted:
            private[key] += 1
            count_random_refill(item)
    for location in multiworld.get_filled_locations():
        item = location.item
        if location.address is not None and item is not None and (item.player, item.name) in wanted:
            private[item.player, item.name] += 1
            count_random_refill(item)

    demand: Counter[tuple[int, str]] = Counter()
    explicit = _proven_off_pool_items(multiworld, game, baseline, original_ids)
    for player, initial in reservations.items():
        for name, count in sorted(initial.items()):
            key = (player, name)
            guaranteed = count - granted[key] + full_replacements[key] + random_refills[key] + explicit[key]
            if private[key] > guaranteed:
                demand[key] = private[key] - guaranteed

    missing = min(unmatched_placement_claims(demand, partial_rounds), default=None)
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
