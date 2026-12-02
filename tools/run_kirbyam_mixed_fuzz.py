"""Run replayable KirbyAM + APQuest generation and fill checks, including ItemLink."""

# ruff: noqa: T201 -- report case progress on stdout and failures on stderr.

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import subprocess
import sys
import tempfile
import unittest  # noqa: F401 -- Activates AP_TEST_WORLDS in the Archipelago loader.
from pathlib import Path
from zipfile import ZipFile

KIRBY = "Kirby & The Amazing Mirror"
APQUEST = "APQuest"
MODULE = "tools.run_kirbyam_mixed_fuzz"
ABILITY_LINK = "Kirby Abilities"
LINKED_SEED = 7345990


def case_options(rng: random.Random, index: int) -> dict[str, dict[str, str | int]]:
    """Vary compatible settings; do not reclassify generation errors as passes."""
    # Cycle all source modes and both logic tiers, even in a short run.
    mode = ("off", "shuffled", "completely_random")[index % 3]
    advanced = (index // 3) % 2
    return {
        KIRBY: {
            # Keep the first pass Full; the second Standard Shuffle case
            # exercises Kirby's all-check contract with Minimal requested.
            "accessibility": "minimal" if index % 12 == 7 else "full",
            "ability_randomization_mode": mode,
            "ability_randomization_no_ability_weight": 0,
            "ability_randomization_statues": rng.randrange(2),
            "ability_randomization_boss_spawns": rng.randrange(2),
            # Keep reviewed direct miniboss grants available across the short
            # mixed-world profile matrix. The solo fuzzer varies this option.
            "ability_randomization_minibosses": 0,
            "ability_randomization_passive_enemies": 0,
            "advanced_logic": advanced,
            "ability_gating": rng.randrange(2),
            "area_keys": rng.randrange(2),
            "room_sanity": rng.randrange(2),
            "random_starting_mirror": rng.randrange(2),
        },
        APQUEST: {
            "accessibility": "full",
            "hard_mode": rng.randrange(2),
            "hammer": rng.randrange(2),
            "extra_starting_chest": rng.randrange(2),
            "trap_chance": rng.randrange(101),
        },
    }


def write_case(path: Path, options: dict[str, dict[str, str | int]], flip: bool = False,
               *, linked: bool = False) -> Path:
    """Write exact per-player weights (JSON is a subset of YAML)."""
    players = path / "players"
    players.mkdir(parents=True)
    if linked:
        order = (KIRBY, APQUEST, KIRBY)
    else:
        order = (APQUEST, KIRBY) if flip else (KIRBY, APQUEST)
    for slot, game in enumerate(order, 1):
        name = "Kirby" if game == KIRBY else APQUEST
        game_options: dict[str, object] = dict(options[game])
        if linked and game == KIRBY:
            if slot == 3:
                name = "Kirby Two"
            game_options.update(
                accessibility="full" if slot == 1 else "minimal",
                advanced_logic=int(slot == 3),
                ability_gating=1,
                area_keys=1,
                room_sanity=1,
                random_starting_mirror=1,
                item_links=[{"name": ABILITY_LINK, "item_pool": ["Abilities"], "replacement_item": None}],
            )
        (players / f"{slot}-{name}.yaml").write_text(
            json.dumps({"name": name, "game": game, game: game_options}, indent=2) + "\n",
            encoding="utf-8",
        )
    return players


def replay(players: Path, seed: int) -> dict[str, int]:
    os.environ["AP_TEST_WORLDS"] = "kirbyam,apquest"
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from Generate import main as roll
    from Generate import mystery_argparse
    from Main import main as generate
    from MultiServer import Context
    from NetUtils import SlotType

    slot_count = len(list(players.glob("*.yaml")))
    if slot_count not in (2, 3):
        raise RuntimeError("Expected two players, or three for the linked Kirby case")
    linked = slot_count == 3

    with tempfile.TemporaryDirectory(prefix="kirbyam-mixed-") as output:
        args = mystery_argparse([
            "--multi", str(slot_count), "--seed", str(seed), "--player_files_path", str(players),
            "--outputpath", output,
        ])
        args.weights_file_path = None
        args.meta_file_path = None
        world = generate(*roll(args))
        games = {player: world.game[player] for player in world.player_ids}
        group_id = None
        shared_abilities = set()
        if linked:
            if games != {1: KIRBY, 2: APQUEST, 3: KIRBY} or len(world.groups) != 1:
                raise RuntimeError(f"Expected two Kirby slots, one APQuest slot, and one group: {games}")
            (group_id, group), = world.groups.items()
            if group["name"] != ABILITY_LINK or group["players"] != {1, 3} or group["game"] != KIRBY:
                raise RuntimeError("Ability link must contain the two Kirby slots only")
            shared_abilities = group["item_pool"]
        elif sorted(games.values()) != sorted((KIRBY, APQUEST)) or world.groups:
            raise RuntimeError(f"Expected one instance of each game and no links, got: {games}")
        if not world.can_beat_game() or not world.fulfills_accessibility():
            raise RuntimeError("Joint fill did not satisfy completion and full accessibility")
        progress = {"Kirby -> APQuest": 0, "APQuest -> Kirby": 0}
        placements = {}
        cross_game = 0
        shared_progression = 0
        for location in world.get_filled_locations():
            item = location.item
            if item is None or location.address is None or item.code is None:
                continue
            shared_ability = item.player == group_id and item.advancement and item.name in shared_abilities
            cross = games[location.player] != world.game[item.player]
            if cross or shared_ability:
                placements[location.player, location.address] = (item.code, item.player)
            shared_progression += shared_ability
            cross_game += cross
            if cross and item.advancement:
                source, receiver = ("Kirby", APQUEST) if games[location.player] == KIRBY else (APQUEST, "Kirby")
                progress[f"{source} -> {receiver}"] += 1
        if not cross_game:
            raise RuntimeError("Joint fill did not exercise cross-game placements")
        if linked and not shared_progression:
            raise RuntimeError("Linked case did not place a shared progression ability on a real check")
        archive, = Path(output).glob("*.zip")
        with ZipFile(archive) as zf:
            multidata, = (name for name in zf.namelist() if name.endswith(".archipelago"))
            data = Context.decompress(zf.read(multidata))
            slots = data["slot_info"]
            if {player: slot.game for player, slot in slots.items()} != world.game:
                raise RuntimeError("Generated archive does not contain the expected slots")
            if group_id is not None:
                group_slot = slots[group_id]
                if (group_slot.type != SlotType.group or group_slot.name != ABILITY_LINK
                        or tuple(group_slot.group_members) != (1, 3)):
                    raise RuntimeError("Generated archive does not record the expected Ability Link membership")
            for (player, address), expected in placements.items():
                if data["locations"].get(player, {}).get(address, ())[:2] != expected:
                    raise RuntimeError(f"Generated archive disagrees on placement at slot {player}, check {address}")
        print(f"Validated {archive.name}: {cross_game} cross-game placements; progression: {progress}; "
              f"linked progression abilities: {shared_progression}")
        return progress


def run(cases: int, suite_seed: int, output: Path, timeout: int) -> int:
    rng = random.Random(suite_seed)
    # Never mix or overwrite inputs from different runs.
    output.mkdir(parents=True, exist_ok=False)
    failures = 0
    replay_env = {"PYTHONHASHSEED": "0"}
    progress = {"Kirby -> APQuest": 0, "APQuest -> Kirby": 0}
    for index in range(cases + 1):
        linked = index == cases
        seed = LINKED_SEED if linked else rng.randrange(1, 2**63)
        case_dir = output / ("linked-abilities" if linked else f"case-{index + 1:03}")
        options = case_options(random.Random(LINKED_SEED), 0) if linked else case_options(rng, index)
        players = write_case(case_dir, options, flip=bool((index + index // 6) % 2), linked=linked)
        command = [sys.executable, "-m", MODULE, "--replay", str(players), "--seed", str(seed)]
        (case_dir / "replay.json").write_text(
            json.dumps({"suite_seed": suite_seed, "seed": seed, "environment": replay_env,
                        "command": command[1:]}, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Mixed generation case {index + 1}/{cases + 1}; seed {seed}; inputs: {players}", flush=True)
        result_path = case_dir / "progression.json"
        with (case_dir / "generation.log").open("wb") as log:
            try:
                result = subprocess.run([*command, "--result", str(result_path)],
                                        stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
                                        env={**os.environ, **replay_env}, check=False)
            except subprocess.TimeoutExpired:
                log.write(f"\nTimed out after {timeout} seconds.\n".encode())
                failed = True
            else:
                failed = result.returncode != 0
        if failed:
            failures += 1
            print(f"Failed: {case_dir}; replay seed {seed}", file=sys.stderr, flush=True)
        else:
            counts = json.loads(result_path.read_text(encoding="utf-8"))
            if not linked:
                for direction in progress:
                    progress[direction] += counts[direction]

    print(f"Mixed generation: {cases + 1 - failures}/{cases + 1} passed (suite seed {suite_seed})", flush=True)
    print(f"Cross-slot progression placements: {progress}", flush=True)
    if cases >= 12 and not all(progress.values()):
        print("Full mixed matrix did not cover progression in both directions.", file=sys.stderr)
        return 1
    return int(failures > 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=12,
                        help="Number of two-player cases, plus one fixed ItemLink case")
    parser.add_argument("--suite-seed", type=int, default=1170)
    parser.add_argument("--output", type=Path, default=Path("mixed_fuzz_output"))
    parser.add_argument("--timeout", type=int, default=60, help="Maximum time per case, in seconds")
    parser.add_argument("--replay", type=Path, help="Player YAML directory from a saved case")
    parser.add_argument("--seed", type=int, help="Exact Archipelago generation seed for --replay")
    parser.add_argument("--result", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.replay is not None:
        if args.seed is None:
            parser.error("--replay requires --seed")
        progress = replay(args.replay, args.seed)
        if args.result is not None:
            args.result.write_text(json.dumps(progress) + "\n", encoding="utf-8")
        return 0
    if args.seed is not None or args.result is not None or args.cases < 1 or args.timeout < 1:
        parser.error("Use positive --cases and --timeout, and use --seed only with --replay")
    return run(args.cases, args.suite_seed, args.output, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
