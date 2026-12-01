"""Source manifests remain metadata-only; built APWorlds keep container metadata."""
import json
import pickle
import zipfile

from ..build import build_apworld_in_place
from ..options import StartingKirbyColor


def test_package_manifest_does_not_mutate_source(tmp_path):
    root = tmp_path / 'kirbyam'
    root.mkdir()
    manifest = root / 'archipelago.json'
    source = b'{"game": "Kirby & The Amazing Mirror", "world_version": "0.3.1"}\n'
    manifest.write_bytes(source)
    (root / '__init__.py').write_text('')
    for version in (7, 8):
        package = build_apworld_in_place(root, 'kirbyam', version)
        assert manifest.read_bytes() == source
        with zipfile.ZipFile(package) as archive:
            built = json.loads(archive.read('kirbyam/archipelago.json'))
        assert built == {**json.loads(source), 'version': version, 'compatible_version': version}



def test_package_includes_only_runtime_assets(tmp_path):
    root = tmp_path / "kirbyam"
    runtime_paths = {
        "archipelago.json", "__init__.py", "rules.py", "LICENSE",
        "data/base_patch.bsdiff4", "data/locations.json", "data/regions/rooms.json",
        "docs/setup_en.md", "docs/color-palettes-custom-1.png",
        "mgba/connector_bizhawkclient_mgba.lua", "mgba/LICENSE.bhc-substitutes",
        "mgba/README.md", "kirby_ap_payload/__init__.py", "kirby_ap_payload/thumb_branch.py",
    }
    excluded = {
        "build.py", "local_settings.py", "data/local_credentials.json",
        "save_states/room.State", "test/test_rules.py", "tools/audit.py",
        "dev-docs/playtest.json", "kirby_ap_payload/patch_rom.log",
        "kirby_ap_payload/rom_path.tmp", "kirby_ap_payload/local.gba", "data/scratch.log",
        "data/.DS_Store", "__pycache__/rules.pyc", "docs/build-dependency-inventory.md",
    }
    for name in runtime_paths | excluded:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    with zipfile.ZipFile(build_apworld_in_place(root, "kirbyam")) as archive:
        assert set(archive.namelist()) == {f"kirbyam/{path}" for path in runtime_paths}



def test_package_does_not_follow_linked_resource_directories(tmp_path):
    import pytest

    root = tmp_path / "kirbyam"
    root.mkdir()
    (root / "archipelago.json").write_text("{}")
    external = tmp_path / "other-data"
    external.mkdir()
    (external / "locations.json").write_text("{}")
    try:
        (root / "data").symlink_to(external, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("directory symlinks are not available")
    with zipfile.ZipFile(build_apworld_in_place(root, "kirbyam")) as archive:
        assert "kirbyam/data/locations.json" not in archive.namelist()


def test_dynamic_starting_color_can_be_pickled_for_webhost():
    for color in StartingKirbyColor.name_lookup:
        value = StartingKirbyColor(color)
        restored = pickle.loads(pickle.dumps(value))
        assert type(restored) is StartingKirbyColor
        assert restored.value == color


def test_built_apworld_generates_single_and_multi_player_archives(tmp_path):
    """Exercise the installed ZIP, including room sanity, not a loose-source import."""
    import os
    from pathlib import Path
    import shutil
    import subprocess
    import sys

    world_root = Path(__file__).resolve().parents[1]
    staged = tmp_path / 'kirbyam'
    shutil.copytree(world_root, staged, ignore=shutil.ignore_patterns(
        '__pycache__', '*.pyc', '*.apworld', 'save_states', '*.gba', '*.sav'))
    artifact = build_apworld_in_place(staged, 'kirbyam')
    # Use the normal world loader in a minimal isolated copy of this AP runtime.
    # Registering the ZIP after importing worlds would miss its network data package.
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    repository = world_root.parents[1]
    for source in repository.glob('*.py'):
        shutil.copy2(source, runtime / source.name)
    for name in ('rule_builder', 'apmw'):
        shutil.copytree(repository / name, runtime / name,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    (runtime / 'worlds').mkdir()
    for source in (repository / 'worlds').glob('*.py'):
        shutil.copy2(source, runtime / 'worlds' / source.name)
    for name in ('generic', '_bizhawk'):
        shutil.copytree(repository / 'worlds' / name, runtime / 'worlds' / name,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    (runtime / 'custom_worlds').mkdir()
    installed = runtime / 'custom_worlds/kirbyam.apworld'
    shutil.copy2(artifact, installed)
    bootstrap = "import runpy,sys;runpy.run_path(sys.argv.pop(1),run_name='__main__')"
    env = dict(os.environ, AP_TEST_WORLDS='kirbyam', SKIP_REQUIREMENTS_UPDATE='1',
               PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run(
        [sys.executable, '-c', bootstrap, str(world_root / 'tools/verify_packaged_generation.py'),
         '--apworld', str(installed), '--output', str(tmp_path / 'results'),
         '--limit', '5', '--seeds', '935', '202610120972'],
        cwd=runtime, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout[-8000:]
    summary = json.loads((tmp_path / 'results/summary.json').read_text())
    # The first randomized-source case now also succeeds for the RoomSanity
    # player. The verifier checks room IDs for every slot in each archive.
    assert summary['archives'] == 10
    assert summary['slots'] == 15
    assert summary['option_values']['ability_randomization_mode'] == ['0', '1']
    # Real YAML generation, not a manually injected precollection or slot flag.
    result = subprocess.run(
        [sys.executable, '-c', bootstrap, str(world_root / 'tools/verify_packaged_generation.py'),
         '--apworld', str(installed), '--output', str(tmp_path / 'precollection'),
         '--copy-room-precollection', '--seeds', '1002'],
        cwd=runtime, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout[-8000:]
    summary = json.loads((tmp_path / 'precollection/summary.json').read_text())
    assert summary['archives'] == 2
    assert summary['slots'] == 3
    assert summary['option_values']['room_sanity'] == ['0', '1']


def test_packaged_data_listing_uses_a_package_anchor(monkeypatch, tmp_path):
    """Enforce Python 3.11's package-only resources contract on newer Python too."""
    import importlib
    data_module = importlib.import_module("worlds.kirbyam.data")
    real_files = data_module.resources.files

    def package_only_files(anchor):
        module = importlib.import_module(anchor)
        if module.__spec__.submodule_search_locations is None:
            raise TypeError(f"{anchor!r} is not a package")
        return real_files(anchor)

    # The direct filesystem fast path is unavailable inside an APWorld ZIP.
    monkeypatch.setattr(data_module, "__file__", str(tmp_path / "kirbyam.apworld/kirbyam/data.py"))
    monkeypatch.setattr(data_module.resources, "files", package_only_files)
    assert "rooms.json" in data_module._list_data_files("regions")
