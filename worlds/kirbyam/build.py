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
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULT_WORLD_NAME = "kirbyam"
KIRBY_GAME_NAME = "Kirby & The Amazing Mirror"
DEFAULT_APCONTAINER_VERSION = 7


def _augment_toolchain_path(base_env: dict[str, str]) -> dict[str, str]:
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
            return json.load(f)
    except FileNotFoundError as e:
        raise SystemExit(
            f"Missing manifest: {path}\n"
            f"Create archipelago.json in this world folder first."
        ) from e
    except json.JSONDecodeError as e:
        raise SystemExit(f"Invalid JSON in manifest: {path}\n{e}") from e


def run_patch_rom(world_root: Path, source_type: str, rom_arg: str | None) -> None:
    """
    Calls patch_rom.py from kirby_ap_payload/ and runs it with cwd set to kirby_ap_payload/
    so it can find Makefile/payload.bin as expected.

    patch_rom.py (new behavior):
      - Default --source-type file: reads base ROM from rom_path.tmp
      - If --source-type arg: takes <in.gba> as a positional
      - Always takes optional [patch_path] positional
      - Creates an intermediary .gba internally and deletes it after generating the patch.
    """
    payload_dir = world_root / "kirby_ap_payload"
    patch_script = payload_dir / "patch_rom.py"

    if not patch_script.exists():
        raise SystemExit(f"patch_rom.py not found: {patch_script}")

    # IMPORTANT: This does not create folders; it expects data/ already exists.
    patch_out = world_root / "data" / "base_patch.bsdiff4"

    if not patch_out.parent.exists():
        raise SystemExit(
            f"Missing data folder: {patch_out.parent}\n"
            "Create worlds/kirbyam/data/ (folder) manually; this build script will not create folders."
        )

    print("Running patch_rom.py:")
    print(f"  CWD:        {payload_dir}")
    print(f"  Patch out:  {patch_out}")
    print(f"  Source:     {source_type}")

    cmd: list[str] = [sys.executable, str(patch_script), "--source-type", source_type]

    if source_type == "arg":
        if not rom_arg:
            raise SystemExit(
                "You selected --source-type arg but did not provide --rom <path>."
            )
        print(f"  Input ROM:  {rom_arg}")
        # patch_rom.py expects: --source-type arg <in.gba> [patch]
        cmd += [rom_arg, str(patch_out)]
    # For --source-type file, patch_rom.py reads rom_path.tmp and writes to a fixed
    # output path under worlds/kirbyam/data/. Passing [patch] in this mode is ignored.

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
            "Confirm patch_rom.py is writing to the path provided as its [patch] argument."
        )


# The APWorld is a runtime package, not a copy of the checkout. Native
# build sources, tests, release tools and playtest evidence stay in Git.
_REQUIRED_PACKAGE_PATHS = (
    "__init__.py",
    "ability_randomization.py",
    "ability_source_inventory.py",
    "area_keys.py",
    "candy.py",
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
    "narcolepsy.py",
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
    "reward_art_config.py",
    "reward_art_types.py",
    "rom.py",
    "rules.py",
    "runtime_session.py",
    "sanity_check.py",
    "starting_mirror.py",
    "statue_seed.py",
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
    "data/base_patch.bsdiff4",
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
    patch = world_root / "data/base_patch.bsdiff4"
    if not patch.stat().st_size:
        raise SystemExit("Cannot build APWorld; data/base_patch.bsdiff4 is empty.")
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


def _validate_base_patch(patch: bytes) -> None:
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
        raise ValueError(f"data/base_patch.bsdiff4: {exc}") from exc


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


def _validate_apworld(path: Path, *, operation: str, world_name: str) -> None:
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
            _validate_runtime_members(archive, required - {prefix + "archipelago.json"})
            _validate_base_patch(archive.read(prefix + "data/base_patch.bsdiff4"))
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
    p.add_argument("--skip-patch", action="store_true", help="Skip calling kirby_ap_payload/patch_rom.py first.")
    p.add_argument(
        "--source-type",
        choices=("file", "arg"),
        default="file",
        help="How to locate the base ROM for patch creation: file reads rom_path.tmp; arg uses --rom.",
    )
    p.add_argument(
        "--rom",
        default=None,
        help="Path to base ROM when using --source-type arg. Ignored for --source-type file.",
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


def _file_source_rom_path_error() -> str:
    return (
        "--source-type file requires kirby_ap_payload/rom_path.tmp to contain a valid ROM path.\n"
        "Create kirby_ap_payload/rom_path.tmp with a single line pointing to your clean base ROM, "
        "or rerun with --source-type arg --rom <path>."
    )


def _prepare_args_for_patch(args: argparse.Namespace, world_root: Path) -> argparse.Namespace:
    if args.skip_patch:
        return args

    can_prompt = _can_prompt(bool(args.non_interactive))

    if args.source_type == "arg":
        if args.rom:
            rom_candidate = Path(args.rom).expanduser()
            if not rom_candidate.is_file():
                if not can_prompt:
                    raise SystemExit(
                        "--rom must point to an existing base ROM file when using --source-type arg."
                    )
                print(f"Provided ROM path does not exist: {rom_candidate}")
                args.rom = _prompt_existing_file("Enter path to the base ROM (.gba): ")
            else:
                args.rom = str(rom_candidate.resolve())
        else:
            if not can_prompt:
                raise SystemExit(
                    "You selected --source-type arg but did not provide --rom <path>. "
                    "Run interactively to be prompted, or pass --rom explicitly."
                )
            print("--source-type arg requires a base ROM path.")
            args.rom = _prompt_existing_file("Enter path to the base ROM (.gba): ")

    elif args.source_type == "file":
        rom_path_tmp = world_root / "kirby_ap_payload" / "rom_path.tmp"
        rom_path_text = ""
        if rom_path_tmp.exists():
            try:
                rom_path_text = rom_path_tmp.read_text(encoding="utf-8").strip().strip("'\"")
            except OSError:
                rom_path_text = ""

        rom_path_ok = False
        if rom_path_text:
            rom_candidate = Path(rom_path_text).expanduser()
            if not rom_candidate.is_absolute():
                rom_candidate = rom_path_tmp.parent / rom_candidate
            rom_path_ok = rom_candidate.is_file()

        if not rom_path_ok:
            raise SystemExit(_file_source_rom_path_error())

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

    # 2) Run patch_rom.py (build payload + generate base_patch.bsdiff4)
    if not args.skip_patch:
        patch_out = world_root / "data" / "base_patch.bsdiff4"
        try:
            run_patch_rom(world_root, source_type=args.source_type, rom_arg=args.rom)
        except SystemExit as e:
            message = str(e)
            toolchain_missing = (
                "'make' was not found on PATH" in message
                or "required tool 'arm-none-eabi" in message
            )

            # Allow packaging/install to continue when patch regeneration is unavailable
            # but an existing base patch is already present in data/.
            if toolchain_missing and patch_out.exists():
                print(
                    "Warning: payload toolchain unavailable; using existing "
                    f"base patch at {patch_out} and continuing packaging/install."
                )
                print("Hint: install GNU make + devkitARM to regenerate base_patch.bsdiff4.")
            else:
                raise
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
