"""Source-aware Mini corridors with fixed Minny and gated raw-Mini star recovery."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from .data import data, format_entrance_label
from .traversal import SourcePolicy, TraversalGraph
from .traversal_data import room_traversal_graph, room_traversal_targets
from .traversal_rules import graph_succeeds, register_witness_dependencies, witness_access_rule, witness_items


@lru_cache(maxsize=1)
def mini_routes() -> tuple[tuple[dict[str, Any], TraversalGraph], ...]:
    """Return cached ``(target_row, local_graph)`` pairs for all ``mini`` targets."""
    return tuple((row, room_traversal_graph(row["id"], "local"))
                 for row in room_traversal_targets("mini"))


def validate_mini_sources(policy_data: dict[str, Any], include_statues: bool) -> None:
    """Validate the fixed local sources without changing random assignments."""
    policy = SourcePolicy(policy_data, include_statues)
    for row, graph in mini_routes():
        if not graph_succeeds(graph, policy, witness_items((graph,)), True, retries=False):
            raise ValueError(f"Mini traversal contract has no fixed-source witness: {row['id']}")


def install_mini_rules(world: Any) -> None:
    """Install fixed-Minny access rules and dependencies for all ``mini`` targets."""
    from worlds.generic.Rules import add_rule

    raw_policy = getattr(world, "_enemy_copy_ability_policy", None)
    if not isinstance(raw_policy, dict):
        return
    policy = SourcePolicy.for_world(world, raw_policy)
    gating = world._ability_gating_enabled()
    for row, graph in mini_routes():
        rule = witness_access_rule(world, policy, (graph,), gating, retries=False)

        if row["exit"]:
            from .traversal_rules import matching_entrances

            for entrance in matching_entrances(world, row["region"], row["exit"]):
                add_rule(entrance, rule)
                register_witness_dependencies(world, entrance, (graph,))
        elif row["location"]:
            location_data = data.locations[row["location"]]
            # A disabled optional check does not need an AP access rule.
            try:
                location = world.multiworld.get_location(location_data.label, world.player)
            except KeyError:
                continue
            add_rule(location, rule)
