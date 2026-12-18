"""Tests for optional Skip to Dark Mind Eye Phase (Issue #585)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from BaseClasses import CollectionState, MultiWorld
from Options import OptionError, get_option_groups
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..client import KirbyAmClient, _GAME_OPTION_SLOT_DATA_KEYS
from ..completion import ROOM_INDICES, native_progress
from ..dark_mind_eye_skip import (
    DARK_MIND_CENTRAL_CIRCLE_ROOM,
    DARK_MIND_DMK_ROOM,
    DARK_MIND_EYE_ROOM,
    DARK_MIND_EYE_SPAWN,
    DARK_MIND_EYE_SKIP_CONFIG_OFF,
    DARK_MIND_EYE_SKIP_CONFIG_ON,
    DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET,
    DARK_MIND_SHOOTER_ROOM,
    DARK_MIND_SKIPPED_ROOMS,
    dark_mind_eye_skip_config_bytes,
    skip_to_dark_mind_eye_enabled,
)
from ..options import KirbyAmOptions, OPTION_GROUPS, SkipToDarkMindEye
from ..rom import KirbyAmPatchExtension, KirbyAmProcedurePatch, write_tokens
from ..rom_profile import all_rom_profiles
from ..tracker import SLOT_OPTION_NAMES, _OPTIONAL_TRACKER_OPTIONS, validate_tracker_data
from .test_full_completion import complete_native
from .test_runtime_regression_hooks import PAYLOAD_DIR, _function
from .test_universal_tracker import reconstruct

_GCC_STRICT_FLAGS = [
    "-std=c99",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-Werror=return-type",
    "-Werror=implicit-function-declaration",
    "-Werror=implicit-int",
    "-Werror=int-conversion",
    "-Werror=incompatible-pointer-types",
    "-Wno-int-to-pointer-cast",
    "-Wno-pointer-to-int-cast",
]


def _setup_two_player_multiworld(seed: int = 585) -> MultiWorld:
    mw = MultiWorld(2)
    mw.game = {1: KirbyAmWorld.game, 2: KirbyAmWorld.game}
    mw.player_name = {1: "EyeSkipOn", 2: "EyeSkipOff"}
    mw.set_seed(seed)

    args = Namespace()
    for name, cls in KirbyAmWorld.options_dataclass.type_hints.items():
        if name == "skip_to_dark_mind_eye":
            setattr(args, name, {1: cls.from_any(True), 2: cls.from_any(False)})
        elif name == "random_starting_mirror":
            setattr(args, name, {1: cls.from_any(False), 2: cls.from_any(False)})
        else:
            setattr(args, name, {1: cls.from_any(cls.default), 2: cls.from_any(cls.default)})
    mw.set_options(args)
    mw.state = CollectionState(mw)

    for fn_name in ("generate_early", "create_regions", "create_items", "set_rules", "generate_basic"):
        for player in (1, 2):
            getattr(mw.worlds[player], fn_name)()
    return mw


def test_skip_to_dark_mind_eye_option_contract_and_serialization() -> None:
    assert SkipToDarkMindEye.default == 0
    assert SkipToDarkMindEye.display_name == "Skip to Dark Mind Eye Phase"
    assert SkipToDarkMindEye in OPTION_GROUPS[0].options
    assert "skip_to_dark_mind_eye" in KirbyAmOptions.__annotations__
    assert "skip_to_dark_mind_eye" in SLOT_OPTION_NAMES
    assert "skip_to_dark_mind_eye" in _OPTIONAL_TRACKER_OPTIONS
    assert "skip_to_dark_mind_eye" in _GAME_OPTION_SLOT_DATA_KEYS

    groups = get_option_groups(KirbyAmWorld)
    assert "skip_to_dark_mind_eye" in groups["Goal Options"]

    assert SkipToDarkMindEye.from_any(False).value == 0
    assert SkipToDarkMindEye.from_any(True).value == 1
    assert SkipToDarkMindEye.from_any("false").value == 0
    assert SkipToDarkMindEye.from_any("true").value == 1
    with pytest.raises((OptionError, ValueError, TypeError)):
        SkipToDarkMindEye.from_any("maybe")


def test_config_codec_rom_tokens_and_base_validation_all_regions() -> None:
    assert DARK_MIND_EYE_SKIP_CONFIG_OFF == b"\x00EMD"
    assert DARK_MIND_EYE_SKIP_CONFIG_ON == b"\x01EMD"
    assert dark_mind_eye_skip_config_bytes(False) == DARK_MIND_EYE_SKIP_CONFIG_OFF
    assert dark_mind_eye_skip_config_bytes(True) == DARK_MIND_EYE_SKIP_CONFIG_ON
    assert DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET == 0x101F530
    assert DARK_MIND_SKIPPED_ROOMS == tuple(range(909, 917))
    assert (DARK_MIND_CENTRAL_CIRCLE_ROOM, DARK_MIND_DMK_ROOM, DARK_MIND_EYE_ROOM, DARK_MIND_SHOOTER_ROOM) == (
        801,
        909,
        918,
        919,
    )
    assert DARK_MIND_EYE_SPAWN == (4, 4)

    for profile in all_rom_profiles():
        off = profile.extension_offset("dark_mind_eye_skip_config")
        assert off == DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET
        header = b"\0" * 0xAC + profile.provenance.game_code.upper().encode("ascii") + profile.provenance.maker_code.encode("ascii")
        rom = bytearray(max(off + 4, 0x1000))
        rom[:len(header)] = header
        rom[off:off + 4] = DARK_MIND_EYE_SKIP_CONFIG_OFF
        assert KirbyAmPatchExtension.validate_dark_mind_eye_skip_base(KirbyAmProcedurePatch(), bytes(rom)) == bytes(rom)

        rom[off:off + 4] = b"\x00\x00\x00\x00"
        with pytest.raises(ValueError, match="Dark Mind Eye skip config marker missing"):
            KirbyAmPatchExtension.validate_dark_mind_eye_skip_base(KirbyAmProcedurePatch(), bytes(rom))


def test_deterministic_multiworld_independence_and_tokens() -> None:
    mw_a = _setup_two_player_multiworld(seed=585)
    mw_b = _setup_two_player_multiworld(seed=585)

    world_on = mw_a.worlds[1]
    world_off = mw_a.worlds[2]
    assert isinstance(world_on, KirbyAmWorld)
    assert isinstance(world_off, KirbyAmWorld)

    assert skip_to_dark_mind_eye_enabled(world_on) is True
    assert skip_to_dark_mind_eye_enabled(world_off) is False
    assert world_on.fill_slot_data()["skip_to_dark_mind_eye"] is True
    assert world_off.fill_slot_data()["skip_to_dark_mind_eye"] is False
    assert world_on.fill_slot_data() == mw_b.worlds[1].fill_slot_data()
    assert world_off.fill_slot_data() == mw_b.worlds[2].fill_slot_data()

    # Option is deterministic per player and does not alter progression pool, counts, or locations.
    for player in (1, 2):
        assert [i.name for i in mw_a.itempool if i.player == player] == [
            i.name for i in mw_b.itempool if i.player == player
        ]
    assert sorted(i.name for i in mw_a.itempool if i.player == 1 and i.advancement) == sorted(
        i.name for i in mw_a.itempool if i.player == 2 and i.advancement
    )
    assert sum(1 for i in mw_a.itempool if i.player == 1) == sum(
        1 for i in mw_a.itempool if i.player == 2
    )
    assert [(loc.name, loc.address) for loc in world_on.get_locations()] == [
        (loc.name, loc.address) for loc in world_off.get_locations()
    ]

    mw_on = setup_multiworld(KirbyAmWorld, seed=585, options={"skip_to_dark_mind_eye": True})
    mw_off = setup_multiworld(KirbyAmWorld, seed=585, options={"skip_to_dark_mind_eye": False})
    assert [i.name for i in mw_on.itempool] == [i.name for i in mw_off.itempool]
    assert [(loc.name, loc.address) for loc in mw_on.worlds[1].get_locations()] == [
        (loc.name, loc.address) for loc in mw_off.worlds[1].get_locations()
    ]

    class RecordingPatch:
        def __init__(self) -> None:
            self.tokens: list[tuple[int, int, bytes]] = []
            self.files: dict[str, bytes] = {}

        def write_token(self, token_type: int, offset: int, data: bytes) -> None:
            self.tokens.append((token_type, offset, bytes(data)))

        def get_token_binary(self) -> bytes:
            return b"dummy-token-binary"

        def write_file(self, name: str, data: bytes) -> None:
            self.files[name] = bytes(data)

    patch_on = RecordingPatch()
    patch_off = RecordingPatch()
    write_tokens(world_on, patch_on)  # type: ignore[arg-type]
    write_tokens(world_off, patch_off)  # type: ignore[arg-type]

    writes_on = [data for _t, off, data in patch_on.tokens if off == DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET]
    writes_off = [data for _t, off, data in patch_off.tokens if off == DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET]
    assert writes_on == [DARK_MIND_EYE_SKIP_CONFIG_ON]
    assert writes_off == [DARK_MIND_EYE_SKIP_CONFIG_OFF]


def test_native_c_warp_star_redirect_and_room_visit_backfill(tmp_path: Path) -> None:
    compiler = shutil.which("cc") or shutil.which("gcc")
    if not compiler or not sys.platform.startswith("linux"):
        pytest.skip("requires Linux MAP_32BIT test memory and a native C compiler")

    source = (PAYLOAD_DIR / "ap_payload.c").read_text(encoding="utf-8")
    warp_star_fn = _function(source, "ap_on_warp_star_transition").replace(
        "noinline, long_call,", "noinline,"
    ).replace('section(".aproomrandocode")', "")
    backfill_fn = _function(source, "ap_dark_mind_eye_skip_backfill_room_visits").replace(
        "noinline, long_call,", "noinline,"
    ).replace('section(".aproomrandocode")', "")
    visit_fn = _function(source, "ap_record_room_visit_for_reward_art").replace("AP_REWARD_FX ", "")

    harness = r'''
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include "dark_mind_eye_skip_runtime_logic.h"

#define CHECK(c) do { if (!(c)) { fprintf(stderr, "CHECK failed line %d\n", __LINE__); return __LINE__; } } while (0)

static uint8_t *low_mem;
#define KIRBY_EWRAM_START ((uint32_t)(uintptr_t)low_mem)
#define KIRBY_EWRAM_END ((uint32_t)(uintptr_t)(low_mem + 0x20000u))
#define KIRBY_IWRAM_START 0x03000000u
#define KIRBY_IWRAM_END 0x03008000u

#define KIRBY_STRUCT_ROOM_OFFSET 0x60u
#define KIRBY_WARP_STAR_KIRBY_PTR_OFFSET 0x6Cu
#define KIRBY_WARP_STAR_DESTINATION_ROOM_OFFSET 0xBEu
#define KIRBY_WARP_STAR_SPAWN_X_OFFSET 0xC0u
#define KIRBY_WARP_STAR_SPAWN_Y_OFFSET 0xC2u

#define KIRBY_STRUCTS_ADDR ((uint32_t)(uintptr_t)(low_mem + 0x1000u))
#define MOCK_ALT_KIRBY_ADDR ((uint32_t)(uintptr_t)(low_mem + 0x1800u))
#define MOCK_WARP_STAR_ADDR ((uint32_t)(uintptr_t)(low_mem + 0x2000u))
#define KIRBY_TBL_ROOM_PROPS ((uint32_t)(uintptr_t)(low_mem + 0x4000u))

struct ApVisitPending { uint32_t epoch, start; uint16_t room, arts; };
#define AP_NATIVE_VISITS ((volatile uint16_t *)(low_mem + 0x0000u))
#define AP_VISIT_PENDING ((volatile struct ApVisitPending *)(low_mem + 0x0400u))
#define AP_VISIT_ENTRY_COUNT 290u
#define AP_VISIT_NATIVE_BIT 0x8000u

static uint32_t gApDarkMindEyeSkipConfig = AP_DARK_MIND_EYE_SKIP_OFF;
static uint32_t gApVisitRoomArtConfig = 0u;
static uint32_t gApRewardArtConfig = 0u;
static uint8_t ap_visit_areas[AP_VISIT_ENTRY_COUNT];
static uint8_t ap_visit_room_kinds[AP_VISIT_ENTRY_COUNT];
static uint32_t AP_FRAME_COUNTER = 1234u;
static uint32_t mock_epoch = 0u;
static uint16_t mock_arts = 0u;

static uint16_t recorded_rooms[32];
static uint32_t recorded_count = 0u;

static uint32_t warp_calls = 0u;
static uint16_t last_ws_dest = 0u, last_ws_sx = 0u, last_ws_sy = 0u;
static uint32_t last_ws_human = 0u;

static uint32_t ap_copy_room_epoch(void) { return mock_epoch; }
static uint16_t ap_visit_reward_arts(
    const volatile uint16_t *v, const uint8_t *a, const uint8_t *k,
    uint16_t idx, uint32_t cfg, uint32_t *rcfg
) {
    (void)v; (void)a; (void)k; (void)idx; (void)cfg; (void)rcfg;
    return mock_arts;
}
static uint32_t ap_transition_allowed(uint16_t s, uint16_t d) { (void)s; (void)d; return 1u; }
static uint8_t ap_transition_reason(uint16_t s, uint16_t d, uint8_t a) { (void)s; (void)d; (void)a; return 0u; }
static void ap_log_transition_attempt(uint16_t s, uint16_t d, uint8_t m, uint8_t a, uint8_t r) {
    (void)s; (void)d; (void)m; (void)a; (void)r;
}
static uint32_t mock_warp_star_transition(void *warp_star, uint32_t human_only) {
    uint32_t addr = (uint32_t)(uintptr_t)warp_star;
    warp_calls++;
    last_ws_dest = *(volatile uint16_t *)(uintptr_t)(addr + KIRBY_WARP_STAR_DESTINATION_ROOM_OFFSET);
    last_ws_sx = *(volatile uint16_t *)(uintptr_t)(addr + KIRBY_WARP_STAR_SPAWN_X_OFFSET);
    last_ws_sy = *(volatile uint16_t *)(uintptr_t)(addr + KIRBY_WARP_STAR_SPAWN_Y_OFFSET);
    last_ws_human = human_only;
    return 1u;
}
#define KIRBY_WARP_STAR_TRANSITION_FN mock_warp_star_transition

static void mock_record_room_visit(uint16_t room) {
    uint16_t doors_idx;
    if (recorded_count < 32u) {
        recorded_rooms[recorded_count++] = room;
    }
    doors_idx = *(const volatile uint16_t *)(uintptr_t)(KIRBY_TBL_ROOM_PROPS + (uint32_t)room * 40u + 36u);
    if (doors_idx < AP_VISIT_ENTRY_COUNT) {
        AP_NATIVE_VISITS[doors_idx] |= AP_VISIT_NATIVE_BIT;
    }
}
#define KIRBY_FN_RECORD_ROOM_VISIT_THUMB ((uintptr_t)mock_record_room_visit)

''' + backfill_fn + "\n\n" + visit_fn + "\n\n" + warp_star_fn + r'''

static void setup_warp_star(uint16_t src_room, uint16_t dest_room, uint16_t sx, uint16_t sy) {
    *(volatile uint16_t *)(uintptr_t)(KIRBY_STRUCTS_ADDR + KIRBY_STRUCT_ROOM_OFFSET) = src_room;
    *(volatile uint32_t *)(uintptr_t)(MOCK_WARP_STAR_ADDR + 0x08u) = 0x40000u;
    *(volatile uint32_t *)(uintptr_t)(MOCK_WARP_STAR_ADDR + KIRBY_WARP_STAR_KIRBY_PTR_OFFSET) = KIRBY_STRUCTS_ADDR;
    *(volatile uint16_t *)(uintptr_t)(MOCK_WARP_STAR_ADDR + KIRBY_WARP_STAR_DESTINATION_ROOM_OFFSET) = dest_room;
    *(volatile uint16_t *)(uintptr_t)(MOCK_WARP_STAR_ADDR + KIRBY_WARP_STAR_SPAWN_X_OFFSET) = sx;
    *(volatile uint16_t *)(uintptr_t)(MOCK_WARP_STAR_ADDR + KIRBY_WARP_STAR_SPAWN_Y_OFFSET) = sy;
}

static void reset_visits(void) {
    uint32_t i;
    memset(low_mem, 0, 0x1000u);
    recorded_count = 0u;
    memset(recorded_rooms, 0, sizeof(recorded_rooms));
    for (i = 0u; i < 8u; ++i) {
        *(volatile uint16_t *)(uintptr_t)(KIRBY_TBL_ROOM_PROPS + (909u + i) * 40u + 36u) = (uint16_t)(270u + i);
    }
    *(volatile uint16_t *)(uintptr_t)(KIRBY_TBL_ROOM_PROPS + 918u * 40u + 36u) = 278u;
    *(volatile uint16_t *)(uintptr_t)(KIRBY_TBL_ROOM_PROPS + 919u * 40u + 36u) = 279u;
}

int main(void) {
    uint32_t i;
    low_mem = (uint8_t *)mmap(
        NULL, 0x20000u, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
    CHECK(low_mem != MAP_FAILED);
    memset(low_mem, 0, 0x20000u);

    /* Pure runtime logic header contracts */
    CHECK(ap_dark_mind_eye_skip_is_enabled(AP_DARK_MIND_EYE_SKIP_OFF) == 0u);
    CHECK(ap_dark_mind_eye_skip_is_enabled(AP_DARK_MIND_EYE_SKIP_ON) == 1u);
    CHECK(ap_dark_mind_eye_skip_is_enabled(0x00000000u) == 0u);
    CHECK(ap_dark_mind_eye_skip_is_enabled(0xFFFFFFFFu) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_redirect(AP_DARK_MIND_EYE_SKIP_OFF, 801u, 909u) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_redirect(AP_DARK_MIND_EYE_SKIP_ON, 801u, 909u) == 1u);
    CHECK(ap_dark_mind_eye_skip_should_redirect(AP_DARK_MIND_EYE_SKIP_ON, 801u, 101u) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_redirect(AP_DARK_MIND_EYE_SKIP_ON, 911u, 912u) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_backfill_visits(AP_DARK_MIND_EYE_SKIP_OFF, 919u, 1u) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_backfill_visits(AP_DARK_MIND_EYE_SKIP_ON, 919u, 0u) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_backfill_visits(AP_DARK_MIND_EYE_SKIP_ON, 918u, 1u) == 0u);
    CHECK(ap_dark_mind_eye_skip_should_backfill_visits(AP_DARK_MIND_EYE_SKIP_ON, 919u, 1u) == 1u);
    CHECK(ap_dark_mind_eye_skip_skipped_room_at(0u) == 909u);
    CHECK(ap_dark_mind_eye_skip_skipped_room_at(7u) == 916u);
    CHECK(ap_dark_mind_eye_skip_skipped_room_at(8u) == 0u);

    /* Warp Star OFF: leaves Central Circle DM Warp Star -> 909 (16, 16) intact */
    gApDarkMindEyeSkipConfig = AP_DARK_MIND_EYE_SKIP_OFF;
    setup_warp_star(801u, 909u, 16u, 16u);
    CHECK(ap_on_warp_star_transition((void *)(uintptr_t)MOCK_WARP_STAR_ADDR, 1u) == 1u);
    CHECK(last_ws_dest == 909u && last_ws_sx == 16u && last_ws_sy == 16u);

    /* Warp Star ON: redirects 801 -> 909 directly to 918 at (4, 4), preserves on repeat call */
    gApDarkMindEyeSkipConfig = AP_DARK_MIND_EYE_SKIP_ON;
    setup_warp_star(801u, 909u, 16u, 16u);
    CHECK(ap_on_warp_star_transition((void *)(uintptr_t)MOCK_WARP_STAR_ADDR, 1u) == 1u);
    CHECK(last_ws_dest == 918u && last_ws_sx == 4u && last_ws_sy == 4u && last_ws_human == 1u);
    CHECK(ap_on_warp_star_transition((void *)(uintptr_t)MOCK_WARP_STAR_ADDR, 0u) == 1u);
    CHECK(last_ws_dest == 918u && last_ws_sx == 4u && last_ws_sy == 4u && last_ws_human == 0u);

    /* Warp Star ON: unrelated warps (911->912, 801->101) stay unchanged */
    setup_warp_star(911u, 912u, 10u, 8u);
    CHECK(ap_on_warp_star_transition((void *)(uintptr_t)MOCK_WARP_STAR_ADDR, 1u) == 1u);
    CHECK(last_ws_dest == 912u && last_ws_sx == 10u && last_ws_sy == 8u);

    /* Room 919 backfill ON with active epoch and arts == 0 (regression check for epoch fix) */
    reset_visits();
    gApDarkMindEyeSkipConfig = AP_DARK_MIND_EYE_SKIP_ON;
    mock_epoch = 7u;
    mock_arts = 0u;
    ap_record_room_visit_for_reward_art(919u, (void *)(uintptr_t)KIRBY_STRUCTS_ADDR);
    CHECK(recorded_count == 9u);
    CHECK(recorded_rooms[0] == 919u);
    for (i = 0u; i < 8u; ++i) {
        CHECK(recorded_rooms[1u + i] == (uint16_t)(909u + i));
        CHECK((AP_NATIVE_VISITS[270u + i] & AP_VISIT_NATIVE_BIT) != 0u);
    }
    CHECK((AP_NATIVE_VISITS[279u] & AP_VISIT_NATIVE_BIT) != 0u);
    CHECK(AP_VISIT_PENDING->epoch == 0u && AP_VISIT_PENDING->room == 0u);

    /* Room 918 entry does NOT backfill 909..916 early */
    reset_visits();
    ap_record_room_visit_for_reward_art(918u, (void *)(uintptr_t)KIRBY_STRUCTS_ADDR);
    CHECK(recorded_count == 1u && recorded_rooms[0] == 918u);
    CHECK((AP_NATIVE_VISITS[270u] & AP_VISIT_NATIVE_BIT) == 0u);

    /* Epoch == 0 does NOT backfill */
    reset_visits();
    mock_epoch = 0u;
    ap_record_room_visit_for_reward_art(919u, (void *)(uintptr_t)KIRBY_STRUCTS_ADDR);
    CHECK(recorded_count == 1u && recorded_rooms[0] == 919u);
    CHECK((AP_NATIVE_VISITS[270u] & AP_VISIT_NATIVE_BIT) == 0u);

    /* Non-P1 Kirby pointer does NOT backfill */
    reset_visits();
    mock_epoch = 7u;
    ap_record_room_visit_for_reward_art(919u, (void *)(uintptr_t)MOCK_ALT_KIRBY_ADDR);
    CHECK(recorded_count == 1u && recorded_rooms[0] == 919u);
    CHECK((AP_NATIVE_VISITS[270u] & AP_VISIT_NATIVE_BIT) == 0u);

    /* Disabled mode does NOT backfill room 919 */
    reset_visits();
    gApDarkMindEyeSkipConfig = AP_DARK_MIND_EYE_SKIP_OFF;
    ap_record_room_visit_for_reward_art(919u, (void *)(uintptr_t)KIRBY_STRUCTS_ADDR);
    CHECK(recorded_count == 1u && recorded_rooms[0] == 919u);
    CHECK((AP_NATIVE_VISITS[270u] & AP_VISIT_NATIVE_BIT) == 0u);

    return 0;
}
'''
    src = tmp_path / "dark_mind_eye_skip_contract.c"
    exe = tmp_path / "dark_mind_eye_skip_contract"
    src.write_text(harness, encoding="utf-8")
    compiled = subprocess.run(
        [compiler, *_GCC_STRICT_FLAGS, "-I", str(PAYLOAD_DIR), str(src), "-o", str(exe)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    result = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"C contract failed ({result.returncode}): {result.stderr}"


@pytest.mark.asyncio
async def test_goal_and_full_completion_safety() -> None:
    # Entering room 918 or 919 without defeating Dark Mind does not trigger goal 0 or goal 5.
    client = KirbyAmClient()
    client.initialize_client()
    ctx = SimpleNamespace(game=KirbyAmClient.game, slot_data={"goal": 0})
    with patch.object(client, "_native_addr", side_effect=lambda name: 0x02020000):
        assert await client._native_goal_signal_active(ctx, 0, ai_state_override=0) is False  # type: ignore[arg-type]
        assert await client._native_goal_signal_active(ctx, 5, ai_state_override=0) is False  # type: ignore[arg-type]

    # Native 100% completion still fails closed if room 909..916 (doors_idx 270..277) were skipped
    # and NOT backfilled, and also fails closed while ai_state == 0 even after backfill.
    values = complete_native()
    visits = bytearray(values[2])
    for doors_idx in range(270, 278):
        assert doors_idx in ROOM_INDICES
        visits[doors_idx * 2:doors_idx * 2 + 2] = bytes(2)
    missing_backfill = list(values)
    missing_backfill[2] = bytes(visits)
    prog_missing = native_progress(missing_backfill)
    assert prog_missing is not None
    assert prog_missing.complete is False

    # Simulated room-919 backfill restores 270..277; still incomplete before Dark Mind defeat (ai_state=0).
    for doors_idx in range(270, 278):
        visits[doors_idx * 2:doors_idx * 2 + 2] = b"\x00\x80"
    backfilled_before_clear = list(values)
    backfilled_before_clear[2] = bytes(visits)
    backfilled_before_clear[5] = (0).to_bytes(4, "little")
    prog_before_clear = native_progress(backfilled_before_clear)
    assert prog_before_clear is None or not prog_before_clear.complete

    # Once Dark Mind Shooter Finale completes (ai_state=9999) with all obligations met, 100% succeeds.
    backfilled_after_clear = list(backfilled_before_clear)
    backfilled_after_clear[5] = (9999).to_bytes(4, "little")
    prog_after_clear = native_progress(backfilled_after_clear)
    assert prog_after_clear is not None
    assert prog_after_clear.complete is True


@pytest.mark.parametrize("enabled", [False, True])
def test_universal_tracker_roundtrip_and_legacy_slot_fallback(enabled: bool) -> None:
    mw = setup_multiworld(KirbyAmWorld, seed=585, options={"skip_to_dark_mind_eye": enabled})
    slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    assert slot["skip_to_dark_mind_eye"] is enabled
    assert slot["tracker"]["options"]["skip_to_dark_mind_eye"] == (1 if enabled else 0)

    rebuilt = reconstruct(slot)
    rebuilt_world = rebuilt.worlds[1]
    assert isinstance(rebuilt_world, KirbyAmWorld)
    assert bool(rebuilt_world.options.skip_to_dark_mind_eye.value) is enabled

    # Legacy schema-3 slot_data lacking skip_to_dark_mind_eye defaults safely without failing validation.
    legacy_slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    legacy_slot["tracker"]["options"].pop("skip_to_dark_mind_eye", None)
    tracker = validate_tracker_data(legacy_slot)
    assert "skip_to_dark_mind_eye" not in tracker["options"]
    rebuilt_legacy = reconstruct(legacy_slot)
    rebuilt_legacy_world = rebuilt_legacy.worlds[1]
    assert isinstance(rebuilt_legacy_world, KirbyAmWorld)
    assert bool(rebuilt_legacy_world.options.skip_to_dark_mind_eye.value) is False
