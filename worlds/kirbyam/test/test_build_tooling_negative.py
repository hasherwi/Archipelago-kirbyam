"""Negative-path tests for KirbyAM build tooling (build.py).

Covers the key failure modes required by issue #306:
- Missing/invalid manifest (archipelago.json).
- Missing patch_rom.py script.
- Missing data/ output directory.
- Invalid CLI argument combinations (--source-type arg without --rom, uppercase world name).
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import pytest


BUILD_PY_PATH = Path(__file__).resolve().parents[1] / "build.py"
_build_spec = importlib.util.spec_from_file_location("kirbyam_build", BUILD_PY_PATH)
if _build_spec is None or _build_spec.loader is None:
    raise RuntimeError(f"Failed to load build module from {BUILD_PY_PATH}")
build_mod = importlib.util.module_from_spec(_build_spec)
_build_spec.loader.exec_module(build_mod)


# ── load_json ─────────────────────────────────────────────────────────────────

def test_load_json_missing_file(tmp_path: Path) -> None:
    """Missing JSON file raises SystemExit with an actionable 'Missing manifest' message."""
    with pytest.raises(SystemExit) as exc_info:
        build_mod.load_json(tmp_path / "archipelago.json")
    assert "Missing manifest" in str(exc_info.value)


def test_load_json_invalid_json(tmp_path: Path) -> None:
    """Malformed JSON raises SystemExit with a descriptive message."""
    bad_json = tmp_path / "archipelago.json"
    bad_json.write_text("{ this is not valid json }", encoding="utf-8")
    with pytest.raises(SystemExit) as exc_info:
        build_mod.load_json(bad_json)
    assert "Invalid JSON" in str(exc_info.value)


# ── run_patch_rom ─────────────────────────────────────────────────────────────

def test_run_patch_rom_missing_patch_script(tmp_path: Path) -> None:
    """Missing kirby_ap_payload/patch_rom.py raises SystemExit with an actionable message."""
    (tmp_path / "data").mkdir()
    # kirby_ap_payload/ dir does not exist → patch_rom.py cannot be found
    with pytest.raises(SystemExit) as exc_info:
        build_mod.run_patch_rom(tmp_path, source_type="file", rom_arg=None)
    assert "patch_rom.py not found" in str(exc_info.value)


@pytest.mark.parametrize("region", ["us", "eu"])
@pytest.mark.parametrize(("source", "rom"), [("file", None), ("arg", "clean USA.gba")])
def test_run_patch_rom_passes_input_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, rom: str | None, region: str
) -> None:
    payload_dir = tmp_path / "kirby_ap_payload"
    payload_dir.mkdir()
    patch_script = payload_dir / "patch_rom.py"
    patch_script.touch()
    data = tmp_path / "data"
    data.mkdir()

    def run(argv: list[str], **kwargs: Any) -> object:
        assert argv == [
            sys.executable,
            str(patch_script),
            "--region",
            region,
            "--source-type",
            source,
            *([rom] if rom else []),
        ]
        assert Path(kwargs["cwd"]) == payload_dir
        (data / f"base_patch_{region}.bsdiff4").touch()
        return build_mod.subprocess.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr(build_mod.subprocess, "run", run)
    build_mod.run_patch_rom(tmp_path, source, rom, region=region)


def test_run_patch_rom_missing_data_dir(tmp_path: Path) -> None:
    """Missing data/ output directory raises SystemExit before any subprocess call."""
    (tmp_path / "kirby_ap_payload").mkdir()
    (tmp_path / "kirby_ap_payload" / "patch_rom.py").write_text("# placeholder")
    # data/ is intentionally absent
    with pytest.raises(SystemExit) as exc_info:
        build_mod.run_patch_rom(tmp_path, source_type="file", rom_arg=None)
    assert "Missing data folder" in str(exc_info.value)


def test_run_patch_rom_source_type_arg_without_rom(tmp_path: Path) -> None:
    """--source-type arg without a ROM path raises SystemExit before any subprocess call."""
    (tmp_path / "data").mkdir()
    (tmp_path / "kirby_ap_payload").mkdir()
    (tmp_path / "kirby_ap_payload" / "patch_rom.py").write_text("# placeholder")
    with pytest.raises(SystemExit) as exc_info:
        build_mod.run_patch_rom(tmp_path, source_type="arg", rom_arg=None)
    assert "did not provide --rom" in str(exc_info.value)


# ── main() top-level guards ───────────────────────────────────────────────────

def test_build_main_uppercase_world_name() -> None:
    """Uppercase characters in --world raise SystemExit before any filesystem access."""
    orig = sys.argv
    sys.argv = ["build.py", "--world", "KirbyAM", "--skip-patch"]
    try:
        with pytest.raises(SystemExit) as exc_info:
            build_mod.main()
        assert "lowercase" in str(exc_info.value)
    finally:
        sys.argv = orig


def test_build_main_missing_manifest(tmp_path: Path) -> None:
    """Missing archipelago.json next to build.py raises SystemExit."""
    orig_argv = sys.argv
    orig_file = build_mod.__file__
    orig_cwd = Path.cwd()
    fake_script = tmp_path / "build.py"
    fake_script.write_text("# placeholder\n", encoding="utf-8")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    sys.argv = ["build.py", "--skip-patch"]
    os.chdir(run_dir)
    try:
        build_mod.__file__ = str(fake_script)
        with pytest.raises(SystemExit) as exc_info:
            build_mod.main()
        assert "manifest" in str(exc_info.value).lower() or "archipelago.json" in str(exc_info.value)
    finally:
        build_mod.__file__ = orig_file
        os.chdir(orig_cwd)
        sys.argv = orig_argv


def test_build_main_still_fails_when_make_missing_and_no_existing_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an existing base patch, toolchain-missing patch build still fails fast."""
    world_root = tmp_path
    (world_root / "data").mkdir()
    (world_root / "archipelago.json").write_text("{}\n", encoding="utf-8")
    payload_dir = world_root / "kirby_ap_payload"
    payload_dir.mkdir()
    rom_path = world_root / "base.gba"
    rom_path.write_bytes(b"rom")
    (payload_dir / "rom_path.tmp").write_text(str(rom_path), encoding="utf-8")

    fake_script = world_root / "build.py"
    fake_script.write_text("# placeholder\n", encoding="utf-8")

    def _raise_make_missing(*_args: object, **_kwargs: object) -> None:
        raise SystemExit("patch_rom.py failed.\nError: 'make' was not found on PATH.")

    monkeypatch.setattr(build_mod, "run_patch_rom", _raise_make_missing)

    orig_argv = sys.argv
    orig_file = build_mod.__file__
    orig_cwd = Path.cwd()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    sys.argv = ["build.py"]
    os.chdir(run_dir)
    try:
        build_mod.__file__ = str(fake_script)
        with pytest.raises(SystemExit) as exc_info:
            build_mod.main()
        assert "make" in str(exc_info.value)
    finally:
        build_mod.__file__ = orig_file
        os.chdir(orig_cwd)
        sys.argv = orig_argv


# ── interactive argument preparation ─────────────────────────────────────────

def test_prepare_args_prompts_for_missing_rom_when_source_type_arg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rom_path = tmp_path / "base.gba"
    rom_path.write_bytes(b"rom")

    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=None,
        skip_patch=False,
        non_interactive=False,
    )

    monkeypatch.setattr(build_mod, "_can_prompt", lambda _non_interactive: True)
    monkeypatch.setattr(build_mod, "_prompt_existing_file", lambda _prompt: str(rom_path))

    prepared = build_mod._prepare_args_for_patch(args, tmp_path)
    assert prepared.rom == str(rom_path)


def test_prepare_args_non_interactive_missing_rom_fails(tmp_path: Path) -> None:
    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=None,
        skip_patch=False,
        non_interactive=True,
    )

    with pytest.raises(SystemExit) as exc_info:
        build_mod._prepare_args_for_patch(args, tmp_path)
    assert "did not provide --rom" in str(exc_info.value)


def test_prepare_args_non_interactive_invalid_rom_fails(tmp_path: Path) -> None:
    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=str(tmp_path / "missing.gba"),
        skip_patch=False,
        non_interactive=True,
    )

    with pytest.raises(SystemExit) as exc_info:
        build_mod._prepare_args_for_patch(args, tmp_path)
    assert "must point to an existing base ROM file" in str(exc_info.value)


def test_prepare_args_interactive_invalid_rom_repompts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    valid_rom = tmp_path / "valid.gba"
    valid_rom.write_bytes(b"rom")

    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=str(tmp_path / "missing.gba"),
        skip_patch=False,
        non_interactive=False,
    )

    monkeypatch.setattr(build_mod, "_can_prompt", lambda _non_interactive: True)
    monkeypatch.setattr(build_mod, "_prompt_existing_file", lambda _prompt: str(valid_rom))

    prepared = build_mod._prepare_args_for_patch(args, tmp_path)
    assert prepared.rom == str(valid_rom)


def test_prepare_args_file_source_missing_rom_path_tmp_fails_fast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload_dir = tmp_path / "kirby_ap_payload"
    payload_dir.mkdir()

    args = build_mod.argparse.Namespace(
        source_type="file",
        rom=None,
        skip_patch=False,
        non_interactive=False,
    )

    monkeypatch.setattr(build_mod, "_can_prompt", lambda _non_interactive: True)

    with pytest.raises(SystemExit) as exc_info:
        build_mod._prepare_args_for_patch(args, tmp_path)
    assert "rom_path.tmp" in str(exc_info.value)


def test_prepare_args_file_source_non_interactive_missing_rom_path_tmp_fails_fast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload_dir = tmp_path / "kirby_ap_payload"
    payload_dir.mkdir()

    args = build_mod.argparse.Namespace(
        source_type="file",
        rom=None,
        skip_patch=False,
        non_interactive=True,
    )

    monkeypatch.setattr(build_mod, "_can_prompt", lambda _non_interactive: False)

    with pytest.raises(SystemExit) as exc_info:
        build_mod._prepare_args_for_patch(args, tmp_path)
    assert "rom_path.tmp" in str(exc_info.value)


def test_prepare_args_skip_patch_does_not_require_rom(tmp_path: Path) -> None:
    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=None,
        skip_patch=True,
        non_interactive=True,
    )

    prepared = build_mod._prepare_args_for_patch(args, tmp_path)
    assert prepared.rom is None


def test_prepare_args_file_source_accepts_relative_rom_path_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload_dir = tmp_path / "kirby_ap_payload"
    payload_dir.mkdir()
    rom_path = payload_dir / "base.gba"
    rom_path.write_bytes(b"rom")
    (payload_dir / "rom_path.tmp").write_text("'base.gba'\n", encoding="utf-8")

    args = build_mod.argparse.Namespace(
        source_type="file",
        rom=None,
        skip_patch=False,
        non_interactive=True,
    )

    # Non-interactive mode should accept valid rom_path.tmp without prompting/fallback.
    monkeypatch.setattr(build_mod, "_can_prompt", lambda _non_interactive: False)

    prepared = build_mod._prepare_args_for_patch(args, tmp_path)
    assert prepared.source_type == "file"
    assert prepared.rom is None


@pytest.mark.parametrize("skip_patch", [False, True])
def test_main_only_reuses_existing_patch_when_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skip_patch: bool
) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    (tmp_path / "archipelago.json").write_text("{}")
    (tmp_path / "data").mkdir()
    prior_patch = tmp_path / "data/base_patch_us.bsdiff4"
    prior_patch.write_bytes(b"existing patch")
    args = SimpleNamespace(
        world="kirbyam", skip_patch=skip_patch, source_type="file", rom=None,
        skip_install=True, install_path=None, apcontainer_version=8,
    )
    monkeypatch.setattr(build_mod, "__file__", str(tmp_path / "build.py"))
    monkeypatch.setattr(build_mod, "parse_args", lambda: args)
    monkeypatch.setattr(build_mod, "_prepare_args_for_patch", lambda args, _: args)
    rebuild = Mock(side_effect=SystemExit("'make' was not found on PATH"))
    package = Mock(return_value=tmp_path / "kirbyam.apworld")
    monkeypatch.setattr(build_mod, "run_patch_rom", rebuild)
    monkeypatch.setattr(build_mod, "build_apworld_in_place", package)
    if skip_patch:
        build_mod.main()
        rebuild.assert_not_called()
        package.assert_called_once_with(tmp_path, "kirbyam", 8)
    else:
        with pytest.raises(SystemExit, match="make.*not found"):
            build_mod.main()
        rebuild.assert_called_once()
        package.assert_not_called()
    assert prior_patch.read_bytes() == b"existing patch"


# ── multi-region build discovery & resolution ─────────────────────────────────

def _write_fake_profiles(world_root: Path, codes: dict[str, str] | None = None) -> None:
    import json

    profiles_dir = world_root / "rom_profiles"
    profiles_dir.mkdir(exist_ok=True)
    for region, code in (codes or {"us": "B8KE", "eu": "B8KP"}).items():
        (profiles_dir / f"{region}.json").write_text(
            json.dumps({"provenance": {"game_code": code}}),
            encoding="utf-8",
        )


def _write_fake_rom(path: Path, game_code: bytes) -> Path:
    buf = bytearray(0xC0)
    buf[0xAC:0xB0] = game_code
    path.write_bytes(buf)
    return path


def test_discover_rom_regions_orders_us_last_and_ignores_invalid(tmp_path: Path) -> None:
    assert build_mod.discover_rom_regions(tmp_path) == ("us",)
    _write_fake_profiles(tmp_path, {"us": "B8KE", "jp": "B8KJ", "eu": "B8KP"})
    (tmp_path / "rom_profiles" / "BAD!.json").write_text("{}", encoding="utf-8")
    assert build_mod.discover_rom_regions(tmp_path) == ("eu", "jp", "us")


def test_run_patch_roms_builds_each_region_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str, str | None]] = []

    def fake_run_patch_rom(
        world_root: Path, source_type: str, rom_arg: str | None, *, region: str = "us"
    ) -> None:
        calls.append((region, source_type, rom_arg))

    monkeypatch.setattr(build_mod, "run_patch_rom", fake_run_patch_rom)
    build_mod.run_patch_roms(
        tmp_path,
        source_type="arg",
        regions=("eu", "us"),
        rom_by_region={"eu": "/tmp/eu.gba", "us": "/tmp/us.gba"},
    )
    assert calls == [("eu", "arg", "/tmp/eu.gba"), ("us", "arg", "/tmp/us.gba")]


def test_prepare_args_multi_region_arg_explicit_and_autodetect(tmp_path: Path) -> None:
    _write_fake_profiles(tmp_path)
    us_rom = _write_fake_rom(tmp_path / "us.gba", b"B8KE")
    eu_rom = _write_fake_rom(tmp_path / "eu.gba", b"B8KP")

    explicit_args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=[f"us={us_rom}", f"eu={eu_rom}"],
        region=None,
        skip_patch=False,
        non_interactive=True,
    )
    prepared_explicit = build_mod._prepare_args_for_patch(explicit_args, tmp_path)
    assert prepared_explicit.regions == ("eu", "us")
    assert prepared_explicit.rom_by_region == {
        "eu": str(eu_rom.resolve()),
        "us": str(us_rom.resolve()),
    }

    auto_args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=[str(us_rom), str(eu_rom)],
        region=None,
        skip_patch=False,
        non_interactive=True,
    )
    prepared_auto = build_mod._prepare_args_for_patch(auto_args, tmp_path)
    assert prepared_auto.rom_by_region == {
        "eu": str(eu_rom.resolve()),
        "us": str(us_rom.resolve()),
    }


@pytest.mark.parametrize(
    ("rom_specs", "regions", "match"),
    [
        (["us=a.gba", "us=b.gba"], None, "Duplicate --rom"),
        (["jp=a.gba"], None, "Unsupported ROM region"),
        (["eu=a.gba"], ["us"], "excluded by --region"),
        (["unknown_header"], None, "Could not determine ROM region"),
        (["us_one"], None, "did not provide --rom for region 'eu'"),
    ],
)
def test_prepare_args_multi_region_arg_rejections(
    tmp_path: Path, rom_specs: list[str], regions: list[str] | None, match: str
) -> None:
    _write_fake_profiles(tmp_path)
    us_rom = _write_fake_rom(tmp_path / "us.gba", b"B8KE")
    unknown_rom = _write_fake_rom(tmp_path / "other.gba", b"XXXX")
    resolved_specs = [
        str(unknown_rom) if spec == "unknown_header" else str(us_rom) if spec == "us_one" else spec
        for spec in rom_specs
    ]
    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=resolved_specs,
        region=regions,
        skip_patch=False,
        non_interactive=True,
    )
    with pytest.raises(SystemExit, match=match):
        build_mod._prepare_args_for_patch(args, tmp_path)


def test_prepare_args_multi_region_prompts_for_missing_region(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_fake_profiles(tmp_path)
    us_rom = _write_fake_rom(tmp_path / "us.gba", b"B8KE")
    eu_rom = _write_fake_rom(tmp_path / "eu.gba", b"B8KP")
    args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=[f"us={us_rom}"],
        region=None,
        skip_patch=False,
        non_interactive=False,
    )
    monkeypatch.setattr(build_mod, "_can_prompt", lambda _ni: True)
    prompts: list[str] = []

    def fake_prompt(prompt: str) -> str:
        prompts.append(prompt)
        return str(eu_rom)

    monkeypatch.setattr(build_mod, "_prompt_existing_file", fake_prompt)
    prepared = build_mod._prepare_args_for_patch(args, tmp_path)
    assert len(prompts) == 1
    assert "EU" in prompts[0]
    assert prepared.rom_by_region == {
        "eu": str(eu_rom.resolve()),
        "us": str(us_rom.resolve()),
    }


def test_prepare_args_multi_region_file_mode(tmp_path: Path) -> None:
    _write_fake_profiles(tmp_path)
    payload_dir = tmp_path / "kirby_ap_payload"
    payload_dir.mkdir()
    us_rom = _write_fake_rom(payload_dir / "us.gba", b"B8KE")
    eu_rom = _write_fake_rom(payload_dir / "eu.gba", b"B8KP")

    # Legacy single-line rom_path.tmp alone must fail fast in multi-region mode because eu is missing.
    (payload_dir / "rom_path.tmp").write_text(f"{us_rom}\n", encoding="utf-8")
    args_missing_eu = build_mod.argparse.Namespace(
        source_type="file", rom=None, region=None, skip_patch=False, non_interactive=True,
    )
    with pytest.raises(SystemExit, match="eu"):
        build_mod._prepare_args_for_patch(args_missing_eu, tmp_path)

    # Filtering to --region us succeeds with legacy bare rom_path.tmp.
    args_us_only = build_mod.argparse.Namespace(
        source_type="file", rom=None, region=["us"], skip_patch=False, non_interactive=True,
    )
    assert build_mod._prepare_args_for_patch(args_us_only, tmp_path).regions == ("us",)

    # Multi-region rom_path.tmp with <region>=<path> or rom_path_<region>.tmp satisfies all regions.
    (payload_dir / "rom_path.tmp").write_text(
        f"# regional roms\nus='us.gba'\neu=\"{eu_rom}\"\n",
        encoding="utf-8",
    )
    args_all = build_mod.argparse.Namespace(
        source_type="file", rom=None, region=None, skip_patch=False, non_interactive=True,
    )
    prepared = build_mod._prepare_args_for_patch(args_all, tmp_path)
    assert prepared.regions == ("eu", "us")

    # Separate rom_path_eu.tmp overrides when rom_path.tmp has only us.
    (payload_dir / "rom_path.tmp").write_text("us.gba\n", encoding="utf-8")
    (payload_dir / "rom_path_eu.tmp").write_text("eu.gba\n", encoding="utf-8")
    prepared_split = build_mod._prepare_args_for_patch(
        build_mod.argparse.Namespace(
            source_type="file", rom=None, region=None, skip_patch=False, non_interactive=True,
        ),
        tmp_path,
    )
    assert prepared_split.regions == ("eu", "us")


def test_prepare_args_disambiguates_vc_variants_by_md5_and_rejects_ambiguous_header(
    tmp_path: Path,
) -> None:
    import hashlib
    import json

    profiles_dir = tmp_path / "rom_profiles"
    profiles_dir.mkdir()
    us_rom = _write_fake_rom(tmp_path / "us.gba", b"B8KE")
    us_vc_rom = _write_fake_rom(tmp_path / "us_vc.gba", b"B8KE")
    Path(us_vc_rom).write_bytes(us_vc_rom.read_bytes() + b"vc-us")
    eu_rom = _write_fake_rom(tmp_path / "eu.gba", b"B8KP")
    eu_vc_rom = _write_fake_rom(tmp_path / "eu_vc.gba", b"B8KP")
    Path(eu_vc_rom).write_bytes(eu_vc_rom.read_bytes() + b"vc-eu")

    def md5_of(path: Path) -> str:
        return hashlib.md5(path.read_bytes()).hexdigest().upper()

    (profiles_dir / "us.json").write_text(
        json.dumps({"provenance": {"game_code": "B8KE", "md5": md5_of(us_rom)}}), encoding="utf-8",
    )
    (profiles_dir / "eu.json").write_text(
        json.dumps({"provenance": {"game_code": "B8KP", "md5": md5_of(eu_rom)}}), encoding="utf-8",
    )
    (profiles_dir / "us-vc.json").write_text(
        json.dumps({"inherits": "us", "provenance": {"md5": md5_of(us_vc_rom)}}), encoding="utf-8",
    )
    (profiles_dir / "eu-vc.json").write_text(
        json.dumps({"inherits": "eu", "provenance": {"md5": md5_of(eu_vc_rom)}}), encoding="utf-8",
    )

    auto_args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=[str(us_vc_rom), str(eu_rom), str(us_rom), str(eu_vc_rom)],
        region=None,
        skip_patch=False,
        non_interactive=True,
    )
    prepared = build_mod._prepare_args_for_patch(auto_args, tmp_path)
    assert prepared.regions == ("eu", "eu-vc", "us-vc", "us")
    assert prepared.rom_by_region == {
        "eu": str(eu_rom.resolve()),
        "eu-vc": str(eu_vc_rom.resolve()),
        "us-vc": str(us_vc_rom.resolve()),
        "us": str(us_rom.resolve()),
    }

    ambiguous_rom = _write_fake_rom(tmp_path / "unknown_b8ke.gba", b"B8KE")
    Path(ambiguous_rom).write_bytes(ambiguous_rom.read_bytes() + b"custom")
    ambiguous_args = build_mod.argparse.Namespace(
        source_type="arg",
        rom=[str(ambiguous_rom), str(us_vc_rom)],
        region=["us", "us-vc"],
        skip_patch=False,
        non_interactive=True,
    )
    with pytest.raises(SystemExit, match="Could not determine ROM region"):
        build_mod._prepare_args_for_patch(ambiguous_args, tmp_path)


def test_prepare_args_rejects_jp_rev0_when_only_jp_rev1_is_supported(tmp_path: Path) -> None:
    import json

    profiles_dir = tmp_path / "rom_profiles"
    profiles_dir.mkdir()
    (profiles_dir / "us.json").write_text(
        json.dumps({"provenance": {"game_code": "B8KE", "software_version": 0}}), encoding="utf-8",
    )
    (profiles_dir / "jp-rev1.json").write_text(
        json.dumps({"provenance": {"game_code": "B8KJ", "software_version": 1}}), encoding="utf-8",
    )
    jp_v0_rom = _write_fake_rom(tmp_path / "jp_v0.gba", b"B8KJ")
    jp_v1_buf = bytearray(0xC0)
    jp_v1_buf[0xAC:0xB0] = b"B8KJ"
    jp_v1_buf[0xBC] = 1
    jp_v1_rom = tmp_path / "jp_v1.gba"
    jp_v1_rom.write_bytes(jp_v1_buf)
    us_rom = _write_fake_rom(tmp_path / "us.gba", b"B8KE")

    ok_args = build_mod.argparse.Namespace(
        source_type="arg", rom=[str(us_rom), str(jp_v1_rom)], region=None, skip_patch=False, non_interactive=True,
    )
    assert build_mod._prepare_args_for_patch(ok_args, tmp_path).rom_by_region["jp-rev1"] == str(jp_v1_rom.resolve())

    bad_args = build_mod.argparse.Namespace(
        source_type="arg", rom=[str(us_rom), str(jp_v0_rom)], region=None, skip_patch=False, non_interactive=True,
    )
    with pytest.raises(SystemExit, match="Could not determine ROM region"):
        build_mod._prepare_args_for_patch(bad_args, tmp_path)
