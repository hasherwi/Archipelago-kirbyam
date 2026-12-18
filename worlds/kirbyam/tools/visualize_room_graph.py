"""Room-transition graph visualizer for Kirby & The Amazing Mirror ER seeds.

Generates static SVG/PNG diagrams and standalone interactive HTML viewers where:
- Nodes represent physical rooms, classified into four customizable style options:
  ``normal``, ``boss_arena``, ``hub_room``, and ``check_room``.
- Edges represent room transitions, clearly distinguishing ``bidirectional``
  (A <-> B) and ``unidirectional`` (A -> B) connections.
- Central Circle (native room 801) is always pinned at the exact center ``(0, 0)``.
"""
from __future__ import annotations

import argparse
import dataclasses
import html
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


def _ensure_kirbyam_import_env() -> None:
    """Configure Archipelago imports so only ``kirbyam`` is loaded without prompts."""
    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    # worlds/__init__.py only honors AP_TEST_WORLDS when pytest or unittest is in sys.modules.
    import unittest  # noqa: F401

    os.environ.setdefault("AP_TEST_WORLDS", "kirbyam")
    import ModuleUpdate

    ModuleUpdate.update_ran = True


_ensure_kirbyam_import_env()

from worlds.kirbyam.data import LocationCategory, data as kirby_data, format_region_label  # noqa: E402
from worlds.kirbyam.dynamic_traversal import _HUB_REGION_BY_ROOM, region_native_room_map  # noqa: E402
from worlds.kirbyam.room_randomizer import (  # noqa: E402
    RoomTransitionPlan,
    load_transition_portals,
    portals_by_id,
)

CENTRAL_CIRCLE_ROOM_ID = 801
TUTORIAL_INTRO_ROOMS = frozenset({803, 804, 805})
GOAL_GAME_STUB_ROOMS = frozenset({980, 981, 982})

NODE_STYLE_KEYS: tuple[str, ...] = ("normal", "boss_arena", "hub_room", "check_room")
VALID_SHAPES: tuple[str, ...] = ("circle", "diamond", "hexagon", "square", "star")

_CHECK_CATEGORIES = frozenset({
    LocationCategory.MAP_CHEST,
    LocationCategory.VITALITY_CHEST,
    LocationCategory.SOUND_PLAYER_CHEST,
    LocationCategory.HUB_SWITCH,
    LocationCategory.LEVER,
    LocationCategory.MINOR_CHEST,
    LocationCategory.GOAL_GAME,
})

_AREA_SHORT_CODE: dict[str, str] = {
    "Rainbow Route": "RR",
    "Moonlight Mansion": "MM",
    "Cabbage Cavern": "CC",
    "Mustard Mountain": "MuM",
    "Carrot Castle": "CaC",
    "Olive Ocean": "OO",
    "Peppermint Palace": "PP",
    "Radish Ruins": "RaR",
    "Candy Constellation": "CoC",
    "Dimension Mirror": "DM",
    "Copy Ability Room": "Copy",
    "Tutorial": "Tut",
    "Goal Game": "Goal",
}


@dataclass(frozen=True)
class NodeStyleSpec:
    """Visual styling options for one room category."""

    label: str
    fill: str
    stroke: str
    shape: str = "circle"
    radius: float = 7.0
    stroke_width: float = 1.6

    def __post_init__(self) -> None:
        """Validate style node shape and positive radius."""
        if self.shape not in VALID_SHAPES:
            raise ValueError(f"Unsupported node shape {self.shape!r}; expected one of {VALID_SHAPES}")
        if self.radius <= 0:
            raise ValueError(f"Node radius must be positive, got {self.radius}")

    def to_dict(self) -> dict[str, Any]:
        """Serialize this node style specification to a JSON-friendly dictionary."""
        return asdict(self)

    @classmethod
    def from_mapping(cls, base: "NodeStyleSpec", overrides: Mapping[str, Any]) -> "NodeStyleSpec":
        """Create a style specification by overlaying ``overrides`` onto ``base``."""
        return cls(
            label=str(overrides.get("label", base.label)),
            fill=str(overrides.get("fill", base.fill)),
            stroke=str(overrides.get("stroke", base.stroke)),
            shape=str(overrides.get("shape", base.shape)),
            radius=float(overrides.get("radius", base.radius)),
            stroke_width=float(overrides.get("stroke_width", base.stroke_width)),
        )


@dataclass(frozen=True)
class EdgeStyleSpec:
    """Visual styling options for bidirectional or unidirectional edges."""

    label: str
    color: str
    width: float
    opacity: float
    dasharray: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize this edge style specification to a JSON-friendly dictionary."""
        return asdict(self)

    @classmethod
    def from_mapping(cls, base: "EdgeStyleSpec", overrides: Mapping[str, Any]) -> "EdgeStyleSpec":
        """Create an edge style specification by overlaying ``overrides`` onto ``base``."""
        return cls(
            label=str(overrides.get("label", base.label)),
            color=str(overrides.get("color", base.color)),
            width=float(overrides.get("width", base.width)),
            opacity=float(overrides.get("opacity", base.opacity)),
            dasharray=str(overrides.get("dasharray", base.dasharray)),
        )


@dataclass(frozen=True)
class GraphStyleConfig:
    """Complete style configuration for nodes, edges, and canvas theme."""

    theme: str
    background: str
    ring_color: str
    text_color: str
    muted_text_color: str
    label_bg: str
    label_border: str
    central_halo_color: str
    central_radius: float
    node_styles: dict[str, NodeStyleSpec]
    bidirectional_edge: EdgeStyleSpec
    unidirectional_edge: EdgeStyleSpec

    def __post_init__(self) -> None:
        """Verify that every required node style category is configured."""
        missing = [k for k in NODE_STYLE_KEYS if k not in self.node_styles]
        if missing:
            raise ValueError(f"GraphStyleConfig missing required node style options: {missing}")

    @classmethod
    def preset(cls, theme: str = "dark") -> "GraphStyleConfig":
        """Return the built-in ``dark`` or ``light`` graph style preset."""
        if theme == "light":
            return cls(
                theme="light",
                background="#f8fafc",
                ring_color="#cbd5e1",
                text_color="#0f172a",
                muted_text_color="#475569",
                label_bg="#ffffff",
                label_border="#94a3b8",
                central_halo_color="#0284c7",
                central_radius=21.0,
                node_styles={
                    "normal": NodeStyleSpec(
                        label="Normal Room",
                        fill="#64748b",
                        stroke="#f8fafc",
                        shape="circle",
                        radius=6.2,
                        stroke_width=1.4,
                    ),
                    "boss_arena": NodeStyleSpec(
                        label="Boss Arena",
                        fill="#dc2626",
                        stroke="#7f1d1d",
                        shape="diamond",
                        radius=14.0,
                        stroke_width=2.0,
                    ),
                    "hub_room": NodeStyleSpec(
                        label="Hub Room / Central Circle",
                        fill="#0891b2",
                        stroke="#164e63",
                        shape="hexagon",
                        radius=12.5,
                        stroke_width=2.0,
                    ),
                    "check_room": NodeStyleSpec(
                        label="Room with Other Checks",
                        fill="#d97706",
                        stroke="#78350f",
                        shape="square",
                        radius=8.0,
                        stroke_width=1.6,
                    ),
                },
                bidirectional_edge=EdgeStyleSpec(
                    label="Bidirectional (A <-> B)",
                    color="#0284c7",
                    width=1.7,
                    opacity=0.62,
                    dasharray="",
                ),
                unidirectional_edge=EdgeStyleSpec(
                    label="Unidirectional (A -> B)",
                    color="#e11d48",
                    width=1.35,
                    opacity=0.58,
                    dasharray="",
                ),
            )
        if theme != "dark":
            raise ValueError(f"Unknown theme {theme!r}; expected 'dark' or 'light'")
        return cls(
            theme="dark",
            background="#090f1d",
            ring_color="#1e293b",
            text_color="#f1f5f9",
            muted_text_color="#94a3b8",
            label_bg="#0f172a",
            label_border="#334155",
            central_halo_color="#38bdf8",
            central_radius=21.0,
            node_styles={
                "normal": NodeStyleSpec(
                    label="Normal Room",
                    fill="#64748b",
                    stroke="#cbd5e1",
                    shape="circle",
                    radius=6.2,
                    stroke_width=1.3,
                ),
                "boss_arena": NodeStyleSpec(
                    label="Boss Arena",
                    fill="#ef4444",
                    stroke="#fecaca",
                    shape="diamond",
                    radius=14.0,
                    stroke_width=2.0,
                ),
                "hub_room": NodeStyleSpec(
                    label="Hub Room / Central Circle",
                    fill="#06b6d4",
                    stroke="#cffafe",
                    shape="hexagon",
                    radius=12.5,
                    stroke_width=2.0,
                ),
                "check_room": NodeStyleSpec(
                    label="Room with Other Checks",
                    fill="#f59e0b",
                    stroke="#fef3c7",
                    shape="square",
                    radius=8.0,
                    stroke_width=1.5,
                ),
            },
            bidirectional_edge=EdgeStyleSpec(
                label="Bidirectional (A <-> B)",
                color="#38bdf8",
                width=1.65,
                opacity=0.62,
                dasharray="",
            ),
            unidirectional_edge=EdgeStyleSpec(
                label="Unidirectional (A -> B)",
                color="#fb7185",
                width=1.35,
                opacity=0.56,
                dasharray="",
            ),
        )

    def with_overrides(self, raw: Mapping[str, Any]) -> "GraphStyleConfig":
        """Return a new GraphStyleConfig applying partial JSON/dict overrides."""
        node_styles = dict(self.node_styles)
        raw_nodes = raw.get("node_styles", raw)
        if isinstance(raw_nodes, Mapping):
            for key in NODE_STYLE_KEYS:
                if key in raw_nodes and isinstance(raw_nodes[key], Mapping):
                    node_styles[key] = NodeStyleSpec.from_mapping(node_styles[key], raw_nodes[key])

        bidir = self.bidirectional_edge
        if isinstance(raw.get("bidirectional_edge"), Mapping):
            bidir = EdgeStyleSpec.from_mapping(bidir, raw["bidirectional_edge"])
        unidir = self.unidirectional_edge
        if isinstance(raw.get("unidirectional_edge"), Mapping):
            unidir = EdgeStyleSpec.from_mapping(unidir, raw["unidirectional_edge"])

        return dataclasses.replace(
            self,
            background=str(raw.get("background", self.background)),
            ring_color=str(raw.get("ring_color", self.ring_color)),
            text_color=str(raw.get("text_color", self.text_color)),
            muted_text_color=str(raw.get("muted_text_color", self.muted_text_color)),
            label_bg=str(raw.get("label_bg", self.label_bg)),
            label_border=str(raw.get("label_border", self.label_border)),
            central_halo_color=str(raw.get("central_halo_color", self.central_halo_color)),
            central_radius=float(raw.get("central_radius", self.central_radius)),
            node_styles=node_styles,
            bidirectional_edge=bidir,
            unidirectional_edge=unidir,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the complete graph style configuration to a dictionary."""
        return {
            "theme": self.theme,
            "background": self.background,
            "ring_color": self.ring_color,
            "text_color": self.text_color,
            "muted_text_color": self.muted_text_color,
            "label_bg": self.label_bg,
            "label_border": self.label_border,
            "central_halo_color": self.central_halo_color,
            "central_radius": self.central_radius,
            "node_styles": {k: self.node_styles[k].to_dict() for k in NODE_STYLE_KEYS},
            "bidirectional_edge": self.bidirectional_edge.to_dict(),
            "unidirectional_edge": self.unidirectional_edge.to_dict(),
        }


@dataclass
class RoomNode:
    """Single physical room node in the graph."""

    room_id: int
    label: str
    short_label: str
    area: str
    style_category: str  # One of NODE_STYLE_KEYS
    is_central_circle: bool
    checks: tuple[str, ...]
    check_categories: tuple[str, ...]
    hop_distance: int
    unreachable: bool
    x: float = 0.0
    y: float = 0.0
    angle: float = 0.0
    ring_radius: float = 0.0
    in_degree: int = 0
    out_degree: int = 0
    bidirectional_degree: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize this room node record to a JSON-friendly dictionary."""
        return asdict(self)


@dataclass
class RoomEdge:
    """Room-to-room transition edge classified as bidirectional or unidirectional."""

    source: int
    target: int
    directionality: str  # "bidirectional" or "unidirectional"
    forward_portals: tuple[str, ...]
    reverse_portals: tuple[str, ...]
    mechanisms: tuple[str, ...]
    randomized: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize this edge record to a JSON-friendly dictionary."""
        return asdict(self)


@dataclass
class RoomGraph:
    """Complete laid-out room transition graph for one seed or transition plan."""

    title: str
    seed: int | None
    mode: str
    options_summary: dict[str, Any]
    nodes: dict[int, RoomNode]
    edges: list[RoomEdge]
    ring_radii: dict[int, float]
    self_loop_count: int
    style_counts: dict[str, int] = field(default_factory=dict)
    edge_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the complete room transition graph to a JSON-friendly dictionary."""
        return {
            "title": self.title,
            "seed": self.seed,
            "mode": self.mode,
            "options_summary": self.options_summary,
            "nodes": [self.nodes[rid].to_dict() for rid in sorted(self.nodes)],
            "edges": [edge.to_dict() for edge in self.edges],
            "ring_radii": {str(k): v for k, v in sorted(self.ring_radii.items())},
            "self_loop_count": self.self_loop_count,
            "style_counts": dict(self.style_counts),
            "edge_counts": dict(self.edge_counts),
        }


def _build_room_metadata(
    native_rooms: Iterable[int],
) -> dict[int, dict[str, Any]]:
    """Gather human-readable names, areas, checks, and style category per room ID."""
    nat_map = region_native_room_map()
    regions_by_room: dict[int, list[str]] = defaultdict(list)
    for reg_key, rno in nat_map.items():
        regions_by_room[rno].append(reg_key)

    checks_by_room: dict[int, list[tuple[str, str]]] = defaultdict(list)
    boss_rooms: set[int] = set()
    check_rooms: set[int] = set()
    for loc_key, loc_def in kirby_data.locations.items():
        if loc_key == "GOAL_HIDDEN_AREA_BOSS":
            continue
        if loc_def.category == LocationCategory.MINOR_CHEST and loc_def.source_rom_offset is None:
            continue
        rno = nat_map.get(loc_def.parent_region)
        if rno is None:
            continue
        if loc_def.category == LocationCategory.BOSS_DEFEAT:
            boss_rooms.add(rno)
            checks_by_room[rno].append((loc_def.category.name, loc_def.label))
        elif loc_def.category in _CHECK_CATEGORIES:
            check_rooms.add(rno)
            checks_by_room[rno].append((loc_def.category.name, loc_def.label))
        elif loc_def.category == LocationCategory.GOAL:
            checks_by_room[rno].append((loc_def.category.name, loc_def.label))

    hub_rooms = set(_HUB_REGION_BY_ROOM.keys()) | {CENTRAL_CIRCLE_ROOM_ID}

    meta: dict[int, dict[str, Any]] = {}
    for rno in sorted(set(native_rooms)):
        reg_keys = sorted(regions_by_room.get(rno, ()))
        if rno == CENTRAL_CIRCLE_ROOM_ID:
            label = "Rainbow Route - Central Circle"
            short = "Central Circle (801)"
            area = "Rainbow Route"
        elif rno in GOAL_GAME_STUB_ROOMS:
            label = f"Goal Game ({rno})"
            short = f"Goal ({rno})"
            area = "Goal Game"
        elif rno in TUTORIAL_INTRO_ROOMS:
            label = f"Tutorial Stage ({rno})"
            short = f"Tut ({rno})"
            area = "Tutorial"
        elif reg_keys:
            base_reg = min(reg_keys, key=len)
            label = format_region_label(base_reg)
            area = label.split(" - ", 1)[0] if " - " in label else label
            short_area = _AREA_SHORT_CODE.get(area, area[:3])
            if " - " in label:
                tail = label.split(" - ", 1)[1]
                tail = (
                    tail.replace("Hub Room - ", "Hub ")
                    .replace("Hub Room", "Hub")
                    .replace("Boss Room", "Boss")
                    .replace("Room ", "R")
                )
                short = f"{short_area} {tail}"
            else:
                short = label
        else:
            label = f"Room {rno}"
            short = f"R{rno}"
            area = "Unknown"

        # Mutually exclusive precedence: boss_arena > hub_room > check_room > normal
        if rno in boss_rooms:
            style_category = "boss_arena"
        elif rno in hub_rooms:
            style_category = "hub_room"
        elif rno in check_rooms:
            style_category = "check_room"
        else:
            style_category = "normal"

        room_checks = sorted(checks_by_room.get(rno, ()))
        meta[rno] = {
            "label": label,
            "short_label": short,
            "area": area,
            "style_category": style_category,
            "is_central_circle": rno == CENTRAL_CIRCLE_ROOM_ID,
            "checks": tuple(lbl for _, lbl in room_checks),
            "check_categories": tuple(sorted({cat for cat, _ in room_checks})),
        }
    return meta


def compute_central_circle_layout(
    nodes: dict[int, RoomNode],
    edges: Sequence[RoomEdge],
    *,
    max_radius: float = 920.0,
) -> dict[int, float]:
    """Compute concentric BFS-radial coordinates with Central Circle (801) pinned at (0, 0).

    Returns ``{ring_hop: ring_radius}``.
    """
    if CENTRAL_CIRCLE_ROOM_ID not in nodes:
        raise ValueError(f"Central Circle room {CENTRAL_CIRCLE_ROOM_ID} must exist in graph nodes")

    adj_dir: dict[int, set[int]] = defaultdict(set)
    adj_undir: dict[int, set[int]] = defaultdict(set)
    bidir_neighbors: dict[int, set[int]] = defaultdict(set)
    for edge in edges:
        adj_dir[edge.source].add(edge.target)
        adj_undir[edge.source].add(edge.target)
        adj_undir[edge.target].add(edge.source)
        if edge.directionality == "bidirectional":
            adj_dir[edge.target].add(edge.source)
            bidir_neighbors[edge.source].add(edge.target)
            bidir_neighbors[edge.target].add(edge.source)

    # 1. Directed hop distance from Central Circle (801)
    hop: dict[int, int] = {CENTRAL_CIRCLE_ROOM_ID: 0}
    q: deque[int] = deque([CENTRAL_CIRCLE_ROOM_ID])
    while q:
        cur = q.popleft()
        for nxt in sorted(adj_dir.get(cur, ())):
            if nxt not in hop:
                hop[nxt] = hop[cur] + 1
                q.append(nxt)

    unreachable_nodes: set[int] = set()
    if len(hop) < len(nodes):
        # Fallback to undirected distance + outer ring for any unreachable nodes
        uhop: dict[int, int] = {CENTRAL_CIRCLE_ROOM_ID: 0}
        uq: deque[int] = deque([CENTRAL_CIRCLE_ROOM_ID])
        while uq:
            cur = uq.popleft()
            for nxt in sorted(adj_undir.get(cur, ())):
                if nxt not in uhop:
                    uhop[nxt] = uhop[cur] + 1
                    uq.append(nxt)
        max_known = max(hop.values()) if hop else 0
        for rid in sorted(nodes):
            if rid not in hop:
                unreachable_nodes.add(rid)
                hop[rid] = max(uhop.get(rid, max_known + 1), max_known + 1)

    for rid, node in nodes.items():
        node.hop_distance = hop[rid]
        node.unreachable = rid in unreachable_nodes

    rings: dict[int, list[int]] = defaultdict(list)
    for rid, d in hop.items():
        rings[d].append(rid)
    max_ring = max(rings) if rings else 0

    # 2. Deterministic BFS spanning tree for initial sector-based angular ordering
    tree_children: dict[int, list[int]] = defaultdict(list)
    visited = {CENTRAL_CIRCLE_ROOM_ID}
    tq: deque[int] = deque([CENTRAL_CIRCLE_ROOM_ID])
    while tq:
        cur = tq.popleft()
        candidates = sorted(
            adj_undir.get(cur, ()),
            key=lambda n: (
                hop[n],
                0 if n in bidir_neighbors.get(cur, ()) else 1,
                nodes[n].area,
                n,
            ),
        )
        for nxt in candidates:
            if nxt not in visited:
                visited.add(nxt)
                tree_children[cur].append(nxt)
                tq.append(nxt)

    # Ensure disconnected nodes get ordered deterministically too
    for rid in sorted(nodes):
        if rid not in visited:
            visited.add(rid)
            tree_children[CENTRAL_CIRCLE_ROOM_ID].append(rid)

    subtree_weight: dict[int, int] = {}

    def _calc_weight(u: int) -> int:
        """Compute recursive leaf weight of node ``u`` for angular wedge allocation."""
        children = tree_children.get(u, ())
        if not children:
            subtree_weight[u] = 1
            return 1
        total = sum(_calc_weight(c) for c in children)
        subtree_weight[u] = max(1, total)
        return subtree_weight[u]

    _calc_weight(CENTRAL_CIRCLE_ROOM_ID)

    # Place ring-1 neighbors sorted by area + room_id so areas form natural sectors
    ring1_children = sorted(
        tree_children.get(CENTRAL_CIRCLE_ROOM_ID, ()),
        key=lambda n: (nodes[n].area, 0 if nodes[n].style_category == "hub_room" else 1, n),
    )
    tree_children[CENTRAL_CIRCLE_ROOM_ID] = ring1_children

    angles: dict[int, float] = {CENTRAL_CIRCLE_ROOM_ID: 0.0}

    def _assign_angles(u: int, start_a: float, end_a: float) -> None:
        """Recursively assign angular sector midpoints to children of node ``u``."""
        children = tree_children.get(u, ())
        if not children:
            return
        total_w = sum(subtree_weight[c] for c in children)
        cur_a = start_a
        span = end_a - start_a
        for c in children:
            c_span = span * (subtree_weight[c] / total_w)
            mid = cur_a + 0.5 * c_span
            angles[c] = mid % (2.0 * math.pi)
            _assign_angles(c, cur_a, cur_a + c_span)
            cur_a += c_span

    _assign_angles(CENTRAL_CIRCLE_ROOM_ID, -math.pi / 2.0, 1.5 * math.pi)

    # 3. Circular-mean barycenter sweeps to reduce edge crossings across rings
    for _sweep in range(10):
        ring_order = list(range(1, max_ring + 1)) + list(range(max_ring, 0, -1))
        for k in ring_order:
            ring_nodes = rings.get(k, [])
            if len(ring_nodes) <= 1:
                continue
            desired: list[tuple[float, int]] = []
            for u in ring_nodes:
                nbrs = [v for v in adj_undir.get(u, ()) if v != CENTRAL_CIRCLE_ROOM_ID]
                if not nbrs:
                    desired.append((angles[u], u))
                    continue
                sx = 0.0
                sy = 0.0
                total_weight = 0.0
                for v in nbrs:
                    # Prefer anchoring to inward ring (k-1) over same/outer ring
                    w = 2.0 if hop[v] < k else (1.0 if hop[v] == k else 0.7)
                    if v in bidir_neighbors.get(u, ()):
                        w *= 1.35
                    ang = angles[v]
                    sx += w * math.cos(ang)
                    sy += w * math.sin(ang)
                    total_weight += w
                if abs(sx) < 1e-6 and abs(sy) < 1e-6:
                    target_ang = angles[u]
                else:
                    target_ang = math.atan2(sy / total_weight, sx / total_weight) % (2.0 * math.pi)
                # Blend gently with current angle to avoid abrupt jumps
                cur_a = angles[u]
                bx = 0.35 * math.cos(cur_a) + 0.65 * math.cos(target_ang)
                by = 0.35 * math.sin(cur_a) + 0.65 * math.sin(target_ang)
                blended = math.atan2(by, bx) % (2.0 * math.pi)
                desired.append((blended, u))

            desired.sort(key=lambda item: (item[0], item[1]))
            # Preserve circular phase anchor near -pi/2 by rotating minimal offset
            n_ring = len(desired)
            step = (2.0 * math.pi) / n_ring
            mean_offset = sum(
                math.atan2(
                    math.sin(desired[i][0] - i * step),
                    math.cos(desired[i][0] - i * step),
                )
                for i in range(n_ring)
            ) / n_ring
            for i, (_ang, u) in enumerate(desired):
                angles[u] = (i * step + mean_offset) % (2.0 * math.pi)

    # 4. Density-aware concentric ring radii (ring 0 strictly at 0.0)
    ring_radii: dict[int, float] = {0: 0.0}
    if max_ring >= 1:
        min_ring_gap = 62.0
        min_arc_spacing = 24.0
        prev_r = 0.0
        for k in range(1, max_ring + 1):
            n_k = max(1, len(rings.get(k, ())))
            gap_req = 135.0 if k == 1 else min_ring_gap
            circ_req = (n_k * min_arc_spacing) / (2.0 * math.pi)
            r_k = max(prev_r + gap_req, circ_req)
            ring_radii[k] = r_k
            prev_r = r_k
        raw_max = ring_radii[max_ring]
        if raw_max > 0:
            scale = max_radius / raw_max
            for k in range(1, max_ring + 1):
                ring_radii[k] *= scale

    # 5. Assign exact coordinates; Central Circle (801) strictly pinned to (0.0, 0.0)
    nodes[CENTRAL_CIRCLE_ROOM_ID].x = 0.0
    nodes[CENTRAL_CIRCLE_ROOM_ID].y = 0.0
    nodes[CENTRAL_CIRCLE_ROOM_ID].angle = 0.0
    nodes[CENTRAL_CIRCLE_ROOM_ID].ring_radius = 0.0

    for k in range(1, max_ring + 1):
        ring_nodes = sorted(rings.get(k, ()), key=lambda u: angles[u])
        base_r = ring_radii[k]
        stagger = 14.0 if len(ring_nodes) > 46 else 0.0
        for idx, rid in enumerate(ring_nodes):
            ang = angles[rid]
            r = base_r + (stagger if idx % 2 == 1 else -stagger)
            node = nodes[rid]
            node.angle = ang
            node.ring_radius = r
            node.x = r * math.cos(ang)
            node.y = r * math.sin(ang)

    return ring_radii


def build_room_graph(
    plan: RoomTransitionPlan | None,
    *,
    seed: int | None = None,
    title: str | None = None,
    include_special_rooms: bool = False,
    max_radius: float = 920.0,
) -> RoomGraph:
    """Build and lay out a ``RoomGraph`` from a ``RoomTransitionPlan`` (or vanilla when None)."""
    portals = load_transition_portals()
    pby_id = portals_by_id()

    directed_portals: dict[tuple[int, int], list[tuple[str, str, bool]]] = defaultdict(list)
    active_rooms: set[int] = {CENTRAL_CIRCLE_ROOM_ID}
    self_loop_count = 0

    for portal in portals:
        if not include_special_rooms:
            if portal.mechanism == "goal_game_door":
                continue
            if portal.source_native_room in TUTORIAL_INTRO_ROOMS:
                continue

        assigned_tgt = plan.portal_assignments.get(portal.portal_id) if plan is not None else None
        if assigned_tgt is not None:
            dst_room = pby_id[assigned_tgt].vanilla_dest_native_room
            is_randomized = assigned_tgt != portal.portal_id
        else:
            dst_room = portal.vanilla_dest_native_room
            is_randomized = False

        if not include_special_rooms and (dst_room in TUTORIAL_INTRO_ROOMS or dst_room in GOAL_GAME_STUB_ROOMS):
            continue

        src_room = portal.source_native_room
        active_rooms.add(src_room)
        active_rooms.add(dst_room)

        if src_room == dst_room:
            self_loop_count += 1
            continue

        directed_portals[(src_room, dst_room)].append((portal.portal_id, portal.mechanism, is_randomized))

    if include_special_rooms:
        # Include Dimension Mirror (909) if inspecting full room catalog
        active_rooms.add(909)

    room_meta = _build_room_metadata(active_rooms)
    nodes: dict[int, RoomNode] = {}
    for rid in sorted(active_rooms):
        m = room_meta[rid]
        nodes[rid] = RoomNode(
            room_id=rid,
            label=m["label"],
            short_label=m["short_label"],
            area=m["area"],
            style_category=m["style_category"],
            is_central_circle=m["is_central_circle"],
            checks=m["checks"],
            check_categories=m["check_categories"],
            hop_distance=0,
            unreachable=False,
        )

    edges: list[RoomEdge] = []
    seen_pairs: set[tuple[int, int]] = set()
    for (u, v), plist in sorted(directed_portals.items()):
        pair = (min(u, v), max(u, v))
        if pair in seen_pairs:
            continue
        if (v, u) in directed_portals:
            seen_pairs.add(pair)
            rev_list = directed_portals[(v, u)]
            mechs = tuple(sorted({item[1] for item in plist + rev_list}))
            randomized = any(item[2] for item in plist + rev_list)
            edges.append(
                RoomEdge(
                    source=pair[0],
                    target=pair[1],
                    directionality="bidirectional",
                    forward_portals=tuple(sorted(item[0] for item in directed_portals[(pair[0], pair[1])])),
                    reverse_portals=tuple(sorted(item[0] for item in directed_portals[(pair[1], pair[0])])),
                    mechanisms=mechs,
                    randomized=randomized,
                )
            )
        else:
            mechs = tuple(sorted({item[1] for item in plist}))
            randomized = any(item[2] for item in plist)
            edges.append(
                RoomEdge(
                    source=u,
                    target=v,
                    directionality="unidirectional",
                    forward_portals=tuple(sorted(item[0] for item in plist)),
                    reverse_portals=(),
                    mechanisms=mechs,
                    randomized=randomized,
                )
            )

    # Update degree metrics
    for edge in edges:
        if edge.directionality == "bidirectional":
            nodes[edge.source].bidirectional_degree += 1
            nodes[edge.target].bidirectional_degree += 1
            nodes[edge.source].in_degree += 1
            nodes[edge.source].out_degree += 1
            nodes[edge.target].in_degree += 1
            nodes[edge.target].out_degree += 1
        else:
            nodes[edge.source].out_degree += 1
            nodes[edge.target].in_degree += 1

    ring_radii = compute_central_circle_layout(nodes, edges, max_radius=max_radius)

    style_counts = dict(Counter(node.style_category for node in nodes.values()))
    for k in NODE_STYLE_KEYS:
        style_counts.setdefault(k, 0)
    edge_counts = {
        "bidirectional": sum(1 for e in edges if e.directionality == "bidirectional"),
        "unidirectional": sum(1 for e in edges if e.directionality == "unidirectional"),
    }

    if plan is None:
        mode = "vanilla"
        options_summary: dict[str, Any] = {"mode": "vanilla"}
    else:
        mode = plan.mode
        options_summary = {
            "mode": plan.mode,
            "coupled": plan.coupled,
            "hub_mirrors": plan.hub_mirrors,
            "bosses": plan.bosses,
            "warp_stars": plan.warp_stars,
            "cannons": plan.cannons,
            "randomized_portals": len(plan.portal_assignments),
        }

    resolved_title = title or (
        f"KirbyAM Room Graph — Seed {seed} ({mode})"
        if seed is not None
        else f"KirbyAM Room Graph ({mode})"
    )

    return RoomGraph(
        title=resolved_title,
        seed=seed,
        mode=mode,
        options_summary=options_summary,
        nodes=nodes,
        edges=edges,
        ring_radii=ring_radii,
        self_loop_count=self_loop_count,
        style_counts=style_counts,
        edge_counts=edge_counts,
    )


def generate_seed_plan(
    seed: int,
    *,
    mode: str = "coupled",
    hub_mirrors: bool = False,
    bosses: str = "keep_with_lobby",
    warp_stars: bool = True,
    cannons: bool = False,
    area_keys: bool = True,
    random_starting_mirror: bool = True,
) -> RoomTransitionPlan | None:
    """Generate a real KirbyAM multiworld ER ``RoomTransitionPlan`` for ``seed``."""
    _ensure_kirbyam_import_env()
    import logging
    from test.general import setup_multiworld
    from worlds.kirbyam import KirbyAmWorld
    from worlds.kirbyam.options import RoomTransitionBosses, RoomTransitionRandomization

    mode_map = {
        "off": RoomTransitionRandomization.option_off,
        "vanilla": RoomTransitionRandomization.option_off,
        "coupled": RoomTransitionRandomization.option_coupled,
        "uncoupled": RoomTransitionRandomization.option_uncoupled,
    }
    boss_map = {
        "keep_with_lobby": RoomTransitionBosses.option_keep_with_lobby,
        "shuffle_bosses": RoomTransitionBosses.option_shuffle_bosses,
        "mix_one_way": RoomTransitionBosses.option_mix_one_way,
    }
    if mode not in mode_map:
        raise ValueError(f"Unsupported ER mode {mode!r}; expected one of {tuple(mode_map)}")
    if bosses not in boss_map:
        raise ValueError(f"Unsupported boss ER option {bosses!r}; expected one of {tuple(boss_map)}")

    opts: dict[str, object] = {
        "experimental_room_transition_randomization": mode_map[mode],
        "experimental_room_transition_hub_mirrors": bool(hub_mirrors),
        "experimental_room_transition_bosses": boss_map[bosses],
        "experimental_room_transition_warp_stars": bool(warp_stars),
        "experimental_room_transition_cannons": bool(cannons),
        "area_keys": bool(area_keys),
        "random_starting_mirror": bool(random_starting_mirror),
    }

    prev_disable = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        mw = setup_multiworld(
            KirbyAmWorld,
            steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
            seed=seed,
            options=opts,
        )
    finally:
        logging.disable(prev_disable)

    world = mw.worlds[1]
    return world.room_transition_plan


def load_plan_from_json(path: str | Path) -> tuple[RoomTransitionPlan | None, int | None]:
    """Load a ``RoomTransitionPlan`` from a plan JSON file or Archipelago ``slot_data`` JSON."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}")
    seed = int(raw["seed"]) if isinstance(raw.get("seed"), int) else None
    if "room_transitions" in raw:
        rt = raw["room_transitions"]
        if rt is None:
            return None, seed
        return RoomTransitionPlan.from_dict(rt), seed
    if "portal_assignments" in raw:
        return RoomTransitionPlan.from_dict(raw), seed
    raise ValueError(f"JSON file {path} does not contain 'portal_assignments' or 'room_transitions'")


def _node_shape_svg(
    shape: str,
    cx: float,
    cy: float,
    r: float,
    *,
    fill: str,
    stroke: str,
    stroke_width: float,
    extra_attrs: str = "",
) -> str:
    """Render an SVG shape primitive centered at ``(cx, cy)`` for a room node."""
    if shape == "circle":
        return (
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.2f}" {extra_attrs}/>'
        )
    if shape == "square":
        side = r * 1.72
        rx = min(3.5, side * 0.22)
        return (
            f'<rect x="{cx - side / 2:.2f}" y="{cy - side / 2:.2f}" '
            f'width="{side:.2f}" height="{side:.2f}" rx="{rx:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.2f}" {extra_attrs}/>'
        )
    if shape == "diamond":
        d = r * 1.25
        pts = f"{cx:.2f},{cy - d:.2f} {cx + d:.2f},{cy:.2f} {cx:.2f},{cy + d:.2f} {cx - d:.2f},{cy:.2f}"
        return (
            f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{stroke_width:.2f}" stroke-linejoin="round" {extra_attrs}/>'
        )
    if shape == "hexagon":
        hr = r * 1.12
        pts = " ".join(
            f"{cx + hr * math.cos(math.radians(60 * i - 30)):.2f},{cy + hr * math.sin(math.radians(60 * i - 30)):.2f}"
            for i in range(6)
        )
        return (
            f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{stroke_width:.2f}" stroke-linejoin="round" {extra_attrs}/>'
        )
    if shape == "star":
        outer = r * 1.28
        inner = r * 0.56
        pts_list: list[str] = []
        for i in range(10):
            ang = math.radians(-90 + 36 * i)
            rad = outer if i % 2 == 0 else inner
            pts_list.append(f"{cx + rad * math.cos(ang):.2f},{cy + rad * math.sin(ang):.2f}")
        return (
            f'<polygon points="{" ".join(pts_list)}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{stroke_width:.2f}" stroke-linejoin="round" {extra_attrs}/>'
        )
    raise ValueError(f"Unsupported shape {shape!r}")


def _effective_node_radius(node: RoomNode, style: GraphStyleConfig) -> float:
    """Return the rendered radius for ``node`` under ``style``."""
    if node.is_central_circle:
        return style.central_radius
    return style.node_styles[node.style_category].radius


def _edge_bezier_geometry(
    src: RoomNode,
    dst: RoomNode,
    *,
    cx: float,
    cy: float,
    r_src: float,
    r_dst: float,
    edge_index: int,
    edge_dir: str,
) -> tuple[float, float, float, float, float, float]:
    """Return trimmed quadratic Bézier (sx, sy, qx, qy, ex, ey) stopping cleanly outside nodes."""
    x1, y1 = cx + src.x, cy + src.y
    x2, y2 = cx + dst.x, cy + dst.y
    dx, dy = x2 - x1, y2 - y1
    dist = math.hypot(dx, dy)
    if dist < 1e-4:
        return x1, y1, x1, y1, x2, y2

    mx, my = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    nx, ny = -dy / dist, dx / dist

    # Curve edges smoothly: push chords away from Central Circle (cx, cy) so center stays clear
    to_center_x, to_center_y = mx - cx, my - cy
    dot_norm = to_center_x * nx + to_center_y * ny
    sign = 1.0 if dot_norm >= 0 else -1.0
    if abs(dot_norm) < 25.0:
        sign = 1.0 if (edge_index % 2 == 0) else -1.0

    # Stronger bow for long cross-ring chords, gentler for short radial hops
    bow = min(72.0, max(12.0, dist * (0.11 if edge_dir == "unidirectional" else 0.08)))
    qx = mx + sign * nx * bow
    qy = my + sign * ny * bow

    # Trim endpoints along exact Bézier end-tangents so arrowheads sit cleanly outside nodes
    ts_x, ts_y = qx - x1, qy - y1
    ts_len = math.hypot(ts_x, ts_y) or 1.0
    te_x, te_y = x2 - qx, y2 - qy
    te_len = math.hypot(te_x, te_y) or 1.0

    pad_src = r_src + (4.5 if edge_dir == "bidirectional" else 2.5)
    pad_dst = r_dst + 4.5
    sx = x1 + (ts_x / ts_len) * min(pad_src, dist * 0.35)
    sy = y1 + (ts_y / ts_len) * min(pad_src, dist * 0.35)
    ex = x2 - (te_x / te_len) * min(pad_dst, dist * 0.35)
    ey = y2 - (te_y / te_len) * min(pad_dst, dist * 0.35)
    return sx, sy, qx, qy, ex, ey


def _place_landmark_labels(
    graph: RoomGraph,
    style: GraphStyleConfig,
    *,
    cx: float,
    cy: float,
    show_labels: str,
) -> list[tuple[int, float, float, str, str]]:
    """Compute non-overlapping label positions [(room_id, lx, ly, anchor, text)]."""
    if show_labels == "none":
        return []

    if show_labels == "all":
        target_ids = sorted(graph.nodes)
    else:
        # "landmarks": Central Circle, all Hub Rooms, all Boss Arenas
        target_ids = sorted(
            rid
            for rid, node in graph.nodes.items()
            if node.is_central_circle or node.style_category in ("hub_room", "boss_arena")
        )

    placed_boxes: list[tuple[float, float, float, float]] = []
    labels: list[tuple[int, float, float, str, str]] = []

    # Place Central Circle first right below the center node
    for rid in sorted(target_ids, key=lambda r: (0 if r == CENTRAL_CIRCLE_ROOM_ID else 1, graph.nodes[r].ring_radius, r)):
        node = graph.nodes[rid]
        px, py = cx + node.x, cy + node.y
        r = _effective_node_radius(node, style)
        text = node.short_label
        est_w = max(44.0, len(text) * 6.8 + 14.0)
        est_h = 20.0

        if node.is_central_circle:
            lx, ly = px, py + r + 20.0
            anchor = "middle"
            placed_boxes.append((lx - est_w / 2, ly - est_h / 2, lx + est_w / 2, ly + est_h / 2))
            labels.append((rid, lx, ly, anchor, text))
            continue

        # Try outward radial placement, then slight tangential offsets
        base_ang = node.angle
        best_pos: tuple[float, float, str, tuple[float, float, float, float]] | None = None
        for dist_mul in (1.0, 1.8, 2.7, 3.6):
            for ang_off in (0.0, 0.25, -0.25, 0.52, -0.52, math.pi):
                ang = base_ang + ang_off
                offset = r + 15.0 * dist_mul
                tx = px + offset * math.cos(ang)
                ty = py + offset * math.sin(ang)
                cos_a = math.cos(ang)
                if cos_a > 0.25:
                    anchor = "start"
                    box = (tx - 4.0, ty - est_h / 2, tx + est_w, ty + est_h / 2)
                elif cos_a < -0.25:
                    anchor = "end"
                    box = (tx - est_w, ty - est_h / 2, tx + 4.0, ty + est_h / 2)
                else:
                    anchor = "middle"
                    box = (tx - est_w / 2, ty - est_h / 2, tx + est_w / 2, ty + est_h / 2)

                # Keep inside horizontal plot bounds
                if box[0] < 20.0 or box[2] > cx * 2.0 - 20.0:
                    continue

                overlaps = any(
                    not (box[2] < ob[0] or box[0] > ob[2] or box[3] < ob[1] or box[1] > ob[3])
                    for ob in placed_boxes
                )
                if not overlaps:
                    best_pos = (tx, ty, anchor, box)
                    break
            if best_pos is not None:
                break

        if best_pos is None:
            cos_a = math.cos(base_ang)
            anchor = "start" if cos_a > 0.2 else ("end" if cos_a < -0.2 else "middle")
            tx = px + (r + 14.0) * math.cos(base_ang)
            ty = py + (r + 14.0) * math.sin(base_ang)
            best_pos = (tx, ty, anchor, (tx - est_w / 2, ty - est_h / 2, tx + est_w / 2, ty + est_h / 2))

        placed_boxes.append(best_pos[3])
        labels.append((rid, best_pos[0], best_pos[1], best_pos[2], text))

    return labels


def render_svg(
    graph: RoomGraph,
    *,
    style: GraphStyleConfig | None = None,
    width: int = 2200,
    show_labels: str = "landmarks",
) -> str:
    """Render a ``RoomGraph`` to a self-contained SVG string."""
    cfg = style or GraphStyleConfig.preset("dark")
    if show_labels not in ("landmarks", "all", "none"):
        raise ValueError(f"Unsupported show_labels mode {show_labels!r}")

    header_h = 128
    footer_h = 148
    plot_size = width
    height = header_h + plot_size + footer_h
    cx = plot_size / 2.0
    cy = header_h + plot_size / 2.0

    max_node_r = max((node.ring_radius for node in graph.nodes.values()), default=1.0)
    scale = (920.0 / max_node_r) if max_node_r > 0 and abs(max_node_r - 920.0) > 1.0 else 1.0
    # Re-scale positions proportionally if width != 2200
    canvas_scale = (width / 2200.0) * scale

    def _pos(node: RoomNode) -> tuple[float, float]:
        """Compute scaled SVG canvas coordinates for ``node``."""
        if node.is_central_circle:
            return cx, cy
        return cx + node.x * canvas_scale, cy + node.y * canvas_scale

    # Scale temporarily for geometry if needed
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Inter, ui-sans-serif, system-ui, -apple-system, sans-serif">',
        "<defs>",
        f'  <marker id="arrow-unidir" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="7.5" markerHeight="7.5" orient="auto" markerUnits="userSpaceOnUse">'
        f'<path d="M 0 1.2 L 9.5 5 L 0 8.8 L 2.2 5 z" fill="{cfg.unidirectional_edge.color}"/></marker>',
        f'  <marker id="arrow-bidir-end" viewBox="0 0 10 10" refX="8.2" refY="5" '
        f'markerWidth="6.5" markerHeight="6.5" orient="auto" markerUnits="userSpaceOnUse">'
        f'<path d="M 0 1.5 L 9 5 L 0 8.5 L 2 5 z" fill="{cfg.bidirectional_edge.color}"/></marker>',
        f'  <marker id="arrow-bidir-start" viewBox="0 0 10 10" refX="1.8" refY="5" '
        f'markerWidth="6.5" markerHeight="6.5" orient="auto" markerUnits="userSpaceOnUse">'
        f'<path d="M 10 1.5 L 1 5 L 10 8.5 L 8 5 z" fill="{cfg.bidirectional_edge.color}"/></marker>',
        "</defs>",
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{cfg.background}"/>',
    ]

    # Header bar
    opts = graph.options_summary
    opts_text = (
        f"Mode: {graph.mode}  |  Hub Mirrors: {'ON' if opts.get('hub_mirrors') else 'OFF'}  |  "
        f"Bosses: {opts.get('bosses', 'vanilla')}  |  Warp Stars: {'ON' if opts.get('warp_stars') else 'OFF'}  |  "
        f"Cannons: {'ON' if opts.get('cannons') else 'OFF'}"
        if graph.mode != "vanilla"
        else "Mode: vanilla (unshuffled baseline)"
    )
    stats_text = (
        f"{len(graph.nodes)} rooms  •  "
        f"{graph.edge_counts['bidirectional']} bidirectional (↔)  •  "
        f"{graph.edge_counts['unidirectional']} unidirectional (→)  •  "
        f"Max hops from Central Circle: {max((n.hop_distance for n in graph.nodes.values()), default=0)}"
    )
    parts.extend([
        f'<text x="{cx:.1f}" y="52" text-anchor="middle" fill="{cfg.text_color}" '
        f'font-size="32" font-weight="700">{html.escape(graph.title)}</text>',
        f'<text x="{cx:.1f}" y="84" text-anchor="middle" fill="{cfg.muted_text_color}" '
        f'font-size="18" font-weight="500">{html.escape(opts_text)}</text>',
        f'<text x="{cx:.1f}" y="110" text-anchor="middle" fill="{cfg.central_halo_color}" '
        f'font-size="16" font-weight="600">{html.escape(stats_text)}</text>',
        f'<line x1="60" y1="{header_h - 6}" x2="{width - 60}" y2="{header_h - 6}" '
        f'stroke="{cfg.ring_color}" stroke-width="1.5"/>',
    ])

    # Concentric hop rings centered at Central Circle (cx, cy)
    parts.append('<g id="hop-rings">')
    for hop_k, rad in sorted(graph.ring_radii.items()):
        if hop_k == 0 or rad <= 0:
            continue
        sr = rad * canvas_scale
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{sr:.2f}" fill="none" '
            f'stroke="{cfg.ring_color}" stroke-width="1.2" stroke-dasharray="5 7"/>'
        )
        parts.append(
            f'<text x="{cx + 5:.1f}" y="{cy - sr - 5:.1f}" fill="{cfg.muted_text_color}" '
            f'font-size="12" font-weight="600" opacity="0.78">{hop_k}h</text>'
        )
    # Central Circle center halo rings
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{cfg.central_radius + 16:.1f}" fill="none" '
        f'stroke="{cfg.central_halo_color}" stroke-width="1.6" stroke-opacity="0.42" stroke-dasharray="4 4"/>'
    )
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{cfg.central_radius + 7:.1f}" fill="none" '
        f'stroke="{cfg.central_halo_color}" stroke-width="2.0" stroke-opacity="0.75"/>'
    )
    parts.append("</g>")

    # Edges: render unidirectional first (slightly softer if dense), then bidirectional
    total_edges = len(graph.edges)
    dense_scale = 0.85 if total_edges > 420 else 1.0

    # Temporarily create scaled view coordinates for edge/label placement
    scaled_nodes: dict[int, RoomNode] = {}
    for rid, n in graph.nodes.items():
        if n.is_central_circle:
            scaled_nodes[rid] = dataclasses.replace(n, x=0.0, y=0.0)
        else:
            scaled_nodes[rid] = dataclasses.replace(n, x=n.x * canvas_scale, y=n.y * canvas_scale)

    parts.append('<g id="edges-unidirectional">')
    ue = cfg.unidirectional_edge
    u_dash = f' stroke-dasharray="{ue.dasharray}"' if ue.dasharray else ""
    for idx, edge in enumerate(graph.edges):
        if edge.directionality != "unidirectional":
            continue
        src = scaled_nodes[edge.source]
        dst = scaled_nodes[edge.target]
        sx, sy, qx, qy, ex, ey = _edge_bezier_geometry(
            src,
            dst,
            cx=cx,
            cy=cy,
            r_src=_effective_node_radius(src, cfg),
            r_dst=_effective_node_radius(dst, cfg),
            edge_index=idx,
            edge_dir="unidirectional",
        )
        parts.append(
            f'<path d="M {sx:.2f} {sy:.2f} Q {qx:.2f} {qy:.2f} {ex:.2f} {ey:.2f}" '
            f'fill="none" stroke="{ue.color}" stroke-width="{ue.width:.2f}" '
            f'stroke-opacity="{ue.opacity * dense_scale:.2f}"{u_dash} '
            f'marker-end="url(#arrow-unidir)"/>'
        )
    parts.append("</g>")

    parts.append('<g id="edges-bidirectional">')
    be = cfg.bidirectional_edge
    b_dash = f' stroke-dasharray="{be.dasharray}"' if be.dasharray else ""
    for idx, edge in enumerate(graph.edges):
        if edge.directionality != "bidirectional":
            continue
        src = scaled_nodes[edge.source]
        dst = scaled_nodes[edge.target]
        sx, sy, qx, qy, ex, ey = _edge_bezier_geometry(
            src,
            dst,
            cx=cx,
            cy=cy,
            r_src=_effective_node_radius(src, cfg),
            r_dst=_effective_node_radius(dst, cfg),
            edge_index=idx,
            edge_dir="bidirectional",
        )
        parts.append(
            f'<path d="M {sx:.2f} {sy:.2f} Q {qx:.2f} {qy:.2f} {ex:.2f} {ey:.2f}" '
            f'fill="none" stroke="{be.color}" stroke-width="{be.width:.2f}" '
            f'stroke-opacity="{be.opacity:.2f}"{b_dash} '
            f'marker-start="url(#arrow-bidir-start)" marker-end="url(#arrow-bidir-end)"/>'
        )
    parts.append("</g>")

    # Nodes drawn in order: normal -> check_room -> hub_room -> boss_arena -> Central Circle
    draw_order = {"normal": 0, "check_room": 1, "hub_room": 2, "boss_arena": 3}
    ordered_nodes = sorted(
        scaled_nodes.values(),
        key=lambda n: (1 if n.is_central_circle else 0, draw_order[n.style_category], n.room_id),
    )

    parts.append('<g id="nodes">')
    for node in ordered_nodes:
        px, py = cx + node.x, cy + node.y
        ns = cfg.node_styles[node.style_category]
        rad = cfg.central_radius if node.is_central_circle else ns.radius
        sw = 3.0 if node.is_central_circle else ns.stroke_width
        stroke = cfg.central_halo_color if node.is_central_circle else ns.stroke
        shape_svg = _node_shape_svg(
            ns.shape,
            px,
            py,
            rad,
            fill=ns.fill,
            stroke=stroke,
            stroke_width=sw,
            extra_attrs=f'data-room-id="{node.room_id}"',
        )
        parts.append(shape_svg)
        if node.is_central_circle:
            parts.append(
                f'<text x="{px:.2f}" y="{py + 4.5:.2f}" text-anchor="middle" '
                f'fill="#ffffff" font-size="11.5" font-weight="800">801</text>'
            )
    parts.append("</g>")

    # Labels
    scaled_graph = dataclasses.replace(graph, nodes=scaled_nodes)
    labels = _place_landmark_labels(scaled_graph, cfg, cx=cx, cy=cy, show_labels=show_labels)
    if labels:
        parts.append('<g id="labels">')
        for rid, lx, ly, anchor, text in labels:
            node = scaled_nodes[rid]
            is_center = node.is_central_circle
            font_sz = 14.5 if is_center else (12.0 if node.style_category == "boss_arena" else 11.2)
            box_w = max(42.0, len(text) * (font_sz * 0.57) + 12.0)
            box_h = font_sz + 8.0
            if anchor == "start":
                bx = lx - 5.0
            elif anchor == "end":
                bx = lx - box_w + 5.0
            else:
                bx = lx - box_w / 2.0
            by = ly - box_h / 2.0
            border = cfg.central_halo_color if is_center else cfg.label_border
            parts.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" '
                f'rx="5" fill="{cfg.label_bg}" fill-opacity="0.88" stroke="{border}" stroke-width="1.1"/>'
            )
            parts.append(
                f'<text x="{lx:.1f}" y="{ly + font_sz * 0.34:.1f}" text-anchor="{anchor}" '
                f'fill="{cfg.text_color}" font-size="{font_sz:.1f}" '
                f'font-weight="{"700" if is_center else "600"}">{html.escape(text)}</text>'
            )
        parts.append("</g>")

    # Bottom Legend strip (no overlap with plot area)
    ly_top = header_h + plot_size + 12
    parts.append(
        f'<rect x="44" y="{ly_top}" width="{width - 88}" height="{footer_h - 26}" '
        f'rx="14" fill="{cfg.label_bg}" stroke="{cfg.label_border}" stroke-width="1.5"/>'
    )

    # Row 1: 4 Node Style Options
    row1_y = ly_top + 42
    col_x = 95.0
    col_step = (width - 190.0) / 4.0
    parts.append('<g id="legend-nodes">')
    for idx, key in enumerate(NODE_STYLE_KEYS):
        ns = cfg.node_styles[key]
        sx = col_x + idx * col_step
        parts.append(
            _node_shape_svg(
                ns.shape,
                sx,
                row1_y,
                min(13.0, max(8.0, ns.radius)),
                fill=ns.fill,
                stroke=ns.stroke,
                stroke_width=ns.stroke_width,
            )
        )
        count = graph.style_counts.get(key, 0)
        parts.append(
            f'<text x="{sx + 24:.1f}" y="{row1_y + 5.5:.1f}" fill="{cfg.text_color}" '
            f'font-size="16.5" font-weight="600">{html.escape(ns.label)} ({count})</text>'
        )
    parts.append("</g>")

    # Row 2: Bidirectional vs Unidirectional Edges + Central Circle indicator
    row2_y = ly_top + 90
    parts.append('<g id="legend-edges">')
    # Bidirectional sample
    bx0 = 95.0
    parts.append(
        f'<line x1="{bx0}" y1="{row2_y}" x2="{bx0 + 68}" y2="{row2_y}" '
        f'stroke="{be.color}" stroke-width="2.6" '
        f'marker-start="url(#arrow-bidir-start)" marker-end="url(#arrow-bidir-end)"/>'
    )
    parts.append(
        f'<text x="{bx0 + 84}" y="{row2_y + 5.5}" fill="{cfg.text_color}" font-size="16.5" font-weight="600">'
        f'{html.escape(be.label)} — {graph.edge_counts["bidirectional"]} edges</text>'
    )
    # Unidirectional sample
    ux0 = width * 0.36
    parts.append(
        f'<line x1="{ux0:.1f}" y1="{row2_y}" x2="{ux0 + 68:.1f}" y2="{row2_y}" '
        f'stroke="{ue.color}" stroke-width="2.4" marker-end="url(#arrow-unidir)"/>'
    )
    parts.append(
        f'<text x="{ux0 + 84:.1f}" y="{row2_y + 5.5}" fill="{cfg.text_color}" font-size="16.5" font-weight="600">'
        f'{html.escape(ue.label)} — {graph.edge_counts["unidirectional"]} edges</text>'
    )
    # Center anchor sample
    cx0 = width * 0.69
    hub_ns = cfg.node_styles["hub_room"]
    parts.append(
        f'<circle cx="{cx0:.1f}" cy="{row2_y}" r="14" fill="none" stroke="{cfg.central_halo_color}" '
        f'stroke-width="2" stroke-dasharray="3 3"/>'
    )
    parts.append(
        _node_shape_svg(hub_ns.shape, cx0, row2_y, 9.5, fill=hub_ns.fill, stroke=cfg.central_halo_color, stroke_width=2.0)
    )
    parts.append(
        f'<text x="{cx0 + 24:.1f}" y="{row2_y + 5.5}" fill="{cfg.text_color}" font-size="16.5" font-weight="600">'
        f'Center Anchor: Central Circle (801) at (0, 0)</text>'
    )
    parts.append("</g>")

    parts.append("</svg>")
    return "\n".join(parts)


def render_png(
    svg_content: str,
    output_path: str | Path,
    *,
    width: int = 2200,
    height: int = 2476,
) -> Path:
    """Rasterize an SVG graph to PNG via headless Chrome (with Playwright fallback)."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    html_doc = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<style>html,body{margin:0;padding:0;overflow:hidden;background:transparent;}svg{display:block;}</style>"
        f"</head><body>{svg_content}</body></html>"
    )

    with tempfile.TemporaryDirectory(prefix="kirbyam_graph_") as tmpdir:
        tmp_html = Path(tmpdir) / "graph.html"
        tmp_html.write_text(html_doc, encoding="utf-8")

        chrome_bin = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
        if chrome_bin:
            cmd = [
                chrome_bin,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--hide-scrollbars",
                "--force-device-scale-factor=1",
                f"--window-size={width},{height}",
                f"--screenshot={out}",
                tmp_html.as_uri(),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                return out

        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
                page.goto(tmp_html.as_uri())
                page.screenshot(path=str(out), full_page=True)
                browser.close()
            return out
        except Exception as exc:
            raise RuntimeError(
                f"Failed to rasterize PNG via Chrome or Playwright: {exc}"
            ) from exc


def render_html(
    graphs: Sequence[RoomGraph],
    *,
    style: GraphStyleConfig | None = None,
    title: str = "KirbyAM Room Transition Graph Visualizer",
) -> str:
    """Render a self-contained interactive HTML/SVG viewer for one or more ``RoomGraph`` objects."""
    if not graphs:
        raise ValueError("render_html requires at least one RoomGraph")
    cfg = style or GraphStyleConfig.preset("dark")
    payload_json = json.dumps(
        {
            "graphs": [g.to_dict() for g in graphs],
            "defaultStyle": cfg.to_dict(),
        },
        separators=(",", ":"),
    ).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title)}</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <style>
    .graph-canvas {{ touch-action: none; user-select: none; }}
    .node-hit {{ cursor: pointer; }}
    .node-hit:hover {{ filter: brightness(1.25); }}
  </style>
</head>
<body class="bg-[var(--background,#0b1120)] text-[var(--foreground,#f1f5f9)] antialiased m-0 p-0">
  <div class="max-w-[1520px] mx-auto p-3 sm:p-5 space-y-4 min-w-0">
    <!-- Top Header & Seed Tabs -->
    <div class="bg-[var(--card,#111827)] border border-[var(--border,#1f2937)] rounded-xl p-4 flex flex-col gap-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0">
          <h1 class="text-lg sm:text-xl font-bold tracking-tight">{html.escape(title)}</h1>
          <p id="seed-subtitle" class="text-xs sm:text-sm text-[var(--muted-foreground,#94a3b8)] mt-0.5"></p>
        </div>
        <div id="seed-tabs" class="flex flex-wrap gap-2"></div>
      </div>
      <!-- Quick Metrics Strip -->
      <div id="metrics-strip" class="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2 text-xs"></div>
    </div>

    <!-- Main Layout: Graph Viewport + Side Inspector / Style Controls -->
    <div class="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
      <!-- Graph Pane -->
      <div class="lg:col-span-8 bg-[var(--card,#111827)] border border-[var(--border,#1f2937)] rounded-xl overflow-hidden flex flex-col min-w-0">
        <div class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b border-[var(--border,#1f2937)] text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <input id="room-search" type="search" placeholder="Search room name or ID (e.g. 801, Boss)..."
              class="px-2.5 py-1.5 rounded-lg bg-[var(--background,#0b1120)] border border-[var(--border,#334155)] text-xs w-56 sm:w-64 focus:outline-none" />
            <select id="label-mode" class="px-2 py-1.5 rounded-lg bg-[var(--background,#0b1120)] border border-[var(--border,#334155)] text-xs">
              <option value="landmarks">Labels: Landmarks</option>
              <option value="all">Labels: All Rooms</option>
              <option value="none">Labels: None</option>
            </select>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <label class="inline-flex items-center gap-1 cursor-pointer">
              <input id="toggle-bidir" type="checkbox" checked class="accent-[var(--primary,#38bdf8)]" />
              <span>Bidirectional (&#8596;)</span>
            </label>
            <label class="inline-flex items-center gap-1 cursor-pointer">
              <input id="toggle-unidir" type="checkbox" checked class="accent-[var(--primary,#fb7185)]" />
              <span>Unidirectional (&#8594;)</span>
            </label>
            <label class="inline-flex items-center gap-1 cursor-pointer">
              <input id="toggle-rings" type="checkbox" checked class="accent-[var(--primary,#38bdf8)]" />
              <span>Hop Rings</span>
            </label>
            <button id="btn-reset-view" type="button"
              class="px-2.5 py-1 rounded-lg border border-[var(--border,#334155)] hover:opacity-80 font-medium">
              Reset View
            </button>
          </div>
        </div>
        <div class="relative w-full aspect-square max-h-[760px] overflow-hidden">
          <svg id="graph-svg" class="graph-canvas w-full h-full" viewBox="-1040 -1040 2080 2080"></svg>
          <div id="hover-pill"
            class="hidden pointer-events-none absolute top-3 left-3 px-3 py-1.5 rounded-lg text-xs border border-[var(--border,#334155)] bg-[var(--card,#111827)] shadow-lg"></div>
        </div>
      </div>

      <!-- Controls + Room Inspector -->
      <div class="lg:col-span-4 space-y-4 min-w-0">
        <!-- Four Node Style Options -->
        <div class="bg-[var(--card,#111827)] border border-[var(--border,#1f2937)] rounded-xl p-4 space-y-3">
          <div class="flex items-center justify-between">
            <h2 class="text-sm font-semibold">Four Node Style Options</h2>
            <button id="btn-reset-styles" type="button"
              class="text-xs text-[var(--muted-foreground,#94a3b8)] underline hover:opacity-80">Reset</button>
          </div>
          <div id="style-controls" class="space-y-2.5 text-xs"></div>
        </div>

        <!-- Edge Legend -->
        <div class="bg-[var(--card,#111827)] border border-[var(--border,#1f2937)] rounded-xl p-4 space-y-2 text-xs">
          <h2 class="text-sm font-semibold">Edge &amp; Layout Semantics</h2>
          <div class="flex items-center justify-between gap-2">
            <span class="flex items-center gap-2"><span id="swatch-bidir" class="inline-block w-6 h-0.5"></span>Bidirectional (&#8596;)</span>
            <span id="count-bidir" class="font-mono text-[var(--muted-foreground,#94a3b8)]"></span>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="flex items-center gap-2"><span id="swatch-unidir" class="inline-block w-6 h-0.5"></span>Unidirectional (&#8594;)</span>
            <span id="count-unidir" class="font-mono text-[var(--muted-foreground,#94a3b8)]"></span>
          </div>
          <p class="text-[var(--muted-foreground,#94a3b8)] pt-1">
            Central Circle (room 801) is pinned at exact center (0, 0); concentric rings mark shortest hop distance outward.
          </p>
        </div>

        <!-- Room Inspector -->
        <div class="bg-[var(--card,#111827)] border border-[var(--border,#1f2937)] rounded-xl p-4 space-y-2 text-xs">
          <h2 class="text-sm font-semibold">Room Inspector</h2>
          <div id="room-inspector" class="text-[var(--muted-foreground,#94a3b8)]">
            Click any room node to inspect checks and incoming/outgoing transitions.
          </div>
        </div>
      </div>
    </div>
  </div>

  <script>
  (() => {{
    const DATA = {payload_json};
    const STYLE_KEYS = ["normal", "boss_arena", "hub_room", "check_room"];
    const SHAPES = ["circle", "diamond", "hexagon", "square", "star"];
    let activeGraphIdx = 0;
    let selectedRoomId = 801;
    let styleState = JSON.parse(JSON.stringify(DATA.defaultStyle));
    let viewBox = {{ x: -1040, y: -1040, w: 2080, h: 2080 }};
    let isPanning = false;
    let panStart = {{ x: 0, y: 0 }};

    const svg = document.getElementById("graph-svg");
    const tabsEl = document.getElementById("seed-tabs");
    const subtitleEl = document.getElementById("seed-subtitle");
    const metricsEl = document.getElementById("metrics-strip");
    const styleControlsEl = document.getElementById("style-controls");
    const inspectorEl = document.getElementById("room-inspector");
    const hoverPill = document.getElementById("hover-pill");

    function themeVar(name, fallback) {{
      const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    }}

    function shapeMarkup(shape, cx, cy, r, fill, stroke, sw, extra = "") {{
      if (shape === "circle") {{
        return `<circle cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="${{r.toFixed(1)}}" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{sw}}" ${{extra}}/>`;
      }}
      if (shape === "square") {{
        const s = r * 1.72;
        return `<rect x="${{(cx - s / 2).toFixed(1)}}" y="${{(cy - s / 2).toFixed(1)}}" width="${{s.toFixed(1)}}" height="${{s.toFixed(1)}}" rx="3" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{sw}}" ${{extra}}/>`;
      }}
      if (shape === "diamond") {{
        const d = r * 1.25;
        return `<polygon points="${{cx}},${{cy - d}} ${{cx + d}},${{cy}} ${{cx}},${{cy + d}} ${{cx - d}},${{cy}}" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{sw}}" stroke-linejoin="round" ${{extra}}/>`;
      }}
      if (shape === "hexagon") {{
        const hr = r * 1.12;
        const pts = [];
        for (let i = 0; i < 6; i++) {{
          const a = (Math.PI / 180) * (60 * i - 30);
          pts.push(`${{(cx + hr * Math.cos(a)).toFixed(1)}},${{(cy + hr * Math.sin(a)).toFixed(1)}}`);
        }}
        return `<polygon points="${{pts.join(" ")}}" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{sw}}" stroke-linejoin="round" ${{extra}}/>`;
      }}
      const outer = r * 1.28, inner = r * 0.56, pts = [];
      for (let i = 0; i < 10; i++) {{
        const a = (Math.PI / 180) * (-90 + 36 * i);
        const rad = i % 2 === 0 ? outer : inner;
        pts.push(`${{(cx + rad * Math.cos(a)).toFixed(1)}},${{(cy + rad * Math.sin(a)).toFixed(1)}}`);
      }}
      return `<polygon points="${{pts.join(" ")}}" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{sw}}" stroke-linejoin="round" ${{extra}}/>`;
    }}

    function edgePath(src, dst, rSrc, rDst, idx, dir) {{
      const dx = dst.x - src.x, dy = dst.y - src.y;
      const dist = Math.hypot(dx, dy) || 1;
      const mx = (src.x + dst.x) * 0.5, my = (src.y + dst.y) * 0.5;
      const nx = -dy / dist, ny = dx / dist;
      const dot = mx * nx + my * ny;
      let sign = dot >= 0 ? 1 : -1;
      if (Math.abs(dot) < 25) sign = idx % 2 === 0 ? 1 : -1;
      const bow = Math.min(72, Math.max(12, dist * (dir === "unidirectional" ? 0.11 : 0.08)));
      const qx = mx + sign * nx * bow, qy = my + sign * ny * bow;
      const tsx = qx - src.x, tsy = qy - src.y, tsLen = Math.hypot(tsx, tsy) || 1;
      const tex = dst.x - qx, tey = dst.y - qy, teLen = Math.hypot(tex, tey) || 1;
      const pSrc = Math.min(rSrc + (dir === "bidirectional" ? 4.5 : 2.5), dist * 0.35);
      const pDst = Math.min(rDst + 4.5, dist * 0.35);
      const sx = src.x + (tsx / tsLen) * pSrc, sy = src.y + (tsy / tsLen) * pSrc;
      const ex = dst.x - (tex / teLen) * pDst, ey = dst.y - (tey / teLen) * pDst;
      return `M ${{sx.toFixed(1)}} ${{sy.toFixed(1)}} Q ${{qx.toFixed(1)}} ${{qy.toFixed(1)}} ${{ex.toFixed(1)}} ${{ey.toFixed(1)}}`;
    }}

    function renderTabs() {{
      tabsEl.innerHTML = "";
      DATA.graphs.forEach((g, idx) => {{
        const btn = document.createElement("button");
        btn.type = "button";
        const active = idx === activeGraphIdx;
        btn.className = `px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${{
          active
            ? "bg-[var(--primary,#0284c7)] text-[var(--primary-foreground,#ffffff)] border-transparent"
            : "bg-[var(--background,#0b1120)] border-[var(--border,#334155)] hover:opacity-80"
        }}`;
        btn.textContent = g.seed != null ? `Seed ${{g.seed}} (${{g.mode}})` : g.title;
        btn.onclick = () => {{
          activeGraphIdx = idx;
          selectedRoomId = 801;
          renderAll();
        }};
        tabsEl.appendChild(btn);
      }});
    }}

    function renderStyleControls() {{
      const g = DATA.graphs[activeGraphIdx];
      styleControlsEl.innerHTML = "";
      STYLE_KEYS.forEach((key) => {{
        const spec = styleState.node_styles[key];
        const count = g.style_counts[key] || 0;
        const row = document.createElement("div");
        row.className = "flex flex-wrap items-center justify-between gap-2 p-2 rounded-lg border border-[var(--border,#1f2937)] bg-[var(--background,#0b1120)]";
        row.innerHTML = `
          <div class="flex items-center gap-2 min-w-0">
            <input type="color" value="${{spec.fill}}" data-key="${{key}}" data-prop="fill" class="w-6 h-6 rounded border-0 bg-transparent cursor-pointer" />
            <span class="font-medium truncate">${{spec.label}} (${{count}})</span>
          </div>
          <div class="flex items-center gap-1.5">
            <select data-key="${{key}}" data-prop="shape" class="px-1.5 py-1 rounded border border-[var(--border,#334155)] bg-[var(--card,#111827)] text-xs">
              ${{SHAPES.map(s => `<option value="${{s}}" ${{s === spec.shape ? "selected" : ""}}>${{s}}</option>`).join("")}}
            </select>
            <input type="range" min="4" max="20" step="0.5" value="${{spec.radius}}" data-key="${{key}}" data-prop="radius" class="w-16 accent-[var(--primary,#38bdf8)]" />
          </div>
        `;
        styleControlsEl.appendChild(row);
      }});
      styleControlsEl.querySelectorAll("input, select").forEach((el) => {{
        el.oninput = (ev) => {{
          const t = ev.target;
          const k = t.dataset.key, p = t.dataset.prop;
          styleState.node_styles[k][p] = p === "radius" ? parseFloat(t.value) : t.value;
          renderGraph();
        }};
      }});
    }}

    function renderInspector() {{
      const g = DATA.graphs[activeGraphIdx];
      const byId = new Map(g.nodes.map(n => [n.room_id, n]));
      const node = byId.get(selectedRoomId);
      if (!node) return;
      const bidirNbrs = [];
      const outNbrs = [];
      const inNbrs = [];
      g.edges.forEach((e) => {{
        if (e.directionality === "bidirectional") {{
          if (e.source === node.room_id) bidirNbrs.push(byId.get(e.target));
          else if (e.target === node.room_id) bidirNbrs.push(byId.get(e.source));
        }} else {{
          if (e.source === node.room_id) outNbrs.push(byId.get(e.target));
          if (e.target === node.room_id) inNbrs.push(byId.get(e.source));
        }}
      }});
      const chips = (arr) => arr.length
        ? arr.map(r => `<button type="button" data-jump="${{r.room_id}}" class="px-2 py-0.5 rounded bg-[var(--background,#0b1120)] border border-[var(--border,#334155)] hover:opacity-80 text-left">${{r.short_label}} (${{r.room_id}})</button>`).join(" ")
        : `<span class="text-[var(--muted-foreground,#94a3b8)]">None</span>`;
      inspectorEl.innerHTML = `
        <div class="space-y-2 text-[var(--foreground,#f1f5f9)]">
          <div>
            <div class="font-bold text-sm">${{node.label}} (${{node.room_id}})</div>
            <div class="text-[var(--muted-foreground,#94a3b8)]">Style: ${{styleState.node_styles[node.style_category].label}} &bull; Hops from Central Circle: ${{node.hop_distance}} &bull; Pos: (${{node.x.toFixed(1)}}, ${{node.y.toFixed(1)}})</div>
          </div>
          <div><span class="font-semibold">Checks (${{node.checks.length}}):</span> ${{node.checks.length ? node.checks.join(", ") : "None"}}</div>
          <div><div class="font-semibold mb-1">Bidirectional (${{bidirNbrs.length}}):</div><div class="flex flex-wrap gap-1">${{chips(bidirNbrs)}}</div></div>
          <div><div class="font-semibold mb-1">Outgoing One-Way (${{outNbrs.length}}):</div><div class="flex flex-wrap gap-1">${{chips(outNbrs)}}</div></div>
          <div><div class="font-semibold mb-1">Incoming One-Way (${{inNbrs.length}}):</div><div class="flex flex-wrap gap-1">${{chips(inNbrs)}}</div></div>
        </div>
      `;
      inspectorEl.querySelectorAll("[data-jump]").forEach(btn => {{
        btn.onclick = () => {{
          selectedRoomId = parseInt(btn.dataset.jump, 10);
          renderGraph();
          renderInspector();
        }};
      }});
    }}

    function renderGraph() {{
      const g = DATA.graphs[activeGraphIdx];
      const byId = new Map(g.nodes.map(n => [n.room_id, n]));
      const showBidir = document.getElementById("toggle-bidir").checked;
      const showUnidir = document.getElementById("toggle-unidir").checked;
      const showRings = document.getElementById("toggle-rings").checked;
      const labelMode = document.getElementById("label-mode").value;
      const query = document.getElementById("room-search").value.trim().toLowerCase();

      const fg = themeVar("--foreground", styleState.text_color);
      const muted = themeVar("--muted-foreground", styleState.muted_text_color);
      const ringClr = themeVar("--border", styleState.ring_color);
      const cardBg = themeVar("--card", styleState.label_bg);
      const bidirColor = styleState.bidirectional_edge.color;
      const unidirColor = styleState.unidirectional_edge.color;
      const haloColor = styleState.central_halo_color;

      document.getElementById("swatch-bidir").style.backgroundColor = bidirColor;
      document.getElementById("swatch-unidir").style.backgroundColor = unidirColor;
      document.getElementById("count-bidir").textContent = `${{g.edge_counts.bidirectional}} edges`;
      document.getElementById("count-unidir").textContent = `${{g.edge_counts.unidirectional}} edges`;

      const opts = g.options_summary || {{}};
      subtitleEl.textContent = g.mode === "vanilla"
        ? "Vanilla transition baseline (unshuffled)"
        : `Mode: ${{g.mode}} | Hub Mirrors: ${{opts.hub_mirrors ? "ON" : "OFF"}} | Bosses: ${{opts.bosses}} | Warp Stars: ${{opts.warp_stars ? "ON" : "OFF"}} | Cannons: ${{opts.cannons ? "ON" : "OFF"}}`;

      const maxHop = Math.max(...g.nodes.map(n => n.hop_distance), 0);
      metricsEl.innerHTML = [
        ["Rooms", g.nodes.length],
        ["Bidirectional", g.edge_counts.bidirectional],
        ["Unidirectional", g.edge_counts.unidirectional],
        ["Max Hops", maxHop],
        ["Hub Rooms", g.style_counts.hub_room || 0],
        ["Boss Arenas", g.style_counts.boss_arena || 0],
      ].map(([k, v]) => `
        <div class="px-2.5 py-1.5 rounded-lg bg-[var(--background,#0b1120)] border border-[var(--border,#1f2937)]">
          <div class="text-[var(--muted-foreground,#94a3b8)]">${{k}}</div>
          <div class="font-bold text-sm tabular-nums">${{v}}</div>
        </div>
      `).join("");

      const out = [
        `<defs>`,
        `<marker id="u-end" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto" markerUnits="userSpaceOnUse"><path d="M 0 1.2 L 9.5 5 L 0 8.8 L 2.2 5 z" fill="${{unidirColor}}"/></marker>`,
        `<marker id="b-end" viewBox="0 0 10 10" refX="8.2" refY="5" markerWidth="6" markerHeight="6" orient="auto" markerUnits="userSpaceOnUse"><path d="M 0 1.5 L 9 5 L 0 8.5 L 2 5 z" fill="${{bidirColor}}"/></marker>`,
        `<marker id="b-start" viewBox="0 0 10 10" refX="1.8" refY="5" markerWidth="6" markerHeight="6" orient="auto" markerUnits="userSpaceOnUse"><path d="M 10 1.5 L 1 5 L 10 8.5 L 8 5 z" fill="${{bidirColor}}"/></marker>`,
        `</defs>`,
      ];

      if (showRings) {{
        Object.entries(g.ring_radii).forEach(([k, rad]) => {{
          if (k === "0" || rad <= 0) return;
          out.push(`<circle cx="0" cy="0" r="${{rad.toFixed(1)}}" fill="none" stroke="${{ringClr}}" stroke-width="1.1" stroke-dasharray="5 7" stroke-opacity="0.7"/>`);
          out.push(`<text x="5" y="${{(-rad - 5).toFixed(1)}}" fill="${{muted}}" font-size="12">${{k}}h</text>`);
        }});
      }}
      out.push(`<circle cx="0" cy="0" r="${{(styleState.central_radius + 14).toFixed(1)}}" fill="none" stroke="${{haloColor}}" stroke-width="1.8" stroke-dasharray="4 4" stroke-opacity="0.5"/>`);

      const rOf = (n) => n.is_central_circle ? styleState.central_radius : styleState.node_styles[n.style_category].radius;
      const connectedToSelected = new Set([selectedRoomId]);
      g.edges.forEach(e => {{
        if (e.source === selectedRoomId) connectedToSelected.add(e.target);
        if (e.target === selectedRoomId) connectedToSelected.add(e.source);
      }});

      g.edges.forEach((e, idx) => {{
        if (e.directionality === "unidirectional" && !showUnidir) return;
        if (e.directionality === "bidirectional" && !showBidir) return;
        const src = byId.get(e.source), dst = byId.get(e.target);
        const incident = e.source === selectedRoomId || e.target === selectedRoomId;
        const d = edgePath(src, dst, rOf(src), rOf(dst), idx, e.directionality);
        if (e.directionality === "bidirectional") {{
          out.push(`<path d="${{d}}" fill="none" stroke="${{bidirColor}}" stroke-width="${{incident ? 2.8 : 1.5}}" stroke-opacity="${{incident ? 0.95 : 0.48}}" marker-start="url(#b-start)" marker-end="url(#b-end)"/>`);
        }} else {{
          out.push(`<path d="${{d}}" fill="none" stroke="${{unidirColor}}" stroke-width="${{incident ? 2.6 : 1.25}}" stroke-opacity="${{incident ? 0.95 : 0.42}}" marker-end="url(#u-end)"/>`);
        }}
      }});

      const drawOrder = {{ normal: 0, check_room: 1, hub_room: 2, boss_arena: 3 }};
      const sortedNodes = [...g.nodes].sort((a, b) => (a.is_central_circle - b.is_central_circle) || (drawOrder[a.style_category] - drawOrder[b.style_category]) || (a.room_id - b.room_id));
      sortedNodes.forEach((n) => {{
        const ns = styleState.node_styles[n.style_category];
        const r = rOf(n);
        const matches = query && (n.label.toLowerCase().includes(query) || String(n.room_id).includes(query));
        const dimmed = query && !matches;
        const stroke = n.room_id === selectedRoomId ? "#ffffff" : (n.is_central_circle ? haloColor : ns.stroke);
        const sw = n.room_id === selectedRoomId ? 3.2 : (n.is_central_circle ? 2.8 : ns.stroke_width);
        out.push(shapeMarkup(ns.shape, n.x, n.y, matches ? r * 1.35 : r, ns.fill, stroke, sw, `class="node-hit" data-rid="${{n.room_id}}" opacity="${{dimmed ? 0.22 : 1}}"`));
        if (n.is_central_circle) {{
          out.push(`<text x="0" y="4.5" text-anchor="middle" fill="#ffffff" font-size="12" font-weight="800" pointer-events="none">801</text>`);
        }}
      }});

      if (labelMode !== "none") {{
        sortedNodes.forEach((n) => {{
          const show = labelMode === "all" || n.is_central_circle || n.style_category === "hub_room" || n.style_category === "boss_arena" || n.room_id === selectedRoomId;
          if (!show) return;
          const r = rOf(n);
          const ly = n.is_central_circle ? r + 20 : (n.y >= 0 ? n.y + r + 14 : n.y - r - 8);
          out.push(`<text x="${{n.x.toFixed(1)}}" y="${{ly.toFixed(1)}}" text-anchor="middle" fill="${{fg}}" stroke="${{cardBg}}" stroke-width="3.5" paint-order="stroke" font-size="${{n.is_central_circle ? 15 : 12}}" font-weight="600" pointer-events="none">${{n.short_label}}</text>`);
        }});
      }}

      svg.setAttribute("viewBox", `${{viewBox.x}} ${{viewBox.y}} ${{viewBox.w}} ${{viewBox.h}}`);
      svg.innerHTML = out.join("");

      svg.querySelectorAll("[data-rid]").forEach((el) => {{
        const rid = parseInt(el.dataset.rid, 10);
        const node = byId.get(rid);
        el.onclick = () => {{
          selectedRoomId = rid;
          renderGraph();
          renderInspector();
        }};
        el.onmouseenter = () => {{
          hoverPill.textContent = `${{node.label}} (${{node.room_id}}) • ${{node.hop_distance}} hops • ↔${{node.bidirectional_degree}} →${{node.out_degree - node.bidirectional_degree}} ←${{node.in_degree - node.bidirectional_degree}}`;
          hoverPill.classList.remove("hidden");
        }};
        el.onmouseleave = () => hoverPill.classList.add("hidden");
      }});
    }}

    function renderAll() {{
      renderTabs();
      renderStyleControls();
      renderGraph();
      renderInspector();
    }}

    svg.addEventListener("wheel", (e) => {{
      e.preventDefault();
      const factor = e.deltaY > 0 ? 1.12 : 0.89;
      const rect = svg.getBoundingClientRect();
      const mx = viewBox.x + ((e.clientX - rect.left) / rect.width) * viewBox.w;
      const my = viewBox.y + ((e.clientY - rect.top) / rect.height) * viewBox.h;
      const nw = Math.min(3400, Math.max(260, viewBox.w * factor));
      const nh = nw;
      viewBox.x = mx - ((mx - viewBox.x) / viewBox.w) * nw;
      viewBox.y = my - ((my - viewBox.y) / viewBox.h) * nh;
      viewBox.w = nw;
      viewBox.h = nh;
      svg.setAttribute("viewBox", `${{viewBox.x}} ${{viewBox.y}} ${{viewBox.w}} ${{viewBox.h}}`);
    }}, {{ passive: false }});

    svg.addEventListener("pointerdown", (e) => {{
      if (e.target.dataset && e.target.dataset.rid) return;
      isPanning = true;
      panStart = {{ x: e.clientX, y: e.clientY }};
      svg.setPointerCapture(e.pointerId);
    }});
    svg.addEventListener("pointermove", (e) => {{
      if (!isPanning) return;
      const rect = svg.getBoundingClientRect();
      const dx = ((e.clientX - panStart.x) / rect.width) * viewBox.w;
      const dy = ((e.clientY - panStart.y) / rect.height) * viewBox.h;
      viewBox.x -= dx;
      viewBox.y -= dy;
      panStart = {{ x: e.clientX, y: e.clientY }};
      svg.setAttribute("viewBox", `${{viewBox.x}} ${{viewBox.y}} ${{viewBox.w}} ${{viewBox.h}}`);
    }});
    svg.addEventListener("pointerup", () => {{ isPanning = false; }});

    document.getElementById("btn-reset-view").onclick = () => {{
      viewBox = {{ x: -1040, y: -1040, w: 2080, h: 2080 }};
      svg.setAttribute("viewBox", `${{viewBox.x}} ${{viewBox.y}} ${{viewBox.w}} ${{viewBox.h}}`);
    }};
    document.getElementById("btn-reset-styles").onclick = () => {{
      styleState = JSON.parse(JSON.stringify(DATA.defaultStyle));
      renderStyleControls();
      renderGraph();
      renderInspector();
    }};
    ["toggle-bidir", "toggle-unidir", "toggle-rings", "label-mode", "room-search"].forEach((id) => {{
      document.getElementById(id).addEventListener("input", renderGraph);
    }});
    window.addEventListener("themechange", renderGraph);

    renderAll();
  }})();
  </script>
</body>
</html>
"""


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the KirbyAM room-transition graph visualizer."""
    parser = argparse.ArgumentParser(
        description="Visualize Kirby & The Amazing Mirror room-transition graphs centered on Central Circle (801)."
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument(
        "--seed",
        type=int,
        default=1001,
        help="Seed integer to generate via Archipelago ER (default: 1001).",
    )
    src.add_argument("--input", type=Path, help="Load an existing RoomTransitionPlan or slot_data JSON file.")
    src.add_argument("--vanilla", action="store_true", help="Render the unshuffled vanilla room graph.")

    parser.add_argument("--mode", choices=("coupled", "uncoupled", "off"), default="coupled")
    parser.add_argument("--hub-mirrors", action="store_true", default=False)
    parser.add_argument(
        "--bosses",
        choices=("keep_with_lobby", "shuffle_bosses", "mix_one_way"),
        default="keep_with_lobby",
    )
    parser.add_argument("--warp-stars", dest="warp_stars", action="store_true", default=True)
    parser.add_argument("--no-warp-stars", dest="warp_stars", action="store_false")
    parser.add_argument("--cannons", action="store_true", default=False)
    parser.add_argument("--area-keys", dest="area_keys", action="store_true", default=True)
    parser.add_argument("--no-area-keys", dest="area_keys", action="store_false")
    parser.add_argument("--random-starting-mirror", dest="random_starting_mirror", action="store_true", default=True)
    parser.add_argument("--no-random-starting-mirror", dest="random_starting_mirror", action="store_false")

    parser.add_argument("--include-special-rooms", action="store_true", default=False)
    parser.add_argument("--theme", choices=("dark", "light"), default="dark")
    parser.add_argument(
        "--style-config",
        type=Path,
        help="Optional JSON file overriding any of the 4 node/edge styles.",
    )
    parser.add_argument("--labels", choices=("landmarks", "all", "none"), default="landmarks")
    parser.add_argument("--title", type=str, default=None)
    parser.add_argument("--width", type=int, default=2200)

    parser.add_argument("--svg", type=Path, help="Output SVG path.")
    parser.add_argument("--png", type=Path, help="Output PNG path.")
    parser.add_argument("--html", type=Path, help="Output interactive HTML path.")
    parser.add_argument("--json", type=Path, help="Output laid-out graph JSON path.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point to render SVG/PNG/HTML/JSON room-transition graphs."""
    args = _parse_args(argv)
    style = GraphStyleConfig.preset(args.theme)
    if args.style_config is not None:
        raw_style = json.loads(args.style_config.read_text(encoding="utf-8"))
        style = style.with_overrides(raw_style)

    seed: int | None = None
    if args.input is not None:
        plan, seed = load_plan_from_json(args.input)
    elif args.vanilla or args.mode == "off":
        plan = None
    else:
        seed = args.seed
        plan = generate_seed_plan(
            seed,
            mode=args.mode,
            hub_mirrors=args.hub_mirrors,
            bosses=args.bosses,
            warp_stars=args.warp_stars,
            cannons=args.cannons,
            area_keys=args.area_keys,
            random_starting_mirror=args.random_starting_mirror,
        )

    graph = build_room_graph(
        plan,
        seed=seed,
        title=args.title,
        include_special_rooms=args.include_special_rooms,
    )

    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(graph.to_dict(), indent=2), encoding="utf-8")

    svg_content = render_svg(graph, style=style, width=args.width, show_labels=args.labels)
    if args.svg is not None:
        args.svg.parent.mkdir(parents=True, exist_ok=True)
        args.svg.write_text(svg_content, encoding="utf-8")

    if args.png is not None:
        height = 128 + args.width + 148
        render_png(svg_content, args.png, width=args.width, height=height)

    if args.html is not None:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_html([graph], style=style, title=graph.title), encoding="utf-8")

    print(
        f"{graph.title}: {len(graph.nodes)} rooms, "
        f"{graph.edge_counts['bidirectional']} bidirectional, "
        f"{graph.edge_counts['unidirectional']} unidirectional, "
        f"styles={graph.style_counts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
