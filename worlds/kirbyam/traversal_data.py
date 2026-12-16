"""Load reviewed, room-owned traversal targets and reusable physical source sets.

Ability providers stay in traversal.py. This module joins explicit source-set
references, never infers acquisition from the enemies present in a whole room.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from typing import Any, Mapping

from Options import Accessibility

from .ability_source_inventory import (generation_instance_suffix, inventory_alternative_group,
                                       resolve_inventory_source, source_inventory)
from .data import SOURCE_SCOPE_CATALOG, LocationCategory, data, format_region_label
from .enemy_ability_data import ABILITY_NAME_TO_ID, ABILITY_SOURCES
from .enemy_health_scaling import ENEMY_HEALTH_MULTIPLIER_MAX, ENEMY_HEALTH_MULTIPLIER_MIN
from .health import HEALTH_MAX, HEALTH_MIN
from .traversal import (
    CAPABILITY_ABILITIES, SourcePolicy, TraversalGraph, compile_traversal_graph, graph_is_advanced_only,
)


HUB_SWITCH_LABELS = tuple(row.label for row in data.locations.values()
                          if row.category == LocationCategory.HUB_SWITCH)


def requires_all_traversal_witnesses(world: Any) -> bool:
    """Only explicit minimal accessibility may leave source-backed checks closed.

    This controls the early feasibility filter, never the installed access rules.
    Normal fill and accessibility still have to prove the selected goal reachable.
    Missing or malformed options conservatively retain full validation.
    """
    accessibility = getattr(getattr(world, "options", None), "accessibility", None)
    return not (
        isinstance(accessibility, Accessibility)
        and type(accessibility.value) is int
        and accessibility.value == Accessibility.option_minimal
    )


def graph_items(graph: TraversalGraph) -> frozenset[str]:
    """Inventory prerequisites for both route traversal and source acquisition."""
    return (frozenset(item for route in graph.routes for item in route.items)
            | frozenset(item for source in graph.placements for item in source.requirements))


def has_graph_access(world: Any, state: Any, graph: TraversalGraph) -> bool:
    """Test independent acquisition access, not inventory-as-equipment."""
    if graph.unavailable_reason is not None:
        return False
    if graph.access_region is not None and not state.can_reach_region(format_region_label(graph.access_region), world.player):
        return False
    return not graph.requires_all_hub_switches or all(
        world.multiworld.get_location(name, world.player).can_reach(state) for name in HUB_SWITCH_LABELS
    )


def graph_access_regions(graph: TraversalGraph) -> frozenset[str]:
    """Region dependencies needed when a source-backed entrance is reconsidered."""
    regions = frozenset({format_region_label(graph.access_region)}) if graph.access_region is not None else frozenset()
    if graph.requires_all_hub_switches:
        regions |= frozenset(format_region_label(row.parent_region) for row in data.locations.values()
                             if row.category == LocationCategory.HUB_SWITCH)
    return regions


def _expand_graph_parts(expanded: dict[str, Any], graph_parts: Mapping[str, Any] | None) -> None:
    references = expanded.pop("graph_parts", [])
    if not isinstance(references, list) or any(not isinstance(key, str) for key in references):
        raise ValueError("Graph part references must be a list of IDs")
    if len(references) != len(set(references)):
        raise ValueError("Duplicate graph part reference")
    for key in references:
        if graph_parts is None or key not in graph_parts:
            raise ValueError(f"Unknown traversal graph part: {key}")
        part = graph_parts[key]
        if part.get("version") != 1 or part.get("status") != "reviewed" or set(part) - {
            "version", "status", "nodes", "routes", "sources", "source_sets",
        }:
            raise ValueError(f"Unsupported traversal graph part: {key}")
        for field in ("nodes", "routes", "sources", "source_sets"):
            expanded.setdefault(field, []).extend(deepcopy(part.get(field, [])))


def _expand_room_source_sets(
    expanded: dict[str, Any], source_sets: Mapping[str, Any], nodes: Mapping[str, Any],
) -> list[Any]:
    raw_sources = expanded.setdefault("sources", [])
    if not isinstance(raw_sources, list):
        raise ValueError("Traversal sources must be a list")
    sources: list[Any] = raw_sources
    for reference in expanded.pop("source_sets", ()):
        key, node = reference["id"], reference["node"]
        if key not in source_sets:
            raise ValueError(f"Unknown traversal source set: {key}")
        definition = source_sets[key]
        if "unavailable" in definition:
            reason = definition["unavailable"]
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(f"Unavailable source set {key} needs a concrete reason")
            expanded.setdefault("access", {})["unavailable"] = reason
        if nodes.get(node) != definition["native_room"]:
            raise ValueError(f"Source set {key} is not in its native room at {node}")
        for placement in definition["sources"]:
            source = {**placement, "node": node,
                      "items": sorted(set(definition.get("items", ())) | set(placement.get("items", ())))}
            if "retry_evidence" in reference:
                source["retry_evidence"] = reference["retry_evidence"]
            sources.append(source)
    return sources


def _bind_inventory_source_identities(sources: list[Any]) -> None:
    # Exclusive generation groups map every alternative inventory_id onto one
    # shared consumption identity so mutually exclusive spawns cannot double-count supply.
    physical_identities: dict[str, str] = {}
    identity_placements: dict[str, str] = {}
    prototype_instance_modes: dict[str, bool] = {}
    for source in sources:
        alternative = inventory_alternative_group(source)
        inventory_id = source.get("inventory_id") if alternative is None else alternative["id"]
        if inventory_id is None:
            continue
        suffix = generation_instance_suffix(source)
        explicit = bool(suffix)
        if inventory_id in prototype_instance_modes and prototype_instance_modes[inventory_id] != explicit:
            raise ValueError("Generated prototype cannot mix implicit and explicit instances")
        prototype_instance_modes[inventory_id] = explicit
        physical_id = inventory_id + suffix
        identity = source.get("id") or physical_id
        if physical_id in physical_identities and physical_identities[physical_id] != identity:
            raise ValueError("One physical source cannot have multiple consumption identities")
        if identity in identity_placements and identity_placements[identity] != physical_id:
            raise ValueError("Different physical sources cannot share one consumption identity")
        identity_placements[identity] = physical_id
        members = ([inventory_id] if alternative is None else
                   alternative['exclusive_generation_group']['members'])
        for member in members:
            if member in prototype_instance_modes and prototype_instance_modes[member] != explicit:
                raise ValueError("Generated alternatives cannot mix implicit and explicit instances")
            prototype_instance_modes[member] = explicit
            member_id = member + suffix
            if member_id in physical_identities and physical_identities[member_id] != identity:
                raise ValueError("Exclusive native alternatives cannot multiply physical supply")
            physical_identities[member_id] = identity
        physical_identities[physical_id] = identity
        source["id"] = identity


def compile_room_graph(
    payload: Mapping[str, Any], source_sets: Mapping[str, Any], *, area_keys: bool = False,
    graph_parts: Mapping[str, Any] | None = None, advanced: bool = False, require_inventory: bool = False,
) -> TraversalGraph:
    """Expand physical placements without changing their identity or retry policy."""
    expanded = deepcopy(dict(payload))
    _expand_graph_parts(expanded, graph_parts)
    nodes = {node["id"]: node["native_room"] for node in expanded["nodes"]}
    sources = _expand_room_source_sets(expanded, source_sets, nodes)
    _bind_inventory_source_identities(sources)
    expanded["sources"] = [
        resolve_inventory_source(
            source, nodes.get(source["node"], 0), advanced=advanced, require_inventory=require_inventory,
        )
        for source in sources
    ]
    if not advanced:
        encounter_keys = {source.key for source in ABILITY_SOURCES if source.kind == "boss_spawned"}
        if any(source["source_key"] in encounter_keys for source in expanded["sources"]):
            raise ValueError("Encounter-generated sources require an Advanced Logic graph")
    graph = compile_traversal_graph(expanded, area_keys=area_keys)
    if graph.access_region is not None and graph.access_region not in data.regions:
        raise ValueError(f"Unknown traversal access region: {graph.access_region}")
    return graph


def load_room_traversal(
    rooms: Mapping[str, Mapping[str, Any]], *, require_inventory: bool = False,
) -> tuple[tuple[dict[str, Any], ...], dict[str, Any], dict[str, Any]]:
    """Collect the shared schema and reject invalid or detached AP targets."""
    targets: list[dict[str, Any]] = []
    source_sets: dict[str, Any] = {}
    graph_parts: dict[str, Any] = {}
    seen: set[str] = set()
    seen_contracts: set[str] = set()
    for region, room in rooms.items():
        traversal = room.get("traversal", {})
        if not traversal:
            continue
        if traversal.get("version") != 1 or set(traversal) - {"version", "source_sets", "graph_parts", "targets"}:
            raise ValueError(f"Unsupported room traversal schema: {region}")
        for key, definition in traversal.get("graph_parts", {}).items():
            if key in graph_parts:
                raise ValueError(f"Duplicate traversal graph part: {key}")
            graph_parts[key] = definition
        for key, definition in traversal.get("source_sets", {}).items():
            if key in source_sets:
                raise ValueError(f"Duplicate traversal source set: {key}")
            if not definition.get("sources"):
                raise ValueError(f"Empty traversal source set: {key}")
            source_sets[key] = definition
        for record in traversal.get("targets", ()):
            row = {**record, "region": region}
            if row["id"] in seen:
                raise ValueError(f"Duplicate traversal target: {row['id']}")
            seen.add(row["id"])
            if row["kind"] not in {"mini", "peg", "wheel", "fuse", "rope", "block", "switch", "reinforced", "metal"}:
                raise ValueError(f"Unknown traversal target kind: {row['kind']}")
            _validate_target(row)
            targets.append(row)
    _validate_graph_parts(graph_parts, source_sets, require_inventory=require_inventory)
    for row in targets:
        _validate_graphs(row, source_sets, graph_parts, require_inventory=require_inventory)
        _validate_conditional_routes(row, seen_contracts, graph_parts=graph_parts)
    return tuple(targets), source_sets, graph_parts


_LIVE_STATUE_TOGGLE_OPTIONS = {"area_keys", "ability_gating", "room_sanity"}


def _valid_live_statue_fixture(options: Any) -> bool:
    """Validate an exact option snapshot, not a predicate over wider profiles."""
    return (isinstance(options, dict)
            and set(options) == _LIVE_STATUE_TOGGLE_OPTIONS | {
                "ability_randomization_mode", "ability_randomization_statues",
                "ability_randomization_no_ability_weight",
                "enemy_health_multiplier", "minimum_health",
            }
            and all(type(value) is int for value in options.values())
            and options["ability_randomization_mode"] == 2  # Completely Random
            and options["ability_randomization_statues"] == 1
            and 0 <= options["ability_randomization_no_ability_weight"] <= 100
            and all(options[key] in {0, 1} for key in _LIVE_STATUE_TOGGLE_OPTIONS)
            and ENEMY_HEALTH_MULTIPLIER_MIN <= options["enemy_health_multiplier"] <= ENEMY_HEALTH_MULTIPLIER_MAX
            and HEALTH_MIN <= options["minimum_health"] <= HEALTH_MAX)


def _valid_live_statue_source(source: Any) -> bool:
    """The watched object must be a real, retouchable statue in the native inventory."""
    if (not isinstance(source, dict) or set(source) != {"source_key", "ability", "inventory_id"}
            or not all(isinstance(value, str) for value in source.values())
            or source["ability"] not in ABILITY_NAME_TO_ID):
        return False
    record = source_inventory().get(source["inventory_id"])
    return (record is not None and record["source_key"] == source["source_key"]
            and record["source_type"] == "statue" and record.get("repeatability") == "retouch")


def _validate_live_statue_carry(graph: TraversalGraph, ability: str, *, target: str) -> None:
    """Require a single stock path from entry through the statue to its action."""
    reject = f"Invalid conditional statue carry for {target}"
    if (len(graph.starts) != 1 or graph.starts[0].equipped != "Normal" or len(graph.required_targets) != 1
            or graph.requires_all_hub_switches or graph.unavailable_reason is not None
            or graph.required_guaranteed_source is not None):
        raise ValueError(reject)
    source, = graph.placements
    finish, = graph.required_targets
    by_start = {route.source: route for route in graph.routes}
    node = graph.starts[0].node
    visited = {node}
    used_ability = False
    carry_crossings = 0
    while node != finish:
        route = by_start.get(node)
        if (route is None or route.target in visited or route.resets_room_instance
                or route.recover_dropped_ability or route.loses_equipment or route.opens is not None):
            raise ValueError(reject)
        has_statue = source.node in visited
        if route.required_equipment is not None and (
            (ability if has_statue else "Normal") not in route.required_equipment
        ):
            raise ValueError(reject)
        if route.capability is not None:
            providers = (CAPABILITY_ABILITIES[route.capability]
                         if route.allowed_abilities is None else route.allowed_abilities)
            if not has_statue or providers != {ability}:
                raise ValueError(reject)
            used_ability = True
        if has_statue and route.room_transition:
            carry_crossings += 1
        node = route.target
        visited.add(node)
    if (len(visited) != len(graph.routes) + 1 or len(visited) != len(graph.nodes)
            or not used_ability or not carry_crossings):
        raise ValueError(reject)


def _conditional_activation_valid(
    row: Mapping[str, Any], profile: Mapping[str, Any], condition: Mapping[str, Any], verify_grant: Any,
) -> bool:
    # Validate the 7 admitted conditional activation schemas:
    # (1) missing-source minor check fallback, (2) source-policy key/mode override,
    # (3) fixed-source mode scope, (4) Room 16 stock fire policy, (5) Room 16 live statue,
    # (6) exact live-statue fixture profile, (7) exact SHA-pinned source fixture profile.
    keys = set(condition)
    if keys == {"physical_minor_check", "reviewed_source"}:
        return (
            condition["physical_minor_check"] is True and condition["reviewed_source"] == "missing"
            and bool(row.get("location"))
            and bool(row.get("requires_guaranteed_source") or row.get("requires_any_guaranteed_source"))
        )
    if keys == {"source_policy_mode", "source_policy_values"}:
        values = condition["source_policy_values"]
        return (type(condition["source_policy_mode"]) is int and condition["source_policy_mode"] in {0, 1, 2}
                and isinstance(values, dict) and bool(values)
                and all(isinstance(k, str) and k != "mode" and type(v) is int for k, v in values.items())
                and ("room16_switch_timer_frames" not in values
                     or 0 < values["room16_switch_timer_frames"] <= 0xFFFF))
    if keys in ({"fixed_source_modes"}, {"fixed_source_modes", "requires_guaranteed_witness"}):
        modes = condition["fixed_source_modes"]
        return (isinstance(modes, list) and bool(modes)
                and all(type(mode) is int and mode in {0, 1} for mode in modes)
                and len(modes) == len(set(modes))
                and (bool(row.get("exit")) if "requires_guaranteed_witness" not in condition else (
                    bool(row.get("location")) and condition["requires_guaranteed_witness"] is True
                )))
    if keys == {"fixed_source_modes", "source_policy_values"}:
        # A persisted literal zero opts new mode-2 worlds into the witnessed stock route.
        # Old mode-2 data without a marker has no implied stock witness.
        values = condition["source_policy_values"]
        return (profile["contract"] == "mustard_room_4_16_stock_fire"
                and row["id"] == "switch_533_room16" and bool(row.get("exit"))
                and condition["fixed_source_modes"] == [2]
                and isinstance(values, dict) and set(values) == {"room16_switch_timer_frames"}
                and type(values["room16_switch_timer_frames"]) is int
                and values["room16_switch_timer_frames"] == 0)
    if keys == {"live_statue_modes", "source_policy_values"}:
        values = condition["source_policy_values"]
        return (profile["contract"] == "mustard_room_4_16_live_statue"
                and row["id"] == "switch_533_room16" and bool(row.get("exit"))
                and condition["live_statue_modes"] == [2]
                and isinstance(values, dict) and set(values) == {"room16_switch_timer_frames"}
                and type(values["room16_switch_timer_frames"]) is int
                and values["room16_switch_timer_frames"] == 0)
    if keys == {"source_region", "live_statue", "fixture_options"}:
        loc_key = row.get("location")
        location = data.locations.get(loc_key) if isinstance(loc_key, str) else None
        scoped_check = (row["kind"] == "switch" and not row.get("exit") and location is not None
                        and location.category == LocationCategory.MAP_CHEST
                        and location.parent_region == row["region"])
        scoped_exit = row["kind"] == "wheel" and bool(row.get("exit")) and location is None
        return (
            (scoped_check or scoped_exit)
            and type(row.get("native_room")) is int
            and isinstance(condition["source_region"], str) and condition["source_region"] in data.regions
            and _valid_live_statue_source(condition["live_statue"])
            and _valid_live_statue_fixture(condition["fixture_options"])
        )
    if keys == {"source_region", "guaranteed_source", "policy_sha256", "fixture_options",
                "fixture_only_options", "any_boolean_options", "physical_minor_check"}:
        verify_grant(condition["guaranteed_source"])
        checksum, options = condition["policy_sha256"], condition["fixture_options"]
        return (condition["physical_minor_check"] is True and bool(row.get("location"))
                and isinstance(condition["source_region"], str) and condition["source_region"] in data.regions
                and isinstance(checksum, str) and len(checksum) == 64
                and all(ch in "0123456789abcdef" for ch in checksum)
                and isinstance(options, dict) and bool(options) and all(type(v) is int for v in options.values())
                and all(isinstance(condition[field], list)
                        and all(isinstance(k, str) and k in options for k in condition[field])
                        and len(set(condition[field])) == len(condition[field])
                        for field in ("fixture_only_options", "any_boolean_options"))
                and not set(condition["fixture_only_options"]) & set(condition["any_boolean_options"]))
    return False


def _validate_conditional_witness(
    row: Mapping[str, Any], condition: Mapping[str, Any], witness: Any,
    verify_grant: Any, graph_parts: Mapping[str, Any] | None,
) -> None:
    if not isinstance(witness, dict) or "graph" not in witness or set(witness) - {"graph", "guaranteed_source"}:
        raise ValueError(f"Invalid conditional route witness for {row['id']}")
    if "guaranteed_source" in witness:
        verify_grant(witness["guaranteed_source"])
    raw_graph = witness["graph"]
    if "live_statue" in condition:
        placements = raw_graph.get("sources") if isinstance(raw_graph, dict) else None
        if (not isinstance(placements, list) or len(placements) != 1 or not isinstance(placements[0], dict)
                or placements[0].get("inventory_id") != condition["live_statue"]["inventory_id"]
                or placements[0].get("source_key") != condition["live_statue"]["source_key"]
                or placements[0].get("renewable") is not True
                or not placements[0].get("renewable_evidence")
                or not placements[0].get("retry_evidence")):
            raise ValueError(f"Invalid conditional statue witness for {row['id']}")
        graph = compile_room_graph(raw_graph, {}, require_inventory=True)
    elif "live_statue_modes" in condition:
        placements = raw_graph.get("sources") if isinstance(raw_graph, dict) else None
        if (not isinstance(placements, list) or len(placements) != 1 or not isinstance(placements[0], dict)
                or placements[0].get("renewable") is not True
                or not placements[0].get("renewable_evidence")
                or not placements[0].get("retry_evidence")):
            raise ValueError(f"Invalid conditional live statue witness for {row['id']}")
        graph = compile_room_graph(raw_graph, {}, graph_parts=graph_parts, require_inventory=True)
        compile_room_graph(raw_graph, {}, area_keys=True, graph_parts=graph_parts, require_inventory=True)
        if graph.requires_fixed_grant or graph.access_region in {row["region"], row.get("exit")}:
            raise ValueError(
                f"Mode-scoped live statue route needs independent access and non-fixed source for {row['id']}"
            )
    elif "fixed_source_modes" in condition:
        graph = compile_room_graph(raw_graph, {}, graph_parts=graph_parts, require_inventory=True)
        compile_room_graph(raw_graph, {}, area_keys=True, graph_parts=graph_parts, require_inventory=True)
        if not graph.requires_fixed_grant or graph.access_region in {row["region"], row.get("exit")}:
            raise ValueError(f"Mode-scoped route needs independent access and a fixed source for {row['id']}")
    else:
        graph = compile_traversal_graph(raw_graph)
    node_rooms = {node.key: node.room for node in graph.nodes}
    if "live_statue" in condition:
        _validate_live_statue_carry(graph, condition["live_statue"]["ability"], target=row["id"])
    if (graph.access_region not in data.regions or not graph.required_targets
            or ("source_region" in condition and graph.access_region != condition["source_region"])
            or any(node_rooms[target] != row["native_room"] for target in graph.required_targets)):
        raise ValueError(f"Detached conditional witness for {row['id']}")


def _validate_conditional_routes(row: Mapping[str, Any], seen: set[str], *,
                                 graph_parts: Mapping[str, Any] | None = None) -> None:
    """Check profile syntax and the native endpoint before any slot uses it."""
    profiles = row.get("conditional_routes", [])
    if not isinstance(profiles, list):
        raise ValueError(f"Invalid conditional routes for {row['id']}")
    source_keys = {source.key for source in ABILITY_SOURCES if source.can_be_swallowed}

    def verify_grant(grant: Any) -> None:
        if (not isinstance(grant, dict) or set(grant) != {"source_key", "ability"}
                or grant["source_key"] not in source_keys or grant["ability"] not in ABILITY_NAME_TO_ID):
            raise ValueError(f"Invalid conditional route grant for {row['id']}")

    for profile in profiles:
        if (not isinstance(profile, dict) or set(profile) != {"contract", "activation", "witnesses"}
                or not isinstance(profile["contract"], str) or not profile["contract"]
                or profile["contract"] in seen):
            raise ValueError(f"Invalid or duplicate conditional route contract for {row['id']}")
        seen.add(profile["contract"])
        condition = profile["activation"]
        if not isinstance(condition, dict) or not _conditional_activation_valid(row, profile, condition, verify_grant):
            raise ValueError(f"Invalid conditional route activation for {row['id']}")
        if not isinstance(profile["witnesses"], list) or not profile["witnesses"]:
            raise ValueError(f"Missing conditional route witnesses for {row['id']}")
        for witness in profile["witnesses"]:
            _validate_conditional_witness(row, condition, witness, verify_grant, graph_parts)


def _validate_graph_parts(graph_parts: Mapping[str, Any], source_sets: Mapping[str, Any],
                          *, require_inventory: bool = False) -> None:
    for key, definition in graph_parts.items():
        if not definition.get("nodes"):
            raise ValueError(f"Empty traversal graph part: {key}")
        # Validate even unused fragments, without inventing an equipped start.
        compile_room_graph({
            "version": 1, "status": "reviewed", "nodes": [], "routes": [],
            "starts": [definition["nodes"][0]["id"]], "graph_parts": [key],
        }, source_sets, graph_parts=graph_parts, advanced=True, require_inventory=require_inventory)


def _validate_graphs(row: Mapping[str, Any], source_sets: Mapping[str, Any], graph_parts: Mapping[str, Any],
                     *, require_inventory: bool = False) -> dict[str, TraversalGraph]:
    if not isinstance(graphs := row.get("graphs"), Mapping) or not graphs:
        raise ValueError(f"Traversal target has no reviewed graph map: {row['id']}")
    advanced = row.get("advanced_graphs", [])
    if (not isinstance(advanced, list) or any(not isinstance(name, str) for name in advanced)
            or len(set(advanced)) != len(advanced) or any(name not in graphs for name in advanced)):
        raise ValueError(f"Invalid advanced traversal graph list: {row['id']}")
    fallback = row.get("repair_fallback_excludes", [])
    if (not isinstance(fallback, list) or any(not isinstance(name, str) for name in fallback)
            or len(set(fallback)) != len(fallback)
            or any(name not in graphs or name in advanced for name in fallback)
            or fallback and (row["kind"] != "metal" or not (set(graphs) - set(fallback) - set(advanced)))):
        raise ValueError(f"Invalid Shuffle repair fallback graph list: {row['id']}")
    renewable = row.get("renewable_applicability_graphs", [])
    if (not isinstance(renewable, list) or any(not isinstance(name, str) for name in renewable)
            or len(set(renewable)) != len(renewable)
            or any(name not in graphs or name in advanced for name in renewable)
            or renewable and not row.get("requires_any_guaranteed_source")):
        raise ValueError(f"Invalid renewable applicability graph list: {row['id']}")
    compiled = {}
    for name, payload in graphs.items():
        graph = compile_room_graph(payload, source_sets, graph_parts=graph_parts, advanced=name in advanced,
                                   require_inventory=require_inventory)
        from .master_source import CENTRAL_MASTER_PROFILES, CENTRAL_MASTER_SOURCE, central_master_profile_for_nodes
        if any(source.source_key == CENTRAL_MASTER_SOURCE for source in graph.placements):
            profile = central_master_profile_for_nodes(graph.nodes)
            row_owner = (row.get("id"), row.get("kind"), row.get("native_room"),
                         row.get("region"), row.get("exit"), row.get("location"))
            if profile is None or row.get("id") not in CENTRAL_MASTER_PROFILES or row_owner != profile.owner_tuple():
                raise ValueError("Central Master witness does not match a registered target owner")
        if name in renewable and (
            not graph.access_region or graph.access_region == row["region"]
            or not any(source.renewable and source.retry_evidence for source in graph.placements)
        ):
            raise ValueError(f"Renewable applicability needs independent access and reviewed retries: {row['id']}")
        if not graph.starts or not graph.required_targets:
            raise ValueError(f"Traversal target has no start or required target: {row['id']}")
        target_rooms = {node.room for node in graph.nodes if node.key in graph.required_targets}
        if target_rooms != {row["native_room"]}:
            raise ValueError(f"Traversal graph targets the wrong native room: {row['id']}")
        if any(node.room != row["native_room"] for node in graph.nodes) and graph.access_region is None:
            raise ValueError(f"Remote traversal witness needs independent access: {row['id']}")
        compiled[name] = graph
    return compiled


def _matches_scoped_target(row: Mapping[str, Any], target: Mapping[str, Any]) -> bool:
    return all(row.get(key) == target.get(key) for key in (
        "id", "kind", "native_room", "region", "exit", "location",
    ))


def _validate_scoped_sources(row: Mapping[str, Any]) -> None:
    condition = row.get("requires_guaranteed_source")
    if "requires_any_guaranteed_source" in row:
        if "requires_guaranteed_source" in row:
            raise ValueError("Guaranteed-source conditions are mutually exclusive")
        if not any(row["requires_any_guaranteed_source"] == scope["sources"]
                   and _matches_scoped_target(row, scope["target"])
                   for scope in SOURCE_SCOPE_CATALOG["alternative_source_scopes"]):
            raise ValueError("Unsupported target-specific guaranteed-source alternatives; reviewed chest target only")
    for scope in SOURCE_SCOPE_CATALOG["directed_source_scopes"]:
        if condition == scope["source"]:
            if not _matches_scoped_target(row, scope["target"]):
                raise ValueError(f"Target-specific source applicability belongs only to {scope['error_context']}")
            return
    for scope in SOURCE_SCOPE_CATALOG["single_source_scopes"]:
        if condition == scope["source"]:
            if not _matches_scoped_target(row, scope["target"]):
                raise ValueError("Target-specific source applicability belongs only to its reviewed chest target")
            return
    if condition is not None:
        _validate_source_condition(condition)


def _validate_new_connection(row: Mapping[str, Any]) -> None:
    if not isinstance(row.get("new_connection", False), bool):
        raise ValueError("new_connection must be a boolean")
    if row.get("new_connection") and (
        not row.get("exit") or row.get("requires_guaranteed_source") is not None
        or row.get("requires_any_guaranteed_source") is not None
        or row.get("required_for_generation", True)
    ):
        raise ValueError("New optional connections need unconditional rule installation, not target applicability")


def _validate_source_condition(condition: Any) -> None:
    """Narrow a partial witness to a native source policy, never invent a source."""
    sources = {source.key for source in ABILITY_SOURCES if source.can_be_swallowed}
    if (not isinstance(condition, dict) or set(condition) != {"source_key", "ability"}
            or not isinstance(condition["source_key"], str) or condition["source_key"] not in sources
            or not isinstance(condition["ability"], str) or condition["ability"] == "Normal"
            or condition["ability"] not in ABILITY_NAME_TO_ID):
        raise ValueError("Unsupported guaranteed-source applicability condition")


def _validate_normal_target_invariants(row: Mapping[str, Any]) -> None:
    """Pin exact compartment topology for atomic Normal-capability targets (normal_815, normal_534)."""
    if row.get("id") == "normal_815_vitality":
        owner = "REGION_OLIVE_OCEAN/ROOM_6_CHEST_1"
        prefix = "normal_815_vitality:"
        if tuple(row.get(key) for key in ("kind", "native_room", "region", "location", "exit")) != (
                "block", 815, owner, "VITALITY_CHEST_OLIVE_OCEAN", None):
            raise ValueError("Normal815 belongs only to the Olive Vitality chest")
        if set(row.get("graphs", {})) != {"normal_arrival"}:
            raise ValueError("Normal815 requires its reviewed arrival graph")
        graph = row["graphs"]["normal_arrival"]
        if (graph.get("access") != {"region": owner}
                or graph.get("sources") != [] or graph.get("source_sets") or graph.get("graph_parts")
                or graph.get("starts") != [prefix + "arrival"]
                or graph.get("required_targets") != [prefix + "chest"]
                or graph.get("nodes") != [{"id": prefix + n, "native_room": 815} for n in ("arrival", "chest")]
                or len(graph.get("routes", [])) != 1
                or graph["routes"][0].get("capability") != "normal_815_vitality_sequence"):
            raise ValueError("Normal815 requires independent room access and its bounded Normal sequence")
    if row.get("id") in {"normal_534_mustard_entry", "normal_534_room15_entry"}:
        destination_room, destination_region, arrival = (
            (310, "REGION_MUSTARD_MOUNTAIN/ROOM_4_CHEST", "arrival")
            if row['id'] == "normal_534_mustard_entry" else
            (533, "REGION_MUSTARD_MOUNTAIN/ROOM_4_15", "room15_arrival"))
        if tuple(row.get(key) for key in ("kind", "native_room", "region", "exit")) != (
                "block", destination_room, "REGION_RAINBOW_ROUTE/ROOM_1_34", destination_region):
            raise ValueError("Normal534 prefix belongs only to the Mustard entrance")
        for graph in row.get("graphs", {}).values():
            prefix = "normal_534_mustard_entry:"
            if (graph.get("access") != {"region": "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4"}
                    or [(route.get("from"), route.get("to"), route.get("required_equipment"),
                         route.get("capability"), route.get("uses_object"))
                        for route in graph.get("routes", ()) if not route.get("room_transition")] != [
                            (prefix + start, prefix + end, ["Normal"], capability, identity)
                            for start, end, capability, identity in (
                                ("rainbow34", "lower_payload", "normal_534_twister_payload", "0x088B59B4"),
                                ("lower_payload", "lower_clear", "normal_534_dee_payload", "0x088B596C"))]
                    or [(source.get("id"), source.get("inventory_id"), source.get("node"))
                        for source in graph.get("sources", ())] != [
                            (identity, "room:534/template:" + identity, prefix + node)
                            for identity, node in (("0x088B59B4", "rainbow34"),
                                                   ("0x088B596C", "lower_payload"))]
                    or graph.get("starts") != [prefix + "hub4"]
                    or graph.get("required_targets") != [prefix + arrival]
                    or graph.get("nodes") != [
                        {"id": prefix + key, "native_room": room}
                        for key, room in (("hub4", 590), ("rainbow34", 534),
                                          ("lower_payload", 534), ("lower_clear", 534), (arrival, destination_room))]
                    or [(route.get("from"), route.get("to"), route.get("required_equipment"),
                         route.get("room_transition"), route.get("room_instance"))
                        for route in graph.get("routes", ()) if route.get("room_transition")] != [
                            (prefix + a, prefix + b, ["Normal"], True, "reset")
                            for a, b in (("hub4", "rainbow34"), ("lower_clear", arrival))]):
                raise ValueError("Normal534 requires the reviewed finite-payload Hub4 prefix")


def _validate_mirra_and_master_invariants(row: Mapping[str, Any]) -> None:
    """Pin exact compartment topology for bespoke Mirra puff and Central Master routes."""
    from .master_source import MASTER719_CAPABILITY

    if any(route.get("capability") == MASTER719_CAPABILITY
           for graph in row.get("graphs", {}).values() for route in graph.get("routes", ())) and (
        row.get("id"), row.get("kind"), row.get("native_room"), row.get("region"), row.get("exit")
    ) != (
        "bomb_719_room13", "block", 719, "REGION_CARROT_CASTLE/ROOM_5_07",
        "REGION_CARROT_CASTLE/ROOM_5_13__LOGIC__ENTRY_FROM_5_07",
    ):
        raise ValueError("Central Master belongs only to the reviewed Carrot entry")
    if any(route.get("capability") == "mirra_141_top_normal_puff"
           for graph in row.get("graphs", {}).values() for route in graph.get("routes", ())) and (
            row.get("id"), row.get("kind"), row.get("native_room"), row.get("region"), row.get("exit")) != (
            "mirra_141_top_mustard", "block", 141,
            "REGION_RAINBOW_ROUTE/ROOM_1_41__LOGIC__TOP_MUSTARD",
            "REGION_MUSTARD_MOUNTAIN/ROOM_4_07"):
        raise ValueError("Mirra141 Normal clearance belongs only to the top Mustard exit")
    if any(route.get("capability") == "mirra_141_east_normal_puff"
           for graph in row.get("graphs", {}).values() for route in graph.get("routes", ())) and (
            row.get("id"), row.get("kind"), row.get("native_room"), row.get("region"), row.get("exit")) != (
            "mirra_141_east_moonlight", "block", 141,
            "REGION_RAINBOW_ROUTE/ROOM_1_41__LOGIC__EAST_MOONLIGHT",
            "REGION_MOONLIGHT_MANSION/ROOM_2_16"):
        raise ValueError("Mirra141 Normal clearance belongs only to the east Moonlight exit")
    if any(route.get("capability", "").startswith("mirra_117_")
           for graph in row.get("graphs", {}).values() for route in graph.get("routes", ())) and (
            row.get("id"), row.get("kind"), row.get("native_room"), row.get("region"), row.get("exit")) != (
            "mirra_117_carrot", "block", 117, "REGION_RAINBOW_ROUTE/ROOM_1_24",
            "REGION_CARROT_CASTLE/ROOM_5_02"):
        raise ValueError("Mirra117 Normal clearance belongs only to the Carrot exit")
    if row.get("id") == "mirra_117_carrot":
        for graph in row.get("graphs", {}).values():
            if graph.get("access") != {"region": "REGION_RAINBOW_ROUTE/ROOM_1_HUB_3"}:
                raise ValueError("Mirra117 requires independent native192 access")
            if [(source.get("id"), source.get("inventory_id"), source.get("node"))
                for source in graph.get("sources", ())] != [
                    ("0x088B9904", "room:117/template:0x088B9904", "mirra_117_carrot:arrival"),
                    ("0x088B9874", "room:117/template:0x088B9874", "mirra_117_carrot:ladder")]:
                raise ValueError("Mirra117 requires its original two finite payloads")
    if any(route.get("capability") == "mirra_811_normal_puff"
           for graph in row.get("graphs", {}).values() for route in graph.get("routes", ())) and (
            row.get("id"), row.get("kind"), row.get("native_room"), row.get("region"), row.get("exit")) != (
            "mirra_811_olive", "block", 811, "REGION_OLIVE_OCEAN/ROOM_6_10",
            "REGION_OLIVE_OCEAN/ROOM_6_15"):
        raise ValueError("Mirra811 Normal clearance belongs only to the Olive15 exit")
    if row.get("id") == "mirra_811_olive" and any(
            graph.get("access") != {"region": "REGION_OLIVE_OCEAN/ROOM_6_11"}
            or graph.get("sources") for graph in row.get("graphs", {}).values()):
        raise ValueError("Mirra811 requires independent native829 access without acquired equipment")


def _validate_target(row: Mapping[str, Any]) -> None:
    _validate_normal_target_invariants(row)
    _validate_mirra_and_master_invariants(row)
    _validate_new_connection(row)
    if not isinstance(row.get("fail_closed", False), bool):
        raise ValueError("fail_closed must be a boolean")
    if row.get("fail_closed") and not row.get("exit"):
        raise ValueError("fail_closed requires an exit target")
    _validate_scoped_sources(row)
    if not isinstance(row.get("enforce_standard_carry_limit", False), bool):
        raise ValueError("enforce_standard_carry_limit must be a boolean")
    if "enforce_standard_carry_limit_modes" in row:
        modes = row["enforce_standard_carry_limit_modes"]
        if (not isinstance(modes, list) or not modes
                or any(type(mode) is not int or mode not in {0, 1, 2} for mode in modes)
                or len(set(modes)) != len(modes)):
            raise ValueError("enforce_standard_carry_limit_modes must list unique mode integers")
        if row.get("enforce_standard_carry_limit"):
            raise ValueError(
                "enforce_standard_carry_limit and enforce_standard_carry_limit_modes are mutually exclusive"
            )
    if not isinstance(row.get("required_for_generation", True), bool):
        raise ValueError("required_for_generation must be a boolean")
    if not row.get("required_for_generation", True) and not row.get("optional_route_evidence"):
        raise ValueError("Optional traversal route needs independent bypass evidence")
    region = data.regions.get(row["region"])
    if region is None:
        raise ValueError(f"Unknown traversal owner: {row['region']}")
    exit_name, location = row.get("exit"), row.get("location")
    if bool(exit_name) == bool(location):
        raise ValueError("Traversal target must name exactly one exit or location")
    if exit_name and exit_name not in region.exits:
        raise ValueError(f"Traversal target is not an exit of its owner: {exit_name}")
    if location and location not in region.locations:
        raise ValueError(f"Traversal target is not a location of its owner: {location}")


@lru_cache(maxsize=1)
def _room_catalog() -> tuple[tuple[dict[str, Any], ...], dict[str, Any], dict[str, Any]]:
    return load_room_traversal({name: {"traversal": region.traversal} for name, region in data.regions.items()},
                               require_inventory=True)


@lru_cache(maxsize=1)
def _room_targets_by_id() -> dict[str, dict[str, Any]]:
    # Catalog loading already rejects duplicate target IDs.
    return {row["id"]: row for row in _room_catalog()[0]}


def room_traversal_target(target_id: str) -> dict[str, Any]:
    """Look up a validated traversal target without scanning its room or kind."""
    return _room_targets_by_id()[target_id]


def room_traversal_targets(kind: str) -> tuple[dict[str, Any], ...]:
    """Return all validated room traversal target rows of category *kind*."""
    return tuple(row for row in _room_catalog()[0] if row["kind"] == kind)


@lru_cache(maxsize=None)
def room_traversal_graph(target_id: str, witness: str, area_keys: bool = False) -> TraversalGraph:
    """Compile and cache named *witness* on room traversal *target_id*."""
    row = room_traversal_target(target_id)
    _, source_sets, graph_parts = _room_catalog()
    return compile_room_graph(row["graphs"][witness], source_sets, area_keys=area_keys, graph_parts=graph_parts,
                              advanced=witness in row.get("advanced_graphs", ()), require_inventory=True)


def is_advanced_witness(row: Mapping[str, Any], witness: str, graph: TraversalGraph) -> bool:
    """Whether a witness requires Advanced Logic via explicit marker, ability tier, or Central Master carry."""
    return graph_is_advanced_only(graph, explicit_advanced=witness in row.get("advanced_graphs", ()))


def _bare_graph_reachable(graph: TraversalGraph, *, ignore_attacks: bool) -> set[str]:
    """Conservative topology check, ignoring items, equipment and object state."""
    reached = {start.node for start in graph.starts}
    while True:
        expanded = reached | {edge.target for edge in graph.routes if edge.source in reached
                              and (not ignore_attacks or edge.capability is None)}
        if expanded == reached:
            return reached
        reached = expanded


def _room16_witness_attacks(graph: TraversalGraph, source_key: str) -> set[str]:
    if (not graph.placements or graph.unavailable_reason is not None
            or graph.requires_fixed_grant or graph.requires_all_hub_switches
            or any(start.equipped != "Normal" for start in graph.starts)
            or any(source.source_key != source_key or source.source_choices
                   or source.native_grants or source.renewable for source in graph.placements)):
        raise ValueError("Room16 witness does not use the declared finite source")
    attacks: set[str] = set()
    equipment: set[str] = set()
    for edge in graph.routes:
        if edge.water_state != "dry" or edge.recover_dropped_ability or edge.opens:
            raise ValueError(
                "Room16 source proof does not support swimming, dropped equipment, or persistent gates"
            )
        if edge.capability is not None:
            providers = (CAPABILITY_ABILITIES[edge.capability]
                         if edge.allowed_abilities is None else edge.allowed_abilities)
            if len(providers) != 1 or "Normal" in providers:
                raise ValueError("Room16 attack must require one guaranteed source ability")
            attacks.update(providers)
        if edge.required_equipment is not None:
            equipment.update(edge.required_equipment - {"Normal"})
    if (not graph.required_targets <= _bare_graph_reachable(graph, ignore_attacks=False)
            or graph.required_targets & _bare_graph_reachable(graph, ignore_attacks=True)):
        raise ValueError("Room16 witness does not require an attack to reach its target")
    if len(attacks) != 1 or not equipment <= attacks:
        raise ValueError("Room16 witness must have a single consistent source ability")
    if graph.required_guaranteed_source is not None and (
            graph.required_guaranteed_source != (source_key, next(iter(attacks)))):
        raise ValueError("Room16 witness source guard disagrees with its attack")
    return attacks


def room16_source_exclusion(policy: SourcePolicy, *, advanced: bool) -> str | None:
    """Explain only the exact Room 4-16 singleton-source diagnostic.

    This is not a reachability proof. Qualifying source grants leave access and
    fill failures unexplained. Unknown witness shapes also stay unclassified.
    """
    try:
        row = room_traversal_target("switch_533_room16")
    except KeyError as error:
        raise ValueError("Room16 catalog target changed") from error
    if (row.get("kind") != "switch" or row.get("fail_closed") is not True
            or row.get("required_for_generation") is not False
            or row.get("region") != "REGION_MUSTARD_MOUNTAIN/ROOM_4_15"
            or row.get("exit") != "REGION_MUSTARD_MOUNTAIN/ROOM_4_16" or row.get("native_room") != 533
            or "requires_any_guaranteed_source" in row or row.get("enforce_standard_carry_limit")
            or row.get("enforce_standard_carry_limit_modes")
            or row.get("renewable_applicability_graphs")):
        raise ValueError("Room16 source proof target changed")
    condition = row.get("requires_guaranteed_source")
    if not isinstance(condition, dict) or condition.keys() != {"source_key", "abilities"}:
        raise ValueError("Room16 source proof requires one declared source")
    source_key, declared = condition["source_key"], condition["abilities"]
    if not isinstance(source_key, str) or not isinstance(declared, list):
        raise ValueError("Invalid Room16 source declaration")
    _, source_sets, graph_parts = _room_catalog()
    graphs = _validate_graphs(row, source_sets, graph_parts, require_inventory=True)

    all_abilities: set[str] = set()
    standard_abilities: set[str] = set()
    for name, graph in graphs.items():
        attacks = _room16_witness_attacks(graph, source_key)
        all_abilities.update(attacks)
        if not is_advanced_witness(row, name, graph):
            standard_abilities.update(attacks)

    if all_abilities != set(declared) or len(declared) != len(all_abilities) or not standard_abilities:
        raise ValueError("Room16 witness abilities disagree with source eligibility")
    grant = policy.grant(source_key, lambda _: True).guaranteed
    if len(grant) != 1 or not grant <= all_abilities:
        return "unqualified_foley_source"
    if not advanced and not grant <= standard_abilities:
        return "advanced_route_disabled"
    return None
