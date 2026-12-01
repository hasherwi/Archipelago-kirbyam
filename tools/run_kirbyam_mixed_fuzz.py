"""Run replayable two-player KirbyAM + APQuest generation and fill checks."""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest  # Activates AP_TEST_WORLDS in the Archipelago loader.
from zipfile import ZipFile

KIRBY = "Kirby & The Amazing Mirror"
APQUEST = "APQuest"
MODULE = "tools.run_kirbyam_mixed_fuzz"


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


def write_case(path: Path, options: dict[str, dict[str, str | int]], flip: bool) -> Path:
    """Write exact per-player weights (JSON is a subset of YAML)."""
    players = path / "players"
    players.mkdir(parents=True)
    order = (APQUEST, KIRBY) if flip else (KIRBY, APQUEST)
    for slot, game in enumerate(order, 1):
        name = "Kirby" if game == KIRBY else APQUEST
        (players / f"{slot}-{name}.yaml").write_text(
            json.dumps({"name": name, "game": game, game: options[game]}, indent=2) + "\n",
            encoding="utf-8",
        )
    return players


def replay(players: Path, seed: int) -> dict[str, int]:
    os.environ["AP_TEST_WORLDS"] = "kirbyam,apquest"
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from Generate import main as roll, mystery_argparse
    from Main import main as generate
    from MultiServer import Context

    with tempfile.TemporaryDirectory(prefix="kirbyam-mixed-") as output:
        args = mystery_argparse([
            "--multi", "2", "--seed", str(seed), "--player_files_path", str(players),
            "--outputpath", output,
        ])
        args.weights_file_path = None
        args.meta_file_path = None
        world = generate(*roll(args))
        if sorted(world.game.values()) != sorted((KIRBY, APQUEST)):
            raise RuntimeError(f"Expected one instance of each game, got: {world.game}")
        if not world.can_beat_game() or not world.fulfills_accessibility():
            raise RuntimeError("Joint fill did not satisfy completion and full accessibility")
        progress = {"Kirby -> APQuest": 0, "APQuest -> Kirby": 0}
        cross_slot = 0
        for location in world.get_filled_locations():
            item = location.item
            if item is None or location.player == item.player:
                continue
            cross_slot += 1
            if item.advancement:
                source = "Kirby" if world.game[location.player] == KIRBY else APQUEST
                receiver = APQUEST if source == "Kirby" else "Kirby"
                progress[f"{source} -> {receiver}"] += 1
        if not cross_slot:
            raise RuntimeError("Joint fill did not exercise cross-slot placements")
        archive, = Path(output).glob("*.zip")
        with ZipFile(archive) as zf:
            multidata, = (name for name in zf.namelist() if name.endswith(".archipelago"))
            slots = Context.decompress(zf.read(multidata))["slot_info"]
            if {player: slot.game for player, slot in slots.items()} != world.game:
                raise RuntimeError("Generated archive does not contain both world slots")
        print(f"Validated {archive.name}: {cross_slot} cross-slot placements; progression: {progress}")
        return progress


def run(cases: int, suite_seed: int, output: Path, timeout: int) -> int:
    rng = random.Random(suite_seed)
    # Never mix or overwrite inputs from different runs.
    output.mkdir(parents=True, exist_ok=False)
    failures = 0
    replay_env = {"PYTHONHASHSEED": "0"}
    progress = {"Kirby -> APQuest": 0, "APQuest -> Kirby": 0}
    for index in range(cases):
        seed = rng.randrange(1, 2**63)
        case_dir = output / f"case-{index + 1:03}"
        players = write_case(case_dir, case_options(rng, index), flip=bool((index + index // 6) % 2))
        command = [sys.executable, "-m", MODULE, "--replay", str(players), "--seed", str(seed)]
        (case_dir / "replay.json").write_text(
            json.dumps({"suite_seed": suite_seed, "seed": seed, "environment": replay_env,
                        "command": command[1:]}, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Mixed generation case {index + 1}/{cases}; seed {seed}; inputs: {players}", flush=True)
        result_path = case_dir / "progression.json"
        with (case_dir / "generation.log").open("wb") as log:
            try:
                result = subprocess.run([*command, "--result", str(result_path)],
                                        stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
                                        env={**os.environ, **replay_env})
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
            for direction in progress:
                progress[direction] += counts[direction]

    print(f"Mixed generation: {cases - failures}/{cases} passed (suite seed {suite_seed})", flush=True)
    print(f"Cross-slot progression placements: {progress}", flush=True)
    if cases >= 12 and not all(progress.values()):
        print("Full mixed matrix did not cover progression in both directions.", file=sys.stderr)
        return 1
    return int(failures > 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=12)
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
