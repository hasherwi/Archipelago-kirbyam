"""Synthetic native Area Key contracts shared by CI and patch tests.

This adds strict transition sentinels to an existing 16 MiB fixture; it never
builds a ROM or calls the hub fixture, avoiding recursive fixture population.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

WORLD_ROOT = Path(__file__).resolve().parents[2]
PATCH_ROM_PATH = WORLD_ROOT / "kirby_ap_payload" / "patch_rom.py"
ROM_BASE = 0x08000000
CALLSITE_START = 0x23000
NATIVE_AREA_RECORDS_START = 0x300000


def _load_patch_rom_module() -> Any:
    spec = importlib.util.spec_from_file_location("kirbyam_patch_rom_fixture", PATCH_ROM_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load patch_rom.py from {PATCH_ROM_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def populate_area_key_transition_fixture(rom: bytearray, *, profile: Any = None) -> None:
    if len(rom) != 0x1000000:
        raise ValueError("Expected a synthetic 16 MiB fixture")
    patch_rom = _load_patch_rom_module()
    active_profile = patch_rom.DEFAULT_PROFILE if profile is None else profile

    # This is an exact retail-byte precondition. Keep it strict in patch_rom.py;
    # the synthetic fixture must provide the verified bytes explicitly.
    auto_offset = active_profile.hook_int("automatic_transition_guard_offset")
    auto_original = active_profile.hook_bytes("automatic_transition_guard_expected_hex")
    rom[auto_offset:auto_offset + len(auto_original)] = auto_original

    unknown83_offset = active_profile.hook_int("unknown83_callback_pointer_offset")
    unknown83_original = active_profile.thumb_fn("unknown83_transport_update").to_bytes(4, "little")
    rom[unknown83_offset:unknown83_offset + 4] = unknown83_original

    mirror_shard_original = active_profile.thumb_fn("mirror_shard_update").to_bytes(4, "little")
    rom[0x0001C6BC:0x0001C6C0] = mirror_shard_original

    # Populate all doorsIdx values from rooms.json with native room metadata.
    # Each AP doorsIdx is represented by a unique synthetic native room ID.
    metadata_offset = NATIVE_AREA_RECORDS_START
    room_area_table_offset = active_profile.table_offset("room_area_info_offset")
    room_area_area_offset = active_profile.table_addr("room_area_info_area_offset")
    room_props_table_offset = active_profile.table_offset("room_props_offset")
    room_props_stride = active_profile.table_addr("room_props_stride")
    room_props_doors_idx_offset = active_profile.table_addr("room_props_doors_idx_offset")
    for room_id, (doors_idx, native_area) in enumerate(
        sorted(patch_rom.load_expected_native_area_by_doors_idx().items())
    ):
        record_offset = metadata_offset + room_id * 0x50
        info_address = ROM_BASE + record_offset
        table_offset = room_area_table_offset + room_id * 4
        props_offset = (
            room_props_table_offset
            + room_id * room_props_stride
            + room_props_doors_idx_offset
        )
        rom[table_offset:table_offset + 4] = info_address.to_bytes(4, "little")
        rom[record_offset + room_area_area_offset] = native_area
        rom[props_offset:props_offset + 2] = doors_idx.to_bytes(2, "little")

    def put_bl(offset: int, target: int) -> None:
        rom[offset:offset + 4] = patch_rom.thumb_bl_bytes(ROM_BASE + offset, target)

    # Exact direct call families used by Area Key discovery.
    callsite_offset = CALLSITE_START
    for count, target in (
        (
            active_profile.hook_int("expected_special_door_state_callsites"),
            active_profile.fn("special_door_visited"),
        ),
        (
            active_profile.hook_int("expected_button_special_transition_callsites"),
            active_profile.fn("button_special_transition"),
        ),
        (
            active_profile.hook_int("expected_explicit_room_transition_callsites"),
            active_profile.fn("explicit_room_transition"),
        ),
        (
            active_profile.hook_int("expected_warp_star_transition_callsites"),
            active_profile.fn("warp_star_transition"),
        ),
        (
            active_profile.hook_int("expected_cannon_launch_callsites"),
            active_profile.fn("cannon_launch"),
        ),
    ):
        for _ in range(count):
            put_bl(callsite_offset, target)
            callsite_offset += 8

    # Exact retail cannon boarding helper calls inside the cannon routine range.
    cannon_start = active_profile.hook_int("cannon_board_routine_start") - ROM_BASE
    cannon_helper = active_profile.fn("cannon_board_helper")
    for rel in (0xD6, 0x12E, 0x186, 0x1E4):
        put_bl(cannon_start + rel, cannon_helper)

    # Exact route records used by admission gating; no lane geometry is fabricated.
    evidence = json.loads((WORLD_ROOT / "test/data/area_key_transports.json").read_text())
    for entry in evidence["byte_preconditions"]:
        if "special tile transition" in entry["purpose"]:
            expected = bytes.fromhex(entry["expected_hex"])
            offset = entry["rom_offset"]
            rom[offset:offset + len(expected)] = expected
    # Payload relocation reserves these bytes before the legacy payload area.
    lnk = active_profile.linker
    rom[lnk.payload_offset:lnk.payload_legacy_offset] = bytes(
        lnk.payload_legacy_offset - lnk.payload_offset
    )
