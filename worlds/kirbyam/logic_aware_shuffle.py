"""Select deterministic ability-source assignments and repair Standard Shuffle grants.

A candidate is tested against the same directed acquisition witnesses as the
world. This preflight does not assume their entry regions are reachable in a
particular seed: Archipelago fill and Kirby's final accessibility audit do that.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import heapq
from itertools import combinations, count, islice, product
import json
import logging
from typing import Any, Callable

from .enemy_ability_runtime_patch import (
    MAX_SHUFFLE_SOURCE_SWAPS, MAX_SHUFFLE_STATUE_RESERVATIONS, SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS,
    SHUFFLE_STATUE_RESERVATIONS, shuffled_source_grants,
)
from .generation_logging import source_planning_failure
from .peg_traversal import PEG_ROUTES, assignment_has_peg_witness, short_peg_graphs
from .statue_seed import COPY_ABILITY_ROOM
from .traversal import CAPABILITY_ABILITIES, Route, SourcePolicy, TraversalGraph, attack_provider
from .traversal_data import graph_items, room_traversal_targets

# Search assignments, not world seeds. Keep work bounded even for custom pools.
_MAX_CANDIDATES = 640
_MAX_CLOSE_REPAIR_CANDIDATES = 640
_MAX_CLOSE_REPAIR_GAPS = 3
_CHOCOLATE_TARGET = "bomb_517_chocolate"
_MAX_DONORS_PER_GRANT = 3
_BRANCH_WIDTH = 4
_MAX_ROSTER_CUT_CAPACITY = 3
_MAX_POOL_EXCHANGES_TO_TRY = 4
_MAX_UNREFERENCED_EXCHANGES_TO_TRY = 8
_MAX_ADDITIONAL_FEASIBLE_EXCHANGES = 8
_MAX_STATUE_FALLBACK_EXCHANGES = 4
_MAX_STATUE_FALLBACK_CANDIDATES = 192
_REPAIR_FIELDS = {SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS, SHUFFLE_STATUE_RESERVATIONS}
ROSTER_EVIDENCE = "KirbyAM Standard Shuffle roster evidence: "
ROSTER_REJECTION = (
    "KirbyAM Standard Shuffle cannot supply a required reviewed route from this seed's fixed grant rosters. "
    "Try another seed or change the ability randomization options."
)


class KirbyAmShuffleRosterError(ValueError):
    """A proven roster shortage, not a search limit or unexpected failure."""


@dataclass(frozen=True)
class Constraint:
    name: str
    source_keys: frozenset[str]
    wanted: frozenset[str]
    accepts: Callable[[SourcePolicy], bool]
    unconditional_graphs: tuple[TraversalGraph, ...] = ()


def _graph_constraint(
        name: str, graphs: tuple[TraversalGraph, ...],
        applies: Callable[[SourcePolicy], bool] | None = None,
        condition_keys: frozenset[str] = frozenset(), *, must_apply: bool = False,
        standard_carry_limit: bool = False,
) -> Constraint:
    keys = set(condition_keys)
    wanted: set[str] = set()
    for graph in graphs:
        rooms = {node.key: node.room for node in graph.nodes}
        for source in graph.placements:
            if rooms[source.node] != COPY_ABILITY_ROOM:
                keys.update(source.source_choices or (source.source_key,))
        if graph.required_guaranteed_source:
            key, ability = graph.required_guaranteed_source
            keys.add(key)
            wanted.add(ability)
        for route in graph.routes:
            if route.capability:
                wanted.update(route.allowed_abilities or CAPABILITY_ABILITIES[route.capability])
            if route.required_equipment:
                wanted.update(route.required_equipment)

    def accepts(policy: SourcePolicy) -> bool:
        if applies is not None and not applies(policy):
            return not must_apply
        return any(graph.required_targets <= {p.node for p in graph.evaluate(
            policy, graph_items(graph), gating=False, advanced_logic=not standard_carry_limit).positions}
                   for graph in graphs)

    return Constraint(name, frozenset(keys), frozenset(wanted), accepts, graphs if applies is None else ())


def _constraints(initial: SourcePolicy, require_all: bool, room16: bool, area_keys: bool,
                 *, fallback: bool = False) -> tuple[Constraint, ...]:
    from .conditional_routes import mode_scoped_graphs
    from .traversal_rules import (extra_traversal_targets, graph_succeeds, target_applies, target_graphs,
                                  target_uses_standard_carry_limit)
    from .traversal_data import room_traversal_graph

    results: list[Constraint] = []
    if room16:
        row = next(row for row in room_traversal_targets("switch") if row["id"] == "switch_533_room16")
        mode_graphs = mode_scoped_graphs(row, initial, area_keys=area_keys)
        graphs = target_graphs(row, area_keys, advanced=False) + mode_graphs

        def room16_applies(policy: SourcePolicy, target=row) -> bool:
            return target_applies(target, policy) or any(
                graph_succeeds(graph, policy, graph_items(graph), False, retries=False)
                for graph in mode_graphs
            )

        results.append(_graph_constraint(
            row["id"], graphs, room16_applies, frozenset({"FOLEY"}), must_apply=True,
        ))
    if require_all:
        for row in (*room_traversal_targets("wheel"), *room_traversal_targets("peg"), *extra_traversal_targets()):
            if not row.get("required_for_generation", True) or any(c.name == row["id"] for c in results):
                continue
            condition = row.get("requires_guaranteed_source")
            alternatives = row.get("requires_any_guaranteed_source", (condition,) if condition else ())
            keys = frozenset(source["source_key"] for source in alternatives)
            if fallback and (excluded := row.get("repair_fallback_excludes")):
                graphs = tuple(room_traversal_graph(row["id"], name, area_keys) for name in row["graphs"]
                               if name not in excluded and name not in row.get("advanced_graphs", ()))
            else:
                graphs = target_graphs(row, area_keys, advanced=False)
            graphs += short_peg_graphs(row["id"], area_keys)
            applies = lambda policy, target=row: target_applies(target, policy)
            # Once a bounded, source-backed target works, never deliberately
            # disable its scope and let legacy permissive fallback count as a fix.
            conditional = condition is not None or "requires_any_guaranteed_source" in row
            results.append(_graph_constraint(
                row["id"], graphs, applies if conditional else None, keys,
                must_apply=conditional and applies(initial),
                standard_carry_limit=target_uses_standard_carry_limit(row, advanced=False),
            ))
    return tuple(results)


def _optimistic_graph_reaches(graph: TraversalGraph, equipment: set[str]) -> bool:
    """Borrow every supported ability everywhere; ignore lifetime and carry limits."""
    def can_equip(route: Route) -> bool:
        return route.required_equipment is None or bool(equipment & route.required_equipment)

    def can_act(route: Route) -> bool:
        if not route.capability:
            return True
        attacks = {attack_provider(name, route.water_state) for name in equipment}
        allowed = (CAPABILITY_ABILITIES[route.capability]
                   if route.allowed_abilities is None else route.allowed_abilities)
        return bool(attacks & allowed)

    openable = set().union(*(start.opened for start in graph.starts))
    openable.update(route.opens for route in graph.routes
                    if route.opens and can_equip(route) and can_act(route))
    reachable = {start.node for start in graph.starts}
    for _ in graph.nodes:
        old = len(reachable)
        reachable.update(route.target for route in graph.routes
                         if route.source in reachable and can_equip(route)
                         and (can_act(route) or route.opens in openable))
        if len(reachable) == old:
            break
    return bool(graph.starts and graph.required_targets and graph.required_targets <= reachable)


def _graph_roster_options(
        graph: TraversalGraph, policy: SourcePolicy, movable: dict[str, str],
        pools: dict[bool, set[str]], *, without: tuple[bool, frozenset[str]] | None = None,
) -> tuple[set[str], frozenset[str]]:
    available = {"Normal"}
    for start in graph.starts:
        available.update(start.equipment_outcomes)
    rooms = {node.key: node.room for node in graph.nodes}
    omitted_keys = set()
    for source in graph.placements:
        for key in source.source_choices or (source.source_key,):
            room = rooms[source.node]
            statue = key.startswith("STATUE:")
            if key in movable and room != COPY_ABILITY_ROOM:
                if without is not None and without[0] == statue:
                    available.update(pools[statue] - without[1])
                    omitted_keys.add(key)
                else:
                    available.update(pools[statue])
            else:
                available.update(policy.grant(key, lambda _: True, source.native_grants,
                                              native_room=room).abilities)
    return available, frozenset(omitted_keys)


def _graph_roster_cut(
        graph: TraversalGraph, wanted: frozenset[str], policy: SourcePolicy, movable: dict[str, str],
        pools: dict[bool, set[str]],
) -> frozenset[str]:
    """Overestimate all legal swaps and starts, and prove an equipment cut."""
    available, _ = _graph_roster_options(graph, policy, movable, pools)
    missing = wanted - available
    # Do not classify a disconnected graph as a roster shortage.
    if (not missing or _optimistic_graph_reaches(graph, available)
            or not _optimistic_graph_reaches(graph, available | missing)):
        return frozenset()
    return missing


def _shared_roster_cut(
        constraints: tuple[Constraint, ...], policy: SourcePolicy, movable: dict[str, str],
        pools: dict[bool, set[str]],
) -> dict[str, Any] | None:
    """Prove a small capacity conflict using disjoint eligible source families.

    Withhold a grant or a small set of interchangeable grants from one pool.
    Give each graph every other legal grant at once, ignore exact-source
    conditions, and borrow equipment at every node. A target that still
    needs the withheld grants must spend a slot at one of the omitted keys.
    Disjoint families cannot share a slot, even in this optimistic model.
    """
    for statue in (False, True):
        counts = Counter(value for key, value in movable.items() if key.startswith("STATUE:") == statue)
        singletons = [frozenset({ability}) for ability, count in sorted(counts.items())
                      if ability != "Normal" and 1 <= count <= _MAX_ROSTER_CUT_CAPACITY]
        # Use the graph's accepted equipment families, not a hard-coded list
        # of pegs or abilities. Bound the capacity certificate to four demands.
        families = {rule.wanted & (pools[statue] - {"Normal"}) for rule in constraints}
        groups = singletons + sorted((group for group in families if 2 <= len(group) <= 3
                                      and sum(counts[ability] for ability in group) <= _MAX_ROSTER_CUT_CAPACITY),
                                     key=lambda group: tuple(sorted(group)))
        for group in groups:
            capacity = sum(counts[ability] for ability in group)
            demands: list[tuple[str, frozenset[str]]] = []
            for rule in constraints:
                if not rule.wanted & group or not rule.unconditional_graphs:
                    continue
                keys: set[str] = set()
                for graph in rule.unconditional_graphs:
                    available, omitted = _graph_roster_options(graph, policy, movable, pools,
                                                                without=(statue, group))
                    if _optimistic_graph_reaches(graph, available):
                        keys.clear()
                        break
                    if omitted and _optimistic_graph_reaches(graph, available | group):
                        keys.update(omitted)
                if keys:
                    demands.append((rule.name, frozenset(keys)))
            for conflict in combinations(sorted(demands, key=lambda demand: demand[0]), capacity + 1):
                if len(set().union(*(keys for _, keys in conflict))) != sum(len(keys) for _, keys in conflict):
                    continue
                grant = {"ability": next(iter(group))} if len(group) == 1 else {"abilities": sorted(group)}
                return {
                    **grant, "pool": "statue" if statue else "enemy", "available": capacity,
                    "targets": {name: sorted(keys) for name, keys in conflict},
                }
    return None


def _assignment_roster_shortage(
        constraints: tuple[Constraint, ...], policy: SourcePolicy, movable: dict[str, str],
) -> dict[str, Any] | None:
    """Prove a cut after fixing the pool counts, but allow any same-pool arrangement."""
    pools = {statue: {value for key, value in movable.items() if key.startswith("STATUE:") == statue}
             for statue in (False, True)}
    for rule in sorted(constraints, key=lambda row: len(row.wanted)):
        if not rule.unconditional_graphs or not rule.wanted:
            continue
        cuts = [_graph_roster_cut(graph, rule.wanted, policy, movable, pools)
                for graph in rule.unconditional_graphs]
        if all(cuts):
            kinds = sorted(set().union(*cuts))
            if len(kinds) == 1:
                return {"target": rule.name, "ability": kinds[0]}
            return {"target": rule.name, "abilities": kinds}
    return _shared_roster_cut(constraints, policy, movable, pools)


def proven_roster_shortage(raw: dict[str, Any], *, include_statues: bool, require_all: bool,
                          room16: bool, area_keys: bool) -> dict[str, Any] | None:
    """Prove an equipment cut or disjoint demand on the original fixed grant rosters."""
    if (raw.get("mode") != 1 or not include_statues or not require_all
            or not 0 <= raw.get("ability_randomization_no_ability_weight", 100) < 100
            or _REPAIR_FIELDS & raw.keys()):
        return None
    policy = SourcePolicy(raw, include_statues)
    movable = shuffled_source_grants(raw, include_statues)
    return _assignment_roster_shortage(_constraints(policy, require_all, room16, area_keys), policy, movable)


def _pool_exchange_candidates(shortage: dict[str, Any], grants: dict[str, str],
                              degree: Counter[str], *, bounded: bool = True) -> tuple[tuple[str, str], ...]:
    """Try one additional enemy grant for a proven singleton enemy capacity cut."""
    needed = shortage.get("ability")
    if shortage.get("pool") != "enemy" or not needed:
        return ()
    cut_keys = {key for keys in shortage["targets"].values() for key in keys}
    enemies = {key: grant for key, grant in grants.items() if not key.startswith("STATUE:")}
    counts = Counter(enemies.values())
    donors = sorted((key for key, grant in enemies.items()
                     if key not in cut_keys and grant not in {"Normal", "Mini", needed}),
                    key=lambda key: (degree[key], -counts[enemies[key]], key))
    statues = sorted((key for key, grant in grants.items() if key.startswith("STATUE:") and grant == needed),
                     key=lambda key: (degree[key], key))
    spare = [key for key in donors if counts[enemies[key]] > 1]
    # A lone enemy grant can safely move to the statue pool if no enabled
    # preflight constraint references that source. Full route and fill checks still apply.
    unreferenced = [key for key in donors if counts[enemies[key]] == 1 and not degree[key]]
    if not bounded:
        return (*product(spare, statues), *product(unreferenced, statues))
    return (*islice(product(spare, statues), _MAX_POOL_EXCHANGES_TO_TRY),
            *islice(product(unreferenced, statues), _MAX_UNREFERENCED_EXCHANGES_TO_TRY))


def _missing_statue_exchanges(
        constraints: tuple[Constraint, ...], policy: SourcePolicy, grants: dict[str, str],
        degree: Counter[str], blocked: int,
) -> tuple[tuple[str, str], ...]:
    """Rank trades that add a previously absent grant to the statue pool.

    Borrowing all equipment here only prioritizes search. A trade needs a
    concrete assignment passing the same routes and final generation audit.
    """
    enemies = {key: ability for key, ability in grants.items() if not key.startswith("STATUE:")}
    statues = {key: ability for key, ability in grants.items() if key.startswith("STATUE:")}
    enemy_pools, statue_pools = set(enemies.values()), set(statues.values())
    missing = enemy_pools - statue_pools - {"Normal", "Mini"}
    pools = {False: enemy_pools, True: statue_pools}
    graph_rows = []
    for i, rule in enumerate(constraints):
        if not rule.wanted & missing:
            continue
        for graph in rule.unconditional_graphs:
            available, slots = _graph_roster_options(graph, policy, grants, pools, without=(True, frozenset()))
            if slots and not _optimistic_graph_reaches(graph, available):
                graph_rows.append((i, graph, available))
    ranked: list[tuple[int, int, int, str, str]] = []
    for ability in sorted(missing):
        gains = {i for i, graph, available in graph_rows
                 if ability in constraints[i].wanted
                 and _optimistic_graph_reaches(graph, available | {ability})}
        if blocked not in gains:
            continue
        donor = min((key for key, grant in enemies.items() if grant == ability),
                    key=lambda key: (degree[key], key))
        for statue, outgoing in statues.items():
            if outgoing not in enemy_pools or outgoing in {"Normal", "Mini"}:
                continue
            demand = sum(outgoing in rule.wanted for rule in constraints)
            ranked.append((-len(gains),
                           degree[statue], demand, donor, statue))
    return tuple((donor, statue) for _, _, _, donor, statue in sorted(ranked))


@dataclass(frozen=True)
class Assignment:
    grants: dict[str, str]
    origins: dict[str, str]
    swaps: tuple[tuple[str, str], ...] = ()
    reserves: dict[str, str] = field(default_factory=dict)

    def policy(self, base: dict[str, Any]) -> dict[str, Any]:
        return {**base, **({SHUFFLE_SOURCE_SWAPS: self.swaps} if self.swaps else {}),
                **({SHUFFLE_STATUE_RESERVATIONS: self.reserves} if self.reserves else {})}

    def swap(self, first: str, second: str) -> Assignment:
        return Assignment(
            {**self.grants, first: self.grants[second], second: self.grants[first]},
            {**self.origins, first: self.origins[second], second: self.origins[first]},
            (*self.swaps, (first, second)), self.reserves,
        )

    def compact_swaps(self, initial: Assignment) -> Assignment:
        """Rebuild this unreserved assignment without replaying exploratory detours."""
        rebuilt = initial
        moved = [key for key in initial.grants if initial.grants[key] != self.grants[key]]
        for i, first in enumerate(moved):
            wanted = self.grants[first]
            if rebuilt.grants[first] == wanted:
                continue
            # A same-pool permutation always has a matching donor among the
            # unsolved slots. Never dislodge a slot already holding its goal.
            second = next(key for key in moved[i + 1:]
                          if key.startswith("STATUE:") == first.startswith("STATUE:")
                          and rebuilt.grants[key] == wanted
                          and rebuilt.grants[key] != self.grants[key])
            rebuilt = rebuilt.swap(first, second)
        return rebuilt if len(rebuilt.swaps) < len(self.swaps) else self

    def reserve(self, key: str, ability: str) -> Assignment:
        # A reservation changes the initial roster choice, before the recorded
        # swaps. Trace the slot back through any moves already in the plan.
        return Assignment({**self.grants, key: ability}, self.origins, self.swaps,
                          {**self.reserves, self.origins[key]: ability})


def constrain_shuffled_abilities(
        raw: dict[str, Any], *, include_statues: bool, require_all: bool, room16: bool, area_keys: bool,
        repair_chocolate: bool = False,
) -> dict[str, Any]:
    """Select a deterministic repair; never draw another seed."""
    settings = dict(include_statues=include_statues, require_all=require_all, room16=room16, area_keys=area_keys,
                    repair_chocolate=repair_chocolate)
    tried_base_routes = False

    def retry_base_routes() -> dict[str, Any] | None:
        nonlocal tried_base_routes
        if (tried_base_routes or not require_all
                or not any(row.get("repair_fallback_excludes") for row in room_traversal_targets("metal"))):
            return None
        tried_base_routes = True
        # New OR routes can change bounded search order. This narrower
        # catalog can propose a plan, but only the full catalog can accept it.
        try:
            result = _constrain_shuffled_abilities(raw, **settings, fallback=True)
        except ValueError as backup:
            if not hasattr(backup, "_kirby_source_planning"):
                raise
            return None
        initial = SourcePolicy(raw, include_statues)
        policy = SourcePolicy(result, include_statues)
        if not all(rule.accepts(policy) for rule in _constraints(initial, require_all, room16, area_keys)):
            return None
        logging.getLogger("Kirby & The Amazing Mirror").info(
            "KirbyAM Standard Shuffle reused the base route search and validated all current routes",
        )
        return result

    try:
        return _constrain_shuffled_abilities(raw, **settings, retry_base_routes=retry_base_routes)
    except ValueError as error:
        reason, evidence = getattr(error, "_kirby_source_planning", (None, {}))
        if reason == "source_search_exhausted" and evidence.get("post_selection_target") != _CHOCOLATE_TARGET:
            if (result := retry_base_routes()) is not None:
                return result
        raise


def _constrain_shuffled_abilities(
        raw: dict[str, Any], *, include_statues: bool, require_all: bool, room16: bool, area_keys: bool,
        fallback: bool = False, repair_chocolate: bool = False,
        retry_base_routes: Callable[[], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Prefer the drawn rosters. After a proven enemy capacity cut, try at most
    one enemy/world-statue exchange. A narrow fallback also trials missing
    statue grants after a near same-pool miss. When only statues can grant abilities
    (enemy weight 100), allow the existing missing-ability reservation instead.
    """
    if raw.get("mode") != 1 or _REPAIR_FIELDS & raw.keys():
        raise ValueError("Logic-aware shuffle requires an unmodified Shuffled policy")
    initial = SourcePolicy(raw, include_statues)
    constraints = _constraints(initial, require_all, room16, area_keys, fallback=fallback)
    assignments = shuffled_source_grants(raw, include_statues)
    original_statue_abilities = {grant for key, grant in assignments.items() if key.startswith("STATUE:")}
    reserve_pool = (set(raw["allowed_abilities"]) - {"Mini"} - original_statue_abilities
                    if include_statues and raw.get("ability_randomization_no_ability_weight") == 100 else set())
    degree = Counter(key for rule in constraints for key in rule.source_keys)
    order = {key: hashlib.sha256(f'{raw["seed"]}:logic-aware:{key}'.encode()).digest() for key in assignments}
    priority = sorted(assignments, key=lambda key: (degree[key], order[key], key))
    keys_by_rule = [tuple(sorted(rule.source_keys & assignments.keys())) for rule in constraints]
    signature_cache: list[dict[tuple[str, ...], bool]] = [{} for _ in constraints]
    seen: set[tuple[tuple[str, ...], tuple[tuple[str, str], ...]]] = set()
    remaining = _MAX_CANDIDATES

    def passes(index: int, grants: dict[str, str], policy: SourcePolicy) -> bool:
        values = tuple(grants[key] for key in keys_by_rule[index])
        cache = signature_cache[index]
        if values not in cache:
            cache[values] = constraints[index].accepts(policy)
        return cache[values]

    failures = tuple(i for i in range(len(constraints)) if not passes(i, assignments, initial))
    closest_pending = failures
    closest: Assignment | None = None

    def neighbors(assignment: Assignment, index: int, reserve: bool):
        rule = constraints[index]
        for first in sorted(keys_by_rule[index], key=lambda key: (order[key], key)):
            if len(assignment.swaps) < MAX_SHUFFLE_SOURCE_SWAPS:
                donors: Counter[str] = Counter()
                for second in priority:
                    ability = assignment.grants[second]
                    if (first == second or assignment.grants[first] == ability
                            or first.startswith("STATUE:") != second.startswith("STATUE:")
                            or (rule.wanted and ability not in rule.wanted)
                            or donors[ability] >= _MAX_DONORS_PER_GRANT):
                        continue
                    donors[ability] += 1
                    yield assignment.swap(first, second)
            if (reserve and first.startswith("STATUE:") and assignment.origins[first] not in assignment.reserves
                    and len(assignment.reserves) < MAX_SHUFFLE_STATUE_RESERVATIONS):
                for ability in sorted((reserve_pool & rule.wanted) - set(assignment.reserves.values()),
                                      key=lambda name: (hashlib.sha256(f'{raw["seed"]}:reserve:{name}'.encode()).digest(),
                                                        name)):
                    yield assignment.reserve(first, ability)

    def search(assignment: Assignment, unresolved: tuple[int, ...], base: dict[str, Any], *,
               reserve: bool) -> Assignment | None:
        nonlocal closest_pending, remaining, closest
        if not unresolved:
            return assignment
        if remaining <= 0:
            return None
        identity = (tuple(assignment.grants[key] for key in priority), tuple(sorted(assignment.reserves.items())))
        if identity in seen:
            return None
        seen.add(identity)
        # First select a finite Room16 constraint, then favor fewer movable sources.
        # If a single move can't solve that target, another unmet bound may
        # expose the needed route without changing the source multiset.
        options: list[tuple[Assignment, tuple[int, ...]]] = []
        for index in sorted(unresolved, key=lambda i: (
                constraints[i].name != "switch_533_room16", len(keys_by_rule[i]), i)):
            for candidate in neighbors(assignment, index, reserve):
                if remaining <= 0:
                    break
                remaining -= 1
                p = SourcePolicy(candidate.policy(base), include_statues)
                if not passes(index, candidate.grants, p):
                    continue
                pending = tuple(i for i in range(len(constraints)) if not passes(i, candidate.grants, p))
                # Keep the first closest fully checked assignment for both
                # the bounded rescue pass and exhaustion diagnostics.
                if len(pending) < len(closest_pending):
                    closest_pending = pending
                    closest = candidate
                if not pending:
                    return candidate
                options.append((candidate, pending))
            if options or remaining <= 0:
                break
        for candidate, pending in sorted(options, key=lambda option: (
                len(option[0].reserves), len(option[1])))[:_BRANCH_WIDTH]:
            selected = search(candidate, pending, base, reserve=reserve)
            if selected is not None:
                return selected
        return None

    def repair_closest(assignment: Assignment, pending: tuple[int, ...]) -> tuple[Assignment | None, int]:
        """Try alternate inexpensive repairs near the best fully checked assignment.

        A useful swap may transfer an unmet target to another rule. Keep such
        alternatives in best-first order instead of committing to the first
        branch. All moves stay within the original enemy/statue pools.
        """
        nonlocal closest_pending
        from .traversal_rules import target_applies

        chocolate_index = next((i for i, rule in enumerate(constraints) if rule.name == _CHOCOLATE_TARGET),
                               None) if repair_chocolate else None
        chocolate = (next(row for row in room_traversal_targets("block") if row["id"] == _CHOCOLATE_TARGET)
                     if chocolate_index is not None else None)

        # The closest path can already have used all serializable swaps, even
        # though most were undone by later moves. Recover that headroom before
        # expanding the rescue queue; leave ordinary successful plans alone.
        if len(assignment.swaps) == MAX_SHUFFLE_SOURCE_SWAPS:
            assignment = assignment.compact_swaps(start)
        serial = count()
        queue = [(len(pending), len(assignment.swaps), next(serial), assignment, pending)]
        depths = {tuple(assignment.grants[key] for key in priority): len(assignment.swaps)}
        checked = 0
        while queue:
            _, depth, _, state, unresolved = heapq.heappop(queue)
            if depth != depths[tuple(state.grants[key] for key in priority)]:
                continue
            for index in sorted(unresolved, key=lambda i: (
                    constraints[i].name != "switch_533_room16", len(keys_by_rule[i]), i)):
                for candidate in neighbors(state, index, False):
                    key = tuple(candidate.grants[key] for key in priority)
                    swaps = len(candidate.swaps)
                    if key in depths and depths[key] <= swaps:
                        continue
                    if checked >= _MAX_CLOSE_REPAIR_CANDIDATES:
                        return None, checked
                    depths[key] = swaps
                    checked += 1
                    policy = SourcePolicy(candidate.policy(raw), include_statues)
                    next_pending = tuple(i for i in range(len(constraints)) if not passes(i, candidate.grants, policy))
                    # The primary budget may already be spent. Activate the
                    # requested Chocolate route within this pass or fall back.
                    if (not next_pending and chocolate_index is not None and chocolate is not None
                            and not target_applies(chocolate, policy)):
                        next_pending = (chocolate_index,)
                    if len(next_pending) < len(closest_pending):
                        closest_pending = next_pending
                    if not next_pending:
                        return candidate, checked
                    if len(next_pending) <= len(pending):
                        heapq.heappush(queue, (len(next_pending), swaps, next(serial), candidate, next_pending))
        return None, checked

    start = Assignment(assignments, {key: key for key in assignments})
    base = raw
    selected = search(start, failures, base, reserve=False)
    primary_evaluated = _MAX_CANDIDATES - remaining
    close_evaluated = None
    pass_limit = _MAX_CANDIDATES
    if (selected is None and require_all and not fallback and not reserve_pool and closest is not None
            and len(closest_pending) <= _MAX_CLOSE_REPAIR_GAPS):
        selected, close_evaluated = repair_closest(closest, closest_pending)
        if selected is not None:
            logging.getLogger("Kirby & The Amazing Mirror").info(
                "KirbyAM Standard Shuffle recovered the closest assignment with %d extra candidate evaluations",
                close_evaluated,
            )
    reserve_evaluated = None
    shortage = None
    exchange_audit: dict[str, Any] = {}
    viable_exchanges: list[tuple[str, str]] = []

    def try_exchange(exchange: tuple[str, str], limit: int) -> tuple[Assignment | None, dict[str, Any]]:
        nonlocal base, remaining, pass_limit
        base = {**raw, SHUFFLE_POOL_EXCHANGE: exchange}
        exchanged = shuffled_source_grants(base, include_statues)
        policy = SourcePolicy(base, include_statues)
        pending = tuple(i for i in range(len(constraints)) if not passes(i, exchanged, policy))
        remaining = pass_limit = limit
        seen.clear()
        result = search(Assignment(exchanged, start.origins), pending, base, reserve=False)
        return result, {"exchange": list(exchange), "candidate_evaluations": limit - remaining,
                        "candidate_limit_reached": remaining <= 0}

    if selected is None and reserve_pool:
        # Keep existing copies if they can satisfy the constraints. A separate,
        # bounded phase admits missing roster abilities only in the agreed mode.
        remaining = _MAX_CANDIDATES
        seen.clear()
        selected = search(start, failures, base, reserve=True)
        reserve_evaluated = _MAX_CANDIDATES - remaining
    if selected is None:
        if fallback:
            if include_statues and require_all and 0 <= raw.get("ability_randomization_no_ability_weight", 100) < 100:
                shortage = _assignment_roster_shortage(constraints, initial, assignments)
        else:
            shortage = proven_roster_shortage(
                raw, include_statues=include_statues, require_all=require_all, room16=room16, area_keys=area_keys)
        if shortage:
            eligible = _pool_exchange_candidates(shortage, assignments, degree, bounded=False)
            preferred = _pool_exchange_candidates(shortage, assignments, degree)
            proofs: dict[tuple[str, str], dict[str, Any] | None] = {}

            def cut_after(exchange: tuple[str, str]) -> dict[str, Any] | None:
                # The optimistic proof lends the entire corresponding pool at
                # each movable key. Which key donated a grant cannot change
                # the proof; it matters only to the concrete assignment search.
                pair = (assignments[exchange[0]], assignments[exchange[1]])
                if pair not in proofs:
                    plan = {**raw, SHUFFLE_POOL_EXCHANGE: exchange}
                    moved = shuffled_source_grants(plan, include_statues)
                    proofs[pair] = _assignment_roster_shortage(
                        constraints, SourcePolicy(plan, include_statues), moved,
                    )
                return proofs[pair]

            viable_exchanges = [exchange for exchange in eligible if cut_after(exchange) is None]
            viable = set(viable_exchanges)
            preferred_set = set(preferred)
            # Preserve existing candidate order, then consider different donor
            # grants whose revised counts have not already been proved short.
            kept = [exchange for exchange in preferred if exchange in viable]
            additional = islice((x for x in viable_exchanges if x not in preferred_set),
                                _MAX_ADDITIONAL_FEASIBLE_EXCHANGES)
            attempts = []
            for exchange in (*kept, *additional):
                selected, audit = try_exchange(exchange, _MAX_CANDIDATES)
                if selected is not None:
                    break
                attempts.append(audit)
            if selected is None:
                exchange_audit = {
                    "eligible": len(eligible),
                    "proven_short": len(eligible) - len(viable_exchanges),
                    "unsearched_viable": len(viable_exchanges) - len(attempts),
                    "attempts": attempts,
                    "post_exchange_cuts": [
                        {"enemy_grant_moved": pair[0], "statue_grant_moved": pair[1], "shortage": cut}
                        for pair, cut in proofs.items() if cut is not None
                    ],
                }
    # This is not a roster-shortage verdict. It is a small, separately
    # budgeted attempt to open an alternative for a still-blocked target.
    if (selected is None and shortage is None and not fallback and close_evaluated is not None
            and len(closest_pending) == 1
            and include_statues and 0 <= raw.get("ability_randomization_no_ability_weight", 100) < 100):
        candidates = _missing_statue_exchanges(constraints, initial, assignments, degree, closest_pending[0])
        if candidates and retry_base_routes is not None and (original_plan := retry_base_routes()) is not None:
            return original_plan
        attempts = []
        for exchange in candidates[:_MAX_STATUE_FALLBACK_EXCHANGES]:
            selected, audit = try_exchange(exchange, _MAX_STATUE_FALLBACK_CANDIDATES)
            if selected is not None:
                break
            attempts.append(audit)
        if candidates and selected is None:
            exchange_audit = {
                "attempts": attempts,
                "unsearched_candidates": len(candidates) - len(attempts),
                "kind": "missing_statue_grant",
            }
    if selected is None:
        # A cut on the original roster does not prove that a changed roster
        # failed for the same reason. Never certify an unproven trade failure.
        if shortage and not viable_exchanges:
            if not fallback:
                logging.getLogger("Kirby & The Amazing Mirror").info(ROSTER_EVIDENCE + json.dumps({
                    "source_policy": raw, "shortage": shortage,
                }, sort_keys=True))
            raise source_planning_failure(
                KirbyAmShuffleRosterError(ROSTER_REJECTION), "reviewed_roster_shortage",
                roster_shortage=shortage, exchange_audit=exchange_audit,
            )
        targets = [constraints[i].name for i in failures]
        blocked = ", ".join(targets)
        raise source_planning_failure(ValueError(
            f"KirbyAM couldn't satisfy reviewed Standard Shuffle sources within the bounded assignment search "
            f"({blocked}). Try another seed, lower No Ability Weight, or choose different settings. "
            "This does not prove unreviewed routes impossible."
        ), "source_search_exhausted", initial_unsatisfied_targets=targets,
            closest_candidate_unsatisfied_targets=[constraints[i].name for i in closest_pending],
            candidate_limit_per_pass=_MAX_CANDIDATES, candidate_evaluations=primary_evaluated,
            reservation_candidate_evaluations=reserve_evaluated,
            close_repair_candidate_evaluations=close_evaluated,
            close_repair_candidate_limit=_MAX_CLOSE_REPAIR_CANDIDATES,
            initial_roster_shortage=shortage, exchange_audit=exchange_audit,
            candidate_limit_reached=(max(primary_evaluated, reserve_evaluated or 0) == _MAX_CANDIDATES
                                     or close_evaluated == _MAX_CLOSE_REPAIR_CANDIDATES
                                     or any(row["candidate_limit_reached"] for row in exchange_audit.get("attempts", ()))))
    if repair_chocolate:
        index = next((i for i, rule in enumerate(constraints) if rule.name == _CHOCOLATE_TARGET), None)
        if index is not None:
            from .traversal_rules import target_applies, target_graphs

            row = next(row for row in room_traversal_targets("block") if row["id"] == _CHOCOLATE_TARGET)
            current = SourcePolicy(selected.policy(base), include_statues)
            if not target_applies(row, current):
                # Preserve the first historical result whenever it already
                # installs a witness. Otherwise continue the SAME bounded
                # assignment pass with its remaining evaluations, not a reroll.
                previous = constraints[index]
                reviewed = replace(previous, accepts=lambda policy:
                                   target_applies(row, policy) and previous.accepts(policy),
                                   unconditional_graphs=target_graphs(row, area_keys, advanced=False))
                constraints = (*constraints[:index], reviewed, *constraints[index + 1:])
                signature_cache[index].clear()
                seen.clear()
                closest_pending = (index,)
                from_selected = remaining
                selected = search(selected, (index,), base, reserve=bool(reserve_pool))
                if selected is None and remaining:
                    same_roster = shuffled_source_grants(base, include_statues)
                    root = Assignment(same_roster, start.origins)
                    root_policy = SourcePolicy(base, include_statues)
                    pending = tuple(i for i in range(len(constraints)) if not passes(i, same_roster, root_policy))
                    selected = search(root, pending, base, reserve=bool(reserve_pool))
                if selected is None:
                    cut = (_assignment_roster_shortage((reviewed,), initial, assignments)
                           if base is raw and not reserve_pool else None)
                    if cut and not _pool_exchange_candidates(cut, assignments, degree, bounded=False):
                        logger = logging.getLogger("Kirby & The Amazing Mirror")
                        logger.info(ROSTER_EVIDENCE + json.dumps({"source_policy": raw, "shortage": cut},
                                                                sort_keys=True))
                        raise source_planning_failure(KirbyAmShuffleRosterError(ROSTER_REJECTION),
                                                      "reviewed_roster_shortage", roster_shortage=cut)
                    raise source_planning_failure(ValueError(
                        "KirbyAM could not preserve a reviewed Cabbage Chocolate route within the "
                        "remaining Standard Shuffle assignment search. This does not prove every route impossible."
                    ), "source_search_exhausted", post_selection_target=_CHOCOLATE_TARGET,
                        initial_unsatisfied_targets=[_CHOCOLATE_TARGET],
                        closest_candidate_unsatisfied_targets=[constraints[i].name for i in closest_pending],
                        candidate_limit_per_pass=pass_limit,
                        candidate_evaluations=pass_limit - remaining,
                        post_selection_candidate_evaluations=from_selected - remaining,
                        candidate_limit_reached=remaining <= 0)

    final = selected.policy(base)
    repaired = SourcePolicy(final, include_statues)
    if not all(rule.accepts(repaired) for rule in constraints):
        raise ValueError("Logic-aware shuffle returned an unverified source assignment")
    if SHUFFLE_POOL_EXCHANGE in final:
        enemy, statue = final[SHUFFLE_POOL_EXCHANGE]
        logging.getLogger("Kirby & The Amazing Mirror").info(
            "KirbyAM Standard Shuffle exchanged %s (%s) with %s (%s) before same-pool repair",
            enemy, assignments[enemy], statue, assignments[statue],
        )
    return final


def static_source_assignment(policy: dict[str, Any]) -> bool:
    """Static assignments can be validated, including weight100 statue carriers."""
    mode = int(policy.get("mode", 0))
    return mode in (0, 1)


class KirbyAmRoom16SourceError(ValueError):
    """Generation cannot certify equipment for the enabled Room16 visit."""


ROOM16_LIVE_REJECTION = (
    "KirbyAM RoomSanity requires Mustard Mountain Room 4-16, but Completely Random "
    "cannot guarantee equipment from the finite local source for any reviewed route. "
    "Use Shuffled or Off, or disable RoomSanity."
)
ROOM16_WEIGHT_REJECTION = (
    "KirbyAM RoomSanity requires Mustard Mountain Room 4-16, but Shuffled with "
    "100% no-ability weight provides no equipment from the finite local source. "
    "Lower the no-ability weight, use Off, or disable RoomSanity."
)

ROOM16_COMPLETION_LIVE_REJECTION = (
    "KirbyAM 100% Game Completion requires visiting Mustard Mountain Room 4-16, even with RoomSanity off, "
    "but Completely Random cannot guarantee equipment from the finite local source for any reviewed route. "
    "Use Shuffled or Off, or select a different goal and keep RoomSanity off."
)
ROOM16_COMPLETION_WEIGHT_REJECTION = (
    "KirbyAM 100% Game Completion requires visiting Mustard Mountain Room 4-16, even with RoomSanity off, "
    "but Shuffled with 100% no-ability weight provides no equipment from the finite local source. "
    "Lower the no-ability weight, use Off, or select a different goal and keep RoomSanity off."
)


def select_source_assignment(
    initial: dict[str, Any], factory: Callable[[], dict[str, Any]], include_statues: bool,
    max_attempts: int = 8192, *, require_all_witnesses: bool = True, advanced: bool = False,
    require_room16: bool = False, room16_for_completion: bool = False,
    allow_room16_shuffle_repair: bool = False, logic_aware_shuffle: bool = False, area_keys: bool = False,
) -> dict[str, Any]:
    """Select a valid deterministic assignment without rerolling generation.

    The bounded default allows rare joint Wheelie/peg-source assignments with fixed
    statues. If an ordinary Room16 shuffle is exhausted, try swapping two existing
    enemy grants while preserving grant counts and rechecking every witness.
    Rejection does not prove that no remote-carried solution exists. Live random statues use explicit retry semantics.
    RoomSanity and 100% Game Completion independently require the Room16
    witness, even under minimal accessibility. All witnesses share one policy.
    """
    if not isinstance(require_all_witnesses, bool):
        raise TypeError("require_all_witnesses must be a boolean")
    if max_attempts < 1:
        raise ValueError("assignment search budget must be positive")
    require_room16 = require_room16 or room16_for_completion
    validate_static = require_all_witnesses and static_source_assignment(initial)
    if not validate_static and not require_room16:
        return initial
    from .wheel_traversal import static_wheel_witness
    from .traversal_rules import static_extra_witness, static_room16_witness

    if require_room16 and not static_source_assignment(initial):
        if not static_room16_witness(SourcePolicy(initial, include_statues), advanced=advanced):
            raise source_planning_failure(KirbyAmRoom16SourceError(
                ROOM16_COMPLETION_LIVE_REJECTION if room16_for_completion else ROOM16_LIVE_REJECTION
            ), "room16_live_random_unsupported", full_completion=room16_for_completion)
        return initial

    if (require_room16 and initial.get("mode") == 1
            and initial.get("ability_randomization_no_ability_weight") == 100
            and not static_room16_witness(SourcePolicy(initial, include_statues), advanced=advanced)):
        raise source_planning_failure(KirbyAmRoom16SourceError(
            ROOM16_COMPLETION_WEIGHT_REJECTION if room16_for_completion else ROOM16_WEIGHT_REJECTION
        ), "room16_shuffled_no_ability", full_completion=room16_for_completion)

    if initial.get("mode") == 1 and logic_aware_shuffle and not advanced:
        return constrain_shuffled_abilities(
            initial, include_statues=include_statues, require_all=validate_static,
            room16=require_room16, area_keys=area_keys, repair_chocolate=True,
        )

    repair_candidates: list[dict[str, Any]] | None = (
        [] if allow_room16_shuffle_repair and require_room16 and initial.get("mode") == 1 else None
    )
    candidate = initial
    wheel_valid_candidate = None
    peg_valid_candidate = None
    extra_valid = False
    for attempt in range(max_attempts):
        policy = SourcePolicy(candidate, include_statues)
        # This independent prerequisite rejects most Room16-ineligible policies
        # before the costly catalog evaluation. It consumes no RNG and preserves
        # the first jointly valid assignment from the original candidate stream.
        room16_valid = not require_room16 or static_room16_witness(policy, advanced=advanced)
        if not room16_valid and repair_candidates is not None:
            repair_candidates.append(candidate)
        wheel_valid = room16_valid and (not validate_static or static_wheel_witness(policy))
        if wheel_valid and wheel_valid_candidate is None:
            wheel_valid_candidate = candidate
        if wheel_valid and (not validate_static or all(
            assignment_has_peg_witness(row, policy, advanced=advanced, area_keys=area_keys) for row in PEG_ROUTES
        )):
            peg_valid_candidate = candidate
            if not validate_static or static_extra_witness(policy, advanced=advanced):
                extra_valid = True
                return candidate
        if policy.mode != 1:
            break
        if attempt + 1 < max_attempts:
            candidate = factory()
    if repair_candidates:
        from .enemy_ability_runtime_patch import ROOM16_FOLEY_SWAP, room16_foley_swap_candidates

        room16 = next(row for row in room_traversal_targets("switch") if row["id"] == "switch_533_room16")
        reviewed = frozenset(room16["requires_guaranteed_source"]["abilities"])

        def other_witnesses(policy: SourcePolicy) -> bool:
            return not validate_static or (
                static_wheel_witness(policy)
                and all(assignment_has_peg_witness(row, policy, advanced=advanced, area_keys=area_keys) for row in PEG_ROUTES)
                and static_extra_witness(policy, advanced=advanced)
            )

        # Revisit only already-sampled candidates; no additional RNG draws. Prefer
        # a policy with all the other witnesses intact before changing Foley.
        for raw in repair_candidates:
            if not other_witnesses(SourcePolicy(raw, include_statues)):
                continue
            for donor in room16_foley_swap_candidates(raw, reviewed):
                corrected = {**raw, ROOM16_FOLEY_SWAP: donor}
                policy = SourcePolicy(corrected, include_statues)
                if static_room16_witness(policy, advanced=advanced) and other_witnesses(policy):
                    return corrected

    raise _assignment_search_failure(initial, attempt + 1, wheel_valid_candidate is not None,
                                     peg_valid_candidate is not None, extra_valid, room16_for_completion,
                                     room16_required=require_room16)


def _assignment_search_failure(initial: dict[str, Any], attempts: int, wheel_valid: bool,
                               peg_valid: bool, extra_valid: bool, room16_for_completion: bool = False,
                               *, room16_required: bool = False) -> ValueError:
    context = f"after {attempts} attempts (mode={initial.get('mode')}, initial seed={initial.get('seed')}). "
    if extra_valid or room16_required:
        # With the cheap Room16 filter first, skipped policies need not have
        # their other graphs evaluated. Report joint exhaustion, not impossibility.
        feature = "100% Game Completion" if room16_for_completion else "RoomSanity"
        return source_planning_failure(KirbyAmRoom16SourceError(
            f"KirbyAM {feature} requires Mustard Mountain Room 4-16, but no reviewed source "
            f"witness met all assignment constraints {context}Try another seed or use Ability Randomization Off."
        ), "source_search_exhausted", required_target="switch_533_room16", assignment_candidates=attempts)
    feature = "Wheel" if not wheel_valid else "fuse/rope/block" if peg_valid else "peg"
    return source_planning_failure(ValueError(
        f"Reviewed {feature}-source search budget exhausted {context}"
        "This does not prove the configuration or unreviewed alternatives impossible; try another seed."
    ), "source_search_exhausted", source_family=feature, assignment_candidates=attempts)
