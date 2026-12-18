"""Regression, host C runtime, and client telemetry tests for Amnesia Trap (#1209)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from struct import pack
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from BaseClasses import ItemClassification
from NetUtils import NetworkItem

from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..amnesia import (
    AMNESIA_CLEAR_BOSS_EXEMPT,
    AMNESIA_CLEAR_DEATH,
    AMNESIA_CLEAR_EXPIRED,
    AMNESIA_CLEAR_NONE,
    AMNESIA_CLEAR_SESSION_RESET,
    AMNESIA_DURATION_FRAMES,
    AMNESIA_DURATION_SECONDS,
    AMNESIA_ITEM_ID,
    AMNESIA_ITEM_NAME,
    AMNESIA_MAX_FRAMES,
    AMNESIA_ROM_MARKER,
    AMNESIA_ROM_MARKER_OFFSET,
    AMNESIA_STATE_ADDRESS,
    AMNESIA_STATE_MAGIC,
    AMNESIA_STATE_SIZE,
    decode_amnesia_state,
    format_amnesia_seconds,
)
from ..client import KirbyAmClient
from ..data import data
from ..receipts import TRANSIENT_ITEM_IDS, receipt_key
from .test_receipt_journal import Mailbox, make_client, tick
from .test_universal_tracker import reconstruct

WORLD_DIR = Path(__file__).resolve().parents[1]
PAYLOAD_DIR = WORLD_DIR / "kirby_ap_payload"


def _pack_amnesia_state(
    *,
    magic: int = AMNESIA_STATE_MAGIC,
    active: int = 0,
    warning_stage: int = 0,
    last_blocked_ability: int = 0,
    last_clear_reason: int = 0,
    frames_remaining: int = 0,
    last_epoch: int = 1,
    trigger_count: int = 0,
    blocked_count: int = 0,
    clear_count: int = 0,
    reserved: int = 0,
) -> bytes:
    return pack(
        "<IBBBBIIIIII",
        magic,
        active,
        warning_stage,
        last_blocked_ability,
        last_clear_reason,
        frames_remaining,
        last_epoch,
        trigger_count,
        blocked_count,
        clear_count,
        reserved,
    )


def test_amnesia_catalog_reservation_and_ut_roundtrip() -> None:
    assert AMNESIA_ITEM_ID == 3860303
    assert AMNESIA_ITEM_NAME == "Amnesia Trap"
    entry = data.items[AMNESIA_ITEM_ID]
    assert entry.classification == ItemClassification.trap
    assert "Trap" in entry.tags
    assert entry.transient_receipt is True
    assert AMNESIA_ITEM_ID in TRANSIENT_ITEM_IDS
    assert len(AMNESIA_ROM_MARKER) == 4
    assert AMNESIA_STATE_ADDRESS == 0x0203B540

    mw = setup_multiworld(
        KirbyAmWorld,
        seed=1209,
        options={
            "enable_traps": 1,
            "trap_fill_percentage": 100,
            "exclude_trap_types": sorted(set(data.available_trap_item_labels) - {AMNESIA_ITEM_NAME}),
        },
    )
    pool_traps = {item.name for item in mw.itempool if item.trap}
    assert pool_traps == {AMNESIA_ITEM_NAME}
    slot_data = mw.worlds[1].fill_slot_data()
    rebuilt = reconstruct(slot_data)
    assert {item.name for item in rebuilt.itempool if item.trap} == {AMNESIA_ITEM_NAME}


def test_amnesia_state_codec_and_seconds_formatting() -> None:
    assert decode_amnesia_state(b"\x00" * AMNESIA_STATE_SIZE) is None
    assert decode_amnesia_state(b"\x00" * (AMNESIA_STATE_SIZE - 1)) is None

    raw = _pack_amnesia_state(
        active=1,
        warning_stage=1,
        last_blocked_ability=4,
        last_clear_reason=AMNESIA_CLEAR_NONE,
        frames_remaining=301,
        last_epoch=7,
        trigger_count=2,
        blocked_count=3,
        clear_count=1,
    )
    state = decode_amnesia_state(raw)
    assert state is not None
    assert state.active is True
    assert state.warning_stage == 1
    assert state.last_blocked_ability == 4
    assert state.last_clear_reason == AMNESIA_CLEAR_NONE
    assert state.frames_remaining == 301
    assert state.last_epoch == 7
    assert state.trigger_count == 2
    assert state.blocked_count == 3
    assert state.clear_count == 1

    assert format_amnesia_seconds(0) == 0
    assert format_amnesia_seconds(-5) == 0
    assert format_amnesia_seconds(1) == 1
    assert format_amnesia_seconds(60) == 1
    assert format_amnesia_seconds(61) == 2
    assert format_amnesia_seconds(AMNESIA_DURATION_FRAMES) == AMNESIA_DURATION_SECONDS
    assert format_amnesia_seconds(AMNESIA_MAX_FRAMES) == 60


def test_amnesia_runtime_logic_c_host(tmp_path: Path) -> None:
    """Verify amnesia_runtime_logic.h stacking, pausing, boss exemption, and clearing in C."""
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("C compiler unavailable")
    assert cc is not None

    c_src = r"""
#include <assert.h>
#include <stdio.h>
#include "amnesia_runtime_logic.h"

int main(void) {
    ApAmnesiaState st = {0};

    /* Initial activation gives 20s (1200 frames). */
    ap_amnesia_activate(&st, 1u);
    assert(st.magic == AP_AMNESIA_STATE_MAGIC);
    assert(st.active == 1u);
    assert(st.frames_remaining == 1200u);
    assert(st.warning_stage == 0u);
    assert(st.trigger_count == 1u);

    /* Blocking applies to P1 human Kirby only, and preserves Master in Dark Mind (909..919). */
    assert(ap_amnesia_should_block_ability(&st, 1u, 101u, 1u) == 1u);
    assert(ap_amnesia_should_block_ability(&st, 0u, 101u, 1u) == 0u);
    assert(ap_amnesia_should_block_ability(&st, 1u, 101u, 0u) == 0u);
    assert(ap_amnesia_should_block_ability(&st, 1u, 912u, AP_AMNESIA_MASTER_ABILITY_ID) == 0u);
    assert(ap_amnesia_should_block_ability(&st, 1u, 101u, AP_AMNESIA_MASTER_ABILITY_ID) == 1u);

    /* Record blocked ability increments counter cleanly. */
    ap_amnesia_record_blocked(&st, 4u);
    assert(st.last_blocked_ability == 4u);
    assert(st.blocked_count == 1u);

    /* Paused frames do not tick timer down. */
    for (int i = 0; i < 100; i++) {
        ap_amnesia_step(&st, 1u, 101u, 6, 0u);
    }
    assert(st.frames_remaining == 1200u);

    /* Stack twice -> caps cleanly at 60s (3600 frames). */
    ap_amnesia_activate(&st, 1u);
    assert(st.frames_remaining == 2400u);
    ap_amnesia_activate(&st, 1u);
    assert(st.frames_remaining == 3600u);
    ap_amnesia_activate(&st, 1u);
    assert(st.frames_remaining == 3600u);
    assert(st.trigger_count == 4u);

    /* Step down to 5s warning stage and through expiration. */
    for (int i = 0; i < 3300; i++) {
        ap_amnesia_step(&st, 1u, 101u, 6, 1u);
    }
    assert(st.active == 1u);
    assert(st.frames_remaining == 300u);
    assert(st.warning_stage == 1u);
    for (int i = 0; i < 300; i++) {
        ap_amnesia_step(&st, 1u, 101u, 6, 1u);
    }
    assert(st.active == 0u);
    assert(st.frames_remaining == 0u);
    assert(st.warning_stage == 0u);
    assert(st.last_clear_reason == AP_AMNESIA_CLEAR_EXPIRED);
    assert(st.clear_count == 1u);
    assert(ap_amnesia_should_block_ability(&st, 1u, 101u, 1u) == 0u);

    /* Death clears Amnesia immediately even when timer_tick_allowed is 0. */
    ap_amnesia_activate(&st, 1u);
    ap_amnesia_step(&st, 1u, 101u, 0, 0u);
    assert(st.active == 0u && st.last_clear_reason == AP_AMNESIA_CLEAR_DEATH && st.clear_count == 2u);

    /* Entering Dark Mind room (909..919) clears Amnesia. */
    ap_amnesia_activate(&st, 1u);
    ap_amnesia_step(&st, 1u, 910u, 6, 1u);
    assert(st.active == 0u && st.last_clear_reason == AP_AMNESIA_CLEAR_BOSS_EXEMPT && st.clear_count == 3u);

    /* Epoch change resets Amnesia cleanly while preserving monotonic counters. */
    ap_amnesia_activate(&st, 1u);
    ap_amnesia_step(&st, 2u, 101u, 6, 1u);
    assert(st.active == 0u && st.last_epoch == 2u);
    assert(st.last_clear_reason == AP_AMNESIA_CLEAR_SESSION_RESET && st.clear_count == 4u);

    printf("amnesia runtime logic verified\n");
    return 0;
}
"""
    cfile = tmp_path / "amnesia_logic_host.c"
    exe = tmp_path / "amnesia_logic_host"
    cfile.write_text(c_src, encoding="utf-8")
    comp = subprocess.run(
        [
            cc, "-std=gnu99", "-Wall", "-Wextra", "-Werror",
            "-Werror=return-type", "-Werror=implicit-function-declaration",
            "-Werror=implicit-int", "-Werror=int-conversion",
            "-Werror=incompatible-pointer-types",
            "-I", str(PAYLOAD_DIR), str(cfile), "-o", str(exe),
        ],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "amnesia runtime logic verified" in run.stdout


def test_amnesia_c_payload_integration_host(tmp_path: Path) -> None:
    """Compile real ability_decay.c + amnesia.c and test trap delivery, deferrals, and blocking."""
    cc = shutil.which("cc")
    if not cc or not sys.platform.startswith("linux"):
        pytest.skip("Linux mapped-memory host harness and C compiler required")
    assert cc is not None

    decay_src = (PAYLOAD_DIR / "ability_decay.c").read_text(encoding="utf-8")
    amnesia_src = (PAYLOAD_DIR / "amnesia.c").read_text(encoding="utf-8")

    # Strip conflicting stdint/local includes cleanly; generated_rom_symbols.h and headers live in PAYLOAD_DIR.
    for line in ('#include <stdint.h>', '#include "generated_rom_symbols.h"', '#include "copy_room.h"',
                 '#include "ability_decay.h"', '#include "amnesia.h"'):
        amnesia_src = amnesia_src.replace(line, "")
        decay_src = decay_src.replace(line, "")

    combined = decay_src + "\n" + amnesia_src
    fn_replacements = (
        ("KIRBY_FN_KIRBY_SET_HURTBOX_THUMB", "(uintptr_t)&stub_set_box"),
        ("KIRBY_FN_KIRBY_SET_HITBOX_THUMB", "(uintptr_t)&stub_set_box"),
        ("KIRBY_FN_HUD_LOAD_ABILITY_ICON_THUMB", "(uintptr_t)&stub_hud_icon"),
        ("KIRBY_FN_HUD_SHOW_ABILITY_BOX_THUMB", "(uintptr_t)&stub_hud_box"),
        ("KIRBY_FN_HUD_RESET_ABILITY_TIMER_THUMB", "(uintptr_t)&stub_void_kirby"),
        ("KIRBY_FN_KIRBY_CLEANUP_ABILITY_OBJ_THUMB", "(uintptr_t)&stub_void_kirby"),
        ("KIRBY_FN_KIRBY_RELOAD_ABILITY_SPRITE_THUMB", "(uintptr_t)&stub_void_kirby"),
        ("KIRBY_FN_REFRESH_KIRBY_PALETTE_THUMB", "(uintptr_t)&stub_refresh_palette"),
        ("KIRBY_FN_KIRBY_START_WATER_MOVEMENT_THUMB", "(uintptr_t)&stub_void_kirby"),
        ("KIRBY_FN_KIRBY_ENTER_AIRBORNE_FALL_THUMB", "(uintptr_t)&stub_void_kirby"),
        ("KIRBY_FN_KIRBY_ENTER_GROUNDED_IDLE_THUMB", "(uintptr_t)&stub_void_kirby"),
        ("KIRBY_FN_M4A_SONG_NUM_START_THUMB", "(uintptr_t)&stub_song"),
    )
    for macro, replacement in fn_replacements:
        combined = combined.replace(macro, replacement)

    host = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>

#include "generated_rom_symbols.h"
#include "ability_decay.h"
#include "amnesia.h"

static uint32_t stub_epoch_val = 1u;
uint32_t ap_copy_room_epoch(void) { return stub_epoch_val; }

static unsigned icon_calls = 0u;
static uint8_t last_icon = 0xFFu;
static unsigned box_calls = 0u;
static uint8_t last_box = 0xFFu;
static unsigned song_calls = 0u;
static uint16_t last_song = 0u;
static unsigned cleanup_calls = 0u;

static void stub_set_box(void *k, int32_t a, int32_t b, int32_t c, int32_t d) {
    (void)k; (void)a; (void)b; (void)c; (void)d;
}
static void stub_hud_icon(uint8_t icon) { icon_calls++; last_icon = icon; }
static void stub_hud_box(uint8_t kind) { box_calls++; last_box = kind; }
static void stub_void_kirby(void *k) { (void)k; cleanup_calls++; }
static void stub_refresh_palette(uint8_t p) { (void)p; }
static void stub_song(uint16_t s) { song_calls++; last_song = s; }

#define U8(a)  (*(volatile uint8_t *)(uintptr_t)(a))
#define U16(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define U32(a) (*(volatile uint32_t *)(uintptr_t)(a))
""" + combined + r"""
static void setup_safe_kirby(uint8_t ability, uint16_t room, int8_t hp) {
    uint32_t k = KIRBY_EWRAM_KIRBYS;
    memset((void *)(uintptr_t)k, 0, 0x200u);
    U8(KIRBY_EWRAM_CURRENT_PLAYER) = 0u;
    U8(KIRBY_EWRAM_NUM_HUMAN_PLAYERS) = 1u;
    U32(KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS) = 0u;
    U16(KIRBY_EWRAM_CURRENT_ROOM) = room;
    U8(KIRBY_IWRAM_PAUSE_FLAGS) = 0u;
    U32(KIRBY_IWRAM_HUD_TASK) = 0x03001000u;
    U32(0x03001008u) = KIRBY_FN_HUD_TASK_MAIN_THUMB;

    U32(k + 0xCCu) = 0x03001200u;
    U16(k + 0x60u) = room;
    *(volatile int8_t *)(uintptr_t)(k + 0x100u) = hp;
    U8(k + 0x103u) = ability;
    U8(k + 0xDBu) = ability;
    U16(k + 0xD4u) = 0u;
    U32(k + 0x78u) = KIRBY_FN_KIRBY_GROUNDED_IDLE_THUMB;
}

int main(void) {
    assert(mmap((void*)0x02000000u, 0x40000u, PROT_READ|PROT_WRITE,
                MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED, -1, 0) != (void*)-1);
    assert(mmap((void*)0x03000000u, 0x8000u, PROT_READ|PROT_WRITE,
                MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED, -1, 0) != (void*)-1);

    assert(gApAmnesiaInfo[0] == 'A' && gApAmnesiaInfo[1] == 'P'
           && gApAmnesiaInfo[2] == 'A' && gApAmnesiaInfo[3] == '1');

    ap_amnesia_reset_state();
    volatile ApAmnesiaState *st = AP_AMNESIA_STATE_PTR;

    /* 1. Deferrals: Sleep, Mini tunnel, Dark Mind, paused, cutscene/hurt. */
    setup_safe_kirby(AP_ABILITY_ID_SLEEP, 101u, 6);
    assert(ap_trap_amnesia() == 0u && st->active == 0u);

    setup_safe_kirby(AP_ABILITY_ID_MINI, 101u, 6);
    U32(KIRBY_EWRAM_KIRBYS + 0x58u) = 0x400u;
    assert(ap_trap_amnesia() == 0u && st->active == 0u);

    setup_safe_kirby(1u, 912u, 6);
    assert(ap_trap_amnesia() == 0u && st->active == 0u);

    setup_safe_kirby(1u, 101u, 6);
    U8(KIRBY_IWRAM_PAUSE_FLAGS) = 1u;
    assert(ap_trap_amnesia() == 0u && st->active == 0u);

    /* 2. Safe Fire Kirby gets stripped without star, triggers HUD + SFX 0x81 + 20s block. */
    setup_safe_kirby(1u, 101u, 6);
    assert(ap_trap_amnesia() == 1u);
    assert(U8(KIRBY_EWRAM_KIRBYS + 0x103u) == 0u);
    assert(U8(KIRBY_EWRAM_KIRBYS + 0xDBu) == 0u);
    assert(st->active == 1u && st->frames_remaining == 1200u && st->trigger_count == 1u);
    assert(last_icon == 0u && last_box == 2u && last_song == 0x81u);

    /* 3. Blocks ability learning for P1 without blocking AI Kirby or Dark Mind Master. */
    unsigned prev_songs = song_calls;
    assert(ap_amnesia_filter_ability((const void *)(uintptr_t)KIRBY_EWRAM_KIRBYS, 4u) == 0u);
    assert(st->blocked_count == 1u && st->last_blocked_ability == 4u && song_calls == prev_songs + 1u);
    const void *ai_kirby = (const void *)(uintptr_t)(KIRBY_EWRAM_KIRBYS + 0x1A8u);
    assert(ap_amnesia_filter_ability(ai_kirby, 4u) == 4u);
    U16(KIRBY_EWRAM_CURRENT_ROOM) = 912u;
    assert(ap_amnesia_filter_ability((const void *)(uintptr_t)KIRBY_EWRAM_KIRBYS, 26u) == 26u);
    U16(KIRBY_EWRAM_CURRENT_ROOM) = 101u;

    /* 4. Poll freezes when paused/HUD-suspended, ticks during active play, clears on Dark Mind / expiry. */
    U8(KIRBY_IWRAM_PAUSE_FLAGS) = 1u;
    ap_amnesia_poll();
    assert(st->frames_remaining == 1200u);
    U8(KIRBY_IWRAM_PAUSE_FLAGS) = 0u;
    ap_amnesia_poll();
    assert(st->frames_remaining == 1199u);

    /* Entering Dark Mind clears active Amnesia cleanly. */
    U16(KIRBY_EWRAM_CURRENT_ROOM) = 912u;
    U16(KIRBY_EWRAM_KIRBYS + 0x60u) = 912u;
    ap_amnesia_poll();
    assert(st->active == 0u && st->last_clear_reason == AP_AMNESIA_CLEAR_BOSS_EXEMPT);

    /* 5. Normal Kirby (ability == 0) in safe state still triggers Amnesia with HUD flash + SFX 0x81. */
    setup_safe_kirby(0u, 101u, 6);
    prev_songs = song_calls;
    assert(ap_trap_amnesia() == 1u);
    assert(st->active == 1u && st->frames_remaining == 1200u && song_calls == prev_songs + 1u);

    /* Death clears active Amnesia even if HUD is inactive. */
    U32(KIRBY_IWRAM_HUD_TASK) = 0u;
    *(volatile int8_t *)(uintptr_t)(KIRBY_EWRAM_KIRBYS + 0x100u) = 0;
    ap_amnesia_poll();
    assert(st->active == 0u && st->last_clear_reason == AP_AMNESIA_CLEAR_DEATH);

    printf("amnesia C payload integration verified\n");
    return 0;
}
"""
    cfile = tmp_path / "amnesia_payload_host.c"
    exe = tmp_path / "amnesia_payload_host"
    cfile.write_text(host, encoding="utf-8")
    comp = subprocess.run(
        [
            cc, "-std=gnu99", "-Wall", "-Wextra", "-Werror",
            "-Werror=return-type", "-Werror=implicit-function-declaration",
            "-Werror=implicit-int", "-Werror=int-conversion",
            "-Werror=incompatible-pointer-types",
            "-Wno-int-to-pointer-cast", "-Wno-attributes",
            "-I", str(PAYLOAD_DIR), str(cfile), "-o", str(exe),
        ],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "amnesia C payload integration verified" in run.stdout


@pytest.mark.asyncio
async def test_amnesia_rejects_old_rom_before_reserving_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                mock_bizhawk_context: Any) -> None:
    monkeypatch.setattr("worlds.kirbyam.client.Utils.user_path", lambda *args: str(tmp_path / "receipts.sqlite3"))
    ctx = mock_bizhawk_context
    ctx.server_seed_name = "amnesia-marker-seed"
    ctx.auth = "amnesia-auth"
    ctx.items_received = [NetworkItem(AMNESIA_ITEM_ID, 3960566, 1, 4)]
    client = make_client(ctx)
    box = Mailbox(client)
    box.memory.pop(AMNESIA_ROM_MARKER_OFFSET)
    await tick(client, ctx, box, AsyncMock())
    assert not box.offers
    assert client._receipt_journal is not None
    assert not client._receipt_journal.pending()
    assert not client._receipt_journal.acknowledged(receipt_key(ctx.items_received, 0))
    assert "patch your seed with the current APWorld" in (client._receipt_error or "")


@pytest.mark.asyncio
async def test_client_amnesia_telemetry_osd_and_dedup(mock_bizhawk_context: Any) -> None:
    client = KirbyAmClient()
    client.initialize_client()
    state_addr = client._transport_addr("amnesia_state")
    assert state_addr == AMNESIA_STATE_ADDRESS

    snapshots: list[bytes] = [
        # Initial attach seeds existing counts without replaying stale notices.
        _pack_amnesia_state(active=0, last_epoch=1, trigger_count=1, blocked_count=1, clear_count=1),
        # Repeat baseline -> no notice.
        _pack_amnesia_state(active=0, last_epoch=1, trigger_count=1, blocked_count=1, clear_count=1),
        # New Amnesia trigger (20s).
        _pack_amnesia_state(active=1, last_epoch=1, frames_remaining=1200, trigger_count=2, blocked_count=1,
                            clear_count=1),
        # Duplicate tick at same counts -> no notice.
        _pack_amnesia_state(active=1, last_epoch=1, frames_remaining=1190, trigger_count=2, blocked_count=1,
                            clear_count=1),
        # Stacked extension (35s).
        _pack_amnesia_state(active=1, last_epoch=1, frames_remaining=2100, trigger_count=3, blocked_count=1,
                            clear_count=1),
        # Blocked Fire ability (#1).
        _pack_amnesia_state(active=1, last_epoch=1, frames_remaining=1800, trigger_count=3, blocked_count=2,
                            last_blocked_ability=1, clear_count=1),
        # 5s warning stage.
        _pack_amnesia_state(active=1, warning_stage=1, last_epoch=1, frames_remaining=300, trigger_count=3,
                            blocked_count=2, last_blocked_ability=1, clear_count=1),
        # Expired.
        _pack_amnesia_state(active=0, last_epoch=1, frames_remaining=0, trigger_count=3, blocked_count=2,
                            last_clear_reason=AMNESIA_CLEAR_EXPIRED, clear_count=2),
        # Re-triggered then cleared by death.
        _pack_amnesia_state(active=1, last_epoch=1, frames_remaining=1200, trigger_count=4, blocked_count=2,
                            clear_count=2),
        _pack_amnesia_state(active=0, last_epoch=1, frames_remaining=0, trigger_count=4, blocked_count=2,
                            last_clear_reason=AMNESIA_CLEAR_DEATH, clear_count=3),
        # Re-triggered across epoch 2, cleared in Dark Mind boss room.
        _pack_amnesia_state(active=1, last_epoch=2, frames_remaining=1200, trigger_count=5, blocked_count=2,
                            clear_count=3),
        _pack_amnesia_state(active=0, last_epoch=2, frames_remaining=0, trigger_count=5, blocked_count=2,
                            last_clear_reason=AMNESIA_CLEAR_BOSS_EXEMPT, clear_count=4),
        # Session reset clear emits no extra OSD message.
        _pack_amnesia_state(active=0, last_epoch=3, frames_remaining=0, trigger_count=5, blocked_count=2,
                            last_clear_reason=AMNESIA_CLEAR_SESSION_RESET, clear_count=5),
        # Hard emulator reset / savestate rollback resets monotonic counters; fresh trigger still displays.
        _pack_amnesia_state(active=0, last_epoch=1, frames_remaining=0, trigger_count=0, blocked_count=0,
                            clear_count=0),
        _pack_amnesia_state(active=1, last_epoch=1, frames_remaining=1200, trigger_count=1, blocked_count=0,
                            clear_count=0),
    ]
    it = iter(snapshots)
    displayed: list[str] = []

    async def fake_read(_ctx: Any, requests: list[tuple[int, int, str]]) -> list[bytes]:
        assert requests == [(state_addr, AMNESIA_STATE_SIZE, "System Bus")]
        return [next(it)]

    async def fake_display(_ctx: Any, msg: str) -> None:
        displayed.append(msg)

    with patch("worlds.kirbyam.client.runtime.read", side_effect=fake_read), \
         patch.object(client, "_display_client_message", side_effect=fake_display):
        for _ in snapshots:
            await client._poll_amnesia_telemetry(mock_bizhawk_context)

    assert displayed == [
        "Amnesia Trap! Copy abilities blocked for 20s",
        "Amnesia Trap! Extended to 35s",
        "Amnesia active (30s left) — cannot learn Fire!",
        "Amnesia wearing off (5s remaining)",
        "Amnesia wore off — copy abilities restored",
        "Amnesia Trap! Copy abilities blocked for 20s",
        "Amnesia cleared!",
        "Amnesia Trap! Copy abilities blocked for 20s",
        "Amnesia cleared!",
        "Amnesia Trap! Copy abilities blocked for 20s",
    ]
