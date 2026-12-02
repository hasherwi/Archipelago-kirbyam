"""Helpers for KirbyAM integration tests that need generated multiworld archives."""

from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from MultiServer import Context as MultiServerContext

if TYPE_CHECKING:
    from pytest import MonkeyPatch

    from BaseClasses import MultiWorld


def capture_generated_worlds(monkeypatch: MonkeyPatch) -> list[MultiWorld]:
    """Collect actual filled worlds while preserving the generator's return value."""
    import Main

    worlds: list[MultiWorld] = []
    original = Main.main

    def capture(*args: Any, **kwargs: Any) -> MultiWorld:
        world = original(*args, **kwargs)
        worlds.append(world)
        return world

    monkeypatch.setattr(Main, "main", capture)
    return worlds


def generate_from_player_yamls(tmp_path: Path, seed: int, *player_yamls: str) -> MultiWorld:
    """Run production generation with one test YAML per player, with item plando enabled."""
    import Generate
    import Main

    players = tmp_path / "players"
    players.mkdir()
    output = tmp_path / "output"
    output.mkdir()
    for slot, yaml in enumerate(player_yamls, 1):
        (players / f"{slot}.yaml").write_text(yaml, encoding="utf-8")
    args = Generate.mystery_argparse([
        "--multi", str(len(player_yamls)), "--seed", str(seed), "--plando", "items",
        "--player_files_path", str(players), "--outputpath", str(output),
    ])
    args.weights_file_path = args.meta_file_path = None
    return Main.main(*Generate.main(args))


def generate_archive_from_fixture(
    fixture_yaml: Path, output_dir: Path, seed: int = 367, *, player_filename: str = "1.yaml",
) -> Path:
    """Generate a single-player archive from a fixture yaml and return the output zip path."""
    import Generate
    import Main

    output_dir.mkdir(parents=True, exist_ok=True)
    original_argv = list(sys.argv)
    try:
        with TemporaryDirectory(prefix="kirbyam_issue367_players_") as players_dir:
            player_yaml = Path(players_dir) / player_filename
            shutil.copy2(fixture_yaml, player_yaml)

            sys.argv = [
                sys.argv[0],
                "--multi", "1",
                "--seed",
                str(seed),
                "--player_files_path",
                str(players_dir),
                "--outputpath",
                str(output_dir),
            ]
            args = Generate.mystery_argparse()
            args.race = False
            args.weights_file_path = None
            args.meta_file_path = None
            Main.main(*Generate.main(args))
    finally:
        sys.argv = original_argv

    archives = sorted(output_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    if len(archives) != 1:
        raise AssertionError(f"Expected exactly one generated archive in {output_dir}, found {len(archives)}")
    return archives[0]


def load_multidata_from_archive(archive_path: Path) -> dict[str, Any]:
    """Read and decode the .archipelago payload from a generated zip archive."""
    with zipfile.ZipFile(archive_path) as zf:
        archipelago_entries = [name for name in zf.namelist() if name.endswith(".archipelago")]
        if len(archipelago_entries) != 1:
            raise AssertionError(
                f"Expected exactly one .archipelago entry in {archive_path}, found {len(archipelago_entries)}"
            )
        data = zf.read(archipelago_entries[0])

    decoded = MultiServerContext.decompress(data)
    if not isinstance(decoded, dict):
        raise AssertionError("Decoded multidata payload is not a dictionary")
    return decoded
