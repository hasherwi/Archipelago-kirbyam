"""Rainbow 108 closing-chain route with local and item-gated statue sources.

The local Wheelie also has a direct native 140-to-108 race witness. The
separate carry detour uses a fresh, unoccupied 108 reset. This is an explicit
single-player opportunity assumption, not every door transition or a bounded
AI-vacancy guarantee. Native ``level.c`` lines 318-358 rebuild collision only
for a fresh slot. The race itself has a Wheel emulator witness from room 110
arrival (34, 19).
"""
from __future__ import annotations

from functools import cache
from typing import Any

from .conditional_routes import active_graphs, live_statue_enabled
from .data import SPECIAL_ROUTE_PROFILES, format_entrance_label, format_region_label

from .traversal import SourcePolicy, TraversalGraph
from .traversal_data import (
    HUB_SWITCH_LABELS as HUB_SWITCH_LABELS,
    compile_room_graph,
    graph_items, requires_all_traversal_witnesses,
    room_traversal_graph, room_traversal_targets,
)
from .traversal_rules import (
    advanced_traversal_enabled, fixed_source_profile_enabled, graph_succeeds, register_witness_dependencies,
    target_uses_standard_carry_limit, witness_access_rule, witness_items,
)

RACE = room_traversal_targets("wheel")[0]
RACE_ENTRANCE = format_entrance_label(RACE["region"], RACE["exit"])
WEST_LIVE_STATUE = "rainbow_wheel_race_west_live_statue"
MISSILE_PROFILE = "rainbow_wheel_race_missile"


def wheel_graph(statue_room: bool) -> TraversalGraph:
    """Return the compiled local or Copy-Room statue traversal graph for the Wheel race."""
    return room_traversal_graph(RACE["id"], "statues" if statue_room else "local")


LOCAL_SOURCE_REGION = format_region_label(str(wheel_graph(False).access_region))
COPY_ROOM_REGION = format_region_label(str(wheel_graph(True).access_region))
assert len(HUB_SWITCH_LABELS) == 15


def static_wheel_witness(policy: SourcePolicy, *, advanced: bool = False) -> bool:
    """Return True if any baseline Wheel race witness succeeds under *policy*."""
    carry_limited = target_uses_standard_carry_limit(RACE, advanced=advanced, policy=policy)
    return any(
        graph_succeeds(graph, policy, graph_items(graph), False, retries=False,
                       advanced=advanced, enforce_carry_limit=carry_limited)
        for graph in (room_traversal_graph(RACE["id"], witness) for witness in RACE["graphs"])
    )


@cache
def missile_graph() -> TraversalGraph:
    """The independent Bang-Bang carry and named Advanced exception."""
    profile = SPECIAL_ROUTE_PROFILES[MISSILE_PROFILE]
    return compile_room_graph(profile["witness"], {}, advanced=True, require_inventory=True)


def missile_allowed(world: Any, policy: SourcePolicy) -> bool:
    """Return True when the Advanced Missile carry exception may count for the Wheel race."""
    # The graph resolves the actual Bang-Bang grant and permission; an
    # unlock is not equipment and a live draw is not a fixed assignment.
    return advanced_traversal_enabled(world) and fixed_source_profile_enabled(world, MISSILE_PROFILE, policy.mode)


def install_wheel_rules(world: Any) -> None:
    """Attach the combined Wheel-race traversal access rule to the closing-chain exit."""
    from worlds.generic.Rules import add_rule

    raw = getattr(world, "_enemy_copy_ability_policy", None)
    if not isinstance(raw, dict):
        return
    policy = SourcePolicy.for_world(world, raw)
    advanced = advanced_traversal_enabled(world)
    gating = world._ability_gating_enabled()
    bundle = getattr(world, "_dynamic_traversal_bundle", None)
    if bundle is not None:
        from .traversal_rules import _graph_still_live

        extra: tuple[TraversalGraph, ...] = ()
        if live_statue_enabled(WEST_LIVE_STATUE, world, policy):
            extra += tuple(g for g in active_graphs(RACE, frozenset({WEST_LIVE_STATUE}), policy) if _graph_still_live(world, g))
        if missile_allowed(world, policy):
            mg = missile_graph()
            if _graph_still_live(world, mg):
                extra += (mg,)
        graphs, carry_limited = bundle.effective_graphs_and_carry_limit(
            RACE["id"], policy, gating=gating, retries=True, extra_graphs=extra,
        )
    else:
        carry_limited = target_uses_standard_carry_limit(RACE, advanced=advanced, policy=policy)
        graphs = tuple(room_traversal_graph(RACE["id"], witness, world._area_keys_enabled()) for witness in RACE["graphs"])
        if live_statue_enabled(WEST_LIVE_STATUE, world, policy):
            graphs += active_graphs(RACE, frozenset({WEST_LIVE_STATUE}), policy)
        if missile_allowed(world, policy):
            graphs += (missile_graph(),)
    all_items = witness_items(graphs)
    if requires_all_traversal_witnesses(world) and not any(
        graph_succeeds(graph, policy, all_items, gating, retries=True,
                       advanced=advanced, enforce_carry_limit=carry_limited)
        for graph in graphs
    ):
        raise ValueError(
            "No reviewed Wheel source witness for these options; "
            "unreviewed alternatives are not declared impossible. Try another seed."
        )

    entrance = world.multiworld.get_entrance(RACE_ENTRANCE, world.player)
    add_rule(entrance, witness_access_rule(world, policy, graphs, gating, retries=True,
                                           advanced=advanced, enforce_carry_limit=carry_limited))
    register_witness_dependencies(world, entrance, graphs)
