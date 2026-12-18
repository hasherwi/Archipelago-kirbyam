"""worlds/kirbyam/locations.py

Kirby & The Amazing Mirror location definitions.

AP location IDs, categories, and ROM/RAM metadata come from ``worlds/kirbyam/data.py``
(loading ``data/locations.json`` plus RoomSanity rooms from ``data/regions/rooms.json``).
"""

from __future__ import annotations

from BaseClasses import Location, Region

from .data import LocationCategory, LocationData, data


def location_enabled(
    location: LocationData,
    *,
    room_sanity: bool,
    minor_chests: bool,
    item_sanity: bool = False,
    miniboss_checks: bool = False,
) -> bool:
    """Whether this catalog entry participates in the generated location graph."""
    if location.category == LocationCategory.MINOR_CHEST:
        # Historical collection-item rows without physical sources stay dormant.
        return minor_chests and location.source_rom_offset is not None
    if location.category == LocationCategory.ROOM_SANITY:
        return room_sanity or "CoreLandmark" in location.tags
    if location.category == LocationCategory.GROUND_ITEM:
        return item_sanity
    if location.category == LocationCategory.MINIBOSS_DEFEAT:
        return miniboss_checks
    return True


class KirbyAmLocation(Location):
    """Archipelago Location subclass carrying the catalog key and vanilla item ID."""

    game: str = "Kirby & The Amazing Mirror"

    # Convenience fields used by KirbyAmWorld.create_items()
    key: str | None
    default_item_code: int | None

    def __init__(
        self,
        player: int,
        name: str,
        address: int | None,
        parent: Region | None = None,
        *,
        key: str | None = None,
        default_item_code: int | None = None,
    ) -> None:
        super().__init__(player, name, address, parent)
        self.key = key
        self.default_item_code = default_item_code


def create_location_label_to_id_map() -> dict[str, int]:
    """Map datapackage-visible location labels -> AP location id."""
    label_to_id_map: dict[str, int] = {}
    for loc in data.locations.values():
        if loc.category == LocationCategory.GOAL:
            continue
        label_to_id_map[loc.label] = loc.location_id
    return label_to_id_map
