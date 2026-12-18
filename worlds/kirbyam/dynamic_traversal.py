"""Dynamic cross-room traversal witness synthesis for Room Transition Randomization."""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, TYPE_CHECKING

from BaseClasses import Region

from .area_keys import (
    AREA_KEY_LABEL_BY_AREA_ID,
    area_key_entrance_area_ids_for_world,
)
from .data import (
    counts_as_carry_transition,
    data as kirby_data,
    load_json_data,
)
from .master_source import CENTRAL_MASTER_CAPABILITIES, CENTRAL_MASTER_SOURCE
from .starting_mirror import STARTING_MIRROR_ENTRANCE, STARTING_MIRROR_ITEM
from .traversal import (
    ADVANCED_ONLY_ABILITIES,
    CAPABILITY_ABILITIES,
    MOVEMENT_RESTRICTIONS,
    Node,
    Placement,
    Position,
    Route,
    STANDARD_CARRY_LIMIT,
    SourcePolicy,
    TraversalGraph,
    UNDERWATER_ATTACK_ABILITIES,
    _NATIVE_EQUIPMENT,
    _STATUE_DEFAULTS,
    graph_requires_advanced_ability,
)
from .traversal_data import (
    _room_catalog,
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
    193: "REGION_CARROT_CASTLE/ROOM_5_HUB",
    194: "REGION_RAINBOW_ROUTE/ROOM_1_HUB_2",
    290: "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_1",
    291: "REGION_PEPPERMINT_PALACE/ROOM_7_HUB_2",
    390: "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB",
    490: "REGION_CANDY_CONSTELLATION/ROOM_9_HUB",
    590: "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4",
    591: "REGION_CABBAGE_CAVERN/ROOM_3_HUB_2",
    592: "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3",
    690: "REGION_RADISH_RUINS/ROOM_8_HUB",
    790: "REGION_MOONLIGHT_MANSION/ROOM_2_HUB",
    890: "REGION_OLIVE_OCEAN/ROOM_6_HUB",
}

_DRY_BLOCK_CARRY_ABILITIES = _NATIVE_EQUIPMENT - frozenset({"Normal", "Mini", "Sleep", "Throw"})
_DRY_FLOATING_BLOCK_CARRY_ABILITIES = _DRY_BLOCK_CARRY_ABILITIES - frozenset({"Wheel", "Stone"})
_SWIM_BLOCK_CARRY_ABILITIES = UNDERWATER_ATTACK_ABILITIES
_SWIM_CARRY_ABILITIES = _NATIVE_EQUIPMENT - frozenset({"Mini"})


@dataclass(frozen=True)
class _StaticEdgeSpec:
    """Carry-BFS passability and constraints derived from rooms.json + traversal targets."""

    items: frozenset[str]
    intra_cap: str | None = None
    water_state: str = "dry"
    movement: str | None = None
    required_equipment: frozenset[str] | None = None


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
    uses_object: str | None = None
    local_object_placement: Placement | None = None


def _carry_transition_count(graph: TraversalGraph) -> int:
    """Count carry-limited room transitions in *graph* (exempting hub-to-hub hops)."""
    room_by_key = {node.key: node.room for node in graph.nodes}
    return sum(
        int(counts_as_carry_transition(room_by_key[route.source], room_by_key[route.target]))
        for route in graph.routes
        if route.room_transition
    )


@dataclass
class DynamicTraversalBundle:
    """Resolved per-target TraversalGraphs + metadata for one randomized ER graph."""

    graphs_by_target: dict[str, tuple[TraversalGraph, ...]]
    advanced: bool
    area_keys: bool
    live_room_edges: frozenset[tuple[int, int]] = frozenset()
    unchanged_room_edges: frozenset[tuple[int, int]] = frozenset()
    carry_limit_fallback_targets: set[str] = field(default_factory=set)

    def graphs_for_target(
        self,
        target_id: str,
        *,
        policy: SourcePolicy | None = None,
    ) -> tuple[TraversalGraph, ...]:
        """Return candidate graphs matching *target_id* and *policy* source conditions."""
        graphs = self.graphs_by_target.get(target_id, ())
        if policy is None:
            return graphs
        return tuple(g for g in graphs if g.source_condition_met(policy))

    def effective_graphs_and_carry_limit(
        self,
        target_id: str,
        policy: SourcePolicy,
        *,
        gating: bool,
        retries: bool,
        extra_graphs: tuple[TraversalGraph, ...] = (),
        enforce_carry_limit: bool | None = None,
    ) -> tuple[tuple[TraversalGraph, ...], bool]:
        """Select active witnesses and carry-limit enforcement mode for *target_id*."""
        from .traversal_rules import graph_succeeds, witness_items

        graphs = self.graphs_for_target(target_id, policy=policy) + extra_graphs
        if not graphs:
            return (), not self.advanced and enforce_carry_limit is not False

        owned = witness_items(graphs)
        if self.advanced or enforce_carry_limit is False:
            viable = tuple(
                g for g in graphs
                if graph_succeeds(
                    g, policy, owned, gating,
                    retries=retries,
                    advanced=self.advanced,
                    enforce_carry_limit=False,
                )
            )
            return (viable or graphs), False

        short_graphs = tuple(
            g for g in graphs
            if _carry_transition_count(g) <= STANDARD_CARRY_LIMIT
        )
        short_ok = tuple(
            g for g in short_graphs
            if graph_succeeds(
                g, policy, owned, gating,
                retries=retries,
                advanced=self.advanced,
                enforce_carry_limit=True,
            )
        )
        if short_ok:
            return short_ok, True

        if enforce_carry_limit is True:
            return (short_graphs or graphs), True

        # No <= STANDARD_CARRY_LIMIT witness exists for this randomized topology/policy;
        # fall back only to the shortest satisfiable tier so Standard logic still avoids absurd detours.
        satisfiable: list[tuple[int, TraversalGraph]] = []
        for g in graphs:
            if graph_succeeds(
                g, policy, owned, gating,
                retries=retries,
                advanced=self.advanced,
                enforce_carry_limit=False,
            ):
                hops = _carry_transition_count(g)
                satisfiable.append((hops, g))
        if not satisfiable:
            return graphs, False

        min_hops = min(hops for hops, _ in satisfiable)
        trimmed = tuple(g for hops, g in satisfiable if hops <= min_hops + 2)
        self.carry_limit_fallback_targets.add(target_id)
        return trimmed, False

    def target_satisfied(
        self,
        target_id: str,
        policy: SourcePolicy,
        *,
        gating: bool = False,
        retries: bool = False,
        enforce_carry_limit: bool | None = None,
    ) -> bool:
        """Return True iff *target_id* has at least one satisfied graph under *policy*."""
        from .traversal_rules import graph_succeeds

        graphs = self.graphs_for_target(target_id, policy=policy)
        if not graphs:
            return False

        effective_limit = False if enforce_carry_limit is None else enforce_carry_limit
        for g in graphs:
            if graph_succeeds(
                g, policy, graph_items(g), gating,
                retries=retries,
                advanced=self.advanced,
                enforce_carry_limit=effective_limit,
            ):
                return True
        return False

    def room16_witness_valid(self, policy: SourcePolicy) -> bool:
        """Return True if Mustard Room 16 has a valid witness or Room16TimerContract."""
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
        edge_set = self.unchanged_room_edges or self.live_room_edges
        for g in mode_scoped_graphs(row, policy, area_keys=self.area_keys):
            if edge_set and not (
                _is_single_room_graph(g, row["native_room"])
                or _vanilla_graph_matches_live(g, edge_set)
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

    def first_empty_unconditional_target(
        self,
        *,
        require_room16: bool,
        validate_static: bool,
    ) -> str | None:
        """Return first required unconditional target ID with zero synthesized/kept graphs."""
        from .peg_traversal import PEG_ROUTES
        from .traversal_rules import extra_traversal_targets
        from .wheel_traversal import RACE

        if require_room16 and not self.graphs_by_target.get("switch_533_room16"):
            from .traversal_data import room_traversal_target
            row16 = room_traversal_target("switch_533_room16")
            if row16.get("requires_guaranteed_source") is None:
                return "switch_533_room16"
        if not validate_static:
            return None
        if not self.graphs_by_target.get(RACE["id"]):
            return str(RACE["id"])
        for row in PEG_ROUTES:
            if row.get("requires_guaranteed_source") is None and row.get("requires_any_guaranteed_source") is None:
                if not self.graphs_by_target.get(row["id"]):
                    return str(row["id"])
        for row in extra_traversal_targets():
            if not row.get("required_for_generation", True):
                continue
            if row.get("requires_guaranteed_source") is None and row.get("requires_any_guaranteed_source") is None:
                if not self.graphs_by_target.get(row["id"]):
                    return str(row["id"])
        return None

    def has_empty_unconditional_target(
        self,
        *,
        require_room16: bool,
        validate_static: bool,
    ) -> bool:
        """Return True if any required unconditional target has zero synthesized/kept graphs."""
        return (
            self.first_empty_unconditional_target(
                require_room16=require_room16, validate_static=validate_static,
            )
            is not None
        )

    def first_unsatisfiable_no_ability_target(
        self,
        policy: SourcePolicy,
        *,
        require_room16: bool,
        validate_static: bool,
    ) -> str | None:
        """Return first required unconditional target lacking any statue/static/fixed witness."""
        from .peg_traversal import PEG_ROUTES
        from .traversal_rules import extra_traversal_targets, target_applies
        from .wheel_traversal import RACE

        def _can_pass_no_ability(tid: str) -> bool:
            """Return True if target ``tid`` is reachable under the active no-ability policy."""
            if tid == "switch_533_room16":
                if self.room16_witness_valid(policy):
                    return True
            elif self.target_satisfied(tid, policy, gating=False, retries=False):
                return True
            if policy.statue_mask:
                return any(
                    any(p.source_key.startswith("STATUE:") for p in g.placements)
                    for g in self.graphs_by_target.get(tid, ())
                )
            return False

        if require_room16 and not _can_pass_no_ability("switch_533_room16"):
            from .conditional_routes import Room16TimerContract
            from .traversal_data import room_traversal_target
            row16 = room_traversal_target("switch_533_room16")
            if row16.get("requires_guaranteed_source") is None and not Room16TimerContract.enabled(policy):
                return "switch_533_room16"
        if not validate_static:
            return None
        if not _can_pass_no_ability(RACE["id"]):
            return str(RACE["id"])
        for row in PEG_ROUTES:
            if row.get("requires_guaranteed_source") is None and row.get("requires_any_guaranteed_source") is None:
                if not _can_pass_no_ability(row["id"]):
                    return str(row["id"])
        for row in extra_traversal_targets():
            if not target_applies(row, policy) or not row.get("required_for_generation", True):
                continue
            if row.get("requires_guaranteed_source") is None and row.get("requires_any_guaranteed_source") is None:
                if not _can_pass_no_ability(row["id"]):
                    return str(row["id"])
        return None

    def first_unsatisfied_target(
        self,
        policy: SourcePolicy,
        *,
        require_room16: bool,
        validate_static: bool,
        check_mode2_all: bool = False,
        priority_target: str | None = None,
        gating: bool = False,
        retries: bool = False,
    ) -> str | None:
        """Return first required traversal target failing under *policy*, if any."""
        from .peg_traversal import PEG_ROUTES
        from .traversal_rules import extra_traversal_targets, target_applies
        from .wheel_traversal import RACE

        required_ids: list[str] = []
        if require_room16:
            required_ids.append("switch_533_room16")
        if validate_static or check_mode2_all:
            required_ids.append(str(RACE["id"]))
            for row in PEG_ROUTES:
                required_ids.append(str(row["id"]))
            for row in extra_traversal_targets():
                if not target_applies(row, policy) or not row.get("required_for_generation", True):
                    continue
                required_ids.append(str(row["id"]))

        if priority_target is not None and priority_target in required_ids:
            ordered_ids = [priority_target] + [tid for tid in required_ids if tid != priority_target]
        else:
            ordered_ids = required_ids

        for tid in ordered_ids:
            if tid == "switch_533_room16":
                if not self.room16_witness_valid(policy):
                    return tid
            elif not self.target_satisfied(tid, policy, gating=gating, retries=retries):
                return tid
        return None

    def all_witnesses_valid(
        self,
        policy: SourcePolicy,
        *,
        require_room16: bool,
        validate_static: bool,
    ) -> bool:
        """Return True iff every required traversal witness validates under *policy*."""
        return (
            self.first_unsatisfied_target(
                policy,
                require_room16=require_room16,
                validate_static=validate_static,
            )
            is None
        )


@lru_cache(maxsize=1)
def region_native_room_map() -> dict[str, int]:
    """Return mapping from every AP region/subregion name to its native GBA room ID."""
    from .room_randomizer import load_transition_portals

    inv = load_json_data("ability_source_inventory.json")
    assert isinstance(inv, dict)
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


@lru_cache(maxsize=1)
def _wall_token_to_item_label() -> dict[str, str]:
    """Map Lever Wall requirement tokens in room_requirements.json to item labels."""
    payload = load_json_data("room_requirements.json")
    assert isinstance(payload, dict)
    labels: dict[str, str] = {}
    for token, item_key in (payload.get("required_item_by_wall_token") or {}).items():
        item_id = kirby_data.item_key_to_id.get(str(item_key))
        item = kirby_data.items.get(item_id) if item_id is not None else None
        if item is None:
            raise ValueError(f"Unknown lever wall item key {item_key!r} for token {token!r}")
        labels[str(token)] = item.label
    return labels


def _extract_items_only(req: Any) -> frozenset[str]:
    """Extract minimal required AP item labels from a compact room_requirements rule."""
    if isinstance(req, str):
        label = _wall_token_to_item_label().get(req)
        return frozenset({label}) if label is not None else frozenset()
    if isinstance(req, dict) and len(req) == 1:
        op, val = next(iter(req.items()))
        if op == "item" and isinstance(val, str):
            return frozenset({val})
        if op == "all" and isinstance(val, list):
            items: set[str] = set()
            for child in val:
                items.update(_extract_items_only(child))
            return frozenset(items)
        if op == "any" and isinstance(val, list):
            branches = [_extract_items_only(child) for child in val]
            return min(branches, key=len) if branches else frozenset()
    return frozenset()


def _intersect_equipment(
    a: frozenset[str] | None,
    b: frozenset[str] | None,
) -> frozenset[str] | None:
    """Intersect optional equipment constraint sets, treating None as unconstrained."""
    if a is None:
        return b
    if b is None:
        return a
    return a & b


def _extract_static_exit_spec(req: Any) -> _StaticEdgeSpec | None:
    """Return carry-BFS passability spec for a rooms.json exit requirement."""
    if req is None:
        return _StaticEdgeSpec(frozenset())
    if isinstance(req, str):
        lever_label = _wall_token_to_item_label().get(req)
        if lever_label is not None:
            return _StaticEdgeSpec(frozenset({lever_label}))
        if req == "can_fly":
            return _StaticEdgeSpec(frozenset())
        if req == "can_climb":
            return _StaticEdgeSpec(frozenset(), movement="ladder")
        if req == "can_swim":
            return _StaticEdgeSpec(frozenset(), water_state="swimming", required_equipment=_SWIM_CARRY_ABILITIES)
        if req == "can_break_block":
            return _StaticEdgeSpec(frozenset(), required_equipment=_DRY_BLOCK_CARRY_ABILITIES)
        if req == "can_break_floating_block":
            return _StaticEdgeSpec(frozenset(), required_equipment=_DRY_FLOATING_BLOCK_CARRY_ABILITIES)
        return None
    if isinstance(req, dict) and len(req) == 1:
        op, val = next(iter(req.items()))
        if op == "item" and isinstance(val, str):
            return _StaticEdgeSpec(frozenset({val}))
        if op == "all" and isinstance(val, list):
            items: set[str] = set()
            water_state = "dry"
            movement: str | None = None
            req_eq: frozenset[str] | None = None
            needs_block = False
            for child in val:
                sub = _extract_static_exit_spec(child)
                if sub is None:
                    return None
                items.update(sub.items)
                if sub.water_state == "swimming":
                    water_state = "swimming"
                if sub.movement is not None:
                    movement = sub.movement
                if sub.required_equipment is not None:
                    if sub.required_equipment in (_DRY_BLOCK_CARRY_ABILITIES, _DRY_FLOATING_BLOCK_CARRY_ABILITIES):
                        needs_block = True
                    req_eq = _intersect_equipment(req_eq, sub.required_equipment)
            if water_state == "swimming" and needs_block:
                req_eq = _intersect_equipment(req_eq, _SWIM_BLOCK_CARRY_ABILITIES)
            if movement is not None and req_eq is not None:
                req_eq = req_eq - MOVEMENT_RESTRICTIONS[movement]
            if req_eq is not None and not req_eq:
                return None
            return _StaticEdgeSpec(
                items=frozenset(items),
                water_state=water_state,
                movement=movement,
                required_equipment=req_eq,
            )
        if op == "any" and isinstance(val, list):
            best: _StaticEdgeSpec | None = None
            for child in val:
                sub = _extract_static_exit_spec(child)
                if sub is None:
                    continue
                score = (
                    len(sub.items),
                    1 if sub.required_equipment is not None else 0,
                    1 if sub.water_state != "dry" else 0,
                    1 if sub.movement is not None else 0,
                )
                if best is None:
                    best = sub
                    best_score = score
                elif score < best_score:
                    best = sub
                    best_score = score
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
def _static_exit_item_table() -> dict[tuple[str, str], _StaticEdgeSpec | None]:
    """Precompute whether each rooms.json edge is passable by carry BFS, plus items & cap gate."""
    gated = _traversal_exit_capabilities()
    table: dict[tuple[str, str], _StaticEdgeSpec | None] = {}
    for src_name, reg_data in kirby_data.regions.items():
        for dst_name in reg_data.exits:
            edge = (src_name, dst_name)
            req = reg_data.exit_requirements.get(dst_name)
            static_spec = _extract_static_exit_spec(req)
            if edge in gated:
                cap_tag = gated[edge]
                base_items = static_spec.items if static_spec is not None else _extract_items_only(req)
                water_state = static_spec.water_state if static_spec is not None else "dry"
                movement = static_spec.movement if static_spec is not None else None
                if cap_tag == "":
                    table[edge] = _StaticEdgeSpec(base_items, None, water_state, movement, None)
                elif cap_tag is not None:
                    table[edge] = _StaticEdgeSpec(base_items, cap_tag, water_state, movement, None)
                elif edge == (
                    "REGION_MOONLIGHT_MANSION/ROOM_2_01",
                    "REGION_MOONLIGHT_MANSION/ROOM_2_01_PAST_METAL_BLOCKS",
                ):
                    table[edge] = _StaticEdgeSpec(base_items, "metal", water_state, movement, None)
                else:
                    table[edge] = None
            else:
                table[edge] = static_spec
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
    grouped_by_target: dict[str, dict[tuple[Any, ...], dict[str, Any]]] = defaultdict(dict)
    base_graphs_by_target: dict[str, list[TraversalGraph]] = defaultdict(list)

    for row in rows:
        tid = row["id"]
        target_room = int(row["native_room"])
        target_reg = str(row["region"])
        action_room = region_native_room_map().get(target_reg, target_room)
        allowed_action_rooms = {action_room, target_room}
        for wname in row["graphs"]:
            # Compile with area_keys=False for spec extraction; we compute live area keys dynamically.
            g = room_traversal_graph(tid, wname, False)
            base_graphs_by_target[tid].append(g)
            nmap = {n.key: n for n in g.nodes}
            placements_by_id = {p.identity: p for p in g.placements if p.identity is not None}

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
            for r in g.routes:
                cap = r.capability
                if cap is None or cap in _NON_SYNTHESIZABLE_CAPABILITIES:
                    continue
                if nmap[r.source].room != nmap[r.target].room or nmap[r.source].room not in allowed_action_rooms:
                    continue
                if r.required_equipment == frozenset({"Normal"}):
                    continue
                local_obj: Placement | None = None
                if r.uses_object is not None:
                    if cap != "frozen_enemy_hit":
                        continue
                    obj_p = placements_by_id.get(r.uses_object)
                    if (
                        obj_p is None
                        or obj_p.renewable
                        or obj_p.lifetime is not None
                        or obj_p.node != r.source
                        or nmap[obj_p.node].room not in allowed_action_rooms
                    ):
                        continue
                    local_obj = replace(obj_p, node="")
                cap_abs = CAPABILITY_ABILITIES.get(cap, frozenset())
                allowed = r.allowed_abilities
                eff_abs = allowed if allowed is not None else cap_abs
                if eff_abs <= frozenset({"Normal"}):
                    continue
                adv_only = (wname in row.get("advanced_graphs", ())) or (
                    bool(eff_abs - {"Normal"}) and (eff_abs - {"Normal"}) <= ADVANCED_ONLY_ABILITIES
                )
                gkey = (cap, r.water_state, r.opens, r.items, r.uses_object, local_obj, adv_only)
                existing = grouped_by_target[tid].get(gkey)
                if existing is None:
                    grouped_by_target[tid][gkey] = {
                        "capability": cap,
                        "water_state": r.water_state,
                        "allowed": allowed,
                        "opens": r.opens,
                        "items": r.items,
                        "uses_object": r.uses_object,
                        "local_obj": local_obj,
                        "adv_only": adv_only,
                    }
                else:
                    if existing["allowed"] is not None:
                        existing["allowed"] = (
                            None if allowed is None else (existing["allowed"] | allowed)
                        )

    def _eff_abilities(entry: dict[str, Any]) -> frozenset[str]:
        """Return effective copy abilities allowed for synthesized spec ``entry``."""
        allowed_abs: frozenset[str] | None = entry["allowed"]
        if allowed_abs is not None:
            return allowed_abs
        return CAPABILITY_ABILITIES.get(str(entry["capability"]), frozenset())

    specs_by_target: dict[str, list[TerminalActionSpec]] = defaultdict(list)
    for tid, entries_by_key in grouped_by_target.items():
        non_adv_eff: dict[tuple[Any, ...], frozenset[str]] = {}
        for entry in entries_by_key.values():
            if not entry["adv_only"]:
                bkey = (
                    entry["capability"],
                    entry["water_state"],
                    entry["opens"],
                    entry["items"],
                    entry["uses_object"],
                    entry["local_obj"],
                )
                non_adv_eff[bkey] = _eff_abilities(entry)
        for entry in entries_by_key.values():
            if entry["adv_only"]:
                bkey = (
                    entry["capability"],
                    entry["water_state"],
                    entry["opens"],
                    entry["items"],
                    entry["uses_object"],
                    entry["local_obj"],
                )
                if bkey in non_adv_eff and non_adv_eff[bkey] >= _eff_abilities(entry):
                    continue
            specs_by_target[tid].append(
                TerminalActionSpec(
                    capability=entry["capability"],
                    water_state=entry["water_state"],
                    allowed_abilities=entry["allowed"],
                    opens=entry["opens"],
                    local_items=entry["items"],
                    advanced_only=entry["adv_only"],
                    uses_object=entry["uses_object"],
                    local_object_placement=entry["local_obj"],
                )
            )

    # Fallback terminal specs for rows whose vanilla graph used non-carry capabilities only
    # (already covered by single-room witnesses!).
    return (
        tuple(origins_seen.values()),
        {k: tuple(v) for k, v in specs_by_target.items()},
        {k: tuple(v) for k, v in base_graphs_by_target.items()},
    )


def _is_single_room_graph(g: TraversalGraph, target_room: int) -> bool:
    """Return True if ``g`` contains only nodes inside ``target_room`` and no room transitions."""
    if any(r.room_transition for r in g.routes):
        return False
    return all(n.room == target_room for n in g.nodes)


def _vanilla_graph_matches_live(g: TraversalGraph, live_room_edges: Collection[tuple[int, int]]) -> bool:
    """Return True if every cross-room edge used by ``g`` still matches ``live_room_edges``."""
    nmap = {n.key: n.room for n in g.nodes}
    for r in g.routes:
        sr = nmap[r.source]
        tr = nmap[r.target]
        if sr != tr or r.room_transition:
            if sr != tr and (sr, tr) not in live_room_edges:
                return False
    return True


def _vanilla_target_key_from_entrance(
    ex_name: str,
    key_by_name: dict[str, str],
    fallback_dst: str,
) -> str:
    """Extract the vanilla destination region key encoded in an entrance name."""
    if " [" in ex_name and " -> " in ex_name:
        base_target_label = ex_name.split(" -> ", 1)[1].rsplit(" [", 1)[0]
        return key_by_name.get(base_target_label, base_target_label)
    if " -> " in ex_name:
        target_label = ex_name.split(" -> ", 1)[1]
        return key_by_name.get(target_label, target_label)
    return fallback_dst


def compute_unchanged_room_edges(
    world: "KirbyAmWorld",
    regions_by_key: dict[str, Region] | None = None,
) -> frozenset[tuple[int, int]]:
    """Return cross-room native edges whose entrance still leads to its vanilla target."""
    nat_map = region_native_room_map()
    key_by_name = getattr(world, "_region_key_by_name", {})
    if regions_by_key is None:
        regions_by_key = {
            key_by_name.get(reg.name, reg.name): reg
            for reg in world.multiworld.get_regions(world.player)
        }
    unchanged: set[tuple[int, int]] = set()
    for src_name, src_reg in regions_by_key.items():
        if src_name == "REGION_CENTRAL_RETURN":
            continue
        src_room = nat_map.get(src_name)
        if src_room is None:
            continue
        for ex in src_reg.exits:
            dst_reg = ex.connected_region
            if dst_reg is None:
                continue
            dst_name = key_by_name.get(dst_reg.name, dst_reg.name)
            if (
                dst_name == "REGION_CENTRAL_RETURN"
                or "(Phone L)" in ex.name
                or "__PHONE_RETURN" in ex.name
            ):
                continue
            dst_room = nat_map.get(dst_name)
            if dst_room is None or src_room == dst_room:
                continue
            if dst_name == _vanilla_target_key_from_entrance(ex.name, key_by_name, dst_name):
                unchanged.add((src_room, dst_room))
    return frozenset(unchanged)


@lru_cache(maxsize=1)
def _non_check_compartments_by_room() -> dict[int, frozenset[str]]:
    """Map native room ID -> all non-ROOM_CHECK region keys in that room."""
    nat_map = region_native_room_map()
    grouped: dict[int, set[str]] = defaultdict(set)
    for reg_key in kirby_data.regions:
        if reg_key == "REGION_CENTRAL_RETURN" or "__ROOM_CHECK" in reg_key:
            continue
        room_id = nat_map.get(reg_key)
        if room_id is not None:
            grouped[room_id].add(reg_key)
    return {room_id: frozenset(keys) for room_id, keys in grouped.items()}


def _effective_targets() -> tuple[dict[str, Any], ...]:
    """Return all static and dynamic cross-room traversal targets deduplicated by ID."""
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
    keyed_area_entrances = area_key_entrance_area_ids_for_world(world) if area_keys else {}

    origins_by_region: dict[str, list[OriginSource]] = defaultdict(list)
    for src in origins:
        origins_by_region[src.region].append(src)

    key_by_name = getattr(world, "_region_key_by_name", {})
    regions_by_key = getattr(world, "_regions_by_key", None)
    if not isinstance(regions_by_key, dict):
        regions_by_key = {key_by_name.get(k, k): v for k, v in regions.items()}

    # Build reverse adjacency across the live post-ER graph + live/unchanged native room edges.
    live_room_edges: set[tuple[int, int]] = set()
    unchanged_room_edges: set[tuple[int, int]] = set()
    # dst_region -> list[(src_region, edge_spec, is_room_transition)]
    rev_adj: dict[str, list[tuple[str, _StaticEdgeSpec, bool]]] = defaultdict(list)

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
            vanilla_target_key = _vanilla_target_key_from_entrance(ex.name, key_by_name, dst_name)
            if src_room is not None and dst_room is not None and src_room != dst_room:
                live_room_edges.add((src_room, dst_room))
                if dst_name == vanilla_target_key:
                    unchanged_room_edges.add((src_room, dst_room))

            # Only walk reverse BFS over exits whose vanilla/structural gate (before ER) is pure items,
            # carry-compatible movement/water/block checks, or intra-room carry capabilities.
            lookup_key = (src_name, vanilla_target_key)
            edge_spec = static_edge_items.get(lookup_key, _StaticEdgeSpec(frozenset()))
            if edge_spec is None:
                continue

            eff_items = set(edge_spec.items)
            if area_keys:
                key_area_id = keyed_area_entrances.get(ex.name)
                if key_area_id is not None:
                    eff_items.add(AREA_KEY_LABEL_BY_AREA_ID[key_area_id])

            # Random Starting Mirror gates CENTRAL_CIRCLE -> ROOM_1_01 when enabled
            if world.options.random_starting_mirror.value and ex.name == STARTING_MIRROR_ENTRANCE:
                eff_items.add(STARTING_MIRROR_ITEM)

            if world._combine_area_keys_and_hub_connections_enabled():
                from .area_keys import effective_hub_connection_item_label
                eff_items = {effective_hub_connection_item_label(item, combined=True) for item in eff_items}

            is_rt = src_room is not None and dst_room is not None and src_room != dst_room
            eff_spec = _StaticEdgeSpec(
                items=frozenset(eff_items),
                intra_cap=edge_spec.intra_cap,
                water_state=edge_spec.water_state,
                movement=edge_spec.movement,
                required_equipment=edge_spec.required_equipment,
            )
            rev_adj[dst_name].append((src_name, eff_spec, is_rt))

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
            if _is_single_room_graph(g, target_room) or _vanilla_graph_matches_live(g, unchanged_room_edges):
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
        unchanged_room_edges=frozenset(unchanged_room_edges),
    )
    world._dynamic_traversal_bundle = bundle
    return bundle


def _edge_compatible_abilities(
    e_spec: _StaticEdgeSpec,
    current_abs: frozenset[str],
) -> frozenset[str]:
    """Narrow ``current_abs`` to copy abilities compatible with ``e_spec``."""
    out = current_abs
    if e_spec.intra_cap is not None:
        out = out & CAPABILITY_ABILITIES.get(e_spec.intra_cap, frozenset())
    if e_spec.required_equipment is not None:
        out = out & e_spec.required_equipment
    if e_spec.movement is not None:
        out = out - MOVEMENT_RESTRICTIONS[e_spec.movement]
    return out


def _synthesize_carry_graphs(
    *,
    target_region: str,
    target_room: int,
    specs: list[TerminalActionSpec],
    rev_adj: dict[str, list[tuple[str, _StaticEdgeSpec, bool]]],
    origins_by_region: dict[str, list[OriginSource]],
    nat_map: dict[str, int],
    carry_limit: int,
) -> list[TraversalGraph]:
    """Synthesize carry witnesses from audited origin sources using per-spec 2-BFS."""
    specs_by_abs: dict[frozenset[str], list[TerminalActionSpec]] = defaultdict(list)
    for sp in specs:
        spec_abs = (
            sp.allowed_abilities
            if sp.allowed_abilities is not None
            else CAPABILITY_ABILITIES.get(sp.capability, frozenset())
        )
        if spec_abs:
            specs_by_abs[spec_abs].append(sp)

    def _reconstruct_path(
        orig_reg: str,
        next_map: dict[str, tuple[str, _StaticEdgeSpec, bool]],
    ) -> tuple[list[str], list[tuple[_StaticEdgeSpec, bool]]] | None:
        """Reconstruct a cycle-free region and edge sequence from ``orig_reg`` to target."""
        path_regs: list[str] = [orig_reg]
        path_edges: list[tuple[_StaticEdgeSpec, bool]] = []
        cursor = orig_reg
        max_steps = max(carry_limit + 16, 32)
        while cursor != target_region:
            step = next_map.get(cursor)
            if step is None or len(path_regs) > max_steps:
                return None
            nxt, e_spec, is_rt = step
            if nxt in path_regs:
                return None
            path_edges.append((e_spec, is_rt))
            path_regs.append(nxt)
            cursor = nxt
        if len(path_regs) == 1:
            return None
        return path_regs, path_edges

    synthesized: list[TraversalGraph] = []
    seen_source_cap_path: set[
        tuple[str, str, str, frozenset[str] | None, str | None, tuple[str, ...]]
    ] = set()

    for spec_abs, group_specs in specs_by_abs.items():
        # 1. Clean 0-1 BFS: zero ability narrowing (no swim/ladder/block/intra_cap pollution)
        clean_hops: dict[str, int] = {target_region: 0}
        clean_next: dict[str, tuple[str, _StaticEdgeSpec, bool]] = {}
        cq: deque[tuple[str, int]] = deque([(target_region, 0)])
        while cq:
            curr, hops = cq.popleft()
            if hops > clean_hops.get(curr, carry_limit + 1):
                continue
            curr_room = nat_map.get(curr, -1)
            for prev_reg, e_spec, is_rt in rev_adj.get(curr, ()):
                if _edge_compatible_abilities(e_spec, spec_abs) != spec_abs:
                    continue
                step_cost = (
                    int(counts_as_carry_transition(nat_map.get(prev_reg, -1), curr_room))
                    if is_rt else 0
                )
                nhops = hops + step_cost
                if nhops > carry_limit:
                    continue
                if nhops < clean_hops.get(prev_reg, carry_limit + 1):
                    clean_hops[prev_reg] = nhops
                    clean_next[prev_reg] = (curr, e_spec, is_rt)
                    if step_cost > 0:
                        cq.append((prev_reg, nhops))
                    else:
                        cq.appendleft((prev_reg, nhops))

        # 2. Compatible 0-1 BFS: track compatible abilities so dual-capable abilities can cross gated pockets
        compat_hops: dict[str, int] = {target_region: 0}
        compat_abs: dict[str, frozenset[str]] = {target_region: spec_abs}
        compat_next: dict[str, tuple[str, _StaticEdgeSpec, bool]] = {}
        kq: deque[tuple[str, int]] = deque([(target_region, 0)])
        while kq:
            curr, hops = kq.popleft()
            if hops > compat_hops.get(curr, carry_limit + 1):
                continue
            curr_room = nat_map.get(curr, -1)
            cur_abs = compat_abs[curr]
            for prev_reg, e_spec, is_rt in rev_adj.get(curr, ()):
                next_abs = _edge_compatible_abilities(e_spec, cur_abs)
                if not next_abs:
                    continue
                step_cost = (
                    int(counts_as_carry_transition(nat_map.get(prev_reg, -1), curr_room))
                    if is_rt else 0
                )
                nhops = hops + step_cost
                if nhops > carry_limit:
                    continue
                best_h = compat_hops.get(prev_reg, carry_limit + 1)
                if nhops < best_h or (nhops == best_h and next_abs > compat_abs.get(prev_reg, frozenset())):
                    compat_hops[prev_reg] = nhops
                    compat_abs[prev_reg] = next_abs
                    compat_next[prev_reg] = (curr, e_spec, is_rt)
                    if step_cost > 0:
                        kq.append((prev_reg, nhops))
                    else:
                        kq.appendleft((prev_reg, nhops))

        candidate_regs = sorted(
            ((clean_hops.keys() | compat_hops.keys()) & origins_by_region.keys()),
            key=lambda r: (min(clean_hops.get(r, 999), compat_hops.get(r, 999)), r),
        )

        for orig_reg in candidate_regs:
            candidate_paths: list[tuple[list[str], list[tuple[_StaticEdgeSpec, bool]]]] = []
            if orig_reg in clean_hops:
                reconstructed = _reconstruct_path(orig_reg, clean_next)
                if reconstructed is not None:
                    candidate_paths.append(reconstructed)
            if orig_reg in compat_hops and (
                orig_reg not in clean_hops or compat_hops[orig_reg] < clean_hops[orig_reg]
            ):
                reconstructed = _reconstruct_path(orig_reg, compat_next)
                if reconstructed is not None:
                    candidate_paths.append(reconstructed)

            for path_regs, path_edges in candidate_paths:
                node_rooms = [int(nat_map.get(reg_name, target_room)) for reg_name in path_regs]
                nodes_list: list[Node] = [
                    Node(f"dyn_{i}", node_rooms[i])
                    for i in range(len(path_regs))
                ]
                carry_routes_list: list[Route] = []
                for i, (e_spec, is_rt) in enumerate(path_edges):
                    if e_spec.intra_cap is not None and (is_rt or node_rooms[i] != node_rooms[i + 1]):
                        clear_key = f"dyn_{i}_clear"
                        nodes_list.append(Node(clear_key, node_rooms[i]))
                        carry_routes_list.append(
                            Route(
                                source=f"dyn_{i}",
                                target=clear_key,
                                capability=e_spec.intra_cap,
                                water_state=e_spec.water_state,
                                movement=e_spec.movement,
                                required_equipment=e_spec.required_equipment,
                                room_transition=False,
                            )
                        )
                        carry_routes_list.append(
                            Route(
                                source=clear_key,
                                target=f"dyn_{i + 1}",
                                capability=None,
                                items=e_spec.items,
                                room_transition=is_rt,
                            )
                        )
                    else:
                        carry_routes_list.append(
                            Route(
                                source=f"dyn_{i}",
                                target=f"dyn_{i + 1}",
                                capability=e_spec.intra_cap,
                                items=e_spec.items,
                                water_state=e_spec.water_state,
                                movement=e_spec.movement,
                                required_equipment=e_spec.required_equipment,
                                room_transition=is_rt,
                            )
                        )
                nodes = tuple(nodes_list) + (Node("dyn_done", target_room),)
                carry_routes = tuple(carry_routes_list)
                last_node_key = f"dyn_{len(path_regs) - 1}"
                path_sig = tuple(path_regs)

                for src in origins_by_region[orig_reg]:
                    if orig_reg == "REGION_COPY_ABILITY_ROOM/MAIN":
                        statue_grant = _STATUE_DEFAULTS.get(src.source_key, (None, None))[1]
                        if statue_grant not in spec_abs:
                            continue
                    for spec in group_specs:
                        cap_key = (
                            orig_reg,
                            src.source_key,
                            spec.capability,
                            spec.allowed_abilities,
                            spec.uses_object,
                            path_sig,
                        )
                        if cap_key in seen_source_cap_path:
                            continue
                        seen_source_cap_path.add(cap_key)
                        term_route = Route(
                            source=last_node_key,
                            target="dyn_done",
                            capability=spec.capability,
                            water_state=spec.water_state,
                            allowed_abilities=spec.allowed_abilities,
                            uses_object=spec.uses_object,
                            opens=spec.opens,
                            items=spec.local_items,
                        )
                        placement = Placement(
                            node="dyn_0",
                            source_key=src.source_key,
                            requirements=src.requirements,
                            source_choices=src.source_choices,
                            renewable=src.renewable,
                        )
                        placements: tuple[Placement, ...] = (
                            (placement, replace(spec.local_object_placement, node=last_node_key))
                            if spec.local_object_placement is not None
                            else (placement,)
                        )
                        try:
                            synthesized.append(
                                TraversalGraph(
                                    nodes=nodes,
                                    routes=carry_routes + (term_route,),
                                    placements=placements,
                                    starts=(Position("dyn_0"),),
                                    required_targets=frozenset({"dyn_done"}),
                                    access_region=orig_reg,
                                    requires_all_hub_switches=src.requires_all_hub_switches,
                                )
                            )
                        except ValueError:
                            continue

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
    compartments = _non_check_compartments_by_room().get(src_room, frozenset())
    if len(compartments) > 1 and g.access_region != target_reg:
        if not (tid == "normal_210_to_209_upper" and target_reg == "REGION_PEPPERMINT_PALACE/ROOM_7_05"):
            return None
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
    if src_room != target_room:
        target_room_node_keys = {n.key for n in kept_nodes if n.room == target_room}
        if (
            target_room_node_keys
            and not any(p.node in target_room_node_keys for p in g.placements)
            and not any(r.source in target_room_node_keys for r in kept_routes)
            and all(
                r.room_transition
                and r.capability is None
                and not r.items
                and not r.opens
                and not r.revives_lifetimes
                and not r.activates_lifetimes
                and not r.ends_lifetimes
                for r in kept_routes
                if r.target in target_room_node_keys
            )
        ):
            kept_nodes = tuple(
                Node(n.key, src_room) if n.key in target_room_node_keys else n
                for n in kept_nodes
            )
            kept_routes = tuple(
                replace(r, room_transition=False, resets_room_instance=False)
                if r.target in target_room_node_keys
                else r
                for r in kept_routes
            )
    starts = tuple(Position(k) for k in dict.fromkeys(entry_keys))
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
