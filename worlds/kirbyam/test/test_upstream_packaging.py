"""APWorld builds and installs preserve container metadata and valid archives."""
import bz2
import errno
import json
import os
import pickle
import re
import stat
import subprocess
import sys
import zipimport
from pathlib import Path
from typing import Any
import zipfile

import pytest

from worlds.Files import APWorldContainer

from .. import build
from ..build import _REQUIRED_PACKAGE_PATHS, build_apworld_in_place, install_apworld
from ..options import StartingKirbyColor


def _minimal_patch(diff: bytes = b"", extra: bytes = b"data", *, output_size: int = 4) -> bytes:
    def offset(n: int) -> bytes:
        return n.to_bytes(8, "little")

    control = bz2.compress(offset(len(diff)) + offset(len(extra)) + offset(0))
    difference = bz2.compress(diff)
    return (b"BSDIFF40" + offset(len(control)) + offset(len(difference)) + offset(output_size)
            + control + difference + bz2.compress(extra))


@pytest.fixture
def package_source(tmp_path: Path) -> Path:
    root = tmp_path / "kirbyam"
    for name in _REQUIRED_PACKAGE_PATHS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    (root / "data/base_patch_us.bsdiff4").write_bytes(_minimal_patch())
    (root / "data/base_patch_eu.bsdiff4").write_bytes(_minimal_patch())
    (root / "data/base_patch_us-vc.bsdiff4").write_bytes(_minimal_patch())
    (root / "data/base_patch_eu-vc.bsdiff4").write_bytes(_minimal_patch())
    (root / "data/base_patch_jp-rev1.bsdiff4").write_bytes(_minimal_patch())
    (root / "archipelago.json").write_text(json.dumps({"game": build.KIRBY_GAME_NAME}))
    (root / "docs/color-palettes.md").write_text("![Palette](color-palettes-custom-1.png)\n")
    (root / "docs/color-palettes-custom-1.png").write_bytes(b"image")
    return root


def assert_previous_package_untouched(root: Path, previous: bytes) -> None:
    assert (root / "kirbyam.apworld").read_bytes() == previous
    assert not list(root.glob(".kirbyam.apworld.*.tmp"))


def test_package_manifest_does_not_mutate_source(package_source: Path) -> None:
    manifest = package_source / "archipelago.json"
    source = b'{"game": "Kirby & The Amazing Mirror", "world_version": "0.3.1"}\n'
    manifest.write_bytes(source)
    for version in (7, 8):
        package = build_apworld_in_place(package_source, "kirbyam", version)
        assert manifest.read_bytes() == source
        with zipfile.ZipFile(package) as archive:
            built = json.loads(archive.read("kirbyam/archipelago.json"))
        assert built == {**json.loads(source), "version": version, "compatible_version": version}


@pytest.mark.parametrize("version", [7, 8])
def test_standalone_cli_installs_stock_loader_compatible_package(
    package_source: Path, tmp_path: Path, version: int
) -> None:
    manifest_path = package_source / "archipelago.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest.update(world_version="0.6.0", minimum_ap_version="0.6.8", maximum_ap_version="9.0.0")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    script = package_source / "build.py"
    script.write_bytes(Path(build.__file__).read_bytes())
    destination = tmp_path / "installed/kirbyam.apworld"
    args = [sys.executable, str(script), "--skip-patch", "--non-interactive",
            "--apcontainer-version", str(version), "--install-path"]
    wrong_name = destination.with_name("renamed.apworld")
    wrong_name.parent.mkdir()
    wrong_name.write_bytes(b"previous")
    rejected = subprocess.run([*args, str(wrong_name)], capture_output=True, text=True, check=False)
    assert rejected.returncode != 0
    assert "Install destination must be named kirbyam.apworld" in rejected.stderr
    assert wrong_name.read_bytes() == b"previous"
    assert not (package_source / "kirbyam.apworld").exists()

    valid = subprocess.run([*args, str(destination)], capture_output=True, text=True, check=False)
    assert valid.returncode == 0, valid.stderr
    assert destination.read_bytes() == (package_source / "kirbyam.apworld").read_bytes()
    container = APWorldContainer(str(destination))
    # Simulate the corresponding stock container reader for a future format.
    container.version = version  # type: ignore[misc]
    container.read()
    assert container.world_version == (0, 6, 0)
    assert container.minimum_ap_version == (0, 6, 8)
    assert container.maximum_ap_version == (9, 0, 0)
    assert zipimport.zipimporter(str(destination)).find_spec("worlds.kirbyam") is not None


@pytest.mark.parametrize("bad_name", ["renamed.apworld", "kirbyam.zip", "kirbyam.APWORLD"])
def test_install_rejects_mismatched_destination(package_source: Path, tmp_path: Path, bad_name: str) -> None:
    artifact = build_apworld_in_place(package_source, "kirbyam")
    destination = tmp_path / bad_name
    destination.write_bytes(b"previous")
    with pytest.raises(SystemExit, match="Cannot install APWorld"):
        install_apworld(artifact, destination)
    assert destination.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize(("key", "value"), [
    ("world_version", "0.6"),
    ("minimum_ap_version", None),
    ("maximum_ap_version", "0.6.0.rc1"),
    ("minimum_ap_version", "1.0.1"),
])
def test_invalid_manifest_versions_cannot_replace_build_or_install(
    package_source: Path, tmp_path: Path, key: str, value: Any
) -> None:
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    manifest_path = package_source / "archipelago.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest.update(minimum_ap_version="0.6.8", maximum_ap_version="1.0.0")
    manifest[key] = value
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SystemExit, match=key):
        build_apworld_in_place(package_source, "kirbyam")
    assert_previous_package_untouched(package_source, previous)

    package = package_source / "kirbyam.apworld"
    installed = tmp_path / "installed/kirbyam.apworld"
    install_apworld(package, installed)
    candidate = tmp_path / "candidate.apworld"
    with zipfile.ZipFile(package) as original, zipfile.ZipFile(candidate, "w") as archive:
        for name in original.namelist():
            data = (json.dumps(dict(manifest, version=7, compatible_version=7))
                    if name.endswith("/archipelago.json") else original.read(name))
            archive.writestr(name, data)
    with pytest.raises(SystemExit, match=key):
        install_apworld(candidate, installed)
    assert_previous_package_untouched(installed.parent, previous)


def test_package_includes_only_runtime_assets(package_source: Path) -> None:
    art = "docs/color-palettes-custom-1.png"
    excluded = {
        "build.py", "local_settings.py", "data/local_credentials.json",
        "save_states/room.State", "test/test_rules.py", "tools/audit.py",
        "dev-docs/playtest.json", "kirby_ap_payload/patch_rom.log",
        "kirby_ap_payload/rom_path.tmp", "kirby_ap_payload/rom_path_eu.tmp",
        "kirby_ap_payload/local.gba", "data/scratch.log",
        "data/.DS_Store", "__pycache__/rules.pyc", "docs/build-dependency-inventory.md", "docs/color-palette-local.png",
    }
    for name in excluded:
        path = package_source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    with zipfile.ZipFile(build_apworld_in_place(package_source, "kirbyam")) as archive:
        names = set(archive.namelist())
        assert names == {f"kirbyam/{path}" for path in (*_REQUIRED_PACKAGE_PATHS, art)}
        assert "kirbyam/docs/setup_en.md" in names
        assert "kirbyam/mgba/connector_bizhawkclient_mgba.lua" in names
        assert "kirbyam/kirby_ap_payload/thumb_branch.py" in names


def test_package_rejects_linked_required_resource_directories(package_source: Path, tmp_path: Path) -> None:
    external = tmp_path / "other-data"
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    (package_source / "data").rename(external)
    try:
        (package_source / "data").symlink_to(external, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("directory symlinks are not available")
    with pytest.raises(SystemExit, match="data/locations[.]json"):
        build_apworld_in_place(package_source, "kirbyam")
    assert_previous_package_untouched(package_source, previous)


@pytest.mark.parametrize("name", [
    "archipelago.json",
    "client.py",
    "data/base_patch_us.bsdiff4",
    "data/base_patch_eu.bsdiff4",
    "data/base_patch_us-vc.bsdiff4",
    "data/base_patch_eu-vc.bsdiff4",
    "data/base_patch_jp-rev1.bsdiff4",
    "rom_profiles/us.json",
    "rom_profiles/eu.json",
    "rom_profiles/us-vc.json",
    "rom_profiles/eu-vc.json",
    "rom_profiles/jp-rev1.json",
    "mgba/connector_bizhawkclient_mgba.lua",
])
def test_package_rejects_missing_required_member(package_source: Path, name: str) -> None:
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    (package_source / name).unlink()
    with pytest.raises(SystemExit, match="required files") as exc_info:
        build_apworld_in_place(package_source, "kirbyam")
    assert name in str(exc_info.value)
    assert_previous_package_untouched(package_source, previous)


@pytest.mark.parametrize("asset_state", ["missing", "empty"])
def test_package_rejects_unusable_gallery_image(package_source: Path, asset_state: str) -> None:
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    image = package_source / "docs/color-palettes-custom-1.png"
    if asset_state == "missing":
        image.unlink()
    else:
        image.write_bytes(b"")
    with pytest.raises(SystemExit, match="required palette images") as exc_info:
        build_apworld_in_place(package_source, "kirbyam")
    assert image.name in str(exc_info.value)
    assert_previous_package_untouched(package_source, previous)


@pytest.mark.parametrize("destination", [
    "./color-palette-blue.png",
    'color-palette-blue.png "Blue preview"',
    "<./color-palette-blue.png> 'Blue preview'",
    "./color-palette-blue.png (Blue preview)",
    '\n./color-palette-blue.png\n"Blue preview"\n',
])
def test_package_resolves_relative_gallery_links_with_titles(
    package_source: Path, destination: str
) -> None:
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    (package_source / "docs/color-palettes.md").write_text(
        f"![Original](color-palettes-custom-1.png)\n[Blue]({destination})\n"
    )
    with pytest.raises(SystemExit, match=r"missing.*[\s\S]*color-palette-blue[.]png"):
        build_apworld_in_place(package_source, "kirbyam")
    assert_previous_package_untouched(package_source, previous)

    (package_source / "docs/color-palette-blue.png").write_bytes(b"image")
    with zipfile.ZipFile(build_apworld_in_place(package_source, "kirbyam")) as archive:
        assert "kirbyam/docs/color-palette-blue.png" in archive.namelist()


@pytest.mark.parametrize("unsupported", [
    "[Blue][blue]\n[blue]: color-palette-blue.png",
    "[Blue][blue]\n[blue]:\n  color-palette-blue.png",
    '<img src="./color-palette-blue.png">',
    '[Blue](subdir/color-palette-blue.png "Blue preview")',
])
def test_package_rejects_unsupported_local_gallery_links(
    package_source: Path, unsupported: str
) -> None:
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    (package_source / "docs/color-palettes.md").write_text(
        f"![Original](color-palettes-custom-1.png)\n{unsupported}\n"
    )
    with pytest.raises(SystemExit, match=r"(?:inline Markdown links|Unsupported local palette image link)"):
        build_apworld_in_place(package_source, "kirbyam")
    assert_previous_package_untouched(package_source, previous)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_build_and_install_honor_umask_and_preserve_existing_modes(
    package_source: Path, tmp_path: Path
) -> None:
    install_path = tmp_path / "custom_worlds/kirbyam.apworld"
    previous_umask = os.umask(0o022)
    try:
        artifact = build_apworld_in_place(package_source, "kirbyam")
        install_apworld(artifact, install_path)
        assert stat.S_IMODE(artifact.stat().st_mode) == 0o644
        assert stat.S_IMODE(install_path.stat().st_mode) == 0o644

        artifact.chmod(0o600)
        install_path.chmod(0o640)
        build_apworld_in_place(package_source, "kirbyam", 8)
        install_apworld(artifact, install_path)
        assert stat.S_IMODE(artifact.stat().st_mode) == 0o600
        assert stat.S_IMODE(install_path.stat().st_mode) == 0o640
        assert artifact.read_bytes() == install_path.read_bytes()
    finally:
        os.umask(previous_umask)


@pytest.mark.parametrize("patch_member", [
    "data/base_patch_us.bsdiff4",
    "data/base_patch_eu.bsdiff4",
    "data/base_patch_us-vc.bsdiff4",
    "data/base_patch_eu-vc.bsdiff4",
    "data/base_patch_jp-rev1.bsdiff4",
])
def test_package_rejects_empty_base_patch(package_source: Path, patch_member: str) -> None:
    (package_source / patch_member).write_bytes(b"")
    with pytest.raises(SystemExit, match=r"base_patch_(?:us|eu|us-vc|eu-vc|jp-rev1)[.]bsdiff4 is empty"):
        build_apworld_in_place(package_source, "kirbyam")
    assert not (package_source / "kirbyam.apworld").exists()


@pytest.mark.parametrize("member", [
    "mgba/connector_bizhawkclient_mgba.lua", "mgba_launcher.py", "data/locations.json",
])
def test_build_and_install_reject_empty_runtime_member(
    package_source: Path, tmp_path: Path, member: str
) -> None:
    artifact = build_apworld_in_place(package_source, "kirbyam")
    previous = artifact.read_bytes()
    installed = tmp_path / "custom_worlds/kirbyam.apworld"
    install_apworld(artifact, installed)

    (package_source / member).write_bytes(b"")
    with pytest.raises(SystemExit, match="empty required APWorld members") as error:
        build_apworld_in_place(package_source, "kirbyam")
    assert member in str(error.value)
    assert_previous_package_untouched(package_source, previous)

    # A separately supplied ZIP can pass the CRC check and still be unusable.
    candidate = tmp_path / "candidate.apworld"
    with zipfile.ZipFile(artifact) as good, zipfile.ZipFile(candidate, "w") as bad:
        for name in good.namelist():
            bad.writestr(name, b"" if name == f"kirbyam/{member}" else good.read(name))
    with zipfile.ZipFile(candidate) as bad:
        assert bad.testzip() is None
    with pytest.raises(SystemExit, match="empty required APWorld members") as error:
        install_apworld(candidate, installed)
    assert member in str(error.value)
    assert_previous_package_untouched(installed.parent, previous)


@pytest.mark.parametrize(("member", "content"), [
    ("data/locations.json", b'{ "unfinished":'),
    ("data/regions/rooms.json", b'{"invalid": NaN}'),
    ("data/full_completion.json", b'null'),
    ("rules.py", b'def broken(:'),
])
def test_build_and_install_reject_unreadable_runtime_members(
    package_source: Path, tmp_path: Path, member: str, content: bytes
) -> None:
    artifact = build_apworld_in_place(package_source, "kirbyam")
    previous = artifact.read_bytes()
    installed = tmp_path / "custom_worlds/kirbyam.apworld"
    install_apworld(artifact, installed)

    (package_source / member).write_bytes(content)
    with pytest.raises(SystemExit, match="staged ZIP failed validation") as error:
        build_apworld_in_place(package_source, "kirbyam")
    assert member in str(error.value)
    assert_previous_package_untouched(package_source, previous)

    candidate = tmp_path / "candidate.apworld"
    with zipfile.ZipFile(artifact) as good, zipfile.ZipFile(candidate, "w") as bad:
        for name in good.namelist():
            bad.writestr(name, content if name == f"kirbyam/{member}" else good.read(name))
    with zipfile.ZipFile(candidate) as bad:
        assert bad.testzip() is None
    with pytest.raises(SystemExit, match="staged ZIP failed validation") as error:
        install_apworld(candidate, installed)
    assert member in str(error.value)
    assert_previous_package_untouched(installed.parent, previous)


@pytest.mark.skipif(os.name == "nt", reason="non-Windows toolchain discovery")
def test_packaging_keeps_non_windows_path_even_with_windows_candidates(tmp_path: Path) -> None:
    existing = tmp_path / "Microsoft/WinGet/Links"
    existing.mkdir(parents=True)
    env = {"PATH": os.pathsep.join(("/usr/bin", "/opt/toolchain/bin")), "LOCALAPPDATA": str(tmp_path)}
    assert build._augment_toolchain_path(env) == env


def test_package_allows_intentionally_empty_payload_package_marker(package_source: Path) -> None:
    member = "kirby_ap_payload/__init__.py"
    (package_source / member).write_bytes(b"")
    artifact = build_apworld_in_place(package_source, "kirbyam")
    with zipfile.ZipFile(artifact) as package:
        assert package.read(f"kirbyam/{member}") == b""


def test_package_leaves_previous_output_when_zip_validation_fails(
    package_source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = build_apworld_in_place(package_source, "kirbyam").read_bytes()
    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda _: "kirbyam/data/locations.json")
    with pytest.raises(SystemExit, match="staged ZIP failed validation"):
        build_apworld_in_place(package_source, "kirbyam")
    assert_previous_package_untouched(package_source, previous)


def test_install_replaces_existing_archive_with_verified_copy(
    package_source: Path, tmp_path: Path
) -> None:
    install_path = tmp_path / "custom_worlds" / "kirbyam.apworld"
    install_apworld(build_apworld_in_place(package_source, "kirbyam", 7), install_path)
    previous = install_path.read_bytes()
    artifact = build_apworld_in_place(package_source, "kirbyam", 8)
    assert artifact.read_bytes() != previous

    install_apworld(artifact, install_path)

    assert install_path.read_bytes() == artifact.read_bytes()
    assert not list(install_path.parent.glob(".kirbyam.apworld.*.tmp"))


@pytest.mark.parametrize(("change", "reason"), [
    ("unrelated-zip", "expected one APWorld package directory"),
    ("wrong-game", "manifest does not identify"),
    ("missing-runtime", "missing required members"),
    ("missing-palette", "missing required palette images"),
    ("unexpected-member", "unexpected APWorld members"),
])
def test_install_rejects_crc_valid_non_apworld_and_preserves_previous(
    package_source: Path, tmp_path: Path, change: str, reason: str
) -> None:
    artifact = build_apworld_in_place(package_source, "kirbyam")
    install_path = tmp_path / "custom_worlds/kirbyam.apworld"
    install_apworld(artifact, install_path)
    previous = install_path.read_bytes()
    candidate = tmp_path / "candidate.apworld"
    with zipfile.ZipFile(artifact) as good, zipfile.ZipFile(candidate, "w") as bad:
        if change == "unrelated-zip":
            bad.writestr("note.txt", "not an APWorld")
        else:
            excluded = {
                "missing-runtime": "kirbyam/__init__.py",
                "missing-palette": "kirbyam/docs/color-palettes-custom-1.png",
            }.get(change)
            for name in good.namelist():
                if name == excluded:
                    continue
                data = good.read(name)
                if change == "wrong-game" and name.endswith("/archipelago.json"):
                    data = data.replace(build.KIRBY_GAME_NAME.encode(), b"Different World")
                bad.writestr(name, data)
            if change == "unexpected-member":
                bad.writestr("kirbyam/extra.txt", "not part of the bundle")
    with zipfile.ZipFile(candidate) as bad:
        assert bad.testzip() is None
    with pytest.raises(SystemExit, match=reason):
        install_apworld(candidate, install_path)
    assert_previous_package_untouched(install_path.parent, previous)


@pytest.mark.parametrize("failure", ["partial-copy", "corrupt-copy", "replace"])
def test_failed_install_preserves_previous_archive(
    package_source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    artifact = build_apworld_in_place(package_source, "kirbyam")
    install_path = tmp_path / "custom_worlds" / "kirbyam.apworld"
    install_apworld(artifact, install_path)
    previous = install_path.read_bytes()
    artifact = build_apworld_in_place(package_source, "kirbyam", 8)

    def copy_file(source: Path, destination: Path) -> None:
        destination.write_bytes(source.read_bytes()[:64])
        if failure == "partial-copy":
            raise OSError(errno.ENOSPC, "disk full")

    def replace_file(staged: Path, destination: Path) -> None:
        assert staged.parent == destination.parent
        assert destination.read_bytes() == previous
        raise PermissionError(errno.EACCES, "in use")

    if failure == "replace":
        monkeypatch.setattr(type(install_path), "replace", replace_file)
        with pytest.raises(PermissionError, match="in use"):
            install_apworld(artifact, install_path)
    else:
        monkeypatch.setattr("shutil.copyfile", copy_file)
        if failure == "partial-copy":
            with pytest.raises(OSError) as exc_info:
                install_apworld(artifact, install_path)
            assert exc_info.value.errno == errno.ENOSPC
        else:
            with pytest.raises(SystemExit, match="staged ZIP failed validation"):
                install_apworld(artifact, install_path)

    assert_previous_package_untouched(install_path.parent, previous)


def test_dynamic_starting_color_can_be_pickled_for_webhost() -> None:
    for color in StartingKirbyColor.name_lookup:
        value = StartingKirbyColor(color)
        restored = pickle.loads(pickle.dumps(value))
        assert type(restored) is StartingKirbyColor
        assert restored.value == color


def test_built_apworld_generates_single_and_multi_player_archives(tmp_path: Path) -> None:
    """Exercise the installed ZIP, including room sanity, not a loose-source import."""
    import shutil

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
    installed = runtime / 'custom_worlds/kirbyam.apworld'
    install_apworld(artifact, installed)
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
    result = subprocess.run(
        [sys.executable, '-c', bootstrap, str(world_root / 'tools/verify_packaged_generation.py'),
         '--apworld', str(installed), '--output', str(tmp_path / 'modern'),
         '--current-features', '--seeds', '526'],
        cwd=runtime, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout[-8000:]
    summary = json.loads((tmp_path / 'modern/summary.json').read_text())
    assert summary['archives'] == 3
    assert summary['option_values']['goal'] == ['4', '5', '6']


def test_packaged_data_listing_uses_a_package_anchor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Enforce Python 3.11's package-only resources contract on newer Python too."""
    import importlib
    data_module = importlib.import_module("worlds.kirbyam.data")
    real_files = data_module.resources.files

    def package_only_files(anchor: str) -> Any:
        module = importlib.import_module(anchor)
        spec = module.__spec__
        if spec is None or spec.submodule_search_locations is None:
            raise TypeError(f"{anchor!r} is not a package")
        return real_files(anchor)

    # The direct filesystem fast path is unavailable inside an APWorld ZIP.
    monkeypatch.setattr(data_module, "__file__", str(tmp_path / "kirbyam.apworld/kirbyam/data.py"))
    monkeypatch.setattr(data_module.resources, "files", package_only_files)
    assert "rooms.json" in data_module._list_data_files("regions")


def test_packaged_verifier_uses_effective_second_player_room_sanity() -> None:
    from ..tools import verify_packaged_generation as verifier

    # Matrix case 5 has RoomSanity off in the base profile, but on for player 2.
    options = dict(verifier.matrix_cases())[5]
    assert verifier.expected_rejection(verifier.player_profiles(options, 1)) is None
    assert verifier.expected_rejection(verifier.player_profiles(options, 2)) == "room16_shuffled_no_ability"
    assert verifier.expected_rejection(verifier.player_profiles(
        dict(options, ability_randomization_mode=2), 2)) is None


@pytest.mark.parametrize(("expected", "reason", "full_completion", "failure"), [
    (None, None, False, None),
    ("room16_shuffled_no_ability", "room16_shuffled_no_ability", False, None),
    (None, "room16_shuffled_no_ability", False, "rejection"),
    ("room16_shuffled_no_ability", "room16_live_random_unsupported", False, "rejection"),
    ("room16_shuffled_no_ability", "room16_shuffled_no_ability", True, "rejection"),
    ("room16_shuffled_no_ability", "unrelated_failure", False, "other"),
    ("room16_shuffled_no_ability", None, False, "success"),
])
def test_packaged_verifier_only_accepts_expected_room16_rejection(
    expected: str | None, reason: str | None, full_completion: bool, failure: str | None
) -> None:
    from ..generation_logging import source_planning_failure
    from ..logic_aware_shuffle import KirbyAmRoom16SourceError
    from ..tools.verify_packaged_generation import verify_generation

    def generate() -> None:
        if reason == "unrelated_failure":
            raise ValueError(reason)
        if reason is not None:
            raise source_planning_failure(KirbyAmRoom16SourceError(reason), reason,
                                          full_completion=full_completion)

    if failure == "success":
        with pytest.raises(AssertionError, match="Generation succeeded but expected"):
            verify_generation(generate, KirbyAmRoom16SourceError, expected)
    elif failure == "rejection":
        assert reason is not None
        with pytest.raises(KirbyAmRoom16SourceError, match=reason):
            verify_generation(generate, KirbyAmRoom16SourceError, expected)
    elif failure == "other":
        assert reason is not None
        with pytest.raises(ValueError, match=reason):
            verify_generation(generate, KirbyAmRoom16SourceError, expected)
    else:
        assert verify_generation(generate, KirbyAmRoom16SourceError, expected) is (expected is None)


@pytest.mark.parametrize("patch_member", [
    "data/base_patch_us.bsdiff4",
    "data/base_patch_eu.bsdiff4",
    "data/base_patch_us-vc.bsdiff4",
    "data/base_patch_eu-vc.bsdiff4",
    "data/base_patch_jp-rev1.bsdiff4",
])
@pytest.mark.parametrize("broken_patch", [
    b"not a bsdiff patch",
    _minimal_patch()[:-1],
    _minimal_patch(output_size=5),
    _minimal_patch()[:-1] + b"!extra bytes",
])
def test_broken_rom_patch_cannot_replace_good_build_or_install(
    package_source: Path, tmp_path: Path, patch_member: str, broken_patch: bytes
) -> None:
    package = build_apworld_in_place(package_source, "kirbyam")
    previous = package.read_bytes()
    installed = tmp_path / "installed" / "kirbyam.apworld"
    install_apworld(package, installed)

    (package_source / patch_member).write_bytes(broken_patch)
    with pytest.raises(SystemExit, match=re.escape(patch_member)):
        build_apworld_in_place(package_source, "kirbyam")
    assert_previous_package_untouched(package_source, previous)

    candidate = tmp_path / "candidate.apworld"
    target_suffix = f"/{patch_member}"
    with zipfile.ZipFile(package) as original, zipfile.ZipFile(candidate, "w") as archive:
        for name in original.namelist():
            archive.writestr(name, broken_patch if name.endswith(target_suffix) else original.read(name))
    with pytest.raises(SystemExit, match=re.escape(patch_member)):
        install_apworld(candidate, installed)
    assert_previous_package_untouched(installed.parent, previous)
