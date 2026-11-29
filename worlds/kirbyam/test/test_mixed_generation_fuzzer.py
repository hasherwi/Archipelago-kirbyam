"""The mixed fuzzer keeps complete replay inputs and never ignores a failed seed."""

import json
from pathlib import Path
import random
from types import SimpleNamespace

import pytest

from tools import run_kirbyam_mixed_fuzz as mixed


def test_case_matrix_covers_all_source_modes_and_logic_tiers() -> None:
    rng = random.Random(1170)
    cases = [mixed.case_options(rng, index) for index in range(12)]
    assert {(row[mixed.KIRBY]["ability_randomization_mode"], row[mixed.KIRBY]["advanced_logic"])
            for row in cases} == {
        (mode, tier) for mode in ("off", "shuffled", "completely_random") for tier in (0, 1)
    }
    assert [
        (row[mixed.KIRBY]["ability_randomization_mode"], row[mixed.KIRBY]["advanced_logic"])
        for row in cases if row[mixed.KIRBY]["accessibility"] == "minimal"
    ] == [("shuffled", 0)]
    assert {row[mixed.APQUEST]["accessibility"] for row in cases} == {"full"}


def test_failed_mixed_run_writes_replay_inputs_and_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fail(command, *, stdout, stderr, timeout, env):
        assert command[1:3] == ["-m", mixed.MODULE]
        assert timeout == 60
        assert env["PYTHONHASHSEED"] == "0"
        stdout.write(b"Known single-player classifier may not apply here.\n")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(mixed.subprocess, "run", fail)
    assert mixed.run(2, 1170, tmp_path / "mixed", timeout=60) == 1
    for index in (1, 2):
        case = tmp_path / "mixed" / f"case-{index:03}"
        inputs = sorted((case / "players").glob("*.yaml"))
        order = (mixed.KIRBY, mixed.APQUEST) if index == 1 else (mixed.APQUEST, mixed.KIRBY)
        assert tuple(json.loads(path.read_text(encoding="utf-8"))["game"] for path in inputs) == order
        replay = json.loads((case / "replay.json").read_text(encoding="utf-8"))
        assert replay["suite_seed"] == 1170 and replay["seed"] > 0
        assert replay["command"][-2:] == ["--seed", str(replay["seed"])]
        assert (case / "generation.log").read_text(encoding="utf-8").startswith("Known single-player")
