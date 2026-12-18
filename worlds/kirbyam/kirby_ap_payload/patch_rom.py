"""Build the native KirbyAM payload, validate retail ROM contracts, and emit a bsdiff4 patch.

All regional ROM/RAM addresses, native function targets, hook callsites, byte/hash
preconditions, and asset metadata are loaded from ``rom_profiles/<region>.json``
via ``rom_profile.py`` (defaulting to ``us``). Existing module-level constants
remain populated from the USA profile so existing callers and tests stay
source-compatible while every helper accepts an optional ``profile`` argument.
"""

from __future__ import annotations

import os
import sys

import argparse
import hashlib
import importlib.util
import json
import multiprocessing as mp
from multiprocessing.queues import Queue as MultiprocessingQueue
import re
import shutil
import struct
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence, Set as AbstractSet
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO, TYPE_CHECKING, cast

if TYPE_CHECKING:
    shared_is_thumb_bl_instruction: Callable[[bytes], bool]
    shared_thumb_bl_bytes: Callable[[int, int], bytes]

try:
    from .thumb_branch import is_thumb_bl_instruction as shared_is_thumb_bl_instruction
    from .thumb_branch import thumb_bl_bytes as shared_thumb_bl_bytes
except ImportError:
    _thumb_spec = importlib.util.spec_from_file_location(
        "kirbyam_thumb_branch",
        Path(__file__).resolve().with_name("thumb_branch.py"),
    )
    if _thumb_spec is None or _thumb_spec.loader is None:
        raise SystemExit("Error: unable to load thumb_branch.py helper module")
    _thumb_module = importlib.util.module_from_spec(_thumb_spec)
    _thumb_spec.loader.exec_module(_thumb_module)
    shared_is_thumb_bl_instruction = _thumb_module.is_thumb_bl_instruction
    shared_thumb_bl_bytes = _thumb_module.thumb_bl_bytes

try:
    from .. import rom_profile as _rom_profile_mod
except ImportError:
    _cached_rp = sys.modules.get("kirbyam_rom_profile")
    if _cached_rp is not None:
        _rom_profile_mod = _cached_rp
    else:
        _rp_spec = importlib.util.spec_from_file_location(
            "kirbyam_rom_profile",
            Path(__file__).resolve().parents[1] / "rom_profile.py",
        )
        if _rp_spec is None or _rp_spec.loader is None:
            raise SystemExit("Error: unable to load rom_profile.py helper module")
        _rom_profile_mod = importlib.util.module_from_spec(_rp_spec)
        sys.modules[_rp_spec.name] = _rom_profile_mod
        _rp_spec.loader.exec_module(_rom_profile_mod)

RomProfile = _rom_profile_mod.RomProfile
DEFAULT_PROFILE: Any = _rom_profile_mod.DEFAULT_ROM_PROFILE
load_rom_profile = _rom_profile_mod.load_rom_profile
available_rom_profiles = _rom_profile_mod.available_rom_profiles
_parse_hex_int = _rom_profile_mod.parse_hex_int
_parse_hex_bytes = _rom_profile_mod.parse_hex_bytes


def _boss_shard_art_hook_groups(profile: Any) -> tuple[tuple[str, int, tuple[int, ...]], ...]:
    return tuple(
        (group.symbol, profile.fn(group.native_function), group.callsites)
        for group in profile.boss_shard_art_hook_groups
    )


def _world_statue_hook_groups(profile: Any) -> tuple[tuple[str, int, tuple[int, ...]], ...]:
    return tuple(
        (group.symbol, profile.fn(group.native_function), group.callsites)
        for group in profile.world_statue_hook_groups
    )


def _boss_shard_native_script(profile: Any) -> bytes:
    rows = profile.rom_assets["boss_shard_script"]["rows"]
    values: list[int] = [-2, 220, 16]
    for frame_idx, (tile, count, duration) in enumerate(rows):
        values.extend((-1, int(tile), int(count), int(duration), frame_idx))
    values.append(-4)
    return struct.pack(f"<{len(values)}i", *values)


def _chest_reward_art_native_script_offset(profile: Any) -> int:
    return _parse_hex_int(
        profile.rom_assets["chest_reward_art"]["native_script_offset"],
        field="rom_assets.chest_reward_art.native_script_offset",
    )


def _chest_reward_art_native_script_data(profile: Any) -> bytes:
    tile_base = int(profile.rom_assets["chest_reward_art"]["native_tile_base"])
    return struct.pack("<9i", -2, 159, 16, -1, tile_base, 4, 1, 0, -4)


def _chest_reward_art_consumable_scripts(profile: Any) -> tuple[tuple[int, bytes], ...]:
    script_offset = _chest_reward_art_native_script_offset(profile)
    tile_base = int(profile.rom_assets["chest_reward_art"]["native_tile_base"])
    return tuple(
        (
            script_offset + variant * 36,
            struct.pack("<9i", -2, 159, 16, -1, tile_base + 4 * variant, 4, 1, variant, -4),
        )
        for variant in range(1, 7)
    )


def _chest_reward_art_native_palette_offset(profile: Any) -> int:
    palette_base = int(profile.asset_int("palette_base_offset"))
    palette_index = int(profile.rom_assets["chest_reward_art"]["native_palette_index"])
    return palette_base + palette_index * 32


def _starting_color_call_offsets(profile: Any) -> tuple[int, ...]:
    return tuple(
        _parse_hex_int(off, field="rom_hooks.starting_color_start_game_call_offsets")
        for off in profile.rom_hooks["starting_color_start_game_call_offsets"]
    )


def _range_pair(profile: Any, key: str) -> tuple[int, int]:
    pair = profile.rom_hooks[key]
    return (
        _parse_hex_int(pair[0], field=f"rom_hooks.{key}[0]"),
        _parse_hex_int(pair[1], field=f"rom_hooks.{key}[1]"),
    )


def _file_selector_draw_offsets(profile: Any) -> tuple[int, ...]:
    return tuple(
        _parse_hex_int(off, field="rom_hooks.file_selector.draw_offsets")
        for off in profile.rom_hooks["file_selector"]["draw_offsets"]
    )


def _file_selector_edits(profile: Any) -> tuple[tuple[int, bytes, bytes, str], ...]:
    return tuple(
        (edit.offset, edit.expected, edit.replacement, edit.label)
        for edit in profile.file_selector_edits
    )


def _title_badge_callbacks(profile: Any) -> tuple[tuple[int, int, str], ...]:
    return tuple(
        (cb.offset, profile.thumb_fn(cb.native_function), cb.symbol)
        for cb in profile.title_badge_callbacks
    )


def _copy_room_native_calls(profile: Any) -> tuple[tuple[int, str, tuple[int, ...]], ...]:
    return tuple(
        (profile.fn(call.native_function), call.target_key, call.offsets)
        for call in profile.copy_room_native_calls
    )


def _battery_sites(profile: Any) -> dict[str, tuple[int, str]]:
    return {site.symbol: (site.offset, site.expected.hex()) for site in profile.battery_sites}


def _area_object_spawn_sites(profile: Any) -> dict[int, tuple[str, bytes]]:
    return {site.offset: (site.adapter, site.expected) for site in profile.area_object_spawn_sites}


def _area_object_task_pointers(profile: Any) -> dict[int, tuple[int, str]]:
    return {
        ptr.offset: (profile.thumb_fn(ptr.native_function), ptr.symbol)
        for ptr in profile.area_object_task_pointers
    }


def _area_door_decoration_sites(profile: Any) -> tuple[int, ...]:
    return tuple(
        _parse_hex_int(off, field="rom_hooks.area_door_decoration_sites")
        for off in profile.rom_hooks["area_door_decoration_sites"]
    )


def _health_hud_callsites(profile: Any) -> tuple[int, ...]:
    return tuple(
        _parse_hex_int(off, field="rom_hooks.health_hud_callsites")
        for off in profile.rom_hooks["health_hud_callsites"]
    )


def _receipt_sound_song_players(profile: Any) -> tuple[tuple[int, int], ...]:
    return tuple(
        (int(song), int(player))
        for song, player in profile.rom_hooks["receipt_sound"]["song_players"]
    )


def _hub_board_cfg(profile: Any) -> dict[str, Any]:
    return dict(profile.rom_assets["hub_board"])


def _hub_board_script(profile: Any) -> bytes:
    cfg = _hub_board_cfg(profile)
    return struct.pack(
        "<9I",
        0xFFFFFFFE,
        0xAF,
        16,
        0xFFFFFFFF,
        int(cfg["script_tile_index"]),
        0x100,
        1,
        int(cfg["frame"]),
        0xFFFFFFFC,
    )


def _hub_board_frame_attrs(profile: Any) -> bytes:
    cfg = _hub_board_cfg(profile)
    return struct.pack("<6H", int(cfg["oam_first_entry"]), 6, 0, 0, 0, 0)


# Default USA constants derived from rom_profiles/us.json for backward
# compatibility with direct module imports and existing unit tests.
PAYLOAD_OFFSET = DEFAULT_PROFILE.linker.payload_offset
PAYLOAD_LEGACY_OFFSET = DEFAULT_PROFILE.linker.payload_legacy_offset
MAIN_HOOK_OFFSET = DEFAULT_PROFILE.hook_int("main_hook_offset")
BOSS_COLLECT_SHARD_CALL_OFFSET = DEFAULT_PROFILE.hook_int("boss_collect_shard_call_offset")
MINOR_CHEST_COLLECT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("minor_chest_collect_call_offset")
# ProcessAttackTileCollisions, only its Bomb Block chain call. Leave the two
# separate native lever-wall calls untouched.
BOMB_ATTACK_CHAIN_CALL_OFFSET = DEFAULT_PROFILE.hook_int("bomb_attack_chain_call_offset")
ORIGINAL_BOMB_CHAIN_ADDR = DEFAULT_PROFILE.fn("bomb_block_chain")
# sub_0800B97C: first instruction after the delayed-pickup guard. The four
# overwritten bytes load popup->unk4C and copy that Chest* to r0.
MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET = DEFAULT_PROFILE.hook_int("minor_chest_reward_popup_hook_offset")
MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES = DEFAULT_PROFILE.hook_bytes("minor_chest_reward_popup_expected_hex")
BIG_CHEST_COLLECT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("big_chest_collect_call_offset")
VITALITY_CHEST_COLLECT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("vitality_chest_collect_call_offset")
SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("spray_paint_chest_collect_call_offset")
# This native callsite handles reward-index 0 (Sound Player unlock) and
# reward-index > 0 (Music Sheet collection rewards).
SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("sound_player_chest_collect_call_offset")
BIG_SWITCH_UNLOCK_CALL_OFFSET = DEFAULT_PROFILE.hook_int("big_switch_unlock_call_offset")
HUB_UNLOCK_CALLBACK_TABLE_OFFSET = DEFAULT_PROFILE.table_offset("hub_unlock_callbacks")
HUB_UNLOCK_CALLBACKS = DEFAULT_PROFILE.hub_unlock_callbacks()
# sub_0802AD00 is the door-to-hub initializer. Keep its native world-props
# lookup intact so item-granted connections make their physical doors appear.
DOOR_TO_HUB_INIT_STATE_LOOKUP_CALL_OFFSET = DEFAULT_PROFILE.hook_int("door_to_hub_init_state_lookup_call_offset")
# sub_0811938C is the Big Switch initializer. Mask an AP-owned native door
# unlock only at this distinct lookup, until its physical switch check is hit.
BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET = DEFAULT_PROFILE.hook_int("big_switch_init_state_lookup_call_offset")
ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR = DEFAULT_PROFILE.fn("world_props_entry")
# sub_08119B3C: BL _call_via_r0 after resolving the small-switch effect function.
# Legacy wrapper receives that function pointer in r0 and now preserves native behavior.
# AP levers use the verified Chest reward-0x63 path, not this dispatcher.
SMALL_SWITCH_EFFECT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("small_switch_effect_call_offset")
ORIGINAL_SPECIAL_DOOR_STATE_FN_ADDR = DEFAULT_PROFILE.fn("special_door_visited")
EXPECTED_SPECIAL_DOOR_STATE_CALLSITES = int(DEFAULT_PROFILE.rom_hooks["expected_special_door_state_callsites"])
ORIGINAL_BUTTON_SPECIAL_TRANSITION_FN_ADDR = DEFAULT_PROFILE.fn("button_special_transition")
EXPECTED_BUTTON_SPECIAL_TRANSITION_CALLSITES = int(
    DEFAULT_PROFILE.rom_hooks["expected_button_special_transition_callsites"]
)
ORIGINAL_EXPLICIT_ROOM_TRANSITION_FN_ADDR = DEFAULT_PROFILE.fn("explicit_room_transition")
EXPECTED_EXPLICIT_ROOM_TRANSITION_CALLSITES = int(
    DEFAULT_PROFILE.rom_hooks["expected_explicit_room_transition_callsites"]
)
ORIGINAL_WARP_STAR_TRANSITION_FN_ADDR = DEFAULT_PROFILE.fn("warp_star_transition")
EXPECTED_WARP_STAR_TRANSITION_CALLSITES = int(DEFAULT_PROFILE.rom_hooks["expected_warp_star_transition_callsites"])
ORIGINAL_CANNON_BOARD_HELPER_ADDR = DEFAULT_PROFILE.fn("cannon_board_helper")
EXPECTED_CANNON_BOARD_CALLSITES = int(DEFAULT_PROFILE.rom_hooks["expected_cannon_board_callsites"])
CANNON_BOARD_ROUTINE_START = DEFAULT_PROFILE.hook_int("cannon_board_routine_start")
CANNON_BOARD_ROUTINE_END = DEFAULT_PROFILE.hook_int("cannon_board_routine_end")
UNKNOWN83_CALLBACK_POINTER_OFFSET = DEFAULT_PROFILE.hook_int("unknown83_callback_pointer_offset")
UNKNOWN83_CALLBACK_POINTER_ORIGINAL = DEFAULT_PROFILE.thumb_fn("unknown83_transport_update").to_bytes(4, "little")
MIRROR_SHARD_CALLBACK_POINTER_ORIGINAL = DEFAULT_PROFILE.thumb_fn("mirror_shard_update").to_bytes(4, "little")
EXPECTED_MIRROR_SHARD_CALLBACK_POINTERS = int(DEFAULT_PROFILE.rom_hooks["expected_mirror_shard_callback_pointers"])
ROOM_PROPS_TABLE_OFFSET = DEFAULT_PROFILE.table_offset("room_props_offset")
ROOM_PROPS_STRIDE = DEFAULT_PROFILE.table_addr("room_props_stride")
ROOM_PROPS_DOORS_IDX_OFFSET = DEFAULT_PROFILE.table_addr("room_props_doors_idx_offset")
ROOM_AREA_INFO_TABLE_OFFSET = DEFAULT_PROFILE.table_offset("room_area_info_offset")
ROOM_AREA_INFO_AREA_OFFSET = DEFAULT_PROFILE.table_addr("room_area_info_area_offset")
ROOM_AREA_INFO_COUNT = int(DEFAULT_PROFILE.rom_tables["room_area_info_count"])
# In sub_0803FBB4, replace the retail collision-mask comparison and unk58 OR
# before any transition state is written. The following store consumes the
# value returned by ap_prepare_automatic_transition.
AUTOMATIC_TRANSITION_GUARD_OFFSET = DEFAULT_PROFILE.hook_int("automatic_transition_guard_offset")
AUTOMATIC_TRANSITION_GUARD_RETURN_ROM_ADDR = DEFAULT_PROFILE.hook_int("automatic_transition_guard_return_rom_addr")
AUTOMATIC_TRANSITION_GUARD_ORIGINAL = DEFAULT_PROFILE.hook_bytes("automatic_transition_guard_expected_hex")
MINNY_SWALLOW_CALL_OFFSET = DEFAULT_PROFILE.hook_int("minny_swallow_call_offset")
ORIGINAL_ABILITY_TRANSITION_FN_ADDR = DEFAULT_PROFILE.fn("request_ability_transition")
# sub_08054C0C consumes Kirby::transitioningAbility after statues write it directly.
ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR = DEFAULT_PROFILE.fn("start_ability_transition")
ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR = DEFAULT_PROFILE.fn("boss_already_owned_reward")
EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES = int(
    DEFAULT_PROFILE.rom_hooks["expected_boss_already_owned_reward_callsites"]
)
# Two single-player gameplay-start calls in code_08123950.c. Both originally
# target sub_080332BC and must run the seed-color wrapper before CreateKirby.
ORIGINAL_START_GAME_FN_ADDR = DEFAULT_PROFILE.fn("start_single_player_game")
STARTING_COLOR_START_GAME_CALL_OFFSETS = _starting_color_call_offsets(DEFAULT_PROFILE)

# Decomp symbols and table layout; validate every replacement against the
# clean input rather than guessing new instruction offsets.
BIG_CHEST_INITIALIZER_POINTER_OFFSET = DEFAULT_PROFILE.hook_int("big_chest_initializer_pointer_offset")
ORIGINAL_CHEST_INITIALIZER_ADDR = DEFAULT_PROFILE.fn("chest_init_callback")
ORIGINAL_CHEST_ROOM_COUNTER_ADDR = DEFAULT_PROFILE.fn("increment_room_counter")
CHEST_POPUP_FUNCTION_RANGE = _range_pair(DEFAULT_PROFILE, "chest_popup_function_range")
ORIGINAL_ABILITY_COMMIT_ADDR = DEFAULT_PROFILE.fn("commit_ability_transition")
ABILITY_COMMIT_INSTALLER_RANGE = _range_pair(DEFAULT_PROFILE, "ability_commit_installer_range")


# ChestItemPopup constructor in the native chest-open handler, followed by
# the known static 16×16 art-only variant and stock pickup palette.
CHEST_REWARD_ART_CALLSITE = DEFAULT_PROFILE.hook_int("chest_reward_art_callsite")
CHEST_REWARD_ART_NATIVE_FUNCTION = DEFAULT_PROFILE.fn("chest_item_popup_create")
BIG_SWITCH_REWARD_ART_CALLSITE = DEFAULT_PROFILE.hook_int("big_switch_reward_art_callsite")
BIG_SWITCH_REWARD_ART_NATIVE_FUNCTION = DEFAULT_PROFILE.fn("small_switch_dispatch")
ROOM_VISIT_REWARD_ART_CALLSITE = DEFAULT_PROFILE.hook_int("room_visit_reward_art_callsite")
ROOM_VISIT_REWARD_ART_NATIVE_FUNCTION = DEFAULT_PROFILE.fn("record_room_visit")
BOSS_SHARD_ART_HOOK_GROUPS = _boss_shard_art_hook_groups(DEFAULT_PROFILE)
BOSS_SHARD_NATIVE_SCRIPT_OFFSET = _parse_hex_int(
    DEFAULT_PROFILE.rom_assets["boss_shard_script"]["offset"],
    field="rom_assets.boss_shard_script.offset",
)
BOSS_SHARD_NATIVE_SCRIPT = _boss_shard_native_script(DEFAULT_PROFILE)
CHEST_REWARD_ART_NATIVE_SCRIPT = _chest_reward_art_native_script_offset(DEFAULT_PROFILE)
CHEST_REWARD_ART_NATIVE_SCRIPT_DATA = _chest_reward_art_native_script_data(DEFAULT_PROFILE)
# Six immediately following 16×16 variants share stock bank F, four tiles
# each. Alongside variant zero, these are the seven native consumable frames.
CHEST_REWARD_ART_CONSUMABLE_SCRIPTS = _chest_reward_art_consumable_scripts(DEFAULT_PROFILE)
CHEST_REWARD_ART_NATIVE_PALETTE = _chest_reward_art_native_palette_offset(DEFAULT_PROFILE)
CHEST_REWARD_ART_NATIVE_PALETTE_DATA = (
    0x5EA0, 0x7E80, 0x00D2, 0x01B8, 0x02FE, 0x08BF, 0x025F, 0x0000,
    0x6E9F, 0x7D40, 0x7FA0, 0x1C96, 0x393B, 0x1262, 0x7FFF, 0x03FF,
)


# Retail audio ABI used by the native receipt cue scheduler.
NATIVE_RECEIPT_START_OFFSET = DEFAULT_PROFILE.fn("m4a_song_num_start") - DEFAULT_PROFILE.linker.rom_base
NATIVE_RECEIPT_START_SIGNATURE = _parse_hex_bytes(
    DEFAULT_PROFILE.rom_hooks["receipt_sound"]["start_signature_hex"],
    field="rom_hooks.receipt_sound.start_signature_hex",
)
NATIVE_RECEIPT_SONG_TABLE_OFFSET = DEFAULT_PROFILE.table_offset("song_table")
NATIVE_RECEIPT_SONG_PLAYERS = _receipt_sound_song_players(DEFAULT_PROFILE)


ROM_PATH_TMP = "rom_path.tmp"
INTERMEDIARY_ROM = "baseline_patched.tmp.gba"
EXPECTED_BASE_ROM_SIZE = DEFAULT_PROFILE.provenance.expected_rom_size
BSDIFF_TIMEOUT_SECONDS = int(os.environ.get("KIRBYAM_BSDIFF_TIMEOUT_SECONDS", "0"))
BSDIFF_HEARTBEAT_SECONDS = int(os.environ.get("KIRBYAM_BSDIFF_HEARTBEAT_SECONDS", "30"))


def validate_minny_swallow_callsite(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Require the exact regional ROM r5 source/ability load and native BL target."""
    offset = profile.hook_int("minny_swallow_call_offset")
    prefix = profile.hook_bytes("minny_swallow_prefix_hex")
    expected = prefix + thumb_bl_bytes(
        profile.linker.rom_base + offset,
        profile.fn("request_ability_transition"),
    )
    if rom[offset - len(prefix):offset + 4] != expected:
        raise SystemExit("Error: unverified Minny source ABI at ordinary swallow callsite")


def validate_mini_star_callsite(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Verify r5 raw-ability load, native star flag, and original request BL."""
    offset = profile.hook_int("mini_star_call_offset")
    prefix = profile.hook_bytes("mini_star_prefix_hex")
    expected = prefix + thumb_bl_bytes(
        profile.linker.rom_base + offset,
        profile.fn("request_ability_transition"),
    )
    if rom[offset - len(prefix):offset + 4] != expected:
        raise SystemExit("Error: unverified Mini star source ABI at star swallow callsite")


# ----------------------------
# Logging (tee stdout/stderr)
# ----------------------------
class Tee:
    """Stream mirror forwarding writes and flushes to multiple text outputs."""

    def __init__(self, *streams: Any) -> None:
        self.streams = streams

    def write(self, data: str) -> None:
        """Write *data* to every wrapped stream and flush immediately."""
        for s in self.streams:
            s.write(data)
            s.flush()

    def flush(self) -> None:
        """Flush every wrapped stream."""
        for s in self.streams:
            s.flush()


def get_fixed_patch_out(region: str = "us") -> Path:
    """Return the fixed output path ``worlds/kirbyam/data/base_patch_<region>.bsdiff4``."""
    # patch_rom.py is in .../worlds/kirbyam/kirby_ap_payload/
    # world root is .../worlds/kirbyam
    world_root = Path(__file__).resolve().parent.parent
    return world_root / "data" / f"base_patch_{region}.bsdiff4"


def get_log_path() -> Path:
    """Return the build log path next to ``patch_rom.py``."""
    # Create the log file next to this script (same directory)
    script_dir = Path(__file__).resolve().parent
    return script_dir / "patch_rom.log"


def setup_logging() -> Path:
    """Append a run banner to ``patch_rom.log``, tee stdout/stderr, and return the log path."""
    log_path = get_log_path()
    # Append to preserve prior runs
    log_f = log_path.open("a", encoding="utf-8", newline="\n")
    header = (
        "\n"
        "============================================================\n"
        f"patch_rom.py run: {datetime.now().isoformat(timespec='seconds')}\n"
        f"Working dir: {Path.cwd()}\n"
        f"Args: {sys.argv}\n"
        "============================================================\n"
    )
    log_f.write(header)
    log_f.flush()

    # Tee both stdout and stderr to the same log file
    sys.stdout = cast(TextIO, Tee(sys.__stdout__, log_f))
    sys.stderr = cast(TextIO, Tee(sys.__stderr__, log_f))

    # Store handle so it stays open for duration
    return log_path


def run_make(region: str = "us") -> None:
    """Run `make clean` then `make REGION=<region>` in the current working directory."""
    for cmd in (["make", "clean"], ["make", f"REGION={region}"]):
        print("Running:", " ".join(cmd))
        try:
            result = subprocess.run(
                cmd,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            if result.stdout:
                print(result.stdout.rstrip())
        except FileNotFoundError as e:
            raise SystemExit(
                "Error: 'make' was not found on PATH.\n"
                "Install build tools (e.g., GNU Make) or run this script in an environment where `make` is available."
            ) from e
        except subprocess.CalledProcessError as e:
            output = (e.stdout or "").rstrip()
            # Some Windows make setups do not provide `rm`, causing only the
            # clean target to fail. Continue to `make` in that case.
            if cmd == ["make", "clean"] and (
                "rm -f" in output
                or "CreateProcess(NULL, rm -f" in output
                or "cannot find the file specified" in output.lower()
            ):
                print(
                    "Warning: `make clean` failed because `rm` is unavailable "
                    "in this environment; continuing with `make`."
                )
                if output:
                    print(output)
                continue
            raise SystemExit(
                f"Error: command failed: {' '.join(cmd)}\n"
                f"{output}"
            ) from e


def _find_arm_binutil(tool_name: str) -> str:
    direct = shutil.which(tool_name)
    if direct:
        return direct
    exe = shutil.which(f"{tool_name}.exe")
    if exe:
        return exe

    # Check devkitPro environment variables before falling back to a hardcoded path.
    attempted: list[str] = []
    for env_var in ("DEVKITARM", "DEVKITPRO"):
        env_val = os.environ.get(env_var)
        if not env_val:
            continue

        # DEVKITARM points directly at the devkitARM prefix; its binaries live in <DEVKITARM>/bin.
        # DEVKITPRO is the devkitPro root; the standard layout is <DEVKITPRO>/devkitARM/bin.
        # Also check <DEVKITPRO>/bin in case of a non-standard installation.
        if env_var == "DEVKITARM":
            base_paths = [Path(env_val) / "bin"]
        else:
            base_paths = [
                Path(env_val) / "devkitARM" / "bin",
                Path(env_val) / "bin",
            ]

        for base in base_paths:
            candidate = base / f"{tool_name}.exe"
            attempted.append(str(candidate))
            if candidate.exists():
                return str(candidate)
            candidate_no_ext = base / tool_name
            attempted.append(str(candidate_no_ext))
            if candidate_no_ext.exists():
                return str(candidate_no_ext)

    if os.name == "nt":
        fallback = Path("C:/devkitPro/devkitARM/bin") / f"{tool_name}.exe"
        attempted.append(str(fallback))
        if fallback.exists():
            return str(fallback)

    raise SystemExit(
        f"Error: required tool '{tool_name}' was not found on PATH or at any of the following locations:\n"
        + "\n".join(f"  {p}" for p in attempted)
        + "\nEnsure devkitARM is installed and DEVKITARM or DEVKITPRO is set, or add the bin directory to PATH."
    )


def thumb_bl_bytes(src_rom_addr: int, dst_rom_addr: int) -> bytes:
    """Encode a 4-byte Thumb-1 BL instruction branching from *src_rom_addr* to *dst_rom_addr*."""
    return shared_thumb_bl_bytes(src_rom_addr, dst_rom_addr)


def is_thumb_bl_instruction(opcode: bytes) -> bool:
    """Return True when <opcode> encodes a 32-bit Thumb BL instruction."""
    return shared_is_thumb_bl_instruction(opcode)


def decode_thumb_bl_target(src_rom_addr: int, opcode: bytes) -> int:
    """Decode absolute target address from a 32-bit Thumb-1 BL instruction."""
    if len(opcode) != 4 or not is_thumb_bl_instruction(opcode):
        raise ValueError("opcode is not a 32-bit Thumb BL instruction")

    first = int.from_bytes(opcode[:2], "little")
    second = int.from_bytes(opcode[2:], "little")

    # Thumb-1 BL as encoded by thumb_branch.thumb_bl_bytes():
    #   first halfword:  11110 <imm11_hi>
    #   second halfword: 11111 <imm11_lo>
    # signed immediate is 22 bits, byte offset is (imm22 << 1).
    imm22 = ((first & 0x07FF) << 11) | (second & 0x07FF)
    if imm22 & (1 << 21):
        imm22 -= 1 << 22

    next_addr = src_rom_addr + 4
    return (next_addr + (imm22 << 1)) & 0xFFFFFFFF


def validate_thumb_bl_callsite(rom: bytes | bytearray, offset: int, label: str) -> bytes:
    """Ensure the target callsite is a Thumb BL before overwriting it."""
    if offset < 0 or offset + 4 > len(rom):
        raise SystemExit(
            f"Error: {label} callsite offset {offset:#x} is out of ROM bounds "
            f"(size={len(rom):#x})."
        )
    if offset % 2 != 0:
        raise SystemExit(
            f"Error: {label} callsite offset {offset:#x} is not halfword aligned for Thumb "
            "(must be 2-byte aligned)."
        )
    original = bytes(rom[offset:offset + 4])
    if not is_thumb_bl_instruction(original):
        raise SystemExit(
            f"Error: {label} callsite at {offset:#x} is not a Thumb BL instruction. "
            f"Found bytes: {original.hex(' ')}. Refusing to patch unknown site."
        )
    return original


def validate_expected_instruction_sequence(
    rom: bytes | bytearray,
    offset: int,
    expected: bytes,
    label: str,
    *,
    region: str = "us",
) -> bytes:
    """Require exact original instructions before replacing a Thumb sequence."""
    if offset < 0 or offset + len(expected) > len(rom):
        raise SystemExit(
            f"Error: {label} offset {offset:#x} is out of ROM bounds "
            f"(size={len(rom):#x})."
        )
    if offset % 2 != 0:
        raise SystemExit(f"Error: {label} offset {offset:#x} is not halfword aligned.")
    original = bytes(rom[offset:offset + len(expected)])
    if original != expected:
        raise SystemExit(
            f"Error: {label} instruction sequence at {offset:#x} did not match the "
            f"verified {region.upper()}-ROM bytes. Expected {expected.hex(' ')}, found {original.hex(' ')}."
        )
    return original


def validate_thumb_bl_callsite_target(
    rom: bytes | bytearray,
    offset: int,
    label: str,
    expected_target: int,
    *,
    rom_base: int = 0x08000000,
) -> bytes:
    """Validate both the Thumb-BL shape and its decoded retail target."""
    original = validate_thumb_bl_callsite(rom, offset, label)
    actual_target = decode_thumb_bl_target(rom_base + offset, original)
    if actual_target != expected_target:
        raise SystemExit(
            f"Error: {label} callsite at {offset:#x} targets "
            f"0x{actual_target:08X}, expected 0x{expected_target:08X}. "
            "Refusing to patch an unknown ROM revision."
        )
    return original


def validate_exact_rom_bytes(
    rom: bytes | bytearray,
    offset: int,
    expected: bytes,
    label: str,
) -> bytes:
    """Require an exact verified retail instruction sequence before overwriting it."""
    if offset < 0 or offset + len(expected) > len(rom):
        raise SystemExit(
            f"Error: {label} sequence at {offset:#x} is out of ROM bounds "
            f"(size={len(rom):#x})."
        )
    original = bytes(rom[offset:offset + len(expected)])
    if original != expected:
        raise SystemExit(
            f"Error: {label} sequence at {offset:#x} does not match the verified retail bytes. "
            f"Found {original.hex(' ')}, expected {expected.hex(' ')}. "
            "Refusing to patch an unknown ROM revision."
        )
    return original


_NATIVE_AREA_BY_REGION_TOKEN = {
    "RAINBOW_ROUTE": 0,
    "MOONLIGHT_MANSION": 1,
    "CABBAGE_CAVERN": 2,
    "MUSTARD_MOUNTAIN": 3,
    "CARROT_CASTLE": 4,
    "OLIVE_OCEAN": 5,
    "PEPPERMINT_PALACE": 6,
    "RADISH_RUINS": 7,
    "CANDY_CONSTELLATION": 8,
    "TUTORIAL": 9,
    "DIMENSION_MIRROR": 10,
}
_ROOM_REGION_AREA_PATTERN = re.compile(r"^REGION_([A-Z_]+)/ROOM_")


def load_expected_native_area_by_doors_idx() -> dict[int, int]:
    """Build the AP room-data side of the native Area Key mapping contract."""
    rooms_path = Path(__file__).resolve().parent.parent / "data" / "regions" / "rooms.json"
    with rooms_path.open("r", encoding="utf-8") as rooms_file:
        rooms = json.load(rooms_file)

    expected: dict[int, int] = {}
    for region_name, room_data in rooms.items():
        match = _ROOM_REGION_AREA_PATTERN.match(region_name)
        room_sanity = room_data.get("room_sanity") if isinstance(room_data, dict) else None
        if not isinstance(room_sanity, dict) and isinstance(room_data, dict):
            locations = room_data.get("locations")
            if isinstance(locations, dict):
                room_sanity = locations.get("room_sanity")
        if match is None or not isinstance(room_sanity, dict):
            continue
        doors_idx = room_sanity.get("bit_index")
        if not isinstance(doors_idx, int):
            continue

        native_area = _NATIVE_AREA_BY_REGION_TOKEN.get(match.group(1))
        if native_area is None:
            raise SystemExit(
                f"Error: no native Area Key area mapping for room region {region_name!r}."
            )
        previous_area = expected.setdefault(doors_idx, native_area)
        if previous_area != native_area:
            raise SystemExit(
                f"Error: rooms.json assigns doorsIdx {doors_idx} to native areas "
                f"{previous_area} and {native_area}."
            )

    if not expected:
        raise SystemExit("Error: rooms.json produced an empty native Area Key area contract.")
    return expected


def validate_area_key_native_area_contract(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Require rooms.json area names to agree with the retail native room metadata."""
    expected = load_expected_native_area_by_doors_idx()
    observed_doors_idx: set[int] = set()
    rom_base = profile.linker.rom_base
    if profile is DEFAULT_PROFILE:
        room_props_offset = ROOM_PROPS_TABLE_OFFSET
        room_props_stride = ROOM_PROPS_STRIDE
        room_props_doors_idx_offset = ROOM_PROPS_DOORS_IDX_OFFSET
        room_area_info_offset = ROOM_AREA_INFO_TABLE_OFFSET
        room_area_info_area_offset = ROOM_AREA_INFO_AREA_OFFSET
        room_area_info_count = ROOM_AREA_INFO_COUNT
    else:
        room_props_offset = profile.table_offset("room_props_offset")
        room_props_stride = profile.table_addr("room_props_stride")
        room_props_doors_idx_offset = profile.table_addr("room_props_doors_idx_offset")
        room_area_info_offset = profile.table_offset("room_area_info_offset")
        room_area_info_area_offset = profile.table_addr("room_area_info_area_offset")
        room_area_info_count = int(profile.rom_tables["room_area_info_count"])

    for room_id in range(room_area_info_count):
        info_table_entry = room_area_info_offset + (room_id * 4)
        room_props_entry = (
            room_props_offset
            + (room_id * room_props_stride)
            + room_props_doors_idx_offset
        )
        if info_table_entry + 4 > len(rom) or room_props_entry + 2 > len(rom):
            raise SystemExit("Error: native Area Key room metadata is outside the selected ROM.")

        info_address = struct.unpack_from("<I", rom, info_table_entry)[0]
        if not (rom_base <= info_address < rom_base + 0x02000000):
            continue
        area_offset = (info_address - rom_base) + room_area_info_area_offset
        if area_offset >= len(rom):
            continue

        doors_idx = struct.unpack_from("<H", rom, room_props_entry)[0]
        expected_area = expected.get(doors_idx)
        if expected_area is None:
            continue

        native_area = rom[area_offset]
        if native_area != expected_area:
            raise SystemExit(
                "Error: Area Key native/AP room mapping drift: "
                f"roomId={room_id}, doorsIdx={doors_idx}, nativeArea={native_area}, "
                f"rooms.jsonArea={expected_area}. Refusing to build a mismatched patch."
            )
        observed_doors_idx.add(doors_idx)

    missing = sorted(set(expected) - observed_doors_idx)
    if missing:
        raise SystemExit(
            "Error: Area Key native/AP room mapping is incomplete; rooms.json doorsIdx values "
            f"were not found in retail room metadata: {missing}."
        )

    print(
        "Validated Area Key native/AP room-area mapping:",
        len(observed_doors_idx),
        "doorsIdx entries",
    )


def validate_wind_chute_routes(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Reject drift in the exact entries and forced exits used for admission gates."""
    preconditions = profile.rom_hooks.get("wind_chute_preconditions")
    if preconditions is not None:
        for entry in preconditions:
            validate_exact_rom_bytes(
                rom,
                _parse_hex_int(entry["rom_offset"], field="wind_chute_preconditions.rom_offset"),
                _parse_hex_bytes(entry["expected_hex"], field="wind_chute_preconditions.expected_hex"),
                "Area Key wind chute " + str(entry["purpose"]),
            )
        return
    if profile.base_region != "us":
        return
    evidence_path = Path(__file__).resolve().parent.parent / "test/data/area_key_transports.json"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    for entry in evidence["byte_preconditions"]:
        if "special tile transition" in entry["purpose"]:
            validate_exact_rom_bytes(rom, entry["rom_offset"], bytes.fromhex(entry["expected_hex"]),
                                     "Area Key wind chute " + entry["purpose"])


def thumb_beq_bytes(src_rom_addr: int, dst_rom_addr: int) -> bytes:
    """Encode a Thumb-1 16-bit BEQ from <src_rom_addr> to <dst_rom_addr>."""
    displacement = dst_rom_addr - (src_rom_addr + 4)
    if displacement % 2 != 0 or not (-256 <= displacement <= 254):
        raise ValueError(
            f"Thumb BEQ target out of range/alignment: src={src_rom_addr:#x}, dst={dst_rom_addr:#x}"
        )
    return (0xD000 | ((displacement >> 1) & 0xFF)).to_bytes(2, "little")


def build_automatic_transition_guard_bytes(
    hook_target: int,
    *,
    rom_base: int | None = None,
    profile: Any = DEFAULT_PROFILE,
) -> bytes:
    """Build the 16-byte pre-mutation guard installed inside sub_0803FBB4."""
    base = profile.linker.rom_base if rom_base is None else rom_base
    guard_offset = profile.hook_int("automatic_transition_guard_offset")
    guard_return = profile.hook_int("automatic_transition_guard_return_rom_addr")
    guard_expected = profile.hook_bytes("automatic_transition_guard_expected_hex")
    start_addr = base + guard_offset
    guard = (
        bytes.fromhex("28 46 31 46")  # mov r0, r5; mov r1, r6
        + thumb_bl_bytes(start_addr + 4, hook_target)
        + bytes.fromhex("00 28")  # cmp r0, #0
        + thumb_beq_bytes(start_addr + 10, guard_return)
        + bytes.fromhex("C0 46 C0 46")  # two Thumb-1 NOPs
    )
    if len(guard) != len(guard_expected):
        raise AssertionError("automatic transition guard must preserve the 16-byte patch window")
    return guard


def discover_thumb_bl_callsites_to_targets(
    rom: bytes | bytearray,
    target_addrs: set[int],
    *,
    rom_base: int,
    scan_start: int,
    scan_end: int,
) -> list[int]:
    """Find Thumb BL callsites in [scan_start, scan_end) whose decoded target is in target_addrs."""
    callsites: list[int] = []
    bounded_end = min(scan_end, len(rom) - 3)
    for offset in range(scan_start, bounded_end, 2):
        opcode = bytes(rom[offset:offset + 4])
        if not is_thumb_bl_instruction(opcode):
            continue
        src_addr = rom_base + offset
        try:
            dst_addr = decode_thumb_bl_target(src_addr, opcode)
        except ValueError:
            continue
        if dst_addr in target_addrs:
            callsites.append(offset)
    return callsites


def resolve_elf_symbol_address(elf_path: str | Path, symbol_name: str) -> int:
    """Resolve the absolute address of *symbol_name* from *elf_path* via ``arm-none-eabi-nm``."""
    nm = _find_arm_binutil("arm-none-eabi-nm")
    try:
        result = subprocess.run(
            [nm, str(elf_path)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except FileNotFoundError as e:
        raise SystemExit(f"Error: failed to execute {nm}") from e
    except subprocess.CalledProcessError as e:
        raise SystemExit(
            f"Error: failed to inspect ELF symbols in {elf_path}:\n{(e.stdout or '').rstrip()}"
        ) from e

    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 3 and parts[-1] == symbol_name:
            try:
                return int(parts[0], 16)
            except ValueError:
                break

    raise SystemExit(f"Error: symbol '{symbol_name}' not found in ELF {elf_path}")


def require_bsdiff4() -> Any:
    """Import and return ``bsdiff4`` or exit with installation guidance."""
    try:
        import bsdiff4  # type: ignore[import-untyped]
        return bsdiff4
    except ModuleNotFoundError as e:
        raise SystemExit(
            "Error: Python package 'bsdiff4' is not installed.\n"
            "Install it in the SAME environment you run this script with:\n"
            "  python -m pip install bsdiff4\n"
        ) from e


_TMP_REGION_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _strip_rom_quotes(value: str) -> str:
    return value.strip().strip('"').strip("'").strip()


def read_rom_path_from_tmp(tmp_path: str, region: str = "us", *, allow_bare: bool | None = None) -> str:
    """Read a clean ROM path for ``region`` from ``tmp_path``.

    Supports both legacy single-line paths (used for ``us`` when unkeyed, or
    when ``allow_bare=True``) and multi-region ``<region>=<path>`` entries,
    skipping blank and ``#`` comment lines.
    """
    norm_region = region.strip().lower() or "us"
    keyed: dict[str, str] = {}
    bare_paths: list[str] = []
    try:
        with open(tmp_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                unquoted = _strip_rom_quotes(stripped)
                if not unquoted:
                    continue
                if "=" in stripped and not Path(unquoted).is_file():
                    key_raw, _, val_raw = stripped.partition("=")
                    key_norm = key_raw.strip().lower()
                    if _TMP_REGION_KEY_RE.fullmatch(key_norm):
                        val_clean = _strip_rom_quotes(val_raw)
                        if val_clean:
                            keyed.setdefault(key_norm, val_clean)
                        continue
                bare_paths.append(unquoted)
    except FileNotFoundError as e:
        raise SystemExit(
            f"Error: '{tmp_path}' not found.\n"
            f"Create '{tmp_path}' with '<region>=<path>' lines (or 'rom_path_<region>.tmp') "
            "pointing to your clean base ROMs."
        ) from e

    use_bare = (norm_region == "us") if allow_bare is None else allow_bare
    if norm_region in keyed:
        return keyed[norm_region]
    if use_bare and bare_paths:
        return bare_paths[0]
    if keyed or bare_paths:
        raise SystemExit(
            f"Error: '{tmp_path}' contains no usable ROM path for region '{norm_region}'.\n"
            f"Add a '{norm_region}=<path>' line to '{tmp_path}' or create 'rom_path_{norm_region}.tmp'."
        )

    raise SystemExit(
        f"Error: '{tmp_path}' exists but contains no usable ROM path.\n"
        "Put the full path to the ROM on the first line."
    )


def resolve_rom_path_from_file(payload_dir: Path, region: str = "us") -> tuple[str, Path]:
    """Resolve the file-mode ROM path and backing ``.tmp`` file for ``region``."""
    norm_region = region.strip().lower() or "us"
    regional_tmp = payload_dir / f"rom_path_{norm_region}.tmp"
    if regional_tmp.exists():
        # Per-region files allow either a bare line or <region>=<path>.
        return read_rom_path_from_tmp(str(regional_tmp), region=norm_region, allow_bare=True), regional_tmp
    default_tmp = payload_dir / ROM_PATH_TMP
    if norm_region == "us":
        return read_rom_path_from_tmp(ROM_PATH_TMP if payload_dir == Path.cwd() else str(default_tmp)), default_tmp
    return (
        read_rom_path_from_tmp(
            ROM_PATH_TMP if payload_dir == Path.cwd() else str(default_tmp),
            region=norm_region,
        ),
        default_tmp,
    )


def safe_unlink(path: str) -> None:
    """Remove an intermediary file if present, warning rather than failing on OS errors."""
    try:
        os.remove(path)
        print("Deleted intermediary ROM:", path)
    except FileNotFoundError:
        return
    except Exception as e:
        print(f"Warning: failed to delete intermediary ROM '{path}': {e}")


def _lock_pid_from_file(lock_path: Path) -> int | None:
    try:
        text = lock_path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    except Exception:
        return None

    for line in text.splitlines():
        if line.startswith("pid="):
            raw = line.split("=", 1)[1].strip()
            if raw.isdigit():
                return int(raw)
    return None


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def acquire_run_lock(lock_path: Path) -> None:
    """Acquire an exclusive PID lock file, reclaiming stale locks from exited runs."""
    try:
        # O_EXCL guarantees only one patch_rom.py run can hold the lock at a time.
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"pid={os.getpid()}\n")
            f.write(f"started={datetime.now().isoformat(timespec='seconds')}\n")
        return
    except FileExistsError:
        existing_pid = _lock_pid_from_file(lock_path)
        if existing_pid is not None and not _pid_is_running(existing_pid):
            print(f"Stale lock detected for exited pid={existing_pid}; reclaiming lock.")
            try:
                lock_path.unlink()
            except Exception as e:
                raise SystemExit(
                    f"Error: found stale lock but failed to remove it: {lock_path}\n{e}"
                ) from e
            return acquire_run_lock(lock_path)

        raise SystemExit(
            f"Error: another patch generation appears to be running (lock file exists): {lock_path}\n"
            "If no patch job is active, delete the lock file and retry."
        )


def release_run_lock(lock_path: Path) -> None:
    """Release *lock_path* if present without raising on missing files."""
    try:
        lock_path.unlink()
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"Warning: failed to remove lock file '{lock_path}': {e}")


def _bsdiff_worker(
    in_path: str,
    intermediary_rom: str,
    tmp_patch_path: str,
    result_queue: MultiprocessingQueue[str],
) -> None:
    try:
        bsdiff4 = require_bsdiff4()
        bsdiff4.file_diff(in_path, intermediary_rom, tmp_patch_path)
        result_queue.put("")
    except Exception as e:  # pragma: no cover - exercised only on worker failure
        result_queue.put(str(e))


def generate_bsdiff_with_timeout(in_path: str, intermediary_rom: str, patch_path: str) -> None:
    """Compute a bsdiff4 patch in an isolated worker process with timeout protection."""
    with tempfile.TemporaryDirectory(prefix="kirbyam-bsdiff-") as tmpdir:
        tmpdir_path = Path(tmpdir)
        local_in = tmpdir_path / "clean_base.gba"
        local_out = tmpdir_path / "patched_base.gba"
        local_patch = tmpdir_path / "base_patch.bsdiff4"

        print(f"Preparing local temp workspace for bsdiff: {tmpdir_path}")
        shutil.copy2(in_path, local_in)
        shutil.copy2(intermediary_rom, local_out)

        result_queue: MultiprocessingQueue[str] = mp.Queue()
        proc = mp.Process(
            target=_bsdiff_worker,
            args=(str(local_in), str(local_out), str(local_patch), result_queue),
            daemon=True,
        )
        proc.start()

        start = time.monotonic()
        last_heartbeat = start

        while proc.is_alive():
            now = time.monotonic()
            elapsed = int(now - start)
            if BSDIFF_TIMEOUT_SECONDS > 0 and elapsed >= BSDIFF_TIMEOUT_SECONDS:
                proc.terminate()
                proc.join(timeout=5)
                raise SystemExit(
                    "Error: bsdiff generation timed out.\n"
                    f"Elapsed: {elapsed}s, timeout: {BSDIFF_TIMEOUT_SECONDS}s\n"
                    "You can raise the timeout with KIRBYAM_BSDIFF_TIMEOUT_SECONDS, "
                    "or investigate system load/IO contention."
                )

            if BSDIFF_HEARTBEAT_SECONDS > 0 and now - last_heartbeat >= BSDIFF_HEARTBEAT_SECONDS:
                print(f"BSdiff still running... {elapsed}s elapsed")
                last_heartbeat = now

            proc.join(timeout=1)

        proc.join(timeout=5)

        worker_error = ""
        if not result_queue.empty():
            worker_error = result_queue.get_nowait()

        if proc.exitcode not in (0, None) or worker_error:
            msg = worker_error or f"worker exited with code {proc.exitcode}"
            raise SystemExit(f"Error generating bsdiff patch '{patch_path}': {msg}")

        shutil.move(local_patch, patch_path)


def md5_file(path: str, chunk_size: int = 1024 * 1024) -> str:
    """Compute lowercase hexadecimal MD5 digest of *path* in streaming chunks."""
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def get_rom_size_warning(rom_size: int, expected_size: int = EXPECTED_BASE_ROM_SIZE) -> str | None:
    """Return a warning message if *rom_size* differs from *expected_size*, else ``None``."""
    if rom_size == expected_size:
        return None
    return f"Warning: ROM size is {rom_size:#x}, expected {expected_size:#x}. Proceeding anyway."


def load_expected_rom_md5_from_rom_py() -> str:
    """
    Load expected base ROM MD5 from worlds/kirbyam/rom.py as a package import so
    relative imports inside rom.py work.

    Assumptions:
      - patch_rom.py is at .../worlds/kirbyam/kirby_ap_payload/patch_rom.py
      - repo root is 3 parents up from this script (contains 'worlds/')
      - expected hash lives at KirbyAmProcedurePatch.hash
    """
    script_path = Path(__file__).resolve()
    repo_root = script_path.parents[3]  # repo root containing 'worlds/'

    repo_root_str = str(repo_root)
    added = False
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)
        added = True

    try:
        # Import as a proper package module so rom.py's relative imports work.
        import importlib

        mod = importlib.import_module("worlds.kirbyam.rom")

        if not hasattr(mod, "KirbyAmProcedurePatch"):
            raise SystemExit("--hash-debug: worlds.kirbyam.rom does not define KirbyAmProcedurePatch")

        cls = getattr(mod, "KirbyAmProcedurePatch")
        if not hasattr(cls, "hash"):
            raise SystemExit("--hash-debug: KirbyAmProcedurePatch has no attribute 'hash'")

        expected = getattr(cls, "hash")
        if not isinstance(expected, str) or not expected:
            raise SystemExit("--hash-debug: KirbyAmProcedurePatch.hash is not a non-empty string")

        expected = expected.strip().lower()
        if any(c not in "0123456789abcdef" for c in expected) or len(expected) != 32:
            raise SystemExit(
                "--hash-debug: KirbyAmProcedurePatch.hash does not look like an MD5 hex digest.\n"
                f"Value: {expected!r}"
            )

        return expected
    except ModuleNotFoundError as e:
        raise SystemExit(
            "--hash-debug: Failed to import worlds.kirbyam.rom.\n"
            f"Repo root used: {repo_root_str}\n"
            f"Original error: {e}"
        ) from e
    finally:
        # Optional rollback to keep environment clean
        if added:
            try:
                sys.path.remove(repo_root_str)
            except ValueError:
                pass


def hash_debug_report(
    in_path: str,
    source_type: str,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Print computed vs. expected base ROM MD5 diagnostics without modifying files."""
    print("")
    print("=== HASH DEBUG (BASE ROM) ===")
    print("Source type:", source_type)
    print("ROM profile region:", profile.region)
    print("Base ROM path:", in_path)

    if source_type == "file":
        regional_tmp = Path(f"rom_path_{profile.region}.tmp").resolve()
        tmp = regional_tmp if regional_tmp.exists() else Path(ROM_PATH_TMP).resolve()
        print("rom path file:", str(tmp))
        if tmp.exists():
            try:
                line0 = tmp.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
                if line0:
                    print("rom path file first line:", line0[0])
            except Exception as e:
                print(f"Warning: could not read {tmp.name} for display: {e}")
        else:
            print("rom_path.tmp exists: False")

    p = Path(in_path)
    print("Exists:", p.exists())
    if not p.exists():
        print("=== HASH DEBUG END (ROM MISSING) ===")
        print("")
        return

    try:
        size = p.stat().st_size
        print("Size (bytes):", size)
    except Exception as e:
        print(f"Warning: could not stat ROM file: {e}")

    # Compute MD5 of base ROM
    actual = md5_file(in_path)

    # Load expected MD5 from the active regional profile
    expected = str(profile.provenance.md5).strip().lower()

    # Adjacent lines, explicitly labeled
    print(f"Expected MD5 (profile '{profile.region}'): {expected}")
    print(f"Computed MD5 (selected base ROM):  {actual}")

    if actual.lower() == expected.lower():
        print("Result: MATCH (base ROM MD5 matches expected).")
    else:
        print("Result: MISMATCH (base ROM MD5 does NOT match expected).")
        print(f"Action: verify you're using the clean, unmodified '{profile.region}' ROM file.")

    print("=== HASH DEBUG END ===")
    print("")


def parse_args(argv: list[str]) -> dict[str, Any]:
    """Parse ``patch_rom.py`` CLI arguments into a normalized options dictionary."""
    available_regions = available_rom_profiles() or ("us",)
    parser = argparse.ArgumentParser(
        prog=os.path.basename(argv[0]),
        description="Build payload, patch ROM, and generate a bsdiff4 patch.",
        epilog="The patch is written to worlds/kirbyam/data/base_patch_<region>.bsdiff4.",
    )
    parser.add_argument(
        "--source-type",
        choices=("file", "arg"),
        default="file",
        help="Where to get the base ROM path: 'file' reads rom_path.tmp, 'arg' uses positional IN_ROM.",
    )
    parser.add_argument(
        "--region",
        choices=available_regions,
        default="us",
        help="Regional ROM profile under worlds/kirbyam/rom_profiles/ (default: us).",
    )
    parser.add_argument(
        "--hash-debug",
        action="store_true",
        help="Compute and print MD5 of selected base ROM and compare to KirbyAmProcedurePatch.hash from rom.py.",
    )
    parser.add_argument(
        "in_rom", metavar="IN_ROM", nargs="?",
        help="Path to the clean retail ROM (required with --source-type arg only).",
    )
    ns = parser.parse_args(argv[1:])
    if ns.source_type == "arg":
        if ns.in_rom is None:
            parser.error("--source-type arg requires IN_ROM")
        in_path = ns.in_rom
    else:
        if ns.in_rom is not None:
            parser.error("IN_ROM is only accepted with --source-type arg; file mode reads rom_path.tmp")
        in_path, _ = resolve_rom_path_from_file(Path.cwd(), region=ns.region)

    return {
        "source_type": ns.source_type,
        "region": ns.region,
        "in_path": in_path,
        "patch_path": str(get_fixed_patch_out(ns.region)),
        "hash_debug": bool(ns.hash_debug),
    }


def ensure_patch_output_dir_exists(patch_path: str) -> None:
    """Fail if the output patch's parent directory does not already exist."""
    patch_out_dir = Path(patch_path).resolve().parent
    if not patch_out_dir.exists():
        raise SystemExit(
            f"Error: patch output directory does not exist: {patch_out_dir}\n"
            "Create it (worlds/kirbyam/data/) and re-run. patch_rom.py will not create folders."
        )


def load_payload_and_validate(profile: Any = DEFAULT_PROFILE) -> tuple[bytes, Path]:
    """Read compiled ``payload.bin``, enforce size/marker bounds, and locate ``payload.elf``."""
    try:
        with open("payload.bin", "rb") as f:
            payload = f.read()
    except FileNotFoundError as e:
        raise SystemExit(
            "Error: payload.bin not found. Ensure your build produces payload.bin in the current directory."
        ) from e

    max_size = profile.linker.payload_max_size
    if len(payload) > max_size:
        raise SystemExit(f"payload.bin too large: {len(payload)} bytes (max {max_size:#x})")

    area_keys_offset = profile.linker.ap_config_offset - profile.linker.payload_offset
    if payload[area_keys_offset:area_keys_offset + 4] != (0x414B0101).to_bytes(4, "little"):
        raise SystemExit("Error: payload Area Keys config marker missing; rebuild the native payload")

    payload_elf_path = Path("payload.elf")
    if not payload_elf_path.exists():
        raise SystemExit(
            "Error: payload.elf not found after build; cannot resolve payload hook symbols."
        )

    return payload, payload_elf_path


def resolve_payload_hook_targets(
    payload_elf_path: Path,
    profile: Any = DEFAULT_PROFILE,
) -> dict[str, int]:
    """Resolve all C/ASM hook entry addresses from ``payload.elf``."""
    targets = {
        "goal_transition_target": resolve_elf_symbol_address(payload_elf_path, "ap_goal_transition_entry"),
        "goal_start_target": resolve_elf_symbol_address(payload_elf_path, "ap_goal_start_callback"),
        "goal_landed_target": resolve_elf_symbol_address(payload_elf_path, "ap_goal_landed_callback"),
        "treasure_paint_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_treasure_paint_selection"),
        "vitality_menu_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_vitality_collection_menu_count"),
        "initial_health_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_initial_health_capacity"),
        "copy_room_load_target": resolve_elf_symbol_address(payload_elf_path, "ap_copy_room_load_entry"),
        "copy_room_clear_target": resolve_elf_symbol_address(payload_elf_path, "ap_copy_room_clear_entry"),
        "copy_room_state_target": resolve_elf_symbol_address(payload_elf_path, "ap_copy_room_state_entry"),
        "health_hud_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_draw_health_hud"),
        "hub_trap_hook_target": resolve_elf_symbol_address(payload_elf_path, "ap_after_tasks"),
        "main_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_hook_entry"),
        "boss_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_boss_defeat_collect_shard"),
        "boss_already_owned_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_boss_defeat_already_owned_reward"),
        "minor_chest_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_collect_small_chest"),
        "minor_chest_reward_popup_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_minor_chest_reward_popup_hook"),
        "big_chest_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_collect_big_chest"),
        "vitality_chest_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_collect_vitality_chest"),
        "spray_paint_chest_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_collect_spray_paint_chest"),
        "sound_player_chest_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_collect_sound_player_chest"),
        "hub_switch_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_world_map_unlock_call"),
        "hub_switch_init_state_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_hub_switch_init_state_lookup"),
        "small_switch_effect_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_small_switch_effect"),
        "special_door_state_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_query_special_door_state"),
        "automatic_transition_guard_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_prepare_automatic_transition_entry"),
        "button_special_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_button_special_transition_entry"),
        "explicit_room_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_explicit_room_transition"),
        "warp_star_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_warp_star_transition_entry"),
        "cannon_board_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_cannon_board_transition"),
        "cannon_launch_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_cannon_launch_entry"),
        "unknown83_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_unknown83_transport_update"),
        "mirror_shard_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_mirror_shard_update"),
        "ability_transition_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_request_copy_ability_transition"),
        "ability_transition_start_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_start_copy_ability_transition"),
        "chest_initializer_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_initialize_chest"),
        "chest_popup_room_counter_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_chest_popup_room_counter"),
        "ability_commit_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_commit_copy_ability_transition"),
        "starting_color_start_game_hook_target": resolve_elf_symbol_address(
            payload_elf_path, "ap_on_start_single_player_game"),
    }
    targets["file_selector_draw_target"] = resolve_elf_symbol_address(
        payload_elf_path, "ap_draw_single_file_selector")
    for site in profile.battery_sites:
        targets[site.symbol] = resolve_elf_symbol_address(payload_elf_path, site.symbol)
    return {name: target & ~1 for name, target in targets.items()}


_PAYLOAD_TARGET_LABELS = {
    "file_selector_draw_target": "native file selector disabled-row styling",
    "goal_transition_target": "Goal Game doorway transition",
    "goal_start_target": "Goal Game start callback",
    "goal_landed_target": "Goal Game landing callback",
    "copy_room_load_target": "Copy Room load guard",
    "copy_room_clear_target": "Copy Room clear guard",
    "copy_room_state_target": "Copy Room state guard",
    "health_hud_hook_target": "health HUD trailing-tile cleanup",
    "treasure_paint_hook_target": "explicit treasure paint choice",
    "initial_health_hook_target": "configured native initial health",
    "vitality_menu_hook_target": "bounded native collection menu",
    "hub_trap_hook_target": "hub trap scheduler hook",
    "main_hook_target": "main hook",
    "boss_hook_target": "boss shard hook",
    "boss_already_owned_hook_target": "boss already-owned reward hook",
    "minor_chest_hook_target": "minor chest hook",
    "minor_chest_reward_popup_hook_target": "minor chest reward popup hook",
    "big_chest_hook_target": "big chest hook",
    "vitality_chest_hook_target": "vitality chest hook",
    "spray_paint_chest_hook_target": "spray paint chest hook",
    "sound_player_chest_hook_target": "sound player/music-sheet chest hook",
    "hub_switch_hook_target": "hub switch hook",
    "hub_switch_init_state_hook_target": "hub switch initialization state hook",
    "small_switch_effect_hook_target": "lever small-switch effect hook",
    "special_door_state_hook_target": "Area Key mirror visual-state hook",
    "automatic_transition_guard_target": "Area Key automatic-transition guard",
    "button_special_transition_hook_target": "Area Key button-transition hook",
    "explicit_room_transition_hook_target": "Area Key explicit-room-transition hook",
    "warp_star_transition_hook_target": "Area Key warp-star transition hook",
    "cannon_board_transition_hook_target": "Area Key cannon pre-boarding hook",
    "cannon_launch_hook_target": "Room Rando cannon launch override hook",
    "unknown83_transition_hook_target": "Area Key Unknown 83 transport hook",
    "mirror_shard_transition_hook_target": "Area Key Mirror Shard transition hook",
    "ability_transition_hook_target": "ability transition hook",
    "ability_transition_start_hook_target": "ability transition-start hook",
    "starting_color_start_game_hook_target": "starting-color game-start hook",
    "chest_initializer_hook_target": "lever-aware chest initializer",
    "chest_popup_room_counter_hook_target": "lever-aware popup wall counter",
    "ability_commit_hook_target": "final ability commit gate",
}


def validate_payload_targets(
    hook_targets: dict[str, int],
    payload_rom_start: int,
    payload_rom_end: int,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Ensure every resolved ELF hook symbol lies within its permitted ROM/extension region."""
    ext_start = profile.linker.extension_addr
    ext_copy_room = profile.linker.extension_slots["copy_room_info"]
    for name, target in hook_targets.items():
        if name in ("goal_start_target", "goal_landed_target"):
            if not ext_start <= target < ext_copy_room:
                raise SystemExit("Goal Game callback outside extension")
            continue
        if not (payload_rom_start <= target < payload_rom_end):
            raise SystemExit(
                "Error: "
                f"{_PAYLOAD_TARGET_LABELS.get(name, name)} target address out of expected payload range.\n"
                f"Resolved address: 0x{target:08X}, expected within "
                f"[0x{payload_rom_start:08X}, 0x{payload_rom_end:08X}). "
                "Check your payload.elf link address and PAYLOAD_OFFSET."
            )


def build_goal_game_writes(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate Goal Game callbacks and doorway callsite, returning replacement ROM writes."""
    writes = {}
    rom_base = profile.linker.rom_base
    ext_start = profile.linker.extension_addr
    ext_copy_room = profile.linker.extension_slots["copy_room_info"]
    goal_cfg = profile.rom_hooks["goal_game"]
    start_off = _parse_hex_int(
        goal_cfg["start_callback_pointer_offset"],
        field="rom_hooks.goal_game.start_callback_pointer_offset",
    )
    landed_off = _parse_hex_int(
        goal_cfg["landed_callback_pointer_offset"],
        field="rom_hooks.goal_game.landed_callback_pointer_offset",
    )
    doorway_off = _parse_hex_int(
        goal_cfg["doorway_transition_call_offset"],
        field="rom_hooks.goal_game.doorway_transition_call_offset",
    )
    for offset, native, key in (
        (start_off, profile.thumb_fn("goal_start_callback"), "goal_start_target"),
        (landed_off, profile.thumb_fn("goal_landed_callback"), "goal_landed_target"),
    ):
        validate_expected_instruction_sequence(
            rom, offset, native.to_bytes(4, "little"), key, region=profile.region
        )
        target = targets[key] | 1
        if not ext_start <= target < ext_copy_room:
            raise SystemExit("Goal Game callback outside extension")
        writes[offset] = target.to_bytes(4, "little")
    validate_expected_instruction_sequence(
        rom,
        doorway_off,
        thumb_bl_bytes(rom_base + doorway_off, profile.fn("goal_doorway_transition")),
        "Goal Game doorway transition",
        region=profile.region,
    )
    writes[doorway_off] = thumb_bl_bytes(rom_base + doorway_off, targets["goal_transition_target"])
    return writes


# Verified selector sites in code_08138D64.c (USA defaults from rom_profiles/us.json).
# The original title dispatch, file previews, mode menu and save code are deliberately untouched.
FILE_SELECTOR_DRAW_ADDR = DEFAULT_PROFILE.fn("file_select_draw")
FILE_SELECTOR_DRAW_OFFSETS = _file_selector_draw_offsets(DEFAULT_PROFILE)
FILE_SELECTOR_EDITS = _file_selector_edits(DEFAULT_PROFILE)


# CreateTitleScreen's task-main and task-destructor literals (USA defaults from rom_profiles/us.json).
TITLE_BADGE_CALLBACKS = _title_badge_callbacks(DEFAULT_PROFILE)


def build_title_badge_writes(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Patch title-screen task callback pointers to render the AP badge."""
    writes = {}
    code_start = profile.linker.extension_addr + 0x30
    code_end = profile.linker.extension_slots["candy912_config"]
    for offset, native, symbol in _title_badge_callbacks(profile):
        validate_exact_rom_bytes(rom, offset, native.to_bytes(4, "little"), symbol)
        address = targets[symbol] & ~1
        if not code_start <= address < code_end:
            raise SystemExit(f"{symbol}: title badge callback outside extension code")
        writes[offset] = (address | 1).to_bytes(4, "little")
    return writes


def build_file_selector_writes(
    rom: bytes | bytearray,
    draw_target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Patch single-file selector edits and palette-muting draw callsites."""
    writes = {}
    rom_base = profile.linker.rom_base
    draw_fn = profile.fn("file_select_draw")
    for offset, expected, replacement, label in _file_selector_edits(profile):
        validate_exact_rom_bytes(rom, offset, expected, label)
        writes[offset] = replacement
    for offset in _file_selector_draw_offsets(profile):
        validate_thumb_bl_callsite_target(
            rom, offset, "File selector draw", draw_fn, rom_base=rom_base
        )
        writes[offset] = thumb_bl_bytes(rom_base + offset, draw_target)
    return writes


COPY_ROOM_NATIVE_CALLS = _copy_room_native_calls(DEFAULT_PROFILE)


# Exact writer/read windows (USA defaults from rom_profiles/us.json). Each
# containing function saves LR, and its current LR is dead here; extension
# adapters preserve all other live state.
BATTERY_SITES = _battery_sites(DEFAULT_PROFILE)


def build_battery_writes(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate battery hook callsites and encode Thumb BL branches into trampolines."""
    writes = {}
    rom_base = profile.linker.rom_base
    payload_start = profile.linker.payload_rom_addr
    config_start = profile.linker.ap_config_addr
    for name, (offset, original) in _battery_sites(profile).items():
        validate_expected_instruction_sequence(
            rom, offset, bytes.fromhex(original), name, region=profile.region
        )
        target = targets[name]
        if type(target) is not int or not payload_start <= target < config_start or target & 1:
            raise SystemExit("Battery trampoline outside guarded main payload")
        writes[offset] = thumb_bl_bytes(rom_base + offset, target)
    return writes


def build_phone_gate_writes(
    rom: bytes | bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Gate the common R entry, never L or individual state-specific callsites."""
    phone_cfg = profile.rom_hooks["phone_gate"]
    entry_offset = _parse_hex_int(
        phone_cfg["entry_offset"], field="rom_hooks.phone_gate.entry_offset"
    )
    expected = _parse_hex_bytes(
        phone_cfg["expected_hex"], field="rom_hooks.phone_gate.expected_hex"
    )
    ext_start = profile.linker.extension_addr
    ext_phone_cfg = profile.linker.extension_slots["phone_config"]
    validate_expected_instruction_sequence(
        rom, entry_offset, expected, "Phone R entry prologue", region=profile.region
    )
    if not ext_start <= (target & ~1) < ext_phone_cfg:
        raise SystemExit("Phone entry is outside the verified ROM extension")
    return {entry_offset: bytes.fromhex("00 4b 18 47") + (target | 1).to_bytes(4, "little")}


def build_copy_room_context_writes(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Wrap exact regional calls, preserving native selector, bounds and save layout."""
    writes = {}
    rom_base = profile.linker.rom_base
    for native, key, offsets in _copy_room_native_calls(profile):
        for offset in offsets:
            validate_expected_instruction_sequence(
                rom, offset, thumb_bl_bytes(rom_base + offset, native), key, region=profile.region
            )
            writes[offset] = thumb_bl_bytes(rom_base + offset, targets[key])
    return writes


def build_copy_room_native_grant_writes(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Keep native switch progress/cleanup without all-switch room ownership."""
    cfg = profile.rom_hooks["copy_room_native_grant"]
    grant_offset = _parse_hex_int(
        cfg["grant_offset"], field="rom_hooks.copy_room_native_grant.grant_offset"
    )
    grant_expected = _parse_hex_bytes(
        cfg["grant_expected_hex"], field="rom_hooks.copy_room_native_grant.grant_expected_hex"
    )
    patch_offset = _parse_hex_int(
        cfg["patch_offset"], field="rom_hooks.copy_room_native_grant.patch_offset"
    )
    patch_replacement = _parse_hex_bytes(
        cfg["patch_replacement_hex"],
        field="rom_hooks.copy_room_native_grant.patch_replacement_hex",
    )
    cleanup_offset = _parse_hex_int(
        cfg["cleanup_offset"], field="rom_hooks.copy_room_native_grant.cleanup_offset"
    )
    cleanup_expected = _parse_hex_bytes(
        cfg["cleanup_expected_hex"],
        field="rom_hooks.copy_room_native_grant.cleanup_expected_hex",
    )
    validate_expected_instruction_sequence(
        rom, grant_offset, grant_expected, "Copy Room native grant", region=profile.region
    )
    validate_expected_instruction_sequence(
        rom, cleanup_offset, cleanup_expected, "Copy Room native cleanup", region=profile.region
    )
    return {patch_offset: patch_replacement}


# Native register contracts: full-room scanner holds template/LevelInfo in
# r6/r7; both strip scanners use r5/r7. Validate the surrounding instructions,
# not just the BL, before installing their adapters.
AREA_OBJECT_SPAWN_SITES = _area_object_spawn_sites(DEFAULT_PROFILE)
AREA_OBJECT_TASK_POINTERS = _area_object_task_pointers(DEFAULT_PROFILE)
AREA_DOOR_DECORATION_SITES = _area_door_decoration_sites(DEFAULT_PROFILE)


def build_area_object_writes(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate and encode Area Key object spawn, task, and door-decoration hook writes."""
    writes = {}
    rom_base = profile.linker.rom_base
    decoration_fn = profile.fn("area_door_decoration")
    decoration_sites = _area_door_decoration_sites(profile)
    scan_end = profile.hook_int("area_door_decoration_scan_end")
    found = discover_thumb_bl_callsites_to_targets(
        rom, {decoration_fn}, rom_base=rom_base, scan_start=0, scan_end=scan_end,
    )
    if found != list(decoration_sites):
        raise SystemExit("Error: Area Door decoration callsite inventory changed")
    for offset, (adapter, expected) in _area_object_spawn_sites(profile).items():
        validate_exact_rom_bytes(rom, offset - 6, expected, "Area Key spawn scanner register contract")
        writes[offset] = thumb_bl_bytes(rom_base + offset, targets["ap_area_spawn_" + adapter + "_entry"])
    for offset, (native, name) in _area_object_task_pointers(profile).items():
        validate_exact_rom_bytes(rom, offset, native.to_bytes(4, "little"), "Area Key native task callback")
        writes[offset] = (targets[name] | 1).to_bytes(4, "little")
    for offset in decoration_sites:
        validate_thumb_bl_callsite_target(
            rom, offset, "Area Door decoration", decoration_fn, rom_base=rom_base
        )
        writes[offset] = thumb_bl_bytes(rom_base + offset, targets["ap_area_door_decoration_entry"])
    return writes


def build_hub_teleport_writes(
    rom: bytes | bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Fail closed on the regional scheduler call, native input decoder and warp-star sequence."""
    rom_base = profile.linker.rom_base
    offset = _parse_hex_int(
        profile.rom_hooks["hub_teleport"]["scheduler_call_offset"],
        field="rom_hooks.hub_teleport.scheduler_call_offset",
    )
    validate_expected_instruction_sequence(
        rom,
        offset,
        thumb_bl_bytes(rom_base + offset, profile.fn("tasks_run_all")),
        "hub trap scheduler call",
        region=profile.region,
    )
    for contract in profile.hub_teleport_contracts:
        if hashlib.sha256(rom[contract.start:contract.end]).hexdigest() != contract.sha256:
            raise SystemExit(
                f"Error: hub trap native transition contract differs from verified {profile.region.upper()} ROM"
            )
    return {offset: thumb_bl_bytes(rom_base + offset, target)}


def build_payload_hook_bl_bytes(
    hook_targets: dict[str, int],
    rom_base: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[str, bytes]:
    """Encode Thumb BL patch byte sequences for the fixed primary payload hooks."""
    return {
        "main_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("main_hook_offset"),
            hook_targets["main_hook_target"],
        ),
        "boss_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("boss_collect_shard_call_offset"),
            hook_targets["boss_hook_target"],
        ),
        "minor_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("minor_chest_collect_call_offset"),
            hook_targets["minor_chest_hook_target"],
        ),
        "minor_chest_reward_popup_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("minor_chest_reward_popup_hook_offset"),
            hook_targets["minor_chest_reward_popup_hook_target"],
        ),
        "big_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("big_chest_collect_call_offset"),
            hook_targets["big_chest_hook_target"],
        ),
        "vitality_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("vitality_chest_collect_call_offset"),
            hook_targets["vitality_chest_hook_target"],
        ),
        "spray_paint_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("spray_paint_chest_collect_call_offset"),
            hook_targets["spray_paint_chest_hook_target"],
        ),
        "sound_player_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("sound_player_chest_collect_call_offset"),
            hook_targets["sound_player_chest_hook_target"],
        ),
        "hub_switch_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("big_switch_unlock_call_offset"),
            hook_targets["hub_switch_hook_target"],
        ),
        "hub_switch_init_state_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("big_switch_init_state_lookup_call_offset"),
            hook_targets["hub_switch_init_state_hook_target"],
        ),
        "small_switch_effect_hook_bl_bytes": thumb_bl_bytes(
            rom_base + profile.hook_int("small_switch_effect_call_offset"),
            hook_targets["small_switch_effect_hook_target"],
        ),
        "automatic_transition_guard_bytes": build_automatic_transition_guard_bytes(
            hook_targets["automatic_transition_guard_target"],
            rom_base=rom_base,
            profile=profile,
        ),
    }


def load_rom_and_validate(
    in_path: str,
    profile: Any = DEFAULT_PROFILE,
) -> tuple[bytearray, bool]:
    """Read the input base ROM and warn if its size differs from the regional expectation."""
    try:
        with open(in_path, "rb") as f:
            rom = bytearray(f.read())
    except FileNotFoundError as e:
        raise SystemExit(f"Error: input ROM not found: {in_path}") from e

    warning = get_rom_size_warning(len(rom), expected_size=profile.provenance.expected_rom_size)
    if warning is not None:
        print(warning)
    return rom, warning is None


def validate_hub_unlock_callback_table(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Verify the native hub-switch unlock callback pointer table matches *profile*."""
    start = profile.table_offset("hub_unlock_callbacks")
    expected = b"".join(value.to_bytes(4, "little") for value in profile.hub_unlock_callbacks())
    if bytes(rom[start:start + len(expected)]) != expected:
        raise SystemExit("Unexpected Hub unlock callback table; refusing to patch")


def validate_candy_room_table(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Verify the native Candy exclusion room ID table matches *profile*."""
    start = profile.table_offset("candy_exclusion_rooms")
    room_ids = profile.rom_tables["candy_exclusion_room_ids"]
    expected = b"".join(int(room).to_bytes(2, "little") for room in room_ids)
    if rom[start:start + len(expected)] != expected:
        raise SystemExit("Error: unverified native Candy exclusion room table")


def validate_receipt_sound_native_contract(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Confirm the callable regional Thumb entry and three retail mixer assignments."""
    start = profile.fn("m4a_song_num_start") - profile.linker.rom_base
    signature = _parse_hex_bytes(
        profile.rom_hooks["receipt_sound"]["start_signature_hex"],
        field="rom_hooks.receipt_sound.start_signature_hex",
    )
    if rom[start:start + len(signature)] != signature:
        raise SystemExit("Unexpected native m4aSongNumStart signature")
    song_table_offset = profile.table_offset("song_table")
    for song, player in _receipt_sound_song_players(profile):
        offset = song_table_offset + song * 8 + 4
        if rom[offset:offset + 4] != struct.pack("<HH", player, player):
            raise SystemExit(f"Unexpected native receipt song player for {song:#x}")


def validate_rom_callsite_instructions(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> dict[str, bytes]:
    """Verify every hooked retail callsite instruction and return their expected BL bytes."""
    validate_hub_unlock_callback_table(rom, profile)
    rom_base = profile.linker.rom_base
    boss_offset = profile.hook_int("boss_collect_shard_call_offset")
    minor_chest_offset = profile.hook_int("minor_chest_collect_call_offset")
    minor_popup_offset = profile.hook_int("minor_chest_reward_popup_hook_offset")
    minor_popup_expected = profile.hook_bytes("minor_chest_reward_popup_expected_hex")
    big_chest_offset = profile.hook_int("big_chest_collect_call_offset")
    vitality_offset = profile.hook_int("vitality_chest_collect_call_offset")
    spray_paint_offset = profile.hook_int("spray_paint_chest_collect_call_offset")
    sound_player_offset = profile.hook_int("sound_player_chest_collect_call_offset")
    big_switch_unlock_offset = profile.hook_int("big_switch_unlock_call_offset")
    big_switch_init_offset = profile.hook_int("big_switch_init_state_lookup_call_offset")
    door_to_hub_init_offset = profile.hook_int("door_to_hub_init_state_lookup_call_offset")
    world_props_fn = profile.fn("world_props_entry")
    small_switch_offset = profile.hook_int("small_switch_effect_call_offset")
    auto_guard_offset = profile.hook_int("automatic_transition_guard_offset")
    auto_guard_expected = profile.hook_bytes("automatic_transition_guard_expected_hex")
    start_game_fn = profile.fn("start_single_player_game")
    start_game_offsets = _starting_color_call_offsets(profile)

    original_boss_hook = validate_thumb_bl_callsite(rom, boss_offset, "boss shard")
    original_minor_chest_hook = validate_thumb_bl_callsite(rom, minor_chest_offset, "minor chest")
    original_minor_chest_reward_popup_hook = validate_expected_instruction_sequence(
        rom,
        minor_popup_offset,
        minor_popup_expected,
        "minor chest reward popup",
        region=profile.region,
    )
    original_big_chest_hook = validate_thumb_bl_callsite(rom, big_chest_offset, "big chest")
    original_vitality_hook = validate_thumb_bl_callsite(rom, vitality_offset, "vitality chest")
    original_spray_paint_hook = validate_thumb_bl_callsite(rom, spray_paint_offset, "spray paint chest")
    original_sound_player_hook = validate_thumb_bl_callsite(
        rom,
        sound_player_offset,
        "sound player/music-sheet chest",
    )
    original_hub_switch_hook = validate_thumb_bl_callsite(
        rom, big_switch_unlock_offset, "hub switch unlock"
    )
    original_hub_switch_init_state_hook = validate_thumb_bl_callsite_target(
        rom,
        big_switch_init_offset,
        "hub switch initialization state lookup",
        world_props_fn,
        rom_base=rom_base,
    )
    original_door_to_hub_init_state_lookup = validate_thumb_bl_callsite_target(
        rom,
        door_to_hub_init_offset,
        "door-to-hub initialization state lookup",
        world_props_fn,
        rom_base=rom_base,
    )
    original_small_switch_effect_hook = validate_thumb_bl_callsite(
        rom, small_switch_offset, "lever small-switch effect dispatch"
    )
    original_automatic_transition_guard = validate_exact_rom_bytes(
        rom,
        auto_guard_offset,
        auto_guard_expected,
        "Area Key automatic-transition guard",
    )
    original_starting_color_hooks = [
        validate_thumb_bl_callsite_target(
            rom,
            offset,
            "single-player game start",
            start_game_fn,
            rom_base=rom_base,
        )
        for offset in start_game_offsets
    ]

    print("Validated hook callsite instruction sequences:")
    print(f"  boss shard @ {boss_offset:#x}: {original_boss_hook.hex(' ')}")
    print(f"  minor chest @ {minor_chest_offset:#x}: {original_minor_chest_hook.hex(' ')}")
    print(
        f"  minor chest reward popup @ {minor_popup_offset:#x}: "
        f"{original_minor_chest_reward_popup_hook.hex(' ')}"
    )
    print(f"  big chest @ {big_chest_offset:#x}: {original_big_chest_hook.hex(' ')}")
    print(f"  vitality chest @ {vitality_offset:#x}: {original_vitality_hook.hex(' ')}")
    print(f"  spray paint chest @ {spray_paint_offset:#x}: {original_spray_paint_hook.hex(' ')}")
    print(
        f"  sound player/music-sheet chest @ {sound_player_offset:#x}: "
        f"{original_sound_player_hook.hex(' ')}"
    )
    print(f"  hub switch unlock @ {big_switch_unlock_offset:#x}: {original_hub_switch_hook.hex(' ')}")
    print(
        "  hub switch initialization state lookup @ "
        f"{big_switch_init_offset:#x}: "
        f"{original_hub_switch_init_state_hook.hex(' ')}"
    )
    print(
        "  door-to-hub initialization state lookup (left native) @ "
        f"{door_to_hub_init_offset:#x}: "
        f"{original_door_to_hub_init_state_lookup.hex(' ')}"
    )
    print(
        f"  lever small-switch effect @ {small_switch_offset:#x}: "
        f"{original_small_switch_effect_hook.hex(' ')}"
    )
    print(
        f"  Area Key automatic-transition guard @ {auto_guard_offset:#x}: "
        f"{original_automatic_transition_guard.hex(' ')}"
    )
    for offset, opcode in zip(start_game_offsets, original_starting_color_hooks):
        print(f"  single-player game start @ {offset:#x}: {opcode.hex(' ')}")

    return {
        "original_boss_hook": original_boss_hook,
        "original_minor_chest_hook": original_minor_chest_hook,
        "original_minor_chest_reward_popup_hook": original_minor_chest_reward_popup_hook,
        "original_big_chest_hook": original_big_chest_hook,
        "original_vitality_hook": original_vitality_hook,
        "original_spray_paint_hook": original_spray_paint_hook,
        "original_sound_player_hook": original_sound_player_hook,
        "original_hub_switch_hook": original_hub_switch_hook,
        "original_hub_switch_init_state_hook": original_hub_switch_init_state_hook,
        "original_door_to_hub_init_state_lookup": original_door_to_hub_init_state_lookup,
        "original_small_switch_effect_hook": original_small_switch_effect_hook,
        "original_automatic_transition_guard": original_automatic_transition_guard,
        "original_starting_color_hook_intro": original_starting_color_hooks[0],
        "original_starting_color_hook_load": original_starting_color_hooks[1],
    }


def discover_required_callsites(
    rom: bytes | bytearray,
    rom_base: int,
    target_addr: int,
    expected_count: int,
    label: str,
    *,
    profile: Any = DEFAULT_PROFILE,
) -> list[int]:
    """Discover one retail call family and fail closed on missing/extra hooks."""
    callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        {target_addr, target_addr | 1},
        rom_base=rom_base,
        scan_start=0xC0,
        scan_end=min(profile.linker.payload_offset, len(rom) - 3),
    )
    if len(callsites) != expected_count:
        raise SystemExit(
            f"Error: expected exactly {expected_count} {label} callsites to "
            f"0x{target_addr:08X}, found {len(callsites)} at "
            f"{', '.join(hex(offset) for offset in callsites) or '<none>'}. "
            "Refusing to build an Area Key patch with incomplete runtime coverage."
        )
    return callsites


def discover_area_key_callsites(
    rom: bytes | bytearray,
    rom_base: int,
    profile: Any = DEFAULT_PROFILE,
) -> tuple[list[int], list[int], list[int], list[int]]:
    """Discover all special-door, button, explicit-door, and warp-star transition callsites."""
    special_door_state_callsites = discover_required_callsites(
        rom,
        rom_base,
        profile.fn("special_door_visited"),
        int(profile.rom_hooks["expected_special_door_state_callsites"]),
        "special-door visual-state",
        profile=profile,
    )
    button_transition_callsites = discover_required_callsites(
        rom,
        rom_base,
        profile.fn("button_special_transition"),
        int(profile.rom_hooks["expected_button_special_transition_callsites"]),
        "button special-transition",
        profile=profile,
    )
    explicit_transition_callsites = discover_required_callsites(
        rom,
        rom_base,
        profile.fn("explicit_room_transition"),
        int(profile.rom_hooks["expected_explicit_room_transition_callsites"]),
        "explicit room-transition",
        profile=profile,
    )
    warp_star_transition_callsites = discover_required_callsites(
        rom,
        rom_base,
        profile.fn("warp_star_transition"),
        int(profile.rom_hooks["expected_warp_star_transition_callsites"]),
        "warp-star transition",
        profile=profile,
    )
    return (
        special_door_state_callsites,
        button_transition_callsites,
        explicit_transition_callsites,
        warp_star_transition_callsites,
    )


def discover_mirror_shard_callback_pointers(
    rom: bytes | bytearray,
    profile: Any = DEFAULT_PROFILE,
) -> list[int]:
    """Find all retail callback literals that route into the Mirror Shard gate."""
    original = profile.thumb_fn("mirror_shard_update").to_bytes(4, "little")
    expected = int(profile.rom_hooks["expected_mirror_shard_callback_pointers"])
    pointers = [
        offset for offset in range(0, len(rom) - 3, 4)
        if bytes(rom[offset:offset + 4]) == original
    ]
    if len(pointers) != expected:
        raise SystemExit(
            "Error: expected exactly "
            f"{expected} Mirror Shard callback pointers, "
            f"found {len(pointers)} at {', '.join(hex(offset) for offset in pointers) or '<none>'}. "
            "Refusing to patch an unknown ROM revision."
        )
    return pointers


def discover_cannon_board_callsites(
    rom: bytes | bytearray,
    rom_base: int,
    profile: Any = DEFAULT_PROFILE,
) -> list[int]:
    """Discover the pre-boarding eligibility calls inside the cannon task."""
    helper = profile.fn("cannon_board_helper")
    routine_start = profile.hook_int("cannon_board_routine_start")
    routine_end = profile.hook_int("cannon_board_routine_end")
    expected = int(profile.rom_hooks["expected_cannon_board_callsites"])
    candidates = discover_thumb_bl_callsites_to_targets(
        rom,
        {helper, helper | 1},
        rom_base=rom_base,
        scan_start=0xC0,
        scan_end=min(profile.linker.payload_offset, len(rom) - 3),
    )
    callsites = [
        offset for offset in candidates
        if routine_start <= rom_base + offset < routine_end
    ]
    if len(callsites) != expected:
        raise SystemExit(
            "Error: expected exactly "
            f"{expected} cannon pre-boarding callsites in "
            f"0x{routine_start:08X}..0x{routine_end:08X}, "
            f"found {len(callsites)} at {', '.join(hex(offset) for offset in callsites) or '<none>'}."
        )
    return callsites


def discover_cannon_launch_callsites(
    rom: bytes | bytearray,
    rom_base: int,
    profile: Any = DEFAULT_PROFILE,
) -> list[int]:
    """Discover all native calls to the cannon room-launch helper."""
    return discover_required_callsites(
        rom,
        rom_base,
        profile.fn("cannon_launch"),
        int(profile.rom_hooks["expected_cannon_launch_callsites"]),
        "cannon launch",
        profile=profile,
    )


def discover_runtime_callsites(
    rom: bytes | bytearray,
    rom_base: int,
    hook_targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> tuple[dict[int, bytes], list[int], list[int]]:
    """Scan *rom* for boss-already-owned and copy-ability transition BL callsites."""
    _GBA_ROM_CODE_START = 0xC0
    payload_offset = profile.linker.payload_offset
    scan_end = min(payload_offset, len(rom) - 3)

    boss_reward_fn = profile.fn("boss_already_owned_reward")
    expected_boss_calls = int(profile.rom_hooks["expected_boss_already_owned_reward_callsites"])
    boss_already_owned_target_candidates = {boss_reward_fn, boss_reward_fn | 1}
    boss_already_owned_callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        boss_already_owned_target_candidates,
        rom_base=rom_base,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=scan_end,
    )
    if len(boss_already_owned_callsites) != expected_boss_calls:
        if scan_end == payload_offset:
            raise SystemExit(
                "Error: expected exactly "
                f"{expected_boss_calls} callsites to "
                f"0x{boss_reward_fn:08X}, "
                f"found {len(boss_already_owned_callsites)} at "
                f"{', '.join(hex(x) for x in boss_already_owned_callsites)}."
            )

        print(
            "Warning: expected exactly "
            f"{expected_boss_calls} callsites to "
            f"0x{boss_reward_fn:08X}, "
            f"found {len(boss_already_owned_callsites)} at "
            f"{', '.join(hex(x) for x in boss_already_owned_callsites) or '<none>'}. "
            "Continuing because ROM size is non-standard; already-owned reward hook patching may be incomplete."
        )

    boss_already_owned_hook_bl_by_offset = {
        offset: thumb_bl_bytes(
            rom_base + offset,
            hook_targets["boss_already_owned_hook_target"],
        )
        for offset in boss_already_owned_callsites
    }

    validate_minny_swallow_callsite(rom, profile)
    validate_mini_star_callsite(rom, profile)

    ability_req_fn = profile.fn("request_ability_transition")
    ability_transition_callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        {ability_req_fn, ability_req_fn | 1},
        rom_base=rom_base,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=scan_end,
    )
    if not ability_transition_callsites:
        raise SystemExit(
            f"Error: no callsites found for ability transition function "
            f"0x{ability_req_fn:08X}. "
            "Refusing to continue without a validated runtime reroll hook site."
        )

    ability_start_fn = profile.fn("start_ability_transition")
    ability_transition_start_callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        {ability_start_fn, ability_start_fn | 1},
        rom_base=rom_base,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=scan_end,
    )
    if not ability_transition_start_callsites:
        raise SystemExit(
            f"Error: no callsites found for ability transition starter "
            f"0x{ability_start_fn:08X}. "
            "Without this hook, ability statues can bypass ability locking."
        )

    return (
        boss_already_owned_hook_bl_by_offset,
        ability_transition_callsites,
        ability_transition_start_callsites,
    )


def build_runtime_regression_writes(
    rom: bytes | bytearray,
    hook_targets: dict[str, int],
    rom_base: int | None = None,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate lever/late-ability hooks before any output ROM is modified."""
    base = profile.linker.rom_base if rom_base is None else rom_base
    initializer = profile.hook_int("big_chest_initializer_pointer_offset")
    validate_expected_instruction_sequence(
        rom,
        initializer,
        profile.thumb_fn("chest_init_callback").to_bytes(4, "little"),
        "big-chest initializer pointer",
        region=profile.region,
    )
    popup_range = _range_pair(profile, "chest_popup_function_range")
    counter_calls = discover_thumb_bl_callsites_to_targets(
        rom,
        {profile.fn("increment_room_counter")},
        rom_base=base,
        scan_start=popup_range[0],
        scan_end=popup_range[1],
    )
    if not 1 <= len(counter_calls) <= 3:
        raise SystemExit(
            "Error: expected 1..3 native chest-popup room-counter calls, "
            f"found {len(counter_calls)}. Refusing an unverified lever hook."
        )
    # Two stateFn assignments install the same final callback. Only aligned
    # literal words within those functions qualify.
    commit_pointer = profile.thumb_fn("commit_ability_transition").to_bytes(4, "little")
    start, end = _range_pair(profile, "ability_commit_installer_range")
    commit_refs = [
        offset for offset in range(start, min(end, len(rom) - 3), 4)
        if rom[offset:offset + 4] == commit_pointer
    ]
    if len(commit_refs) != 2:
        raise SystemExit(
            "Error: expected two final ability-state callback pointers, "
            f"found {len(commit_refs)}. Refusing an incomplete ability gate."
        )
    writes = {
        initializer: (hook_targets["chest_initializer_hook_target"] | 1).to_bytes(4, "little"),
        **{offset: thumb_bl_bytes(base + offset, hook_targets["chest_popup_room_counter_hook_target"])
           for offset in counter_calls},
        **{offset: (hook_targets["ability_commit_hook_target"] | 1).to_bytes(4, "little")
           for offset in commit_refs},
    }
    print("Validated lever initializer, chest-popup wall calls, and final ability callbacks:",
          ", ".join(hex(offset) for offset in sorted(writes)))
    return writes


HEALTH_HUD_CALLSITES = _health_hud_callsites(DEFAULT_PROFILE)


def build_health_hud_writes(
    rom: bytes | bytearray,
    target: int,
    rom_base: int | None = None,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """All three regional native HUD callers; reject mismatched or already patched input."""
    base = profile.linker.rom_base if rom_base is None else rom_base
    draw_hud_fn = profile.fn("draw_health_hud")
    writes = {}
    for offset in _health_hud_callsites(profile):
        validate_expected_instruction_sequence(
            rom,
            offset,
            thumb_bl_bytes(base + offset, draw_hud_fn),
            "native health HUD call",
            region=profile.region,
        )
        writes[offset] = thumb_bl_bytes(base + offset, target)
    return writes


TREASURE_PAINT_CALL_OFFSET = DEFAULT_PROFILE.hook_int("treasure_paint_call_offset")


def build_treasure_paint_writes(
    rom: bytes | bytearray,
    target: int,
    rom_base: int | None = None,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Only the regional treasure menu's owned-item A-button handler."""
    base = profile.linker.rom_base if rom_base is None else rom_base
    offset = profile.hook_int("treasure_paint_call_offset")
    validate_expected_instruction_sequence(
        rom,
        offset,
        thumb_bl_bytes(base + offset, profile.fn("treasure_menu_select")),
        "native treasure paint selection",
        region=profile.region,
    )
    return {offset: thumb_bl_bytes(base + offset, target)}


def build_initial_health_writes(
    rom: bytes | bytearray,
    target: int,
    rom_base: int | None = None,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Replace only the regional initializer getter and its six-HP addition."""
    base = profile.linker.rom_base if rom_base is None else rom_base
    offset = profile.hook_int("initial_health_call_offset")
    add_offset = profile.hook_int("initial_health_add_offset")
    validate_expected_instruction_sequence(
        rom,
        offset,
        thumb_bl_bytes(base + offset, profile.fn("get_vitality_count")) + b"\x06\x30",
        "native initial health getter and base",
        region=profile.region,
    )
    return {offset: thumb_bl_bytes(base + offset, target), add_offset: b"\xc0\x46"}


def patch_rom_with_payload(
    rom: bytearray,
    payload: bytes,
    hook_bl_bytes: dict[str, bytes],
    boss_already_owned_hook_bl_by_offset: dict[int, bytes],
    ability_transition_callsites: list[int],
    ability_transition_start_callsites: list[int],
    special_door_state_callsites: list[int],
    button_transition_callsites: list[int],
    explicit_transition_callsites: list[int],
    warp_star_transition_callsites: list[int],
    cannon_board_callsites: list[int],
    cannon_launch_callsites: list[int],
    mirror_shard_callback_pointers: list[int],
    hook_targets: dict[str, int],
    rom_base: int,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Embed ``payload.bin`` into *rom* and rewrite all validated hooks and runtime callsites."""
    payload_offset = profile.linker.payload_offset
    payload_legacy_offset = profile.linker.payload_legacy_offset
    validate_expected_instruction_sequence(
        rom,
        payload_offset,
        bytes(payload_legacy_offset - payload_offset),
        "extended payload retail zero padding",
        region=profile.region,
    )
    regression_writes = build_hub_teleport_writes(rom, hook_targets["hub_trap_hook_target"], profile)
    regression_writes.update(build_battery_writes(rom, hook_targets, profile))
    regression_writes.update(build_copy_room_context_writes(rom, hook_targets, profile))
    regression_writes.update(build_goal_game_writes(rom, hook_targets, profile))
    regression_writes.update(build_copy_room_native_grant_writes(rom, profile))
    regression_writes.update(build_phone_gate_writes(
        rom, hook_targets["phone_call_extension_target"], profile))
    regression_writes.update(build_runtime_regression_writes(rom, hook_targets, rom_base, profile))
    regression_writes.update(build_health_hud_writes(
        rom, hook_targets["health_hud_hook_target"], rom_base, profile))
    regression_writes.update(build_initial_health_writes(
        rom, hook_targets["initial_health_hook_target"], rom_base, profile))
    regression_writes.update(build_treasure_paint_writes(
        rom, hook_targets["treasure_paint_hook_target"], rom_base, profile))
    menu_offset = profile.hook_int("collection_menu_vitality_call_offset")
    validate_expected_instruction_sequence(
        rom,
        menu_offset,
        thumb_bl_bytes(rom_base + menu_offset, profile.fn("get_vitality_count")),
        "native collection-menu vitality getter",
        region=profile.region,
    )
    regression_writes[menu_offset] = thumb_bl_bytes(
        rom_base + menu_offset, hook_targets["vitality_menu_hook_target"])
    rom[payload_offset:payload_offset + len(payload)] = payload
    unknown83_offset = profile.hook_int("unknown83_callback_pointer_offset")
    rom[unknown83_offset:unknown83_offset + 4] = (
        (hook_targets["unknown83_transition_hook_target"] | 1).to_bytes(4, "little")
    )
    mirror_shard_orig = profile.thumb_fn("mirror_shard_update").to_bytes(4, "little")
    for offset in mirror_shard_callback_pointers:
        validate_exact_rom_bytes(
            rom, offset, mirror_shard_orig, "Mirror Shard callback pointer"
        )
        rom[offset:offset + 4] = (hook_targets["mirror_shard_transition_hook_target"] | 1).to_bytes(4, "little")
    for offset, replacement in regression_writes.items():
        rom[offset:offset + len(replacement)] = replacement

    main_hook_offset = profile.hook_int("main_hook_offset")
    boss_offset = profile.hook_int("boss_collect_shard_call_offset")
    minor_chest_offset = profile.hook_int("minor_chest_collect_call_offset")
    minor_popup_offset = profile.hook_int("minor_chest_reward_popup_hook_offset")
    big_chest_offset = profile.hook_int("big_chest_collect_call_offset")
    vitality_offset = profile.hook_int("vitality_chest_collect_call_offset")
    spray_paint_offset = profile.hook_int("spray_paint_chest_collect_call_offset")
    sound_player_offset = profile.hook_int("sound_player_chest_collect_call_offset")
    big_switch_unlock_offset = profile.hook_int("big_switch_unlock_call_offset")
    big_switch_init_offset = profile.hook_int("big_switch_init_state_lookup_call_offset")
    small_switch_offset = profile.hook_int("small_switch_effect_call_offset")
    auto_guard_offset = profile.hook_int("automatic_transition_guard_offset")
    auto_guard_len = len(profile.hook_bytes("automatic_transition_guard_expected_hex"))

    rom[main_hook_offset:main_hook_offset + 4] = hook_bl_bytes["main_hook_bl_bytes"]
    rom[boss_offset:boss_offset + 4] = hook_bl_bytes["boss_hook_bl_bytes"]
    rom[minor_chest_offset:minor_chest_offset + 4] = hook_bl_bytes["minor_chest_hook_bl_bytes"]
    rom[minor_popup_offset:minor_popup_offset + 4] = hook_bl_bytes["minor_chest_reward_popup_hook_bl_bytes"]
    rom[big_chest_offset:big_chest_offset + 4] = hook_bl_bytes["big_chest_hook_bl_bytes"]
    rom[vitality_offset:vitality_offset + 4] = hook_bl_bytes["vitality_chest_hook_bl_bytes"]
    rom[spray_paint_offset:spray_paint_offset + 4] = hook_bl_bytes["spray_paint_chest_hook_bl_bytes"]
    rom[sound_player_offset:sound_player_offset + 4] = hook_bl_bytes["sound_player_chest_hook_bl_bytes"]
    rom[big_switch_unlock_offset:big_switch_unlock_offset + 4] = hook_bl_bytes["hub_switch_hook_bl_bytes"]
    rom[big_switch_init_offset:big_switch_init_offset + 4] = hook_bl_bytes["hub_switch_init_state_hook_bl_bytes"]
    rom[small_switch_offset:small_switch_offset + 4] = hook_bl_bytes["small_switch_effect_hook_bl_bytes"]
    rom[auto_guard_offset:auto_guard_offset + auto_guard_len] = hook_bl_bytes["automatic_transition_guard_bytes"]

    for offset, hook_bl in boss_already_owned_hook_bl_by_offset.items():
        rom[offset:offset + 4] = hook_bl
    for offset in ability_transition_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["ability_transition_hook_target"]
        )
    for offset in ability_transition_start_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["ability_transition_start_hook_target"]
        )
    for offset in special_door_state_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["special_door_state_hook_target"]
        )
    for offset in button_transition_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["button_special_transition_hook_target"]
        )
    for offset in explicit_transition_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["explicit_room_transition_hook_target"]
        )
    for offset in warp_star_transition_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["warp_star_transition_hook_target"]
        )
    for offset in cannon_board_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["cannon_board_transition_hook_target"]
        )
    for offset in cannon_launch_callsites:
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["cannon_launch_hook_target"]
        )
    for offset in _starting_color_call_offsets(profile):
        rom[offset:offset + 4] = thumb_bl_bytes(
            rom_base + offset, hook_targets["starting_color_start_game_hook_target"]
        )


def print_patch_summary(
    hook_targets: dict[str, int],
    hook_bl_bytes: dict[str, bytes],
    boss_already_owned_callsites: list[int],
    ability_transition_callsites: list[int],
    ability_transition_start_callsites: list[int],
    special_door_state_callsites: list[int],
    button_transition_callsites: list[int],
    explicit_transition_callsites: list[int],
    warp_star_transition_callsites: list[int],
    cannon_board_callsites: list[int],
    cannon_launch_callsites: list[int],
    mirror_shard_callback_pointers: list[int],
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Log resolved payload offsets, callsite counts, and hook target addresses."""
    print("Intermediary patched ROM written:", INTERMEDIARY_ROM)
    print("ROM profile region:", profile.region)
    print("Payload inserted at file offset:", hex(profile.linker.payload_offset))
    print(
        "Main hook patched at file offset:",
        hex(profile.hook_int("main_hook_offset")),
        "with bytes:",
        hook_bl_bytes["main_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["main_hook_target"]),
    )
    print(
        "Boss shard call patched at file offset:",
        hex(profile.hook_int("boss_collect_shard_call_offset")),
        "with bytes:",
        hook_bl_bytes["boss_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["boss_hook_target"]),
    )
    print(
        "Boss already-owned reward callsites patched:",
        ", ".join(hex(x) for x in boss_already_owned_callsites),
        "target=",
        hex(hook_targets["boss_already_owned_hook_target"]),
    )
    print(
        "Minor chest call patched at file offset:",
        hex(profile.hook_int("minor_chest_collect_call_offset")),
        "with bytes:",
        hook_bl_bytes["minor_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["minor_chest_hook_target"]),
    )
    print(
        "Minor chest reward popup patched at file offset:",
        hex(profile.hook_int("minor_chest_reward_popup_hook_offset")),
        "with bytes:",
        hook_bl_bytes["minor_chest_reward_popup_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["minor_chest_reward_popup_hook_target"]),
    )
    print(
        "Big chest call patched at file offset:",
        hex(profile.hook_int("big_chest_collect_call_offset")),
        "with bytes:",
        hook_bl_bytes["big_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["big_chest_hook_target"]),
    )
    print(
        "Vitality chest call patched at file offset:",
        hex(profile.hook_int("vitality_chest_collect_call_offset")),
        "with bytes:",
        hook_bl_bytes["vitality_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["vitality_chest_hook_target"]),
    )
    print(
        "Spray Paint chest call patched at file offset:",
        hex(profile.hook_int("spray_paint_chest_collect_call_offset")),
        "with bytes:",
        hook_bl_bytes["spray_paint_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["spray_paint_chest_hook_target"]),
    )
    print(
        "Sound Player/Music Sheet chest call patched at file offset:",
        hex(profile.hook_int("sound_player_chest_collect_call_offset")),
        "with bytes:",
        hook_bl_bytes["sound_player_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["sound_player_chest_hook_target"]),
    )
    print(
        "Hub switch unlock call patched at file offset:",
        hex(profile.hook_int("big_switch_unlock_call_offset")),
        "with bytes:",
        hook_bl_bytes["hub_switch_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["hub_switch_hook_target"]),
    )
    print(
        "Hub switch initialization state lookup patched at file offset:",
        hex(profile.hook_int("big_switch_init_state_lookup_call_offset")),
        "with bytes:",
        hook_bl_bytes["hub_switch_init_state_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["hub_switch_init_state_hook_target"]),
    )
    print(
        "Lever small-switch effect call patched at file offset:",
        hex(profile.hook_int("small_switch_effect_call_offset")),
        "with bytes:",
        hook_bl_bytes["small_switch_effect_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["small_switch_effect_hook_target"]),
    )
    print(
        "Area Key automatic-transition guard patched at file offset:",
        hex(profile.hook_int("automatic_transition_guard_offset")),
        "target=",
        hex(hook_targets["automatic_transition_guard_target"]),
    )
    print(
        "Area Key mirror visual-state callsites patched:",
        len(special_door_state_callsites),
        "target=",
        hex(hook_targets["special_door_state_hook_target"]),
    )
    print(
        "Area Key button-transition callsites patched:",
        len(button_transition_callsites),
        "target=",
        hex(hook_targets["button_special_transition_hook_target"]),
    )
    print(
        "Area Key explicit-room-transition callsites patched:",
        len(explicit_transition_callsites),
        "target=",
        hex(hook_targets["explicit_room_transition_hook_target"]),
    )
    print(
        "Area Key warp-star transition callsites patched:",
        len(warp_star_transition_callsites),
        "target=",
        hex(hook_targets["warp_star_transition_hook_target"]),
    )
    print(
        "Area Key cannon pre-boarding callsites patched:",
        len(cannon_board_callsites),
        "target=",
        hex(hook_targets["cannon_board_transition_hook_target"]),
    )
    print(
        "Room Rando cannon launch callsites patched:",
        len(cannon_launch_callsites),
        "target=",
        hex(hook_targets["cannon_launch_hook_target"]),
    )
    print(
        "Area Key Unknown 83 transport callback patched at:",
        hex(profile.hook_int("unknown83_callback_pointer_offset")),
        "target=",
        hex(hook_targets["unknown83_transition_hook_target"]),
    )
    print(
        "Area Key Mirror Shard callback pointers patched:",
        ", ".join(hex(offset) for offset in mirror_shard_callback_pointers),
        "target=",
        hex(hook_targets["mirror_shard_transition_hook_target"]),
    )
    print(
        "Ability request callsites patched:",
        len(ability_transition_callsites),
        "target=",
        hex(hook_targets["ability_transition_hook_target"]),
    )
    print(
        "Ability transition-start callsites patched:",
        len(ability_transition_start_callsites),
        "target=",
        hex(hook_targets["ability_transition_start_hook_target"]),
    )
    print(
        "Single-player game-start callsites patched:",
        ", ".join(hex(offset) for offset in _starting_color_call_offsets(profile)),
        "target=",
        hex(hook_targets["starting_color_start_game_hook_target"]),
    )


# Animation 0x294/6: static frame 32 has four wood pieces, then two mirror
# pieces. Copy metadata only; graphics/palette remain in the user's ROM.
HUB_BOARD_TABLE_SIZE = 776
HUB_BOARD_MARKER = b"APBRD01\0"
_USA_HUB_BOARD = _hub_board_cfg(DEFAULT_PROFILE)
HUB_BOARD_ANIM_POINTER = _parse_hex_int(_USA_HUB_BOARD["anim_pointer_offset"], field="hub_board.anim_pointer_offset")
HUB_BOARD_ATTR_POINTER = _parse_hex_int(_USA_HUB_BOARD["attr_pointer_offset"], field="hub_board.attr_pointer_offset")
HUB_BOARD_NATIVE_VARIANTS = _parse_hex_int(
    _USA_HUB_BOARD["native_variants_offset"], field="hub_board.native_variants_offset"
)
HUB_BOARD_NATIVE_ATTRS = _parse_hex_int(_USA_HUB_BOARD["native_attrs_offset"], field="hub_board.native_attrs_offset")
HUB_BOARD_NATIVE_SCRIPT = _parse_hex_int(_USA_HUB_BOARD["native_script_offset"], field="hub_board.native_script_offset")
HUB_BOARD_FRAME = int(_USA_HUB_BOARD["frame"])
HUB_BOARD_SCRIPT = _hub_board_script(DEFAULT_PROFILE)
HUB_BOARD_FRAME_ATTRS = _hub_board_frame_attrs(DEFAULT_PROFILE)
HUB_BOARD_OAM_OFFSET = (
    _parse_hex_int(_USA_HUB_BOARD["oam_base_offset"], field="hub_board.oam_base_offset")
    + int(_USA_HUB_BOARD["oam_first_entry"]) * 6
)
HUB_BOARD_OAM = struct.pack(
    "<18H",
    0x00F9, 0x0004, 0x003F, 0x80E9, 0x0004, 0x003D,
    0x40F9, 0x01F4, 0x003B, 0x00E9, 0x41F4, 0x0037,
    0x00E8, 0x41F8, 0x00F0, 0x40F8, 0x01F8, 0x00F4,
)


def build_hub_board_sprite_writes(
    rom: bytes | bytearray,
    address: int,
    reserved: bytes,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Add variant 11/frame 56 without changing any native frame or tile."""
    rom_base = profile.linker.rom_base
    ext_start = profile.linker.extension_addr
    ext_copy_room = profile.linker.extension_slots["copy_room_info"]
    if (address & 3 or not ext_start + 8 <= address
            or address + HUB_BOARD_TABLE_SIZE > ext_copy_room):
        raise SystemExit("Hub board metadata is outside the reserved extension")
    if reserved != HUB_BOARD_MARKER + bytes(HUB_BOARD_TABLE_SIZE - 8):
        raise SystemExit("Hub board metadata reservation mismatch")

    cfg = _hub_board_cfg(profile)
    anim_ptr = _parse_hex_int(cfg["anim_pointer_offset"], field="hub_board.anim_pointer_offset")
    attr_ptr = _parse_hex_int(cfg["attr_pointer_offset"], field="hub_board.attr_pointer_offset")
    native_variants = _parse_hex_int(cfg["native_variants_offset"], field="hub_board.native_variants_offset")
    native_attrs = _parse_hex_int(cfg["native_attrs_offset"], field="hub_board.native_attrs_offset")
    native_script = _parse_hex_int(cfg["native_script_offset"], field="hub_board.native_script_offset")
    oam_offset = (
        _parse_hex_int(cfg["oam_base_offset"], field="hub_board.oam_base_offset")
        + int(cfg["oam_first_entry"]) * 6
    )
    frame = int(cfg["frame"])
    expected_script = _hub_board_script(profile)
    expected_attrs = _hub_board_frame_attrs(profile)

    contracts = {
        anim_ptr: struct.pack("<I", rom_base + native_variants),
        attr_ptr: struct.pack("<I", rom_base + native_attrs),
        native_variants + 6 * 4: struct.pack("<I", rom_base + native_script),
        native_script: expected_script,
        native_attrs + frame * 12: expected_attrs,
        oam_offset: HUB_BOARD_OAM,
    }
    for offset, expected in contracts.items():
        if rom[offset:offset + len(expected)] != expected:
            raise SystemExit(f"Unexpected native hub board sprite contract at {offset:#x}")
    script = bytearray(expected_script)
    struct.pack_into("<I", script, 28, 56)
    variants = bytes(rom[native_variants:native_variants + 44])
    attrs = bytes(rom[native_attrs:native_attrs + 672])
    wood = bytearray(expected_attrs)
    struct.pack_into("<H", wood, 2, 4)
    metadata = (HUB_BOARD_MARKER + script + variants + struct.pack("<I", address + 8)
                + attrs + wood)
    assert len(metadata) == HUB_BOARD_TABLE_SIZE
    return {address - rom_base: metadata,
            anim_ptr: struct.pack("<I", address + 44),
            attr_ptr: struct.pack("<I", address + 92)}


WORLD_STATUE_HOOK_GROUPS = _world_statue_hook_groups(DEFAULT_PROFILE)


def build_world_statue_hooks(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Patch world-statue construction, residency, and draw calls to payload hooks."""
    # Cover construction, residency reload, and both ordinary and paused rendering.
    rom_base = profile.linker.rom_base
    writes: dict[int, bytes] = {}
    for name, original, offsets in _world_statue_hook_groups(profile):
        for callsite in offsets:
            address = rom_base + callsite
            if rom[callsite:callsite + 4] != thumb_bl_bytes(address, original):
                raise SystemExit("Unexpected native world statue call; refusing to patch")
            writes[callsite] = thumb_bl_bytes(address, targets[name])
    return writes


def build_chest_reward_art_hook(
    rom: bytes | bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Reject other popup/graphics ABIs before changing the rendering call."""
    rom_base = profile.linker.rom_base
    callsite = profile.hook_int("chest_reward_art_callsite")
    native_fn = profile.fn("chest_item_popup_create")
    script_offset = _chest_reward_art_native_script_offset(profile)
    script_data = _chest_reward_art_native_script_data(profile)
    consumable_scripts = _chest_reward_art_consumable_scripts(profile)
    palette_offset = _chest_reward_art_native_palette_offset(profile)
    for offset, expected, label in (
        (callsite, thumb_bl_bytes(rom_base + callsite, native_fn), "constructor"),
        (script_offset, script_data, "tile script"),
        *((offset, script, "consumable tile script") for offset, script in consumable_scripts),
        (palette_offset, struct.pack("<16H", *CHEST_REWARD_ART_NATIVE_PALETTE_DATA), "palette"),
    ):
        if rom[offset:offset + len(expected)] != expected:
            raise SystemExit(f"Unexpected native chest reward art {label}; refusing to patch")
    return {callsite: thumb_bl_bytes(rom_base + callsite, target)}


def build_big_switch_reward_art_hook(
    rom: bytes | bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Redirect Big Switch dispatch so custom hub-switch reward art pops up."""
    rom_base = profile.linker.rom_base
    callsite = profile.hook_int("big_switch_reward_art_callsite")
    expected = thumb_bl_bytes(rom_base + callsite, profile.fn("small_switch_dispatch"))
    if rom[callsite:callsite + len(expected)] != expected:
        raise SystemExit("Unexpected native Big Switch reward art dispatch; refusing to patch")
    return {callsite: thumb_bl_bytes(rom_base + callsite, target)}


def build_room_visit_reward_art_hook(
    rom: bytes | bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Redirect room-visit recording to display reward art on first-entry checks."""
    rom_base = profile.linker.rom_base
    callsite = profile.hook_int("room_visit_reward_art_callsite")
    expected = thumb_bl_bytes(rom_base + callsite, profile.fn("record_room_visit"))
    if rom[callsite:callsite + len(expected)] != expected:
        raise SystemExit("Unexpected native room visit reward art dispatch; refusing to patch")
    return {callsite: thumb_bl_bytes(rom_base + callsite, target)}


def build_boss_shard_art_hooks(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate boss shard animation script and redirect boss shard spawn/draw calls."""
    rom_base = profile.linker.rom_base
    offset = _parse_hex_int(
        profile.rom_assets["boss_shard_script"]["offset"],
        field="rom_assets.boss_shard_script.offset",
    )
    expected_script = _boss_shard_native_script(profile)
    if rom[offset:offset + len(expected_script)] != expected_script:
        raise SystemExit("Unexpected native boss shard animation script; refusing to patch")
    writes: dict[int, bytes] = {}
    for name, original, offsets in _boss_shard_art_hook_groups(profile):
        for callsite in offsets:
            address = rom_base + callsite
            expected = thumb_bl_bytes(address, original)
            if rom[callsite:callsite + len(expected)] != expected:
                raise SystemExit("Unexpected native boss shard render call; refusing to patch")
            writes[callsite] = thumb_bl_bytes(address, targets[name])
    return writes


def build_collectible_art_extension(
    rom: bytes | bytearray,
    extension: bytes,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Build collectible, shard-animation, and Area Key art tables for the ROM extension."""
    spec = importlib.util.spec_from_file_location(
        "kirby_collectible_art", Path(__file__).with_name("collectible_art.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rom_base = profile.linker.rom_base
    collectible_off = profile.linker.extension_slots["collectible_art_table"] - rom_base
    shard_anim_off = profile.linker.extension_slots["shard_anim_table"] - rom_base
    area_key_off = profile.linker.extension_slots["area_key_art_table"] - rom_base
    return {
        collectible_off: module.build_collectible_art_table(rom, extension, profile=profile),
        shard_anim_off: module.build_shard_animation(rom, extension, profile=profile),
        area_key_off: module.build_area_key_art_table(extension, profile=profile),
    }


CUSTOM_STATUE_ART_OFFSET = (
    DEFAULT_PROFILE.linker.extension_slots["custom_statue_art_table"]
    - DEFAULT_PROFILE.linker.rom_base
)
CUSTOM_STATUE_ART_MARKER = b"APSTA01\0"


def build_custom_statue_art_extension(
    extension: bytes,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Pack curated custom ability-statue sprites into their reserved extension slot."""
    table = Path(__file__).with_name("custom_statue_art.bin").read_bytes()
    if len(table) != len(CUSTOM_STATUE_ART_MARKER) + 7 * 128 or not table.startswith(CUSTOM_STATUE_ART_MARKER):
        raise SystemExit("Invalid custom statue sprite table")
    rom_base = profile.linker.rom_base
    ext_addr = profile.linker.extension_addr
    custom_slot_addr = profile.linker.extension_slots["custom_statue_art_table"]
    collectible_slot_addr = profile.linker.extension_slots["collectible_art_table"]
    offset = custom_slot_addr - ext_addr
    limit = collectible_slot_addr - ext_addr
    end = offset + len(table)
    if end > limit or len(extension) < end or any(extension[offset:end]):
        raise SystemExit("Missing empty custom statue art reservation")
    return {custom_slot_addr - rom_base: table}


STARTING_MIRROR_OBJECT_MARKER = b"APMIR01\0"
STARTING_MIRROR_OBJECT_SIZE = 524
CENTRAL_OBJECT_LIST_INFO = DEFAULT_PROFILE.table_offset("central_object_list_info_offset")
CENTRAL_NATIVE_TEMPLATES = DEFAULT_PROFILE.table_offset("central_native_templates_offset")
CENTRAL_NATIVE_PRELOAD = DEFAULT_PROFILE.table_offset("central_native_preload_offset")
CENTRAL_TEMPLATE_SIZE = DEFAULT_PROFILE.table_addr("central_template_size")
CENTRAL_NATIVE_TEMPLATE_COUNT = int(DEFAULT_PROFILE.rom_tables["central_native_template_count"])


def build_starting_mirror_object_writes(
    rom: bytes | bytearray,
    address: int,
    reserved: bytes,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Attach an AreaDoor decoration to the verified native Central warp tile."""
    base = profile.linker.rom_base
    min_addr = profile.linker.extension_slots["receipt_visual_info"]
    max_addr = profile.linker.extension_slots["sleep_info"]
    if (address & 3 or not min_addr <= address
            or address + STARTING_MIRROR_OBJECT_SIZE > max_addr):
        raise SystemExit("Starting Mirror object metadata is outside its reserved extension")
    if reserved != STARTING_MIRROR_OBJECT_MARKER + bytes(STARTING_MIRROR_OBJECT_SIZE - 8):
        raise SystemExit("Starting Mirror object reservation mismatch")
    central_info = profile.table_offset("central_object_list_info_offset")
    central_templates = profile.table_offset("central_native_templates_offset")
    central_preload = profile.table_offset("central_native_preload_offset")
    template_size = profile.table_addr("central_template_size")
    template_count = int(profile.rom_tables["central_native_template_count"])
    if rom[central_info:central_info + 8] != struct.pack(
        "<II", base + central_templates, base + central_preload,
    ):
        raise SystemExit("Unexpected Central Circle object-list pointers")
    if rom[central_preload:central_preload + 5] != bytes((0x65, 0x8C, 0x8E, 0x98, 0xFF)):
        raise SystemExit("Unexpected Central Circle object sprite preload list")
    length = template_count * template_size
    templates = rom[central_templates:central_templates + length]
    if (not all(record[0] == 1 and record[1] == template_size
                and record[3] == i for i, record in enumerate(
                    templates[j:j + template_size] for j in range(0, length, template_size)))
            or rom[central_templates + length:central_templates + length + 2] != b"\0\0"):
        raise SystemExit("Unexpected Central Circle native object template list")
    # OBJ_AREA_DOOR at the center of tile X=19, with foot Y=15. Native
    # decoration reads (Y - 0xFFF) in tile units, selecting the 801->101
    # trigger at (19, 14), not any of the nine nearby Hub Mirror objects.
    door = bytearray(template_size)
    door[:6] = bytes((1, template_size, 0, template_count, 0, 1))
    struct.pack_into("<hh", door, 6, 312, 240)
    door[10:14] = bytes((0xFF, 0xFF, 0x99, 0xFF))
    object_list = templates + door + rom[central_templates + length:central_preload]
    preload = bytes((0x65, 0x8C, 0x8E, 0x98, 0x99, 0xFF, 0, 0))
    assert len(object_list + preload) == STARTING_MIRROR_OBJECT_SIZE
    return {
        int(address - base): bytes(object_list + preload),
        int(central_info): struct.pack("<II", address, address + len(object_list)),
    }


def apply_candy912_fuse_hook(
    rom: bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Hook Bomb Block attack chain callsite to link the Candy room 9-12 fuse."""
    offset = profile.hook_int("bomb_attack_chain_call_offset")
    callsite = profile.linker.rom_base + offset
    validate_expected_instruction_sequence(
        rom,
        offset,
        thumb_bl_bytes(callsite, profile.fn("bomb_block_chain")),
        "Bomb Block attack chain",
        region=profile.region,
    )
    rom[offset:offset + 4] = thumb_bl_bytes(callsite, target)


def _retain_ability_damage_sites(profile: Any) -> tuple[tuple[int, str, str, str], ...]:
    return tuple(
        (
            _parse_hex_int(site["offset"], field="rom_hooks.retain_ability.damage_sites.offset"),
            str(site["expected_hex"]),
            str(site["mov_kirby_hex"]),
            str(site["label"]),
        )
        for site in profile.rom_hooks["retain_ability"]["damage_sites"]
    )


def _retain_ability_prologue_hooks(profile: Any) -> tuple[tuple[int, str, str, str], ...]:
    return tuple(
        (
            _parse_hex_int(hook["offset"], field="rom_hooks.retain_ability.prologue_hooks.offset"),
            str(hook["expected_hex"]),
            str(hook["symbol"]),
            str(hook["label"]),
        )
        for hook in profile.rom_hooks["retain_ability"]["prologue_hooks"]
    )


def _retain_ability_hurt_anim_fixes(profile: Any) -> tuple[tuple[int, str], ...]:
    return tuple(
        (
            _parse_hex_int(fix["offset"], field="rom_hooks.retain_ability.hurt_anim_fixes.offset"),
            str(fix["label"]),
        )
        for fix in profile.rom_hooks["retain_ability"]["hurt_anim_fixes"]
    )


# Issue #1132 (Retain Ability on Hit): regional sites for the 7 inlined
# damage/knockback ability-drop guards, 3 UFO recovery prologue guards, and
# 3 missing hurt-body animation slots (Sword/Master, Hammer, Parasol).
RETAIN_ABILITY_DAMAGE_SITES = _retain_ability_damage_sites(DEFAULT_PROFILE)
RETAIN_ABILITY_PROLOGUE_HOOKS = _retain_ability_prologue_hooks(DEFAULT_PROFILE)
RETAIN_ABILITY_HURT_ANIM_FIXES = _retain_ability_hurt_anim_fixes(DEFAULT_PROFILE)
RETAIN_ABILITY_HURT_ANIM_ORIGINAL = bytes(4)
RETAIN_ABILITY_HURT_ANIM_REPLACEMENT = bytes.fromhex("0a 00 01 00")


def build_retain_ability_writes(
    rom: bytes | bytearray,
    damage_target: int,
    prologue_targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate and build all ROM writes for Retain Ability on Hit."""
    writes: dict[int, bytes] = {}
    rom_base = profile.linker.rom_base
    payload_start = profile.linker.payload_rom_addr
    config_start = profile.linker.ap_config_addr
    ext_start = profile.linker.extension_addr
    ext_code_end = profile.linker.extension_slots["area_boss_goal_config"]
    if not payload_start <= (damage_target & ~1) < config_start:
        raise SystemExit("Retain Ability damage trampoline is outside the base payload window")
    for offset, expected_hex, mov_kirby_hex, label in _retain_ability_damage_sites(profile):
        validate_expected_instruction_sequence(
            rom, offset, bytes.fromhex(expected_hex), label, region=profile.region
        )
        writes[offset] = bytes.fromhex(mov_kirby_hex) + thumb_bl_bytes(rom_base + offset + 2, damage_target)
    for offset, expected_hex, symbol, label in _retain_ability_prologue_hooks(profile):
        validate_expected_instruction_sequence(
            rom, offset, bytes.fromhex(expected_hex), label, region=profile.region
        )
        target = prologue_targets[symbol]
        if not ext_start <= (target & ~1) < ext_code_end:
            raise SystemExit(f"{symbol}: Retain Ability prologue handler outside extension code")
        writes[offset] = bytes.fromhex("00 4b 18 47") + (target | 1).to_bytes(4, "little")
    for offset, label in _retain_ability_hurt_anim_fixes(profile):
        validate_exact_rom_bytes(rom, offset, RETAIN_ABILITY_HURT_ANIM_ORIGINAL, label)
        writes[offset] = RETAIN_ABILITY_HURT_ANIM_REPLACEMENT
    return writes


def _miniboss_defeat_callsites(profile: Any) -> tuple[int, ...]:
    return tuple(
        _parse_hex_int(offset, field="rom_hooks.miniboss_defeat_callsites")
        for offset in profile.rom_hooks["miniboss_defeat_callsites"]
    )


def build_miniboss_defeat_writes(
    rom: bytes | bytearray,
    target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate and build BL writes for universal mini-boss defeat callsites (#1149)."""
    rom_base = profile.linker.rom_base
    payload_start = profile.linker.payload_rom_addr
    config_start = profile.linker.ap_config_addr
    if not payload_start <= (target & ~1) < config_start:
        raise SystemExit("Mini-boss defeat trampoline is outside the base payload window")
    miniboss_defeat_fn = profile.fn("miniboss_defeat")
    writes: dict[int, bytes] = {}
    for offset in _miniboss_defeat_callsites(profile):
        validate_thumb_bl_callsite_target(
            rom,
            offset,
            "mini-boss defeat",
            miniboss_defeat_fn,
            rom_base=rom_base,
        )
        writes[offset] = thumb_bl_bytes(rom_base + offset, target)
    return writes


def build_engine_optimization_writes(
    rom: bytes | bytearray,
    targets: dict[str, int],
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate and build retail engine optimization hooks when configured for the profile."""
    opt_cfg = profile.rom_hooks.get("engine_optimizations")
    if not isinstance(opt_cfg, dict):
        return {}
    rom_base = profile.linker.rom_base
    payload_start = profile.linker.payload_rom_addr
    config_start = profile.linker.ap_config_addr
    cpuset_entry = targets["ap_fast_cpuset_entry"]
    if not payload_start <= (cpuset_entry & ~1) < config_start:
        raise SystemExit("Fast CpuSet entry is outside the base payload window")
    cpuset_addr = _parse_hex_int(
        opt_cfg["cpuset_fn_addr"], field="rom_hooks.engine_optimizations.cpuset_fn_addr"
    )
    cpuset_offset = cpuset_addr - rom_base
    validate_expected_instruction_sequence(
        rom,
        cpuset_offset,
        bytes.fromhex(str(opt_cfg["cpuset_expected_hex"])),
        "native CpuSet SWI wrapper",
        region=profile.region,
    )
    callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        {cpuset_addr, cpuset_addr | 1},
        rom_base=rom_base,
        scan_start=0xC0,
        scan_end=profile.linker.payload_offset,
    )
    expected_calls = int(opt_cfg["cpuset_expected_callsites"])
    if len(callsites) != expected_calls:
        raise SystemExit(
            f"Error: expected {expected_calls} native CpuSet callsites for region "
            f"'{profile.region}', found {len(callsites)}. Refusing to patch CpuSet."
        )
    writes: dict[int, bytes] = {
        offset: thumb_bl_bytes(rom_base + offset, cpuset_entry)
        for offset in callsites
    }
    for key, symbol in (
        ("obj_pal_transform", "ap_fast_obj_pal_transform"),
        ("bg_pal_transform", "ap_fast_bg_pal_transform"),
    ):
        offset = _parse_hex_int(
            opt_cfg[f"{key}_offset"], field=f"rom_hooks.engine_optimizations.{key}_offset"
        )
        validate_expected_instruction_sequence(
            rom,
            offset,
            bytes.fromhex(str(opt_cfg[f"{key}_expected_hex"])),
            f"native {key} prologue",
            region=profile.region,
        )
        handler = targets[symbol]
        if handler & 3:
            raise SystemExit(f"{symbol}: ARM palette transform handler must be 4-byte aligned")
        if not payload_start <= handler < config_start:
            raise SystemExit(f"{symbol}: ARM palette transform handler is outside base payload window")
        writes[offset] = bytes.fromhex("00 4b 18 47") + handler.to_bytes(4, "little")
    return writes


def merge_non_overlapping_writes(
    write_groups: Sequence[tuple[str, Mapping[int, bytes]]],
    *,
    allowed_overlaps: AbstractSet[tuple[str, str, int, int]] = frozenset(),
) -> dict[int, bytes]:
    """Merge disjoint ROM write groups, failing closed on unexpected span collisions."""
    merged: dict[int, bytes] = {}
    spans: list[tuple[int, int, str, bytes]] = []
    for label, group in write_groups:
        for offset, data in sorted(group.items()):
            end = offset + len(data)
            for prev_start, prev_end, prev_label, prev_data in spans:
                overlap_start = max(offset, prev_start)
                overlap_end = min(end, prev_end)
                if overlap_start >= overlap_end:
                    continue
                prev_slice = prev_data[overlap_start - prev_start:overlap_end - prev_start]
                curr_slice = data[overlap_start - offset:overlap_end - offset]
                if prev_slice == curr_slice:
                    continue
                if (prev_label, label, overlap_start, overlap_end) in allowed_overlaps:
                    continue
                raise ValueError(
                    f"Overlapping ROM writes between {prev_label} and {label}: "
                    f"0x{overlap_start:06X}..0x{overlap_end:06X}"
                )
            spans.append((offset, end, label, data))
            merged[offset] = data
    return merged


def build_item_sanity_bonus_table_writes(
    rom: bytes | bytearray,
    hook_target: int,
    profile: Any = DEFAULT_PROFILE,
) -> dict[int, bytes]:
    """Validate gSpawnFuncTable1[0x5E..0x64] CreateBonus pointers and patch them for Item Sanity."""
    rom_base = profile.linker.rom_base
    ext_addr = profile.linker.extension_addr
    ext_limit = profile.linker.extension_limit
    if (hook_target & 1) != 0 or not (ext_addr <= hook_target < ext_addr + ext_limit):
        raise SystemExit(
            f"Error: invalid ap_create_bonus_hook address 0x{hook_target:08X} for {profile.region}"
        )

    bonus_table_off = profile.hook_int("bonus_spawn_table_offset")
    bonus_count = int(profile.rom_hooks["bonus_spawn_table_count"])
    if bonus_count != 7:
        raise SystemExit(f"Error: unexpected bonus_spawn_table_count={bonus_count}")
    bonus_start, bonus_end = profile.bonus_code_range()

    raw_ptrs = [
        int.from_bytes(rom[bonus_table_off + i * 4:bonus_table_off + (i + 1) * 4], "little")
        for i in range(bonus_count)
    ]
    if len(set(raw_ptrs)) != 1:
        raise SystemExit(
            "Error: expected all 7 gSpawnFuncTable1[0x5E..0x64] entries to match CreateBonus, "
            f"got {[hex(p) for p in raw_ptrs]}"
        )
    orig_create_bonus = raw_ptrs[0]
    code_offset = orig_create_bonus - rom_base
    if (orig_create_bonus & 1) != 1 or not (bonus_start <= code_offset < bonus_end):
        raise SystemExit(
            f"Error: unexpected CreateBonus pointer 0x{orig_create_bonus:08X} at "
            f"0x{bonus_table_off:06X} (expected Thumb address in "
            f"0x{rom_base + bonus_start:08X}..0x{rom_base + bonus_end:08X})"
        )

    hook_info_off = profile.linker.extension_slots["item_sanity_hook_info"] - rom_base
    return {
        bonus_table_off: struct.pack("<7I", *([hook_target | 1] * bonus_count)),
        hook_info_off + 4: struct.pack("<I", orig_create_bonus),
    }


def apply_extension_writes(
    rom: bytearray,
    writes: Mapping[int, bytes],
    board_writes: Mapping[int, bytes],
    chest_writes: Mapping[int, bytes],
    switch_writes: Mapping[int, bytes],
    visit_writes: Mapping[int, bytes],
    boss_writes: Mapping[int, bytes],
    collectible_writes: Mapping[int, bytes],
    custom_statue_writes: Mapping[int, bytes],
    starting_mirror_writes: Mapping[int, bytes],
    statue_writes: Mapping[int, bytes],
    title_writes: Mapping[int, bytes],
    profile: Any,
    *,
    item_sanity_writes: Mapping[int, bytes] | None = None,
) -> None:
    """Write the base ROM extension image and overlay non-overlapping sub-slot writes."""
    ext_offset = profile.linker.extension_offset
    base_ext = writes.get(ext_offset)
    color_hook_writes = {
        offset: payload for offset, payload in writes.items() if offset != ext_offset
    }
    rom_base = profile.linker.rom_base
    area_key_off = profile.linker.extension_slots["area_key_art_table"] - rom_base
    shard_anim_off = profile.linker.extension_slots["shard_anim_table"] - rom_base
    collectible_art_off = profile.linker.extension_slots["collectible_art_table"] - rom_base
    collectible_groups: list[tuple[str, Mapping[int, bytes]]] = []
    for offset, payload in collectible_writes.items():
        if offset == shard_anim_off:
            collectible_groups.append(("collectible_writes:shard_anim_table", {offset: payload}))
        elif offset == area_key_off:
            collectible_groups.append(("collectible_writes:area_key_art_table", {offset: payload}))
        elif offset == collectible_art_off:
            collectible_groups.append(("collectible_writes:collectible_art_table", {offset: payload}))
        else:
            collectible_groups.append((f"collectible_writes:0x{offset:06X}", {offset: payload}))
    # Retain compatibility with the legacy 8-byte tick-39 overlap at
    # area_key_art_table until clean ROMs are available to rebuild all patches.
    legacy_shard_overlap = frozenset({
        ("collectible_writes:shard_anim_table", "collectible_writes:area_key_art_table",
         area_key_off, area_key_off + 8),
    })
    write_groups = [
        ("color_hooks", color_hook_writes),
        ("board_writes", board_writes),
        ("chest_writes", chest_writes),
        ("switch_writes", switch_writes),
        ("visit_writes", visit_writes),
        ("boss_writes", boss_writes),
        *collectible_groups,
        ("custom_statue_writes", custom_statue_writes),
        ("starting_mirror_writes", starting_mirror_writes),
        ("statue_writes", statue_writes),
        ("title_writes", title_writes),
    ]
    if item_sanity_writes:
        write_groups.append(("item_sanity_writes", item_sanity_writes))
    merged = merge_non_overlapping_writes(
        write_groups,
        allowed_overlaps=legacy_shard_overlap,
    )
    if base_ext is not None:
        rom[ext_offset:ext_offset + len(base_ext)] = base_ext
    for offset, replacement in merged.items():
        rom[offset:offset + len(replacement)] = replacement


def apply_color_extension(
    rom: bytearray,
    elf_path: Path,
    profile: Any = DEFAULT_PROFILE,
) -> None:
    """Verify art/sound native contracts and write the ROM extension tables and hooks."""
    # This module also supports callers that import patch_rom.py by filename.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "kirby_color_patch", Path(__file__).with_name("color_patch.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    validate_candy_room_table(rom, profile)
    validate_receipt_sound_native_contract(rom, profile)
    extension = elf_path.with_name("color_payload.bin").read_bytes()
    ext_addr = profile.linker.extension_addr
    slots = profile.linker.extension_slots

    cue_addr = slots["receipt_cue_info"]
    cue_off = cue_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApReceiptCueInfo") != cue_addr
            or extension[cue_off:cue_off + 8] != b"APCUE01\0"):
        raise SystemExit("Error: missing versioned receipt cue marker")

    visit_addr = slots["visit_room_art_config"]
    visit_off = visit_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApVisitRoomArtConfig") != visit_addr
            or extension[visit_off:visit_off + 4] != b"APR0"):
        raise SystemExit("Error: missing versioned RoomSanity reward sprite config")

    board_address = resolve_elf_symbol_address(elf_path, "gApHubBoardSpriteData")
    board_offset = board_address - ext_addr
    board_writes = build_hub_board_sprite_writes(
        rom, board_address, extension[board_offset:board_offset + HUB_BOARD_TABLE_SIZE], profile)

    start_address = resolve_elf_symbol_address(elf_path, "gApStartingMirrorObjectData")
    start_offset = start_address - ext_addr
    starting_mirror_writes = build_starting_mirror_object_writes(
        rom, start_address, extension[start_offset:start_offset + STARTING_MIRROR_OBJECT_SIZE], profile)

    enemy_addr = slots["enemy_source_config"]
    enemy_off = enemy_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApEnemySourceConfig") != enemy_addr
            or extension[enemy_off:enemy_off + 36] != (0x41534500).to_bytes(4, "little") + bytes(32)):
        raise SystemExit("Error: missing versioned enemy source policy config")
    retain_addr = slots["retain_ability_config"]
    retain_off = retain_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApRetainAbilityConfig") != retain_addr
            or extension[retain_off:retain_off + 4] != (0x52414800).to_bytes(4, "little")):
        raise SystemExit("Error: missing versioned Retain Ability config marker")
    area_boss_addr = slots["area_boss_goal_config"]
    area_boss_off = area_boss_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApAreaBossGoalConfig") != area_boss_addr
            or extension[area_boss_off:area_boss_off + 4] != b"AB\x00\x00"):
        raise SystemExit("Error: missing versioned Area Boss goal config marker")
    room_rando_addr = slots["room_rando_config"]
    room_rando_off = room_rando_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApRoomRandoConfig") != room_rando_addr
            or extension[room_rando_off:room_rando_off + 40] != b"PAMR\x01\x00\x00\x00" + bytes(32)):
        raise SystemExit("Error: missing versioned Room Rando config marker")
    bat_cfg_addr = slots["battery_capacity_config"]
    bat_cfg_off = bat_cfg_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApBatteryCapacityConfig") != bat_cfg_addr
            or extension[bat_cfg_off:bat_cfg_off + 16] != b"APBAT02\x00\x01\x00\x00\x00" + bytes(4)):
        raise SystemExit("Error: missing versioned Battery Capacity config marker")
    player_pal_addr = slots["player_palette_table"]
    player_pal_off = player_pal_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApPlayerPaletteTable") != player_pal_addr
            or extension[player_pal_off:player_pal_off + 16] != b"APPLP01\x00" + bytes(8)):
        raise SystemExit("Error: missing versioned Player Palette table marker")
    eye_skip_addr = slots["dark_mind_eye_skip_config"]
    eye_skip_off = eye_skip_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApDarkMindEyeSkipConfig") != eye_skip_addr
            or extension[eye_skip_off:eye_skip_off + 4] != (0x444D4500).to_bytes(4, "little")):
        raise SystemExit("Error: missing versioned Dark Mind Eye skip config marker")
    miniboss_addr = slots["miniboss_config"]
    miniboss_off = miniboss_addr - ext_addr
    if (resolve_elf_symbol_address(elf_path, "gApMinibossConfig") != miniboss_addr
            or extension[miniboss_off:miniboss_off + 4] != (0x4D423100).to_bytes(4, "little")):
        raise SystemExit("Error: missing versioned Mini-Boss Checks config marker")
    writes = module.build_color_extension_writes(
        rom, extension,
        resolve_elf_symbol_address(elf_path, "ap_color_sprite_palette"),
        resolve_elf_symbol_address(elf_path, "ap_color_load_bg"),
        profile=profile)

    statue_cfg_off = slots["world_statue_config"] - ext_addr
    if extension[statue_cfg_off:statue_cfg_off + 28] != b"APST01\0\0" + bytes(20):
        raise SystemExit("Error: missing versioned world statue seed config")

    statue_writes = build_world_statue_hooks(
        rom,
        {name: resolve_elf_symbol_address(elf_path, name) for name, _, _ in _world_statue_hook_groups(profile)},
        profile,
    )
    spec = importlib.util.spec_from_file_location(
        "kirby_world_statue_assets", Path(__file__).with_name("world_statue_assets.py"))
    assert spec is not None and spec.loader is not None
    statue_assets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(statue_assets)
    try:
        asset_writes = statue_assets.build_statue_art_table(rom, extension, profile=profile)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    title_writes = build_title_badge_writes(rom, {
        symbol: resolve_elf_symbol_address(elf_path, symbol)
        for _, _, symbol in _title_badge_callbacks(profile)
    }, profile)
    chest_writes = build_chest_reward_art_hook(
        rom, resolve_elf_symbol_address(elf_path, "ap_chest_reward_art_entry"), profile)
    switch_writes = build_big_switch_reward_art_hook(
        rom, resolve_elf_symbol_address(elf_path, "ap_big_switch_reward_art_entry"), profile)
    visit_writes = build_room_visit_reward_art_hook(
        rom, resolve_elf_symbol_address(elf_path, "ap_room_visit_reward_art_entry"), profile)
    boss_writes = build_boss_shard_art_hooks(
        rom,
        {name: resolve_elf_symbol_address(elf_path, name) for name, _, _ in _boss_shard_art_hook_groups(profile)},
        profile,
    )
    if any(boss_writes[offset] != statue_writes[offset] for offset in boss_writes.keys() & statue_writes.keys()):
        raise SystemExit("Native object reward and statue hooks disagree at a shared render call")
    collectible_writes = build_collectible_art_extension(rom, extension, profile)
    # Both sprite paths use the same remapped native frames. Guard that shared
    # ABI before writing exactly one copy of the larger collectible table.
    collectible_offset, collectible_table = next(iter(collectible_writes.items()))
    statue_offset, statue_table = next(iter(asset_writes.items()))
    start = statue_offset - collectible_offset
    if start < 0 or collectible_table[start:start + len(statue_table)] != statue_table:
        raise SystemExit("World statue art does not match the shared collectible tile table")
    item_sanity_hook_off = slots["item_sanity_hook_info"] - ext_addr
    if extension[item_sanity_hook_off:item_sanity_hook_off + 8] != b"AIB1\0\0\0\0":
        raise SystemExit("Error: missing Item Sanity hook descriptor in extension image")
    item_sanity_cfg_off = slots["item_sanity_config"] - ext_addr
    expected_item_sanity_cfg = b"AIS1\0\0" + (371).to_bytes(2, "little") + bytes(0x180 - 8)
    if extension[item_sanity_cfg_off:item_sanity_cfg_off + 0x180] != expected_item_sanity_cfg:
        raise SystemExit("Error: missing Item Sanity config block in extension image")
    item_sanity_writes = build_item_sanity_bonus_table_writes(
        rom, resolve_elf_symbol_address(elf_path, "ap_create_bonus_hook"), profile)
    apply_extension_writes(
        rom, writes, board_writes, chest_writes, switch_writes, visit_writes, boss_writes,
        collectible_writes, build_custom_statue_art_extension(extension, profile),
        starting_mirror_writes, statue_writes, title_writes, profile,
        item_sanity_writes=item_sanity_writes,
    )


def main() -> None:
    """Build native payload, patch the base ROM, and emit ``base_patch_<region>.bsdiff4``."""
    log_path = setup_logging()
    print(f"Logging to: {log_path}")

    args = parse_args(sys.argv)
    region = str(args["region"])
    profile = load_rom_profile(region)

    in_path = args["in_path"]
    patch_path = args["patch_path"]

    ensure_patch_output_dir_exists(patch_path)

    lock_path = Path(patch_path).with_suffix(Path(patch_path).suffix + ".lock")
    acquire_run_lock(lock_path)

    source_type = args["source_type"]
    hash_debug = bool(args.get("hash_debug"))

    if source_type == "file":
        print(f"Source type: file (reading base ROM from '{ROM_PATH_TMP}')")
    else:
        print("Source type: arg")

    print("ROM profile region:", profile.region)
    print("Base ROM path:", in_path)

    if hash_debug:
        hash_debug_report(in_path, source_type, profile)

    if os.path.basename(in_path).lower() != "kirby.gba":
        print(f"Note: You specified input ROM '{in_path}'.")
        print("      Your canonical clean ROM is 'kirby.gba'.")
        print("      For consistency, consider using a file named 'kirby.gba' as the clean base.")

    try:
        run_make(profile.region)

        payload, payload_elf_path = load_payload_and_validate(profile)
        hook_targets = resolve_payload_hook_targets(payload_elf_path, profile)

        rom_base = profile.linker.rom_base
        payload_rom_start = profile.linker.payload_rom_addr
        payload_rom_end = payload_rom_start + len(payload)
        validate_payload_targets(hook_targets, payload_rom_start, payload_rom_end, profile)
        hook_targets["phone_call_extension_target"] = resolve_elf_symbol_address(
            payload_elf_path, "ap_phone_call_entry")

        hook_bl_bytes = build_payload_hook_bl_bytes(hook_targets, rom_base, profile)

        rom, _ = load_rom_and_validate(in_path, profile)
        validate_rom_callsite_instructions(rom, profile)
        validate_area_key_native_area_contract(rom, profile)
        validate_wind_chute_routes(rom, profile)

        (
            special_door_state_callsites,
            button_transition_callsites,
            explicit_transition_callsites,
            warp_star_transition_callsites,
        ) = discover_area_key_callsites(rom, rom_base, profile)
        mirror_shard_callback_pointers = discover_mirror_shard_callback_pointers(rom, profile)
        cannon_board_callsites = discover_cannon_board_callsites(rom, rom_base, profile)
        cannon_launch_callsites = discover_cannon_launch_callsites(rom, rom_base, profile)
        validate_exact_rom_bytes(
            rom,
            profile.hook_int("unknown83_callback_pointer_offset"),
            profile.thumb_fn("unknown83_transport_update").to_bytes(4, "little"),
            "Unknown 83 transport callback pointer",
        )

        (
            boss_already_owned_hook_bl_by_offset,
            ability_transition_callsites,
            ability_transition_start_callsites,
        ) = discover_runtime_callsites(
            rom,
            rom_base,
            hook_targets,
            profile,
        )

        area_object_symbols = (
            "ap_area_spawn_level_entry", "ap_area_spawn_strip_entry", "ap_area_door_decoration_entry",
            "ap_area_warp_star_main", "ap_area_mirror_main", "ap_area_spawn_main", "ap_area_hub_mirror_main",
        )
        selector_writes = build_file_selector_writes(rom, hook_targets["file_selector_draw_target"], profile)
        area_object_writes = build_area_object_writes(rom, {
            name: resolve_elf_symbol_address(payload_elf_path, name) for name in area_object_symbols
        }, profile)

        patch_rom_with_payload(
            rom,
            payload,
            hook_bl_bytes,
            boss_already_owned_hook_bl_by_offset,
            ability_transition_callsites,
            ability_transition_start_callsites,
            special_door_state_callsites,
            button_transition_callsites,
            explicit_transition_callsites,
            warp_star_transition_callsites,
            cannon_board_callsites,
            cannon_launch_callsites,
            mirror_shard_callback_pointers,
            hook_targets,
            rom_base,
            profile,
        )

        for offset, data in (area_object_writes | selector_writes).items():
            rom[offset:offset + len(data)] = data
        apply_candy912_fuse_hook(
            rom, resolve_elf_symbol_address(payload_elf_path, "ap_candy912_bomb_chain"), profile
        )
        retain_writes = build_retain_ability_writes(
            rom,
            resolve_elf_symbol_address(payload_elf_path, "ap_retain_ability_damage_entry"),
            {symbol: resolve_elf_symbol_address(payload_elf_path, symbol)
             for _, _, symbol, _ in _retain_ability_prologue_hooks(profile)},
            profile,
        )
        for offset, data in retain_writes.items():
            rom[offset:offset + len(data)] = data
        opt_cfg = profile.rom_hooks.get("engine_optimizations")
        if isinstance(opt_cfg, dict):
            opt_writes = build_engine_optimization_writes(
                rom,
                {
                    "ap_fast_cpuset_entry": resolve_elf_symbol_address(
                        payload_elf_path, "ap_fast_cpuset_entry"
                    ),
                    "ap_fast_obj_pal_transform": resolve_elf_symbol_address(
                        payload_elf_path, "ap_fast_obj_pal_transform"
                    ),
                    "ap_fast_bg_pal_transform": resolve_elf_symbol_address(
                        payload_elf_path, "ap_fast_bg_pal_transform"
                    ),
                },
                profile,
            )
            for offset, data in opt_writes.items():
                rom[offset:offset + len(data)] = data
        miniboss_writes = build_miniboss_defeat_writes(
            rom,
            resolve_elf_symbol_address(payload_elf_path, "ap_miniboss_defeat_entry"),
            profile,
        )
        for offset, data in miniboss_writes.items():
            rom[offset:offset + len(data)] = data
        apply_color_extension(rom, payload_elf_path, profile)

        with open(INTERMEDIARY_ROM, "wb") as f:
            f.write(rom)

        if hash_debug:
            try:
                patched_md5 = md5_file(INTERMEDIARY_ROM)
                print("")
                print("=== HASH DEBUG (PATCHED ROM OUTPUT) ===")
                expected_md5 = str(profile.provenance.md5).strip().lower()
                print(f"Expected MD5 (profile '{profile.region}'):         {expected_md5}")
                print(f"Computed MD5 (intermediary patched ROM output): {patched_md5}")
                print("Note: These are expected to differ (patched ROM is modified).")
                print("=== HASH DEBUG END ===")
                print("")
            except Exception as e:
                print(f"Warning: failed to compute intermediary patched ROM MD5: {e}")

        print_patch_summary(
            hook_targets,
            hook_bl_bytes,
            list(boss_already_owned_hook_bl_by_offset.keys()),
            ability_transition_callsites,
            ability_transition_start_callsites,
            special_door_state_callsites,
            button_transition_callsites,
            explicit_transition_callsites,
            warp_star_transition_callsites,
            cannon_board_callsites,
            cannon_launch_callsites,
            mirror_shard_callback_pointers,
            profile,
        )

        print("Starting bsdiff generation...")
        generate_bsdiff_with_timeout(in_path, INTERMEDIARY_ROM, patch_path)

        print("BSdiff patch generated:", patch_path)
        print("Patch source (clean):", in_path)
        print("Patch target (baseline):", INTERMEDIARY_ROM)

        safe_unlink(INTERMEDIARY_ROM)
    finally:
        release_run_lock(lock_path)


if __name__ == "__main__":
    main()
