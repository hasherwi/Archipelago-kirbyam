#!/usr/bin/env python3
"""
build_kirbyam_apworld.py

Runs the Kirby AM patch build (calls kirby_ap_payload/patch_rom.py), then packages this
world folder into kirbyam.apworld in-place (inside worlds/kirbyam).

Key requirements:
- Do NOT create any new folders (no staging dir).
- The build script is run from repo_root/worlds/kirbyam/
- patch_rom.py is at repo_root/worlds/kirbyam/kirby_ap_payload/
- Output .apworld should be created inside worlds/kirbyam/
"""

from __future__ import annotations

import argparse
import bz2
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import uuid
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

DEFAULT_WORLD_NAME = "kirbyam"
KIRBY_GAME_NAME = "Kirby & The Amazing Mirror"
DEFAULT_APCONTAINER_VERSION = 7
DEFAULT_ROM_REGION = "us"
_REGION_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _augment_toolchain_path(base_env: Mapping[str, str]) -> dict[str, str]:
    """Return a child-process env with common Windows toolchain paths prepended."""
    env = dict(base_env)
    if os.name != "nt":
        return env

    existing_path = env.get("PATH") or env.get("Path") or ""

    user_home = Path.home()
    path_candidates = [
        # User-local make install path used in this workspace.
        user_home / "tools" / "make-4.4.1-without-guile-w32-bin" / "bin",
        # User-local Arm GNU toolchain path used in this workspace.
        user_home / "tools" / "arm-gnu-toolchain-14.2.rel1" / "bin",
        # Winget app links (contains make shim for per-user install).
        Path(env.get("LOCALAPPDATA", str(user_home / "AppData" / "Local"))) / "Microsoft" / "WinGet" / "Links",
        # Common devkitPro install locations.
        Path("C:/devkitPro/msys2/usr/bin"),
        Path("C:/devkitPro/devkitARM/bin"),
    ]

    prepended = [str(p) for p in path_candidates if p.exists()]
    if prepended:
        env["PATH"] = os.pathsep.join(prepended + ([existing_path] if existing_path else []))
    return env


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as f:
            return cast(dict[str, Any], json.load(f))
    except FileNotFoundError as e:
        raise SystemExit(
            f"Missing manifest: {path}\n"
            f"Create archipelago.json in this world folder first."
        ) from e
    except json.JSONDecodeError as e:
        raise SystemExit(f"Invalid JSON in manifest: {path}\n{e}") from e


def discover_rom_regions(world_root: Path) -> tuple[str, ...]:
    """Return supported ROM regions ordered with ``DEFAULT_ROM_REGION`` last.

    Leaving ``us`` last guarantees that rebuilding every region sequentially
    via ``patch_rom.py`` restores the checked-in ``us`` generated payload
    headers at the end of the run.
    """
    profiles_dir = world_root / "rom_profiles"
    if not profiles_dir.is_dir():
        return (DEFAULT_ROM_REGION,)
    regions = [
        path.stem
        for path in sorted(profiles_dir.glob("*.json"))
        if not path.is_symlink() and path.is_file() and _REGION_NAME_RE.fullmatch(path.stem)
    ]
    if not regions:
        return (DEFAULT_ROM_REGION,)
    regions.sort(key=lambda region: (region == DEFAULT_ROM_REGION, region))
    return tuple(regions)


def _read_profile_json(profiles_dir: Path, region: str) -> dict[str, Any] | None:
    profile_path = profiles_dir / f"{region}.json"
    if not profile_path.is_file():
        return None
    try:
        payload = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _resolve_profile_game_code(profiles_dir: Path, region: str) -> str | None:
    current: str | None = region
    seen: set[str] = set()
    while current is not None and current not in seen:
        seen.add(current)
        payload = _read_profile_json(profiles_dir, current)
        if payload is None:
            return None
        provenance = payload.get("provenance")
        code = provenance.get("game_code") if isinstance(provenance, dict) else None
        if isinstance(code, str) and len(code) == 4:
            return code
        parent = payload.get("inherits")
        current = parent.strip().lower() if isinstance(parent, str) and parent.strip() else None
    return None


def _region_game_codes(world_root: Path, regions: Sequence[str]) -> dict[str, str]:
    profiles_dir = world_root / "rom_profiles"
    mapping: dict[str, str] = {}
    for region in regions:
        code = _resolve_profile_game_code(profiles_dir, region)
        if code is not None and code not in mapping:
            mapping[code] = region
    return mapping


def _resolve_profile_software_version(profiles_dir: Path, region: str) -> int | None:
    current: str | None = region
    seen: set[str] = set()
    while current is not None and current not in seen:
        seen.add(current)
        payload = _read_profile_json(profiles_dir, current)
        if payload is None:
            return None
        provenance = payload.get("provenance")
        version = provenance.get("software_version") if isinstance(provenance, dict) else None
        if isinstance(version, int) and not isinstance(version, bool):
            return version
        parent = payload.get("inherits")
        current = parent.strip().lower() if isinstance(parent, str) and parent.strip() else None
    return None


def _region_software_versions(
    world_root: Path, regions: Sequence[str]
) -> dict[str, int]:
    profiles_dir = world_root / "rom_profiles"
    versions: dict[str, int] = {}
    for region in regions:
        version = _resolve_profile_software_version(profiles_dir, region)
        if version is not None:
            versions[region] = version
    return versions


def _region_identities(
    world_root: Path, regions: Sequence[str]
) -> tuple[dict[str, str], dict[str, list[str]]]:
    profiles_dir = world_root / "rom_profiles"
    md5_to_region: dict[str, str] = {}
    code_to_regions: dict[str, list[str]] = {}
    for region in regions:
        payload = _read_profile_json(profiles_dir, region)
        if payload is None:
            continue
        provenance = payload.get("provenance")
        if isinstance(provenance, dict):
            md5 = provenance.get("md5")
            if isinstance(md5, str) and md5.strip():
                md5_to_region[md5.strip().lower()] = region
        code = _resolve_profile_game_code(profiles_dir, region)
        if code is not None:
            code_to_regions.setdefault(code, []).append(region)
    return md5_to_region, code_to_regions


def _detect_rom_region(
    rom_path: Path,
    game_code_to_region: Mapping[str, str],
    md5_to_region: Mapping[str, str] | None = None,
) -> str | None:
    try:
        data = rom_path.read_bytes()
    except OSError:
        return None
    if md5_to_region:
        matched = md5_to_region.get(hashlib.md5(data).hexdigest().lower())
        if matched is not None:
            return matched
    if len(data) < 0xB0:
        return None
    try:
        code = data[0xAC:0xB0].decode("ascii")
    except UnicodeDecodeError:
        return None
    return game_code_to_region.get(code)


def _detect_rom_region_for_targets(
    rom_path: Path,
    md5_to_region: Mapping[str, str],
    code_to_regions: Mapping[str, Sequence[str]],
    target_regions: Sequence[str],
    software_versions: Mapping[str, int] | None = None,
) -> str | None:
    try:
        data = rom_path.read_bytes()
    except OSError:
        return None
    matched = md5_to_region.get(hashlib.md5(data).hexdigest().lower())
    if matched is not None:
        return matched
    if len(data) < 0xB0:
        return None
    try:
        code = data[0xAC:0xB0].decode("ascii")
    except UnicodeDecodeError:
        return None
    candidates = list(code_to_regions.get(code, ()))
    if software_versions and len(data) > 0xBC:
        header_version = data[0xBC]
        candidates = [
            region for region in candidates
            if region not in software_versions or software_versions[region] == header_version
        ]
    in_target = [region for region in candidates if region in target_regions]
    if len(in_target) == 1:
        return in_target[0]
    if not in_target and len(candidates) == 1:
        return candidates[0]
    return None


def run_patch_rom(
    world_root: Path,
    source_type: str,
    rom_arg: str | None,
    *,
    region: str = DEFAULT_ROM_REGION,
) -> None:
    """Invoke ``kirby_ap_payload/patch_rom.py`` for one ROM ``region``."""
    payload_dir = world_root / "kirby_ap_payload"
    patch_script = payload_dir / "patch_rom.py"

    if not patch_script.exists():
        raise SystemExit(f"patch_rom.py not found: {patch_script}")

    # IMPORTANT: This does not create folders; it expects data/ already exists.
    patch_out = world_root / "data" / f"base_patch_{region}.bsdiff4"

    if not patch_out.parent.exists():
        raise SystemExit(
            f"Missing data folder: {patch_out.parent}\n"
            "Create worlds/kirbyam/data/ (folder) manually; this build script will not create folders."
        )

    print(f"Running patch_rom.py ({region}):")
    print(f"  CWD:        {payload_dir}")
    print(f"  Region:     {region}")
    print(f"  Patch out:  {patch_out}")
    print(f"  Source:     {source_type}")

    cmd: list[str] = [sys.executable, str(patch_script), "--region", region, "--source-type", source_type]

    if source_type == "arg":
        if not rom_arg:
            raise SystemExit(
                f"You selected --source-type arg for region '{region}' but did not provide --rom <path>."
            )
        print(f"  Input ROM:  {rom_arg}")
        cmd.append(rom_arg)

    try:
        child_env = _augment_toolchain_path(os.environ)
        proc = subprocess.run(
            cmd,
            cwd=str(payload_dir),
            env=child_env,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if proc.stdout:
            print(proc.stdout.rstrip())
    except subprocess.CalledProcessError as e:
        output = (e.stdout or "").rstrip()
        raise SystemExit(
            "patch_rom.py failed.\n"
            f"Command: {' '.join(cmd)}\n"
            f"{output}"
        ) from e

    if not patch_out.exists():
        raise SystemExit(
            f"patch_rom.py completed but patch file was not created:\n  {patch_out}\n"
            f"Confirm patch_rom.py is writing to data/base_patch_{region}.bsdiff4."
        )


def run_patch_roms(
    world_root: Path,
    *,
    source_type: str,
    regions: Sequence[str],
    rom_by_region: Mapping[str, str | None],
) -> None:
    """Rebuild base patches sequentially for every requested ROM ``region``."""
    for region in regions:
        run_patch_rom(
            world_root,
            source_type=source_type,
            rom_arg=rom_by_region.get(region),
            region=region,
        )


# The APWorld is a runtime package, not a copy of the checkout. Native
# build sources, tests, release tools and playtest evidence stay in Git.
_REQUIRED_PACKAGE_PATHS = (
    "__init__.py",
    "ability_randomization.py",
    "ability_source_inventory.py",
    "area_keys.py",
    "capture_the_flag.py",
    "check_accessibility.py",
    "client.py",
    "client_types.py",
    "color_registry.py",
    "colors.py",
    "completion.py",
    "conditional_routes.py",
    "copy_room_protocol.py",
    "data.py",
    "enemy_ability_data.py",
    "enemy_ability_runtime_patch.py",
    "enemy_health_scaling.py",
    "generated_hub_switch_contract.py",
    "generation_logging.py",
    "goal_game_protocol.py",
    "goal_reporting_data.py",
    "groups.py",
    "health.py",
    "hub_protocol.py",
    "item_pool_policy.py",
    "items.py",
    "locations.py",
    "logic_aware_shuffle.py",
    "master_source.py",
    "mgba_launcher.py",
    "mgba_transport.py",
    "mini_traversal.py",
    "mirror_access_data.py",
    "options.py",
    "peg_traversal.py",
    "phone_protocol.py",
    "phone_return.py",
    "phone_traversal.py",
    "random_teleport.py",
    "receipt_sounds.py",
    "receipt_visuals.py",
    "receipts.py",
    "regions.py",
    "retain_ability.py",
    "reward_art_config.py",
    "reward_art_types.py",
    "rom.py",
    "rom_profile.py",
    "rules.py",
    "runtime_session.py",
    "sanity_check.py",
    "starting_mirror.py",
    "tracker.py",
    "traversal.py",
    "traversal_data.py",
    "traversal_rules.py",
    "util.py",
    "vitality.py",
    "wheel_traversal.py",
    "archipelago.json",
    "LICENSE",
    "CHANGELOG.md",
    "AI_DISCLOSURE.md",
    "data/base_patch_us.bsdiff4",
    "data/base_patch_eu.bsdiff4",
    "data/base_patch_us-vc.bsdiff4",
    "data/base_patch_eu-vc.bsdiff4",
    "data/base_patch_jp-rev1.bsdiff4",
    "data/abilities.json",
    "data/ability_source_inventory.json",
    "data/addresses.json",
    "data/chest_recovery.json",
    "data/colors.json",
    "data/deathlink_flavor_text.json",
    "data/enemies.json",
    "data/full_completion.json",
    "data/goal_game_doors.json",
    "data/goal_logic.json",
    "data/hub_switch_contract.json",
    "data/item_id_reservations.json",
    "data/item_pool_policy.json",
    "data/items.json",
    "data/locations.json",
    "data/minor_chest_manifest.json",
    "data/mirror_access.json",
    "data/native_address_policy.json",
    "data/phone_logic.json",
    "data/phone_return.json",
    "data/regions/areas.json",
    "data/regions/rooms.json",
    "rom_profiles/us.json",
    "rom_profiles/eu.json",
    "rom_profiles/us-vc.json",
    "rom_profiles/eu-vc.json",
    "rom_profiles/jp-rev1.json",
    "data/room_requirements.json",
    "data/traversal_capabilities.json",
    "data/traversal_source_scopes.json",
    "docs/en_Kirby & The Amazing Mirror.md",
    "docs/setup_en.md",
    "docs/color-palettes.md",
    "docs/universal-tracker.md",
    "mgba/connector_bizhawkclient_mgba.lua",
    "mgba/LICENSE.bhc-substitutes",
    "mgba/README.md",
    "kirby_ap_payload/__init__.py",
    "kirby_ap_payload/thumb_branch.py",
)
_REQUIRED_PATCH_PATHS = tuple(
    path for path in _REQUIRED_PACKAGE_PATHS if path.startswith("data/base_patch_") and path.endswith(".bsdiff4")
)


def _package_file_is_usable(world_root: Path, path: Path) -> bool:
    relative = path.relative_to(world_root)
    # Linked resources and directories are not inputs to a release bundle.
    return not any((world_root / part).is_symlink()
                   for part in (relative, *relative.parents)) and path.is_file()


# The gallery uses inline links and images with optional Markdown titles. Fail
# closed on other local PNG reference syntax rather than forgetting to ship it.
_GALLERY_INLINE_LINK = re.compile(
    r"""\]\s*\(\s*(?P<target><[^<>\r\n]+>|[^\s()<>]+)"""
    r"""(?:\s+(?:"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*'|\([^()\r\n]*\)))?\s*\)"""
)
_GALLERY_PNG_SUFFIX = re.compile(r"\.png(?:[?#]|$)", re.IGNORECASE)
_UNSUPPORTED_PNG_LINK = re.compile(
    r"""(?:\]\s*\(|^\s*\[[^\]\r\n]+\]:|(?:src|href)\s*=|<)\s*[^\r\n]*\.png\b""",
    re.IGNORECASE | re.MULTILINE,
)
_PALETTE_IMAGE_NAME = re.compile(r"color-palettes?-[\w-]+\.png")


def _gallery_image_names(gallery: str) -> set[str]:
    images: set[str] = set()

    def collect(match: re.Match[str]) -> str:
        target = match["target"].removeprefix("<").removesuffix(">")
        if _GALLERY_PNG_SUFFIX.search(target) and not target.startswith(("https://", "http://", "//")):
            filename = target.removeprefix("./")
            if not _PALETTE_IMAGE_NAME.fullmatch(filename):
                raise ValueError(f"Unsupported local palette image link: {target!r}.")
            images.add(filename)
        return ""

    leftovers = _GALLERY_INLINE_LINK.sub(collect, gallery)
    if _UNSUPPORTED_PNG_LINK.search(leftovers):
        raise ValueError("Use inline Markdown links for palette images in docs/color-palettes.md.")
    if not images:
        raise ValueError("docs/color-palettes.md references no palette images.")
    return images


def _package_files(world_root: Path) -> list[Path]:
    required = [world_root / name for name in _REQUIRED_PACKAGE_PATHS]
    missing = [path.relative_to(world_root).as_posix() for path in required
               if not _package_file_is_usable(world_root, path)]
    if missing:
        raise SystemExit("Cannot build APWorld; required files are missing or linked:\n  "
                         + "\n  ".join(missing))
    for patch_member in _REQUIRED_PATCH_PATHS:
        patch = world_root / patch_member
        if not patch.stat().st_size:
            raise SystemExit(f"Cannot build APWorld; {patch_member} is empty.")
    gallery = world_root / "docs/color-palettes.md"
    try:
        image_names = _gallery_image_names(gallery.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SystemExit(f"Cannot build APWorld; {exc}") from exc
    art = [gallery.parent / name for name in sorted(image_names)]
    missing_art = [path.relative_to(world_root).as_posix() for path in art
                   if not _package_file_is_usable(world_root, path) or not path.stat().st_size]
    if missing_art:
        raise SystemExit("Cannot build APWorld; required palette images are missing, empty, or linked:\n  "
                         + "\n  ".join(missing_art))
    return sorted((*required, *art))


@contextmanager
def _stage_apworld(destination: Path) -> Iterator[Path]:
    """Publish on success using a sibling so replacement stays on one filesystem."""
    # Exclusive creation with normal file permissions honors the process umask.
    temp_path = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    temp_path.touch(exist_ok=False)
    try:
        yield temp_path
        if os.name == "posix":
            try:
                existing_mode = destination.lstat().st_mode
            except FileNotFoundError:
                pass
            else:
                if stat.S_ISREG(existing_mode):
                    temp_path.chmod(existing_mode & 0o777)
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)


def _bsdiff_offset(encoded: bytes) -> int:
    # BSDIFF40 uses sign-magnitude, not two's complement.
    value = int.from_bytes(encoded, "little")
    return -(value & ((1 << 63) - 1)) if value >> 63 else value


def _validate_base_patch(patch: bytes, *, member_name: str = "data/base_patch_us.bsdiff4") -> None:
    """Check the BSDIFF40 structure without requiring a player's base ROM."""
    try:
        if len(patch) < 32 or patch[:8] != b"BSDIFF40":
            raise ValueError("invalid BSDIFF40 header")
        control_size, diff_size, output_size = (
            _bsdiff_offset(patch[start:start + 8]) for start in (8, 16, 24)
        )
        after_control = 32 + control_size
        after_diff = after_control + diff_size
        if not (0 < control_size and 0 < diff_size and after_diff < len(patch)
                and 0 < output_size <= 32 * 1024 * 1024):
            raise ValueError("invalid block sizes or GBA ROM size")

        def expand(start: int, end: int, limit: int) -> bytes:
            decoder = bz2.BZ2Decompressor()
            block = decoder.decompress(patch[start:end], max_length=limit + 1)
            if len(block) > limit or not decoder.eof or decoder.unused_data:
                raise ValueError("invalid compressed block length")
            return block

        # The generated patch uses a small control table. Bound expansion of a
        # broken input before checking the lengths required by that table.
        control = expand(32, after_control, 8 * 1024 * 1024)
        if len(control) % 24:
            raise ValueError("incomplete control record")
        diff_total = extra_total = 0
        for start in range(0, len(control), 24):
            diff, extra = (_bsdiff_offset(control[offset:offset + 8]) for offset in (start, start + 8))
            if diff_total + extra_total >= output_size or diff < 0 or extra < 0:
                raise ValueError("invalid control record")
            diff_total += diff
            extra_total += extra
        if diff_total + extra_total != output_size:
            raise ValueError("control records do not produce the declared ROM size")
        if (len(expand(after_control, after_diff, diff_total)) != diff_total
                or len(expand(after_diff, len(patch), extra_total)) != extra_total):
            raise ValueError("patch data does not match control records")
    except (OSError, ValueError) as exc:
        raise ValueError(f"{member_name}: {exc}") from exc


def _reject_non_json_constant(token: str) -> None:
    raise ValueError(f"{token} is not valid JSON")


def _validate_runtime_members(archive: zipfile.ZipFile, names: set[str]) -> None:
    """Check the staged bytes without importing code or requiring AP dependencies."""
    for name in sorted(names):
        try:
            if name.endswith(".json"):
                data = json.loads(archive.read(name).decode("utf-8-sig"),
                                  parse_constant=_reject_non_json_constant)
                if not isinstance(data, (dict, list)):
                    raise ValueError("expected a JSON object or array")
            elif name.endswith(".py"):
                compile(archive.read(name), name, "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"{name}: {exc}") from exc


def _validate_regional_patch_parity(available: set[str], prefix: str) -> None:
    profile_prefix = f"{prefix}rom_profiles/"
    patch_prefix = f"{prefix}data/base_patch_"
    profile_regions = {
        name[len(profile_prefix):-len(".json")]
        for name in available
        if name.startswith(profile_prefix) and name.endswith(".json")
    }
    patch_regions = {
        name[len(patch_prefix):-len(".bsdiff4")]
        for name in available
        if name.startswith(patch_prefix) and name.endswith(".bsdiff4")
    }
    if profile_regions != patch_regions:
        missing_patches = sorted(profile_regions - patch_regions)
        extra_patches = sorted(patch_regions - profile_regions)
        raise ValueError(
            f"regional profile/patch mismatch (missing_patches={missing_patches}, "
            f"extra_patches={extra_patches})"
        )


def _validate_apworld(path: Path, *, operation: str, world_name: str) -> None:  # noqa: C901
    """Verify the staged bundle's integrity, member set, and runtime source syntax."""
    try:
        with zipfile.ZipFile(path) as archive:
            if (bad_member := archive.testzip()) is not None:
                raise ValueError(f"invalid ZIP member: {bad_member}")
            names = archive.namelist()
            top_levels = {name.partition("/")[0] for name in names}
            if not world_name.isidentifier() or top_levels != {world_name}:
                raise ValueError(f"expected one APWorld package directory matching {world_name}.apworld")
            prefix = f"{world_name}/"
            required = {prefix + name for name in _REQUIRED_PACKAGE_PATHS}
            if len(names) != len(set(names)):
                raise ValueError("duplicate APWorld members")
            missing = required.difference(names)
            if missing:
                raise ValueError(f"missing required members: {', '.join(sorted(missing))}")
            manifest = json.loads(archive.read(prefix + "archipelago.json"))
            if not isinstance(manifest, dict) or manifest.get("game") != KIRBY_GAME_NAME:
                raise ValueError(f"manifest does not identify {KIRBY_GAME_NAME}")
            version, compatible = manifest.get("version"), manifest.get("compatible_version")
            # Check the manifest structure, not the version of the local AP
            # runtime: the CLI can build packages for newer container versions.
            if type(version) is not int or type(compatible) is not int or not 1 <= compatible <= version:
                raise ValueError("invalid APWorld container version")
            # The stock loader parses these optional values as three numeric
            # components. Validate their shape without tying the package to
            # this checkout's Archipelago version.
            versions = {}
            for key in ("world_version", "minimum_ap_version", "maximum_ap_version"):
                if key in manifest:
                    value = manifest[key]
                    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
                        raise ValueError(f"manifest {key} must be a major.minor.build version")
                    versions[key] = tuple(map(int, value.split(".")))
            if {"minimum_ap_version", "maximum_ap_version"} <= versions.keys():
                if versions["minimum_ap_version"] > versions["maximum_ap_version"]:
                    raise ValueError("manifest minimum_ap_version exceeds maximum_ap_version")
            gallery = archive.read(prefix + "docs/color-palettes.md").decode("utf-8")
            images = {prefix + f"docs/{image}" for image in _gallery_image_names(gallery)}
            available = set(names)
            if available != required | images:
                missing = images - available
                if missing:
                    raise ValueError(f"missing required palette images: {', '.join(sorted(missing))}")
                raise ValueError("unexpected APWorld members")
            # The payload package marker is intentionally empty. All other
            # required members must carry their content before publication.
            nonempty = available - {prefix + "kirby_ap_payload/__init__.py"}
            empty = sorted(name for name in nonempty if archive.getinfo(name).file_size == 0)
            if empty:
                raise ValueError(f"empty required APWorld members: {', '.join(empty)}")
            _validate_regional_patch_parity(available, prefix)
            _validate_runtime_members(archive, required - {prefix + "archipelago.json"})
            for patch_member in _REQUIRED_PATCH_PATHS:
                _validate_base_patch(archive.read(prefix + patch_member), member_name=patch_member)
    except (zipfile.BadZipFile, ValueError) as exc:
        raise SystemExit(f"Cannot {operation} APWorld; staged ZIP failed validation: {exc}") from exc


def build_apworld_in_place(
    world_root: Path, world_name: str, apcontainer_version: int = DEFAULT_APCONTAINER_VERSION,
) -> Path:
    """Build and verify a sibling ZIP before replacing the last good APWorld."""
    if world_name.lower() != world_name or not world_name.isidentifier():
        raise SystemExit("World name must be a lowercase Python identifier.")
    files = {f"{world_name}/{path.relative_to(world_root).as_posix()}": path
             for path in _package_files(world_root)}
    manifest = load_json(world_root / "archipelago.json")
    if not isinstance(manifest, dict):
        raise SystemExit("Cannot build APWorld; archipelago.json must contain a JSON object.")
    manifest["version"] = apcontainer_version
    manifest["compatible_version"] = apcontainer_version

    out_path = world_root / f"{world_name}.apworld"
    with _stage_apworld(out_path) as temp_path:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, path in files.items():
                if name == f"{world_name}/archipelago.json":
                    archive.writestr(name, json.dumps(manifest, indent=2) + "\n")
                else:
                    archive.write(path, name)
        _validate_apworld(temp_path, operation="build", world_name=world_name)
    return out_path


def get_default_install_path(world_name: str) -> Path | None:
    if os.name != "nt":
        return None

    program_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    return program_data / "Archipelago" / "custom_worlds" / f"{world_name}.apworld"


def install_apworld(apworld_path: Path, install_path: Path) -> None:
    """Preserve the installed archive until a complete, readable copy is ready."""
    if install_path.suffix != ".apworld" or not install_path.stem.isidentifier():
        raise SystemExit("Cannot install APWorld; destination must be named <world>.apworld.")
    install_path.parent.mkdir(parents=True, exist_ok=True)
    with _stage_apworld(install_path) as temp_path:
        shutil.copyfile(apworld_path, temp_path)
        _validate_apworld(temp_path, operation="install", world_name=install_path.stem)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Build kirbyam.apworld in-place inside worlds/kirbyam/")
    p.add_argument("--world", default=DEFAULT_WORLD_NAME, help="World folder name (must be lowercase).")
    p.add_argument(
        "--apcontainer-version",
        type=int,
        default=DEFAULT_APCONTAINER_VERSION,
        help="APContainer version fields written only into the packaged manifest.",
    )
    p.add_argument(
        "--skip-patch",
        action="store_true",
        help="Package the existing regional base ROM patches instead of rebuilding them.",
    )
    p.add_argument(
        "--region",
        action="append",
        default=None,
        help="ROM region(s) to rebuild (repeatable, e.g. --region us --region eu). "
             "Defaults to all supported regions in rom_profiles/.",
    )
    p.add_argument(
        "--source-type",
        choices=("file", "arg"),
        default="file",
        help="How to locate base ROMs: file reads rom_path.tmp / rom_path_<region>.tmp; arg uses --rom.",
    )
    p.add_argument(
        "--rom",
        action="append",
        default=None,
        help="Base ROM path(s) for --source-type arg (repeatable). Use <region>=<path> "
             "(e.g. --rom us=us.gba --rom eu=eu.gba), or bare .gba paths (auto-detected via header game code).",
    )
    p.add_argument(
        "--install-path",
        default=None,
        help="Install path, ending in <world>.apworld. Defaults to "
             "%%ProgramData%%\\Archipelago\\custom_worlds\\<world>.apworld on Windows.",
    )
    p.add_argument(
        "--skip-install",
        action="store_true",
        help="Skip copying the built .apworld into the Archipelago custom_worlds directory.",
    )
    p.add_argument(
        "--non-interactive",
        action="store_true",
        help="Disable interactive prompts; fail fast when required inputs are missing.",
    )
    return p.parse_args()


def _can_prompt(non_interactive: bool) -> bool:
    if non_interactive:
        return False

    stdin = getattr(sys, "stdin", None)
    stdout = getattr(sys, "stdout", None)
    return bool(
        stdin is not None
        and stdout is not None
        and stdin.isatty()
        and stdout.isatty()
    )


def _prompt_yes_no(prompt: str, *, default: bool) -> bool:
    suffix = " [Y/n]: " if default else " [y/N]: "
    while True:
        raw = input(prompt + suffix).strip().lower()
        if not raw:
            return default
        if raw in {"y", "yes"}:
            return True
        if raw in {"n", "no"}:
            return False
        print("Please enter 'y' or 'n'.")


def _prompt_existing_file(prompt: str) -> str:
    while True:
        raw = input(prompt).strip().strip("'\"")
        if not raw:
            print("A file path is required.")
            continue

        candidate = Path(raw).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())

        print(f"File not found: {candidate}")


def _file_source_rom_path_error(missing_regions: Sequence[str]) -> str:
    examples = "\n".join(f"  {region}=/path/to/clean_{region}.gba" for region in missing_regions)
    args_hint = " ".join(f"--rom {region}=<path>" for region in missing_regions)
    return (
        f"--source-type file is missing valid clean ROM paths for region(s): {', '.join(missing_regions)}.\n"
        "Update kirby_ap_payload/rom_path.tmp with <region>=<path> lines (or create "
        "kirby_ap_payload/rom_path_<region>.tmp):\n"
        f"{examples}\n"
        f"Or rerun with: --source-type arg {args_hint}"
    )


def _resolve_target_regions(raw_regions: Any, supported: tuple[str, ...]) -> tuple[str, ...]:
    if not raw_regions:
        return supported
    requested = [raw_regions] if isinstance(raw_regions, str) else list(raw_regions)
    normalized: set[str] = set()
    for entry in requested:
        region = str(entry).strip().lower()
        if region not in supported:
            raise SystemExit(
                f"Unsupported ROM region {entry!r}; supported regions: {', '.join(supported)}."
            )
        normalized.add(region)
    return tuple(region for region in supported if region in normalized)


def _read_rom_file_entry(tmp_path: Path, region: str, *, allow_bare: bool) -> str | None:
    if not tmp_path.is_file():
        return None
    try:
        lines = tmp_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    bare_candidate: str | None = None
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        unquoted = stripped.strip("'\"").strip()
        if not unquoted:
            continue
        if "=" in stripped:
            key_raw, _, val_raw = stripped.partition("=")
            key_norm = key_raw.strip().lower()
            if _REGION_NAME_RE.fullmatch(key_norm):
                if key_norm == region:
                    return val_raw.strip("'\"").strip() or None
                continue
        if bare_candidate is None:
            bare_candidate = unquoted
    return bare_candidate if allow_bare else None


def _read_regional_rom_from_file(payload_dir: Path, region: str) -> Path | None:
    sources = (
        (payload_dir / f"rom_path_{region}.tmp", True),
        (payload_dir / "rom_path.tmp", region == DEFAULT_ROM_REGION),
    )
    for tmp_path, allow_bare in sources:
        rom_text = _read_rom_file_entry(tmp_path, region, allow_bare=allow_bare)
        if not rom_text:
            continue
        candidate = Path(rom_text).expanduser()
        if not candidate.is_absolute():
            candidate = payload_dir / candidate
        if candidate.is_file():
            return candidate
    return None


def _parse_rom_spec(entry: str, supported: tuple[str, ...]) -> tuple[str | None, str]:
    raw = str(entry).strip()
    if "=" in raw and not Path(raw).expanduser().is_file():
        key_raw, _, val_raw = raw.partition("=")
        key_norm = key_raw.strip().lower()
        if _REGION_NAME_RE.fullmatch(key_norm) and val_raw.strip():
            if key_norm not in supported:
                raise SystemExit(
                    f"Unsupported ROM region {key_norm!r} in --rom {entry!r}; "
                    f"supported regions: {', '.join(supported)}."
                )
            return key_norm, val_raw.strip()
    return None, raw


def _assign_bare_roms(
    bare: Sequence[str],
    explicit: dict[str, str],
    regions: tuple[str, ...],
    supported: tuple[str, ...],
    world_root: Path,
) -> None:
    md5_to_region, code_to_regions = _region_identities(world_root, supported)
    software_versions = _region_software_versions(world_root, supported)
    for raw_bare in bare:
        candidate = Path(raw_bare).expanduser()
        if len(regions) == 1 and len(bare) == 1 and regions[0] not in explicit:
            explicit[regions[0]] = raw_bare
            continue
        if not candidate.is_file():
            raise SystemExit(
                f"--rom must point to an existing base ROM file when using --source-type arg: {candidate}"
            )
        detected = _detect_rom_region_for_targets(
            candidate, md5_to_region, code_to_regions, regions, software_versions,
        )
        if detected is None:
            raise SystemExit(
                f"Could not determine ROM region from GBA header for --rom {raw_bare!r}. "
                "Specify it explicitly as --rom <region>=<path>."
            )
        if detected not in regions:
            raise SystemExit(
                f"Detected region '{detected}' for {raw_bare!r}, which is not in selected regions "
                f"({', '.join(regions)})."
            )
        if detected in explicit:
            raise SystemExit(f"Multiple ROM inputs resolved to region '{detected}'.")
        explicit[detected] = raw_bare


def _resolve_arg_mode_roms(
    raw_roms: Any,
    regions: tuple[str, ...],
    supported: tuple[str, ...],
    world_root: Path,
    *,
    can_prompt: bool,
) -> dict[str, str]:
    entries = (
        [] if raw_roms is None
        else [str(raw_roms)] if isinstance(raw_roms, str)
        else [str(item) for item in raw_roms]
    )
    explicit: dict[str, str] = {}
    bare: list[str] = []
    for entry in entries:
        region_key, rom_spec = _parse_rom_spec(entry, supported)
        if region_key is None:
            bare.append(rom_spec)
            continue
        if region_key in explicit:
            raise SystemExit(f"Duplicate --rom specified for region '{region_key}'.")
        if region_key not in regions:
            raise SystemExit(
                f"--rom specified for region '{region_key}', which is excluded by --region "
                f"({', '.join(regions)})."
            )
        explicit[region_key] = rom_spec

    _assign_bare_roms(bare, explicit, regions, supported, world_root)

    resolved: dict[str, str] = {}
    for region in regions:
        spec = explicit.get(region)
        if spec:
            candidate = Path(spec).expanduser()
            if candidate.is_file():
                resolved[region] = str(candidate.resolve())
                continue
            if not can_prompt:
                raise SystemExit(
                    "--rom must point to an existing base ROM file when using --source-type arg."
                )
            print(f"Provided {region.upper()} ROM path does not exist: {candidate}")
            resolved[region] = _prompt_existing_file(f"Enter path to the {region.upper()} base ROM (.gba): ")
            continue
        if not can_prompt:
            raise SystemExit(
                f"You selected --source-type arg but did not provide --rom for region '{region}'. "
                f"Run interactively to be prompted, or pass --rom {region}=<path>."
            )
        print(f"--source-type arg requires a base ROM path for region '{region}'.")
        resolved[region] = _prompt_existing_file(f"Enter path to the {region.upper()} base ROM (.gba): ")
    return resolved


def _prepare_args_for_patch(args: argparse.Namespace, world_root: Path) -> argparse.Namespace:
    if args.skip_patch:
        return args

    supported = discover_rom_regions(world_root)
    regions = _resolve_target_regions(getattr(args, "region", None), supported)
    args.regions = regions
    can_prompt = _can_prompt(bool(args.non_interactive))

    if args.source_type == "arg":
        resolved = _resolve_arg_mode_roms(
            args.rom, regions, supported, world_root, can_prompt=can_prompt,
        )
        args.rom_by_region = resolved
        if len(regions) == 1:
            args.rom = resolved[regions[0]]
    elif args.source_type == "file":
        payload_dir = world_root / "kirby_ap_payload"
        missing = [
            region for region in regions if _read_regional_rom_from_file(payload_dir, region) is None
        ]
        if missing:
            raise SystemExit(_file_source_rom_path_error(missing))
        args.rom_by_region = {region: None for region in regions}

    return args


def main() -> None:
    args = parse_args()
    world_name = args.world

    if world_name.lower() != world_name or not world_name.isidentifier():
        raise SystemExit("World name must be a lowercase Python identifier.")
    if (not args.skip_install and args.install_path
            and Path(args.install_path).name != f"{world_name}.apworld"):
        raise SystemExit(f"Install destination must be named {world_name}.apworld.")

    world_root = Path(__file__).resolve().parent
    args = _prepare_args_for_patch(args, world_root)

    if Path.cwd().resolve() != world_root:
        print(f"Using world root from script location: {world_root}")

    manifest_path = world_root / "archipelago.json"
    if not manifest_path.exists():
        raise SystemExit(f"Missing manifest: {manifest_path}")

    # 2) Run patch_rom.py for each selected region (build payload + generate base_patch_<region>.bsdiff4)
    if not args.skip_patch:
        regions = getattr(args, "regions", discover_rom_regions(world_root))
        default_rom = args.rom if isinstance(args.rom, str) else None
        rom_by_region = getattr(args, "rom_by_region", {DEFAULT_ROM_REGION: default_rom})
        run_patch_roms(
            world_root,
            source_type=args.source_type,
            regions=regions,
            rom_by_region=rom_by_region,
        )
    else:
        print("Skipping patch_rom.py (--skip-patch)")

    # 3) Build .apworld in-place
    apworld_path = build_apworld_in_place(world_root, world_name, int(args.apcontainer_version))

    install_path: Path | None
    if args.install_path:
        install_path = Path(args.install_path)
    else:
        install_path = get_default_install_path(world_name)

    if args.skip_install:
        print("Skipping .apworld install (--skip-install)")
    elif install_path is None:
        print("No default .apworld install path for this platform; built archive left in world folder.")
    else:
        install_apworld(apworld_path, install_path)
        print(f"Installed: {install_path}")

    print("")
    print(f"Built: {apworld_path}")
    print("")
    print("Next steps:")
    if args.skip_install or install_path is None:
        print("1) Copy this .apworld into your Archipelago custom_worlds directory, if needed.")
        print("2) Restart ArchipelagoLauncher.exe")
        print("3) Click 'Generate Template Settings' and look for: Kirby & The Amazing Mirror")
    else:
        print("1) Restart ArchipelagoLauncher.exe")
        print("2) Click 'Generate Template Settings' and look for: Kirby & The Amazing Mirror")


if __name__ == "__main__":
    main()
