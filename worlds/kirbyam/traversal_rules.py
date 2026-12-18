"""Install reviewed action witnesses from the shared room catalog."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable

from .data import SPECIAL_ROUTE_PROFILES, LocationCategory, data, format_entrance_label, load_json_data
from .enemy_ability_data import ABILITY_SOURCES
from .generation_logging import log_generation_diagnostic
from .items import ABILITY_UNLOCK_ITEM_ID_BY_NAME, ABILITY_UNLOCK_ITEM_LABEL_BY_NAME, ABILITY_UNLOCK_NAME_BY_ITEM_ID
from . import traversal
from .phone_traversal import phone_alternative_rule
from .traversal import SourcePolicy, TraversalGraph
from .traversal_data import (
    graph_access_regions, graph_items, has_graph_access, is_advanced_witness, requires_all_traversal_witnesses,
    room_traversal_graph, room_traversal_target, room_traversal_targets,
)


def extra_traversal_targets() -> tuple[dict[str, Any], ...]:
    """Return catalog targets for fuse, rope, block, switch, reinforced, and metal obstacles."""
    return (room_traversal_targets("fuse") + room_traversal_targets("rope")
            + room_traversal_targets("block") + room_traversal_targets("switch")
            + room_traversal_targets("reinforced") + room_traversal_targets("metal"))


def advanced_traversal_enabled(world: Any) -> bool:
    """Missing settings in old fixtures/slots retain the safe standard baseline."""
    option = getattr(getattr(world, "options", None), "advanced_logic", None)
    return getattr(option, "value", 0) == 1


def fixed_source_profile_enabled(world: Any, profile_name: str, mode: int) -> bool:
    """Match the option scope shared by an exact witness and its permission item."""
    profile = SPECIAL_ROUTE_PROFILES[profile_name]
    return mode in profile["fixed_source_modes"] and world._area_keys_enabled() is profile["area_keys"]


def target_graphs(row: dict[str, Any], area_keys: bool, *, advanced: bool = False) -> tuple[TraversalGraph, ...]:
    """Compile witness graphs for *row*, filtering out Advanced-only witnesses when *advanced* is False."""
    explicit_advanced = row.get("advanced_graphs", ())
    selected: list[TraversalGraph] = []
    for witness in row["graphs"]:
        if not advanced and witness in explicit_advanced:
            continue
        graph = room_traversal_graph(row["id"], witness, area_keys)
        if not advanced and is_advanced_witness(row, witness, graph):
            continue
        selected.append(graph)
    return tuple(selected)


def graph_succeeds(graph: TraversalGraph, policy: SourcePolicy, owned: frozenset[str], gating: bool,
                   *, retries: bool, advanced: bool = True,
                   enforce_carry_limit: bool | None = None) -> bool:
    """Evaluate *graph* and return True iff all declared ``required_targets`` are reached."""
    if enforce_carry_limit is None:
        result = graph.evaluate(policy, owned, gating, allow_documented_retries=retries,
                                advanced_logic=advanced)
    else:
        result = graph.evaluate(policy, owned, gating, allow_documented_retries=retries,
                                advanced_logic=advanced, enforce_carry_limit=enforce_carry_limit)
    return bool(graph.required_targets) and all(result.reaches(target) for target in graph.required_targets)


_ABILITY_PERMISSION_ITEMS = frozenset(ABILITY_UNLOCK_ITEM_LABEL_BY_NAME.values())


def witness_items(graphs: tuple[TraversalGraph, ...]) -> frozenset[str]:
    """All permission and route items relevant to the supplied witnesses."""
    return _ABILITY_PERMISSION_ITEMS.union(*(graph_items(graph) for graph in graphs))


def witness_access_rule(
    world: Any, policy: SourcePolicy, graphs: tuple[TraversalGraph, ...], gating: bool, *,
    retries: bool, advanced: bool = True, enforce_carry_limit: bool | None = None,
    shared_route_items: bool = False,
) -> Callable[[Any], bool]:
    """Compile an OR of independently reachable and satisfied JSON witnesses.

    Some combined rules already expose the union of their route items to each
    graph. Other installers isolate each witness's route items. Retain those
    scopes explicitly while keeping the same read-only rule for generation and
    Tracker reconstruction.
    """
    base_items = _ABILITY_PERMISSION_ITEMS if gating else frozenset()
    persistent_cache = getattr(world, "_dynamic_traversal_bundle", None) is not None
    all_items = base_items.union(*(graph_items(graph) for graph in graphs))
    candidates = tuple(
        (
            idx,
            graph,
            all_items if shared_route_items else (base_items | graph_items(graph)),
        )
        for idx, graph in enumerate(graphs)
    )
    eval_cache: dict[tuple[int, frozenset[str]], bool] = {}
    cache_ctx: list[Any] = [None, None]

    def _eval(idx: int, graph: TraversalGraph, relevant_owned: frozenset[str]) -> bool:
        key = (idx, relevant_owned)
        cached = eval_cache.get(key)
        if cached is None:
            cached = graph_succeeds(
                graph, policy, relevant_owned, gating,
                retries=retries, advanced=advanced, enforce_carry_limit=enforce_carry_limit,
            )
            eval_cache[key] = cached
        return cached

    from .area_keys import effective_hub_connection_item_label

    combined = bool(getattr(world, "_combine_area_keys_and_hub_connections_enabled", lambda: False)())

    def rule(state: Any) -> bool:
        hooks = (
            TraversalGraph.evaluate,
            SourcePolicy.grant,
            SourcePolicy.dropped_star_grant,
            traversal.STANDARD_CARRY_LIMIT,
        )
        if hooks != cache_ctx[1] or (not persistent_cache and state is not cache_ctx[0]):
            eval_cache.clear()
            cache_ctx[0] = state
            cache_ctx[1] = hooks
        owned = frozenset(
            item for item in all_items
            if state.has(effective_hub_connection_item_label(item, combined=combined), world.player)
        )
        return any(
            has_graph_access(world, state, graph) and _eval(idx, graph, owned & relevant)
            for idx, graph, relevant in candidates
        )

    return rule


def matching_entrances(world: Any, region_name: str, exit_name: str) -> list[Any]:
    """Return the canonical entrance and any parallel physical portal siblings."""
    from .data import format_region_label

    base = format_entrance_label(region_name, exit_name)
    get_region = getattr(world.multiworld, "get_region", None)
    if callable(get_region):
        region_label = format_region_label(region_name)
        try:
            region = get_region(region_label, world.player)
        except KeyError:
            region = None
        exits = getattr(region, "exits", None)
        if exits is not None:
            matches = [ex for ex in exits if ex.name == base or ex.name.startswith(f"{base} [")]
            if matches:
                return matches
    return [world.multiworld.get_entrance(base, world.player)]


def register_witness_dependencies(world: Any, entrance: Any, graphs: tuple[TraversalGraph, ...]) -> None:
    """Register AP indirect region dependencies on *entrance* for all ``access_region`` nodes."""
    for name in {name for graph in graphs for name in graph_access_regions(graph)}:
        world.multiworld.register_indirect_condition(world.multiworld.get_region(name, world.player), entrance)


def target_uses_standard_carry_limit(
    row: dict[str, Any], *, advanced: bool, policy: SourcePolicy | None = None,
) -> bool:
    """Apply the carry limit only where Standard source coverage has been reviewed."""
    if advanced:
        return False
    if row.get("enforce_standard_carry_limit", False):
        return True
    modes = row.get("enforce_standard_carry_limit_modes", ())
    return policy is not None and policy.mode in modes


def target_applies(row: dict[str, Any], policy: SourcePolicy) -> bool:
    """Scope partial witnesses without rejecting unsupported source policies."""
    condition = row.get("requires_guaranteed_source")
    alternatives = row.get("requires_any_guaranteed_source")
    if condition is None and alternatives is None:
        return True
    if alternatives is not None:
        conditions = alternatives
    else:
        assert condition is not None
        conditions = (condition,)
    return any(
        len(grant := policy.grant(entry["source_key"], lambda _: True).guaranteed) == 1
        and grant <= frozenset(entry.get("abilities", (entry.get("ability"),)))
        for entry in conditions
    ) or reviewed_renewable_witness(row, policy)


def reviewed_renewable_witness(row: dict[str, Any], policy: SourcePolicy, *, advanced: bool = False) -> bool:
    """Check a declared live retry route, without treating a roll as guaranteed."""
    witnesses = row.get("renewable_applicability_graphs", ())
    if not witnesses or getattr(policy, "mode", None) != 2 or not getattr(policy, "statue_mask", 0):
        return False
    for name in witnesses:
        graph = room_traversal_graph(row["id"], name)
        carry = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
        if graph_succeeds(
            graph, policy, graph_items(graph), False, retries=True,
            advanced=advanced, enforce_carry_limit=carry,
        ):
            return True
    return False


@lru_cache(maxsize=1)
def _progression_permissions() -> tuple[dict[str, Any], dict[int, tuple[str, ...]]]:
    return _compile_progression_permissions(load_json_data("regions/rooms.json"),
                                            load_json_data("abilities.json"))


def _collect_permission_routes(rooms: Any) -> dict[str, Any]:
    routes: dict[str, Any] = {}
    for owner, room in rooms.items():
        if not isinstance(room, dict) or "permission_progression_routes" not in room:
            continue
        declarations = room["permission_progression_routes"]
        if owner not in data.regions or not isinstance(declarations, dict) or not declarations:
            raise ValueError(f"Invalid Kirby permission route owner: {owner!r}")
        for name, predicate in declarations.items():
            if not isinstance(name, str) or not name.strip() or name in routes:
                raise ValueError(f"Duplicate or invalid Kirby permission route: {name!r}")
            routes[name] = predicate
    return routes


def _validate_permission_leaf(kind: str, value: Any, sources: set[str]) -> bool:
    if kind == "guaranteed_source":
        return isinstance(value, str) and value in sources
    if kind == "fixed_source_profile" and isinstance(value, str):
        profile = SPECIAL_ROUTE_PROFILES.get(value, {})
        return bool(profile.get("fixed_source_modes")) and type(profile.get("area_keys")) is bool
    if kind in ("check_exists", "physical_minor_check") and isinstance(value, str):
        loc = data.locations.get(value)
        return loc is not None and (kind == "check_exists" or loc.category == LocationCategory.MINOR_CHEST)
    if kind == "entrance_exists" and isinstance(value, dict) and set(value) == {"from_region", "to_region"}:
        source, destination = value["from_region"], value["to_region"]
        region = data.regions.get(source) if isinstance(source, str) else None
        return region is not None and isinstance(destination, str) and destination in region.exits
    if kind == "reviewed_graph_sources" and isinstance(value, dict) and set(value) == {"target", "witnesses"}:
        target_id = value["target"]
        try:
            target = room_traversal_target(target_id) if isinstance(target_id, str) else None
        except KeyError:
            target = None
        witnesses = value["witnesses"]
        return (
            target is not None and isinstance(witnesses, list) and bool(witnesses)
            and all(isinstance(name, str) and name in target["graphs"] for name in witnesses)
        )
    return False


def _validate_permission_clause(
    clause: Any, active: frozenset[str], routes: dict[str, Any], sources: set[str],
) -> None:
    if clause == "advanced_logic":
        return
    if not isinstance(clause, dict) or len(clause) != 1:
        raise ValueError(f"Invalid Kirby permission predicate: {clause!r}")
    kind, value = next(iter(clause.items()))
    if kind in ("all_of", "any_of") and isinstance(value, list) and value:
        for child in value:
            _validate_permission_clause(child, active, routes, sources)
        return
    if kind == "route" and isinstance(value, str) and value in routes and value not in active:
        _validate_permission_clause(routes[value], active | {value}, routes, sources)
        return
    if _validate_permission_leaf(kind, value, sources):
        return
    raise ValueError(f"Invalid Kirby permission predicate: {clause!r}")


def _collect_permission_promotions(abilities: Any, routes: dict[str, Any]) -> dict[int, tuple[str, ...]]:
    by_code: dict[int, tuple[str, ...]] = {}
    for ability, row in abilities.items():
        if not isinstance(row, dict) or "progression_permission" not in row:
            continue
        binding = row["progression_permission"]
        if not isinstance(binding, dict) or set(binding) != {"item", "routes"}:
            raise ValueError(f"Invalid Kirby permission promotion: {ability!r}")
        key, names = binding["item"], binding["routes"]
        code = data.item_key_to_id.get(key) if isinstance(key, str) else None
        if (code is None or code in by_code or "Abilities" not in data.items[code].tags
                or code != ABILITY_UNLOCK_ITEM_ID_BY_NAME.get(ability)
                or not isinstance(names, list) or not names
                or any(not isinstance(name, str) or name not in routes for name in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"Invalid Kirby permission promotion: {ability!r}")
        by_code[code] = tuple(names)
    return by_code


def _compile_progression_permissions(
    rooms: Any, abilities: Any,
) -> tuple[dict[str, Any], dict[int, tuple[str, ...]]]:
    if not isinstance(rooms, dict) or not isinstance(abilities, dict):
        raise ValueError("Invalid Kirby permission catalogs")
    routes = _collect_permission_routes(rooms)
    sources = {source.key for source in ABILITY_SOURCES}
    for route, clause in routes.items():
        _validate_permission_clause(clause, frozenset({route}), routes, sources)
    return routes, _collect_permission_promotions(abilities, routes)


def _entity_exists_predicate(world: Any, kind: str, value: Any) -> bool:
    multiworld = getattr(world, "multiworld", None)
    lookup = getattr(multiworld, "get_location" if kind == "check_exists" else "get_entrance", None)
    if lookup is None:
        return False
    try:
        name = (data.locations[value].label if kind == "check_exists"
                else format_entrance_label(value['from_region'], value['to_region']))
        lookup(name, world.player)
    except KeyError:
        return False
    return True


def _reviewed_graph_source_predicate(world: Any, raw: dict[str, Any], ability: str, value: dict[str, Any]) -> bool:
    rt_opt = getattr(getattr(world, "options", None), "experimental_room_transition_randomization", None)
    if getattr(rt_opt, "value", 0) != 0 and getattr(world, "_dynamic_traversal_bundle", None) is None:
        if ability in traversal.ADVANCED_ONLY_ABILITIES and not advanced_traversal_enabled(world):
            return False
        weight = int(raw.get("ability_randomization_no_ability_weight", 0))
        allowed = raw.get("allowed_abilities", ())
        return weight < 100 and (not allowed or ability in allowed)
    statues = getattr(getattr(world, "options", None), "ability_randomization_statues", None)
    policy = SourcePolicy(raw, bool(getattr(statues, "value", 0)))
    row = room_traversal_target(value["target"])
    if not target_applies(row, policy):
        return False
    for name in value["witnesses"]:
        graph = room_traversal_graph(row["id"], name)
        if not graph.source_condition_met(policy):
            continue
        rooms = {node.key: node.room for node in graph.nodes}
        for source in graph.placements:
            grant = policy.grant(source.source_key, lambda _: True, native_room=rooms[source.node])
            if ability in grant.guaranteed or (
                source.renewable and source.retry_evidence and grant.randomized and ability in grant.abilities
            ):
                return True
    return False


def _permission_predicate(world: Any, ability: str, clause: Any, routes: dict[str, Any]) -> bool:
    if ability in traversal.ADVANCED_ONLY_ABILITIES and not advanced_traversal_enabled(world):
        return False
    if clause == "advanced_logic":
        return advanced_traversal_enabled(world)
    kind, value = next(iter(clause.items()))
    if kind in ("all_of", "any_of"):
        checks = (_permission_predicate(world, ability, child, routes) for child in value)
        return all(checks) if kind == "all_of" else any(checks)
    if kind == "route":
        return _permission_predicate(world, ability, routes[value], routes)
    if kind == "physical_minor_check":
        return (bool(getattr(world, "ENABLE_MINOR_CHESTS", False))
                and data.locations[value].source_rom_offset is not None)
    if kind in ("check_exists", "entrance_exists"):
        return _entity_exists_predicate(world, kind, value)
    raw = getattr(world, "_enemy_copy_ability_policy", None)
    if not isinstance(raw, dict):
        return False
    if kind == "fixed_source_profile":
        return fixed_source_profile_enabled(world, value, int(raw.get("mode", 0)))
    if kind == "guaranteed_source":
        return SourcePolicy(raw).grant(value, lambda _: True).guaranteed == frozenset({ability})
    if kind == "reviewed_graph_sources":
        return _reviewed_graph_source_predicate(world, raw, ability, value)
    raise ValueError(f"Unknown Kirby permission predicate: {kind!r}")


def permission_is_progression(world: Any, item_code: int) -> bool:
    """Return True if Ability Unlock *item_code* gates a reachable route under *world*.

    Called both during ``create_item_by_code`` and again in ``create_regions``
    because ``check_exists``/``entrance_exists`` predicates cannot resolve before
    regions and locations are instantiated.
    """
    routes, by_code = _progression_permissions()
    names = by_code.get(item_code)
    if names is None or not world._ability_gating_enabled():
        return False
    ability = ABILITY_UNLOCK_NAME_BY_ITEM_ID[item_code]
    if ability in traversal.ADVANCED_ONLY_ABILITIES and not advanced_traversal_enabled(world):
        return False
    return any(_permission_predicate(world, ability, routes[name], routes) for name in names)


def static_room16_witness(policy: SourcePolicy, *, advanced: bool = False) -> bool:
    """Check source feasibility for the RoomSanity visit, not world reachability."""
    from .conditional_routes import Room16TimerContract, mode_scoped_graphs
    if Room16TimerContract.enabled(policy):
        return graph_succeeds(Room16TimerContract.graph(), policy, frozenset(), False, retries=False)
    row = room_traversal_target("switch_533_room16")
    mode_graphs = mode_scoped_graphs(row, policy)
    if any(
        graph_succeeds(
            graph, policy, graph_items(graph), False,
            retries=(policy.mode == 2 and bool(policy.statue_mask)
                     and any(placement.renewable for placement in graph.placements)),
        )
        for graph in mode_graphs
    ):
        return True
    if target_applies(row, policy):
        return any(
            graph_succeeds(graph, policy, graph_items(graph), False, retries=False)
            for graph in target_graphs(row, False, advanced=advanced)
        )
    return False


def static_extra_witness(policy: SourcePolicy, *, advanced: bool = False) -> bool:
    """Check the same assignment as the ROM, without assuming source access.

    This is a source-feasibility filter, not a fill/reachability proof. Optional
    alternative routes can remain closed when their reviewed sources cannot
    supply the capability; they must document the independent ordinary bypass.
    """
    return all(
        not target_applies(row, policy) or not row.get("required_for_generation", True)
        or any(graph_succeeds(
            graph, policy, graph_items(graph), False, retries=False,
            advanced=advanced,
            enforce_carry_limit=target_uses_standard_carry_limit(row, advanced=advanced, policy=policy),
        ) for graph in target_graphs(row, False, advanced=advanced))
        or reviewed_renewable_witness(row, policy, advanced=advanced)
        for row in extra_traversal_targets()
    )


def _install_unbacked_extra_rules(world: Any, target_id: str, location_key: str) -> None:
    from worlds.generic.Rules import add_rule

    # Preserve legacy fallbacks except for new optional connections and
    # existing exits explicitly migrated to fail-closed source-backed logic.
    for row in extra_traversal_targets():
        if (row.get("id"), row.get("location")) == (target_id, location_key):
            # Missing policy data is not a source-independent solution.
            # Real unsupported policies retain their documented fallback.
            try:
                yellow = world.multiworld.get_location(data.locations[row["location"]].label, world.player)
            except KeyError:
                pass  # Minor chests are disabled.
            else:
                add_rule(yellow, lambda state: False)
        if row.get("new_connection") or row.get("fail_closed"):
            for target in matching_entrances(world, row["region"], row["exit"]):
                add_rule(target, lambda state: False)


def _or_access_rule(primary: Callable[[Any], bool], secondary: Callable[[Any], bool]) -> Callable[[Any], bool]:
    def rule(state: Any) -> bool:
        return primary(state) or secondary(state)
    return rule


def _resolve_extra_targets(world: Any, row: dict[str, Any]) -> list[Any]:
    if row.get("exit"):
        return matching_entrances(world, row["region"], row["exit"])
    try:
        return [world.multiworld.get_location(data.locations[row["location"]].label, world.player)]
    except KeyError:
        return []  # This optional location category is disabled.


def install_extra_traversal_rules(world: Any) -> None:
    """Install source-backed rules (and Phone alternatives) across extra catalog targets."""
    from worlds.generic.Rules import add_rule
    from . import conditional_routes
    from .conditional_routes import Room16TimerContract

    raw = getattr(world, "_enemy_copy_ability_policy", None)
    if not isinstance(raw, dict):
        # Without a source policy, fail-closed exits and bomb_733_yellow stay closed.
        _install_unbacked_extra_rules(world, "bomb_733_yellow", "MINOR_CHEST_SPRAY_PAINT_02")
        return
    policy = SourcePolicy.for_world(world, raw)
    gating = (
        world._any_ability_gating_enabled()
        if hasattr(world, "_any_ability_gating_enabled")
        else world._ability_gating_enabled()
    )
    active_contracts = frozenset(name for name, enabled in (
        (conditional_routes.CANDY_FUSE.CONTRACT, getattr(world, "_candy912_linked_west_fuse", False)),
        (Room16TimerContract.CONTRACT, Room16TimerContract.enabled(policy)),
        (conditional_routes.MUSTARD_MAP_LIVE_CUTTER, conditional_routes.mustard_map_live_cutter_enabled(world, policy)),
    ) if enabled)
    advanced = advanced_traversal_enabled(world)
    bundle = getattr(world, "_dynamic_traversal_bundle", None)
    for row in extra_traversal_targets():
        profile_graphs = (conditional_routes.active_graphs(row, active_contracts, policy)
                          + conditional_routes.mode_scoped_graphs(row, policy, area_keys=world._area_keys_enabled(),
                                                                  options=world.options))
        applies = target_applies(row, policy)
        if not applies and not profile_graphs:
            if row.get("fail_closed"):
                for target in matching_entrances(world, row["region"], row["exit"]):
                    add_rule(target, lambda state: False)
            continue
        targets = _resolve_extra_targets(world, row)
        if not targets:
            continue
        if bundle is not None:
            extra_live = tuple(
                g for g in profile_graphs
                if _graph_still_live(world, g)
            )
            if applies:
                dyn_graphs = bundle.graphs_for_target(row["id"], policy=policy)
                graphs, carry_limited = bundle.effective_graphs_and_carry_limit(
                    row["id"], policy, gating=gating, retries=True,
                    extra_graphs=tuple(g for g in extra_live if g not in dyn_graphs),
                )
            else:
                graphs = extra_live
                carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
        else:
            graphs = ((target_graphs(row, world._area_keys_enabled(), advanced=advanced)
                       if applies else ()) + profile_graphs)
            carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
        required_items = witness_items(graphs)
        if (requires_all_traversal_witnesses(world) and row.get("required_for_generation", True)
                and not any(graph_succeeds(graph, policy, required_items, gating, retries=True,
                                           advanced=advanced, enforce_carry_limit=carry_limited)
                            for graph in graphs)):
            log_generation_diagnostic(
                world, "required_source_witness_missing", stage="source_rule_installation",
                target=row["id"], standard_carry_limit=carry_limited,
            )
            raise ValueError(
                f"No reviewed source witness for {row['id']} in mode {policy.mode}; "
                "unreviewed alternatives are not declared impossible. Try another seed."
            )

        graphs_rule = witness_access_rule(world, policy, graphs, gating, retries=True,
                                          advanced=advanced, enforce_carry_limit=carry_limited,
                                          shared_route_items=True)
        phone_alt = phone_alternative_rule(world, row["location"]) if row.get("location") else None
        rule = _or_access_rule(graphs_rule, phone_alt) if phone_alt is not None else graphs_rule
        for target in targets:
            add_rule(target, rule)
            if row.get("exit"):
                register_witness_dependencies(world, target, graphs)


def _graph_still_live(world: Any, graph: TraversalGraph) -> bool:
    from .dynamic_traversal import _vanilla_graph_matches_live, compute_unchanged_room_edges

    rooms = {n.room for n in graph.nodes}
    if len(rooms) <= 1 and not any(r.room_transition for r in graph.routes):
        return True
    bundle = getattr(world, "_dynamic_traversal_bundle", None)
    unchanged_edges = (
        bundle.unchanged_room_edges
        if (bundle is not None and bundle.unchanged_room_edges)
        else compute_unchanged_room_edges(world)
    )
    return _vanilla_graph_matches_live(graph, unchanged_edges)
