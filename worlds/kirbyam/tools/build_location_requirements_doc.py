"""Generate player-facing location requirement tables from Central Circle."""
from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any, cast

from BaseClasses import CollectionState, ItemClassification

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parents[1]
DEFAULT_OUTPUT = ROOT / "docs" / "location-requirements.md"
WIKIRBY_MAP_PATH = ROOT / "dev-docs" / "native-room-wikirby-map.json"
DOCS_HUB_URL = "https://github.com/hasherwi/Archipelago-kirbyam/blob/main/worlds/kirbyam/docs/location-requirements.md"

_FALLBACK_REGION_URLS: dict[str, str] = {
    "REGION_GAME_START": "https://wikirby.com/wiki/Labyrinth_Entrance_Stage",
    "REGION_RAINBOW_ROUTE/MAIN": "https://wikirby.com/wiki/Rainbow_Route",
    "REGION_MOONLIGHT_MANSION/MAIN": "https://wikirby.com/wiki/Moonlight_Mansion",
    "REGION_CABBAGE_CAVERN/MAIN": "https://wikirby.com/wiki/Cabbage_Cavern",
    "REGION_MUSTARD_MOUNTAIN/MAIN": "https://wikirby.com/wiki/Mustard_Mountain",
    "REGION_CARROT_CASTLE/MAIN": "https://wikirby.com/wiki/Carrot_Castle",
    "REGION_OLIVE_OCEAN/MAIN": "https://wikirby.com/wiki/Olive_Ocean",
    "REGION_PEPPERMINT_PALACE/MAIN": "https://wikirby.com/wiki/Peppermint_Palace",
    "REGION_RADISH_RUINS/MAIN": "https://wikirby.com/wiki/Radish_Ruins",
    "REGION_CANDY_CONSTELLATION/MAIN": "https://wikirby.com/wiki/Candy_Constellation",
}


@dataclass(frozen=True)
class LocationRow:
    """Single row of the location requirements documentation."""

    name: str
    wiki_url: str
    is_room_sanity: bool
    standard_sets: tuple[frozenset[str], ...]
    advanced_sets: tuple[frozenset[str], ...]


class LogicReachability:
    """Cached reachability evaluator and QuickXplain hitting-set solver."""

    def __init__(self, *, advanced_logic: bool) -> None:
        from test.general import setup_multiworld
        from worlds.kirbyam import KirbyAmWorld
        from worlds.kirbyam.data import LocationCategory, data

        mw = setup_multiworld(
            KirbyAmWorld,
            steps=("generate_early", "create_regions", "create_items", "set_rules"),
            seed=1,
            options={
                "ability_randomization_mode": 0,
                "ability_gating": 1,
                "area_keys": 1,
                "random_starting_mirror": 1,
                "room_sanity": 1,
                "advanced_logic": int(advanced_logic),
                "accessibility": "full",
            },
        )
        for loc in mw.get_locations(1):
            if loc.address is not None:
                loc.item = None
                loc.locked = False

        self.mw = mw
        self.world = cast(KirbyAmWorld, mw.worlds[1])
        self.precollected_names = frozenset(item.name for item in mw.precollected_items[1])
        self.cands = sorted({
            item.label
            for item in data.items.values()
            if (item.classification & ItemClassification.progression or item.label.endswith(" Ability"))
            and item.label not in self.precollected_names
            and item.label in self.world.item_name_to_id
        })
        self.all_set = frozenset(self.cands)
        self.locs = {loc.name: loc for loc in mw.get_locations(1) if loc.address is not None}
        self.room_sanity_names = frozenset(
            loc.name
            for loc in self.locs.values()
            if data.locations[cast(str, getattr(loc, "key"))].category == LocationCategory.ROOM_SANITY
        )
        self._cache: dict[frozenset[str], frozenset[str]] = {}

    def reach_all(self, items: Iterable[str]) -> frozenset[str]:
        key = frozenset(items)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        state = CollectionState(self.mw)
        for pre_item in self.mw.precollected_items[1]:
            state.collect(pre_item, prevent_sweep=True)
        for item_name in key:
            state.collect(self.world.create_item(item_name), prevent_sweep=True)
        state.sweep_for_advancements()
        reached = frozenset(name for name, loc in self.locs.items() if loc.can_reach(state))
        self._cache[key] = reached
        return reached

    def reaches(self, loc_name: str, items: Iterable[str]) -> bool:
        return loc_name in self.reach_all(items)

    def necessary_items(self) -> dict[str, frozenset[str]]:
        full = self.reach_all(self.all_set)
        missing = sorted(set(self.locs) - full)
        if missing:
            raise ValueError(f"Locations unreachable with full inventory: {missing}")
        nec: dict[str, set[str]] = {name: set() for name in self.locs}
        for cand in self.cands:
            reached = self.reach_all(self.all_set - {cand})
            for name in self.locs:
                if name not in reached:
                    nec[name].add(cand)
        return {name: frozenset(items) for name, items in nec.items()}

    def qx_cut(self, loc_name: str, pool: Sequence[str], universe: frozenset[str]) -> frozenset[str]:
        """Return a minimal blocking subset inside pool assuming universe - pool fails."""
        def _split(bg_removed: frozenset[str], chunk: Sequence[str]) -> frozenset[str]:
            if bg_removed and not self.reaches(loc_name, universe - bg_removed):
                return frozenset()
            if len(chunk) == 1:
                return frozenset(chunk)
            mid = len(chunk) // 2
            left, right = chunk[:mid], chunk[mid:]
            right_cut = _split(bg_removed | frozenset(right), left)
            left_cut = _split(bg_removed | right_cut, right)
            return right_cut | left_cut

        return _split(frozenset(), pool)


def _iter_hitting_sets(
    cuts: Sequence[frozenset[str]], cut_items: Sequence[str], size: int,
) -> Iterator[frozenset[str]]:
    chosen: set[str] = set()

    def _dfs(idx: int) -> Iterator[frozenset[str]]:
        if len(chosen) == size:
            if all(chosen & cut for cut in cuts):
                yield frozenset(chosen)
            return
        if idx >= len(cut_items) or len(chosen) + len(cut_items) - idx < size:
            return
        remaining = frozenset(cut_items[idx:])
        for cut in cuts:
            if not (chosen & cut) and not (remaining & cut):
                return
        chosen.add(cut_items[idx])
        yield from _dfs(idx + 1)
        chosen.remove(cut_items[idx])
        yield from _dfs(idx + 1)

    return _dfs(0)


def minimal_sufficient_sets(
    solver: LogicReachability, loc_name: str, necessary: frozenset[str], *,
    forbidden: frozenset[str] = frozenset(),
) -> tuple[frozenset[str], ...]:
    """Return every shortest minimal item set reaching loc_name without forbidden items."""
    universe = solver.all_set - forbidden
    if not solver.reaches(loc_name, universe):
        return ()
    if solver.reaches(loc_name, necessary):
        return (necessary,)
    avail = [cand for cand in solver.cands if cand not in necessary and cand not in forbidden]
    cuts: list[frozenset[str]] = [solver.qx_cut(loc_name, avail, universe)]
    seen: set[frozenset[str]] = set()
    solutions: list[frozenset[str]] = []
    k = 1
    min_k: int | None = None
    while min_k is None or k <= min_k:
        cut_items = sorted({item for cut in cuts for item in cut})
        restarted = False
        for hs in _iter_hitting_sets(cuts, cut_items, k):
            if hs in seen or any(sol <= hs for sol in solutions):
                continue
            seen.add(hs)
            candidate = necessary | hs
            if solver.reaches(loc_name, candidate):
                min_k = k
                solutions.append(candidate)
            else:
                rem = [cand for cand in avail if cand not in hs]
                cuts.append(solver.qx_cut(loc_name, rem, universe))
                restarted = True
                break
        if not restarted:
            if min_k is not None:
                break
            k += 1
    return _dedupe_sorted(solutions)


def _route_sets_with_area_key_alternatives(
    solver: LogicReachability, loc_name: str, necessary: frozenset[str],
) -> tuple[frozenset[str], ...]:
    """Return shortest routes plus shortest bypasses for any non-mandatory Area Key."""
    candidates = list(minimal_sufficient_sets(solver, loc_name, necessary))
    while candidates:
        common_optional_keys = sorted(
            item
            for item in frozenset.intersection(*candidates)
            if item.endswith(" - Area Key") and item not in necessary
        )
        if not common_optional_keys:
            break
        added = False
        for key in common_optional_keys:
            bypasses = minimal_sufficient_sets(
                solver, loc_name, necessary, forbidden=frozenset({key}),
            )
            if bypasses:
                candidates.extend(bypasses)
                added = True
        if not added:
            break
    return _dedupe_sorted(candidates)


def _dedupe_sorted(sets: Iterable[frozenset[str]]) -> tuple[frozenset[str], ...]:
    unique = {frozenset(s) for s in sets}
    minimal = [s for s in unique if not any(other < s for other in unique)]
    return tuple(sorted(minimal, key=lambda s: (len(s), tuple(sorted(s)))))


def _verify_minimal(solver: LogicReachability, loc_name: str, sets: Sequence[frozenset[str]]) -> None:
    if not sets:
        raise AssertionError(f"Expected at least one sufficient item set for {loc_name}")
    for route in sets:
        if not solver.reaches(loc_name, route):
            raise AssertionError(f"Set {sorted(route)} does not reach {loc_name}")
        for item in route:
            if solver.reaches(loc_name, route - {item}):
                raise AssertionError(f"Non-minimal item {item} in {sorted(route)} for {loc_name}")


def _load_wikirby_by_ap_key() -> dict[str, str]:
    payload = cast(dict[str, Any], json.loads(WIKIRBY_MAP_PATH.read_text(encoding="utf-8")))
    by_ap: dict[str, str] = {}
    for room in payload["rooms"]:
        url = cast(str, room["wiki_url"])
        for ap_key in room["ap_keys"]:
            by_ap[cast(str, ap_key)] = url
    return by_ap


def wikirby_url_for_location(parent_region_name: str, by_ap: Mapping[str, str]) -> str:
    """Resolve the WiKirby room or area URL for a location's parent region."""
    base = (
        parent_region_name[:-len("__ROOM_CHECK")]
        if parent_region_name.endswith("__ROOM_CHECK")
        else parent_region_name
    )
    url = by_ap.get(base) or _FALLBACK_REGION_URLS.get(base)
    if url is None or not url.startswith("https://wikirby.com/wiki/"):
        raise KeyError(f"Missing WiKirby mapping for region {parent_region_name!r}")
    return url


def compute_location_rows() -> tuple[tuple[str, ...], tuple[LocationRow, ...]]:
    """Compute exact Standard and Advanced minimal item requirements for all checks."""
    std_solver = LogicReachability(advanced_logic=False)
    adv_solver = LogicReachability(advanced_logic=True)
    if set(std_solver.locs) != set(adv_solver.locs):
        raise ValueError("Standard and Advanced physical location sets differ")
    by_ap = _load_wikirby_by_ap_key()
    std_nec = std_solver.necessary_items()
    adv_nec = adv_solver.necessary_items()

    rows: list[LocationRow] = []
    for name in sorted(std_solver.locs):
        std_sets = _route_sets_with_area_key_alternatives(std_solver, name, std_nec[name])
        _verify_minimal(std_solver, name, std_sets)

        adv_candidates = list(_route_sets_with_area_key_alternatives(adv_solver, name, adv_nec[name]))
        for dropped in sorted(std_nec[name] - adv_nec[name]):
            adv_candidates.extend(
                minimal_sufficient_sets(adv_solver, name, adv_nec[name], forbidden=frozenset({dropped}))
            )
        for route in std_sets:
            if adv_solver.reaches(name, route):
                if all(not adv_solver.reaches(name, route - {item}) for item in route):
                    adv_candidates.append(route)
                else:
                    adv_candidates.extend(
                        minimal_sufficient_sets(adv_solver, name, adv_nec[name], forbidden=adv_solver.all_set - route)
                    )
        adv_sets = _dedupe_sorted(adv_candidates)
        _verify_minimal(adv_solver, name, adv_sets)

        from worlds.kirbyam.data import data as kirby_data

        parent = std_solver.locs[name].parent_region
        if parent is None:
            raise AssertionError(f"Location {name!r} has no parent region")
        loc_key = cast(str, getattr(std_solver.locs[name], "key"))
        wiki_url = wikirby_url_for_location(kirby_data.locations[loc_key].parent_region, by_ap)
        rows.append(LocationRow(
            name=name,
            wiki_url=wiki_url,
            is_room_sanity=name in std_solver.room_sanity_names,
            standard_sets=std_sets,
            advanced_sets=adv_sets,
        ))
    return tuple(sorted(std_solver.precollected_names)), tuple(rows)


@dataclass(frozen=True)
class ShorthandGroup:
    """Named shorthand representing a recurring disjunction or conjunction of items."""

    name: str
    kind: str
    items: frozenset[str]
    description: str


_RAINBOW_HUBS: frozenset[str] = frozenset({
    "Rainbow Route East - Hub Connection",
    "Rainbow Route North - Hub Connection",
    "Rainbow Route South - Hub Connection",
    "Rainbow Route West - Hub Connection",
})
_RAINBOW_ENTRIES: frozenset[str] = _RAINBOW_HUBS | {"Rainbow Route Room 01 - Hub Connection"}
_CABBAGE_ENTRIES: frozenset[str] = _RAINBOW_HUBS | {
    "Cabbage Cavern East - Hub Connection",
    "Cabbage Cavern West - Hub Connection",
}
_MOONLIGHT_ENTRIES: frozenset[str] = _RAINBOW_ENTRIES | {"Moonlight Mansion - Hub Connection"}
_ALL_MIRROR_SHARDS: frozenset[str] = frozenset({
    f"{area} - Mirror Shard"
    for area in (
        "Cabbage Cavern",
        "Candy Constellation",
        "Carrot Castle",
        "Moonlight Mansion",
        "Mustard Mountain",
        "Olive Ocean",
        "Peppermint Palace",
        "Radish Ruins",
    )
})

_MASTER_ABILITY_LABEL = "Master Ability"

SHORTHAND_GROUPS: tuple[ShorthandGroup, ...] = (
    ShorthandGroup(
        name="Any Cabbage Cavern Entry",
        kind="or",
        items=_CABBAGE_ENTRIES,
        description=(
            "Any one of: `Cabbage Cavern East - Hub Connection`, "
            "`Cabbage Cavern West - Hub Connection`, "
            "`Rainbow Route East - Hub Connection`, "
            "`Rainbow Route North - Hub Connection`, "
            "`Rainbow Route South - Hub Connection`, "
            "`Rainbow Route West - Hub Connection`"
        ),
    ),
    ShorthandGroup(
        name="Any Moonlight Mansion Entry",
        kind="or",
        items=_MOONLIGHT_ENTRIES,
        description=(
            "Any one of: `Moonlight Mansion - Hub Connection`, "
            "`Rainbow Route East - Hub Connection`, "
            "`Rainbow Route North - Hub Connection`, "
            "`Rainbow Route South - Hub Connection`, "
            "`Rainbow Route West - Hub Connection`, "
            "`Rainbow Route Room 01 - Hub Connection`"
        ),
    ),
    ShorthandGroup(
        name="Any Rainbow Route Entry",
        kind="or",
        items=_RAINBOW_ENTRIES,
        description=(
            "Any one of: `Rainbow Route East - Hub Connection`, "
            "`Rainbow Route North - Hub Connection`, "
            "`Rainbow Route South - Hub Connection`, "
            "`Rainbow Route West - Hub Connection`, "
            "`Rainbow Route Room 01 - Hub Connection`"
        ),
    ),
    ShorthandGroup(
        name="Any Rainbow Route Hub",
        kind="or",
        items=_RAINBOW_HUBS,
        description=(
            "Any one of: `Rainbow Route East - Hub Connection`, "
            "`Rainbow Route North - Hub Connection`, "
            "`Rainbow Route South - Hub Connection`, "
            "`Rainbow Route West - Hub Connection`"
        ),
    ),
    ShorthandGroup(
        name=_MASTER_ABILITY_LABEL,
        kind="and",
        items=_ALL_MIRROR_SHARDS,
        description=(
            "Central Circle Master Sword stand (currently unlocked by defeating Dark Mind with all 8 "
            "`<Area> - Mirror Shard` items: "
            + ", ".join(f"`{item}`" for item in sorted(_ALL_MIRROR_SHARDS))
            + ")"
        ),
    ),
)

SHORTHAND_BY_NAME: dict[str, ShorthandGroup] = {group.name: group for group in SHORTHAND_GROUPS}
_DISJUNCTION_SHORTHAND_BY_ITEMS: dict[frozenset[str], ShorthandGroup] = {
    group.items: group for group in SHORTHAND_GROUPS if group.kind == "or"
}


@dataclass(frozen=True)
class _EmptyNode:
    """No additional items required."""


@dataclass(frozen=True)
class _ImpossibleNode:
    """No satisfying item set exists."""


@dataclass(frozen=True)
class _ItemNode:
    """A single item or named shorthand."""

    label: str
    is_shorthand: bool = False


@dataclass(frozen=True)
class _OrGroupNode:
    """A disjunction of single concrete items."""

    items: tuple[str, ...]


@dataclass(frozen=True)
class _AndNode:
    """A conjunction of sub-expressions."""

    parts: tuple[ReqNode, ...]


@dataclass(frozen=True)
class _OrNode:
    """A disjunction of general branches."""

    branches: tuple[ReqNode, ...]


ReqNode = _EmptyNode | _ImpossibleNode | _ItemNode | _OrGroupNode | _AndNode | _OrNode


def _node_sort_key(node: ReqNode) -> tuple[int, str]:
    if isinstance(node, _ItemNode):
        if not node.is_shorthand:
            return (0, node.label)
        if node.label == _MASTER_ABILITY_LABEL:
            return (1, node.label)
        return (2, node.label)
    if isinstance(node, _OrGroupNode):
        return (2, ", ".join(node.items))
    if isinstance(node, _AndNode):
        return (3, str(node))
    return (4, str(node))


def _make_and(parts: Sequence[ReqNode]) -> ReqNode:
    flat: list[ReqNode] = []
    for part in parts:
        if isinstance(part, _EmptyNode):
            continue
        if isinstance(part, _AndNode):
            flat.extend(part.parts)
        else:
            flat.append(part)
    if not flat:
        return _EmptyNode()
    if len(flat) == 1:
        return flat[0]
    flat.sort(key=_node_sort_key)
    return _AndNode(tuple(flat))


def _make_or(branches: Sequence[ReqNode]) -> ReqNode:
    flat: list[ReqNode] = []
    for branch in branches:
        if isinstance(branch, _OrNode):
            flat.extend(branch.branches)
        else:
            flat.append(branch)
    if not flat:
        return _ImpossibleNode()
    if len(flat) == 1:
        return flat[0]
    return _OrNode(tuple(flat))


def _build_conjunction_ast(items: frozenset[str]) -> ReqNode:
    if not items:
        return _EmptyNode()
    parts: list[ReqNode] = []
    remaining = items
    if _ALL_MIRROR_SHARDS <= items:
        parts.append(_ItemNode(_MASTER_ABILITY_LABEL, is_shorthand=True))
        remaining = items - _ALL_MIRROR_SHARDS
    parts.extend(_ItemNode(item) for item in sorted(remaining))
    return _make_and(parts)


def _collapse_or_group(items: frozenset[str]) -> ReqNode:
    matched = _DISJUNCTION_SHORTHAND_BY_ITEMS.get(items)
    if matched is not None:
        return _ItemNode(matched.name, is_shorthand=True)
    if len(items) == 1:
        return _ItemNode(next(iter(items)))
    return _OrGroupNode(tuple(sorted(items)))


def _best_cartesian_factor(
    sets: Sequence[frozenset[str]],
) -> tuple[list[str], list[frozenset[str]], list[frozenset[str]]] | None:
    if len(sets) < 2:
        return None
    set_lookup = set(sets)
    all_items = sorted({item for s in sets for item in s})
    best: tuple[int, list[str], list[frozenset[str]]] | None = None
    seen_groups: set[tuple[str, ...]] = set()
    for pivot in all_items:
        with_pivot = [s - {pivot} for s in sets if pivot in s]
        if not with_pivot or any(not rem for rem in with_pivot):
            continue
        with_set = set(with_pivot)
        group = [
            item for item in all_items
            if all((rem | {item}) in set_lookup for rem in with_set)
        ]
        group_key = tuple(group)
        if group_key in seen_groups:
            continue
        seen_groups.add(group_key)
        gain = len(group) * len(with_set) - (len(group) + len(with_set))
        if gain > 0 and (best is None or gain > best[0]):
            best = (gain, group, sorted(with_set, key=lambda s: (len(s), tuple(sorted(s)))))
    if best is None:
        return None
    _, group, factors = best
    covered = {rem | {item} for item in group for rem in factors}
    rest = [s for s in sets if s not in covered]
    return group, factors, rest


def _extract_shorthand_factor(
    sets: Sequence[frozenset[str]],
) -> tuple[ShorthandGroup, list[frozenset[str]], list[frozenset[str]]] | None:
    set_lookup = set(sets)
    for group in SHORTHAND_GROUPS:
        if group.kind != "or":
            continue
        pivot = next(iter(sorted(group.items)))
        candidate_rems = [s - {pivot} for s in sets if pivot in s]
        matched_rems = [
            rem for rem in candidate_rems
            if not (rem & group.items) and all((rem | {item}) in set_lookup for item in group.items)
        ]
        if not matched_rems:
            continue
        matched_rems.sort(key=lambda s: (len(s), tuple(sorted(s))))
        covered = {rem | {item} for rem in matched_rems for item in group.items}
        rest = [s for s in sets if s not in covered]
        return group, matched_rems, rest
    return None


def _build_dnf_ast(sets: Sequence[frozenset[str]]) -> ReqNode:
    if not sets:
        return _ImpossibleNode()
    if any(not s for s in sets):
        return _EmptyNode()
    if len(sets) == 1:
        return _build_conjunction_ast(sets[0])
    common = frozenset.intersection(*sets)
    if common:
        return _make_and([_build_conjunction_ast(common), _build_dnf_ast([s - common for s in sets])])
    if all(len(s) == 1 for s in sets):
        return _collapse_or_group(frozenset().union(*sets))
    return _factor_disjunctive_ast(sets)


def _factor_disjunctive_ast(sets: Sequence[frozenset[str]]) -> ReqNode:
    shorthand_hit = _extract_shorthand_factor(sets)
    if shorthand_hit is not None and not shorthand_hit[2]:
        group, rems, _ = shorthand_hit
        return _make_and([_build_dnf_ast(rems), _ItemNode(group.name, is_shorthand=True)])
    factored = _best_cartesian_factor(sets)
    if factored is not None and not factored[2]:
        group_items, factors, _ = factored
        return _make_and([_collapse_or_group(frozenset(group_items)), _build_dnf_ast(factors)])
    if shorthand_hit is not None:
        group, rems, rest = shorthand_hit
        block = _make_and([_build_dnf_ast(rems), _ItemNode(group.name, is_shorthand=True)])
        return _make_or([block, _build_dnf_ast(rest)])
    if factored is not None:
        group_items, factors, rest = factored
        block = _make_and([_collapse_or_group(frozenset(group_items)), _build_dnf_ast(factors)])
        return _make_or([block, _build_dnf_ast(rest)])
    singleton_items = frozenset(next(iter(s)) for s in sets if len(s) == 1)
    compound_sets = sorted((s for s in sets if len(s) > 1), key=lambda s: (len(s), tuple(sorted(s))))
    branches: list[ReqNode] = []
    if singleton_items:
        branches.append(_collapse_or_group(singleton_items))
    branches.extend(_build_conjunction_ast(s) for s in compound_sets)
    return _make_or(branches)


def _render_inline(node: ReqNode, *, wrap_compound: bool = False) -> str:
    if isinstance(node, _EmptyNode):
        return "None"
    if isinstance(node, _ImpossibleNode):
        return "Unreachable"
    if isinstance(node, _ItemNode):
        return f"**{node.label}**" if node.is_shorthand else f"`{node.label}`"
    if isinstance(node, _OrGroupNode):
        joined = " or ".join(f"`{item}`" for item in node.items)
        return f"({joined})" if wrap_compound else joined
    if isinstance(node, _AndNode):
        expr = " + ".join(_render_inline(part, wrap_compound=True) for part in node.parts)
        return f"({expr})" if wrap_compound and len(node.parts) > 1 else expr
    expr = " or ".join(_render_inline(branch, wrap_compound=True) for branch in node.branches)
    return f"({expr})" if wrap_compound and len(node.branches) > 1 else expr


def _render_line_part(node: ReqNode) -> str:
    if isinstance(node, _OrGroupNode):
        return "One of: " + ", ".join(f"`{item}`" for item in node.items)
    if isinstance(node, _ItemNode):
        return f"**{node.label}**" if node.is_shorthand else f"`{node.label}`"
    return _render_inline(node, wrap_compound=True)


def _render_cell(node: ReqNode) -> str:
    if isinstance(node, (_EmptyNode, _ImpossibleNode, _ItemNode, _OrGroupNode)):
        return _render_line_part(node)
    if isinstance(node, _OrNode):
        return "<br>**— or —**<br>".join(_render_inline(branch) for branch in node.branches)
    if isinstance(node.parts[-1], _OrNode) and all(not isinstance(p, _OrNode) for p in node.parts[:-1]):
        prefix = "<br>".join(_render_line_part(p) for p in node.parts[:-1])
        suffix = "<br>**— or —**<br>".join(_render_inline(branch) for branch in node.parts[-1].branches)
        return f"{prefix}<br>**— plus either —**<br>{suffix}"
    return "<br>".join(_render_line_part(part) for part in node.parts)


def format_requirement_sets(sets: Sequence[frozenset[str]]) -> str:
    """Format one or more minimal sufficient item sets cleanly for Markdown cells."""
    return _render_cell(_build_dnf_ast(sets))


def split_common_area_keys(
    row: LocationRow,
) -> tuple[frozenset[str], tuple[frozenset[str], ...], tuple[frozenset[str], ...]]:
    """Extract Area Keys required by every route in both Standard and Advanced Logic."""
    all_sets = [*row.standard_sets, *row.advanced_sets]
    common = frozenset.intersection(*all_sets) if all_sets else frozenset[str]()
    area_keys = frozenset(item for item in common if item.endswith(" - Area Key"))
    if not area_keys:
        return area_keys, row.standard_sets, row.advanced_sets
    std_rest = tuple(frozenset(s - area_keys) for s in row.standard_sets)
    adv_rest = tuple(frozenset(s - area_keys) for s in row.advanced_sets)
    return area_keys, std_rest, adv_rest


def _format_area_keys(area_keys: frozenset[str]) -> str:
    if not area_keys:
        return "None"
    return "<br>".join(f"`{key.removesuffix(' - Area Key')}`" for key in sorted(area_keys))


def _render_table(rows: Iterable[LocationRow]) -> list[str]:
    lines = [
        "| Check | Area Key(s) | Standard Logic | Advanced Logic |",
        "| --- | --- | --- | --- |",
    ]
    for row in rows:
        link = f"[{row.name}]({row.wiki_url})"
        area_keys, std_sets, adv_sets = split_common_area_keys(row)
        area_text = _format_area_keys(area_keys)
        std_text = format_requirement_sets(std_sets)
        std_lookup = set(std_sets)
        adv_only = tuple(s for s in adv_sets if s not in std_lookup)
        adv_text = "*Same as Standard*" if not adv_only else format_requirement_sets(adv_only)
        lines.append(f"| {link} | {area_text} | {std_text} | {adv_text} |")
    return lines


def _render_legend_table() -> list[str]:
    lines = [
        "| Shorthand | Meaning |",
        "| --- | --- |",
    ]
    for group in SHORTHAND_GROUPS:
        lines.append(f"| **{group.name}** | {group.description} |")
    return lines


def render_doc(precollected: Sequence[str], rows: Sequence[LocationRow]) -> str:
    """Render the complete Markdown location-requirements page."""
    non_room = [row for row in rows if not row.is_room_sanity]
    room = [row for row in rows if row.is_room_sanity]
    pre_text = ", ".join(f"`{name}`" for name in precollected) if precollected else "None"
    lines = [
        "# Location Requirements Reference",
        "",
        "Item requirements to reach each location check from **Central Circle** under **Standard Logic** and "
        "**Advanced Logic**.",
        "",
        "Jump to: [Shorthand Legend](#shorthand-legend) · "
        "[Non-Room Sanity Checks](#non-room-sanity-checks) · "
        "[Room Sanity Checks](#room-sanity-checks)",
        "",
        "## Reading These Tables",
        "",
        "- **Assumed options:** All item-adding options are enabled (`ability_gating`, `area_keys`, "
        "`random_starting_mirror`, and `room_sanity`).",
        f"- **Starting inventory:** With `area_keys` enabled, players start with {pre_text}.",
        "- **Copy abilities & switches:** Enemy copy abilities use vanilla assignments "
        "(`ability_randomization_mode: none`), and in-world switches and levers are satisfied along the listed "
        "item routes.",
        "- **Columns:**",
        "  - **Area Key(s):** `<Area> - Area Key` items required by *every* route in both Standard and Advanced "
        "Logic (`None` if none is universally required; route-specific Area Keys appear inside individual routes).",
        "  - **Standard Logic:** Additional items required from Central Circle under Standard Logic, showing "
        "shortest (fewest-item) routes plus shortest bypasses for any non-mandatory Area Key. Lines "
        "stacked vertically in a cell are all required (`AND`), and **— or —** separates alternative routes.",
        "  - **Advanced Logic:** Only the additional (or shorter) routes unlocked by Advanced Logic without "
        "repeating Standard Logic routes (`*Same as Standard*` when none are added).",
        "",
        "## Shorthand Legend",
        "",
        *_render_legend_table(),
        "",
        "## Non-Room Sanity Checks",
        "",
        f"{len(non_room)} checks.",
        "",
        *_render_table(non_room),
        "",
        "## Room Sanity Checks",
        "",
        f"{len(room)} checks.",
        "",
        *_render_table(room),
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build player-facing location requirements Markdown doc.")
    parser.add_argument("--write", action="store_true", help="Write generated documentation to --output.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Target Markdown output path.")
    args = parser.parse_args(argv)
    precollected, rows = compute_location_rows()
    rendered = render_doc(precollected, rows)
    if args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {len(rows)} locations to {args.output}")
    else:
        print(rendered[:800])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
