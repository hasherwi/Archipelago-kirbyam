"""
Functions related to AP regions for Kirby & The Amazing Mirror
(see ./data/regions for region definitions)
"""
from typing import Any, TYPE_CHECKING

from BaseClasses import ItemClassification, Region

from .area_boss_goal import area_boss_dark_mind_mode
from .data import LocationCategory, data, format_entrance_label, format_region_label
from .items import KirbyAmItem
from .locations import KirbyAmLocation, location_enabled
from .phone_return import phone_return

if TYPE_CHECKING:
    from . import KirbyAmWorld


# Temporary debug events in region JSON are kept out of live multiworld graphs.
_DEBUG_EVENT_PREFIX = "EVENT_DEBUG_"


def _populate_region(
    world: "KirbyAmWorld",
    region: Region,
    region_data: Any,
    *,
    room_sanity: bool,
    enable_minor_chests: bool,
    item_sanity: bool,
    miniboss_checks: bool,
    bosses_are_events: bool,
) -> None:
    # Populate real checks before event locations so event source_check lookups always resolve.
    for loc_key in region_data.locations:
        loc_meta = data.locations[loc_key]
        if not location_enabled(
            loc_meta,
            room_sanity=room_sanity,
            minor_chests=enable_minor_chests,
            item_sanity=item_sanity,
            miniboss_checks=miniboss_checks,
        ):
            continue
        is_event_location = (
            loc_meta.category == LocationCategory.GOAL
            or (loc_meta.category == LocationCategory.BOSS_DEFEAT and bosses_are_events)
        )
        loc = KirbyAmLocation(
            world.player,
            loc_meta.label,
            None if is_event_location else loc_meta.location_id,
            region,
            key=loc_key,
            default_item_code=loc_meta.default_item,
        )
        if is_event_location:
            loc.place_locked_item(world.create_event(loc.name))
        region.locations.append(loc)

    for event_data in region_data.events:
        if event_data.name.startswith(_DEBUG_EVENT_PREFIX):
            continue
        loc = KirbyAmLocation(world.player, event_data.name, None, region)
        loc.place_locked_item(
            KirbyAmItem(event_data.name, ItemClassification.progression, None, world.player)
        )
        if event_data.source_check is not None:
            source = next(check for check in region.locations if check.key == event_data.source_check)
            # Share the final rule, including overlays attached after region creation.
            # The check and its event already have the same physical parent.
            loc.access_rule = lambda state, check=source: check.access_rule(state)
        region.locations.append(loc)


def create_regions(world: "KirbyAmWorld") -> dict[str, Region]:
    """Build AP regions, exits, checks, events, and synthetic travel connections.

    Populates regions from JSON (converting ``BOSS_DEFEAT`` checks into locked
    events when ``area_boss_dark_mind_mode`` is active), connects authored exits,
    adds synthetic ``/ROOM_* -> /MAIN`` edges for Area First Visit tracking,
    attaches Phone ``L`` return edges to Central Circle, and links ``Menu -> Tutorial``.
    """
    regions: dict[str, Region] = {}
    regions_by_key: dict[str, Region] = {}
    connections: list[tuple[str, str, str]] = []
    enable_minor_chests = bool(getattr(world, "ENABLE_MINOR_CHESTS", False))
    room_sanity = bool(world.options.room_sanity.value)
    item_sanity = bool(getattr(getattr(world.options, "item_sanity", None), "value", False))
    miniboss_checks = bool(getattr(getattr(world.options, "miniboss_checks", None), "value", False))
    goal_value = getattr(getattr(world.options, "goal", None), "value", None)
    require_dark_mind = getattr(getattr(world.options, "require_dark_mind", None), "value", True)
    bosses_are_events = area_boss_dark_mind_mode(
        goal_value, True if require_dark_mind is None else bool(require_dark_mind)
    )

    # 1) Instantiate all regions, populate their real locations and event locations
    for region_name, region_data in data.regions.items():
        region_label = format_region_label(region_name)
        region = Region(region_label, world.player, world.multiworld)
        _populate_region(
            world,
            region,
            region_data,
            room_sanity=room_sanity,
            enable_minor_chests=enable_minor_chests,
            item_sanity=item_sanity,
            miniboss_checks=miniboss_checks,
            bosses_are_events=bosses_are_events,
        )
        regions[region_label] = region
        regions_by_key[region_name] = region
        world.multiworld.regions.append(region)

        room_rando_enabled = bool(
            getattr(getattr(world.options, "experimental_room_transition_randomization", None), "value", 0)
        )
        # Collect region exits (supporting multiple parallel physical portals when transition rando is active)
        if room_rando_enabled:
            from .room_randomizer import edge_portals_map, portal_entrance_name

            edge_map = edge_portals_map()
            for region_exit in region_data.exits:
                plist = edge_map.get((region_name, region_exit), ())
                if len(plist) > 1:
                    for p in plist:
                        connections.append(
                            (portal_entrance_name(region_name, region_exit, p.portal_id), region_name, region_exit)
                        )
                else:
                    connections.append((format_entrance_label(region_name, region_exit), region_name, region_exit))
        else:
            for region_exit in region_data.exits:
                connections.append((format_entrance_label(region_name, region_exit), region_name, region_exit))

    # 2) Connect regions (after all are created)
    for entrance_name, source_name, dest_name in connections:
        regions_by_key[source_name].connect(regions_by_key[dest_name], entrance_name)

    # Area First Visit checks follow physical room reachability, including
    # legitimate overland routes. Room-check sinks do not represent travel;
    # only their actual source compartments may lead to an area summary.
    for name, region in regions_by_key.items():
        if "/ROOM_" in name and not name.endswith("__ROOM_CHECK"):
            area = regions_by_key.get(name.split("/", 1)[0] + "/MAIN")
            if area is not None:
                region.connect(area, f"{region.name} -> {area.name}")

    world._regions_by_name = regions
    world._regions_by_key = regions_by_key
    world._region_key_by_name = {region.name: key for key, region in regions_by_key.items()}

    # Native L is free movement once Kirby can settle as Normal. It is not
    # a summon, an ability-carry edge, or a replacement for a physical exit.
    # When room transition randomization is enabled, withhold Phone L until after
    # entrance randomization so GER does not treat dead-end rooms as return hubs.
    if not bool(getattr(getattr(world.options, "experimental_room_transition_randomization", None), "value", 0)):
        attach_phone_returns(world, regions_by_key)

    # 3) Add Menu region and start connection
    menu = Region("Menu", world.player, world.multiworld)
    regions["Menu"] = menu
    world.multiworld.regions.append(menu)

    start_region = regions_by_key.get("REGION_GAME_START")
    if start_region is not None:
        menu.connect(start_region, "Start Game")

    return regions


def _resolve_region_by_key(world: "KirbyAmWorld", regions: dict[str, Region], key: str) -> Region:
    by_key = getattr(world, "_regions_by_key", None)
    if isinstance(by_key, dict) and key in by_key:
        return by_key[key]
    if key in regions:
        return regions[key]
    return regions[format_region_label(key)]


def attach_phone_returns(world: "KirbyAmWorld", regions: dict[str, Region]) -> list:
    """Connect Phone L return edges back to Central Circle."""
    return_routes = phone_return()
    created = []
    dest_region = _resolve_region_by_key(world, regions, return_routes.destination)
    for source in return_routes.sources:
        src_region = _resolve_region_by_key(world, regions, source)
        name = f"{src_region.name} -> Central Circle (Phone L)"
        existing = next((ex for ex in src_region.exits if ex.name == name), None)
        if existing is not None:
            created.append(existing)
            continue
        created.append(src_region.connect(dest_region, name))
    return created


def detach_phone_returns(world: "KirbyAmWorld", regions: dict[str, Region]) -> None:
    """Remove Phone L return edges (used when rolling back failed ER attempts)."""
    return_routes = phone_return()
    dest_region = _resolve_region_by_key(world, regions, return_routes.destination)
    for source in return_routes.sources:
        src_region = _resolve_region_by_key(world, regions, source)
        name = f"{src_region.name} -> Central Circle (Phone L)"
        to_remove = [ex for ex in src_region.exits if ex.name == name]
        for ex in to_remove:
            src_region.exits.remove(ex)
            if ex in dest_region.entrances:
                dest_region.entrances.remove(ex)
            ex.parent_region = None
            ex.connected_region = None
