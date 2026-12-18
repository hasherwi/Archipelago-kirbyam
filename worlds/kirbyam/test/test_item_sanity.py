"""Comprehensive unit and integration tests for Item Sanity (Issue #382)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from . import patch_client_loggers  # noqa: F401
import pytest

from BaseClasses import MultiWorld
from test.general import call_all, gen_steps, setup_multiworld

from .. import KirbyAmWorld, runtime_session as runtime
from ..client import KirbyAmClient
from ..data import LocationCategory, data, load_json_data
from ..item_sanity import (
    GROUND_ITEM_BITFIELD_BYTES,
    GROUND_ITEM_STATE_MAGIC,
    GROUND_ITEM_STATE_SIZE,
    ITEM_SANITY_CONFIG_OFF,
    ITEM_SANITY_CONFIG_SIZE,
    ITEM_SANITY_COUNT,
    ITEM_SANITY_HOOK_INFO_MAGIC,
    build_item_sanity_config,
    decode_ground_item_bitfield,
    encode_ground_item_bitfield,
    validate_item_sanity_base_bytes,
)
from ..reward_art_types import reward_art_for_item
from ..rom_profile import DEFAULT_ROM_PROFILE
from ..tracker import validate_tracker_option_binding


WORLD_DIR = Path(__file__).resolve().parents[1]
PAYLOAD_DIR = WORLD_DIR / "kirby_ap_payload"
AUDIT_SCRIPT = WORLD_DIR / "tools" / "audit_ground_items.py"


def _make_state_bytes(
    *,
    magic: int = GROUND_ITEM_STATE_MAGIC,
    event_nonce: int = 0,
    sync_nonce: int = 0,
    native_idle_fn: int = 0x08122ED5,
    collected: tuple[int, ...] = (),
    synced: tuple[int, ...] = (),
) -> bytes:
    buf = bytearray(GROUND_ITEM_STATE_SIZE)
    struct.pack_into("<4I", buf, 0, magic, event_nonce, sync_nonce, native_idle_fn)
    buf[0x10:0x10 + GROUND_ITEM_BITFIELD_BYTES] = encode_ground_item_bitfield(collected)
    buf[0x40:0x40 + GROUND_ITEM_BITFIELD_BYTES] = encode_ground_item_bitfield(synced)
    return bytes(buf)


def test_ground_item_manifest_integrity_and_audit_check() -> None:
    proc = subprocess.run(
        [sys.executable, str(AUDIT_SCRIPT), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"audit_ground_items --check failed:\n{proc.stdout}\n{proc.stderr}"

    manifest = load_json_data("ground_item_manifest.json")
    entries = manifest["entries"]
    assert len(entries) == ITEM_SANITY_COUNT == 371

    keys = [entry["location_key"] for entry in entries]
    labels = [entry["label"] for entry in entries]
    location_ids = [entry["location_id"] for entry in entries]
    bits = [entry["bit_index"] for entry in entries]
    rom_offsets = [entry["us_rom_offset"] for entry in entries]

    assert len(set(keys)) == 371
    assert len(set(labels)) == 371
    assert location_ids == list(range(3962000, 3962000 + 371))
    assert bits == list(range(371))
    assert len(set(rom_offsets)) == 371

    excluded_rooms = {804, 911, 913, 915, 951}
    for entry in entries:
        assert entry["native_room"] not in excluded_rooms
        assert entry["parent_region"] in data.regions
        assert entry["item_type_id"] in range(0x5E, 0x65)
        assert entry["us_template_address"].startswith("0x08")


@pytest.mark.parametrize(
    "options",
    [
        {"item_sanity": 1},
        {"item_sanity": 1, "no_extra_lives": 1},
        {"item_sanity": 1, "room_sanity": 1},
    ],
)
def test_world_generation_and_item_sanity_location_pool(options: dict[str, int]) -> None:
    mw_off = setup_multiworld(KirbyAmWorld, seed=38201, options={"item_sanity": 0})
    off_ground = [
        loc for loc in mw_off.get_locations(1)
        if loc.address is not None and 3962000 <= loc.address < 3962371
    ]
    assert off_ground == []

    mw_on = setup_multiworld(KirbyAmWorld, seed=38202, options=options)
    on_ground = [
        loc for loc in mw_on.get_locations(1)
        if loc.address is not None and 3962000 <= loc.address < 3962371
    ]
    assert len(on_ground) == 371
    assert len(KirbyAmWorld.location_name_groups["Ground Items"]) == 371
    assert all(loc.name in KirbyAmWorld.location_name_groups["Ground Items"] for loc in on_ground)


def test_item_sanity_slot_data_and_universal_tracker_roundtrip() -> None:
    original = setup_multiworld(KirbyAmWorld, seed=38203, options={"item_sanity": 1})
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot["item_sanity"] is True
    assert slot["tracker"]["options"]["item_sanity"] == 1

    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    rebuilt.generation_is_fake = True
    for step in gen_steps:
        call_all(rebuilt, step)
    assert cast(KirbyAmWorld, rebuilt.worlds[1]).options.item_sanity.value == 1

    with pytest.raises(ValueError, match="item_sanity"):
        validate_tracker_option_binding(slot, {**slot["tracker"]["options"], "item_sanity": 0})


def test_item_sanity_rom_config_and_base_guard() -> None:
    mw = setup_multiworld(KirbyAmWorld, seed=38204, options={"item_sanity": 1})
    filled = mw.get_locations(1)

    assert build_item_sanity_config(False, filled) == ITEM_SANITY_CONFIG_OFF

    cfg = build_item_sanity_config(True, filled)
    assert len(cfg) == ITEM_SANITY_CONFIG_SIZE
    assert cfg[:4] == b"AIS1"
    assert cfg[4] == 1
    assert cfg[5] == 0
    assert int.from_bytes(cfg[6:8], "little") == 371
    for loc in filled:
        if loc.address is not None and 3962000 <= loc.address < 3962371:
            loc_data = data.locations[loc.key]
            assert loc_data.bit_index is not None
            assert cfg[8 + loc_data.bit_index] == int(reward_art_for_item(loc.item, loc.player))

    profile = DEFAULT_ROM_PROFILE
    base = bytearray(profile.extension_offset("item_sanity_config") + ITEM_SANITY_CONFIG_SIZE)
    hook_off = profile.extension_offset("item_sanity_hook_info")
    cfg_off = profile.extension_offset("item_sanity_config")
    bonus_start, bonus_end = profile.bonus_code_range()
    valid_ptr = (profile.linker.rom_base + bonus_start + 0x10) | 1
    base[hook_off:hook_off + 8] = ITEM_SANITY_HOOK_INFO_MAGIC + valid_ptr.to_bytes(4, "little")
    base[cfg_off:cfg_off + ITEM_SANITY_CONFIG_SIZE] = ITEM_SANITY_CONFIG_OFF

    validate_item_sanity_base_bytes(bytes(base), profile)

    bad_magic = bytearray(base)
    bad_magic[hook_off:hook_off + 4] = b"XXXX"
    with pytest.raises(ValueError, match="AIB1"):
        validate_item_sanity_base_bytes(bytes(bad_magic), profile)

    bad_non_thumb = bytearray(base)
    bad_non_thumb[hook_off + 4:hook_off + 8] = (valid_ptr & ~1).to_bytes(4, "little")
    with pytest.raises(ValueError, match="orig_create_bonus"):
        validate_item_sanity_base_bytes(bytes(bad_non_thumb), profile)

    bad_oob = bytearray(base)
    bad_oob[hook_off + 4:hook_off + 8] = ((profile.linker.rom_base + bonus_end + 4) | 1).to_bytes(4, "little")
    with pytest.raises(ValueError, match="orig_create_bonus"):
        validate_item_sanity_base_bytes(bytes(bad_oob), profile)

    bad_cfg = bytearray(base)
    bad_cfg[cfg_off + 4] = 1
    with pytest.raises(ValueError, match="must start disabled"):
        validate_item_sanity_base_bytes(bytes(bad_cfg), profile)


def test_ground_item_bitfield_codec_roundtrip() -> None:
    bits = {0, 31, 32, 370}
    encoded = encode_ground_item_bitfield(bits)
    assert len(encoded) == GROUND_ITEM_BITFIELD_BYTES
    assert decode_ground_item_bitfield(encoded) == bits

    for bad_bit in (-1, 371):
        with pytest.raises(ValueError, match="out of range"):
            encode_ground_item_bitfield([bad_bit])


def test_ground_item_c_runtime_logic(tmp_path: Path) -> None:
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("Host C compiler unavailable")

    source = r'''
#include <stdint.h>
#include "ground_item_runtime_logic.h"
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)

int main(void) {
    uint16_t offsets[AP_GROUND_ITEM_COUNT];
    for (uint16_t i = 0; i < AP_GROUND_ITEM_COUNT; ++i) {
        offsets[i] = (uint16_t)(i * 3u + 4u);
    }
    uint32_t base = 0x08D00000u;

    CHECK(ap_ground_item_find_index(base, offsets, AP_GROUND_ITEM_COUNT, base + (offsets[0] << 2)) == 0u);
    CHECK(ap_ground_item_find_index(base, offsets, AP_GROUND_ITEM_COUNT, base + (offsets[185] << 2)) == 185u);
    CHECK(ap_ground_item_find_index(base, offsets, AP_GROUND_ITEM_COUNT, base + (offsets[370] << 2)) == 370u);
    CHECK(ap_ground_item_find_index(base, offsets, AP_GROUND_ITEM_COUNT, base + ((offsets[10] + 1u) << 2)) == 0xFFFFu);
    CHECK(ap_ground_item_find_index(base, offsets, AP_GROUND_ITEM_COUNT, base + (offsets[10] << 2) + 2u) == 0xFFFFu);
    CHECK(ap_ground_item_find_index(base, offsets, AP_GROUND_ITEM_COUNT, base - 4u) == 0xFFFFu);

    struct ApGroundItemState state;
    state.magic = 0xDEADBEEFu;
    ap_ground_item_ensure_init(&state);
    CHECK(state.magic == AP_GROUND_ITEM_MAGIC);
    CHECK(state.event_nonce == 0u);
    CHECK(state.sync_nonce == 0u);

    CHECK(ap_ground_item_is_collected(&state, 0u) == 0u);
    CHECK(ap_ground_item_is_collected(&state, 370u) == 0u);
    CHECK(ap_ground_item_mark_collected_ready(&state, 370u) == 1u);
    CHECK(state.event_nonce == 1u);
    CHECK(ap_ground_item_is_collected(&state, 370u) == 1u);
    CHECK(ap_ground_item_mark_collected_ready(&state, 370u) == 0u);
    CHECK(state.event_nonce == 1u);

    state.synced_bits[1] = 1u << 5;
    CHECK(ap_ground_item_is_collected(&state, 37u) == 1u);
    CHECK(ap_ground_item_mark_collected_ready(&state, 37u) == 0u);
    CHECK(ap_ground_item_is_collected(&state, 371u) == 0u);

    struct ApGroundItemTileUpload ring[64];
    for (int i = 0; i < 64; ++i) {
        ring[i].source = 0x08111111u;
        ring[i].destination = 0x06014000u;
        ring[i].size = 256u;
        ring[i].padding = 0u;
    }
    ring[63].destination = 0x06014400u;
    ring[63].size = 256u;
    ring[0].destination = 0x06014800u;
    ring[0].size = 128u;
    CHECK(ap_ground_item_redirect_upload(ring, 62u, 2u, 0x06014400u, 0x08999999u) == 1u);
    CHECK(ring[63].source == 0x08999999u);
    CHECK(ring[63].size == AP_GROUND_ITEM_ART_SIZE);
    CHECK(ring[0].source == 0x08111111u);
    CHECK(ap_ground_item_redirect_upload(ring, 62u, 2u, 0x06013FC0u, 0x08999999u) == 0u);
    CHECK(ap_ground_item_redirect_upload(ring, 62u, 2u, 0x06014400u, 0u) == 0u);
    return 0;
}
'''
    c_path = tmp_path / "test_ground_item_logic.c"
    exe_path = tmp_path / "test_ground_item_logic"
    c_path.write_text(source, encoding="utf-8")

    subprocess.run(
        [cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", str(PAYLOAD_DIR), str(c_path), "-o", str(exe_path)],
        check=True,
    )
    subprocess.run([str(exe_path)], check=True)


@pytest.mark.asyncio
async def test_client_ground_item_poll_noop_when_disabled(mock_bizhawk_context) -> None:
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["item_sanity"] = False

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        await client._poll_ground_item_locations(mock_bizhawk_context)
    mock_read.assert_not_called()


@pytest.mark.asyncio
async def test_client_ground_item_poll_sends_checks_and_syncs_ewram(mock_bizhawk_context) -> None:
    client = KirbyAmClient()
    client.initialize_client()
    auth_bytes = b"AUTHTOKEN1234567"
    client._health_rom_auth = auth_bytes
    mock_bizhawk_context.auth = base64.b64encode(auth_bytes).decode()
    mock_bizhawk_context.slot_data["item_sanity"] = True

    loc_a = 3962000  # bit 0
    loc_b = 3962370  # bit 370
    loc_c = 3962005  # bit 5 (already checked on server, missing in ROM synced_bits)
    mock_bizhawk_context.checked_locations = {loc_c}
    mock_bizhawk_context.missing_locations = {loc_a, loc_b}
    mock_bizhawk_context.server_locations = {loc_a, loc_b, loc_c}
    state_addr = DEFAULT_ROM_PROFILE.transport_addr("ground_item_state")
    state_bytes = _make_state_bytes(event_nonce=2, sync_nonce=7, collected=(0, 370), synced=())

    with (
        patch.object(runtime, "admitted_slot", return_value=1),
        patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock, return_value=[state_bytes]),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", new_callable=AsyncMock, return_value=True) as mock_gwrite,
        patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send,
    ):
        await client._poll_ground_item_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [loc_a, loc_b]}])
    mock_gwrite.assert_awaited_once()
    writes, guards = mock_gwrite.call_args.args[1], mock_gwrite.call_args.args[2]
    assert writes[0] == (state_addr + 0x40, encode_ground_item_bitfield([5]), "System Bus")
    assert writes[1] == (state_addr + 0x08, (8).to_bytes(4, "little"), "System Bus")
    assert (DEFAULT_ROM_PROFILE.linker.auth_token_offset, auth_bytes, "ROM") in guards

    # When synced_bits already matches checked_locations, no guarded_write is issued.
    already_synced = _make_state_bytes(event_nonce=2, sync_nonce=8, collected=(), synced=(5,))
    with (
        patch.object(runtime, "admitted_slot", return_value=1),
        patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock, return_value=[already_synced]),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", new_callable=AsyncMock, return_value=True) as mock_gwrite2,
        patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send2,
    ):
        await client._poll_ground_item_locations(mock_bizhawk_context)

    mock_send2.assert_not_called()
    mock_gwrite2.assert_not_called()


def test_manifest_subroom_and_obstacle_audit_completeness() -> None:
    from collections import Counter

    manifest = load_json_data("ground_item_manifest.json")
    wikimap = json.loads((WORLD_DIR / "dev-docs" / "native-room-wikirby-map.json").read_text(encoding="utf-8"))
    wm_candidates = {
        int(row["native_id"]): [k for k in row["ap_keys"] if not k.endswith("__ROOM_CHECK")]
        for row in wikimap["rooms"]
    }

    entries = manifest["entries"]
    statuses = Counter(entry["audit_status"] for entry in entries)
    assert statuses["needs_subroom_audit"] == 0
    assert statuses == {
        "single_region": 262,
        "audited_compartment": 67,
        "audited_source_backed": 9,
        "audited_obstacle_conservative": 33,
    }

    split_rooms = set()
    for entry in entries:
        nr = int(entry["native_room"])
        assert entry["logic_requirement"] is None
        assert entry["candidate_regions"] == wm_candidates[nr]
        assert entry["parent_region"] in entry["candidate_regions"]
        if len(entry["candidate_regions"]) > 1:
            split_rooms.add(nr)
    assert len(split_rooms) == 33


def test_split_room_compartments_in_generated_world() -> None:
    from ..data import format_region_label

    mw = setup_multiworld(KirbyAmWorld, seed=38210, options={"item_sanity": 1})
    expected = {
        "GROUND_ITEM_RAINBOW_ROUTE_1_24_ENERGY_DRINK": "REGION_RAINBOW_ROUTE/ROOM_1_24_UPPER",
        "GROUND_ITEM_RAINBOW_ROUTE_1_24_BATTERY": "REGION_RAINBOW_ROUTE/ROOM_1_24_UPPER",
        "GROUND_ITEM_RAINBOW_ROUTE_1_41_MAX_TOMATO": "REGION_RAINBOW_ROUTE/ROOM_1_41_UPPER",
        "GROUND_ITEM_RAINBOW_ROUTE_1_42_ENERGY_DRINK_2": "REGION_RAINBOW_ROUTE/ROOM_1_42_CUT",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_GOAL_2_1_UP_1": "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2_UPPER_LEFT",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_GOAL_2_1_UP_2": "REGION_MOONLIGHT_MANSION/ROOM_2_GOAL_2_UPPER_LEFT",
        "GROUND_ITEM_RAINBOW_ROUTE_1_18_BATTERY": "REGION_RAINBOW_ROUTE/ROOM_1_18_UPPER",
        "GROUND_ITEM_PEPPERMINT_PALACE_7_10_1_UP": "REGION_PEPPERMINT_PALACE/ROOM_7_10__LOGIC__CENTER_WARP",
        "GROUND_ITEM_PEPPERMINT_PALACE_7_10_SMALL_FOOD": "REGION_PEPPERMINT_PALACE/ROOM_7_10__LOGIC__CENTER_WARP",
        "GROUND_ITEM_MUSTARD_MOUNTAIN_4_05_SMALL_FOOD": "REGION_MUSTARD_MOUNTAIN/ROOM_4_05__LOGIC__RIGHT_ENTRY",
        "GROUND_ITEM_CANDY_CONSTELLATION_9_13_MAX_TOMATO_1": "REGION_CANDY_CONSTELLATION/ROOM_9_13__LOGIC__UPPER_WARP",
        "GROUND_ITEM_CANDY_CONSTELLATION_9_13_SMALL_FOOD_2": "REGION_CANDY_CONSTELLATION/ROOM_9_13__LOGIC__UPPER_WARP",
        "GROUND_ITEM_RAINBOW_ROUTE_1_16_SMALL_FOOD": "REGION_RAINBOW_ROUTE/ROOM_1_16_MID",
        "GROUND_ITEM_RAINBOW_ROUTE_1_16_MAX_TOMATO": "REGION_RAINBOW_ROUTE/ROOM_1_16_MID",
        "GROUND_ITEM_CABBAGE_CAVERN_3_13_SMALL_FOOD": "REGION_CABBAGE_CAVERN/ROOM_3_13_LOWER",
        "GROUND_ITEM_CABBAGE_CAVERN_3_13_BATTERY": "REGION_CABBAGE_CAVERN/ROOM_3_13_LOWER",
        "GROUND_ITEM_CABBAGE_CAVERN_3_12_1_UP": "REGION_CABBAGE_CAVERN/ROOM_3_12_UPPER",
        "GROUND_ITEM_RAINBOW_ROUTE_1_27_ENERGY_DRINK_1": "REGION_RAINBOW_ROUTE/ROOM_1_27_UPPER_LEFT",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_04_BATTERY": "REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_04_SMALL_FOOD": "REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_01_BATTERY_2": "REGION_MOONLIGHT_MANSION/ROOM_2_01_BOTTOM_RIGHT",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_01_BATTERY_3": "REGION_MOONLIGHT_MANSION/ROOM_2_01__LOGIC__RIGHT_TOP",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_07_UPPER_LEFT_1_UP_1": "REGION_MOONLIGHT_MANSION/ROOM_2_07_LOWER",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_07_UPPER_LEFT_1_UP_2": "REGION_MOONLIGHT_MANSION/ROOM_2_07_LOWER",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_07_UPPER_LEFT_MAX_TOMATO": "REGION_MOONLIGHT_MANSION/ROOM_2_07_UPPER_RIGHT",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_02_MAX_TOMATO": "REGION_MOONLIGHT_MANSION/ROOM_2_02_RIGHT",
    }
    by_key = {loc.key: loc for loc in mw.get_locations(1) if getattr(loc, "key", None) in expected}
    assert len(by_key) == len(expected)
    for key, region_key in expected.items():
        assert by_key[key].parent_region.name == format_region_label(region_key)


def test_shared_traversal_target_ground_items() -> None:
    from BaseClasses import CollectionState
    from ..data import format_entrance_label

    mw = setup_multiworld(
        KirbyAmWorld,
        seed=38211,
        options={"item_sanity": 1, "ability_gating": 1, "ability_randomization_mode": 0, "area_keys": 1},
    )
    world = mw.worlds[1]
    all_state = mw.get_all_state()

    def empty_state() -> CollectionState:
        state = CollectionState(mw)
        setattr(state, "can_reach_region", lambda *_args, **_kwargs: True)
        return state

    pairs = [
        ("GROUND_ITEM_RAINBOW_ROUTE_1_42_MAX_TOMATO", mw.get_entrance(format_entrance_label("REGION_RAINBOW_ROUTE/ROOM_1_42", "REGION_RAINBOW_ROUTE/ROOM_1_42_CUT"), 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_06_HUNK_OF_MEAT", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_06_OBJECT_03"].label, 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_06_ENERGY_DRINK_1", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_06_OBJECT_03"].label, 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_06_SMALL_FOOD", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_06_OBJECT_03"].label, 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_06_BATTERY", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_06_OBJECT_03"].label, 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_06_ENERGY_DRINK_2", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_06_OBJECT_03"].label, 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_09_ENERGY_DRINK_1", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_09_OBJECT_02"].label, 1)),
        ("GROUND_ITEM_PEPPERMINT_PALACE_7_09_ENERGY_DRINK_2", mw.get_location(data.locations["MINOR_CHEST_PEPPERMINT_PALACE_7_09"].label, 1)),
        ("GROUND_ITEM_OLIVE_OCEAN_6_16_ENERGY_DRINK", mw.get_location(data.locations["MINOR_CHEST_OLIVE_OCEAN_6_16"].label, 1)),
    ]

    bare = empty_state()
    for key, peer in pairs:
        loc = mw.get_location(data.locations[key].label, 1)
        assert not loc.access_rule(bare)
        assert loc.access_rule(all_state)
        assert loc.access_rule(bare) == peer.access_rule(bare)
        assert loc.access_rule(all_state) == peer.access_rule(all_state)

    cutter_state = empty_state()
    cutter_state.collect(world.create_item("Cutter Ability"), True)
    assert mw.get_location(data.locations["GROUND_ITEM_RAINBOW_ROUTE_1_42_MAX_TOMATO"].label, 1).access_rule(cutter_state)


@pytest.mark.parametrize("gating", [0, 1])
def test_conservative_obstacle_gates_gating_on_and_off(gating: int) -> None:
    from BaseClasses import CollectionState

    mw = setup_multiworld(
        KirbyAmWorld,
        seed=38212 + gating,
        options={"item_sanity": 1, "ability_gating": gating, "ability_randomization_mode": 0},
    )
    world = mw.worlds[1]

    def state_with(*items: str) -> CollectionState:
        st = CollectionState(mw)
        for item_name in items:
            st.collect(world.create_item(item_name), True)
        return st

    peg_locs = [
        "GROUND_ITEM_PEPPERMINT_PALACE_7_23_ENERGY_DRINK",
        "GROUND_ITEM_CABBAGE_CAVERN_3_10_BATTERY",
    ]
    peg_after_metal_locs = [
        "GROUND_ITEM_MOONLIGHT_MANSION_2_14_1_UP",
    ]
    metal_wall_locs = [
        "GROUND_ITEM_MUSTARD_MOUNTAIN_4_09_1_UP_2",
        "GROUND_ITEM_CABBAGE_CAVERN_3_04_ENERGY_DRINK",
        "GROUND_ITEM_MOONLIGHT_MANSION_2_14_MAX_TOMATO",
        "GROUND_ITEM_OLIVE_OCEAN_6_20_HUNK_OF_MEAT",
    ]
    metal_floor_locs = [
        "GROUND_ITEM_CARROT_CASTLE_5_10_1_UP",
    ]
    metal_after_peg_locs = [
        "GROUND_ITEM_CANDY_CONSTELLATION_9_09_1_UP",
    ]
    uw_metal_locs = [
        "GROUND_ITEM_OLIVE_OCEAN_6_21_1_UP",
        "GROUND_ITEM_OLIVE_OCEAN_6_21_MAX_TOMATO",
        "GROUND_ITEM_OLIVE_OCEAN_6_22_1_UP",
    ]
    rope_locs = [
        "GROUND_ITEM_PEPPERMINT_PALACE_7_01_MAX_TOMATO",
    ]

    bare = state_with()
    copy_only = state_with("Copy Ability Room")
    all_locs = (
        peg_locs
        + peg_after_metal_locs
        + metal_wall_locs
        + metal_floor_locs
        + metal_after_peg_locs
        + uw_metal_locs
        + rope_locs
    )
    for key in all_locs:
        loc = mw.get_location(data.locations[key].label, 1)
        assert not loc.access_rule(bare)
        assert loc.access_rule(copy_only) is (gating == 0)

    if gating:
        with_stone = state_with("Copy Ability Room", "Stone Ability")
        with_burning = state_with("Copy Ability Room", "Burning Ability")
        with_cutter = state_with("Copy Ability Room", "Cutter Ability")
        with_hammer = state_with("Copy Ability Room", "Hammer Ability")
        with_smash = state_with("Copy Ability Room", "Smash Ability")

        for key in peg_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_burning)
            assert loc.access_rule(with_stone)
            assert loc.access_rule(with_hammer)
            assert loc.access_rule(with_smash)
        for key in peg_after_metal_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_burning)
            assert not loc.access_rule(with_stone)
            assert loc.access_rule(with_hammer)
            assert loc.access_rule(with_smash)
        for key in metal_wall_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_cutter)
            assert not loc.access_rule(with_stone)
            assert loc.access_rule(with_burning)
            assert loc.access_rule(with_hammer)
            assert loc.access_rule(with_smash)
        for key in metal_floor_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_burning)
            assert loc.access_rule(with_stone)
            assert loc.access_rule(with_hammer)
            assert loc.access_rule(with_smash)
        for key in metal_after_peg_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_burning)
            assert not loc.access_rule(with_stone)
            assert loc.access_rule(with_hammer)
            assert loc.access_rule(with_smash)
        for key in uw_metal_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_burning)
            assert not loc.access_rule(with_smash)
            assert not loc.access_rule(with_stone)
            assert loc.access_rule(with_hammer)
        for key in rope_locs:
            loc = mw.get_location(data.locations[key].label, 1)
            assert not loc.access_rule(with_burning)
            assert loc.access_rule(with_cutter)
            assert loc.access_rule(with_smash)


@pytest.mark.parametrize("advanced", [0, 1])
@pytest.mark.parametrize("gating", [0, 1])
def test_room322_large_heave_ho_phone_and_advanced_hammer_rules(advanced: int, gating: int) -> None:
    from BaseClasses import CollectionState
    from ..starting_mirror import STARTING_MIRROR_ITEM

    mw = setup_multiworld(
        KirbyAmWorld,
        seed=38215 + advanced * 2 + gating,
        options={
            "item_sanity": 1,
            "ability_gating": gating,
            "ability_randomization_mode": 0,
            "advanced_logic": advanced,
            "random_starting_mirror": 1,
            "area_keys": 1,
        },
    )
    world = mw.worlds[1]

    def state_with(*items: str) -> CollectionState:
        st = CollectionState(mw)
        for item_name in items:
            st.collect(world.create_item(item_name), True)
        return st

    bare = state_with()
    phone_no_goal = state_with("Progressive Cell Battery")
    phone_with_goal = state_with(
        "Progressive Cell Battery",
        STARTING_MIRROR_ITEM,
        "Rainbow Route - Area Key",
        "Rainbow Route West - Hub Connection",
        "Rainbow Route North - Hub Connection",
        "Rainbow Route South - Hub Connection",
        "Rainbow Route East - Hub Connection",
    )
    copy_only = state_with("Copy Ability Room")
    copy_hammer = state_with("Copy Ability Room", "Hammer Ability")
    copy_stone = state_with("Copy Ability Room", "Stone Ability")

    for key in (
        "GROUND_ITEM_MUSTARD_MOUNTAIN_4_11_1_UP_1",
        "GROUND_ITEM_MUSTARD_MOUNTAIN_4_11_1_UP_2",
    ):
        loc = mw.get_location(data.locations[key].label, 1)
        assert not loc.access_rule(bare)
        assert not loc.access_rule(phone_no_goal)
        assert loc.access_rule(phone_with_goal)
        assert loc.access_rule(copy_only) is (advanced == 1 and gating == 0)
        assert loc.access_rule(copy_hammer) is (advanced == 1)
        assert loc.access_rule(copy_stone) is (advanced == 1 and gating == 0)


@pytest.mark.parametrize("gating", [0, 1])
def test_room147_rope_with_upstream_entry_rule(gating: int) -> None:
    from BaseClasses import CollectionState
    from ..data import format_region_label

    mw = setup_multiworld(
        KirbyAmWorld,
        seed=38219 + gating,
        options={"item_sanity": 1, "ability_gating": gating, "ability_randomization_mode": 0},
    )
    world = mw.worlds[1]
    cut_label = format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_42_CUT")
    loc = mw.get_location(data.locations["GROUND_ITEM_MOONLIGHT_MANSION_2_19_1_UP"].label, 1)

    def state_with(*items: str, can_reach_cut: bool) -> CollectionState:
        st = CollectionState(mw)
        for item_name in items:
            st.collect(world.create_item(item_name), True)
        setattr(st, "can_reach_region", lambda name, _p=1: can_reach_cut and name == cut_label)
        return st

    assert not loc.access_rule(state_with(can_reach_cut=True))
    assert loc.access_rule(state_with("Copy Ability Room", can_reach_cut=False)) is (gating == 0)

    if gating:
        assert loc.access_rule(state_with("Copy Ability Room", "Smash Ability", can_reach_cut=False))
        assert not loc.access_rule(state_with("Copy Ability Room", "Cutter Ability", can_reach_cut=False))
        assert loc.access_rule(state_with("Copy Ability Room", "Cutter Ability", can_reach_cut=True))
        assert not loc.access_rule(state_with("Copy Ability Room", "Burning Ability", can_reach_cut=True))


@pytest.mark.parametrize(
    "options",
    [
        {"ability_randomization_mode": 0, "ability_gating": 1, "area_keys": 1, "advanced_logic": 0, "item_sanity": 1},
        {
            "ability_randomization_mode": 0,
            "ability_gating": 1,
            "area_keys": 1,
            "advanced_logic": 1,
            "random_starting_mirror": 1,
            "item_sanity": 1,
        },
        {
            "goal": "clear_goal_rooms",
            "ability_randomization_mode": 0,
            "ability_gating": 1,
            "area_keys": 1,
            "advanced_logic": 0,
            "item_sanity": 1,
        },
        {"ability_randomization_mode": 1, "ability_gating": 1, "area_keys": 1, "advanced_logic": 0, "item_sanity": 1},
        {
            "ability_randomization_mode": 2,
            "ability_gating": 1,
            "area_keys": 0,
            "ability_randomization_statues": 1,
            "ability_randomization_no_ability_weight": 100,
            "advanced_logic": 0,
            "item_sanity": 1,
        },
        {
            "ability_randomization_mode": 0,
            "ability_gating": 0,
            "area_keys": 0,
            "room_sanity": 1,
            "no_extra_lives": 1,
            "accessibility": "minimal",
            "item_sanity": 1,
        },
    ],
)
def test_item_sanity_generation_validation_and_tracker_agreement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, options: dict[str, Any]
) -> None:
    from BaseClasses import CollectionState
    from ..check_accessibility import validate_all_checks
    from .test_cutter_progression import _generate

    mw, _, _ = _generate(monkeypatch, tmp_path, 38220, [options])
    validate_all_checks(mw, [1])

    slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    rebuilt.generation_is_fake = True
    for step in gen_steps:
        call_all(rebuilt, step)

    ground_labels = sorted(KirbyAmWorld.location_name_groups["Ground Items"])
    for orig_state, ut_state in (
        (CollectionState(mw), CollectionState(rebuilt)),
        (mw.get_all_state(), rebuilt.get_all_state()),
    ):
        for label in ground_labels:
            assert mw.get_location(label, 1).can_reach(orig_state) == (
                rebuilt.get_location(label, 1).can_reach(ut_state)
            )


def test_audit_ground_item_reachability_synthetic_grids() -> None:
    from ..tools.audit_ground_item_reachability import (
        TILE_BOMB_BLOCK,
        TILE_BOMB_CHAIN,
        TILE_BOMB_CHAIN_PASSABLE,
        TILE_EMPTY,
        TILE_METAL_BLOCK,
        TILE_SELECTIVE_BLOCK,
        TILE_SOLID,
        TILE_STAR_BLOCK,
        _load_arrivals_by_room,
        audit_room_items,
        decompress_rl,
        flood_fill_room,
    )

    # Test GBA 0x30 RL decompression (uncompressed block + compressed RLE run)
    expected_grid = bytes([0x0D, 0x00, 0x00, 0x00, 0x00, 0xF5, 0xF5, 0xF5])
    rl_payload = (
        struct.pack("<I", 0x30 | (len(expected_grid) << 8))
        + bytes([0x00, 0x0D])       # 1 uncompressed byte: 0x0D
        + bytes([0x80 | 1, 0x00])   # 4 repeated bytes: 0x00
        + bytes([0x80 | 0, 0xF5])   # 3 repeated bytes: 0xF5
    )
    assert decompress_rl(rl_payload, 0, len(expected_grid)) == expected_grid

    # Construct 8x4 room grid:
    # - (1,1) arrival -> (2,1) open -> (3,1) 0xF1 bomb (mutates to 0x0D like R621)
    # - (2,1) -> (2,2) open -> (3,2) 0xF3 (passable in strict_normal AND bridges 0xF1->0xF2) -> (4,2) open
    # - (4,1) 0xF5 metal wall separating (5,1) metal-gated item (approached from (4,2))
    # - (3,3) 0xF2 chain (opened by (3,1)->(3,2)->(3,3)) -> (4,3) 0xF0 -> (5,3) 0xF6 -> (6,3) selective-gated item
    w, h = 8, 4
    grid = bytearray([TILE_SOLID] * (w * h))
    for x, y, val in (
        (1, 1, TILE_EMPTY),
        (2, 1, TILE_EMPTY),
        (3, 1, TILE_BOMB_BLOCK),
        (4, 1, TILE_METAL_BLOCK),
        (5, 1, TILE_EMPTY),
        (2, 2, TILE_EMPTY),
        (3, 2, TILE_BOMB_CHAIN_PASSABLE),
        (4, 2, TILE_EMPTY),
        (3, 3, TILE_BOMB_CHAIN),
        (4, 3, TILE_STAR_BLOCK),
        (5, 3, TILE_SELECTIVE_BLOCK),
        (6, 3, TILE_EMPTY),
    ):
        grid[y * w + x] = val
    records = [
        {"kind": 1, "attribute": TILE_BOMB_BLOCK, "x": 3, "y": 1, "replacement": TILE_SOLID},
        {"kind": 1, "attribute": TILE_BOMB_CHAIN_PASSABLE, "x": 3, "y": 2, "replacement": TILE_EMPTY},
        {"kind": 1, "attribute": TILE_BOMB_CHAIN, "x": 3, "y": 3, "replacement": TILE_EMPTY},
    ]

    strict = flood_fill_room(grid, w, h, [(1, 1)], mode="strict_normal", mutation_records=records)
    ordinary = flood_fill_room(grid, w, h, [(1, 1)], mode="ordinary_breakable", mutation_records=records)
    full = flood_fill_room(grid, w, h, [(1, 1)], mode="full_ability", mutation_records=records)

    assert strict == {(1, 1), (2, 1), (2, 2), (3, 2), (4, 2)}
    assert ordinary == {(1, 1), (2, 1), (2, 2), (3, 2), (4, 2), (3, 3), (4, 3)}
    assert (3, 1) not in ordinary
    assert (5, 1) not in ordinary and (6, 3) not in ordinary
    assert full == ordinary | {(4, 1), (5, 1), (5, 3), (6, 3)}

    entries = [
        {
            "location_key": "FREE_ITEM",
            "bit_index": 0,
            "native_room": 999,
            "parent_region": "R",
            "x": 2 * 16 + 8,
            "y": 2 * 16 + 8,
            "obstacle_rule": None,
        },
        {
            "location_key": "BOMB_STAR_ITEM",
            "bit_index": 1,
            "native_room": 999,
            "parent_region": "R",
            "x": 4 * 16 + 8,
            "y": 3 * 16 + 8,
            "obstacle_rule": None,
        },
        {
            "location_key": "GATED_METAL_ITEM",
            "bit_index": 2,
            "native_room": 999,
            "parent_region": "R",
            "x": 5 * 16 + 8,
            "y": 1 * 16 + 8,
            "obstacle_rule": {"kind": "conservative_obstacle", "obstacle": "metal"},
        },
        {
            "location_key": "MISSING_RULE_SELECTIVE_ITEM",
            "bit_index": 3,
            "native_room": 999,
            "parent_region": "R",
            "x": 6 * 16 + 8,
            "y": 3 * 16 + 8,
            "obstacle_rule": None,
        },
    ]
    rows = audit_room_items(grid, w, h, [(1, 1)], entries, mutation_records=records)
    tiers = {r["location_key"]: r["reachability_tier"] for r in rows}
    mismatches = {r["location_key"]: r["mismatch_reason"] for r in rows}
    assert tiers == {
        "FREE_ITEM": "normal_reachable",
        "BOMB_STAR_ITEM": "ordinary_breakable_reachable",
        "GATED_METAL_ITEM": "ability_gated",
        "MISSING_RULE_SELECTIVE_ITEM": "ability_gated",
    }
    assert mismatches["GATED_METAL_ITEM"] is None
    assert mismatches["MISSING_RULE_SELECTIVE_ITEM"] is not None

    no_door_rows = audit_room_items(grid, w, h, [], entries, mutation_records=records)
    assert all(r["reachability_tier"] == "no_tile_door_arrivals" for r in no_door_rows)
    assert all(r["mismatch_reason"] is None for r in no_door_rows)

    real_arrivals = _load_arrivals_by_room(WORLD_DIR / "dev-docs" / "native-tile-door-inventory.json")
    assert (2, 4) in real_arrivals[819]
    assert 415 not in real_arrivals


def test_item_sanity_with_room_transition_randomization_is_beatable() -> None:
    """Joint Item Sanity + coupled room transition randomization generates and validates cleanly."""
    from Fill import distribute_items_restrictive
    from ..check_accessibility import validate_all_checks

    mw = setup_multiworld(
        KirbyAmWorld,
        seed=38290,
        options={
            "item_sanity": 1,
            "experimental_room_transition_randomization": 1,
        },
    )
    distribute_items_restrictive(mw)
    call_all(mw, "post_fill")
    all_state = mw.get_all_state(False)
    assert mw.has_beaten_game(all_state, 1)
    validate_all_checks(mw, [1])
    assert mw.can_beat_game()

    ground_locs = [
        loc for loc in mw.get_locations(1)
        if loc.address is not None and 3962000 <= loc.address < 3962371
    ]
    assert len(ground_locs) == ITEM_SANITY_COUNT
    assert all(loc.can_reach(all_state) for loc in ground_locs)
