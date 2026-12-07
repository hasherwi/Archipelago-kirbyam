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
from collections.abc import Callable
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

PAYLOAD_OFFSET = 0x0015DB00
PAYLOAD_LEGACY_OFFSET = 0x0015E000
MAIN_HOOK_OFFSET = 0x00152696
BOSS_COLLECT_SHARD_CALL_OFFSET = 0x001D952
MINOR_CHEST_COLLECT_CALL_OFFSET = 0x0000AFEC
# ProcessAttackTileCollisions, only its Bomb Block chain call. Leave the two
# separate native lever-wall calls untouched.
BOMB_ATTACK_CHAIN_CALL_OFFSET = 0x00037180
ORIGINAL_BOMB_CHAIN_ADDR = 0x0800E0E4
# sub_0800B97C: first instruction after the delayed-pickup guard. The four
# overwritten bytes load popup->unk4C and copy that Chest* to r0.
MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET = 0x0000B9A4
MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES = bytes.fromhex("D4 6C 20 1C")
BIG_CHEST_COLLECT_CALL_OFFSET = 0x0000B144
VITALITY_CHEST_COLLECT_CALL_OFFSET = 0x0000B0CC
SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET = 0x0000B1D0
# This native callsite handles reward-index 0 (Sound Player unlock) and
# reward-index > 0 (Music Sheet collection rewards).
SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET = 0x0000B264
BIG_SWITCH_UNLOCK_CALL_OFFSET = 0x00039EEE
HUB_UNLOCK_CALLBACK_TABLE_OFFSET = 0x0034BDBC
HUB_UNLOCK_CALLBACKS = tuple(0x08126405 + 12 * index for index in range(15))
# sub_0802AD00 is the door-to-hub initializer. Keep its native world-props
# lookup intact so item-granted connections make their physical doors appear.
DOOR_TO_HUB_INIT_STATE_LOOKUP_CALL_OFFSET = 0x0002AD24
# sub_0811938C is the Big Switch initializer. Mask an AP-owned native door
# unlock only at this distinct lookup, until its physical switch check is hit.
BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET = 0x001193C4
ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR = 0x08002888
# sub_08119B3C: BL _call_via_r0 after resolving the small-switch effect function.
# Legacy wrapper receives that function pointer in r0 and now preserves native behavior.
# AP levers use the verified Chest reward-0x63 path, not this dispatcher.
SMALL_SWITCH_EFFECT_CALL_OFFSET = 0x00119B98
ORIGINAL_SPECIAL_DOOR_STATE_FN_ADDR = 0x08002BA8
EXPECTED_SPECIAL_DOOR_STATE_CALLSITES = 5
ORIGINAL_BUTTON_SPECIAL_TRANSITION_FN_ADDR = 0x0805BC78
EXPECTED_BUTTON_SPECIAL_TRANSITION_CALLSITES = 28
ORIGINAL_EXPLICIT_ROOM_TRANSITION_FN_ADDR = 0x080551FC
EXPECTED_EXPLICIT_ROOM_TRANSITION_CALLSITES = 8
ORIGINAL_WARP_STAR_TRANSITION_FN_ADDR = 0x0800C084
EXPECTED_WARP_STAR_TRANSITION_CALLSITES = 3
ORIGINAL_CANNON_BOARD_HELPER_ADDR = 0x080510EC
EXPECTED_CANNON_BOARD_CALLSITES = 4
CANNON_BOARD_ROUTINE_START = 0x08121B70
CANNON_BOARD_ROUTINE_END = 0x08121D70
UNKNOWN83_CALLBACK_POINTER_OFFSET = 0x000AA95C
UNKNOWN83_CALLBACK_POINTER_ORIGINAL = (0x080A9BB5).to_bytes(4, "little")
MIRROR_SHARD_CALLBACK_POINTER_ORIGINAL = (0x0801BE4D).to_bytes(4, "little")
EXPECTED_MIRROR_SHARD_CALLBACK_POINTERS = 1
ROOM_PROPS_TABLE_OFFSET = 0x009331AC
ROOM_PROPS_STRIDE = 0x28
ROOM_PROPS_DOORS_IDX_OFFSET = 0x24
ROOM_AREA_INFO_TABLE_OFFSET = 0x00D6CD0C
ROOM_AREA_INFO_AREA_OFFSET = 0x46
ROOM_AREA_INFO_COUNT = 1000
# In sub_0803FBB4, replace the retail collision-mask comparison and unk58 OR
# before any transition state is written. The following store at 0x0803FE20
# consumes the value returned by ap_prepare_automatic_transition.
AUTOMATIC_TRANSITION_GUARD_OFFSET = 0x0003FE10
AUTOMATIC_TRANSITION_GUARD_RETURN_ROM_ADDR = 0x0803FE5A
AUTOMATIC_TRANSITION_GUARD_ORIGINAL = bytes.fromhex(
    "82 20 40 03 86 42 20 D1 A8 6D 80 21 C9 01 08 43"
)
MINNY_SWALLOW_CALL_OFFSET = 0x0009C6AA
ORIGINAL_ABILITY_TRANSITION_FN_ADDR = 0x080547C4
# sub_08054C0C consumes Kirby::transitioningAbility after statues write it directly.
ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR = 0x08054C0C
ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR = 0x08088A38
EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES = 8
# Two single-player gameplay-start calls in code_08123950.c. Both originally
# target sub_080332BC and must run the seed-color wrapper before CreateKirby.
ORIGINAL_START_GAME_FN_ADDR = 0x080332BC
STARTING_COLOR_START_GAME_CALL_OFFSETS = (0x00123EF2, 0x00124022)

# US decomp symbols and table layout; validate every replacement against the
# clean input rather than guessing new instruction offsets.
BIG_CHEST_INITIALIZER_POINTER_OFFSET = 0x00351648 + 0x81 * 0x18 + 0x10
ORIGINAL_CHEST_INITIALIZER_ADDR = 0x0800BD4C
ORIGINAL_CHEST_ROOM_COUNTER_ADDR = 0x080029F4
CHEST_POPUP_FUNCTION_RANGE = (0x0000B97C, 0x0000BD4C)
ORIGINAL_ABILITY_COMMIT_ADDR = 0x0805C618
ABILITY_COMMIT_INSTALLER_RANGE = (0x0005C11C, 0x0005C618)


# ChestItemPopup constructor in the native chest-open handler, followed by
# the known static 16×16 art-only variant and stock pickup palette.
CHEST_REWARD_ART_CALLSITE = 0xB3FE
CHEST_REWARD_ART_NATIVE_FUNCTION = 0x0800B414
BIG_SWITCH_REWARD_ART_CALLSITE = 0x1199F6
BIG_SWITCH_REWARD_ART_NATIVE_FUNCTION = 0x08119B3C
ROOM_VISIT_REWARD_ART_CALLSITE = 0x5655C
ROOM_VISIT_REWARD_ART_NATIVE_FUNCTION = 0x08002A80
BOSS_SHARD_ART_HOOK_GROUPS = (
    ("ap_init_boss_shard_sprite_entry", 0x0809F3E0, (0x01B9CE,)),
    ("ap_update_reward_or_statue_sprite_entry", 0x08155128, (0x09A884, 0x09A8B0, 0x09D868)),
    ("ap_draw_reward_or_statue_sprite_entry", 0x0815604C, (0x09A97E, 0x09D8B8)),
)
BOSS_SHARD_NATIVE_SCRIPT_OFFSET = 0x422894
BOSS_SHARD_NATIVE_SCRIPT = struct.pack(
    "<49i", -2, 220, 16,
    -1, 45779, 9, 3, 0, -1, 45788, 9, 5, 1, -1, 45797, 3, 5, 2,
    -1, 45800, 9, 5, 3, -1, 45809, 9, 5, 4, -1, 45818, 9, 5, 5,
    -1, 45827, 3, 5, 6, -1, 45830, 9, 5, 7, -1, 45839, 9, 2, 8, -4,
)
CHEST_REWARD_ART_NATIVE_SCRIPT = 0x4219A8
CHEST_REWARD_ART_NATIVE_SCRIPT_DATA = struct.pack("<9i", -2, 159, 16, -1, 45113, 4, 1, 0, -4)
# Six immediately following 16×16 variants share stock bank F, four tiles
# each. Alongside variant zero, these are the seven native consumable frames.
CHEST_REWARD_ART_CONSUMABLE_SCRIPTS = tuple(
    (CHEST_REWARD_ART_NATIVE_SCRIPT + variant * 36,
     struct.pack("<9i", -2, 159, 16, -1, 45113 + 4 * variant, 4, 1, variant, -4))
    for variant in range(1, 7)
)
CHEST_REWARD_ART_NATIVE_PALETTE = 0x4BB0EC + 42 * 32
CHEST_REWARD_ART_NATIVE_PALETTE_DATA = (
    0x5EA0, 0x7E80, 0x00D2, 0x01B8, 0x02FE, 0x08BF, 0x025F, 0x0000,
    0x6E9F, 0x7D40, 0x7FA0, 0x1C96, 0x393B, 0x1262, 0x7FFF, 0x03FF,
)


# Retail audio ABI used by the native receipt cue scheduler.
NATIVE_RECEIPT_START_OFFSET = 0x15011C
NATIVE_RECEIPT_START_SIGNATURE = bytes.fromhex("00 b5 00 04 07 4a 08 49")
NATIVE_RECEIPT_SONG_TABLE_OFFSET = 0xB59ED0
NATIVE_RECEIPT_SONG_PLAYERS = ((0x227, 1), (0x20D, 2), (0x251, 2))


ROM_PATH_TMP = "rom_path.tmp"
INTERMEDIARY_ROM = "baseline_patched.tmp.gba"
EXPECTED_BASE_ROM_SIZE = 0x1000000
BSDIFF_TIMEOUT_SECONDS = int(os.environ.get("KIRBYAM_BSDIFF_TIMEOUT_SECONDS", "0"))
BSDIFF_HEARTBEAT_SECONDS = int(os.environ.get("KIRBYAM_BSDIFF_HEARTBEAT_SECONDS", "30"))


def validate_minny_swallow_callsite(rom: bytes | bytearray) -> None:
    """Require the exact US-ROM r5 source/ability load and native BL target."""
    offset = MINNY_SWALLOW_CALL_OFFSET
    expected = bytes.fromhex("2c 1c 84 34 21 78 30 1c") + thumb_bl_bytes(
        0x08000000 + offset, ORIGINAL_ABILITY_TRANSITION_FN_ADDR,
    )
    if rom[offset - 8:offset + 4] != expected:
        raise SystemExit("Error: unverified Minny source ABI at ordinary swallow callsite")


def validate_mini_star_callsite(rom: bytes | bytearray) -> None:
    """Verify r5 raw-ability load, native star flag, and original request BL."""
    offset = 0x0009C69C
    expected = bytes.fromhex("2c 1c 84 34 20 78 80 21 01 43 30 1c") + thumb_bl_bytes(
        0x08000000 + offset, ORIGINAL_ABILITY_TRANSITION_FN_ADDR,
    )
    if rom[offset - 12:offset + 4] != expected:
        raise SystemExit("Error: unverified Mini star source ABI at star swallow callsite")


# ----------------------------
# Logging (tee stdout/stderr)
# ----------------------------
class Tee:
    def __init__(self, *streams: Any) -> None:
        self.streams = streams

    def write(self, data: str) -> None:
        for s in self.streams:
            s.write(data)
            s.flush()

    def flush(self) -> None:
        for s in self.streams:
            s.flush()


def get_fixed_patch_out() -> Path:
    # patch_rom.py is in .../worlds/kirbyam/kirby_ap_payload/
    # world root is .../worlds/kirbyam
    world_root = Path(__file__).resolve().parent.parent
    return world_root / "data" / "base_patch.bsdiff4"


def get_log_path() -> Path:
    # Create the log file next to this script (same directory)
    script_dir = Path(__file__).resolve().parent
    return script_dir / "patch_rom.log"


def setup_logging() -> Path:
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


def run_make() -> None:
    """Run `make clean` then `make` in the current working directory."""
    for cmd in (["make", "clean"], ["make"]):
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
    rom: bytes | bytearray, offset: int, expected: bytes, label: str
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
            f"verified USA-ROM bytes. Expected {expected.hex(' ')}, found {original.hex(' ')}."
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


def validate_area_key_native_area_contract(rom: bytes | bytearray) -> None:
    """Require rooms.json area names to agree with the retail native room metadata."""
    expected = load_expected_native_area_by_doors_idx()
    observed_doors_idx: set[int] = set()

    for room_id in range(ROOM_AREA_INFO_COUNT):
        info_table_entry = ROOM_AREA_INFO_TABLE_OFFSET + (room_id * 4)
        room_props_entry = (
            ROOM_PROPS_TABLE_OFFSET
            + (room_id * ROOM_PROPS_STRIDE)
            + ROOM_PROPS_DOORS_IDX_OFFSET
        )
        if info_table_entry + 4 > len(rom) or room_props_entry + 2 > len(rom):
            raise SystemExit("Error: native Area Key room metadata is outside the selected ROM.")

        info_address = struct.unpack_from("<I", rom, info_table_entry)[0]
        if not (0x08000000 <= info_address < 0x0A000000):
            continue
        area_offset = (info_address - 0x08000000) + ROOM_AREA_INFO_AREA_OFFSET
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


def validate_wind_chute_routes(rom: bytes | bytearray) -> None:
    """Reject drift in the exact entries and forced exits used for admission gates."""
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
    rom_base: int = 0x08000000,
) -> bytes:
    """Build the 16-byte pre-mutation guard installed inside sub_0803FBB4."""
    start_addr = rom_base + AUTOMATIC_TRANSITION_GUARD_OFFSET
    guard = (
        bytes.fromhex("28 46 31 46")  # mov r0, r5; mov r1, r6
        + thumb_bl_bytes(start_addr + 4, hook_target)
        + bytes.fromhex("00 28")  # cmp r0, #0
        + thumb_beq_bytes(start_addr + 10, AUTOMATIC_TRANSITION_GUARD_RETURN_ROM_ADDR)
        + bytes.fromhex("C0 46 C0 46")  # two Thumb-1 NOPs
    )
    if len(guard) != len(AUTOMATIC_TRANSITION_GUARD_ORIGINAL):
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
    try:
        import bsdiff4  # type: ignore[import-untyped]
        return bsdiff4
    except ModuleNotFoundError as e:
        raise SystemExit(
            "Error: Python package 'bsdiff4' is not installed.\n"
            "Install it in the SAME environment you run this script with:\n"
            "  python -m pip install bsdiff4\n"
        ) from e


def read_rom_path_from_tmp(tmp_path: str) -> str:
    try:
        with open(tmp_path, "r", encoding="utf-8") as f:
            for line in f:
                candidate = line.strip()
                if candidate:
                    candidate = candidate.strip('"').strip("'").strip()
                    return candidate
    except FileNotFoundError as e:
        raise SystemExit(
            f"Error: '{tmp_path}' not found.\n"
            f"Create '{tmp_path}' with a single line pointing to your clean base ROM."
        ) from e

    raise SystemExit(
        f"Error: '{tmp_path}' exists but contains no usable ROM path.\n"
        "Put the full path to the ROM on the first line."
    )


def safe_unlink(path: str) -> None:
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
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def get_rom_size_warning(rom_size: int, expected_size: int = EXPECTED_BASE_ROM_SIZE) -> str | None:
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


def hash_debug_report(in_path: str, source_type: str) -> None:
    print("")
    print("=== HASH DEBUG (BASE ROM) ===")
    print("Source type:", source_type)
    print("Base ROM path:", in_path)

    if source_type == "file":
        tmp = Path(ROM_PATH_TMP).resolve()
        print("rom_path.tmp:", str(tmp))
        if tmp.exists():
            try:
                line0 = tmp.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
                if line0:
                    print("rom_path.tmp first line:", line0[0])
            except Exception as e:
                print(f"Warning: could not read rom_path.tmp for display: {e}")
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

    # Load expected MD5 from rom.py
    expected = load_expected_rom_md5_from_rom_py()

    # Adjacent lines, explicitly labeled
    print(f"Expected MD5 (rom.py KirbyAmProcedurePatch.hash): {expected}")
    print(f"Computed MD5 (selected base ROM):               {actual}")

    if actual.lower() == expected.lower():
        print("Result: MATCH (base ROM MD5 matches expected).")
    else:
        print("Result: MISMATCH (base ROM MD5 does NOT match expected).")
        print("Action: verify you're using the correct (clean, unmodified) USA ROM file.")

    print("=== HASH DEBUG END ===")
    print("")


def parse_args(argv: list[str]) -> dict[str, Any]:
    parser = argparse.ArgumentParser(
        prog=os.path.basename(argv[0]),
        description="Build payload, patch ROM, and generate a bsdiff4 patch.",
        epilog="The patch is written to worlds/kirbyam/data/base_patch.bsdiff4.",
    )
    parser.add_argument(
        "--source-type",
        choices=("file", "arg"),
        default="file",
        help="Where to get the base ROM path: 'file' reads rom_path.tmp, 'arg' uses positional IN_ROM.",
    )
    parser.add_argument(
        "--hash-debug",
        action="store_true",
        help="Compute and print MD5 of selected base ROM and compare to KirbyAmProcedurePatch.hash from rom.py.",
    )
    parser.add_argument(
        "in_rom", metavar="IN_ROM", nargs="?",
        help="Path to the clean USA ROM (required with --source-type arg only).",
    )
    ns = parser.parse_args(argv[1:])
    if ns.source_type == "arg":
        if ns.in_rom is None:
            parser.error("--source-type arg requires IN_ROM")
        in_path = ns.in_rom
    else:
        if ns.in_rom is not None:
            parser.error("IN_ROM is only accepted with --source-type arg; file mode reads rom_path.tmp")
        in_path = read_rom_path_from_tmp(ROM_PATH_TMP)

    return {
        "source_type": ns.source_type,
        "in_path": in_path,
        "patch_path": str(get_fixed_patch_out()),
        "hash_debug": bool(ns.hash_debug),
    }


def ensure_patch_output_dir_exists(patch_path: str) -> None:
    patch_out_dir = Path(patch_path).resolve().parent
    if not patch_out_dir.exists():
        raise SystemExit(
            f"Error: patch output directory does not exist: {patch_out_dir}\n"
            "Create it (worlds/kirbyam/data/) and re-run. patch_rom.py will not create folders."
        )


def load_payload_and_validate() -> tuple[bytes, Path]:
    try:
        with open("payload.bin", "rb") as f:
            payload = f.read()
    except FileNotFoundError as e:
        raise SystemExit(
            "Error: payload.bin not found. Ensure your build produces payload.bin in the current directory."
        ) from e

    if len(payload) > 0x1BA0:
        raise SystemExit(f"payload.bin too large: {len(payload)} bytes (max 0x1BA0)")

    area_keys_offset = 0x15F688 - PAYLOAD_OFFSET
    if payload[area_keys_offset:area_keys_offset + 4] != (0x414B0101).to_bytes(4, "little"):
        raise SystemExit("Error: payload Area Keys config marker missing; rebuild the native payload")

    payload_elf_path = Path("payload.elf")
    if not payload_elf_path.exists():
        raise SystemExit(
            "Error: payload.elf not found after build; cannot resolve payload hook symbols."
        )

    return payload, payload_elf_path


def resolve_payload_hook_targets(payload_elf_path: Path) -> dict[str, int]:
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
    for name in BATTERY_SITES:
        targets[name] = resolve_elf_symbol_address(payload_elf_path, name)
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
) -> None:
    for name, target in hook_targets.items():
        if name in ("goal_start_target", "goal_landed_target"):
            if not 0x09000000 <= target < 0x0900FFD4:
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


def build_goal_game_writes(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    writes = {}
    for offset, native, key in ((0xC5F0, 0x0800DCAD, "goal_start_target"),
                                (0xD2DC, 0x0800D2E1, "goal_landed_target")):
        validate_expected_instruction_sequence(rom, offset, native.to_bytes(4, "little"), key)
        target = targets[key] | 1
        if not 0x09000000 <= target < 0x0900FFD4:
            raise SystemExit("Goal Game callback outside extension")
        writes[offset] = target.to_bytes(4, "little")
    offset = 0x55DF0
    validate_expected_instruction_sequence(rom, offset, thumb_bl_bytes(0x08000000 + offset, 0x080562D0),
                                           "Goal Game doorway transition")
    writes[offset] = thumb_bl_bytes(0x08000000 + offset, targets["goal_transition_target"])
    return writes


# Verified USA-ROM selector sites in code_08138D64.c. The original title
# dispatch, file previews, mode menu and save code are deliberately untouched.
FILE_SELECTOR_DRAW_ADDR = 0x0813AD9C
FILE_SELECTOR_DRAW_OFFSETS = (
    0x13C666, 0x13C6CC, 0x13C808, 0x13C8A0, 0x13C9EA, 0x13CB50, 0x13CC88,
    0x13CDB0, 0x141D2C, 0x141FEA, 0x14204E, 0x1420B2, 0x142A80,
)
FILE_SELECTOR_EDITS = (
    (0x138C96, bytes.fromhex("01 1c"), bytes.fromhex("c0 46"),
     "initialize both selector cursor indices to File 1"),
    (0x13CA3A, bytes.fromhex("04 28"), bytes.fromhex("02 28"),
     "ignore native selector directional actions"),
    (0x13CA50, bytes.fromhex("60 ca 13 08"), bytes.fromhex("e0 ca 13 08"),
     "route file confirmation through the slot-0 guard"),
    # The original Up case is unreachable after the action cap above. Use
    # its first eight bytes for a guard before *any* confirm-side save access.
    # ldrb r0,[r4,#10]; cmp r0,#0; bne 0x0813cb10; b 0x0813ca60.
    (0x13CAE0, bytes.fromhex("03 48 13 f0 1b fb a0 7a"),
     bytes.fromhex("a0 7a 00 28 14 d1 bb e7"), "guard file confirmation"),
)


# CreateTitleScreen's task-main and task-destructor literals, USA ROM.
TITLE_BADGE_CALLBACKS = (
    (0x149D7C, 0x08149DC1, "ap_title_badge_main"),
    (0x149D80, 0x0814A1C9, "ap_title_badge_destroy"),
)


def build_title_badge_writes(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    writes = {}
    for offset, native, symbol in TITLE_BADGE_CALLBACKS:
        validate_exact_rom_bytes(rom, offset, native.to_bytes(4, "little"), symbol)
        address = targets[symbol] & ~1
        if not 0x09000030 <= address < 0x09006FF8:
            raise SystemExit(f"{symbol}: title badge callback outside extension code")
        writes[offset] = (address | 1).to_bytes(4, "little")
    return writes


def build_file_selector_writes(rom: bytes | bytearray, draw_target: int) -> dict[int, bytes]:
    writes = {}
    for offset, expected, replacement, label in FILE_SELECTOR_EDITS:
        validate_exact_rom_bytes(rom, offset, expected, label)
        writes[offset] = replacement
    for offset in FILE_SELECTOR_DRAW_OFFSETS:
        validate_thumb_bl_callsite_target(rom, offset, "File selector draw", FILE_SELECTOR_DRAW_ADDR)
        writes[offset] = thumb_bl_bytes(0x08000000 + offset, draw_target)
    return writes


COPY_ROOM_NATIVE_CALLS = (
    (0x0800A91C, "copy_room_load_target", (0x222, 0x242, 0x32384, 0x138CB2,
     0x13CA80, 0x140430, 0x141CA0, 0x142638, 0x1428AE)),
    (0x0800AC00, "copy_room_clear_target", (0x22E, 0x250, 0x270, 0x25F9E,
     0x32390, 0x138D10, 0x13CA8C, 0x14043C, 0x141CAC, 0x142644, 0x1428BA, 0x1429A6)),
    (0x08002888, "copy_room_state_target", (0x1E5B2,)),
)


# Exact USA writer/read windows. Each containing function saves LR, and its
# current LR is dead here; extension adapters preserve all other live state.
BATTERY_SITES = {
    "ap_battery_hud_init": (0x339FE, "00783073"),
    "ap_battery_hud_compare": (0x33F06, "12789042"),
    "ap_battery_hud_cache": (0x34000, "18782873"),
    "ap_battery_hud_alt_compare": (0x3411C, "20788142"),
    "ap_battery_hud_alt_cache": (0x3415A, "20783073"),
    "ap_battery_hud_render": (0x34D9A, "00780128"),
    "ap_battery_refill_a": (0x4FFE4, "03200870"),
    "ap_battery_refill_b": (0x501AC, "03202070"),
    "ap_battery_death_a": (0x501BA, "01202070"),
    "ap_battery_death_b": (0x5082C, "01200870"),
    "ap_battery_spend": (0x5735A, "01390170"),
    "ap_battery_pickup": (0x1231F2, "01300870"),
    "ap_battery_goal_pickup": (0x1B2E2, "01300870"),
}


def build_battery_writes(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    writes = {}
    for name, (offset, original) in BATTERY_SITES.items():
        validate_expected_instruction_sequence(rom, offset, bytes.fromhex(original), name)
        target = targets[name]
        if type(target) is not int or not 0x08000000 + PAYLOAD_OFFSET <= target < 0x0815F688 or target & 1:
            raise SystemExit("Battery trampoline outside guarded main payload")
        writes[offset] = thumb_bl_bytes(0x08000000 + offset, target)
    return writes


def build_phone_gate_writes(rom: bytes | bytearray, target: int) -> dict[int, bytes]:
    """Gate the common R entry, never L or individual state-specific callsites."""
    validate_expected_instruction_sequence(
        rom, 0x56C2C, bytes.fromhex("f0 b5 47 46 80 b4 81 b0"), "Phone R entry prologue")
    if not 0x09000000 <= (target & ~1) < 0x0900FFC8:
        raise SystemExit("Phone entry is outside the verified ROM extension")
    return {0x56C2C: bytes.fromhex("00 4b 18 47") + (target | 1).to_bytes(4, "little")}


def build_copy_room_context_writes(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    """Wrap exact USA calls, preserving native selector, bounds and save layout."""
    writes = {}
    for native, key, offsets in COPY_ROOM_NATIVE_CALLS:
        for offset in offsets:
            validate_expected_instruction_sequence(
                rom, offset, thumb_bl_bytes(0x08000000 + offset, native), key)
            writes[offset] = thumb_bl_bytes(0x08000000 + offset, targets[key])
    return writes


def build_copy_room_native_grant_writes(rom: bytes | bytearray) -> dict[int, bytes]:
    """Keep native switch progress/cleanup without all-switch room ownership."""
    validate_expected_instruction_sequence(rom, 0x12630A, bytes.fromhex(
        "0f 2d 46 d1 02 20 12 21 00 22 dc f6 b8 fa 01 21 01 60"), "Copy Room native grant")
    validate_expected_instruction_sequence(rom, 0x12639C, bytes.fromhex(
        "03 48 00 68 2c f0 4c fc 13 f7 64 f9"), "Copy Room native cleanup")
    return {0x12630C: bytes.fromhex("46 e0")}


# USA native register contracts: full-room scanner holds template/LevelInfo in
# r6/r7; both strip scanners use r5/r7. Validate the surrounding instructions,
# not just the BL, before installing their adapters.
AREA_OBJECT_SPAWN_SITES = {
    0xA19C: ("level", bytes.fromhex("434bfa181278f8f724fb002870d1")),
    0xA306: ("strip", bytes.fromhex("154bfa181278f8f76ffa002800d0")),
    0xA4B2: ("strip", bytes.fromhex("154bfa181278f8f799f9002800d0")),
}
AREA_OBJECT_TASK_POINTERS = {
    0xBE44: (0x08099B81, "ap_area_warp_star_main"),
    0x1E300: (0x08099B81, "ap_area_hub_mirror_main"),
    0x2AB38: (0x08099B81, "ap_area_hub_mirror_main"),
    0x119D28: (0x08099B81, "ap_area_mirror_main"),
    0xA840: (0x0800A6E9, "ap_area_spawn_main"),
}
AREA_DOOR_DECORATION_SITES = (0x2B2B8, 0x2B446, 0x2B48A)


def build_area_object_writes(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    writes = {}
    found = discover_thumb_bl_callsites_to_targets(
        rom, {0x0802B2F4}, rom_base=0x08000000, scan_start=0, scan_end=0x280000,
    )
    if found != list(AREA_DOOR_DECORATION_SITES):
        raise SystemExit("Error: Area Door decoration callsite inventory changed")
    for offset, (adapter, expected) in AREA_OBJECT_SPAWN_SITES.items():
        validate_exact_rom_bytes(rom, offset - 6, expected, "Area Key spawn scanner register contract")
        writes[offset] = thumb_bl_bytes(0x08000000 + offset, targets["ap_area_spawn_" + adapter + "_entry"])
    for offset, (native, name) in AREA_OBJECT_TASK_POINTERS.items():
        validate_exact_rom_bytes(rom, offset, native.to_bytes(4, "little"), "Area Key native task callback")
        writes[offset] = (targets[name] | 1).to_bytes(4, "little")
    for offset in AREA_DOOR_DECORATION_SITES:
        validate_thumb_bl_callsite_target(rom, offset, "Area Door decoration", 0x0802B2F4)
        writes[offset] = thumb_bl_bytes(0x08000000 + offset, targets["ap_area_door_decoration_entry"])
    return writes


def build_hub_teleport_writes(rom: bytes | bytearray, target: int) -> dict[int, bytes]:
    """Fail closed on the USA scheduler call, native input decoder and warp-star sequence."""
    offset = 0x151CF4
    validate_expected_instruction_sequence(
        rom, offset, thumb_bl_bytes(0x08151CF4, 0x08152CF4), "hub trap scheduler call")
    contracts = (
        (0x3F324, 0x3F46C, "bd420a33b1e8175c02ecc37c0d6f7f71ec989a5fb12c9d7b9dfcab0250f714f4"),
        (0x56E40, 0x578E4, "73d6ac232300355a3d69012d2fc2e06aff888ff878e5a2f933838583c18dc9e3"),
        (0x5BEE8, 0x5BF2C, "92931d3762d4ba7ecbb6762c9a367649bf6f1f74ff69285f864ebc45e20fb7b4"),
    )
    for start, end, digest in contracts:
        if hashlib.sha256(rom[start:end]).hexdigest() != digest:
            raise SystemExit("Error: hub trap native transition contract differs from verified USA ROM")
    return {offset: thumb_bl_bytes(0x08000000 + offset, target)}


def build_payload_hook_bl_bytes(
    hook_targets: dict[str, int], rom_base: int
) -> dict[str, bytes]:
    return {
        "main_hook_bl_bytes": thumb_bl_bytes(
            rom_base + MAIN_HOOK_OFFSET, hook_targets["main_hook_target"]
        ),
        "boss_hook_bl_bytes": thumb_bl_bytes(
            rom_base + BOSS_COLLECT_SHARD_CALL_OFFSET,
            hook_targets["boss_hook_target"],
        ),
        "minor_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + MINOR_CHEST_COLLECT_CALL_OFFSET,
            hook_targets["minor_chest_hook_target"],
        ),
        "minor_chest_reward_popup_hook_bl_bytes": thumb_bl_bytes(
            rom_base + MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET,
            hook_targets["minor_chest_reward_popup_hook_target"],
        ),
        "big_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + BIG_CHEST_COLLECT_CALL_OFFSET,
            hook_targets["big_chest_hook_target"],
        ),
        "vitality_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + VITALITY_CHEST_COLLECT_CALL_OFFSET,
            hook_targets["vitality_chest_hook_target"],
        ),
        "spray_paint_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET,
            hook_targets["spray_paint_chest_hook_target"],
        ),
        "sound_player_chest_hook_bl_bytes": thumb_bl_bytes(
            rom_base + SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET,
            hook_targets["sound_player_chest_hook_target"],
        ),
        "hub_switch_hook_bl_bytes": thumb_bl_bytes(
            rom_base + BIG_SWITCH_UNLOCK_CALL_OFFSET,
            hook_targets["hub_switch_hook_target"],
        ),
        "hub_switch_init_state_hook_bl_bytes": thumb_bl_bytes(
            rom_base + BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET,
            hook_targets["hub_switch_init_state_hook_target"],
        ),
        "small_switch_effect_hook_bl_bytes": thumb_bl_bytes(
            rom_base + SMALL_SWITCH_EFFECT_CALL_OFFSET,
            hook_targets["small_switch_effect_hook_target"],
        ),
        "automatic_transition_guard_bytes": build_automatic_transition_guard_bytes(
            hook_targets["automatic_transition_guard_target"],
            rom_base=rom_base,
        ),
    }


def load_rom_and_validate(in_path: str) -> tuple[bytearray, bool]:
    try:
        with open(in_path, "rb") as f:
            rom = bytearray(f.read())
    except FileNotFoundError as e:
        raise SystemExit(f"Error: input ROM not found: {in_path}") from e

    warning = get_rom_size_warning(len(rom))
    if warning is not None:
        print(warning)
    return rom, warning is None


def validate_hub_unlock_callback_table(rom: bytes | bytearray) -> None:
    start = HUB_UNLOCK_CALLBACK_TABLE_OFFSET
    expected = b"".join(value.to_bytes(4, "little") for value in HUB_UNLOCK_CALLBACKS)
    if bytes(rom[start:start + len(expected)]) != expected:
        raise SystemExit("Unexpected Hub unlock callback table; refusing to patch")


def validate_candy_room_table(rom: bytes | bytearray) -> None:
    expected = b"".join(room.to_bytes(2, "little") for room in
                        (999, 324, 710, 417, 822, 219, 516, 738, 129))
    if rom[0x35105C:0x35106E] != expected:
        raise SystemExit("Error: unverified native Candy exclusion room table")


def validate_receipt_sound_native_contract(rom: bytes | bytearray) -> None:
    """Confirm the callable US Thumb entry and three retail mixer assignments."""
    start = NATIVE_RECEIPT_START_OFFSET
    signature = NATIVE_RECEIPT_START_SIGNATURE
    if rom[start:start + len(signature)] != signature:
        raise SystemExit("Unexpected native m4aSongNumStart signature")
    for song, player in NATIVE_RECEIPT_SONG_PLAYERS:
        offset = NATIVE_RECEIPT_SONG_TABLE_OFFSET + song * 8 + 4
        if rom[offset:offset + 4] != struct.pack("<HH", player, player):
            raise SystemExit(f"Unexpected native receipt song player for {song:#x}")


def validate_rom_callsite_instructions(rom: bytes | bytearray) -> dict[str, bytes]:
    validate_hub_unlock_callback_table(rom)
    original_boss_hook = validate_thumb_bl_callsite(
        rom, BOSS_COLLECT_SHARD_CALL_OFFSET, "boss shard"
    )
    original_minor_chest_hook = validate_thumb_bl_callsite(
        rom, MINOR_CHEST_COLLECT_CALL_OFFSET, "minor chest"
    )
    original_minor_chest_reward_popup_hook = validate_expected_instruction_sequence(
        rom,
        MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET,
        MINOR_CHEST_REWARD_POPUP_EXPECTED_BYTES,
        "minor chest reward popup",
    )
    original_big_chest_hook = validate_thumb_bl_callsite(
        rom, BIG_CHEST_COLLECT_CALL_OFFSET, "big chest"
    )
    original_vitality_hook = validate_thumb_bl_callsite(
        rom, VITALITY_CHEST_COLLECT_CALL_OFFSET, "vitality chest"
    )
    original_spray_paint_hook = validate_thumb_bl_callsite(
        rom, SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET, "spray paint chest"
    )
    original_sound_player_hook = validate_thumb_bl_callsite(
        rom,
        SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET,
        "sound player/music-sheet chest",
    )
    original_hub_switch_hook = validate_thumb_bl_callsite(
        rom, BIG_SWITCH_UNLOCK_CALL_OFFSET, "hub switch unlock"
    )
    original_hub_switch_init_state_hook = validate_thumb_bl_callsite_target(
        rom,
        BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET,
        "hub switch initialization state lookup",
        ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR,
    )
    original_door_to_hub_init_state_lookup = validate_thumb_bl_callsite_target(
        rom,
        DOOR_TO_HUB_INIT_STATE_LOOKUP_CALL_OFFSET,
        "door-to-hub initialization state lookup",
        ORIGINAL_WORLD_PROPS_ENTRY_FN_ADDR,
    )
    original_small_switch_effect_hook = validate_thumb_bl_callsite(
        rom, SMALL_SWITCH_EFFECT_CALL_OFFSET, "lever small-switch effect dispatch"
    )
    original_automatic_transition_guard = validate_exact_rom_bytes(
        rom,
        AUTOMATIC_TRANSITION_GUARD_OFFSET,
        AUTOMATIC_TRANSITION_GUARD_ORIGINAL,
        "Area Key automatic-transition guard",
    )
    original_starting_color_hooks = [
        validate_thumb_bl_callsite_target(
            rom,
            offset,
            "single-player game start",
            ORIGINAL_START_GAME_FN_ADDR,
        )
        for offset in STARTING_COLOR_START_GAME_CALL_OFFSETS
    ]

    print("Validated hook callsite instruction sequences:")
    print(f"  boss shard @ {BOSS_COLLECT_SHARD_CALL_OFFSET:#x}: {original_boss_hook.hex(' ')}")
    print(f"  minor chest @ {MINOR_CHEST_COLLECT_CALL_OFFSET:#x}: {original_minor_chest_hook.hex(' ')}")
    print(
        f"  minor chest reward popup @ {MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET:#x}: "
        f"{original_minor_chest_reward_popup_hook.hex(' ')}"
    )
    print(f"  big chest @ {BIG_CHEST_COLLECT_CALL_OFFSET:#x}: {original_big_chest_hook.hex(' ')}")
    print(f"  vitality chest @ {VITALITY_CHEST_COLLECT_CALL_OFFSET:#x}: {original_vitality_hook.hex(' ')}")
    print(f"  spray paint chest @ {SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET:#x}: {original_spray_paint_hook.hex(' ')}")
    print(
        f"  sound player/music-sheet chest @ {SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET:#x}: "
        f"{original_sound_player_hook.hex(' ')}"
    )
    print(f"  hub switch unlock @ {BIG_SWITCH_UNLOCK_CALL_OFFSET:#x}: {original_hub_switch_hook.hex(' ')}")
    print(
        "  hub switch initialization state lookup @ "
        f"{BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET:#x}: "
        f"{original_hub_switch_init_state_hook.hex(' ')}"
    )
    print(
        "  door-to-hub initialization state lookup (left native) @ "
        f"{DOOR_TO_HUB_INIT_STATE_LOOKUP_CALL_OFFSET:#x}: "
        f"{original_door_to_hub_init_state_lookup.hex(' ')}"
    )
    print(
        f"  lever small-switch effect @ {SMALL_SWITCH_EFFECT_CALL_OFFSET:#x}: "
        f"{original_small_switch_effect_hook.hex(' ')}"
    )
    print(
        f"  Area Key automatic-transition guard @ {AUTOMATIC_TRANSITION_GUARD_OFFSET:#x}: "
        f"{original_automatic_transition_guard.hex(' ')}"
    )
    for offset, opcode in zip(STARTING_COLOR_START_GAME_CALL_OFFSETS, original_starting_color_hooks):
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
) -> list[int]:
    """Discover one retail call family and fail closed on missing/extra hooks."""
    callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        {target_addr, target_addr | 1},
        rom_base=rom_base,
        scan_start=0xC0,
        scan_end=min(PAYLOAD_OFFSET, len(rom) - 3),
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
) -> tuple[list[int], list[int], list[int], list[int]]:
    special_door_state_callsites = discover_required_callsites(
        rom,
        rom_base,
        ORIGINAL_SPECIAL_DOOR_STATE_FN_ADDR,
        EXPECTED_SPECIAL_DOOR_STATE_CALLSITES,
        "special-door visual-state",
    )
    button_transition_callsites = discover_required_callsites(
        rom,
        rom_base,
        ORIGINAL_BUTTON_SPECIAL_TRANSITION_FN_ADDR,
        EXPECTED_BUTTON_SPECIAL_TRANSITION_CALLSITES,
        "button special-transition",
    )
    explicit_transition_callsites = discover_required_callsites(
        rom,
        rom_base,
        ORIGINAL_EXPLICIT_ROOM_TRANSITION_FN_ADDR,
        EXPECTED_EXPLICIT_ROOM_TRANSITION_CALLSITES,
        "explicit room-transition",
    )
    warp_star_transition_callsites = discover_required_callsites(
        rom,
        rom_base,
        ORIGINAL_WARP_STAR_TRANSITION_FN_ADDR,
        EXPECTED_WARP_STAR_TRANSITION_CALLSITES,
        "warp-star transition",
    )
    return (
        special_door_state_callsites,
        button_transition_callsites,
        explicit_transition_callsites,
        warp_star_transition_callsites,
    )


def discover_mirror_shard_callback_pointers(rom: bytes | bytearray) -> list[int]:
    """Find all retail callback literals that route into the Mirror Shard gate."""
    pointers = [
        offset for offset in range(0, len(rom) - 3, 4)
        if bytes(rom[offset:offset + 4]) == MIRROR_SHARD_CALLBACK_POINTER_ORIGINAL
    ]
    if len(pointers) != EXPECTED_MIRROR_SHARD_CALLBACK_POINTERS:
        raise SystemExit(
            "Error: expected exactly "
            f"{EXPECTED_MIRROR_SHARD_CALLBACK_POINTERS} Mirror Shard callback pointers, "
            f"found {len(pointers)} at {', '.join(hex(offset) for offset in pointers) or '<none>'}. "
            "Refusing to patch an unknown ROM revision."
        )
    return pointers


def discover_cannon_board_callsites(rom: bytes | bytearray, rom_base: int) -> list[int]:
    """Discover the four pre-boarding eligibility calls inside the cannon task."""
    candidates = discover_thumb_bl_callsites_to_targets(
        rom,
        {ORIGINAL_CANNON_BOARD_HELPER_ADDR, ORIGINAL_CANNON_BOARD_HELPER_ADDR | 1},
        rom_base=rom_base,
        scan_start=0xC0,
        scan_end=min(PAYLOAD_OFFSET, len(rom) - 3),
    )
    callsites = [
        offset for offset in candidates
        if CANNON_BOARD_ROUTINE_START <= rom_base + offset < CANNON_BOARD_ROUTINE_END
    ]
    if len(callsites) != EXPECTED_CANNON_BOARD_CALLSITES:
        raise SystemExit(
            "Error: expected exactly "
            f"{EXPECTED_CANNON_BOARD_CALLSITES} cannon pre-boarding callsites in "
            f"0x{CANNON_BOARD_ROUTINE_START:08X}..0x{CANNON_BOARD_ROUTINE_END:08X}, "
            f"found {len(callsites)} at {', '.join(hex(offset) for offset in callsites) or '<none>'}."
        )
    return callsites


def discover_runtime_callsites(
    rom: bytes | bytearray, rom_base: int, hook_targets: dict[str, int]
) -> tuple[dict[int, bytes], list[int], list[int]]:
    _GBA_ROM_CODE_START = 0xC0
    scan_end = min(PAYLOAD_OFFSET, len(rom) - 3)

    boss_already_owned_target_candidates = {
        ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR,
        ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR | 1,
    }
    boss_already_owned_callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        boss_already_owned_target_candidates,
        rom_base=rom_base,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=scan_end,
    )
    if len(boss_already_owned_callsites) != EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES:
        if scan_end == PAYLOAD_OFFSET:
            raise SystemExit(
                "Error: expected exactly "
                f"{EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES} callsites to "
                f"0x{ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR:08X}, "
                f"found {len(boss_already_owned_callsites)} at "
                f"{', '.join(hex(x) for x in boss_already_owned_callsites)}."
            )

        print(
            "Warning: expected exactly "
            f"{EXPECTED_BOSS_ALREADY_OWNED_REWARD_CALLSITES} callsites to "
            f"0x{ORIGINAL_BOSS_ALREADY_OWNED_REWARD_FN_ADDR:08X}, "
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

    validate_minny_swallow_callsite(rom)
    validate_mini_star_callsite(rom)

    ability_transition_target_candidates = {
        ORIGINAL_ABILITY_TRANSITION_FN_ADDR,
        ORIGINAL_ABILITY_TRANSITION_FN_ADDR | 1,
    }
    ability_transition_callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        ability_transition_target_candidates,
        rom_base=rom_base,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=scan_end,
    )
    if not ability_transition_callsites:
        raise SystemExit(
            f"Error: no callsites found for ability transition function "
            f"0x{ORIGINAL_ABILITY_TRANSITION_FN_ADDR:08X}. "
            "Refusing to continue without a validated runtime reroll hook site."
        )

    ability_transition_start_target_candidates = {
        ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR,
        ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR | 1,
    }
    ability_transition_start_callsites = discover_thumb_bl_callsites_to_targets(
        rom,
        ability_transition_start_target_candidates,
        rom_base=rom_base,
        scan_start=_GBA_ROM_CODE_START,
        scan_end=scan_end,
    )
    if not ability_transition_start_callsites:
        raise SystemExit(
            f"Error: no callsites found for ability transition starter "
            f"0x{ORIGINAL_ABILITY_TRANSITION_START_FN_ADDR:08X}. "
            "Without this hook, ability statues can bypass ability locking."
        )

    return (
        boss_already_owned_hook_bl_by_offset,
        ability_transition_callsites,
        ability_transition_start_callsites,
    )


def build_runtime_regression_writes(
    rom: bytes | bytearray, hook_targets: dict[str, int], rom_base: int = 0x08000000
) -> dict[int, bytes]:
    """Validate lever/late-ability hooks before any output ROM is modified."""
    initializer = BIG_CHEST_INITIALIZER_POINTER_OFFSET
    validate_expected_instruction_sequence(
        rom, initializer, (ORIGINAL_CHEST_INITIALIZER_ADDR | 1).to_bytes(4, "little"),
        "big-chest initializer pointer",
    )
    counter_calls = discover_thumb_bl_callsites_to_targets(
        rom, {ORIGINAL_CHEST_ROOM_COUNTER_ADDR}, rom_base=rom_base,
        scan_start=CHEST_POPUP_FUNCTION_RANGE[0], scan_end=CHEST_POPUP_FUNCTION_RANGE[1],
    )
    if not 1 <= len(counter_calls) <= 3:
        raise SystemExit(
            "Error: expected 1..3 native chest-popup room-counter calls, "
            f"found {len(counter_calls)}. Refusing an unverified lever hook."
        )
    # Two stateFn assignments in sub_0805C11C and sub_0805C3B8 install the same
    # final callback. Only aligned literal words within those functions qualify.
    commit_pointer = (ORIGINAL_ABILITY_COMMIT_ADDR | 1).to_bytes(4, "little")
    start, end = ABILITY_COMMIT_INSTALLER_RANGE
    commit_refs = [offset for offset in range(start, min(end, len(rom) - 3), 4)
                   if rom[offset:offset + 4] == commit_pointer]
    if len(commit_refs) != 2:
        raise SystemExit(
            "Error: expected two final ability-state callback pointers, "
            f"found {len(commit_refs)}. Refusing an incomplete ability gate."
        )
    writes = {
        initializer: (hook_targets["chest_initializer_hook_target"] | 1).to_bytes(4, "little"),
        **{offset: thumb_bl_bytes(rom_base + offset, hook_targets["chest_popup_room_counter_hook_target"])
           for offset in counter_calls},
        **{offset: (hook_targets["ability_commit_hook_target"] | 1).to_bytes(4, "little")
           for offset in commit_refs},
    }
    print("Validated lever initializer, chest-popup wall calls, and final ability callbacks:",
          ", ".join(hex(offset) for offset in sorted(writes)))
    return writes


HEALTH_HUD_CALLSITES = (0x339B2, 0x33BF2, 0x35A62)


def build_health_hud_writes(rom: bytes | bytearray, target: int,
                            rom_base: int = 0x08000000) -> dict[int, bytes]:
    """All three USA native HUD callers; reject mismatched or already patched input."""
    writes = {}
    for offset in HEALTH_HUD_CALLSITES:
        validate_expected_instruction_sequence(
            rom, offset, thumb_bl_bytes(rom_base + offset, 0x0803518C),
            "native health HUD call",
        )
        writes[offset] = thumb_bl_bytes(rom_base + offset, target)
    return writes


TREASURE_PAINT_CALL_OFFSET = 0x14406C


def build_treasure_paint_writes(rom: bytes | bytearray, target: int,
                                rom_base: int = 0x08000000) -> dict[int, bytes]:
    """Only the USA treasure menu's owned-item A-button handler."""
    offset = TREASURE_PAINT_CALL_OFFSET
    validate_expected_instruction_sequence(
        rom, offset, thumb_bl_bytes(rom_base + offset, 0x081447E0),
        "native treasure paint selection")
    return {offset: thumb_bl_bytes(rom_base + offset, target)}


def build_initial_health_writes(rom: bytes | bytearray, target: int,
                                rom_base: int = 0x08000000) -> dict[int, bytes]:
    """Replace only the USA initializer getter and its six-HP addition."""
    offset = 0x3EB0E
    validate_expected_instruction_sequence(
        rom, offset, thumb_bl_bytes(rom_base + offset, 0x08019F0C) + b"\x06\x30",
        "native initial health getter and base",
    )
    return {offset: thumb_bl_bytes(rom_base + offset, target), offset + 4: b"\xc0\x46"}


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
    mirror_shard_callback_pointers: list[int],
    hook_targets: dict[str, int],
    rom_base: int,
) -> None:
    validate_expected_instruction_sequence(
        rom, PAYLOAD_OFFSET, bytes(PAYLOAD_LEGACY_OFFSET - PAYLOAD_OFFSET),
        "extended payload retail zero padding",
    )
    regression_writes = build_hub_teleport_writes(rom, hook_targets["hub_trap_hook_target"])
    regression_writes.update(build_battery_writes(rom, hook_targets))
    regression_writes.update(build_copy_room_context_writes(rom, hook_targets))
    regression_writes.update(build_goal_game_writes(rom, hook_targets))
    regression_writes.update(build_copy_room_native_grant_writes(rom))
    regression_writes.update(build_phone_gate_writes(
        rom, hook_targets["phone_call_extension_target"]))
    regression_writes.update(build_runtime_regression_writes(rom, hook_targets, rom_base))
    regression_writes.update(build_health_hud_writes(
        rom, hook_targets["health_hud_hook_target"], rom_base))
    regression_writes.update(build_initial_health_writes(
        rom, hook_targets["initial_health_hook_target"], rom_base))
    regression_writes.update(build_treasure_paint_writes(
        rom, hook_targets["treasure_paint_hook_target"], rom_base))
    menu_offset = 0x14380A
    validate_expected_instruction_sequence(
        rom, menu_offset, thumb_bl_bytes(rom_base + menu_offset, 0x08019F0C),
        "native collection-menu vitality getter")
    regression_writes[menu_offset] = thumb_bl_bytes(
        rom_base + menu_offset, hook_targets["vitality_menu_hook_target"])
    rom[PAYLOAD_OFFSET:PAYLOAD_OFFSET + len(payload)] = payload
    rom[UNKNOWN83_CALLBACK_POINTER_OFFSET:UNKNOWN83_CALLBACK_POINTER_OFFSET + 4] = (
        (hook_targets["unknown83_transition_hook_target"] | 1).to_bytes(4, "little")
    )
    for offset in mirror_shard_callback_pointers:
        validate_exact_rom_bytes(
            rom, offset, MIRROR_SHARD_CALLBACK_POINTER_ORIGINAL, "Mirror Shard callback pointer"
        )
        rom[offset:offset + 4] = (hook_targets["mirror_shard_transition_hook_target"] | 1).to_bytes(4, "little")
    for offset, replacement in regression_writes.items():
        rom[offset:offset + len(replacement)] = replacement

    rom[MAIN_HOOK_OFFSET:MAIN_HOOK_OFFSET + 4] = hook_bl_bytes["main_hook_bl_bytes"]
    rom[BOSS_COLLECT_SHARD_CALL_OFFSET:BOSS_COLLECT_SHARD_CALL_OFFSET + 4] = hook_bl_bytes["boss_hook_bl_bytes"]
    rom[MINOR_CHEST_COLLECT_CALL_OFFSET:MINOR_CHEST_COLLECT_CALL_OFFSET + 4] = (
        hook_bl_bytes["minor_chest_hook_bl_bytes"]
    )
    rom[
        MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET:MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET + 4
    ] = hook_bl_bytes["minor_chest_reward_popup_hook_bl_bytes"]
    rom[BIG_CHEST_COLLECT_CALL_OFFSET:BIG_CHEST_COLLECT_CALL_OFFSET + 4] = (
        hook_bl_bytes["big_chest_hook_bl_bytes"]
    )
    rom[VITALITY_CHEST_COLLECT_CALL_OFFSET:VITALITY_CHEST_COLLECT_CALL_OFFSET + 4] = (
        hook_bl_bytes["vitality_chest_hook_bl_bytes"]
    )
    rom[SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET:SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET + 4] = (
        hook_bl_bytes["spray_paint_chest_hook_bl_bytes"]
    )
    rom[SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET:SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET + 4] = (
        hook_bl_bytes["sound_player_chest_hook_bl_bytes"]
    )
    rom[BIG_SWITCH_UNLOCK_CALL_OFFSET:BIG_SWITCH_UNLOCK_CALL_OFFSET + 4] = hook_bl_bytes["hub_switch_hook_bl_bytes"]
    rom[BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET:BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET + 4] = (
        hook_bl_bytes["hub_switch_init_state_hook_bl_bytes"]
    )
    rom[SMALL_SWITCH_EFFECT_CALL_OFFSET:SMALL_SWITCH_EFFECT_CALL_OFFSET + 4] = (
        hook_bl_bytes["small_switch_effect_hook_bl_bytes"]
    )
    rom[
        AUTOMATIC_TRANSITION_GUARD_OFFSET:
        AUTOMATIC_TRANSITION_GUARD_OFFSET + len(AUTOMATIC_TRANSITION_GUARD_ORIGINAL)
    ] = hook_bl_bytes["automatic_transition_guard_bytes"]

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
    for offset in STARTING_COLOR_START_GAME_CALL_OFFSETS:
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
    mirror_shard_callback_pointers: list[int],
) -> None:
    print("Intermediary patched ROM written:", INTERMEDIARY_ROM)
    print("Payload inserted at file offset:", hex(PAYLOAD_OFFSET))
    print(
        "Main hook patched at file offset:",
        hex(MAIN_HOOK_OFFSET),
        "with bytes:",
        hook_bl_bytes["main_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["main_hook_target"]),
    )
    print(
        "Boss shard call patched at file offset:",
        hex(BOSS_COLLECT_SHARD_CALL_OFFSET),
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
        hex(MINOR_CHEST_COLLECT_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["minor_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["minor_chest_hook_target"]),
    )
    print(
        "Minor chest reward popup patched at file offset:",
        hex(MINOR_CHEST_REWARD_POPUP_HOOK_OFFSET),
        "with bytes:",
        hook_bl_bytes["minor_chest_reward_popup_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["minor_chest_reward_popup_hook_target"]),
    )
    print(
        "Big chest call patched at file offset:",
        hex(BIG_CHEST_COLLECT_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["big_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["big_chest_hook_target"]),
    )
    print(
        "Vitality chest call patched at file offset:",
        hex(VITALITY_CHEST_COLLECT_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["vitality_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["vitality_chest_hook_target"]),
    )
    print(
        "Spray Paint chest call patched at file offset:",
        hex(SPRAY_PAINT_CHEST_COLLECT_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["spray_paint_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["spray_paint_chest_hook_target"]),
    )
    print(
        "Sound Player/Music Sheet chest call patched at file offset:",
        hex(SOUND_PLAYER_CHEST_COLLECT_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["sound_player_chest_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["sound_player_chest_hook_target"]),
    )
    print(
        "Hub switch unlock call patched at file offset:",
        hex(BIG_SWITCH_UNLOCK_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["hub_switch_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["hub_switch_hook_target"]),
    )
    print(
        "Hub switch initialization state lookup patched at file offset:",
        hex(BIG_SWITCH_INIT_STATE_LOOKUP_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["hub_switch_init_state_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["hub_switch_init_state_hook_target"]),
    )
    print(
        "Lever small-switch effect call patched at file offset:",
        hex(SMALL_SWITCH_EFFECT_CALL_OFFSET),
        "with bytes:",
        hook_bl_bytes["small_switch_effect_hook_bl_bytes"].hex(" "),
        "target=",
        hex(hook_targets["small_switch_effect_hook_target"]),
    )
    print(
        "Area Key automatic-transition guard patched at file offset:",
        hex(AUTOMATIC_TRANSITION_GUARD_OFFSET),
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
        "Area Key Unknown 83 transport callback patched at:",
        hex(UNKNOWN83_CALLBACK_POINTER_OFFSET),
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
        ", ".join(hex(offset) for offset in STARTING_COLOR_START_GAME_CALL_OFFSETS),
        "target=",
        hex(hook_targets["starting_color_start_game_hook_target"]),
    )


# USA animation 0x294/6: static frame 32 has four wood pieces, then two
# mirror pieces. Copy metadata only; graphics/palette remain in the user's ROM.
HUB_BOARD_TABLE_SIZE = 776
HUB_BOARD_MARKER = b"APBRD01\0"
HUB_BOARD_ANIM_POINTER = 0x448FC4
HUB_BOARD_ATTR_POINTER = 0x479414
HUB_BOARD_NATIVE_VARIANTS = 0x41E494
HUB_BOARD_NATIVE_ATTRS = 0x46A744
HUB_BOARD_NATIVE_SCRIPT = 0x41E348
HUB_BOARD_FRAME = 32
HUB_BOARD_SCRIPT = struct.pack("<9I", 0xFFFFFFFE, 0xAF, 16,
                               0xFFFFFFFF, 0xA8E2, 0x100, 1, 32, 0xFFFFFFFC)
HUB_BOARD_FRAME_ATTRS = struct.pack("<6H", 137, 6, 0, 0, 0, 0)
HUB_BOARD_OAM_OFFSET = 0x4A108C + 137 * 6
HUB_BOARD_OAM = struct.pack("<18H",
    0x00F9, 0x0004, 0x003F, 0x80E9, 0x0004, 0x003D,
    0x40F9, 0x01F4, 0x003B, 0x00E9, 0x41F4, 0x0037,
    0x00E8, 0x41F8, 0x00F0, 0x40F8, 0x01F8, 0x00F4)


def build_hub_board_sprite_writes(rom: bytes | bytearray, address: int,
                                  reserved: bytes) -> dict[int, bytes]:
    """Add variant 11/frame 56 without changing any native frame or tile."""
    if (address & 3 or not 0x09000008 <= address
            or address + HUB_BOARD_TABLE_SIZE > 0x0900FFD4):
        raise SystemExit("Hub board metadata is outside the reserved extension")
    if reserved != HUB_BOARD_MARKER + bytes(HUB_BOARD_TABLE_SIZE - 8):
        raise SystemExit("Hub board metadata reservation mismatch")
    contracts = {
        HUB_BOARD_ANIM_POINTER: struct.pack("<I", 0x0841E494),
        HUB_BOARD_ATTR_POINTER: struct.pack("<I", 0x0846A744),
        HUB_BOARD_NATIVE_VARIANTS + 6 * 4: struct.pack("<I", 0x0841E348),
        HUB_BOARD_NATIVE_SCRIPT: HUB_BOARD_SCRIPT,
        HUB_BOARD_NATIVE_ATTRS + HUB_BOARD_FRAME * 12: HUB_BOARD_FRAME_ATTRS,
        HUB_BOARD_OAM_OFFSET: HUB_BOARD_OAM,
    }
    for offset, expected in contracts.items():
        if rom[offset:offset + len(expected)] != expected:
            raise SystemExit(f"Unexpected native hub board sprite contract at {offset:#x}")
    script = bytearray(HUB_BOARD_SCRIPT)
    struct.pack_into("<I", script, 28, 56)
    variants = bytes(rom[HUB_BOARD_NATIVE_VARIANTS:HUB_BOARD_NATIVE_VARIANTS + 44])
    attrs = bytes(rom[HUB_BOARD_NATIVE_ATTRS:HUB_BOARD_NATIVE_ATTRS + 672])
    wood = bytearray(HUB_BOARD_FRAME_ATTRS)
    struct.pack_into("<H", wood, 2, 4)
    metadata = (HUB_BOARD_MARKER + script + variants + struct.pack("<I", address + 8)
                + attrs + wood)
    assert len(metadata) == HUB_BOARD_TABLE_SIZE
    return {address - 0x08000000: metadata,
            HUB_BOARD_ANIM_POINTER: struct.pack("<I", address + 44),
            HUB_BOARD_ATTR_POINTER: struct.pack("<I", address + 92)}


WORLD_STATUE_HOOK_GROUPS = (
    ("ap_init_world_statue_sprite_entry", 0x0809F3E0, (0x0AA4B0,)),
    ("ap_init_world_statue_grant_entry", 0x080AA4EC, (0x0AA4CE,)),
    ("ap_reload_world_statue_sprite_entry", 0x0809A630, (0x099E42,)),
    ("ap_update_reward_or_statue_sprite_entry", 0x08155128, (0x09A884, 0x09A8B0, 0x09D868)),
    ("ap_draw_reward_or_statue_sprite_entry", 0x0815604C, (0x09A97E, 0x09D8B8)),
)


def build_world_statue_hooks(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    # Cover construction, residency reload, and both ordinary and paused rendering.
    writes: dict[int, bytes] = {}
    for name, original, offsets in WORLD_STATUE_HOOK_GROUPS:
        for callsite in offsets:
            address = 0x08000000 + callsite
            if rom[callsite:callsite + 4] != thumb_bl_bytes(address, original):
                raise SystemExit("Unexpected native world statue call; refusing to patch")
            writes[callsite] = thumb_bl_bytes(address, targets[name])
    return writes


def build_chest_reward_art_hook(rom: bytes | bytearray, target: int) -> dict[int, bytes]:
    """Reject other popup/graphics ABIs before changing the rendering call."""
    for offset, expected, label in (
        (CHEST_REWARD_ART_CALLSITE, thumb_bl_bytes(0x08000000 + CHEST_REWARD_ART_CALLSITE,
                                                  CHEST_REWARD_ART_NATIVE_FUNCTION), "constructor"),
        (CHEST_REWARD_ART_NATIVE_SCRIPT, CHEST_REWARD_ART_NATIVE_SCRIPT_DATA, "tile script"),
        *((offset, script, "consumable tile script") for offset, script in CHEST_REWARD_ART_CONSUMABLE_SCRIPTS),
        (CHEST_REWARD_ART_NATIVE_PALETTE, struct.pack("<16H", *CHEST_REWARD_ART_NATIVE_PALETTE_DATA), "palette"),
    ):
        if rom[offset:offset + len(expected)] != expected:
            raise SystemExit(f"Unexpected native chest reward art {label}; refusing to patch")
    return {CHEST_REWARD_ART_CALLSITE: thumb_bl_bytes(0x08000000 + CHEST_REWARD_ART_CALLSITE, target)}


def build_big_switch_reward_art_hook(rom: bytes | bytearray, target: int) -> dict[int, bytes]:
    callsite = BIG_SWITCH_REWARD_ART_CALLSITE
    expected = thumb_bl_bytes(0x08000000 + callsite, BIG_SWITCH_REWARD_ART_NATIVE_FUNCTION)
    if rom[callsite:callsite + len(expected)] != expected:
        raise SystemExit("Unexpected native Big Switch reward art dispatch; refusing to patch")
    return {callsite: thumb_bl_bytes(0x08000000 + callsite, target)}


def build_room_visit_reward_art_hook(rom: bytes | bytearray, target: int) -> dict[int, bytes]:
    callsite = ROOM_VISIT_REWARD_ART_CALLSITE
    expected = thumb_bl_bytes(0x08000000 + callsite, ROOM_VISIT_REWARD_ART_NATIVE_FUNCTION)
    if rom[callsite:callsite + len(expected)] != expected:
        raise SystemExit("Unexpected native room visit reward art dispatch; refusing to patch")
    return {callsite: thumb_bl_bytes(0x08000000 + callsite, target)}


def build_boss_shard_art_hooks(rom: bytes | bytearray, targets: dict[str, int]) -> dict[int, bytes]:
    offset = BOSS_SHARD_NATIVE_SCRIPT_OFFSET
    if rom[offset:offset + len(BOSS_SHARD_NATIVE_SCRIPT)] != BOSS_SHARD_NATIVE_SCRIPT:
        raise SystemExit("Unexpected native boss shard animation script; refusing to patch")
    writes: dict[int, bytes] = {}
    for name, original, offsets in BOSS_SHARD_ART_HOOK_GROUPS:
        for callsite in offsets:
            address = 0x08000000 + callsite
            expected = thumb_bl_bytes(address, original)
            if rom[callsite:callsite + len(expected)] != expected:
                raise SystemExit("Unexpected native boss shard render call; refusing to patch")
            writes[callsite] = thumb_bl_bytes(address, targets[name])
    return writes


def build_collectible_art_extension(rom: bytes | bytearray, extension: bytes) -> dict[int, bytes]:
    spec = importlib.util.spec_from_file_location(
        "kirby_collectible_art", Path(__file__).with_name("collectible_art.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {module.OFFSET: module.build_collectible_art_table(rom, extension),
            module.SHARD_ANIM_OFFSET: module.build_shard_animation(rom, extension),
            module.AREA_KEY_ART_OFFSET: module.build_area_key_art_table(extension)}


CUSTOM_STATUE_ART_OFFSET = 0x100C600
CUSTOM_STATUE_ART_MARKER = b"APSTA01\0"


def build_custom_statue_art_extension(extension: bytes) -> dict[int, bytes]:
    table = Path(__file__).with_name("custom_statue_art.bin").read_bytes()
    if len(table) != len(CUSTOM_STATUE_ART_MARKER) + 7 * 128 or not table.startswith(CUSTOM_STATUE_ART_MARKER):
        raise SystemExit("Invalid custom statue sprite table")
    offset = CUSTOM_STATUE_ART_OFFSET - 0x1000000
    end = offset + len(table)
    if end > 0xD000 or len(extension) < end or any(extension[offset:end]):
        raise SystemExit("Missing empty custom statue art reservation")
    return {CUSTOM_STATUE_ART_OFFSET: table}


STARTING_MIRROR_OBJECT_MARKER = b"APMIR01\0"
STARTING_MIRROR_OBJECT_SIZE = 524
CENTRAL_OBJECT_LIST_INFO = 0x8B4CC0
CENTRAL_NATIVE_TEMPLATES = 0x8B4AD8
CENTRAL_NATIVE_PRELOAD = 0x8B4CB8
CENTRAL_TEMPLATE_SIZE = 0x24
CENTRAL_NATIVE_TEMPLATE_COUNT = 13


def build_starting_mirror_object_writes(rom: bytes | bytearray, address: int,
                                       reserved: bytes) -> dict[int, bytes]:
    """Attach an AreaDoor decoration to the verified native Central warp tile."""
    if (address & 3 or not 0x09000028 <= address
            or address + STARTING_MIRROR_OBJECT_SIZE > 0x0900FFC0):
        raise SystemExit("Starting Mirror object metadata is outside its reserved extension")
    if reserved != STARTING_MIRROR_OBJECT_MARKER + bytes(STARTING_MIRROR_OBJECT_SIZE - 8):
        raise SystemExit("Starting Mirror object reservation mismatch")
    base = 0x08000000
    if rom[CENTRAL_OBJECT_LIST_INFO:CENTRAL_OBJECT_LIST_INFO + 8] != struct.pack(
        "<II", base + CENTRAL_NATIVE_TEMPLATES, base + CENTRAL_NATIVE_PRELOAD,
    ):
        raise SystemExit("Unexpected Central Circle object-list pointers")
    if rom[CENTRAL_NATIVE_PRELOAD:CENTRAL_NATIVE_PRELOAD + 5] != bytes((0x65, 0x8C, 0x8E, 0x98, 0xFF)):
        raise SystemExit("Unexpected Central Circle object sprite preload list")
    length = CENTRAL_NATIVE_TEMPLATE_COUNT * CENTRAL_TEMPLATE_SIZE
    templates = rom[CENTRAL_NATIVE_TEMPLATES:CENTRAL_NATIVE_TEMPLATES + length]
    if (not all(record[0] == 1 and record[1] == CENTRAL_TEMPLATE_SIZE
                and record[3] == i for i, record in enumerate(
                    templates[j:j + CENTRAL_TEMPLATE_SIZE] for j in range(0, length, CENTRAL_TEMPLATE_SIZE)))
            or rom[CENTRAL_NATIVE_TEMPLATES + length:CENTRAL_NATIVE_TEMPLATES + length + 2] != b"\0\0"):
        raise SystemExit("Unexpected Central Circle native object template list")
    # OBJ_AREA_DOOR at the center of tile X=19, with foot Y=15. Native
    # decoration reads (Y - 0xFFF) in tile units, selecting the 801->101
    # trigger at (19, 14), not any of the nine nearby Hub Mirror objects.
    door = bytearray(CENTRAL_TEMPLATE_SIZE)
    door[:6] = bytes((1, CENTRAL_TEMPLATE_SIZE, 0, CENTRAL_NATIVE_TEMPLATE_COUNT, 0, 1))
    struct.pack_into("<hh", door, 6, 312, 240)
    door[10:14] = bytes((0xFF, 0xFF, 0x99, 0xFF))
    object_list = templates + door + rom[CENTRAL_NATIVE_TEMPLATES + length:CENTRAL_NATIVE_PRELOAD]
    preload = bytes((0x65, 0x8C, 0x8E, 0x98, 0x99, 0xFF, 0, 0))
    assert len(object_list + preload) == STARTING_MIRROR_OBJECT_SIZE
    return {
        address - base: object_list + preload,
        CENTRAL_OBJECT_LIST_INFO: struct.pack("<II", address, address + len(object_list)),
    }


def apply_candy912_fuse_hook(rom: bytearray, target: int) -> None:
    offset = BOMB_ATTACK_CHAIN_CALL_OFFSET
    callsite = 0x08000000 + offset
    validate_expected_instruction_sequence(
        rom, offset, thumb_bl_bytes(callsite, ORIGINAL_BOMB_CHAIN_ADDR), "Bomb Block attack chain",
    )
    rom[offset:offset + 4] = thumb_bl_bytes(callsite, target)


# Issue #1132 (Retain Ability on Hit): exact USA-ROM sites for the 7 inlined
# damage/knockback ability-drop guards, 3 UFO recovery prologue guards, and
# 3 missing hurt-body animation slots (Sword/Master, Hammer, Parasol).
RETAIN_ABILITY_DAMAGE_SITES = (
    (0x04A9C4, "3a 49 70 18 02 78", "30 1c", "standard/elemental damage ability drop"),
    (0x04AFE0, "62 49 70 18 02 78", "30 1c", "banana-slip ability drop"),
    (0x04D6E8, "5a 49 60 18 02 78", "20 1c", "water-geyser landing ability drop"),
    (0x04DC98, "3c 49 70 18 02 78", "30 1c", "hazard-tile ability drop"),
    (0x04EAA4, "56 49 60 18 02 78", "20 1c", "grab-throw ability drop"),
    (0x04EE50, "56 49 60 18 02 78", "20 1c", "grab-splat ability drop"),
    (0x04F528, "5e 49 60 18 02 78", "20 1c", "grab-slam tumble ability drop"),
)

RETAIN_ABILITY_PROLOGUE_HOOKS = (
    (0x059810, "10 b5 81 b0 04 1c 62 30", "ap_retain_water_entry", "UFO water-entry guard"),
    (0x04CE74, "30 b5 04 1c a0 6d 02 21", "ap_retain_recovery_hop_entry", "UFO recovery-hop guard"),
    (0x06A798, "10 b5 81 b0 04 1c 00 22", "ap_retain_ufo_hover_entry", "UFO hover palette guard"),
)

RETAIN_ABILITY_HURT_ANIM_FIXES = (
    (0x34CA48, "Sword/Master hurt body animation slot"),
    (0x34CC30, "Hammer hurt body animation slot"),
    (0x34CDE4, "Parasol hurt body animation slot"),
)
RETAIN_ABILITY_HURT_ANIM_ORIGINAL = bytes(4)
RETAIN_ABILITY_HURT_ANIM_REPLACEMENT = bytes.fromhex("0a 00 01 00")


def build_retain_ability_writes(
    rom: bytes | bytearray,
    damage_target: int,
    prologue_targets: dict[str, int],
) -> dict[int, bytes]:
    """Validate and build all ROM writes for Retain Ability on Hit."""
    writes: dict[int, bytes] = {}
    if not 0x0815DB00 <= (damage_target & ~1) < 0x0815F688:
        raise SystemExit("Retain Ability damage trampoline is outside the base payload window")
    for offset, expected_hex, mov_kirby_hex, label in RETAIN_ABILITY_DAMAGE_SITES:
        validate_expected_instruction_sequence(rom, offset, bytes.fromhex(expected_hex), label)
        writes[offset] = bytes.fromhex(mov_kirby_hex) + thumb_bl_bytes(0x08000000 + offset + 2, damage_target)
    for offset, expected_hex, symbol, label in RETAIN_ABILITY_PROLOGUE_HOOKS:
        validate_expected_instruction_sequence(rom, offset, bytes.fromhex(expected_hex), label)
        target = prologue_targets[symbol]
        if not 0x09000000 <= (target & ~1) < 0x09006FF4:
            raise SystemExit(f"{symbol}: Retain Ability prologue handler outside extension code")
        writes[offset] = bytes.fromhex("00 4b 18 47") + (target | 1).to_bytes(4, "little")
    for offset, label in RETAIN_ABILITY_HURT_ANIM_FIXES:
        validate_exact_rom_bytes(rom, offset, RETAIN_ABILITY_HURT_ANIM_ORIGINAL, label)
        writes[offset] = RETAIN_ABILITY_HURT_ANIM_REPLACEMENT
    return writes


def apply_color_extension(rom: bytearray, elf_path: Path) -> None:
    # This module also supports callers that import patch_rom.py by filename.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "kirby_color_patch", Path(__file__).with_name("color_patch.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    validate_candy_room_table(rom)
    validate_receipt_sound_native_contract(rom)
    extension = elf_path.with_name("color_payload.bin").read_bytes()
    if (resolve_elf_symbol_address(elf_path, "gApReceiptCueInfo") != 0x09000020
            or extension[0x20:0x28] != b"APCUE01\0"):
        raise SystemExit("Error: missing versioned receipt cue marker")
    if (resolve_elf_symbol_address(elf_path, "gApVisitRoomArtConfig") != 0x0900FFBC
            or extension[0xFFBC:0xFFC0] != b"APR0"):
        raise SystemExit("Error: missing versioned RoomSanity reward sprite config")
    board_address = resolve_elf_symbol_address(elf_path, "gApHubBoardSpriteData")
    board_offset = board_address - 0x09000000
    board_writes = build_hub_board_sprite_writes(
        rom, board_address, extension[board_offset:board_offset + HUB_BOARD_TABLE_SIZE])
    start_address = resolve_elf_symbol_address(elf_path, "gApStartingMirrorObjectData")
    start_offset = start_address - 0x09000000
    starting_mirror_writes = build_starting_mirror_object_writes(
        rom, start_address, extension[start_offset:start_offset + STARTING_MIRROR_OBJECT_SIZE])
    if (resolve_elf_symbol_address(elf_path, "gApEnemySourceConfig") != 0x0900FFDC
            or extension[0xFFDC:0x10000] != (0x41534500).to_bytes(4, "little") + bytes(32)):
        raise SystemExit("Error: missing versioned enemy source policy config")
    if (resolve_elf_symbol_address(elf_path, "gApRetainAbilityConfig") != 0x09006FFC
            or extension[0x6FFC:0x7000] != (0x52414800).to_bytes(4, "little")):
        raise SystemExit("Error: missing versioned Retain Ability config marker")
    writes = module.build_color_extension_writes(
        rom, extension,
        resolve_elf_symbol_address(elf_path, "ap_color_sprite_palette"),
        resolve_elf_symbol_address(elf_path, "ap_color_load_bg"))
    if extension[0xEE00:0xEE1C] != b"APST01\0\0" + bytes(20):
        raise SystemExit("Error: missing versioned world statue seed config")
    statue_writes = build_world_statue_hooks(
        rom, {name: resolve_elf_symbol_address(elf_path, name) for name, _, _ in WORLD_STATUE_HOOK_GROUPS})
    spec = importlib.util.spec_from_file_location(
        "kirby_world_statue_assets", Path(__file__).with_name("world_statue_assets.py"))
    assert spec is not None and spec.loader is not None
    statue_assets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(statue_assets)
    try:
        asset_writes = statue_assets.build_statue_art_table(rom, extension)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    title_writes = build_title_badge_writes(rom, {
        symbol: resolve_elf_symbol_address(elf_path, symbol)
        for _, _, symbol in TITLE_BADGE_CALLBACKS
    })
    chest_writes = build_chest_reward_art_hook(
        rom, resolve_elf_symbol_address(elf_path, "ap_chest_reward_art_entry"))
    switch_writes = build_big_switch_reward_art_hook(
        rom, resolve_elf_symbol_address(elf_path, "ap_big_switch_reward_art_entry"))
    visit_writes = build_room_visit_reward_art_hook(
        rom, resolve_elf_symbol_address(elf_path, "ap_room_visit_reward_art_entry"))
    boss_writes = build_boss_shard_art_hooks(
        rom, {name: resolve_elf_symbol_address(elf_path, name) for name, _, _ in BOSS_SHARD_ART_HOOK_GROUPS})
    if any(boss_writes[offset] != statue_writes[offset] for offset in boss_writes.keys() & statue_writes.keys()):
        raise SystemExit("Native object reward and statue hooks disagree at a shared render call")
    collectible_writes = build_collectible_art_extension(rom, extension)
    # Both sprite paths use the same remapped native frames. Guard that shared
    # ABI before writing exactly one copy of the larger collectible table.
    collectible_offset, collectible_table = next(iter(collectible_writes.items()))
    statue_offset, statue_table = next(iter(asset_writes.items()))
    start = statue_offset - collectible_offset
    if start < 0 or collectible_table[start:start + len(statue_table)] != statue_table:
        raise SystemExit("World statue art does not match the shared collectible tile table")
    for offset, replacement in {
        **writes, **board_writes, **chest_writes, **switch_writes, **visit_writes, **boss_writes,
        **collectible_writes, **build_custom_statue_art_extension(extension),
        **starting_mirror_writes, **statue_writes, **title_writes,
    }.items():
        rom[offset:offset + len(replacement)] = replacement


def main() -> None:
    log_path = setup_logging()
    print(f"Logging to: {log_path}")

    args = parse_args(sys.argv)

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

    print("Base ROM path:", in_path)

    if hash_debug:
        hash_debug_report(in_path, source_type)

    if os.path.basename(in_path).lower() != "kirby.gba":
        print(f"Note: You specified input ROM '{in_path}'.")
        print("      Your canonical clean ROM is 'kirby.gba'.")
        print("      For consistency, consider using a file named 'kirby.gba' as the clean base.")

    try:
        run_make()

        payload, payload_elf_path = load_payload_and_validate()
        hook_targets = resolve_payload_hook_targets(payload_elf_path)

        rom_base = 0x08000000
        payload_rom_start = rom_base + PAYLOAD_OFFSET
        payload_rom_end = payload_rom_start + len(payload)
        validate_payload_targets(hook_targets, payload_rom_start, payload_rom_end)
        hook_targets["phone_call_extension_target"] = resolve_elf_symbol_address(
            payload_elf_path, "ap_phone_call_entry")

        hook_bl_bytes = build_payload_hook_bl_bytes(hook_targets, rom_base)

        rom, _ = load_rom_and_validate(in_path)
        validate_rom_callsite_instructions(rom)
        validate_area_key_native_area_contract(rom)
        validate_wind_chute_routes(rom)

        (
            special_door_state_callsites,
            button_transition_callsites,
            explicit_transition_callsites,
            warp_star_transition_callsites,
        ) = discover_area_key_callsites(rom, rom_base)
        mirror_shard_callback_pointers = discover_mirror_shard_callback_pointers(rom)
        cannon_board_callsites = discover_cannon_board_callsites(rom, rom_base)
        validate_exact_rom_bytes(
            rom,
            UNKNOWN83_CALLBACK_POINTER_OFFSET,
            UNKNOWN83_CALLBACK_POINTER_ORIGINAL,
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
        )

        area_object_symbols = (
            "ap_area_spawn_level_entry", "ap_area_spawn_strip_entry", "ap_area_door_decoration_entry",
            "ap_area_warp_star_main", "ap_area_mirror_main", "ap_area_spawn_main", "ap_area_hub_mirror_main",
        )
        selector_writes = build_file_selector_writes(rom, hook_targets["file_selector_draw_target"])
        area_object_writes = build_area_object_writes(rom, {
            name: resolve_elf_symbol_address(payload_elf_path, name) for name in area_object_symbols
        })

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
            mirror_shard_callback_pointers,
            hook_targets,
            rom_base,
        )

        for offset, data in (area_object_writes | selector_writes).items():
            rom[offset:offset + len(data)] = data
        apply_candy912_fuse_hook(rom, resolve_elf_symbol_address(payload_elf_path, "ap_candy912_bomb_chain"))
        retain_writes = build_retain_ability_writes(
            rom,
            resolve_elf_symbol_address(payload_elf_path, "ap_retain_ability_damage_entry"),
            {symbol: resolve_elf_symbol_address(payload_elf_path, symbol)
             for _, _, symbol, _ in RETAIN_ABILITY_PROLOGUE_HOOKS},
        )
        for offset, data in retain_writes.items():
            rom[offset:offset + len(data)] = data
        apply_color_extension(rom, payload_elf_path)

        with open(INTERMEDIARY_ROM, "wb") as f:
            f.write(rom)

        if hash_debug:
            try:
                patched_md5 = md5_file(INTERMEDIARY_ROM)
                print("")
                print("=== HASH DEBUG (PATCHED ROM OUTPUT) ===")
                print(f"Computed MD5 (expected base ROM):               {load_expected_rom_md5_from_rom_py()}")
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
            mirror_shard_callback_pointers,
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
