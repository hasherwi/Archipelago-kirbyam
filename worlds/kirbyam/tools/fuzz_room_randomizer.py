#!/usr/bin/env python3
"""Massive multi-worker logic fuzzer for KirbyAM Room Transition Randomization.

Runs end-to-end Archipelago generation, restrictive item fill, spoiler & slot_data
export, and seven deep logic/consistency oracles across hundreds of stratified seeds
and edge-case configurations using isolated worker processes.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, TimeoutError as FutureTimeoutError, as_completed
import gc
import io
import json
import logging
import os
from pathlib import Path
import random
import statistics
import sys
import time
import traceback
from typing import Any
from unittest.mock import patch


def _ensure_kirbyam_import_env() -> None:
    """Configure Archipelago imports so workers load only ``kirbyam`` cleanly."""
    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    import unittest  # noqa: F401 - activates AP_TEST_WORLDS filtering in worlds/__init__.py

    os.environ["AP_TEST_WORLDS"] = "kirbyam"
    import ModuleUpdate

    ModuleUpdate.update_ran = True
    logging.disable(logging.CRITICAL)


_WORKER_INITIALIZED = False


def _init_worker() -> None:
    """Pre-import KirbyAM world modules and portal tables once per worker process."""
    global _WORKER_INITIALIZED
    if _WORKER_INITIALIZED:
        return
    _ensure_kirbyam_import_env()
    # Warm-load KirbyAM modules once per worker process
    from worlds.kirbyam import KirbyAmWorld  # noqa: F401
    from worlds.kirbyam.room_randomizer import load_transition_portals  # noqa: F401

    load_transition_portals()
    _WORKER_INITIALIZED = True


_GOALS = (0, 1, 2, 4, 5, 6)
_BOSS_MODES = (0, 1, 2)
_ER_MODES = (1, 2)  # coupled, uncoupled
_NO_ABILITY_WEIGHTS = (0, 25, 55, 85, 99, 100)


def _is_expected_unsupported_combo(opts: dict[str, Any]) -> bool:
    """Return True if ``opts`` hits an intentionally rejected option combination."""
    return (
        int(opts.get("goal", 0)) == 5
        and int(opts.get("ability_randomization_mode", 0)) == 2
        and int(opts.get("ability_randomization_no_ability_weight", 55)) == 100
    )


def _catalog_pools() -> dict[str, list[str]]:
    """Return categorized KirbyAM item name pools for start-inventory fuzz cases."""
    _ensure_kirbyam_import_env()
    from worlds.kirbyam.copy_room_protocol import COPY_ROOM_ITEM_LABEL
    from worlds.kirbyam.data import LocationCategory, data as kirby_data
    from worlds.kirbyam.phone_protocol import PHONE_ITEM_LABEL
    from worlds.kirbyam.starting_mirror import TUTORIAL_WORLD_MAP_NAME

    physical_locs: list[str] = []
    non_tutorial_locs: list[str] = []
    for key, loc in sorted(kirby_data.locations.items()):
        if key == "GOAL_HIDDEN_AREA_BOSS":
            continue
        if loc.category in (LocationCategory.GOAL, LocationCategory.AREA_VISIT):
            continue
        if loc.category == LocationCategory.MINOR_CHEST and loc.source_rom_offset is None:
            continue
        physical_locs.append(loc.label)
        if loc.label != TUTORIAL_WORLD_MAP_NAME:
            non_tutorial_locs.append(loc.label)

    area_keys = sorted(it.label for it in kirby_data.items.values() if it.label.endswith(" - Area Key"))
    hub_conns = sorted(it.label for it in kirby_data.items.values() if it.label.endswith(" - Hub Connection"))
    abilities = sorted(it.label for it in kirby_data.items.values() if it.label.endswith(" Ability"))
    shards = sorted(it.label for it in kirby_data.items.values() if it.label.endswith(" - Mirror Shard"))
    levers = sorted(it.label for it in kirby_data.items.values() if it.label.endswith(" - Lever Wall"))
    return {
        "physical_locs": physical_locs,
        "non_tutorial_locs": non_tutorial_locs,
        "area_keys": area_keys,
        "hub_conns": hub_conns,
        "abilities": abilities,
        "shards": shards,
        "levers": levers,
        "special": [COPY_ROOM_ITEM_LABEL, PHONE_ITEM_LABEL],
    }


def _sample_random_options(rng: random.Random, *, force_avoid_unsupported: bool = True) -> dict[str, Any]:
    """Sample a randomized KirbyAM option dictionary covering ER and core logic modes."""
    goal = rng.choice(_GOALS)
    min_hp = rng.randint(1, 10)
    max_hp = rng.randint(min_hp, 10)
    ab_mode = rng.choice((0, 1, 2))
    weight = rng.choice(_NO_ABILITY_WEIGHTS)
    if force_avoid_unsupported and goal == 5 and ab_mode == 2 and weight == 100:
        weight = 99

    ab_gating = rng.choice((False, True))
    enable_traps = rng.choice((False, True))
    opts: dict[str, Any] = {
        "experimental_room_transition_randomization": rng.choice(_ER_MODES),
        "experimental_room_transition_hub_mirrors": rng.choice((False, True)),
        "experimental_room_transition_bosses": rng.choice(_BOSS_MODES),
        "experimental_room_transition_warp_stars": rng.choice((False, True)),
        "experimental_room_transition_cannons": rng.choice((False, True)),
        "goal": goal,
        "require_dark_mind": rng.choice((False, True)),
        "configured_area_boss": rng.randint(0, 7),
        "required_area_bosses": rng.randint(1, 8),
        "required_goal_rooms": rng.randint(1, 16),
        "shards": rng.choice((0, 2)),
        "area_keys": rng.choice((False, True)),
        "random_starting_mirror": rng.choice((False, True)),
        "room_sanity": rng.choice((False, True)),
        "ability_gating": ab_gating,
        "advanced_logic": rng.choice((False, True)),
        "retain_ability_on_hit": rng.choice((False, True)),
        "start_with_all_maps": rng.choice((False, True)),
        "ability_randomization_mode": ab_mode,
        "ability_randomization_boss_spawns": rng.choice((False, True)),
        "ability_randomization_minibosses": rng.choice((False, True)),
        "ability_randomization_passive_enemies": rng.choice((False, True)),
        "ability_randomization_statues": rng.choice((False, True)),
        "ability_randomization_no_ability_weight": weight,
        "random_starting_abilities": rng.randint(0, 4) if ab_gating else 0,
        "accessibility": "minimal" if rng.random() < 0.15 else "full",
        "enable_traps": enable_traps,
        "trap_fill_percentage": rng.choice((0, 25, 100)) if enable_traps else 25,
        "minimum_health": min_hp,
        "maximum_health": max_hp,
    }
    return opts


def build_campaign(preset: str) -> list[dict[str, Any]]:
    """Build deterministic stratified fuzzing cases for ``calibration`` or ``massive``."""
    pools = _catalog_pools()
    rng = random.Random(20261217)
    cases: list[dict[str, Any]] = []

    if preset == "calibration":
        # 30 representative cases spanning A, B1..B5, and C
        for idx in range(12):
            opts = _sample_random_options(rng)
            cases.append({
                "id": f"cal-A-{idx:02d}",
                "suite": "A_random",
                "seed": 100000 + idx,
                "players": [opts],
                "check_ut": (idx % 2 == 0),
                "check_determinism": False,
                "expect_unsupported": False,
            })
        # B1 exclude_locations
        for idx in range(4):
            opts = _sample_random_options(rng)
            opts["accessibility"] = "full" if idx < 3 else "minimal"
            opts["exclude_locations"] = rng.sample(pools["non_tutorial_locs"], k=rng.randint(5, 18))
            cases.append({
                "id": f"cal-B1-{idx:02d}",
                "suite": "B1_exclude_locations",
                "seed": 110000 + idx,
                "players": [opts],
                "check_ut": True,
                "check_determinism": False,
                "expect_unsupported": False,
            })
        # B2 start_inventory
        for idx in range(4):
            opts = _sample_random_options(rng)
            inv: dict[str, int] = {}
            for item in rng.sample(pools["area_keys"], k=rng.randint(1, 3)):
                inv[item] = 1
            for item in rng.sample(pools["hub_conns"], k=rng.randint(1, 3)):
                inv[item] = 1
            for item in rng.sample(pools["abilities"], k=rng.randint(1, 3)):
                inv[item] = 1
            if rng.random() < 0.5:
                inv[pools["special"][0]] = 1
            opts["start_inventory"] = inv
            cases.append({
                "id": f"cal-B2-{idx:02d}",
                "suite": "B2_start_inventory",
                "seed": 120000 + idx,
                "players": [opts],
                "check_ut": True,
                "check_determinism": False,
                "expect_unsupported": False,
            })
        # B3 ability starvation (incl 1 expected OptionError)
        for idx in range(4):
            opts = _sample_random_options(rng, force_avoid_unsupported=False)
            opts["ability_gating"] = True
            opts["ability_randomization_passive_enemies"] = False
            opts["ability_randomization_minibosses"] = False
            opts["ability_randomization_boss_spawns"] = False
            if idx == 3:
                opts["goal"] = 5
                opts["ability_randomization_mode"] = 2
                opts["ability_randomization_no_ability_weight"] = 100
            else:
                opts["ability_randomization_mode"] = rng.choice((1, 2))
                opts["ability_randomization_no_ability_weight"] = (
                    99 if (opts["goal"] == 5 and opts["ability_randomization_mode"] == 2) else 100
                )
            cases.append({
                "id": f"cal-B3-{idx:02d}",
                "suite": "B3_starvation",
                "seed": 130000 + idx,
                "players": [opts],
                "check_ut": True,
                "check_determinism": False,
                "expect_unsupported": _is_expected_unsupported_combo(opts),
            })
        # B4 boss/shard corners
        for idx in range(2):
            opts = _sample_random_options(rng)
            opts["shards"] = 0
            opts["experimental_room_transition_bosses"] = 2 if idx == 0 else 1
            opts["experimental_room_transition_hub_mirrors"] = True
            opts["goal"] = 4 if idx == 0 else 2
            opts["required_area_bosses"] = 8
            cases.append({
                "id": f"cal-B4-{idx:02d}",
                "suite": "B4_boss_corners",
                "seed": 140000 + idx,
                "players": [opts],
                "check_ut": True,
                "check_determinism": False,
                "expect_unsupported": False,
            })
        # B5 multiworld
        for idx in range(2):
            p1 = _sample_random_options(rng)
            p2 = _sample_random_options(rng)
            p1["experimental_room_transition_randomization"] = 1
            p2["experimental_room_transition_randomization"] = 2 if idx == 0 else 0
            cases.append({
                "id": f"cal-B5-{idx:02d}",
                "suite": "B5_multiworld",
                "seed": 150000 + idx,
                "players": [p1, p2],
                "check_ut": True,
                "check_determinism": False,
                "expect_unsupported": False,
            })
        # C determinism
        for idx in range(2):
            opts = _sample_random_options(rng)
            cases.append({
                "id": f"cal-C-{idx:02d}",
                "suite": "C_determinism",
                "seed": 160000 + idx,
                "players": [opts],
                "check_ut": True,
                "check_determinism": True,
                "expect_unsupported": False,
            })
        return cases

    if preset != "massive":
        raise ValueError(f"Unknown preset {preset!r}")

    # Suite A: 500 broad random single-player seeds
    for idx in range(500):
        opts = _sample_random_options(rng)
        cases.append({
            "id": f"A-{idx:03d}",
            "suite": "A_random",
            "seed": 100000 + idx,
            "players": [opts],
            "check_ut": (idx % 4 == 0),
            "check_determinism": False,
            "expect_unsupported": False,
        })

    # Suite B1: 30 exclude_locations stress seeds
    for idx in range(30):
        opts = _sample_random_options(rng)
        opts["accessibility"] = "minimal" if idx % 4 == 3 else "full"
        opts["exclude_locations"] = rng.sample(pools["non_tutorial_locs"], k=rng.randint(5, 25))
        cases.append({
            "id": f"B1-{idx:02d}",
            "suite": "B1_exclude_locations",
            "seed": 210000 + idx,
            "players": [opts],
            "check_ut": True,
            "check_determinism": False,
            "expect_unsupported": False,
        })

    # Suite B2: 25 start_inventory stress seeds
    for idx in range(25):
        opts = _sample_random_options(rng)
        inv: dict[str, int] = {}
        for item in rng.sample(pools["area_keys"], k=rng.randint(1, 5)):
            inv[item] = 1
        for item in rng.sample(pools["hub_conns"], k=rng.randint(1, 5)):
            inv[item] = 1
        for item in rng.sample(pools["abilities"], k=rng.randint(1, 6)):
            inv[item] = 1
        for item in rng.sample(pools["shards"], k=rng.randint(0, 3)):
            inv[item] = 1
        for item in rng.sample(pools["levers"], k=rng.randint(0, 2)):
            inv[item] = 1
        for item in pools["special"]:
            if rng.random() < 0.5:
                inv[item] = 1
        opts["start_inventory"] = inv
        cases.append({
            "id": f"B2-{idx:02d}",
            "suite": "B2_start_inventory",
            "seed": 220000 + idx,
            "players": [opts],
            "check_ut": True,
            "check_determinism": False,
            "expect_unsupported": False,
        })

    # Suite B3: 25 extreme ability starvation + ER seeds (including 5 expected OptionError rejections)
    for idx in range(25):
        opts = _sample_random_options(rng, force_avoid_unsupported=False)
        opts["ability_gating"] = True
        opts["room_sanity"] = True
        opts["ability_randomization_passive_enemies"] = False
        opts["ability_randomization_minibosses"] = False
        opts["ability_randomization_boss_spawns"] = False
        if idx < 5:
            opts["goal"] = 5
            opts["ability_randomization_mode"] = 2
            opts["ability_randomization_no_ability_weight"] = 100
        else:
            opts["ability_randomization_mode"] = rng.choice((1, 2))
            opts["goal"] = rng.choice((0, 5, 6))
            opts["ability_randomization_no_ability_weight"] = (
                99 if (opts["goal"] == 5 and opts["ability_randomization_mode"] == 2) else rng.choice((99, 100))
            )
        cases.append({
            "id": f"B3-{idx:02d}",
            "suite": "B3_starvation",
            "seed": 230000 + idx,
            "players": [opts],
            "check_ut": True,
            "check_determinism": False,
            "expect_unsupported": _is_expected_unsupported_combo(opts),
        })

    # Suite B4: 20 boss-pool & hard-lock corner seeds
    for idx in range(20):
        opts = _sample_random_options(rng)
        opts["shards"] = 0
        opts["experimental_room_transition_hub_mirrors"] = True
        opts["experimental_room_transition_bosses"] = 1 if idx % 2 == 0 else 2
        opts["goal"] = (2, 4, 1, 0)[idx % 4]
        opts["require_dark_mind"] = bool(idx % 3)
        opts["required_area_bosses"] = 8 if opts["goal"] == 4 else rng.randint(1, 8)
        opts["area_keys"] = bool(idx % 2 == 0)
        opts["random_starting_mirror"] = bool((idx // 2) % 2 == 0)
        cases.append({
            "id": f"B4-{idx:02d}",
            "suite": "B4_boss_corners",
            "seed": 240000 + idx,
            "players": [opts],
            "check_ut": True,
            "check_determinism": False,
            "expect_unsupported": False,
        })

    # Suite B5: 20 mixed-mode 2-player & 3-player Multiworlds
    for idx in range(20):
        n_players = 2 if idx < 12 else 3
        p_list: list[dict[str, Any]] = []
        mode_patterns = ((1, 2), (1, 0), (2, 0), (1, 2, 0))
        pat = mode_patterns[idx % len(mode_patterns)]
        for p_idx in range(n_players):
            po = _sample_random_options(rng)
            po["experimental_room_transition_randomization"] = pat[p_idx % len(pat)]
            p_list.append(po)
        cases.append({
            "id": f"B5-{idx:02d}",
            "suite": f"B5_multiworld_{n_players}p",
            "seed": 250000 + idx,
            "players": p_list,
            "check_ut": True,
            "check_determinism": False,
            "expect_unsupported": False,
        })

    # Suite C: 20 determinism re-gen verification seeds
    for idx in range(20):
        opts = _sample_random_options(rng)
        opts["experimental_room_transition_hub_mirrors"] = bool(idx % 2)
        opts["experimental_room_transition_bosses"] = idx % 3
        opts["ability_randomization_mode"] = idx % 3
        cases.append({
            "id": f"C-{idx:02d}",
            "suite": "C_determinism",
            "seed": 260000 + idx,
            "players": [opts],
            "check_ut": True,
            "check_determinism": True,
            "expect_unsupported": False,
        })

    return cases


def _world_topology(mw: Any, player: int) -> list[tuple[str, str | None]]:
    """Return sorted ``(exit_name, connected_region_name)`` pairs for ``player``."""
    return sorted(
        (ex.name, ex.connected_region.name if ex.connected_region else None)
        for reg in mw.get_regions(player)
        for ex in reg.exits
    )


def _setup_multiworld_with_start_inventory(
    world_classes: list[type[Any]],
    *,
    seed: int,
    options: list[dict[str, Any]],
) -> Any:
    """Create a multiworld at ``seed``, push configured start inventory, and finish generation."""
    from Options import StartInventoryPool
    from test.general import gen_steps, setup_multiworld
    from worlds.AutoWorld import call_all

    mw = setup_multiworld(world_classes, steps=("generate_early",), seed=seed, options=options)
    for player in mw.player_ids:
        world = mw.worlds[player]
        for item_name, count in world.options.start_inventory.value.items():
            for _ in range(count):
                mw.push_precollected(mw.create_item(item_name, player))
        for item_name, count in getattr(
            world.options, "start_inventory_from_pool", StartInventoryPool({})
        ).value.items():
            for _ in range(count):
                mw.push_precollected(mw.create_item(item_name, player))
    for step in gen_steps[1:]:
        call_all(mw, step)
    return mw


def _check_oracles(case: dict[str, Any]) -> dict[str, Any]:
    """Execute one fuzz case and validate all 7 logic/consistency oracles."""
    _init_worker()
    from BaseClasses import CollectionState
    from Fill import distribute_items_restrictive
    from Options import Accessibility, OptionError
    from test.general import gen_steps, setup_multiworld
    from worlds.AutoWorld import call_all
    from worlds.kirbyam import KirbyAmWorld
    from worlds.kirbyam.area_keys import FORCED_ROUTE_KEYS, area_key_entrance_area_ids_for_world
    from worlds.kirbyam.data import format_entrance_key, format_region_label
    from worlds.kirbyam.dynamic_traversal import region_native_room_map
    from worlds.kirbyam.options import RoomTransitionBosses
    from worlds.kirbyam.room_randomizer import (
        ALWAYS_FIXED_MECHANISMS,
        _portal_pool_spec,
        load_transition_portals,
        portal_arrival_region,
        portal_entrance_name,
        portals_by_id,
        verify_post_er_graph,
    )
    from worlds.kirbyam.room_transition_rom import AP_ROOM_RANDO_MAX_CANNON_OVERRIDES, pack_room_rando_config
    from worlds.kirbyam.starting_mirror import TUTORIAL_WORLD_MAP_NAME
    from worlds.kirbyam.tracker import validate_tracker_data

    seed = int(case["seed"])
    players_opts: list[dict[str, Any]] = case["players"]
    world_classes = [KirbyAmWorld] * len(players_opts)
    t_start = time.perf_counter()

    try:
        mw = _setup_multiworld_with_start_inventory(world_classes, seed=seed, options=players_opts)
        distribute_items_restrictive(mw)
        call_all(mw, "post_fill")
    except OptionError as exc:
        elapsed = time.perf_counter() - t_start
        if case.get("expect_unsupported") and getattr(exc, "_kirby_unsupported_options", False) is True:
            return {
                "id": case["id"],
                "suite": case["suite"],
                "seed": seed,
                "status": "PASS_EXPECTED_REJECT",
                "elapsed_s": round(elapsed, 3),
                "players": len(players_opts),
                "options": players_opts,
            }
        return {
            "id": case["id"],
            "suite": case["suite"],
            "seed": seed,
            "status": "FAIL",
            "oracle": "O1_generation_option_error",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "elapsed_s": round(elapsed, 3),
            "options": players_opts,
        }
    except Exception as exc:
        elapsed = time.perf_counter() - t_start
        return {
            "id": case["id"],
            "suite": case["suite"],
            "seed": seed,
            "status": "FAIL",
            "oracle": "O1_generation_or_fill",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "elapsed_s": round(elapsed, 3),
            "options": players_opts,
        }

    if case.get("expect_unsupported"):
        return {
            "id": case["id"],
            "suite": case["suite"],
            "seed": seed,
            "status": "FAIL",
            "oracle": "O1_expected_unsupported_rejection_missing",
            "error": "Expected _kirby_unsupported_options OptionError, but generation succeeded",
            "elapsed_s": round(time.perf_counter() - t_start, 3),
            "options": players_opts,
        }

    t_gen_fill = time.perf_counter() - t_start

    try:
        # Oracle 1b: slot_data JSON serialization & spoiler generation
        slots_by_player: dict[int, dict[str, Any]] = {}
        spoiler_buf = io.StringIO()
        for p in mw.player_ids:
            w = mw.worlds[p]
            raw_slot = w.fill_slot_data()
            slots_by_player[p] = json.loads(json.dumps(raw_slot))
            w.write_spoiler(spoiler_buf)
        spoiler_text = spoiler_buf.getvalue()
        for p in mw.player_ids:
            if mw.worlds[p].room_transition_plan is not None and "[P_" not in spoiler_text:
                raise AssertionError(f"Spoiler missing portal assignments for P{p}")

        # Oracle 2: Iterative sphere-by-sphere playthrough, accessibility & strict monotonicity
        state = CollectionState(mw)
        collected_locs: set[Any] = set()
        prev_locs: dict[int, set[str]] = {p: set() for p in mw.player_ids}
        prev_regs: dict[int, set[str]] = {p: set() for p in mw.player_ids}
        player_sphere_items: dict[int, list[list[str]]] = {p: [[]] for p in mw.player_ids}

        spheres = 0
        while True:
            for p in mw.player_ids:
                state.update_reachable_regions(p)
            cur_locs_by_p: dict[int, set[str]] = {p: set() for p in mw.player_ids}
            cur_regs_by_p: dict[int, set[str]] = {p: set() for p in mw.player_ids}
            for p in mw.player_ids:
                cur_regs_by_p[p] = {r.name for r in state.reachable_regions[p]}
                for loc in mw.get_locations(p):
                    if loc.can_reach(state):
                        cur_locs_by_p[p].add(loc.name)

                if not (prev_locs[p] <= cur_locs_by_p[p]):
                    lost = sorted(prev_locs[p] - cur_locs_by_p[p])[:5]
                    raise AssertionError(
                        f"Non-monotonic location reachability for P{p} at sphere {spheres}: lost {lost}"
                    )
                if not (prev_regs[p] <= cur_regs_by_p[p]):
                    lost_r = sorted(prev_regs[p] - cur_regs_by_p[p])[:5]
                    raise AssertionError(
                        f"Non-monotonic region reachability for P{p} at sphere {spheres}: lost {lost_r}"
                    )
                prev_locs[p] = cur_locs_by_p[p]
                prev_regs[p] = cur_regs_by_p[p]

            newly_collected = False
            next_items_by_p: dict[int, list[str]] = {p: [] for p in mw.player_ids}
            for loc in mw.get_locations():
                if loc in collected_locs:
                    continue
                if loc.can_reach(state) and loc.item is not None:
                    collected_locs.add(loc)
                    state.collect(loc.item, True, loc)
                    newly_collected = True
                    if loc.item.advancement and loc.item.player in next_items_by_p and not loc.is_event:
                        next_items_by_p[loc.item.player].append(loc.item.name)

            if not newly_collected:
                break
            for p in mw.player_ids:
                if next_items_by_p[p]:
                    player_sphere_items[p].append(next_items_by_p[p])
            spheres += 1
            if spheres > 1000:
                raise AssertionError("Playthrough exceeded 1000 spheres")

        for p in mw.player_ids:
            if not mw.has_beaten_game(state, p):
                raise AssertionError(f"P{p} could not beat the game in iterative sphere playthrough")
        if not mw.can_beat_game():
            raise AssertionError("mw.can_beat_game() returned False")

        all_state = mw.get_all_state()
        for p in mw.player_ids:
            w = mw.worlds[p]
            if w.options.accessibility.value != Accessibility.option_minimal:
                unreachable_all = [loc.name for loc in mw.get_locations(p) if not loc.can_reach(all_state)]
                if unreachable_all:
                    raise AssertionError(f"P{p} unreachable locations under all_state: {unreachable_all[:5]}")
                unreachable_iter = [loc.name for loc in mw.get_locations(p) if loc.name not in prev_locs[p]]
                if unreachable_iter:
                    raise AssertionError(f"P{p} unreachable locations in sphere playthrough: {unreachable_iter[:5]}")
            if w.room_transition_plan is not None:
                if not verify_post_er_graph(w):
                    raise AssertionError(f"verify_post_er_graph returned False for P{p}")
            if (
                w.options.random_starting_mirror.value
                and TUTORIAL_WORLD_MAP_NAME not in set(w.options.exclude_locations.value)
            ):
                w._verify_tutorial_hub_connection(after_plando=True)

        # Shared portal/region metadata for Oracles 3, 4, 5
        from worlds.kirbyam.dynamic_traversal import _effective_targets

        all_portals = load_transition_portals()
        pby_id = portals_by_id()
        nat_map = region_native_room_map()
        forced_names = {format_entrance_key(e) for e in FORCED_ROUTE_KEYS}
        target_rows_by_id = {row["id"]: row for row in _effective_targets()}
        warnings_list: list[str] = []

        for p in mw.player_ids:
            w = mw.worlds[p]
            plan = w.room_transition_plan
            if plan is None:
                continue

            coupled = plan.coupled
            hub_mirrors = plan.hub_mirrors
            boss_val = int(w.options.experimental_room_transition_bosses.value)
            warp_stars = plan.warp_stars
            cannons = plan.cannons

            # Oracle 3: Portal pool, bijection, fixed-portal exclusion & coupling symmetry
            eligible_ids = {
                pt.portal_id
                for pt in all_portals
                if _portal_pool_spec(
                    pt,
                    coupled=coupled,
                    hub_mirrors=hub_mirrors,
                    bosses_mode=boss_val,
                    warp_stars=warp_stars,
                    cannons=cannons,
                )
                is not None
            }
            if set(plan.portal_assignments.keys()) != eligible_ids:
                raise AssertionError(f"P{p} portal_assignments keys != eligible_ids")

            target_counts: Counter[str] = Counter()
            for src_id, arr_id in plan.portal_assignments.items():
                sp = pby_id[src_id]
                ap = pby_id.get(arr_id)
                if ap is None or arr_id not in eligible_ids:
                    raise AssertionError(f"P{p} invalid arrival portal {arr_id!r} for {src_id!r}")
                if sp.mechanism in ALWAYS_FIXED_MECHANISMS or ap.mechanism in ALWAYS_FIXED_MECHANISMS:
                    raise AssertionError(f"P{p} fixed mechanism in assignments: {src_id}->{arr_id}")
                if coupled:
                    if sp.mechanism == "two_way_mirror" and ap.mechanism != "two_way_mirror":
                        raise AssertionError(f"P{p} coupled two_way_mirror assigned to {ap.mechanism}")
                    if sp.mechanism == "hub_mirror" and ap.mechanism != "hub_mirror":
                        raise AssertionError(f"P{p} coupled hub_mirror assigned to {ap.mechanism}")
                    if sp.is_two_way:
                        assert sp.reciprocal_portal_id is not None and ap.reciprocal_portal_id is not None
                        rev_arr = plan.portal_assignments.get(ap.reciprocal_portal_id)
                        if rev_arr != sp.reciprocal_portal_id:
                            raise AssertionError(
                                f"P{p} coupling symmetry broken: {src_id}->{arr_id}, "
                                f"reciprocal {ap.reciprocal_portal_id}->{rev_arr} != {sp.reciprocal_portal_id}"
                            )
                if not (boss_val == RoomTransitionBosses.option_shuffle_bosses and src_id == "P_300_324_2"):
                    target_counts[arr_id] += 1

            bad_mult = {k: v for k, v in target_counts.items() if v != 1}
            if bad_mult:
                raise AssertionError(f"P{p} non-bijective portal targets: {list(bad_mult.items())[:5]}")

            if boss_val == RoomTransitionBosses.option_shuffle_bosses:
                if plan.portal_assignments.get("P_300_324") != plan.portal_assignments.get("P_300_324_2"):
                    raise AssertionError(f"P{p} Mustard duplicate boss doors diverged")
                boss_dests = {
                    pby_id[plan.portal_assignments[pid]].vanilla_dest_native_room
                    for pid in eligible_ids
                    if pby_id[pid].mechanism == "boss_door"
                }
                if len(boss_dests) != 8:
                    raise AssertionError(f"P{p} shuffle_bosses covered {len(boss_dests)}/8 boss rooms")

            # Oracle 4: AP region graph vs physical portals + Area Keys + ROM config
            reg_by_name = {r.name: r for r in mw.get_regions(p)}
            exit_by_reg_and_name: dict[tuple[str, str], Any] = {
                (r.name, ex.name): ex for r in reg_by_name.values() for ex in r.exits
            }
            for pt in all_portals:
                if pt.mechanism in ("goal_game_door", "unmodeled_fixed") or pt.source_native_room in {803, 804, 805}:
                    continue
                if pt.vanilla_dest_native_room in {803, 804, 805}:
                    continue
                assigned = plan.portal_assignments.get(pt.portal_id)
                expected_dest = (
                    portal_arrival_region(pby_id[assigned], pby_id)
                    if assigned
                    else pt.vanilla_dest_region
                )
                expected_dest_label = format_region_label(expected_dest)
                for src_reg in pt.source_regions:
                    src_label = format_region_label(src_reg)
                    ename = portal_entrance_name(src_reg, pt.vanilla_dest_region, pt.portal_id)
                    ex = exit_by_reg_and_name.get((src_label, ename))
                    if ex is None or ex.connected_region is None:
                        raise AssertionError(f"P{p} missing/disconnected exit {src_label!r} -> {ename!r}")
                    if ex.connected_region.name != expected_dest_label:
                        raise AssertionError(
                            f"P{p} AP exit {ename!r} connected to {ex.connected_region.name!r}, "
                            f"expected {expected_dest_label!r}"
                        )

            if w._area_keys_enabled():
                keyed = area_key_entrance_area_ids_for_world(w)
                key_by_name = w._region_key_by_name
                for r in mw.get_regions(p):
                    src_k = key_by_name.get(r.name, r.name)
                    for ex in r.exits:
                        if ex.connected_region is None:
                            continue
                        dst_k = key_by_name.get(ex.connected_region.name, ex.connected_region.name)
                        if "/ROOM_" in dst_k and src_k.split("/")[0] == dst_k.split("/")[0]:
                            if ex.name not in forced_names and ex.name in keyed:
                                raise AssertionError(f"P{p} intra-area edge {ex.name!r} wrongly area-key gated")

            # ROM cannon override + portal metadata sanity
            cannon_overrides: list[tuple[int, int, int, int, int]] = []
            for src_id, arr_id in sorted(plan.portal_assignments.items()):
                sp = pby_id[src_id]
                ap = pby_id[arr_id]
                if sp.kind in ("warp_star", "fuse_cannon") and sp.object_slot_index is None:
                    raise AssertionError(f"P{p} missing object_slot_index on {src_id}")
                if sp.kind == "fuse_cannon" and src_id != arr_id:
                    sx, sy = ap.safe_landing_tiles or ap.vanilla_spawn_tiles
                    cannon_overrides.append(
                        (sp.source_native_room, ap.vanilla_dest_native_room, sx, sy, 0)
                    )
            if len(cannon_overrides) > AP_ROOM_RANDO_MAX_CANNON_OVERRIDES:
                raise AssertionError(
                    f"P{p} cannon overrides {len(cannon_overrides)} > {AP_ROOM_RANDO_MAX_CANNON_OVERRIDES}"
                )
            packed = pack_room_rando_config(True, cannon_overrides)
            if len(packed) != 40:
                raise AssertionError(f"P{p} pack_room_rando_config len={len(packed)}")

            # Oracle 5: DynamicTraversalBundle soundness & tracker payload validation
            validate_tracker_data(slots_by_player[p])
            bundle = w._dynamic_traversal_bundle
            if bundle is None or not bundle.graphs_by_target:
                raise AssertionError(f"P{p} missing dynamic_traversal_bundle")

            actual_live_room_edges: set[tuple[int, int]] = set()
            for r in mw.get_regions(p):
                sr = nat_map.get(w._region_key_by_name.get(r.name, r.name))
                if sr is None:
                    continue
                for ex in r.exits:
                    if ex.connected_region is None:
                        continue
                    dr = nat_map.get(w._region_key_by_name.get(ex.connected_region.name, ex.connected_region.name))
                    if dr is not None:
                        actual_live_room_edges.add((sr, dr))

            for tid, gs in bundle.graphs_by_target.items():
                trow = target_rows_by_id.get(tid, {})
                if not gs:
                    if trow.get("required_for_generation", True) is False:
                        warnings_list.append(f"P{p}:empty_optional_witness:{tid}")
                        continue
                    if w.options.accessibility.value == Accessibility.option_minimal:
                        warnings_list.append(f"P{p}:minimal_unreachable_target:{tid}")
                        continue
                    raise AssertionError(f"P{p} empty witness list for required target {tid!r}")
                for g in gs:
                    nroom = {n.key: n.room for n in g.nodes}
                    for route in g.routes:
                        if route.room_transition:
                            u, v = nroom[route.source], nroom[route.target]
                            if u != v and (u, v) not in actual_live_room_edges:
                                raise AssertionError(
                                    f"P{p} DynamicTraversal target {tid!r} leaked dead room edge {u}->{v}"
                                )

        # Oracle 6: Universal Tracker differential sphere-by-sphere check
        if case.get("check_ut"):
            for p in mw.player_ids:
                orig_w = mw.worlds[p]
                slot = slots_by_player[p]
                rebuilt = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
                rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
                rebuilt.generation_is_fake = True
                with patch(
                    "worlds.kirbyam.room_randomizer.randomize_room_transitions",
                    side_effect=AssertionError("UT rerolled room transitions"),
                ):
                    for step in gen_steps:
                        call_all(rebuilt, step)

                if orig_w.room_transition_plan != rebuilt.worlds[1].room_transition_plan:
                    raise AssertionError(f"P{p} UT room_transition_plan mismatch")
                if _world_topology(mw, p) != _world_topology(rebuilt, 1):
                    raise AssertionError(f"P{p} UT region topology mismatch")

                # Sphere-by-sphere differential reachability using actual player items
                orig_replay = CollectionState(mw)
                ut_replay = CollectionState(rebuilt)
                for sp_idx, items_chunk in enumerate(player_sphere_items[p]):
                    for item_name in items_chunk:
                        orig_replay.collect(orig_w.create_item(item_name), True)
                        ut_replay.collect(rebuilt.worlds[1].create_item(item_name), True)
                    orig_replay.sweep_for_advancements(
                        locations=[loc for loc in mw.get_locations(p) if loc.address is None]
                    )
                    ut_replay.sweep_for_advancements(
                        locations=[loc for loc in rebuilt.get_locations(1) if loc.address is None]
                    )
                    orig_reach = {
                        loc.address for loc in mw.get_reachable_locations(orig_replay, p) if loc.address is not None
                    }
                    ut_reach = {
                        loc.address for loc in rebuilt.get_reachable_locations(ut_replay, 1) if loc.address is not None
                    }
                    orig_goal = mw.completion_condition[p](orig_replay)
                    ut_goal = rebuilt.completion_condition[1](ut_replay)
                    if orig_reach != ut_reach or orig_goal != ut_goal:
                        diff_a = sorted(orig_reach - ut_reach)[:5]
                        diff_b = sorted(ut_reach - orig_reach)[:5]
                        raise AssertionError(
                            f"P{p} UT differential mismatch at sphere {sp_idx}: "
                            f"orig_only={diff_a}, ut_only={diff_b}, goal=({orig_goal}, {ut_goal})"
                        )

        # Oracle 7: Full generation determinism re-check
        if case.get("check_determinism"):
            mw2 = _setup_multiworld_with_start_inventory(world_classes, seed=seed, options=players_opts)
            distribute_items_restrictive(mw2)
            call_all(mw2, "post_fill")
            for p in mw.player_ids:
                if mw.worlds[p].room_transition_plan != mw2.worlds[p].room_transition_plan:
                    raise AssertionError(f"P{p} non-deterministic room_transition_plan")
                locs1 = [(loc.name, loc.item.name if loc.item else None) for loc in mw.get_locations(p)]
                locs2 = [(loc.name, loc.item.name if loc.item else None) for loc in mw2.get_locations(p)]
                if locs1 != locs2:
                    raise AssertionError(f"P{p} non-deterministic item placement")

    except Exception as exc:
        elapsed = time.perf_counter() - t_start
        return {
            "id": case["id"],
            "suite": case["suite"],
            "seed": seed,
            "status": "FAIL",
            "oracle": f"post_fill:{type(exc).__name__}",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "elapsed_s": round(elapsed, 3),
            "gen_fill_s": round(t_gen_fill, 3),
            "options": players_opts,
        }

    total_elapsed = time.perf_counter() - t_start
    return {
        "id": case["id"],
        "suite": case["suite"],
        "seed": seed,
        "status": "PASS",
        "elapsed_s": round(total_elapsed, 3),
        "gen_fill_s": round(t_gen_fill, 3),
        "spheres": spheres,
        "players": len(players_opts),
        "ut_checked": bool(case.get("check_ut")),
        "warnings": sorted(set(warnings_list)),
        "er_modes": [mw.worlds[p].options.experimental_room_transition_randomization.value for p in mw.player_ids],
        "hub_mirrors": [
            bool(mw.worlds[p].options.experimental_room_transition_hub_mirrors.value)
            for p in mw.player_ids
        ],
        "bosses": [mw.worlds[p].options.experimental_room_transition_bosses.value for p in mw.player_ids],
    }


def _run_case_isolated(case: dict[str, Any], timeout_s: float = 120.0) -> dict[str, Any]:
    """Execute ``case`` under a ``SIGALRM`` deadline and collect failures cleanly."""
    import signal

    class _CaseTimeout(BaseException):
        """Internal timeout exception raised when a fuzz case exceeds ``timeout_s``."""

    def _alarm_handler(_signum: int, _frame: Any) -> None:
        """Raise ``_CaseTimeout`` when the per-case alarm fires."""
        raise _CaseTimeout(f"Exceeded per-case timeout of {timeout_s}s")

    prev_handler = signal.signal(signal.SIGALRM, _alarm_handler)
    if timeout_s > 0:
        signal.alarm(max(1, int(timeout_s)))
    try:
        res = _check_oracles(case)
    except _CaseTimeout as exc:
        res = {
            "id": case["id"],
            "suite": case["suite"],
            "seed": case["seed"],
            "status": "TIMEOUT",
            "oracle": "timeout",
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "elapsed_s": timeout_s,
            "options": case["players"],
        }
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
        gc.collect()
    return res


def _build_summary(results: list[dict[str, Any]], wall_s: float) -> dict[str, Any]:
    """Aggregate fuzz run metrics, timing percentiles, and failing cases."""
    status_counts = Counter(r["status"] for r in results)
    by_suite: dict[str, Counter[str]] = defaultdict(Counter)
    by_er_mode: dict[str, Counter[str]] = defaultdict(Counter)
    warning_counts: Counter[str] = Counter()
    failures: list[dict[str, Any]] = []
    gen_times: list[float] = []
    ut_checked = 0

    for r in results:
        by_suite[r["suite"]][r["status"]] += 1
        if r.get("ut_checked"):
            ut_checked += 1
        for wtag in r.get("warnings", ()):
            bucket = ":".join(wtag.split(":")[1:3]) if ":" in wtag else wtag
            warning_counts[bucket] += 1
        if "gen_fill_s" in r:
            gen_times.append(float(r["gen_fill_s"]))
        for m in r.get("er_modes", []):
            by_er_mode[str(m)][r["status"]] += 1
        if r["status"] not in ("PASS", "PASS_EXPECTED_REJECT"):
            failures.append(r)

    gen_times_sorted = sorted(gen_times)
    timing = {}
    if gen_times_sorted:
        p95_idx = min(len(gen_times_sorted) - 1, int(0.95 * len(gen_times_sorted)))
        timing = {
            "count": len(gen_times_sorted),
            "min_s": gen_times_sorted[0],
            "p50_s": round(statistics.median(gen_times_sorted), 3),
            "p95_s": gen_times_sorted[p95_idx],
            "max_s": gen_times_sorted[-1],
            "mean_s": round(statistics.mean(gen_times_sorted), 3),
        }

    slowest = sorted(
        (
            {
                "id": r["id"],
                "suite": r["suite"],
                "seed": r["seed"],
                "gen_fill_s": r.get("gen_fill_s", r.get("elapsed_s")),
                "elapsed_s": r.get("elapsed_s"),
                "status": r["status"],
            }
            for r in results
        ),
        key=lambda x: float(x["elapsed_s"] or 0.0),
        reverse=True,
    )[:10]

    return {
        "total_cases": len(results),
        "wall_seconds": round(wall_s, 2),
        "status_counts": dict(status_counts),
        "ut_differential_checked": ut_checked,
        "warning_counts": dict(warning_counts),
        "by_suite": {k: dict(v) for k, v in sorted(by_suite.items())},
        "by_er_mode": {k: dict(v) for k, v in sorted(by_er_mode.items())},
        "gen_fill_timing": timing,
        "slowest_cases": slowest,
        "failure_count": len(failures),
        "failures": failures[:50],
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the room transition fuzzer."""
    parser = argparse.ArgumentParser(description="Massive logic fuzzer for KirbyAM room transition randomization.")
    parser.add_argument("--preset", choices=("calibration", "massive"), default="calibration")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--limit", type=int, default=0, help="Optional max cases from campaign.")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="Optional max remaining cases to run in this invocation.",
    )
    parser.add_argument(
        "--case-ids",
        type=str,
        default="",
        help="Optional comma-separated case IDs (or @path/to/file.txt) to run from the preset.",
    )
    parser.add_argument("--resume", action="store_true", help="Resume from existing --output JSONL file.")
    parser.add_argument("--output", type=Path, required=False, help="Output JSONL log path.")
    parser.add_argument("--summary", type=Path, required=False, help="Output JSON summary path.")
    parser.add_argument("--seed", type=int, help="Run a single reproducer seed.")
    parser.add_argument("--options-json", type=str, help="JSON dict or list of dicts for --seed reproducer.")
    parser.add_argument("--repro-json", type=Path, help="Path to a failing case JSON object to reproduce.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for running presets or single reproducer seeds."""
    args = _parse_args(argv)

    if args.repro_json is not None or args.seed is not None:
        if args.repro_json is not None:
            case = json.loads(args.repro_json.read_text(encoding="utf-8"))
        else:
            raw_opts = json.loads(args.options_json) if args.options_json else {}
            players = raw_opts if isinstance(raw_opts, list) else [raw_opts]
            case = {
                "id": f"repro-{args.seed}",
                "suite": "repro",
                "seed": args.seed,
                "players": players,
                "check_ut": True,
                "check_determinism": True,
                "expect_unsupported": False,
            }
        res = _run_case_isolated(case, timeout_s=args.timeout)
        print(json.dumps(res, indent=2))
        return 0 if res["status"] in ("PASS", "PASS_EXPECTED_REJECT") else 1

    cases = build_campaign(args.preset)
    if args.case_ids:
        raw_ids = (
            Path(args.case_ids[1:]).read_text(encoding="utf-8")
            if args.case_ids.startswith("@")
            else args.case_ids
        )
        wanted_ids = {tok.strip() for tok in raw_ids.replace("\n", ",").split(",") if tok.strip()}
        cases = [c for c in cases if c["id"] in wanted_ids]
    if args.limit > 0:
        cases = cases[: args.limit]

    results: list[dict[str, Any]] = []
    done_ids: set[str] = set()
    if args.resume and args.output is not None and args.output.exists():
        for line in args.output.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            results.append(rec)
            done_ids.add(str(rec["id"]))

    pending_cases = [c for c in cases if c["id"] not in done_ids]
    if args.batch_size > 0:
        pending_cases = pending_cases[: args.batch_size]

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        out_fh = args.output.open("a" if args.resume else "w", encoding="utf-8")
    else:
        out_fh = None

    t_wall0 = time.perf_counter()
    try:
        with ProcessPoolExecutor(
            max_workers=max(1, args.workers),
            initializer=_init_worker,
            max_tasks_per_child=25,
        ) as pool:
            # Submit in chunks so future timeouts measure actual execution rather than queue wait
            chunk_size = max(1, args.workers * 4)
            completed = 0
            for start in range(0, len(pending_cases), chunk_size):
                batch = pending_cases[start:start + chunk_size]
                fut_map = {pool.submit(_run_case_isolated, c, args.timeout): c for c in batch}
                for fut in as_completed(fut_map):
                    case = fut_map[fut]
                    try:
                        res = fut.result(timeout=args.timeout + 15.0)
                    except FutureTimeoutError:
                        res = {
                            "id": case["id"],
                            "suite": case["suite"],
                            "seed": case["seed"],
                            "status": "TIMEOUT",
                            "oracle": "timeout",
                            "error": f"Exceeded per-case timeout of {args.timeout}s",
                            "elapsed_s": args.timeout,
                            "options": case["players"],
                        }
                    except Exception as exc:
                        res = {
                            "id": case["id"],
                            "suite": case["suite"],
                            "seed": case["seed"],
                            "status": "CRASH",
                            "oracle": "worker_crash",
                            "error": f"{type(exc).__name__}: {exc}",
                            "traceback": traceback.format_exc(),
                            "elapsed_s": 0.0,
                            "options": case["players"],
                        }
                    results.append(res)
                    if out_fh is not None:
                        out_fh.write(json.dumps(res) + "\n")
                        out_fh.flush()
                    completed += 1
                    if res["status"] not in ("PASS", "PASS_EXPECTED_REJECT"):
                        print(
                            f"[{completed}/{len(pending_cases)}] {res['status']} {res['id']} "
                            f"(seed={res['seed']}, oracle={res.get('oracle')}): {res.get('error')}",
                            flush=True,
                        )
                    elif completed % 40 == 0 or completed == len(pending_cases):
                        fails = sum(1 for r in results if r["status"] not in ("PASS", "PASS_EXPECTED_REJECT"))
                        elapsed = time.perf_counter() - t_wall0
                        print(
                            f"[{completed}/{len(pending_cases)}] total_done={len(results)} "
                            f"elapsed={elapsed:.1f}s failures={fails}",
                            flush=True,
                        )
    finally:
        if out_fh is not None:
            out_fh.close()

    wall_s = time.perf_counter() - t_wall0
    summary = _build_summary(results, wall_s)
    if args.summary is not None:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(json.dumps({k: v for k, v in summary.items() if k != "failures"}, indent=2))
    return 0 if summary["failure_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
