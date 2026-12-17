"""Unit tests for the KirbyAM room-transition graph visualizer."""
from __future__ import annotations

import json
import math
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from ..room_randomizer import load_transition_portals, portals_by_id
from ..tools.visualize_room_graph import (
    CENTRAL_CIRCLE_ROOM_ID,
    NODE_STYLE_KEYS,
    GraphStyleConfig,
    build_room_graph,
    generate_seed_plan,
    load_plan_from_json,
    render_html,
    render_svg,
)


@pytest.fixture(scope="module")
def coupled_plan_1001():
    return generate_seed_plan(1001, mode="coupled")


@pytest.fixture(scope="module")
def uncoupled_plan_3003():
    return generate_seed_plan(
        3003,
        mode="uncoupled",
        hub_mirrors=True,
        bosses="mix_one_way",
        warp_stars=True,
        cannons=True,
    )


def test_central_circle_always_at_origin(coupled_plan_1001, uncoupled_plan_3003) -> None:
    """Central Circle (801) must always be placed at exact center (0, 0)."""
    graphs = [
        build_room_graph(None, seed=None, title="vanilla"),
        build_room_graph(coupled_plan_1001, seed=1001),
        build_room_graph(uncoupled_plan_3003, seed=3003),
    ]
    for graph in graphs:
        assert CENTRAL_CIRCLE_ROOM_ID in graph.nodes
        cc = graph.nodes[CENTRAL_CIRCLE_ROOM_ID]
        assert cc.is_central_circle is True
        assert cc.x == 0.0
        assert cc.y == 0.0
        assert cc.hop_distance == 0
        assert cc.ring_radius == 0.0
        for rid, node in graph.nodes.items():
            if rid != CENTRAL_CIRCLE_ROOM_ID:
                assert node.hop_distance >= 1
                assert math.hypot(node.x, node.y) > 0.0


def test_four_node_styles_classification_and_customization(coupled_plan_1001) -> None:
    """Verify all 4 style categories classify rooms cleanly and accept style overrides."""
    graph = build_room_graph(coupled_plan_1001, seed=1001)
    assert set(graph.style_counts.keys()) == set(NODE_STYLE_KEYS)
    assert sum(graph.style_counts.values()) == len(graph.nodes)
    for key in NODE_STYLE_KEYS:
        assert graph.style_counts[key] > 0

    # Expected breakdown for the 264 gameplay rooms
    assert graph.style_counts["boss_arena"] == 8
    assert graph.style_counts["hub_room"] == 16  # 15 hubs + Central Circle (801)
    assert graph.style_counts["check_room"] == 77
    assert graph.style_counts["normal"] == 163

    # Spot-check each category
    assert graph.nodes[129].style_category == "boss_arena"  # Radish Ruins Boss
    assert graph.nodes[710].style_category == "boss_arena"  # Moonlight Mansion Boss
    assert graph.nodes[801].style_category == "hub_room"    # Central Circle
    assert graph.nodes[190].style_category == "hub_room"    # RR Hub 1 (also has Map Chest; hub precedence)
    assert graph.nodes[406].style_category == "check_room"  # Sound Player Chest room
    assert graph.nodes[101].style_category == "normal"      # RR Room 01

    custom_style = GraphStyleConfig.preset("light").with_overrides({
        "node_styles": {
            "normal": {"fill": "#112233", "shape": "star", "radius": 9.0},
            "boss_arena": {"fill": "#445566", "shape": "hexagon", "radius": 16.0},
            "hub_room": {"fill": "#778899", "shape": "diamond", "radius": 14.0},
            "check_room": {"fill": "#aabbcc", "shape": "circle", "radius": 10.0},
        },
        "bidirectional_edge": {"color": "#00aa88"},
        "unidirectional_edge": {"color": "#cc3311"},
    })
    svg = render_svg(graph, style=custom_style)
    for color in ("#112233", "#445566", "#778899", "#aabbcc", "#00aa88", "#cc3311"):
        assert color in svg


def test_edge_directionality_coupled_vs_uncoupled(coupled_plan_1001, uncoupled_plan_3003) -> None:
    """Bidirectional and unidirectional edges must match exact portal symmetry."""
    portals = load_transition_portals()
    pby_id = portals_by_id()

    for plan, seed in ((coupled_plan_1001, 1001), (uncoupled_plan_3003, 3003)):
        graph = build_room_graph(plan, seed=seed)
        directed: set[tuple[int, int]] = set()
        for portal in portals:
            if portal.mechanism == "goal_game_door" or portal.source_native_room in {803, 804, 805}:
                continue
            tgt = plan.portal_assignments.get(portal.portal_id)
            dst = pby_id[tgt].vanilla_dest_native_room if tgt else portal.vanilla_dest_native_room
            if dst in {803, 804, 805, 980, 981, 982} or portal.source_native_room == dst:
                continue
            directed.add((portal.source_native_room, dst))

        seen_unordered: set[tuple[int, int]] = set()
        for edge in graph.edges:
            pair = (min(edge.source, edge.target), max(edge.source, edge.target))
            assert pair not in seen_unordered
            seen_unordered.add(pair)
            if edge.directionality == "bidirectional":
                assert (edge.source, edge.target) in directed
                assert (edge.target, edge.source) in directed
                assert edge.forward_portals and edge.reverse_portals
            else:
                assert edge.directionality == "unidirectional"
                assert (edge.source, edge.target) in directed
                assert (edge.target, edge.source) not in directed
                assert edge.forward_portals and not edge.reverse_portals

        assert len(seen_unordered) == (
            graph.edge_counts["bidirectional"] + graph.edge_counts["unidirectional"]
        )

    coupled_graph = build_room_graph(coupled_plan_1001, seed=1001)
    uncoupled_graph = build_room_graph(uncoupled_plan_3003, seed=3003)
    assert coupled_graph.edge_counts["bidirectional"] > 100
    assert uncoupled_graph.edge_counts["unidirectional"] > uncoupled_graph.edge_counts["bidirectional"] * 10


def test_svg_html_and_json_roundtrip(tmp_path: Path, coupled_plan_1001, uncoupled_plan_3003) -> None:
    """SVG/HTML renders are well-formed and JSON loaders support raw plan + slot_data."""
    g1 = build_room_graph(coupled_plan_1001, seed=1001)
    g2 = build_room_graph(uncoupled_plan_3003, seed=3003)

    svg = render_svg(g1)
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "Central Circle (801)" in svg
    assert "Bidirectional" in svg
    assert "Unidirectional" in svg
    for key in NODE_STYLE_KEYS:
        assert GraphStyleConfig.preset("dark").node_styles[key].label in svg

    html_doc = render_html([g1, g2])
    assert "Seed 1001" in html_doc
    assert "Seed 3003" in html_doc
    assert "Four Node Style Options" in html_doc

    raw_plan_path = tmp_path / "plan.json"
    raw_plan_path.write_text(json.dumps(coupled_plan_1001.to_dict()), encoding="utf-8")
    loaded_plan, loaded_seed = load_plan_from_json(raw_plan_path)
    assert loaded_plan == coupled_plan_1001
    assert loaded_seed is None

    slot_data_path = tmp_path / "slot_data.json"
    slot_data_path.write_text(
        json.dumps({"seed": 1001, "room_transitions": coupled_plan_1001.to_dict()}),
        encoding="utf-8",
    )
    loaded_slot_plan, loaded_slot_seed = load_plan_from_json(slot_data_path)
    assert loaded_slot_plan == coupled_plan_1001
    assert loaded_slot_seed == 1001
