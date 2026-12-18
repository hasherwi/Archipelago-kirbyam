"""Ionium index compliance regression tests for Kirby & The Amazing Mirror."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import chain
from pathlib import Path
from typing import Any

import yaml

import worlds.AutoWorld
import worlds.generic.Rules
from BaseClasses import Entrance, Location, MultiWorld

from ..starting_mirror import STARTING_MIRROR_ITEM
from .support.integration_generation import generate_from_player_yamls

REPO_ROOT = Path(__file__).resolve().parents[3]
_ACCESS_RULE_ATTR = "_ionium_test_access_rule"
_INTERCEPT_MODULE = "_ionium_test_add_rule_intercept"
_EMPTY_CELL = object()


def _player_yaml(name: str, options: dict[str, Any]) -> str:
    return str(yaml.safe_dump(
        {
            "name": name,
            "game": "Kirby & The Amazing Mirror",
            "Kirby & The Amazing Mirror": options,
        },
        sort_keys=False,
    ))


def _cell_values(closure: tuple[Any, ...]) -> list[Any]:
    values: list[Any] = []
    for cell in closure:
        try:
            values.append(cell.cell_contents)
        except ValueError:
            values.append(_EMPTY_CELL)
    return values


class _RuleRecord:
    def __init__(self, spot: Location | Entrance, rule: Any, code: Any, closure: tuple[Any, ...]) -> None:
        self.spot = spot
        self.rule = rule
        self.code = code
        self.closure = closure
        self.initial = dict(zip(code.co_freevars, _cell_values(closure), strict=True))

    def verify_unchanged(self) -> None:
        current: dict[str, Any] = {}
        for name, value in zip(self.code.co_freevars, _cell_values(self.closure), strict=True):
            if self.initial.get(name) is _EMPTY_CELL and value is not _EMPTY_CELL:
                self.initial[name] = value
            current[name] = value
        assert current == self.initial, (
            f"Closure variable changed for rule on {self.spot}: "
            f"initial={self.initial!r}, current={current!r}"
        )


@contextmanager
def _capture_rule_closures() -> Iterator[Callable[[], tuple[int, dict[int, list[_RuleRecord]]]]]:
    """Install Ionium's rule closure tracker and guarantee full cleanup."""
    orig_loc_descriptor = Location.__dict__["access_rule"]
    orig_ent_descriptor = Entrance.__dict__["access_rule"]
    orig_loc_rule = Location.access_rule
    orig_ent_rule = Entrance.access_rule
    orig_add_rule_code = worlds.generic.Rules.add_rule.__code__
    records_by_spot: dict[int, list[_RuleRecord]] = {}
    inspected = 0

    def record_rule(spot: Location | Entrance, rule: Any) -> None:
        nonlocal inspected
        code = getattr(rule, "__code__", None)
        closure = getattr(rule, "__closure__", None)
        if code is None or not closure:
            return
        inspected += 1
        rec = _RuleRecord(spot, rule, code, closure)
        existing = records_by_spot.setdefault(id(spot), [])
        for prior in existing:
            prior.verify_unchanged()
        existing.append(rec)

    class _RuleDescriptor:
        def __get__(self, instance: Any, owner: Any = None) -> Any:
            if instance is None:
                return orig_loc_rule
            return getattr(instance, _ACCESS_RULE_ATTR)

        def __set__(self, instance: Any, value: Any) -> None:
            setattr(instance, _ACCESS_RULE_ATTR, value)
            record_rule(instance, value)

    def intercept_add_rule(spot: Any, rule: Any, combine: str = "and") -> None:
        old_rule = spot.access_rule
        if old_rule is Location.access_rule or old_rule is Entrance.access_rule:
            spot.access_rule = rule if combine == "and" else old_rule
        else:
            from _ionium_test_add_rule_intercept import (  # type: ignore[import-not-found]
                access_attr,
                record_cb,
            )

            if combine == "and":
                setattr(spot, access_attr, lambda state: rule(state) and old_rule(state))
            else:
                setattr(spot, access_attr, lambda state: rule(state) or old_rule(state))
            record_cb(spot, rule)

    intercept_mod = types.ModuleType(_INTERCEPT_MODULE)
    intercept_mod.access_attr = _ACCESS_RULE_ATTR  # type: ignore[attr-defined]
    intercept_mod.record_cb = record_rule  # type: ignore[attr-defined]
    sys.modules[_INTERCEPT_MODULE] = intercept_mod

    del Location.access_rule
    del Entrance.access_rule
    setattr(Location, _ACCESS_RULE_ATTR, staticmethod(orig_loc_rule))
    setattr(Entrance, _ACCESS_RULE_ATTR, staticmethod(orig_ent_rule))
    descriptor = _RuleDescriptor()
    Location.access_rule = descriptor  # type: ignore[assignment]
    Entrance.access_rule = descriptor  # type: ignore[assignment]
    worlds.generic.Rules.add_rule.__code__ = intercept_add_rule.__code__

    try:
        yield lambda: (inspected, records_by_spot)
    finally:
        worlds.generic.Rules.add_rule.__code__ = orig_add_rule_code
        Location.access_rule = orig_loc_descriptor
        Entrance.access_rule = orig_ent_descriptor
        if hasattr(Location, _ACCESS_RULE_ATTR):
            delattr(Location, _ACCESS_RULE_ATTR)
        if hasattr(Entrance, _ACCESS_RULE_ATTR):
            delattr(Entrance, _ACCESS_RULE_ATTR)
        sys.modules.pop(_INTERCEPT_MODULE, None)


def test_no_rule_variable_capture_issues(tmp_path: Path) -> None:
    """Verify no rule closures capture mutable loop variables across option profiles."""
    profiles: list[tuple[int, dict[str, Any]]] = [
        (12345, {
            "ability_randomization_mode": "off",
            "room_sanity": "true",
            "area_keys": "true",
            "enable_traps": "true",
            "trap_fill_percentage": 25,
        }),
        (12345, {
            "ability_randomization_mode": "shuffled",
            "ability_randomization_statues": "true",
            "random_starting_mirror": "true",
            "room_sanity": "true",
        }),
        (12345, {
            "ability_randomization_mode": "completely_random",
            "ability_randomization_statues": "true",
            "goal": "full_completion",
            "advanced_logic": "true",
        }),
        (67890, {
            "ability_randomization_mode": "shuffled",
            "goal": "defeat_area_boss",
            "require_dark_mind": "true",
            "configured_area_boss": "random",
        }),
        (4242, {
            "experimental_room_transition_randomization": "coupled",
            "experimental_room_transition_hub_mirrors": "true",
            "experimental_room_transition_bosses": "shuffle_bosses",
            "experimental_room_transition_warp_stars": "true",
            "experimental_room_transition_cannons": "true",
            "area_keys": "true",
        }),
    ]

    with _capture_rule_closures() as get_state:
        for idx, (seed, opts) in enumerate(profiles):
            case_dir = tmp_path / f"case_{idx}"
            case_dir.mkdir()
            mw = generate_from_player_yamls(case_dir, seed, _player_yaml("Kirby", opts))
            _, records_by_spot = get_state()
            for spot in chain(mw.get_locations(), mw.get_entrances()):
                for rec in records_by_spot.get(id(spot), ()):
                    rec.verify_unchanged()

        inspected, _ = get_state()
        assert inspected > 0


def _assert_bidirectional_references(multiworld: MultiWorld, stage: str) -> None:
    broken_locs = [
        (loc.name, loc.item.name, loc.item.location.name if loc.item.location else None)
        for loc in multiworld.get_locations()
        if loc.item is not None and loc.item.location is not loc
    ]
    assert not broken_locs, f"Broken location->item references after {stage}: {broken_locs}"

    all_items = chain(
        multiworld.itempool,
        (loc.item for loc in multiworld.get_filled_locations() if loc.item is not None),
        chain.from_iterable(multiworld.precollected_items.values()),
    )
    seen_ids: set[int] = set()
    broken_items = []
    for item in all_items:
        if id(item) in seen_ids:
            continue
        seen_ids.add(id(item))
        if item.location is not None and item.location.item is not item:
            broken_items.append((item.name, item.location.name, item.location.item))
    assert not broken_items, f"Broken item->location references after {stage}: {broken_items}"


def test_item_location_references_match_every_stage(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify item.location and location.item match after every AutoWorld stage."""
    observed_stages: list[str] = []
    original_call_all = worlds.AutoWorld.call_all

    def checked_call_all(multiworld: MultiWorld, method_name: str, *args: Any) -> None:
        original_call_all(multiworld, method_name, *args)
        observed_stages.append(method_name)
        _assert_bidirectional_references(multiworld, method_name)

    monkeypatch.setattr(worlds.AutoWorld, "call_all", checked_call_all)

    cases: list[tuple[int, dict[str, Any]]] = [
        (12345, {"shards": "vanilla", "area_keys": "true", "random_starting_mirror": "false"}),
        (526, {"random_starting_mirror": "true", "area_keys": "true", "room_sanity": "true"}),
        (526, {
            "random_starting_mirror": "true",
            "area_keys": "true",
            "room_sanity": "true",
            "ability_gating": "false",
            "plando_items": [
                {
                    "item": STARTING_MIRROR_ITEM,
                    "location": "Rainbow Route - Central Circle",
                    "force": True,
                },
            ],
        }),
        (4242, {
            "experimental_room_transition_randomization": "coupled",
            "experimental_room_transition_hub_mirrors": "true",
            "experimental_room_transition_bosses": "shuffle_bosses",
            "experimental_room_transition_warp_stars": "true",
            "experimental_room_transition_cannons": "true",
            "area_keys": "true",
        }),
    ]

    for idx, (seed, opts) in enumerate(cases):
        observed_stages.clear()
        case_dir = tmp_path / f"refs_{idx}"
        case_dir.mkdir()
        mw = generate_from_player_yamls(case_dir, seed, _player_yaml("Kirby", opts))
        _assert_bidirectional_references(mw, "post_output")
        for expected in (
            "create_regions",
            "create_items",
            "set_rules",
            "generate_basic",
            "pre_fill",
            "post_fill",
            "pre_output",
            "modify_multidata",
        ):
            assert expected in observed_stages


def test_generate_output_does_not_change_placements(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify pre_output and generate_output never alter locations or placed items."""
    observed_output_calls: list[str] = []
    original_call_single = worlds.AutoWorld.call_single
    original_call_stage = worlds.AutoWorld.call_stage

    def snapshot(multiworld: MultiWorld) -> dict[tuple[int, str], tuple[str, int] | None]:
        return {
            (loc.player, loc.name): (loc.item.name, loc.item.player) if loc.item else None
            for loc in multiworld.get_locations()
        }

    def checked_call_single(multiworld: MultiWorld, method_name: str, player: int, *args: Any) -> Any:
        if method_name == "generate_output":
            before = snapshot(multiworld)
            result = original_call_single(multiworld, method_name, player, *args)
            after = snapshot(multiworld)
            assert after == before, f"Placements mutated during generate_output for player {player}"
            observed_output_calls.append(f"single:{method_name}:{player}")
            return result
        return original_call_single(multiworld, method_name, player, *args)

    def checked_call_stage(multiworld: MultiWorld, method_name: str, *args: Any) -> Any:
        if method_name in ("pre_output", "generate_output"):
            before = snapshot(multiworld)
            result = original_call_stage(multiworld, method_name, *args)
            after = snapshot(multiworld)
            assert after == before, f"Placements mutated during stage_{method_name}"
            observed_output_calls.append(f"stage:{method_name}")
            return result
        return original_call_stage(multiworld, method_name, *args)

    monkeypatch.setattr(worlds.AutoWorld, "call_single", checked_call_single)
    monkeypatch.setattr(worlds.AutoWorld, "call_stage", checked_call_stage)

    run_dir = tmp_path / "output_check"
    run_dir.mkdir()
    generate_from_player_yamls(
        run_dir,
        12345,
        _player_yaml("Kirby", {"ability_randomization_mode": "shuffled", "room_sanity": "true"}),
    )

    assert "stage:pre_output" in observed_output_calls
    assert "single:generate_output:1" in observed_output_calls
    zips = list((run_dir / "output").glob("*.zip"))
    assert len(zips) == 1


_DETERMINISM_PROBE = """
import hashlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml

from worlds.kirbyam.test.support.integration_generation import generate_from_player_yamls


def _serialize_item(item):
    return {
        "name": item.name,
        "player": item.player,
        "code": item.code,
        "classification": int(item.classification),
    }


def _yaml_doc(name, options):
    return yaml.safe_dump(
        {"name": name, "game": "Kirby & The Amazing Mirror", "Kirby & The Amazing Mirror": options},
        sort_keys=False,
    )


cases = [
    (12345, [{
        "ability_randomization_mode": "shuffled",
        "ability_randomization_statues": "true",
        "random_starting_mirror": "true",
        "random_starting_abilities": 3,
        "room_sanity": "true",
        "area_keys": "true",
        "enable_traps": "true",
        "trap_fill_percentage": 25,
    }]),
    (67890, [{
        "ability_randomization_mode": "completely_random",
        "ability_randomization_statues": "true",
        "ability_randomization_passive_enemies": "true",
        "goal": "defeat_area_boss",
        "require_dark_mind": "true",
        "configured_area_boss": "random",
        "starting_kirby_color": "random",
        "advanced_logic": "true",
    }]),
    (12345, [
        {
            "ability_randomization_mode": "off",
            "ability_gating": "true",
            "item_links": [{
                "name": "SharedAbilities",
                "item_pool": ["Stone Ability"],
                "replacement_item": "Small Food",
            }],
        },
        {
            "ability_randomization_mode": "completely_random",
            "ability_gating": "true",
            "item_links": [{
                "name": "SharedAbilities",
                "item_pool": ["Stone Ability"],
                "replacement_item": "Small Food",
            }],
        },
    ]),
    (4242, [{
        "experimental_room_transition_randomization": "coupled",
        "experimental_room_transition_hub_mirrors": "true",
        "experimental_room_transition_bosses": "shuffle_bosses",
        "experimental_room_transition_warp_stars": "true",
        "experimental_room_transition_cannons": "true",
        "area_keys": "true",
    }]),
]

results = []
for idx, (seed, players) in enumerate(cases):
    yamls = [_yaml_doc(f"KirbyP{slot}", opts) for slot, opts in enumerate(players, 1)]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        mw = generate_from_player_yamls(tmp_path, seed, *yamls)
        options_out = {}
        for player in mw.player_ids:
            world = mw.worlds[player]
            options_out[str(player)] = {
                key: getattr(world.options, key).current_option_name
                for key in world.options_dataclass.type_hints
            }
        patch_hashes = {}
        for zpath in sorted((tmp_path / "output").glob("*.zip")):
            with zipfile.ZipFile(zpath) as zf:
                for member in sorted(zf.namelist()):
                    if member.endswith(".apkirbyam"):
                        with zipfile.ZipFile(io.BytesIO(zf.read(member))) as pf:
                            patch_hashes[member] = {
                                pmem: hashlib.sha256(pf.read(pmem)).hexdigest()
                                for pmem in sorted(pf.namelist())
                            }
        results.append({
            "case": idx,
            "options": options_out,
            "itempool": [_serialize_item(item) for item in mw.itempool],
            "precollected": {
                str(p): [_serialize_item(item) for item in items]
                for p, items in sorted(mw.precollected_items.items())
            },
            "regions": {
                str(p): [
                    [reg.name, [loc.name for loc in reg.locations]]
                    for reg in mw.regions.region_cache[p].values()
                ]
                for p in sorted(mw.regions.region_cache)
            },
            "entrances": {
                str(p): [
                    [
                        ent.name,
                        ent.parent_region.name if ent.parent_region else None,
                        ent.connected_region.name if ent.connected_region else None,
                    ]
                    for ent in mw.regions.entrance_cache[p].values()
                ]
                for p in sorted(mw.regions.entrance_cache)
            },
            "locations": {
                str(p): [
                    [
                        loc.name,
                        loc.address,
                        int(loc.progress_type),
                        _serialize_item(loc.item) if loc.item else None,
                    ]
                    for loc in mw.regions.location_cache[p].values()
                ]
                for p in sorted(mw.regions.location_cache)
            },
            "auth": {
                str(p): mw.worlds[p].auth.hex()
                for p in mw.player_ids
                if hasattr(mw.worlds[p], "auth")
            },
            "slot_data": {
                str(p): mw.worlds[p].fill_slot_data()
                for p in mw.player_ids
                if hasattr(mw.worlds[p], "fill_slot_data")
            },
            "patch_hashes": patch_hashes,
        })

print("PROBE_JSON:" + json.dumps(results, sort_keys=True))
"""


def test_generation_is_deterministic_across_hash_seeds(tmp_path: Path) -> None:
    """Verify multiworld generation and patch outputs are identical across PYTHONHASHSEEDs."""
    probe_script = tmp_path / "determinism_probe.py"
    probe_script.write_text(_DETERMINISM_PROBE, encoding="utf-8")

    processes: list[tuple[str, subprocess.Popen[str], Path, Path]] = []
    for hash_seed in ("1", "999999"):
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = hash_seed
        env["SKIP_REQUIREMENTS_UPDATE"] = "1"
        existing_pypath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pypath}" if existing_pypath else str(REPO_ROOT)
        stdout_path = tmp_path / f"stdout_{hash_seed}.log"
        stderr_path = tmp_path / f"stderr_{hash_seed}.log"
        with (
            stdout_path.open("w", encoding="utf-8") as stdout_handle,
            stderr_path.open("w", encoding="utf-8") as stderr_handle,
        ):
            proc = subprocess.Popen(
                [sys.executable, str(probe_script)],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=stdout_handle,
                stderr=stderr_handle,
                text=True,
            )
        processes.append((hash_seed, proc, stdout_path, stderr_path))

    payloads: list[str] = []
    for hash_seed, proc, stdout_path, stderr_path in processes:
        returncode = proc.wait()
        assert returncode == 0, (
            f"PYTHONHASHSEED={hash_seed} failed:\n{stderr_path.read_text(encoding='utf-8')}"
        )
        stdout = stdout_path.read_text(encoding="utf-8")
        lines = [line for line in stdout.splitlines() if line.startswith("PROBE_JSON:")]
        assert len(lines) == 1, f"Missing PROBE_JSON line:\n{stdout}"
        payloads.append(lines[0][len("PROBE_JSON:"):])

    cases_a = json.loads(payloads[0])
    cases_b = json.loads(payloads[1])
    if len(cases_a) != len(cases_b):
        raise AssertionError(f"Case count mismatch: {len(cases_a)} vs {len(cases_b)}")
    for c1, c2 in zip(cases_a, cases_b, strict=True):
        for key in (
            "options",
            "itempool",
            "precollected",
            "regions",
            "entrances",
            "locations",
            "auth",
            "slot_data",
            "patch_hashes",
        ):
            if c1[key] != c2[key]:
                raise AssertionError(f"Determinism mismatch in case {c1['case']} field {key!r}")
