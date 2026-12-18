"""Select deterministic ability-source assignments and repair Standard Shuffle grants.

A candidate is tested against the same directed acquisition witnesses as the
world. This preflight does not assume their entry regions are reachable in a
particular seed: Archipelago fill and Kirby's final accessibility audit do that.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
import hashlib
import heapq
from itertools import combinations, count, islice, product
import json
import logging
from typing import Any

from .enemy_ability_runtime_patch import (
    COPY_ABILITY_ROOM,
    MAX_SHUFFLE_SOURCE_SWAPS, MAX_SHUFFLE_STATUE_RESERVATIONS, SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS,
    SHUFFLE_STATUE_RESERVATIONS, shuffled_source_grants,
)
from .generation_logging import source_planning_failure
from .peg_traversal import PEG_ROUTES, assignment_has_peg_witness, short_peg_graphs
from .traversal import (
    ADVANCED_ONLY_ABILITIES, CAPABILITY_ABILITIES, Route, SourcePolicy, TraversalGraph, attack_provider,
)
from .traversal_data import graph_items, is_advanced_witness, room_traversal_target, room_traversal_targets
from .traversal_rules import graph_succeeds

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
    """One source-planning requirement compiled from a room traversal target."""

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
        return any(graph_succeeds(graph, policy, graph_items(graph), False, retries=False,
                                  advanced=False, enforce_carry_limit=standard_carry_limit)
                   for graph in graphs)

    return Constraint(name, frozenset(keys), frozenset(wanted), accepts, graphs if applies is None else ())


def _make_target_applies(target: dict[str, Any]) -> Callable[[SourcePolicy], bool]:
    from .traversal_rules import target_applies

    def applies(policy: SourcePolicy) -> bool:
        return target_applies(target, policy)

    return applies


def _constraints(initial: SourcePolicy, require_all: bool, room16: bool, area_keys: bool,
                 *, fallback: bool = False) -> tuple[Constraint, ...]:
    from .conditional_routes import mode_scoped_graphs
    from .traversal_rules import (extra_traversal_targets, target_applies, target_graphs,
                                  target_uses_standard_carry_limit)
    from .traversal_data import room_traversal_graph

    results: list[Constraint] = []
    if room16:
        row = room_traversal_target("switch_533_room16")
        mode_graphs = mode_scoped_graphs(row, initial, area_keys=area_keys)
        graphs = target_graphs(row, area_keys, advanced=False) + mode_graphs

        def room16_applies(policy: SourcePolicy, target: dict[str, Any] = row) -> bool:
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
                graphs = tuple(
                    graph for name in row["graphs"]
                    if name not in excluded and name not in row.get("advanced_graphs", ())
                    and not is_advanced_witness(row, name, (graph := room_traversal_graph(row["id"], name, area_keys)))
                )
            else:
                graphs = target_graphs(row, area_keys, advanced=False)
            graphs += short_peg_graphs(row["id"], area_keys)
            applies = _make_target_applies(row)
            # Once a bounded, source-backed target works, never deliberately
            # disable its scope and let legacy permissive fallback count as a fix.
            conditional = condition is not None or "requires_any_guaranteed_source" in row
            results.append(_graph_constraint(
                row["id"], graphs, applies if conditional else None, keys,
                must_apply=conditional and applies(initial),
                standard_carry_limit=target_uses_standard_carry_limit(row, advanced=False, policy=initial),
            ))
    return tuple(results)


def _optimistic_graph_reaches(graph: TraversalGraph, equipment: set[str]) -> bool:
    """Borrow every supported ability everywhere; ignore lifetime and carry limits.

    Because this strictly overestimates concrete reachability on fixed multisets,
    failing under ``_graph_roster_cut`` / ``_shared_roster_cut`` is a sound
    impossibility certificate with zero false positives.
    """
    usable = equipment - ADVANCED_ONLY_ABILITIES

    def can_equip(route: Route) -> bool:
        return route.required_equipment is None or bool(usable & route.required_equipment)

    def can_act(route: Route) -> bool:
        if not route.capability:
            return True
        attacks = {attack_provider(name, route.water_state) for name in usable}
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
                    available, omitted = _graph_roster_options(
                        graph, policy, movable, pools, without=(statue, group),
                    )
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


def proven_roster_shortage(
    raw: dict[str, Any], *, include_statues: bool, require_all: bool, room16: bool, area_keys: bool,
) -> dict[str, Any] | None:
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
    """Repair search candidate tracking current grants, origins, swaps, and statue reservations."""

    # ``origins`` tracks which initial slot key now occupies each current key so
    # ``SHUFFLE_STATUE_RESERVATIONS`` can be emitted pre-swap as resolved by the runtime patcher.
    grants: dict[str, str]
    origins: dict[str, str]
    swaps: tuple[tuple[str, str], ...] = ()
    reserves: dict[str, str] = field(default_factory=dict)

    def policy(self, base: dict[str, Any]) -> dict[str, Any]:
        """Serialize non-empty swaps and statue reservations onto *base* policy."""
        return {**base, **({SHUFFLE_SOURCE_SWAPS: self.swaps} if self.swaps else {}),
                **({SHUFFLE_STATUE_RESERVATIONS: self.reserves} if self.reserves else {})}

    def swap(self, first: str, second: str) -> Assignment:
        """Return a new assignment with *first* and *second* grants and origins exchanged."""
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
        """Return a new assignment reserving *ability* at *key*'s original statue slot."""
        # A reservation changes the initial roster choice, before the recorded
        # swaps. Trace the slot back through any moves already in the plan.
        return Assignment({**self.grants, key: ability}, self.origins, self.swaps,
                          {**self.reserves, self.origins[key]: ability})


@dataclass(frozen=True)
class _ChocolateRoute:
    """Shared catalog lookup for Cabbage Chocolate's activation check and constraint."""

    index: int
    target: dict[str, Any]
    constraint: Constraint

    def is_active(self, policy: SourcePolicy) -> bool:
        """Whether the room catalog's source-backed Chocolate route applies (distinct from traversal)."""
        from .traversal_rules import target_applies

        return target_applies(self.target, policy)

    def reviewed_constraint(self, area_keys: bool) -> Constraint:
        """Compose catalog activation with the existing traversal constraint."""
        from .traversal_rules import target_graphs

        previous = self.constraint

        def accepts(policy: SourcePolicy) -> bool:
            return self.is_active(policy) and previous.accepts(policy)

        return replace(
            previous,
            accepts=accepts,
            unconditional_graphs=target_graphs(self.target, area_keys, advanced=False),
        )


def _resolve_chocolate_route(constraints: tuple[Constraint, ...], *, enabled: bool) -> _ChocolateRoute | None:
    if not enabled:
        return None
    for index, rule in enumerate(constraints):
        if rule.name == _CHOCOLATE_TARGET:
            return _ChocolateRoute(index, room_traversal_target(_CHOCOLATE_TARGET), rule)
    return None


class _ShuffleSearch:
    """Bounded deterministic assignment search for Standard Shuffle."""

    def __init__(
        self,
        raw: dict[str, Any],
        *,
        include_statues: bool,
        require_all: bool,
        room16: bool,
        area_keys: bool,
        fallback: bool,
        repair_chocolate: bool,
        retry_base_routes: Callable[[], dict[str, Any] | None] | None,
    ) -> None:
        self.raw = raw
        self.include_statues = include_statues
        self.require_all = require_all
        self.room16 = room16
        self.area_keys = area_keys
        self.fallback = fallback
        self.retry_base_routes = retry_base_routes

        self.initial = SourcePolicy(raw, include_statues)
        self.constraints = _constraints(self.initial, require_all, room16, area_keys, fallback=fallback)
        self.chocolate_route = _resolve_chocolate_route(self.constraints, enabled=repair_chocolate)
        self.assignments = shuffled_source_grants(raw, include_statues)
        original_statue_abilities = {
            grant for key, grant in self.assignments.items() if key.startswith("STATUE:")
        }
        self.reserve_pool = (
            set(raw["allowed_abilities"]) - {"Mini"} - original_statue_abilities
            if include_statues and raw.get("ability_randomization_no_ability_weight") == 100 else set()
        )
        self.degree = Counter(key for rule in self.constraints for key in rule.source_keys)
        order = {
            key: hashlib.sha256(f'{raw["seed"]}:logic-aware:{key}'.encode()).digest()
            for key in self.assignments
        }
        self.order = order
        self.priority = sorted(self.assignments, key=lambda key: (self.degree[key], order[key], key))
        self.keys_by_rule = [tuple(sorted(rule.source_keys & self.assignments.keys())) for rule in self.constraints]
        self.signature_cache: list[dict[tuple[str, ...], bool]] = [{} for _ in self.constraints]
        self.seen: set[tuple[tuple[str, ...], tuple[tuple[str, str], ...]]] = set()
        self.remaining = _MAX_CANDIDATES
        self.pass_limit = _MAX_CANDIDATES
        self.start = Assignment(self.assignments, {key: key for key in self.assignments})
        self.base = raw
        self.failures = tuple(
            i for i in range(len(self.constraints)) if not self.passes(i, self.assignments, self.initial)
        )
        self.closest_pending = self.failures
        self.closest: Assignment | None = None
        self.primary_evaluated = 0
        self.close_evaluated: int | None = None
        self.reserve_evaluated: int | None = None
        self.shortage: dict[str, Any] | None = None
        self.exchange_audit: dict[str, Any] = {}
        self.viable_exchanges: list[tuple[str, str]] = []

    def passes(self, index: int, grants: dict[str, str], policy: SourcePolicy) -> bool:
        values = tuple(grants[key] for key in self.keys_by_rule[index])
        cache = self.signature_cache[index]
        if values not in cache:
            cache[values] = self.constraints[index].accepts(policy)
        return cache[values]

    def neighbors(self, assignment: Assignment, index: int, reserve: bool) -> Iterator[Assignment]:
        rule = self.constraints[index]
        for first in sorted(self.keys_by_rule[index], key=lambda key: (self.order[key], key)):
            if len(assignment.swaps) < MAX_SHUFFLE_SOURCE_SWAPS:
                donors: Counter[str] = Counter()
                for second in self.priority:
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
                for ability in sorted(
                    (self.reserve_pool & rule.wanted) - set(assignment.reserves.values()),
                    key=lambda name: (
                        hashlib.sha256(f'{self.raw["seed"]}:reserve:{name}'.encode()).digest(),
                        name,
                    ),
                ):
                    yield assignment.reserve(first, ability)

    def search(
        self, assignment: Assignment, unresolved: tuple[int, ...], *, reserve: bool,
    ) -> Assignment | None:
        if not unresolved:
            return assignment
        if self.remaining <= 0:
            return None
        identity = (
            tuple(assignment.grants[key] for key in self.priority),
            tuple(sorted(assignment.reserves.items())),
        )
        if identity in self.seen:
            return None
        self.seen.add(identity)
        # First select a finite Room16 constraint, then favor fewer movable sources.
        # If a single move can't solve that target, another unmet bound may
        # expose the needed route without changing the source multiset.
        options: list[tuple[Assignment, tuple[int, ...]]] = []
        for index in sorted(unresolved, key=lambda i: (
                self.constraints[i].name != "switch_533_room16", len(self.keys_by_rule[i]), i)):
            for candidate in self.neighbors(assignment, index, reserve):
                if self.remaining <= 0:
                    break
                self.remaining -= 1
                p = SourcePolicy(candidate.policy(self.base), self.include_statues)
                if not self.passes(index, candidate.grants, p):
                    continue
                pending = tuple(i for i in range(len(self.constraints)) if not self.passes(i, candidate.grants, p))
                # Keep the first closest fully checked assignment for both
                # the bounded rescue pass and exhaustion diagnostics.
                if len(pending) < len(self.closest_pending):
                    self.closest_pending = pending
                    self.closest = candidate
                if not pending:
                    return candidate
                options.append((candidate, pending))
            if options or self.remaining <= 0:
                break
        for candidate, pending in sorted(options, key=lambda option: (
                len(option[0].reserves), len(option[1])))[:_BRANCH_WIDTH]:
            selected = self.search(candidate, pending, reserve=reserve)
            if selected is not None:
                return selected
        return None

    def repair_closest(self, assignment: Assignment, pending: tuple[int, ...]) -> tuple[Assignment | None, int]:
        """Try alternate inexpensive repairs near the best fully checked assignment.

        A useful swap may transfer an unmet target to another rule. Keep such
        alternatives in best-first order instead of committing to the first
        branch. All moves stay within the original enemy/statue pools.
        """
        # The closest path can already have used all serializable swaps, even
        # though most were undone by later moves. Recover that headroom before
        # expanding the rescue queue; leave ordinary successful plans alone.
        if len(assignment.swaps) == MAX_SHUFFLE_SOURCE_SWAPS:
            assignment = assignment.compact_swaps(self.start)
        serial = count()
        queue = [(len(pending), len(assignment.swaps), next(serial), assignment, pending)]
        depths = {tuple(assignment.grants[key] for key in self.priority): len(assignment.swaps)}
        checked = 0
        while queue:
            _, depth, _, state, unresolved = heapq.heappop(queue)
            if depth != depths[tuple(state.grants[key] for key in self.priority)]:
                continue
            for index in sorted(unresolved, key=lambda i: (
                    self.constraints[i].name != "switch_533_room16", len(self.keys_by_rule[i]), i)):
                for candidate in self.neighbors(state, index, False):
                    key = tuple(candidate.grants[key] for key in self.priority)
                    swaps = len(candidate.swaps)
                    if key in depths and depths[key] <= swaps:
                        continue
                    if checked >= _MAX_CLOSE_REPAIR_CANDIDATES:
                        return None, checked
                    depths[key] = swaps
                    checked += 1
                    policy = SourcePolicy(candidate.policy(self.raw), self.include_statues)
                    next_pending = tuple(
                        i for i in range(len(self.constraints)) if not self.passes(i, candidate.grants, policy)
                    )
                    # The primary budget may already be spent. Activate the
                    # requested Chocolate route within this pass or fall back.
                    if (not next_pending and self.chocolate_route is not None
                            and not self.chocolate_route.is_active(policy)):
                        next_pending = (self.chocolate_route.index,)
                    if len(next_pending) < len(self.closest_pending):
                        self.closest_pending = next_pending
                    if not next_pending:
                        return candidate, checked
                    if len(next_pending) <= len(pending):
                        heapq.heappush(queue, (len(next_pending), swaps, next(serial), candidate, next_pending))
        return None, checked

    def try_exchange(self, exchange: tuple[str, str], limit: int) -> tuple[Assignment | None, dict[str, Any]]:
        self.base = {**self.raw, SHUFFLE_POOL_EXCHANGE: exchange}
        exchanged = shuffled_source_grants(self.base, self.include_statues)
        policy = SourcePolicy(self.base, self.include_statues)
        pending = tuple(i for i in range(len(self.constraints)) if not self.passes(i, exchanged, policy))
        self.remaining = self.pass_limit = limit
        self.seen.clear()
        result = self.search(Assignment(exchanged, self.start.origins), pending, reserve=False)
        return result, {
            "exchange": list(exchange),
            "candidate_evaluations": limit - self.remaining,
            "candidate_limit_reached": self.remaining <= 0,
        }

    def try_shortage_exchanges(self) -> Assignment | None:
        if self.fallback:
            if (self.include_statues and self.require_all
                    and 0 <= self.raw.get("ability_randomization_no_ability_weight", 100) < 100):
                self.shortage = _assignment_roster_shortage(self.constraints, self.initial, self.assignments)
        else:
            self.shortage = proven_roster_shortage(
                self.raw, include_statues=self.include_statues, require_all=self.require_all,
                room16=self.room16, area_keys=self.area_keys,
            )
        if not self.shortage:
            return None
        eligible = _pool_exchange_candidates(self.shortage, self.assignments, self.degree, bounded=False)
        preferred = _pool_exchange_candidates(self.shortage, self.assignments, self.degree)
        proofs: dict[tuple[str, str], dict[str, Any] | None] = {}

        def cut_after(exchange: tuple[str, str]) -> dict[str, Any] | None:
            # The optimistic proof lends the entire corresponding pool at
            # each movable key. Which key donated a grant cannot change
            # the proof; it matters only to the concrete assignment search.
            pair = (self.assignments[exchange[0]], self.assignments[exchange[1]])
            if pair not in proofs:
                plan = {**self.raw, SHUFFLE_POOL_EXCHANGE: exchange}
                moved = shuffled_source_grants(plan, self.include_statues)
                proofs[pair] = _assignment_roster_shortage(
                    self.constraints, SourcePolicy(plan, self.include_statues), moved,
                )
            return proofs[pair]

        self.viable_exchanges = [exchange for exchange in eligible if cut_after(exchange) is None]
        viable = set(self.viable_exchanges)
        preferred_set = set(preferred)
        # Preserve existing candidate order, then consider different donor
        # grants whose revised counts have not already been proved short.
        kept = [exchange for exchange in preferred if exchange in viable]
        additional = islice(
            (x for x in self.viable_exchanges if x not in preferred_set),
            _MAX_ADDITIONAL_FEASIBLE_EXCHANGES,
        )
        attempts = []
        for exchange in (*kept, *additional):
            selected, audit = self.try_exchange(exchange, _MAX_CANDIDATES)
            if selected is not None:
                return selected
            attempts.append(audit)
        self.exchange_audit = {
            "eligible": len(eligible),
            "proven_short": len(eligible) - len(self.viable_exchanges),
            "unsearched_viable": len(self.viable_exchanges) - len(attempts),
            "attempts": attempts,
            "post_exchange_cuts": [
                {"enemy_grant_moved": pair[0], "statue_grant_moved": pair[1], "shortage": cut}
                for pair, cut in proofs.items() if cut is not None
            ],
        }
        return None

    def try_missing_statue_exchanges(self) -> tuple[Assignment | None, dict[str, Any] | None]:
        # This is not a roster-shortage verdict. It is a small, separately
        # budgeted attempt to open an alternative for a still-blocked target.
        if not (self.shortage is None and not self.fallback and self.close_evaluated is not None
                and len(self.closest_pending) == 1 and self.include_statues
                and 0 <= self.raw.get("ability_randomization_no_ability_weight", 100) < 100):
            return None, None
        candidates = _missing_statue_exchanges(
            self.constraints, self.initial, self.assignments, self.degree, self.closest_pending[0],
        )
        if (candidates and self.retry_base_routes is not None
                and (original_plan := self.retry_base_routes()) is not None):
            return None, original_plan
        attempts = []
        for exchange in candidates[:_MAX_STATUE_FALLBACK_EXCHANGES]:
            selected, audit = self.try_exchange(exchange, _MAX_STATUE_FALLBACK_CANDIDATES)
            if selected is not None:
                return selected, None
            attempts.append(audit)
        if candidates:
            self.exchange_audit = {
                "attempts": attempts,
                "unsearched_candidates": len(candidates) - len(attempts),
                "kind": "missing_statue_grant",
            }
        return None, None

    def raise_exhausted(self) -> None:
        # A cut on the original roster does not prove that a changed roster
        # failed for the same reason. Never certify an unproven trade failure.
        if self.shortage and not self.viable_exchanges:
            if not self.fallback:
                logging.getLogger("Kirby & The Amazing Mirror").info(ROSTER_EVIDENCE + json.dumps({
                    "source_policy": self.raw, "shortage": self.shortage,
                }, sort_keys=True))
            raise source_planning_failure(
                KirbyAmShuffleRosterError(ROSTER_REJECTION), "reviewed_roster_shortage",
                roster_shortage=self.shortage, exchange_audit=self.exchange_audit,
            )
        targets = [self.constraints[i].name for i in self.failures]
        blocked = ", ".join(targets)
        raise source_planning_failure(ValueError(
            f"KirbyAM couldn't satisfy reviewed Standard Shuffle sources within the bounded assignment search "
            f"({blocked}). Try another seed, lower No Ability Weight, or choose different settings. "
            "This does not prove unreviewed routes impossible."
        ), "source_search_exhausted", initial_unsatisfied_targets=targets,
            closest_candidate_unsatisfied_targets=[self.constraints[i].name for i in self.closest_pending],
            candidate_limit_per_pass=_MAX_CANDIDATES, candidate_evaluations=self.primary_evaluated,
            reservation_candidate_evaluations=self.reserve_evaluated,
            close_repair_candidate_evaluations=self.close_evaluated,
            close_repair_candidate_limit=_MAX_CLOSE_REPAIR_CANDIDATES,
            initial_roster_shortage=self.shortage, exchange_audit=self.exchange_audit,
            candidate_limit_reached=(
                max(self.primary_evaluated, self.reserve_evaluated or 0) == _MAX_CANDIDATES
                or self.close_evaluated == _MAX_CLOSE_REPAIR_CANDIDATES
                or any(row["candidate_limit_reached"] for row in self.exchange_audit.get("attempts", ()))
            ))

    def repair_chocolate_post_selection(self, selected: Assignment) -> Assignment:
        assert self.chocolate_route is not None
        current = SourcePolicy(selected.policy(self.base), self.include_statues)
        if self.chocolate_route.is_active(current):
            return selected
        # Preserve the first historical result whenever it already
        # installs a witness. Otherwise continue the SAME bounded
        # assignment pass with its remaining evaluations, not a reroll.
        index = self.chocolate_route.index
        reviewed = self.chocolate_route.reviewed_constraint(self.area_keys)
        self.constraints = (*self.constraints[:index], reviewed, *self.constraints[index + 1:])
        self.signature_cache[index].clear()
        self.seen.clear()
        self.closest_pending = (index,)
        from_selected = self.remaining
        repaired = self.search(selected, (index,), reserve=bool(self.reserve_pool))
        if repaired is None and self.remaining:
            same_roster = shuffled_source_grants(self.base, self.include_statues)
            root = Assignment(same_roster, self.start.origins)
            root_policy = SourcePolicy(self.base, self.include_statues)
            pending = tuple(
                i for i in range(len(self.constraints)) if not self.passes(i, same_roster, root_policy)
            )
            repaired = self.search(root, pending, reserve=bool(self.reserve_pool))
        if repaired is not None:
            return repaired
        cut = (_assignment_roster_shortage((reviewed,), self.initial, self.assignments)
               if self.base is self.raw and not self.reserve_pool else None)
        if cut and not _pool_exchange_candidates(cut, self.assignments, self.degree, bounded=False):
            logger = logging.getLogger("Kirby & The Amazing Mirror")
            logger.info(
                ROSTER_EVIDENCE + json.dumps({"source_policy": self.raw, "shortage": cut}, sort_keys=True),
            )
            raise source_planning_failure(
                KirbyAmShuffleRosterError(ROSTER_REJECTION),
                "reviewed_roster_shortage", roster_shortage=cut,
            )
        raise source_planning_failure(ValueError(
            "KirbyAM could not preserve a reviewed Cabbage Chocolate route within the "
            "remaining Standard Shuffle assignment search. This does not prove every route impossible."
        ), "source_search_exhausted", post_selection_target=_CHOCOLATE_TARGET,
            initial_unsatisfied_targets=[_CHOCOLATE_TARGET],
            closest_candidate_unsatisfied_targets=[self.constraints[i].name for i in self.closest_pending],
            candidate_limit_per_pass=self.pass_limit,
            candidate_evaluations=self.pass_limit - self.remaining,
            post_selection_candidate_evaluations=from_selected - self.remaining,
            candidate_limit_reached=self.remaining <= 0)

    def run(self) -> dict[str, Any]:
        # 6-phase bounded repair escalation (deterministic tie-breaking via SHA-256):
        # 1) Primary same-pool DFS (_MAX_CANDIDATES=640, <=32 swaps);
        # 2) repair_closest best-first rescue (<=3 gaps, compacts swaps if at cap);
        # 3) statue-reservation DFS (when include_statues & no_ability_weight==100);
        # 4) try_shortage_exchanges (1 enemy<->statue swap after proven enemy cut);
        # 5) try_missing_statue_exchanges (1 gap fallback, or retry_base_routes);
        # 6) repair_chocolate_post_selection using remaining budget.
        selected = self.search(self.start, self.failures, reserve=False)
        self.primary_evaluated = _MAX_CANDIDATES - self.remaining
        if (selected is None and self.require_all and not self.fallback and not self.reserve_pool
                and self.closest is not None and len(self.closest_pending) <= _MAX_CLOSE_REPAIR_GAPS):
            selected, self.close_evaluated = self.repair_closest(self.closest, self.closest_pending)
            if selected is not None:
                logging.getLogger("Kirby & The Amazing Mirror").info(
                    "KirbyAM Standard Shuffle recovered the closest assignment with %d extra candidate evaluations",
                    self.close_evaluated,
                )
        if selected is None and self.reserve_pool:
            # Keep existing copies if they can satisfy the constraints. A separate,
            # bounded phase admits missing roster abilities only in the agreed mode.
            self.remaining = _MAX_CANDIDATES
            self.seen.clear()
            selected = self.search(self.start, self.failures, reserve=True)
            self.reserve_evaluated = _MAX_CANDIDATES - self.remaining
        if selected is None:
            selected = self.try_shortage_exchanges()
        if selected is None:
            selected, fallback_plan = self.try_missing_statue_exchanges()
            if fallback_plan is not None:
                return fallback_plan
        if selected is None:
            self.raise_exhausted()
            raise AssertionError("unreachable")
        if self.chocolate_route is not None:
            selected = self.repair_chocolate_post_selection(selected)

        final = selected.policy(self.base)
        repaired = SourcePolicy(final, self.include_statues)
        if not all(rule.accepts(repaired) for rule in self.constraints):
            raise ValueError("Logic-aware shuffle returned an unverified source assignment")
        if SHUFFLE_POOL_EXCHANGE in final:
            enemy, statue = final[SHUFFLE_POOL_EXCHANGE]
            logging.getLogger("Kirby & The Amazing Mirror").info(
                "KirbyAM Standard Shuffle exchanged %s (%s) with %s (%s) before same-pool repair",
                enemy, self.assignments[enemy], statue, self.assignments[statue],
            )
        return final


def constrain_shuffled_abilities(
        raw: dict[str, Any], *, include_statues: bool, require_all: bool, room16: bool, area_keys: bool,
        repair_chocolate: bool = False,
) -> dict[str, Any]:
    """Select a deterministic repair; never draw another seed."""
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
            result = _constrain_shuffled_abilities(
                raw, include_statues=include_statues, require_all=require_all, room16=room16,
                area_keys=area_keys, fallback=True, repair_chocolate=repair_chocolate,
            )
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
        return _constrain_shuffled_abilities(
            raw, include_statues=include_statues, require_all=require_all, room16=room16,
            area_keys=area_keys, repair_chocolate=repair_chocolate, retry_base_routes=retry_base_routes,
        )
    except ValueError as error:
        planning: tuple[Any, dict[str, Any]] = getattr(error, "_kirby_source_planning", (None, {}))
        reason, evidence = planning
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
    return _ShuffleSearch(
        raw, include_statues=include_statues, require_all=require_all, room16=room16,
        area_keys=area_keys, fallback=fallback, repair_chocolate=repair_chocolate,
        retry_base_routes=retry_base_routes,
    ).run()


def static_source_assignment(policy: dict[str, Any]) -> bool:
    """Static assignments can be validated, including weight100 statue carriers."""
    mode = int(policy.get("mode", 0))
    return mode in (0, 1)


class KirbyAmRoom16SourceError(ValueError):
    """Generation cannot certify equipment for the enabled Room16 visit."""


ROOM16_LIVE_REJECTION = (
    "KirbyAM RoomSanity requires Mustard Mountain Room 16, but Completely Random "
    "cannot guarantee equipment from the finite local source for any reviewed route. "
    "Use Shuffled or Off, or disable RoomSanity."
)
ROOM16_WEIGHT_REJECTION = (
    "KirbyAM RoomSanity requires Mustard Mountain Room 16, but Shuffled with "
    "100% no-ability weight provides no equipment from the finite local source. "
    "Lower the no-ability weight, use Off, or disable RoomSanity."
)

ROOM16_COMPLETION_LIVE_REJECTION = (
    "KirbyAM 100% Game Completion requires visiting Mustard Mountain Room 16, even with RoomSanity off, "
    "but Completely Random cannot guarantee equipment from the finite local source for any reviewed route. "
    "Use Shuffled or Off, or select a different goal and keep RoomSanity off."
)
ROOM16_COMPLETION_WEIGHT_REJECTION = (
    "KirbyAM 100% Game Completion requires visiting Mustard Mountain Room 16, even with RoomSanity off, "
    "but Shuffled with 100% no-ability weight provides no equipment from the finite local source. "
    "Lower the no-ability weight, use Off, or select a different goal and keep RoomSanity off."
)


def _try_room16_foley_repair(
    repair_candidates: list[dict[str, Any]],
    *,
    include_statues: bool,
    validate_static: bool,
    advanced: bool,
    area_keys: bool,
) -> dict[str, Any] | None:
    from .enemy_ability_runtime_patch import ROOM16_FOLEY_SWAP, room16_foley_swap_candidates
    from .traversal_rules import static_extra_witness, static_room16_witness
    from .wheel_traversal import static_wheel_witness

    room16 = room_traversal_target("switch_533_room16")
    reviewed = frozenset(room16["requires_guaranteed_source"]["abilities"])

    def other_witnesses(policy: SourcePolicy) -> bool:
        return not validate_static or (
            static_wheel_witness(policy)
            and all(
                assignment_has_peg_witness(row, policy, advanced=advanced, area_keys=area_keys)
                for row in PEG_ROUTES
            )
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
    return None


def _try_room16_foley_repair_dynamic(
    repair_candidates: list[dict[str, Any]],
    *,
    include_statues: bool,
    validate_static: bool,
    dynamic_witnesses: Any,
) -> dict[str, Any] | None:
    from .enemy_ability_runtime_patch import ROOM16_FOLEY_SWAP, room16_foley_swap_candidates

    room16 = room_traversal_target("switch_533_room16")
    reviewed = frozenset(room16["requires_guaranteed_source"]["abilities"])

    for raw in repair_candidates:
        if validate_static and not dynamic_witnesses.all_witnesses_valid(
            SourcePolicy(raw, include_statues), require_room16=False, validate_static=True,
        ):
            continue
        for donor in room16_foley_swap_candidates(raw, reviewed):
            corrected = {**raw, ROOM16_FOLEY_SWAP: donor}
            policy = SourcePolicy(corrected, include_statues)
            if dynamic_witnesses.all_witnesses_valid(
                policy, require_room16=True, validate_static=validate_static,
            ):
                return corrected
    return None


def _validate_room16_assignment_prerequisites(
    initial: dict[str, Any], include_statues: bool,
    *, require_room16: bool, room16_for_completion: bool, advanced: bool,
) -> bool:
    from .traversal_rules import static_room16_witness

    if require_room16 and not static_source_assignment(initial):
        if not static_room16_witness(SourcePolicy(initial, include_statues), advanced=advanced):
            raise source_planning_failure(KirbyAmRoom16SourceError(
                ROOM16_COMPLETION_LIVE_REJECTION if room16_for_completion else ROOM16_LIVE_REJECTION
            ), "room16_live_random_unsupported", full_completion=room16_for_completion)
        return True
    if (require_room16 and initial.get("mode") == 1
            and initial.get("ability_randomization_no_ability_weight") == 100
            and not static_room16_witness(SourcePolicy(initial, include_statues), advanced=advanced)):
        raise source_planning_failure(KirbyAmRoom16SourceError(
            ROOM16_COMPLETION_WEIGHT_REJECTION if room16_for_completion else ROOM16_WEIGHT_REJECTION
        ), "room16_shuffled_no_ability", full_completion=room16_for_completion)
    return False


def select_source_assignment(
    initial: dict[str, Any], factory: Callable[[], dict[str, Any]], include_statues: bool,
    max_attempts: int = 8192, *, require_all_witnesses: bool = True, advanced: bool = False,
    require_room16: bool = False, room16_for_completion: bool = False,
    allow_room16_shuffle_repair: bool = False, logic_aware_shuffle: bool = False, area_keys: bool = False,
    dynamic_witnesses: Any = None,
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
    if not validate_static and not require_room16 and (dynamic_witnesses is None or not require_all_witnesses):
        return initial
    if dynamic_witnesses is not None:
        if not static_source_assignment(initial):
            policy = SourcePolicy(initial, include_statues)
            if require_room16 and not dynamic_witnesses.room16_witness_valid(policy):
                raise source_planning_failure(KirbyAmRoom16SourceError(
                    ROOM16_COMPLETION_LIVE_REJECTION if room16_for_completion else ROOM16_LIVE_REJECTION
                ), "room16_live_random_unsupported", full_completion=room16_for_completion)
            if require_all_witnesses:
                failed_tid = dynamic_witnesses.first_unsatisfied_target(
                    policy,
                    require_room16=False,
                    validate_static=False,
                    check_mode2_all=True,
                    gating=False,
                    retries=True,
                )
                if failed_tid is not None:
                    raise ValueError(
                        f"No reviewed source witness for {failed_tid} in mode {initial.get('mode')}; "
                        "unreviewed alternatives are not declared impossible. Try another seed."
                    )
            return initial
        if (require_room16 and initial.get("mode") == 1
                and initial.get("ability_randomization_no_ability_weight") == 100
                and not dynamic_witnesses.room16_witness_valid(SourcePolicy(initial, include_statues))):
            raise source_planning_failure(KirbyAmRoom16SourceError(
                ROOM16_COMPLETION_WEIGHT_REJECTION if room16_for_completion else ROOM16_WEIGHT_REJECTION
            ), "room16_shuffled_no_ability", full_completion=room16_for_completion)
        empty_tid = dynamic_witnesses.first_empty_unconditional_target(
            require_room16=require_room16, validate_static=validate_static
        )
        if empty_tid == "switch_533_room16":
            raise _assignment_search_failure(
                initial, 1, False, False, False, room16_for_completion,
                room16_required=True,
            )
        if empty_tid is not None:
            raise ValueError(f"No dynamic traversal witness for {empty_tid!r} on this room layout")
        if initial.get("mode") == 1 and initial.get("ability_randomization_no_ability_weight") == 100:
            unsat_tid = dynamic_witnesses.first_unsatisfiable_no_ability_target(
                SourcePolicy(initial, include_statues),
                require_room16=require_room16,
                validate_static=validate_static,
            )
            if unsat_tid == "switch_533_room16":
                raise _assignment_search_failure(
                    initial, 1, False, False, False, room16_for_completion,
                    room16_required=True,
                )
            if unsat_tid is not None:
                raise ValueError(f"No statue/static traversal witness for {unsat_tid!r} with no_ability_weight=100")
        repair_candidates: list[dict[str, Any]] | None = (
            [] if allow_room16_shuffle_repair and require_room16 and initial.get("mode") == 1 else None
        )
        candidate = initial
        attempt = 0
        last_failed_target: str | None = None
        saw_room16_failure = False
        for attempt in range(max_attempts):
            policy = SourcePolicy(candidate, include_statues)
            failed_tid = dynamic_witnesses.first_unsatisfied_target(
                policy,
                require_room16=require_room16,
                validate_static=validate_static,
                priority_target=last_failed_target,
            )
            if failed_tid is None:
                return candidate
            last_failed_target = failed_tid
            if failed_tid == "switch_533_room16":
                saw_room16_failure = True
                if repair_candidates is not None:
                    repair_candidates.append(candidate)
            if policy.mode != 1 or (
                candidate.get("ability_randomization_no_ability_weight") == 100 and not include_statues
            ):
                break
            if attempt + 1 < max_attempts:
                candidate = factory()
        if repair_candidates and (repaired := _try_room16_foley_repair_dynamic(
            repair_candidates,
            include_statues=include_statues,
            validate_static=validate_static,
            dynamic_witnesses=dynamic_witnesses,
        )) is not None:
            return repaired
        raise _assignment_search_failure(
            initial,
            attempt + 1,
            last_failed_target != "wheel_108_chest",
            last_failed_target is not None and not last_failed_target.startswith("peg_"),
            False,
            room16_for_completion,
            room16_required=(require_room16 and saw_room16_failure),
        )

    if _validate_room16_assignment_prerequisites(
        initial, include_statues, require_room16=require_room16,
        room16_for_completion=room16_for_completion, advanced=advanced,
    ):
        return initial

    if initial.get("mode") == 1 and logic_aware_shuffle and not advanced:
        return constrain_shuffled_abilities(
            initial, include_statues=include_statues, require_all=validate_static,
            room16=require_room16, area_keys=area_keys, repair_chocolate=True,
        )

    from .wheel_traversal import static_wheel_witness
    from .traversal_rules import static_extra_witness, static_room16_witness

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
    if repair_candidates and (repaired := _try_room16_foley_repair(
        repair_candidates, include_statues=include_statues, validate_static=validate_static,
        advanced=advanced, area_keys=area_keys,
    )) is not None:
        return repaired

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
            f"KirbyAM {feature} requires Mustard Mountain Room 16, but no reviewed source "
            f"witness met all assignment constraints {context}Try another seed or use Ability Randomization Off."
        ), "source_search_exhausted", required_target="switch_533_room16", assignment_candidates=attempts)
    feature = "Wheel" if not wheel_valid else "fuse/rope/block" if peg_valid else "peg"
    return source_planning_failure(ValueError(
        f"Reviewed {feature}-source search budget exhausted {context}"
        "This does not prove the configuration or unreviewed alternatives impossible; try another seed."
    ), "source_search_exhausted", source_family=feature, assignment_candidates=attempts)
