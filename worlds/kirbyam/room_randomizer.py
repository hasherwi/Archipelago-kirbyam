"""Room transition randomization core for Kirby & The Amazing Mirror."""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, TYPE_CHECKING

from BaseClasses import CollectionState, Entrance, EntranceType, Region
from entrance_rando import (
    ERPlacementState,
    EntranceRandomizationError,
    disconnect_entrance_for_randomization,
    randomize_entrances,
)

from .data import data, format_entrance_label, format_region_label, load_json_data
from .options import (
    RoomTransitionBosses,
    RoomTransitionRandomization,
)
from .starting_mirror import (
    CENTRAL_CIRCLE,
    STARTING_MIRROR_ENTRANCE,
    STARTING_MIRROR_ITEM,
    TUTORIAL_WORLD_MAP_NAME,
    starting_mirror_candidates,
)

if TYPE_CHECKING:
    from . import KirbyAmWorld

GROUP_TWO_WAY = 1
GROUP_ONE_WAY = 2
GROUP_BOSS = 3
GROUP_ONE_WAY_GATED = 4
GROUP_ONE_WAY_CARRY = 5

TARGET_GROUP_LOOKUP: dict[int, list[int]] = {
    GROUP_TWO_WAY: [GROUP_TWO_WAY],
    GROUP_ONE_WAY: [GROUP_ONE_WAY_CARRY, GROUP_ONE_WAY],
    GROUP_BOSS: [GROUP_BOSS],
    GROUP_ONE_WAY_GATED: [GROUP_ONE_WAY],
}


@lru_cache(maxsize=1)
def _carry_needed_one_way_target_regions() -> frozenset[str]:
    """Return regions that lead within a room to a reviewed traversal target."""
    from .dynamic_traversal import _effective_targets, region_native_room_map

    nat_map = region_native_room_map()
    target_regs = {str(row["region"]) for row in _effective_targets()}
    same_room_rev: dict[str, list[str]] = defaultdict(list)
    for src, rdef in data.regions.items():
        sr = nat_map.get(src)
        if sr is None:
            continue
        for dst in rdef.exits:
            if nat_map.get(dst) == sr:
                same_room_rev[dst].append(src)

    carry_regs = set(target_regs)
    q: deque[str] = deque(target_regs)
    while q:
        cur = q.popleft()
        for prev in same_room_rev.get(cur, ()):
            if prev not in carry_regs:
                carry_regs.add(prev)
                q.append(prev)
    return frozenset(carry_regs)


@lru_cache(maxsize=1)
def _post_er_gated_location_labels() -> frozenset[str]:
    """Return location labels gated by post-ER traversal/ability rules."""
    from .dynamic_traversal import _effective_targets

    return frozenset(
        data.locations[row["location"]].label
        for row in _effective_targets()
        if row.get("location") and row["location"] in data.locations
    )

# Mechanisms that are never shuffled regardless of user options.
ALWAYS_FIXED_MECHANISMS = frozenset({
    "central_exit",
    "fixed_special",
    "unmodeled_fixed",
    "goal_game_door",
    "auto_current",
    "wind_chute_entry",
    "wind_chute_exit",
})

SHUFFLEABLE_MECHANISMS = frozenset({
    "two_way_mirror",
    "one_way_mirror",
    "hub_mirror",
    "boss_door",
    "warp_star",
    "fuse_cannon",
})


@dataclass(frozen=True)
class PortalDef:
    """Immutable metadata for a single physical room transition portal."""

    portal_id: str
    kind: str
    mechanism: str
    source_native_room: int
    source_regions: tuple[str, ...]
    vanilla_dest_native_room: int
    vanilla_dest_region: str
    trigger_tiles: tuple[tuple[int, int], ...]
    vanilla_spawn_tiles: tuple[int, int]
    all_spawn_tiles: tuple[tuple[int, int], ...]
    object_position_pixels: tuple[int, int] | None
    object_slot_index: int | None
    collision_attribute: int | None
    transition_flags: int
    completion_entries: tuple[tuple[int, int, int], ...]
    safe_landing_tiles: tuple[int, int] | None
    is_two_way: bool
    reciprocal_portal_id: str | None
    human_label: str


@dataclass(frozen=True)
class RoomTransitionPlan:
    """Serialized and in-memory record of a randomized transition layout."""

    mode: str  # "coupled" or "uncoupled"
    coupled: bool
    hub_mirrors: bool
    bosses: str
    warp_stars: bool
    cannons: bool
    # Maps source_portal_id -> target_portal_id whose (vanilla_dest_native_room,
    # vanilla_dest_region, safe_landing_tiles) defines the new arrival.
    portal_assignments: dict[str, str]
    # Human-friendly / UT entrance pairings: (entrance_name, connected_region_name)
    entrance_pairs: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "mode": self.mode,
            "coupled": self.coupled,
            "hub_mirrors": self.hub_mirrors,
            "bosses": self.bosses,
            "warp_stars": self.warp_stars,
            "cannons": self.cannons,
            "portal_assignments": dict(sorted(self.portal_assignments.items())),
            "entrance_pairs": [[src, dst] for src, dst in self.entrance_pairs],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "RoomTransitionPlan":
        return cls(
            mode=str(raw["mode"]),
            coupled=bool(raw["coupled"]),
            hub_mirrors=bool(raw["hub_mirrors"]),
            bosses=str(raw["bosses"]),
            warp_stars=bool(raw["warp_stars"]),
            cannons=bool(raw["cannons"]),
            portal_assignments={str(k): str(v) for k, v in raw["portal_assignments"].items()},
            entrance_pairs=tuple((str(a), str(b)) for a, b in raw["entrance_pairs"]),
        )


@lru_cache(maxsize=1)
def load_transition_portals() -> tuple[PortalDef, ...]:
    raw = load_json_data("transition_portals.json")
    portals: list[PortalDef] = []
    for p in raw["portals"]:
        pos = p.get("object_position_pixels")
        safe = p.get("safe_landing_tiles")
        portals.append(
            PortalDef(
                portal_id=str(p["portal_id"]),
                kind=str(p["kind"]),
                mechanism=str(p["mechanism"]),
                source_native_room=int(p["source_native_room"]),
                source_regions=tuple(str(r) for r in p["source_regions"]),
                vanilla_dest_native_room=int(p["vanilla_dest_native_room"]),
                vanilla_dest_region=str(p["vanilla_dest_region"]),
                trigger_tiles=tuple((int(x), int(y)) for x, y in p["trigger_tiles"]),
                vanilla_spawn_tiles=(int(p["vanilla_spawn_tiles"][0]), int(p["vanilla_spawn_tiles"][1])),
                all_spawn_tiles=tuple((int(x), int(y)) for x, y in p["all_spawn_tiles"]),
                object_position_pixels=(int(pos[0]), int(pos[1])) if pos is not None else None,
                object_slot_index=int(p["object_slot_index"]) if p.get("object_slot_index") is not None else None,
                collision_attribute=(
                    int(p["collision_attribute"]) if p.get("collision_attribute") is not None else None
                ),
                transition_flags=int(p["transition_flags"]),
                completion_entries=tuple(
                    (int(a), int(b), int(c)) for a, b, c in p.get("completion_entries", [])
                ),
                safe_landing_tiles=(int(safe[0]), int(safe[1])) if safe is not None else None,
                is_two_way=bool(p["is_two_way"]),
                reciprocal_portal_id=(
                    str(p["reciprocal_portal_id"]) if p.get("reciprocal_portal_id") is not None else None
                ),
                human_label=str(p["human_label"]),
            )
        )
    return tuple(portals)


@lru_cache(maxsize=1)
def portals_by_id() -> dict[str, PortalDef]:
    return {p.portal_id: p for p in load_transition_portals()}


@lru_cache(maxsize=1)
def edge_portals_map() -> dict[tuple[str, str], tuple[PortalDef, ...]]:
    """Map (source_region, vanilla_dest_region) -> sorted PortalDefs sharing that AP edge."""
    grouped: dict[tuple[str, str], list[PortalDef]] = defaultdict(list)
    for p in load_transition_portals():
        if p.mechanism in ALWAYS_FIXED_MECHANISMS and p.mechanism == "goal_game_door":
            continue
        for src in p.source_regions:
            grouped[(src, p.vanilla_dest_region)].append(p)
    return {
        edge: tuple(sorted(plist, key=lambda item: item.portal_id))
        for edge, plist in grouped.items()
    }


def portal_entrance_name(src_region: str, dst_region: str, portal_id: str | None = None) -> str:
    """Return canonical AP Entrance name for a portal edge."""
    base = format_entrance_label(src_region, dst_region)
    plist = edge_portals_map().get((src_region, dst_region), ())
    if portal_id is None or len(plist) <= 1 or plist[0].portal_id == portal_id:
        return base
    return f"{base} [{portal_id}]"


def _resolve_region(
    regions: dict[str, Region],
    region_key: str,
    world: "KirbyAmWorld | None" = None,
) -> Region:
    """Resolve an internal region key or formatted label to its AP Region."""
    by_key = getattr(world, "_regions_by_key", None) if world is not None else None
    if isinstance(by_key, dict) and region_key in by_key:
        return by_key[region_key]
    by_name = getattr(world, "_regions_by_name", None) if world is not None else None
    formatted = format_region_label(region_key)
    if isinstance(by_name, dict):
        if region_key in by_name:
            return by_name[region_key]
        if formatted in by_name:
            return by_name[formatted]
    if region_key in regions:
        return regions[region_key]
    if formatted in regions:
        return regions[formatted]
    for region in regions.values():
        if region.name in (region_key, formatted):
            return region
    raise KeyError(region_key)


def _portal_pool_spec(
    portal: PortalDef,
    *,
    coupled: bool,
    hub_mirrors: bool,
    bosses_mode: int,
    warp_stars: bool,
    cannons: bool,
) -> tuple[EntranceType, int] | None:
    mech = portal.mechanism
    if mech in ALWAYS_FIXED_MECHANISMS or mech not in SHUFFLEABLE_MECHANISMS:
        return None
    if mech == "two_way_mirror":
        if coupled:
            return (EntranceType.TWO_WAY, GROUP_TWO_WAY)
        return (EntranceType.ONE_WAY, GROUP_ONE_WAY)
    if mech == "hub_mirror":
        if not hub_mirrors:
            return None
        if coupled:
            return (EntranceType.TWO_WAY, GROUP_TWO_WAY)
        return (EntranceType.ONE_WAY, GROUP_ONE_WAY)
    if mech == "one_way_mirror":
        return (EntranceType.ONE_WAY, GROUP_ONE_WAY)
    if mech == "warp_star":
        return (EntranceType.ONE_WAY, GROUP_ONE_WAY) if warp_stars else None
    if mech == "fuse_cannon":
        return (EntranceType.ONE_WAY, GROUP_ONE_WAY) if cannons else None
    if mech == "boss_door":
        if bosses_mode == RoomTransitionBosses.option_keep_with_lobby:
            return None
        if bosses_mode == RoomTransitionBosses.option_shuffle_bosses:
            return (EntranceType.ONE_WAY, GROUP_BOSS)
        if bosses_mode == RoomTransitionBosses.option_mix_one_way:
            return (EntranceType.ONE_WAY, GROUP_ONE_WAY)
    return None


@dataclass(frozen=True)
class _TargetMeta:
    arrival_portal_id: str
    dest_region_name: str


def _mode_and_boss_labels(world: "KirbyAmWorld") -> tuple[str, bool, str]:
    mode_val = world.options.experimental_room_transition_randomization.value
    if mode_val == RoomTransitionRandomization.option_coupled:
        mode_name = "coupled"
        coupled = True
    elif mode_val == RoomTransitionRandomization.option_uncoupled:
        mode_name = "uncoupled"
        coupled = False
    else:
        raise ValueError(f"Expected active experimental_room_transition_randomization mode, got {mode_val!r}")

    boss_val = world.options.experimental_room_transition_bosses.value
    boss_name = {
        RoomTransitionBosses.option_keep_with_lobby: "keep_with_lobby",
        RoomTransitionBosses.option_shuffle_bosses: "shuffle_bosses",
        RoomTransitionBosses.option_mix_one_way: "mix_one_way",
    }[boss_val]
    return mode_name, coupled, boss_name


def _reachable_region_names(regions: dict[str, Region]) -> set[str]:
    """Return AP region names reachable from Menu before ER disconnection."""
    from collections import deque

    menu = regions.get("Menu")
    if menu is None:
        return set(regions)
    seen = {menu}
    q = deque([menu])
    while q:
        reg = q.popleft()
        for ex in reg.exits:
            if ex.connected_region is not None and ex.connected_region not in seen:
                seen.add(ex.connected_region)
                q.append(ex.connected_region)
    return {r.name for r in seen}


def randomize_room_transitions(
    world: "KirbyAmWorld",
    regions: dict[str, Region],
) -> RoomTransitionPlan:
    """Disconnect eligible portals, run GER, and build the resulting RoomTransitionPlan."""
    mode_name, coupled, boss_name = _mode_and_boss_labels(world)
    hub_mirrors = bool(world.options.experimental_room_transition_hub_mirrors.value)
    boss_val = world.options.experimental_room_transition_bosses.value
    warp_stars = bool(world.options.experimental_room_transition_warp_stars.value)
    cannons = bool(world.options.experimental_room_transition_cannons.value)

    from .dynamic_traversal import _static_exit_item_table

    pby_id = portals_by_id()
    portals = load_transition_portals()
    reachable_names = _reachable_region_names(regions)
    static_edge_items = _static_exit_item_table()
    carry_regs = _carry_needed_one_way_target_regions()
    two_way_dest_regions: set[str] = set()
    for portal in portals:
        spec = _portal_pool_spec(
            portal,
            coupled=coupled,
            hub_mirrors=hub_mirrors,
            bosses_mode=boss_val,
            warp_stars=warp_stars,
            cannons=cannons,
        )
        if spec is not None and spec[1] == GROUP_TWO_WAY:
            two_way_dest_regions.add(portal.vanilla_dest_region)

    primary_exit_by_portal: dict[str, Entrance] = {}
    sibling_exits_by_primary: dict[Entrance, list[Entrance]] = {}
    exit_portal: dict[Entrance, PortalDef] = {}
    target_meta: dict[Entrance, _TargetMeta] = {}
    er_exits: list[Entrance] = []
    er_targets: list[Entrance] = []
    primary_exit_by_target: dict[Entrance, Entrance] = {}
    target_by_primary_exit: dict[Entrance, Entrance] = {}

    for portal in sorted(portals, key=lambda item: item.portal_id):
        pool = _portal_pool_spec(
            portal,
            coupled=coupled,
            hub_mirrors=hub_mirrors,
            bosses_mode=boss_val,
            warp_stars=warp_stars,
            cannons=cannons,
        )
        if pool is None:
            continue

        etype, group = pool
        if etype == EntranceType.TWO_WAY:
            assert portal.reciprocal_portal_id is not None
            rec_dest = pby_id[portal.reciprocal_portal_id].vanilla_dest_region
            ordered_sources = sorted(
                portal.source_regions,
                key=lambda name: (
                    name != rec_dest,
                    _resolve_region(regions, name, world).name not in reachable_names,
                    name,
                ),
            )
        else:
            ordered_sources = sorted(
                portal.source_regions,
                key=lambda name: (_resolve_region(regions, name, world).name not in reachable_names, name),
            )
        primary_src = ordered_sources[0]
        if etype == EntranceType.ONE_WAY and group == GROUP_ONE_WAY:
            edge_spec = static_edge_items.get((primary_src, portal.vanilla_dest_region), (frozenset(), None))
            exit_group = GROUP_ONE_WAY_GATED if (edge_spec is None or edge_spec[1] is not None) else GROUP_ONE_WAY
        else:
            exit_group = group

        primary_name = portal_entrance_name(primary_src, portal.vanilla_dest_region, portal.portal_id)
        primary_reg = _resolve_region(regions, primary_src, world)
        primary_exit = _find_exit(primary_reg, primary_name)
        primary_exit.randomization_type = etype
        primary_exit.randomization_group = exit_group

        siblings: list[Entrance] = []
        for sib_src in ordered_sources[1:]:
            sib_name = portal_entrance_name(sib_src, portal.vanilla_dest_region, portal.portal_id)
            sib_exit = _find_exit(_resolve_region(regions, sib_src, world), sib_name)
            sib_exit.randomization_type = etype
            sib_exit.randomization_group = exit_group
            # Disconnect sibling without creating an independent GER target
            assert sib_exit.connected_region is not None
            sib_exit.connected_region.entrances.remove(sib_exit)
            sib_exit.connected_region = None
            siblings.append(sib_exit)

        if etype == EntranceType.TWO_WAY:
            disconnect_entrance_for_randomization(primary_exit, target_group=group)
            target = next(
                e for e in primary_reg.entrances
                if e.parent_region is None and e.name == primary_exit.name
            )
            assert portal.reciprocal_portal_id is not None
            rec_portal = pby_id[portal.reciprocal_portal_id]
            target_meta[target] = _TargetMeta(
                arrival_portal_id=rec_portal.portal_id,
                dest_region_name=primary_src,
            )
        else:
            dest_reg = _resolve_region(regions, portal.vanilla_dest_region, world)
            one_way_name = f"TO_{portal.portal_id}"
            target_group = (
                GROUP_ONE_WAY_CARRY
                if (
                    group == GROUP_ONE_WAY
                    and portal.vanilla_dest_region in carry_regs
                    and portal.vanilla_dest_region not in two_way_dest_regions
                )
                else group
            )
            disconnect_entrance_for_randomization(
                primary_exit,
                target_group=target_group,
                one_way_target_name=one_way_name,
            )
            target = next(
                e for e in dest_reg.entrances
                if e.parent_region is None and e.name == one_way_name
            )
            target_meta[target] = _TargetMeta(
                arrival_portal_id=portal.portal_id,
                dest_region_name=portal.vanilla_dest_region,
            )

        primary_exit_by_portal[portal.portal_id] = primary_exit
        if siblings:
            sibling_exits_by_primary[primary_exit] = siblings
        exit_portal[primary_exit] = portal
        primary_exit_by_target[target] = primary_exit
        target_by_primary_exit[primary_exit] = target
        er_exits.append(primary_exit)
        er_targets.append(target)

    used_target_by_exit: dict[Entrance, Entrance] = {}
    _seed_sphere0_rainbow_route(
        world=world,
        regions=regions,
        coupled=coupled,
        hub_mirrors=hub_mirrors,
        primary_exit_by_portal=primary_exit_by_portal,
        sibling_exits_by_primary=sibling_exits_by_primary,
        primary_exit_by_target=primary_exit_by_target,
        target_by_primary_exit=target_by_primary_exit,
        target_meta=target_meta,
        used_target_by_exit=used_target_by_exit,
        er_exits=er_exits,
        er_targets=er_targets,
    )

    def on_connect(
        er_state: ERPlacementState,
        placed_exits: list[Entrance],
        paired_targets: list[Entrance],
    ) -> bool:
        changed = False
        # Record exit -> target pairs for arrival portal resolution.
        # ERPlacementState._connect_one_way pops target from target_region and connects exit -> target_region.
        # Notice for 2-way placements connect() appends [source_exit, reverse_exit] and
        # [target_entrance, reverse_entrance] in matching order!
        for p_exit, p_target in zip(placed_exits, paired_targets):
            used_target_by_exit[p_exit] = p_target
            sibs = sibling_exits_by_primary.get(p_exit)
            if sibs and p_exit.connected_region is not None:
                for sib in sibs:
                    if sib.connected_region is None:
                        sib.connect(p_exit.connected_region)
                        changed = True
        if changed:
            er_state.collection_state.stale[world.player] = True
        return changed

    active_target_groups = {t.randomization_group for t in er_targets}
    randomize_entrances(
        world,
        coupled=coupled,
        target_group_lookup={
            grp: [tg for tg in TARGET_GROUP_LOOKUP[grp] if tg in active_target_groups]
            for grp in sorted({e.randomization_group for e in er_exits})
        },
        preserve_group_order=True,
        er_targets=er_targets,
        exits=er_exits,
        on_connect=on_connect,
    )

    portal_assignments: dict[str, str] = {}
    entrance_pairs: list[tuple[str, str]] = []
    for portal_id, p_exit in sorted(primary_exit_by_portal.items()):
        assert p_exit.connected_region is not None, f"Exit {p_exit.name} left disconnected after GER"
        p_target = used_target_by_exit[p_exit]
        meta = target_meta[p_target]
        portal_assignments[portal_id] = meta.arrival_portal_id
        entrance_pairs.append((p_exit.name, p_exit.connected_region.name))
        for sib in sibling_exits_by_primary.get(p_exit, ()):
            assert sib.connected_region is not None
            entrance_pairs.append((sib.name, sib.connected_region.name))

    return RoomTransitionPlan(
        mode=mode_name,
        coupled=coupled,
        hub_mirrors=hub_mirrors,
        bosses=boss_name,
        warp_stars=warp_stars,
        cannons=cannons,
        portal_assignments=portal_assignments,
        entrance_pairs=tuple(sorted(entrance_pairs)),
    )


def apply_room_transition_plan(
    regions: dict[str, Region],
    plan: RoomTransitionPlan,
) -> None:
    """Apply a saved RoomTransitionPlan directly to the region graph (UT / replay)."""
    pby_id = portals_by_id()
    pair_dest_by_entrance = dict(plan.entrance_pairs)
    for src_portal_id, arrival_portal_id in plan.portal_assignments.items():
        src_portal = pby_id[src_portal_id]
        arrival_portal = pby_id[arrival_portal_id]
        for src_reg_name in src_portal.source_regions:
            ename = portal_entrance_name(src_reg_name, src_portal.vanilla_dest_region, src_portal_id)
            dest_name = pair_dest_by_entrance.get(ename, arrival_portal.vanilla_dest_region)
            dest_reg = _resolve_region(regions, dest_name)
            ex = _find_exit(_resolve_region(regions, src_reg_name), ename)
            if ex.connected_region is not dest_reg:
                if ex.connected_region is not None:
                    ex.connected_region.entrances.remove(ex)
                ex.connected_region = None
                ex.connect(dest_reg)


def _pre_connect_portal(
    exit_e: Entrance,
    target_t: Entrance,
    *,
    regions: dict[str, Region],
    sibling_exits_by_primary: dict[Entrance, list[Entrance]],
    primary_exit_by_target: dict[Entrance, Entrance],
    target_by_primary_exit: dict[Entrance, Entrance],
    target_meta: dict[Entrance, _TargetMeta],
    used_target_by_exit: dict[Entrance, Entrance],
    er_exits: list[Entrance],
    er_targets: list[Entrance],
) -> None:
    """Manually connect a single portal pair (and its reciprocal if two-way) before GER."""
    dest_reg = _resolve_region(regions, target_meta[target_t].dest_region_name)
    if target_t in dest_reg.entrances:
        dest_reg.entrances.remove(target_t)
    target_t.connected_region = None
    exit_e.connect(dest_reg)
    for sib in sibling_exits_by_primary.get(exit_e, ()):
        if sib.connected_region is None:
            sib.connect(dest_reg)
    used_target_by_exit[exit_e] = target_t
    er_exits.remove(exit_e)
    er_targets.remove(target_t)

    if exit_e.randomization_type == EntranceType.TWO_WAY:
        rev_exit = primary_exit_by_target[target_t]
        rev_target = target_by_primary_exit[exit_e]
        assert rev_exit is not exit_e and rev_target is not target_t
        rev_dest = _resolve_region(regions, target_meta[rev_target].dest_region_name)
        if rev_target in rev_dest.entrances:
            rev_dest.entrances.remove(rev_target)
        rev_target.connected_region = None
        rev_exit.connect(rev_dest)
        for sib in sibling_exits_by_primary.get(rev_exit, ()):
            if sib.connected_region is None:
                sib.connect(rev_dest)
        used_target_by_exit[rev_exit] = rev_target
        er_exits.remove(rev_exit)
        er_targets.remove(rev_target)


def _is_rainbow_sphere0_target_eligible(
    target_t: Entrance,
    exit_e: Entrance,
    *,
    target_meta: dict[Entrance, _TargetMeta],
    primary_exit_by_target: dict[Entrance, Entrance],
    target_by_primary_exit: dict[Entrance, Entrance],
    er_exits: list[Entrance],
) -> bool:
    if target_t.randomization_group not in TARGET_GROUP_LOOKUP.get(exit_e.randomization_group, ()):
        return False
    dest_name = target_meta[target_t].dest_region_name
    if not dest_name.startswith("REGION_RAINBOW_ROUTE/"):
        return False
    if dest_name in {
        "REGION_RAINBOW_ROUTE/ROOM_1_01",
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE",
        "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE_UPPER_PLATFORMS",
    } or dest_name.startswith("REGION_RAINBOW_ROUTE/ROOM_1_HUB"):
        return False
    if target_t is target_by_primary_exit.get(exit_e):
        return False
    if exit_e.randomization_type == EntranceType.TWO_WAY:
        rev_exit = primary_exit_by_target.get(target_t)
        if rev_exit is None or rev_exit is exit_e or rev_exit not in er_exits:
            return False
    return True


def _seed_sphere0_rainbow_route(
    *,
    world: "KirbyAmWorld",
    regions: dict[str, Region],
    coupled: bool,
    hub_mirrors: bool,
    primary_exit_by_portal: dict[str, Entrance],
    sibling_exits_by_primary: dict[Entrance, list[Entrance]],
    primary_exit_by_target: dict[Entrance, Entrance],
    target_by_primary_exit: dict[Entrance, Entrance],
    target_meta: dict[Entrance, _TargetMeta],
    used_target_by_exit: dict[Entrance, Entrance],
    er_exits: list[Entrance],
    er_targets: list[Entrance],
) -> None:
    """Pre-connect a minimal Rainbow Route Sphere-0 starter pocket when Area Keys are active."""
    if not world._area_keys_enabled():
        return

    player = world.player
    multiworld = world.multiworld
    key_by_name = getattr(world, "_region_key_by_name", {})
    post_er_gated = _post_er_gated_location_labels()

    def _sphere0_state(extra_item: str) -> tuple[CollectionState, int]:
        st = CollectionState(multiworld, True)
        for item in multiworld.precollected_items[player]:
            world.collect(st, item)
        if not st.has(extra_item, player):
            st.prog_items[player][extra_item] += 1
        st.update_reachable_regions(player)
        st.sweep_for_advancements(world.get_locations())
        open_locs = [
            loc for loc in world.get_locations()
            if not loc.is_event
            and loc.name != TUTORIAL_WORLD_MAP_NAME
            and loc.name not in post_er_gated
            and loc.can_reach(st)
        ]
        return st, len(open_locs)

    def _expand_from(seed_item: str, preferred_first_exit: Entrance | None) -> None:
        for hop in range(4):
            state, open_count = _sphere0_state(seed_item)
            if open_count >= 4:
                return
            if hop == 0 and preferred_first_exit is not None and preferred_first_exit in er_exits:
                candidate_exits = [preferred_first_exit]
            else:
                candidate_exits = [
                    ex for ex in er_exits
                    if ex.parent_region is not None
                    and ex.parent_region in state.reachable_regions[player]
                    and key_by_name.get(ex.parent_region.name, ex.parent_region.name).startswith("REGION_RAINBOW_ROUTE/")
                    and not key_by_name.get(ex.parent_region.name, ex.parent_region.name).startswith("REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE")
                    and ex.access_rule(state)
                ]
            if not candidate_exits:
                return

            # Prefer non-event location gain, or targets that expose more Rainbow Route exits.
            scored: list[tuple[int, int, Entrance, Entrance]] = []
            already_reachable = state.reachable_regions[player]
            ex_set = set(er_exits)
            for ex in candidate_exits:
                for tgt in er_targets:
                    if not _is_rainbow_sphere0_target_eligible(
                        tgt,
                        ex,
                        target_meta=target_meta,
                        primary_exit_by_target=primary_exit_by_target,
                        target_by_primary_exit=target_by_primary_exit,
                        er_exits=er_exits,
                    ):
                        continue
                    dest_reg = _resolve_region(regions, target_meta[tgt].dest_region_name, world)
                    if dest_reg in already_reachable:
                        continue
                    direct_checks = sum(
                        1 for loc in dest_reg.locations
                        if not loc.is_event
                        and loc.name != TUTORIAL_WORLD_MAP_NAME
                        and loc.name not in post_er_gated
                        and loc.access_rule(state)
                    )
                    # Estimate passive expansion through unshuffled local edges & remaining ER exits.
                    more_exits = sum(1 for e in dest_reg.exits if e in ex_set and e is not primary_exit_by_target.get(tgt))
                    unshuffled_checks = 0
                    for sub_ex in dest_reg.exits:
                        sub_reg = sub_ex.connected_region
                        if sub_reg is not None and sub_reg not in already_reachable and sub_ex.access_rule(state):
                            unshuffled_checks += sum(
                                1 for loc in sub_reg.locations
                                if not loc.is_event
                                and loc.name != TUTORIAL_WORLD_MAP_NAME
                                and loc.name not in post_er_gated
                                and loc.access_rule(state)
                            )
                            more_exits += sum(1 for e in sub_reg.exits if e in ex_set)
                    gain = direct_checks + unshuffled_checks
                    if gain == 0 and more_exits == 0:
                        continue
                    scored.append((gain, more_exits, ex, tgt))

            if not scored:
                return
            positive = [item for item in scored if item[0] + open_count >= 4]
            pool = positive or [item for item in scored if item[0] > 0] or [item for item in scored if item[1] > 0]
            if not pool:
                return
            _, _, chosen_ex, chosen_tgt = world.random.choice(pool)
            _pre_connect_portal(
                chosen_ex,
                chosen_tgt,
                regions=regions,
                sibling_exits_by_primary=sibling_exits_by_primary,
                primary_exit_by_target=primary_exit_by_target,
                target_by_primary_exit=target_by_primary_exit,
                target_meta=target_meta,
                used_target_by_exit=used_target_by_exit,
                er_exits=er_exits,
                er_targets=er_targets,
            )

    _expand_from(STARTING_MIRROR_ITEM, primary_exit_by_portal.get("P_101_102"))

    if world.options.random_starting_mirror.value and not hub_mirrors:
        for cand_item, cand_edge in starting_mirror_candidates(True, hub_mirrors_shuffled=False).items():
            if cand_item == STARTING_MIRROR_ITEM:
                continue
            _, _, dst_name = cand_edge.partition(" -> ")
            hub_exits = [ex for ex in er_exits if ex.parent_region is not None and ex.parent_region.name == dst_name]
            _expand_from(cand_item, hub_exits[0] if hub_exits else None)


def _find_exit(region: Region, entrance_name: str) -> Entrance:
    for ex in region.exits:
        if ex.name == entrance_name:
            return ex
    raise KeyError(f"Exit {entrance_name!r} not found in region {region.name!r}")


def verify_post_er_graph(world: "KirbyAmWorld") -> bool:
    """Return True if Sphere 0 + starting-area progression and full-state reachability hold."""
    multiworld = world.multiworld
    player = world.player

    # 1. Verify full all_state can beat the game (and reach all checks under standard accessibility).
    all_state = CollectionState(multiworld, True)
    for item in multiworld.itempool:
        if item.player == player:
            world.collect(all_state, item)
    for item in world.get_pre_fill_items():
        world.collect(all_state, item)
    all_state.sweep_for_advancements(world.get_locations())
    if not multiworld.has_beaten_game(all_state, player):
        return False
    if world.options.accessibility.value != world.options.accessibility.option_minimal:
        for loc in world.get_locations():
            if not loc.can_reach(all_state):
                return False

    # 2. Verify Sphere-0 reachability: from starting inventory (+ every possible
    # starting mirror candidate when random_starting_mirror is ON), enough
    # accessible non-event locations must be reachable before any randomized
    # progression items are placed.
    base_state = CollectionState(multiworld, True)
    for item in multiworld.precollected_items[player]:
        world.collect(base_state, item)
    base_state.sweep_for_advancements(world.get_locations())

    if world.options.random_starting_mirror.value:
        hub_mirrors_shuffled = (
            bool(world.options.experimental_room_transition_randomization.value)
            and bool(world.options.experimental_room_transition_hub_mirrors.value)
        )
        candidates = starting_mirror_candidates(
            bool(world.options.area_keys.value),
            hub_mirrors_shuffled=hub_mirrors_shuffled,
        )
    else:
        candidates = {STARTING_MIRROR_ITEM: STARTING_MIRROR_ENTRANCE}

    for cand in candidates:
        test_state = base_state.copy()
        if not test_state.has(cand, player):
            test_state.prog_items[player][cand] += 1
        test_state.update_reachable_regions(player)
        test_state.sweep_for_advancements(world.get_locations())
        reachable_locs = [
            loc for loc in world.get_locations()
            if not loc.is_event and loc.name != TUTORIAL_WORLD_MAP_NAME and loc.can_reach(test_state)
        ]
        # Require at least 3 open non-event checks in Sphere 0 so fill never deadlocks
        # when placing early Hub Connection / Area Key / Ability progression items.
        if len(reachable_locs) < 3:
            return False
    return True
