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
        std_sets = minimal_sufficient_sets(std_solver, name, std_nec[name])
        _verify_minimal(std_solver, name, std_sets)

        adv_candidates = list(minimal_sufficient_sets(adv_solver, name, adv_nec[name]))
        for dropped in sorted(std_nec[name] - adv_nec[name]):
            adv_candidates.extend(
                minimal_sufficient_sets(adv_solver, name, adv_nec[name], forbidden=frozenset({dropped}))
            )
        adv_sets = _dedupe_sorted(adv_candidates)
        _verify_minimal(adv_solver, name, adv_sets)

        parent = std_solver.locs[name].parent_region
        if parent is None:
            raise AssertionError(f"Location {name!r} has no parent region")
        wiki_url = wikirby_url_for_location(parent.name, by_ap)
        rows.append(LocationRow(
            name=name,
            wiki_url=wiki_url,
            is_room_sanity=name in std_solver.room_sanity_names,
            standard_sets=std_sets,
            advanced_sets=adv_sets,
        ))
    return tuple(sorted(std_solver.precollected_names)), tuple(rows)


def _format_conjunction(items: Iterable[str]) -> str:
    sorted_items = sorted(items)
    if not sorted_items:
        return "None"
    return " + ".join(f"`{item}`" for item in sorted_items)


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


def _format_disjunction_terms(terms: Sequence[str], *, wrap_compound: bool = False) -> str:
    joined = " or ".join(terms)
    return f"({joined})" if wrap_compound and len(terms) > 1 else joined


def _factor_dnf(sets: Sequence[frozenset[str]], *, top_level: bool = False) -> str:
    if not sets:
        return "Unreachable"
    if any(not s for s in sets):
        return "None"
    if len(sets) == 1:
        expr = _format_conjunction(sets[0])
        return expr if top_level or len(sets[0]) == 1 else f"({expr})"
    common = frozenset.intersection(*sets)
    if common:
        inner = _factor_dnf([s - common for s in sets], top_level=False)
        expr = f"{_format_conjunction(common)} + {inner}"
        return expr if top_level else f"({expr})"
    factored = _best_cartesian_factor(sets)
    if factored is not None:
        group, factors, rest = factored
        left = _format_disjunction_terms([f"`{item}`" for item in group], wrap_compound=True)
        right = _factor_dnf(factors, top_level=False)
        block = f"{left} + {right}"
        if not rest:
            return block if top_level else f"({block})"
        rest_expr = _factor_dnf(rest, top_level=True)
        combined = f"({block}) or {rest_expr}"
        return combined if top_level else f"({combined})"
    terms = [f"({_format_conjunction(s)})" if len(s) > 1 else _format_conjunction(s) for s in sets]
    return _format_disjunction_terms(terms, wrap_compound=not top_level)


def format_requirement_sets(sets: Sequence[frozenset[str]]) -> str:
    """Format one or more minimal sufficient item sets compactly for Markdown."""
    return _factor_dnf(sets, top_level=True)


def _render_table(rows: Iterable[LocationRow]) -> list[str]:
    lines = [
        "| Check | Standard Logic | Advanced Logic |",
        "| --- | --- | --- |",
    ]
    for row in rows:
        link = f"[{row.name}]({row.wiki_url})"
        std_text = format_requirement_sets(row.standard_sets)
        adv_text = format_requirement_sets(row.advanced_sets)
        lines.append(f"| {link} | {std_text} | {adv_text} |")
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
        "## Assumed Options",
        "",
        "- All item-adding options are enabled: `ability_gating`, `area_keys`, `random_starting_mirror`, and "
        "`room_sanity`.",
        f"- Starting precollected item with `area_keys` enabled: {pre_text}.",
        "- Enemy copy abilities use vanilla assignments (`ability_randomization_mode: none`), with in-world switches "
        "and levers satisfied automatically along the listed item routes.",
        "- Each cell shows the shortest minimal item combination(s) required from Central Circle (and, under "
        "Advanced Logic, the shortest alternative routes that eliminate a Standard-required item). `None` means "
        "reachable with no additional items beyond starting inventory.",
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
