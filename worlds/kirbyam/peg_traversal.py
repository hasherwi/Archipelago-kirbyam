"""Confirmed local-source peg routes; remaining census is explicitly audited.

These conservative witnesses do not claim that carried abilities are impossible.
They seed explicit carried-source paths from an independently reachable hub and
never credit a source behind its own peg. Other peg routes await a reviewed carry/compartment graph.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from typing import Any

from .data import SPECIAL_ROUTE_PROFILES, data, format_entrance_label
from .traversal import SourcePolicy, TraversalGraph, graph_is_advanced_only
from .traversal_rules import (
    advanced_traversal_enabled, graph_succeeds, register_witness_dependencies,
    target_uses_standard_carry_limit, witness_access_rule, witness_items,
)
from .traversal_data import (
    compile_room_graph, graph_items, requires_all_traversal_witnesses,
    room_traversal_graph, room_traversal_targets,
)


PEG_ROUTES = room_traversal_targets("peg")


def stone_carry_graph(row: dict[str, Any], area_keys: bool, statue_room: bool = False) -> TraversalGraph:
    """Compile the reviewed carrier, including option-dependent Area Keys."""
    return room_traversal_graph(row["id"], "statues" if statue_room else "carry", area_keys)


@lru_cache(maxsize=None)
def short_peg_graphs(target_id: str, area_keys: bool) -> tuple[TraversalGraph, ...]:
    """Compile optional short peg carry witnesses and fixed-source alternatives for *target_id*."""
    record = SPECIAL_ROUTE_PROFILES["short_peg_witnesses"].get(target_id)
    if record is None:
        return ()

    def apply_equipment_alternative(witness: dict[str, Any], alternative: dict[str, Any], *, fixed: bool) -> None:
        old, new = alternative["replaces"], alternative["ability"]
        changed = 0
        for route in witness["routes"]:
            equipment = route.get("required_equipment", ())
            if old not in equipment or new in equipment:
                continue
            if fixed:
                route["required_equipment"] = [new if ability == old else ability for ability in equipment]
                route["evidence"] = alternative["evidence"]
            else:
                route["required_equipment"] = [*equipment, new]
            changed += 1
        if not changed or fixed and changed != 1:
            raise ValueError(f"Equipment alternative {new} does not identify a reviewed {old} edge")

    def compile_witness(entry: dict[str, Any]) -> tuple[TraversalGraph, ...]:
        witness = deepcopy(entry["witness"])
        alternatives = [alternative for alternative in entry.get("equipment_alternatives", ())
                        if area_keys is alternative.get("area_keys", area_keys)]
        for alternative in alternatives:
            if "requires_guaranteed_source" not in alternative:
                apply_equipment_alternative(witness, alternative, fixed=False)

        fixed_witnesses = []
        for alternative in alternatives:
            if "requires_guaranteed_source" not in alternative:
                continue
            guard = alternative["requires_guaranteed_source"]
            evidence = alternative.get("evidence")
            if ("requires_guaranteed_source" in witness
                    or not isinstance(guard, dict) or guard.get("ability") != alternative["ability"]
                    or guard.get("fixed") is not True or not isinstance(evidence, str) or not evidence.strip()):
                raise ValueError("Guarded equipment alternatives need a fixed source and evidence")
            variant = deepcopy(witness)
            apply_equipment_alternative(variant, alternative, fixed=True)
            variant["requires_guaranteed_source"] = guard
            fixed_witnesses.append(variant)

        return tuple(compile_room_graph(graph, {}, area_keys=area_keys, require_inventory=True)
                     for graph in (witness, *fixed_witnesses))

    return tuple(graph for entry in (record, *record.get("alternatives", ())) for graph in compile_witness(entry))


def carry_graphs(row: dict[str, Any], area_keys: bool) -> tuple[TraversalGraph, ...]:
    """Return all non-``local`` carry witnesses plus ``short_peg_graphs`` for *row*."""
    return tuple(room_traversal_graph(row["id"], name, area_keys)
                 for name in row["graphs"] if name != "local") + short_peg_graphs(row["id"], area_keys)


def peg_graph(row: dict[str, Any]) -> TraversalGraph:
    """Return the local (same-room) traversal witness for peg target *row*."""
    return room_traversal_graph(row["id"], "local")


def peg_witness_graphs(
    row: dict[str, Any], area_keys: bool, *, advanced: bool = True,
) -> tuple[TraversalGraph, ...]:
    """Pair the option-independent local route with the option-scoped carry witnesses."""
    graphs = (peg_graph(row), *carry_graphs(row, area_keys))
    if advanced:
        return graphs
    explicit = {
        room_traversal_graph(row["id"], name, area_keys)
        for name in row.get("advanced_graphs", ())
        if name in row.get("graphs", ())
    }
    return tuple(graph for graph in graphs if graph not in explicit and not graph_is_advanced_only(graph))


def assignment_has_peg_witness(
    row: dict[str, Any], policy: SourcePolicy, *, advanced: bool = False, area_keys: bool = False,
) -> bool:
    """Return True if *policy* statically satisfies at least one peg witness for *row*."""
    carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
    graphs = peg_witness_graphs(row, area_keys, advanced=advanced)
    return any(graph_succeeds(graph, policy, graph_items(graph), False, retries=False,
                              advanced=advanced, enforce_carry_limit=carry_limited)
               for graph in graphs)


def install_peg_rules(world: Any) -> None:
    """Install source-backed peg access rules and exit dependencies across ``PEG_ROUTES``."""
    from worlds.generic.Rules import add_rule

    raw_policy = getattr(world, "_enemy_copy_ability_policy", None)
    if not isinstance(raw_policy, dict):
        return
    from .traversal_rules import matching_entrances

    policy = SourcePolicy.for_world(world, raw_policy)
    gating = (
        world._any_ability_gating_enabled()
        if hasattr(world, "_any_ability_gating_enabled")
        else world._ability_gating_enabled()
    )
    advanced = advanced_traversal_enabled(world)
    bundle = getattr(world, "_dynamic_traversal_bundle", None)
    for row in PEG_ROUTES:
        if bundle is not None:
            graphs, carry_limited = bundle.effective_graphs_and_carry_limit(
                row["id"], policy, gating=gating, retries=True,
            )
        else:
            carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
            graphs = peg_witness_graphs(row, world._area_keys_enabled(), advanced=advanced)
        all_items = witness_items(graphs)
        if requires_all_traversal_witnesses(world) and not any(
            graph_succeeds(graph, policy, all_items, gating, retries=True,
                           advanced=advanced, enforce_carry_limit=carry_limited)
            for graph in graphs
        ):
            raise ValueError(
                f"No reviewed source witness for {row['id']} in mode {policy.mode}; "
                "unreviewed alternatives are not declared impossible. Try another seed."
            )

        rule = witness_access_rule(world, policy, graphs, gating, retries=True,
                                   advanced=advanced, enforce_carry_limit=carry_limited)
        if row["exit"]:
            for target in matching_entrances(world, row["region"], row["exit"]):
                add_rule(target, rule)
                register_witness_dependencies(world, target, graphs)
        else:
            location_data = data.locations[row["location"]]
            try:
                target = world.multiworld.get_location(location_data.label, world.player)
            except KeyError:
                continue
            add_rule(target, rule)
