"""AP item and directed gate for the original Central Circle exit."""
from collections import Counter
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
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
    from BaseClasses import Group, MultiWorld, PlandoItemBlock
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


def pool_plando_requests(blocks: Iterable["PlandoItemBlock"], *, forced_only: bool = False) -> Counter[str]:
    """Count each item that a parsed, active from-pool plan can request."""
    requests: Counter[str] = Counter()
    for block in blocks:
        if block.from_pool and block.count["max"] > 0 and (not forced_only or block.force is True):
            for name, count in Counter(block.items).items():
                requests[name] += min(count, block.count["max"])
    return requests


def _hub_plando_link_error(multiworld: "MultiWorld", player: int, name: str, group: "Group") -> OptionError:
    return OptionError(
        f"{multiworld.get_player_name(player)} (P{player}): Item Link {group['name']!r} would take "
        f"{name!r} needed by forced from-pool plando. Add {name!r} to "
        f"the exclude list for Item Link {group['name']!r}."
    )


# For each planned name: (private copies before links, possible plando demand).
HubReservation = dict[str, tuple[int, int]]


def validate_hub_link_plando(
    multiworld: "MultiWorld", game: str, hub_connections: AbstractSet[str],
) -> dict[int, HubReservation]:
    """Preflight independent links; retain counts to check overlapping groups against AP's actual grants.

    AP resolves include/exclude selectors and skip_if_solo before this stage.
    Later links with overlapping membership can gain arbitrary replacement items
    from earlier ones. Do not try to copy AP's random replacement logic.
    """
    groups = [
        (group, names) for group in multiworld.groups.values()
        if group["game"] == game and (names := group.get("item_pool"))
    ]
    pool_names = set().union(*(names for _, names in groups))
    link_names = pool_names & hub_connections
    if not link_names:
        return {}
    requests = {
        player: {name: count for name, count in pool_plando_requests(
            multiworld.plando_item_blocks.get(player, ()), forced_only=True
        ).items() if name in link_names}
        for player in multiworld.get_game_players(game)
    }
    if not any(requests.values()):
        return {}

    # AP omits group members with no copies of any selected item, so roster
    # accounting includes more than the Hub Connections we diagnose here.
    owned = {player: Counter[str]() for player in requests}
    for item in multiworld.itempool:
        if item.player in owned and item.name in pool_names:
            owned[item.player][item.name] += 1
    # No Kirby YAML option exposes pooled starts. If AP supplies them anyway,
    # generated filler can alter membership, so defer those groups as well.
    earlier_members = set()
    for world in multiworld.get_game_worlds(game):
        starts = pool_start_counts(world)
        if starts:
            owned[world.player].subtract(starts)
            earlier_members.add(world.player)

    overlap = False
    for group, names in groups:
        if earlier_members & group["players"]:
            overlap = True
        else:
            players = [player for player in group["players"] if any(owned[player][name] > 0 for name in names)]
            if players:
                for name in sorted(names & link_names):
                    common = min(owned[player][name] for player in players)
                    if common > 0:
                        for player in sorted(players):
                            before = owned[player][name]
                            if before - common < min(before, requests[player].get(name, 0)):
                                raise _hub_plando_link_error(multiworld, player, name, group)
        earlier_members.update(group["players"])

    if overlap:
        return {
            player: {name: (max(0, owned[player][name]), count) for name, count in demand.items()}
            for player, demand in requests.items() if demand
        }
    return {}


def verify_linked_hub_plando(multiworld: "MultiWorld", reservations: dict[int, HubReservation]) -> None:
    """Check the original-copy reservation against stock AP's ItemLink event grants before fill."""
    if not reservations:
        return
    linked: Counter[tuple[int, str]] = Counter()
    for group_id, group in multiworld.groups.items():
        for location in multiworld.get_locations(group_id):
            item = location.item
            region = location.parent_region
            if item is None or location.address is not None or region is None or region.hint_text != "ItemLink":
                continue
            counts = reservations.get(item.player, {}).get(item.name)
            if counts is None:
                continue
            owned, needed = counts
            key = (item.player, item.name)
            linked[key] += 1
            if owned - linked[key] < needed:
                raise _hub_plando_link_error(multiworld, item.player, item.name, group)
