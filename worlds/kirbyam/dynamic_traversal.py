"""Dynamic cross-room traversal witness synthesis for Room Transition Randomization."""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, TYPE_CHECKING

from BaseClasses import Region

from .area_keys import AREA_KEY_LABEL_BY_AREA_ID, area_id_from_region_key
from .data import LocationCategory, data as kirby_data, format_region_label, load_json_data
from .starting_mirror import STARTING_MIRROR_ENTRANCE, STARTING_MIRROR_ITEM
from .traversal import (
    ADVANCED_ONLY_ABILITIES,
    CAPABILITY_ABILITIES,
    CENTRAL_MASTER_CAPABILITIES,
    CENTRAL_MASTER_SOURCE,
    Node,
    Placement,
    Position,
    Route,
    STANDARD_CARRY_LIMIT,
    SourcePolicy,
    TraversalGraph,
    graph_requires_advanced_ability,
)
from .traversal_data import (
    _room_catalog,
    compile_room_graph,
    graph_items,
    room_traversal_graph,
)

if TYPE_CHECKING:
    from . import KirbyAmWorld

# Capabilities tied to specific intra-room physical projectiles/payloads/resets or
# fixed Central Master chains; never synthesized as arbitrary cross-room carry witnesses.
_NON_SYNTHESIZABLE_CAPABILITIES = frozenset({
    "heave_ho_pull",
    "metal_throw",
    "ordinary_block_hit",
    "underwater_block_hit",
    "frozen_enemy_hit",
    "bomb_110_upper_normal_spit",
    "bomb_110_room9_underwater_normal_spray",
    "mirra_117_upper_payload",
    "mirra_117_lower_payload",
    "normal_534_twister_payload",
    "normal_534_dee_payload",
    "normal_815_vitality_sequence",
    "bomb_719_room13",
    "switch_310_cutter_five_roof_returns",
    "switch_310_kibble_cutter_roof_returns",
    "switch_310_cupid_up_left_q0",
}) | CENTRAL_MASTER_CAPABILITIES

_HUB_REGION_BY_ROOM = {
    190: "REGION_RAINBOW_ROUTE/ROOM_1_HUB_1",
    191: "REGION_CABBAGE_CAVERN/ROOM_3_HUB_1",
    192: "REGION_RAINBOW_ROUTE/ROOM_1_HUB_3",
    193: "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4",
    194: "REGION_RAINBOW_ROUTE/ROOM_1_HUB_2",
    290: "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1",
    291: "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_2",
    390: "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB_1",
    490: "REGION_CANDY_CONSTELLATION/ROOM_9_HUB",
    590: "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB_2",
    591: "REGION_CABBAGE_CAVERN/ROOM_3_HUB_2",
    592: "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3",
    690: "REGION_RADISH_RUINS/ROOM_8_HUB",
    790: "REGION_MOONLIGHT_MANSION/ROOM_2_HUB",
    890: "REGION_OLIVE_OCEAN/ROOM_6_HUB",
}


@dataclass(frozen=True)
class OriginSource:
    """Audited copy-ability source accessible directly upon reaching ``region``."""

    region: str
    native_room: int
    source_key: str
    requirements: frozenset[str]
    source_choices: tuple[str, ...]
    renewable: bool
    requires_all_hub_switches: bool


@dataclass(frozen=True)
class TerminalActionSpec:
    """Extracted terminal obstacle action within a target room."""

    capability: str
    water_state: str
    allowed_abilities: frozenset[str] | None
    opens: str | None
    local_items: frozenset[str]
    advanced_only: bool


@dataclass
class DynamicTraversalBundle:
    """Resolved per-target TraversalGraphs + metadata for one randomized ER graph."""

    graphs_by_target: dict[str, tuple[TraversalGraph, ...]]
    advanced: bool
    area_keys: bool
    live_room_edges: frozenset[tuple[int, int]] = frozenset()

    def graphs_for_target(
        self,
        target_id: str,
        *,
        policy: SourcePolicy | None = None,
    ) -> tuple[TraversalGraph, ...]:
        graphs = self.graphs_by_target.get(target_id, ())
        if policy is None:
            return graphs
        return tuple(g for g in graphs if g.source_condition_met(policy))

    def target_satisfied(
        self,
        target_id: str,
        policy: SourcePolicy,
        *,
        gating: bool = False,
        retries: bool = False,
        enforce_carry_limit: bool | None = None,
    ) -> bool:
        from .traversal_rules import graph_succeeds

        for g in self.graphs_for_target(target_id, policy=policy):
            owned = graph_items(g)
            if graph_succeeds(
                g, policy, owned, gating,
                retries=retries,
                advanced=self.advanced,
                enforce_carry_limit=enforce_carry_limit,
            ):
                return True
        return False

    def room16_witness_valid(self, policy: SourcePolicy) -> bool:
        from .conditional_routes import Room16TimerContract, mode_scoped_graphs
        from .traversal_data import room_traversal_target
        from .traversal_rules import graph_succeeds, target_applies

        if Room16TimerContract.enabled(policy):
            return graph_succeeds(
                Room16TimerContract.graph(), policy, frozenset(), False, retries=False,
                enforce_carry_limit=False,
            )
        row = room_traversal_target("switch_533_room16")
        if self.target_satisfied(row["id"], policy, gating=False, retries=True, enforce_carry_limit=False):
            return True
        if not target_applies(row, policy):
            return False
        for g in mode_scoped_graphs(row, policy, area_keys=self.area_keys):
            if self.live_room_edges and not (
                _is_single_room_graph(g, row["native_room"])
                or _vanilla_graph_matches_live(g, self.live_room_edges)
            ):
                continue
            retries = (
                policy.mode == 2
                and bool(policy.statue_mask)
                and any(p.renewable for p in g.placements)
            )
            if graph_succeeds(g, policy, graph_items(g), False, retries=retries, enforce_carry_limit=False):
                return True
        return False

    def has_empty_unconditional_target(
        self,
        *,
        require_room16: bool,
        validate_static: bool,
    ) -> bool:
        """Return True if any required unconditional target has zero synthesized/kept graphs."""
        from .peg_traversal import PEG_ROUTES
        from .traversal_rules import extra_traversal_targets
        from .wheel_traversal import RACE

        if require_room16 and not self.graphs_by_target.get("switch_533_room16"):
            from .conditional_routes import Room16TimerContract
            from .traversal_data import room_traversal_target
            row16 = room_traversal_target("switch_533_room16")
            if row16.get("requires_guaranteed_source") is None and not Room16TimerContract.SUPPORT_MODES:
                return True
        if not validate_static:
            return False
        if not self.graphs_by_target.get(RACE["id"]):
            return True
        for row in PEG_ROUTES:
            if row.get("requires_guaranteed_source") is None and row.get("requires_any_guaranteed_source") is None:
                if not self.graphs_by_target.get(row["id"]):
                    return True
        for row in extra_traversal_targets():
            if not row.get("required_for_generation", True):
                continue
            if row.get("requires_guaranteed_source") is None and row.get("requires_any_guaranteed_source") is None:
                if not self.graphs_by_target.get(row["id"]):
                    return True
        return False

    def all_witnesses_valid(
        self,
        policy: SourcePolicy,
        *,
        require_room16: bool,
        validate_static: bool,
    ) -> bool:
        from .peg_traversal import PEG_ROUTES
        from .traversal_rules import extra_traversal_targets, target_applies
        from .wheel_traversal import RACE

        if require_room16 and not self.room16_witness_valid(policy):
            return False
        if not validate_static:
            return True
        if not self.target_satisfied(RACE["id"], policy, gating=False, retries=False, enforce_carry_limit=False):
            return False
        for row in PEG_ROUTES:
            if not self.target_satisfied(
                row["id"], policy, gating=False, retries=False, enforce_carry_limit=False
            ):
                return False
        for row in extra_traversal_targets():
            if not target_applies(row, policy) or not row.get("required_for_generation", True):
                continue
            if not self.target_satisfied(
                row["id"], policy, gating=False, retries=False, enforce_carry_limit=False
            ):
                return False
        return True


@lru_cache(maxsize=1)
def region_native_room_map() -> dict[str, int]:
    """Return mapping from every AP region/subregion name to its native GBA room ID."""
    from .room_randomizer import load_transition_portals

    inv = load_json_data("ability_source_inventory.json")
    mapping: dict[str, int] = {
        "REGION_COPY_ABILITY_ROOM/MAIN": 970,
        "REGION_DIMENSION_MIRROR/MAIN": 909,
    }
    for row in inv["ap_region_inventory"]:
        rooms = row.get("native_rooms") or []
        if rooms:
            mapping[str(row["region"])] = int(rooms[0])
    for portal in load_transition_portals():
        for src in portal.source_regions:
            mapping.setdefault(src, portal.source_native_room)
        if portal.vanilla_dest_region.startswith("REGION_"):
            mapping.setdefault(portal.vanilla_dest_region, portal.vanilla_dest_native_room)

    # Fill any remaining subregions / compartments by base room prefix or __LOGIC__ parent
    prefix_room: dict[str, int] = {}
    for k, rid in mapping.items():
        if "__" in k or "/MAIN" in k:
            continue
        # Strip trailing qualifiers like _UPPER, _LOWER_RIGHT to match shared room prefix
        parts = k.split("/")
        if len(parts) == 2:
            area_p, room_p = parts
            tokens = room_p.split("_")
            if len(tokens) >= 3:
                prefix_room.setdefault(f"{area_p}/{'_'.join(tokens[:3])}", rid)
    for region_name in kirby_data.regions:
        if region_name in mapping:
            continue
        if "__LOGIC__" in region_name:
            base = region_name.split("__LOGIC__", 1)[0]
            if base in mapping:
                mapping[region_name] = mapping[base]
                continue
        if "__ROOM_CHECK" in region_name:
            base = region_name.split("__ROOM_CHECK", 1)[0]
            if base in mapping:
                mapping[region_name] = mapping[base]
                continue
        parts = region_name.split("/")
        if len(parts) == 2:
            tokens = parts[1].split("_")
            if len(tokens) >= 3:
                pref = f"{parts[0]}/{'_'.join(tokens[:3])}"
                if pref in prefix_room:
                    mapping[region_name] = prefix_room[pref]
    return mapping


def _extract_static_exit_items(req: Any) -> frozenset[str] | None:
    """Return exact AP item set for an exit requirement (tokens resolve cleanly unless exit has a TraversalGraph gate)."""
    if req is None or isinstance(req, str):
        return frozenset()
    if isinstance(req, dict) and len(req) == 1:
        op, val = next(iter(req.items()))
        if op == "item" and isinstance(val, str):
            return frozenset({val})
        if op == "all" and isinstance(val, list):
            items: set[str] = set()
            for child in val:
                sub = _extract_static_exit_items(child)
                if sub is None:
                    return None
                items.update(sub)
            return frozenset(items)
        if op == "any" and isinstance(val, list):
            # Prefer a free / itemless branch if one exists; otherwise pick minimal item branch
            best: frozenset[str] | None = None
            for child in val:
                sub = _extract_static_exit_items(child)
                if sub is not None and (best is None or len(sub) < len(best)):
                    best = sub
            return best
    return None


_PASSTHROUGH_CAPABILITIES = frozenset({
    "peg",
    "metal",
    "rope",
    "fuse",
    "bomb",
    "block",
    "switch",
    "reinforced",
})


@lru_cache(maxsize=1)
def _traversal_exit_capabilities() -> dict[tuple[str, str], str | None]:
    """Map TraversalGraph-gated (region, exit) to pass-through capability.

    Returns ``""`` when plain ability-preserving walking satisfies the exit, a
    single capability name when one carryable capability guards it, or ``None``
    when crossing loses equipment or requires Normal-only / Mini / Wheel.
    """
    from .mini_traversal import mini_routes
    from .peg_traversal import PEG_ROUTES
    from .traversal_rules import extra_traversal_targets
    from .wheel_traversal import RACE

    gated: dict[tuple[str, str], str | None] = {}
    for row in (*PEG_ROUTES, RACE, *extra_traversal_targets(), *(r for r, _ in mini_routes())):
        region = row.get("region")
        exit_name = row.get("exit")
        if not region or not exit_name:
            continue
        edge = (str(region), str(exit_name))
        if "graphs" not in row:
            gated.setdefault(edge, None)
            continue

        resolved: str | None = None
        for wname in row["graphs"]:
            g = room_traversal_graph(row["id"], wname, True)
            if any(r.loses_equipment for r in g.routes):
                continue
            eq_restricted = any(r.required_equipment is not None for r in g.routes)
            if eq_restricted:
                continue
            caps = {r.capability for r in g.routes if r.capability is not None}
            if not caps:
                resolved = ""
                break
            if len(caps) == 1:
                only_cap = next(iter(caps))
                if only_cap in _PASSTHROUGH_CAPABILITIES and resolved is None:
                    resolved = only_cap
        if edge not in gated or resolved == "":
            gated[edge] = resolved
    return gated


@lru_cache(maxsize=1)
def _static_exit_item_table() -> dict[tuple[str, str], tuple[frozenset[str], str | None] | None]:
    """Precompute whether each rooms.json edge is passable by carry BFS, plus items & cap gate."""
    gated = _traversal_exit_capabilities()
    table: dict[tuple[str, str], tuple[frozenset[str], str | None] | None] = {}
    for src_name, reg_data in kirby_data.regions.items():
        for dst_name in reg_data.exits:
            edge = (src_name, dst_name)
            req = reg_data.exit_requirements.get(dst_name)
            static_items = _extract_static_exit_items(req)
            if edge in gated:
                cap_tag = gated[edge]
                if cap_tag == "":
                    table[edge] = (static_items if static_items is not None else frozenset(), None)
                elif cap_tag is not None:
                    table[edge] = (static_items if static_items is not None else frozenset(), cap_tag)
                elif edge == ("REGION_MOONLIGHT_MANSION/ROOM_2_01", "REGION_MOONLIGHT_MANSION/ROOM_2_01_PAST_METAL_BLOCKS"):
                    table[edge] = (frozenset(), "metal")
                else:
                    table[edge] = None
            elif static_items is not None:
                table[edge] = (static_items, None)
            else:
                table[edge] = None
    return table


@lru_cache(maxsize=1)
def _origin_sources_and_specs() -> tuple[
    tuple[OriginSource, ...],
    dict[str, tuple[TerminalActionSpec, ...]],
    dict[str, tuple[TraversalGraph, ...]],
]:
    """Mine audited origin placements and target terminal actions from traversal.json."""
    rows, _, _ = _room_catalog()
    origins_seen: dict[tuple[str, str, frozenset[str], bool], OriginSource] = {}
    specs_by_target: dict[str, list[TerminalActionSpec]] = defaultdict(list)
    seen_specs: dict[str, set[tuple[Any, ...]]] = defaultdict(set)
    base_graphs_by_target: dict[str, list[TraversalGraph]] = defaultdict(list)

    for row in rows:
        tid = row["id"]
        target_room = int(row["native_room"])
        target_reg = str(row["region"])
        for wname in row["graphs"]:
            # Compile with area_keys=False for spec extraction; we compute live area keys dynamically.
            g = room_traversal_graph(tid, wname, False)
            base_graphs_by_target[tid].append(g)
            nmap = {n.key: n for n in g.nodes}

            # Origin sources: placements physically sitting in g.access_region's native room
            # (or directly in a Hub room's STATUE nodes), when no unmodeled prerequisite guards acquisition.
            if g.access_region is not None and g.starts and g.required_guaranteed_source is None:
                start_room = nmap[g.starts[0].node].room
                for p in g.placements:
                    if p.source_key == CENTRAL_MASTER_SOURCE or (not p.renewable and p.lifetime is not None):
                        continue
                    proom = nmap[p.node].room
                    origin_reg: str | None = None
                    if proom == start_room:
                        origin_reg = g.access_region
                    elif p.source_key.startswith("STATUE:") and proom in _HUB_REGION_BY_ROOM and not p.requirements:
                        origin_reg = _HUB_REGION_BY_ROOM[proom]
                    if origin_reg is None:
                        continue
                    dedup_key = (origin_reg, p.source_key, p.requirements, g.requires_all_hub_switches)
                    if dedup_key not in origins_seen:
                        origins_seen[dedup_key] = OriginSource(
                            region=origin_reg,
                            native_room=proom,
                            source_key=p.source_key,
                            requirements=p.requirements,
                            source_choices=p.source_choices,
                            renewable=p.renewable,
                            requires_all_hub_switches=g.requires_all_hub_switches,
                        )

            # Terminal obstacle action specs: routes inside the target's physical action room
            action_room = region_native_room_map().get(target_reg, target_room)
            allowed_action_rooms = {action_room, target_room}
            for r in g.routes:
                cap = r.capability
                if cap is None or cap in _NON_SYNTHESIZABLE_CAPABILITIES:
                    continue
                if nmap[r.source].room != nmap[r.target].room or nmap[r.source].room not in allowed_action_rooms:
                    continue
                if r.uses_object is not None or r.required_equipment == frozenset({"Normal"}):
                    continue
                cap_abs = CAPABILITY_ABILITIES.get(cap, frozenset())
                allowed = r.allowed_abilities
                eff_abs = allowed if allowed is not None else cap_abs
                if eff_abs <= frozenset({"Normal"}):
                    continue
                adv_only = (wname in row.get("advanced_graphs", ())) or (
                    bool(eff_abs - {"Normal"}) and (eff_abs - {"Normal"}) <= ADVANCED_ONLY_ABILITIES
                )
                sig = (cap, r.water_state, allowed, r.opens, r.items, adv_only)
                if sig not in seen_specs[tid]:
                    seen_specs[tid].add(sig)
                    specs_by_target[tid].append(
                        TerminalActionSpec(
                            capability=cap,
                            water_state=r.water_state,
                            allowed_abilities=allowed,
                            opens=r.opens,
                            local_items=r.items,
                            advanced_only=adv_only,
                        )
                    )

    # Fallback terminal specs for rows whose vanilla graph used non-carry capabilities only
    # (already covered by single-room witnesses!).
    _ = target_reg
    return (
        tuple(origins_seen.values()),
        {k: tuple(v) for k, v in specs_by_target.items()},
        {k: tuple(v) for k, v in base_graphs_by_target.items()},
    )


def _is_single_room_graph(g: TraversalGraph, target_room: int) -> bool:
    if any(r.room_transition for r in g.routes):
        return False
    return all(n.room == target_room for n in g.nodes)


def _vanilla_graph_matches_live(g: TraversalGraph, live_room_edges: set[tuple[int, int]]) -> bool:
    nmap = {n.key: n.room for n in g.nodes}
    for r in g.routes:
        sr = nmap[r.source]
        tr = nmap[r.target]
        if sr != tr or r.room_transition:
            if sr != tr and (sr, tr) not in live_room_edges:
                return False
    return True


def _effective_targets() -> tuple[dict[str, Any], ...]:
    from .peg_traversal import PEG_ROUTES
    from .traversal_rules import extra_traversal_targets
    from .wheel_traversal import RACE

    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for row in (*PEG_ROUTES, RACE, *extra_traversal_targets()):
        if row["id"] not in seen:
            seen.add(row["id"])
            rows.append(row)
    return tuple(rows)


def build_dynamic_traversal(
    world: "KirbyAmWorld",
    regions: dict[str, Region],
) -> DynamicTraversalBundle:
    """Build dynamic carry witnesses and prune broken cross-room vanilla witnesses."""
    from .traversal_rules import advanced_traversal_enabled

    advanced = advanced_traversal_enabled(world)
    area_keys = bool(world.options.area_keys.value)

    nat_map = region_native_room_map()
    static_edge_items = _static_exit_item_table()
    origins, specs_by_target, _ = _origin_sources_and_specs()

    origins_by_region: dict[str, list[OriginSource]] = defaultdict(list)
    for src in origins:
        origins_by_region[src.region].append(src)

    key_by_name = getattr(world, "_region_key_by_name", {})
    regions_by_key = getattr(world, "_regions_by_key", None)
    if not isinstance(regions_by_key, dict):
        regions_by_key = {key_by_name.get(k, k): v for k, v in regions.items()}

    # Build reverse adjacency across the live post-ER graph + live native room edges.
    live_room_edges: set[tuple[int, int]] = set()
    # dst_region -> list[(src_region, items, is_room_transition, intra_cap)]
    rev_adj: dict[str, list[tuple[str, frozenset[str], bool, str | None]]] = defaultdict(list)

    for src_name, src_reg in regions_by_key.items():
        if src_name == "REGION_CENTRAL_RETURN":
            continue
        src_room = nat_map.get(src_name)
        for ex in src_reg.exits:
            dst_reg = ex.connected_region
            if dst_reg is None:
                continue
            dst_name = key_by_name.get(dst_reg.name, dst_reg.name)
            if dst_name == "REGION_CENTRAL_RETURN" or "(Phone L)" in ex.name or "__PHONE_RETURN" in ex.name:
                continue
            dst_room = nat_map.get(dst_name)
            if src_room is not None and dst_room is not None and src_room != dst_room:
                live_room_edges.add((src_room, dst_room))

            # Only walk reverse BFS over exits whose vanilla/structural gate (before ER) is pure items or open,
            # OR intra-room 'metal' gates (so a carried metal-breaker like Hammer/Burning can chain metal blocks).
            if " [" in ex.name:
                base_target_label = ex.name.split(" -> ", 1)[1].rsplit(" [", 1)[0]
                lookup_key = (src_name, key_by_name.get(base_target_label, base_target_label))
            elif " -> " in ex.name:
                target_label = ex.name.split(" -> ", 1)[1]
                lookup_key = (src_name, key_by_name.get(target_label, target_label))
            else:
                lookup_key = (src_name, dst_name)
            edge_spec = static_edge_items.get(lookup_key, (frozenset(), None))
            if edge_spec is None:
                continue
            items, intra_cap = edge_spec

            eff_items = set(items)
            if area_keys and src_room != dst_room:
                area_id = area_id_from_region_key(dst_name)
                if area_id is not None and "/ROOM_" in dst_name:
                    key_name = AREA_KEY_LABEL_BY_AREA_ID.get(area_id)
                    if key_name is not None and dst_name != "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE":
                        eff_items.add(key_name)

            # Random Starting Mirror gates CENTRAL_CIRCLE -> ROOM_1_01 when enabled
            if world.options.random_starting_mirror.value and ex.name == STARTING_MIRROR_ENTRANCE:
                eff_items.add(STARTING_MIRROR_ITEM)

            is_rt = src_room is not None and dst_room is not None and src_room != dst_room
            rev_adj[dst_name].append((src_name, frozenset(eff_items), is_rt, intra_cap))

    # Build graphs for each reviewed target
    graphs_by_target: dict[str, tuple[TraversalGraph, ...]] = {}
    all_rows = _effective_targets()

    for row in all_rows:
        tid = row["id"]
        target_reg = str(row["region"])
        target_room = int(row["native_room"])
        explicit_adv = set(row.get("advanced_graphs", ()))

        kept_graphs: list[TraversalGraph] = []
        for wname in row["graphs"]:
            if not advanced and wname in explicit_adv:
                continue
            g = room_traversal_graph(tid, wname, area_keys)
            if not advanced and graph_requires_advanced_ability(g):
                continue
            if _is_single_room_graph(g, target_room) or _vanilla_graph_matches_live(g, live_room_edges):
                kept_graphs.append(g)
            elif (local_reanchored := _reanchor_local_normal_graph(g, tid, target_reg, target_room)) is not None:
                kept_graphs.append(local_reanchored)

        specs = [
            sp for sp in specs_by_target.get(tid, ())
            if advanced or not sp.advanced_only
        ]
        action_room = nat_map.get(target_reg, target_room)
        if specs and target_reg in regions_by_key:
            synthesized = _synthesize_carry_graphs(
                target_region=target_reg,
                target_room=action_room,
                specs=specs,
                rev_adj=rev_adj,
                origins_by_region=origins_by_region,
                nat_map=nat_map,
                carry_limit=64,
            )
            kept_graphs.extend(synthesized)

        # Deduplicate while preserving deterministic order
        deduped: list[TraversalGraph] = []
        seen_gs: set[TraversalGraph] = set()
        for g in kept_graphs:
            if g not in seen_gs:
                seen_gs.add(g)
                deduped.append(g)
        graphs_by_target[tid] = tuple(deduped)

    bundle = DynamicTraversalBundle(
        graphs_by_target=graphs_by_target,
        advanced=advanced,
        area_keys=area_keys,
        live_room_edges=frozenset(live_room_edges),
    )
    world._dynamic_traversal_bundle = bundle  # type: ignore[attr-defined]
    return bundle


def _synthesize_carry_graphs(
    *,
    target_region: str,
    target_room: int,
    specs: list[TerminalActionSpec],
    rev_adj: dict[str, list[tuple[str, frozenset[str], bool, str | None]]],
    origins_by_region: dict[str, list[OriginSource]],
    nat_map: dict[str, int],
    carry_limit: int,
) -> list[TraversalGraph]:
    """Synthesize carry witnesses from audited origin sources using bounded reverse BFS."""
    # Partition specs by whether any require an intra_cap (like same-room metal chain) or plain
    allowed_caps = {sp.capability for sp in specs}

    # Reverse BFS tracking minimum room hops to each predecessor region.
    best_hops: dict[str, int] = {target_region: 0}
    next_step: dict[str, tuple[str, frozenset[str], bool, str | None]] = {}
    q: deque[tuple[str, int]] = deque([(target_region, 0)])

    while q:
        curr, hops = q.popleft()
        if hops > best_hops.get(curr, carry_limit + 1):
            continue
        for prev_reg, items, is_rt, intra_cap in rev_adj.get(curr, ()):
            if intra_cap is not None and intra_cap not in allowed_caps:
                continue
            nhops = hops + (1 if is_rt else 0)
            if nhops > carry_limit:
                continue
            if nhops < best_hops.get(prev_reg, carry_limit + 1):
                best_hops[prev_reg] = nhops
                next_step[prev_reg] = (curr, items, is_rt, intra_cap)
                q.append((prev_reg, nhops))

    synthesized: list[TraversalGraph] = []
    candidate_regs = sorted(
        (r for r in best_hops if r in origins_by_region),
        key=lambda r: (best_hops[r], r),
    )

    seen_source_cap: set[tuple[str, str, str]] = set()
    for orig_reg in candidate_regs:
        path_regs: list[str] = [orig_reg]
        path_edges: list[tuple[frozenset[str], bool, str | None]] = []
        cursor = orig_reg
        broken = False
        while cursor != target_region:
            step = next_step.get(cursor)
            if step is None or len(path_regs) > carry_limit:
                broken = True
                break
            nxt, e_items, is_rt, intra_cap = step
            if nxt in path_regs:
                broken = True
                break
            path_edges.append((e_items, is_rt, intra_cap))
            path_regs.append(nxt)
            cursor = nxt
        if broken:
            continue

        if best_hops[orig_reg] == 0 and len(path_regs) == 1:
            continue

        node_rooms = [int(nat_map.get(reg_name, target_room)) for reg_name in path_regs]
        nodes_list: list[Node] = [
            Node(f"dyn_{i}", node_rooms[i])
            for i in range(len(path_regs))
        ]
        carry_routes_list: list[Route] = []
        for i, (e_items, is_rt, intra_cap) in enumerate(path_edges):
            if intra_cap is not None and (is_rt or node_rooms[i] != node_rooms[i + 1]):
                clear_key = f"dyn_{i}_clear"
                nodes_list.append(Node(clear_key, node_rooms[i]))
                carry_routes_list.append(
                    Route(
                        source=f"dyn_{i}",
                        target=clear_key,
                        capability=intra_cap,
                        room_transition=False,
                    )
                )
                carry_routes_list.append(
                    Route(
                        source=clear_key,
                        target=f"dyn_{i + 1}",
                        capability=None,
                        items=e_items,
                        room_transition=is_rt,
                    )
                )
            else:
                carry_routes_list.append(
                    Route(
                        source=f"dyn_{i}",
                        target=f"dyn_{i + 1}",
                        capability=intra_cap,
                        items=e_items,
                        room_transition=is_rt,
                    )
                )
        nodes = tuple(nodes_list) + (Node("dyn_done", target_room),)
        carry_routes = tuple(carry_routes_list)
        needed_path_caps = {cap for _, _, cap in path_edges if cap is not None}

        last_node_key = f"dyn_{len(path_regs) - 1}"
        for src in origins_by_region[orig_reg]:
            for spec in specs:
                if not (needed_path_caps <= {spec.capability}):
                    continue
                cap_key = (orig_reg, src.source_key, spec.capability)
                if cap_key in seen_source_cap:
                    continue
                seen_source_cap.add(cap_key)
                term_route = Route(
                    source=last_node_key,
                    target="dyn_done",
                    capability=spec.capability,
                    water_state=spec.water_state,
                    allowed_abilities=spec.allowed_abilities,
                    opens=spec.opens,
                    items=spec.local_items,
                )
                placement = Placement(
                    node="dyn_0",
                    source_key=src.source_key,
                    requirements=src.requirements,
                    source_choices=src.source_choices,
                    renewable=True,
                )
                synthesized.append(
                    TraversalGraph(
                        nodes=nodes,
                        routes=carry_routes + (term_route,),
                        placements=(placement,),
                        starts=(Position("dyn_0"),),
                        required_targets=frozenset({"dyn_done"}),
                        access_region=orig_reg,
                        requires_all_hub_switches=src.requires_all_hub_switches,
                    )
                )

    return synthesized


def _reanchor_local_normal_graph(
    g: TraversalGraph,
    tid: str,
    target_reg: str,
    target_room: int,
) -> TraversalGraph | None:
    """Re-root a witness whose Placements & capabilities all live in target_reg's room."""
    if g.requires_all_hub_switches:
        return None
    nmap = {n.key: n.room for n in g.nodes}
    src_room = region_native_room_map().get(target_reg, target_room)
    allowed_rooms = {src_room, target_room}

    if not g.placements:
        # Pure Normal movement witness without copy sources
        for r in g.routes:
            if r.capability is None:
                continue
            cap_abs = CAPABILITY_ABILITIES.get(r.capability, frozenset())
            if not (
                cap_abs <= frozenset({"Normal"})
                or (r.required_equipment is not None and r.required_equipment <= frozenset({"Normal"}))
            ):
                return None
    elif any(nmap[p.node] not in allowed_rooms for p in g.placements):
        return None
    elif any(
        r.capability is not None
        and (nmap[r.source] not in allowed_rooms or nmap[r.target] not in allowed_rooms)
        for r in g.routes
    ):
        return None

    # Find entry nodes inside allowed_rooms that receive a free/Normal edge from outside allowed_rooms
    entry_keys = [
        r.target for r in g.routes
        if nmap[r.source] not in allowed_rooms and nmap[r.target] in allowed_rooms
        and r.capability is None
        and (r.required_equipment is None or r.required_equipment <= frozenset({"Normal"}))
    ]
    if not entry_keys:
        return None
    kept_nodes = tuple(n for n in g.nodes if n.room in allowed_rooms)
    kept_node_keys = {n.key for n in kept_nodes}
    if not (g.required_targets <= kept_node_keys):
        return None
    kept_routes = tuple(
        r for r in g.routes
        if r.source in kept_node_keys and r.target in kept_node_keys
    )
    starts = tuple(Position(k) for k in dict.fromkeys(entry_keys))
    _ = tid
    try:
        return TraversalGraph(
            nodes=kept_nodes,
            routes=kept_routes,
            placements=g.placements,
            starts=starts,
            required_targets=g.required_targets,
            access_region=target_reg,
            requires_all_hub_switches=False,
            required_guaranteed_source=g.required_guaranteed_source,
            requires_fixed_grant=g.requires_fixed_grant,
        )
    except ValueError:
        return None
