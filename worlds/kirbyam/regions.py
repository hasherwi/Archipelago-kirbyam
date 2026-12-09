"""
Functions related to AP regions for Kirby & The Amazing Mirror
(see ./data/regions for region definitions)
"""
from typing import TYPE_CHECKING

from BaseClasses import ItemClassification, Region

from .data import LocationCategory, data
from .items import KirbyAmItem
from .locations import KirbyAmLocation, location_enabled
from .phone_return import phone_return

if TYPE_CHECKING:
    from . import KirbyAmWorld


_DEBUG_EVENT_PREFIX = "EVENT_DEBUG_"


def create_regions(world: "KirbyAmWorld") -> dict[str, Region]:
    """
    Create Regions from JSON, add event Locations, and connect Regions via exits.
    Returns a name -> Region mapping for convenience.
    """
    regions: dict[str, Region] = {}
    connections: list[tuple[str, str, str]] = []
    enable_minor_chests = bool(getattr(world, "ENABLE_MINOR_CHESTS", False))
    room_sanity = bool(world.options.room_sanity.value)

    # 1) Instantiate all regions, populate their real locations and event locations
    for region_name, region_data in data.regions.items():
        region = Region(region_name, world.player, world.multiworld)

        # Add fillable locations from JSON
        for loc_key in region_data.locations:
            loc_meta = data.locations[loc_key]
            if not location_enabled(loc_meta, room_sanity=room_sanity,
                                    minor_chests=enable_minor_chests):
                continue
            is_goal = loc_meta.category == LocationCategory.GOAL
            loc = KirbyAmLocation(
                world.player,
                loc_meta.label,
                None if is_goal else loc_meta.location_id,
                region,
                key=loc_key,
                default_item_code=loc_meta.default_item,
            )
            if is_goal:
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

        regions[region_name] = region
        world.multiworld.regions.append(region)

        # Collect region exits (supporting multiple parallel physical portals when transition rando is active)
        if world.options.room_transition_randomization.value:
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
                    connections.append((f"{region_name} -> {region_exit}", region_name, region_exit))
        else:
            for region_exit in region_data.exits:
                connections.append((f"{region_name} -> {region_exit}", region_name, region_exit))

    # 2) Connect regions (after all are created)
    for entrance_name, source_name, dest_name in connections:
        regions[source_name].connect(regions[dest_name], entrance_name)

    # Area First Visit checks follow physical room reachability, including
    # legitimate overland routes. Room-check sinks do not represent travel;
    # only their actual source compartments may lead to an area summary.
    for name, region in regions.items():
        if "/ROOM_" in name and not name.endswith("__ROOM_CHECK"):
            area = regions.get(name.split("/", 1)[0] + "/MAIN")
            if area is not None:
                region.connect(area, f"{name} -> {area.name}")

    # Native L is free movement once Kirby can settle as Normal. When room transition
    # randomization is enabled, withhold Phone L until after entrance randomization
    # so GER does not treat dead-end rooms as return hubs.
    if not world.options.room_transition_randomization.value:
        attach_phone_returns(world, regions)

    # 3) Add Menu region and start connection
    menu = Region("Menu", world.player, world.multiworld)
    regions["Menu"] = menu
    world.multiworld.regions.append(menu)

    start_region = regions.get("REGION_GAME_START")
    if start_region is not None:
        menu.connect(start_region, "Start Game")

    world._regions_by_name = regions
    return regions


def attach_phone_returns(world: "KirbyAmWorld", regions: dict[str, Region]) -> list:
    """Connect Phone L return edges back to Central Circle."""
    return_routes = phone_return()
    created = []
    dest_region = regions[return_routes.destination]
    for source in return_routes.sources:
        name = f"{source} -> Central Circle (Phone L)"
        src_region = regions[source]
        existing = next((ex for ex in src_region.exits if ex.name == name), None)
        if existing is not None:
            created.append(existing)
            continue
        created.append(src_region.connect(dest_region, name))
    return created


def detach_phone_returns(world: "KirbyAmWorld", regions: dict[str, Region]) -> None:
    """Remove Phone L return edges (used when rolling back failed ER attempts)."""
    return_routes = phone_return()
    dest_region = regions[return_routes.destination]
    names = {f"{source} -> Central Circle (Phone L)" for source in return_routes.sources}
    for source in return_routes.sources:
        src_region = regions[source]
        to_remove = [ex for ex in src_region.exits if ex.name in names]
        for ex in to_remove:
            src_region.exits.remove(ex)
            if ex in dest_region.entrances:
                dest_region.entrances.remove(ex)
            ex.parent_region = None
            ex.connected_region = None
