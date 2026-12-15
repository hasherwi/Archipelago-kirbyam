"""Regression tests for regional title-screen AP badge profiles, codegen, and state logic."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, cast

import pytest

from worlds.kirbyam import rom_profile
from worlds.kirbyam.kirby_ap_payload import generate_rom_profile

WORLD_DIR = Path(__file__).resolve().parents[1]
PAYLOAD_DIR = WORLD_DIR / "kirby_ap_payload"
PROFILES_DIR = WORLD_DIR / "rom_profiles"


def _load_raw_profile(region: str) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads((PROFILES_DIR / f"{region}.json").read_text(encoding="utf-8")),
    )


def test_all_regional_profiles_define_title_badge_ewram_and_readiness() -> None:
    expected_ready = {
        "us": (4, 0xFFFFFFFF, False),
        "us-vc": (4, 0xFFFFFFFF, False),
        "jp-rev1": (4, 0xFFFFFFFF, False),
        "eu": (4, 0x00000010, True),
        "eu-vc": (4, 0x00000010, True),
    }
    profiles = {p.region: p for p in rom_profile.all_rom_profiles()}
    assert set(expected_ready) <= set(profiles)

    for region, (offset, mask, invert) in expected_ready.items():
        profile = profiles[region]
        badge_state_addr = profile.ram_transport["title_badge_state"]
        perf_cache_addr = profile.ram_transport["perf_cache"]
        assert badge_state_addr == 0x0203B480
        assert badge_state_addr % 4 == 0
        assert badge_state_addr >= perf_cache_addr + 0x200
        assert badge_state_addr + 8 <= 0x02040000

        assert profile.title_badge_ready == rom_profile.TitleBadgeReadySpec(
            offset=offset,
            mask=mask,
            invert=invert,
        )
        pairs = {(cb.symbol, cb.native_function) for cb in profile.title_badge_callbacks}
        assert pairs == {
            ("ap_title_badge_main", "title_screen_main"),
            ("ap_title_badge_destroy", "title_screen_destroy"),
        }

        header = generate_rom_profile.render_c_header(profile)
        assert f"#define KIRBY_TRANSPORT_TITLE_BADGE_STATE 0x{badge_state_addr:08X}u" in header
        assert f"#define KIRBY_TITLE_BADGE_READY_OFFSET 0x{offset:08X}u" in header
        assert f"#define KIRBY_TITLE_BADGE_READY_MASK 0x{mask:08X}u" in header
        assert f"#define KIRBY_TITLE_BADGE_READY_INVERT {1 if invert else 0}u" in header


def test_rom_profile_rejects_invalid_title_badge_contracts() -> None:
    # Missing title_badge_state
    bad = _load_raw_profile("us")
    del bad["ram_transport"]["title_badge_state"]
    with pytest.raises(ValueError, match="title_badge_state"):
        rom_profile.parse_rom_profile(bad)

    # title_badge_state overlapping perf_cache 0x200-byte reservation
    bad = _load_raw_profile("us")
    bad["ram_transport"]["title_badge_state"] = "0x0203B47C"
    with pytest.raises(ValueError, match="overlaps perf_cache"):
        rom_profile.parse_rom_profile(bad)

    # Misaligned title_badge_ready.offset
    bad = _load_raw_profile("eu")
    bad["rom_hooks"]["title_badge_ready"]["offset"] = "0x06"
    with pytest.raises(ValueError, match="title_badge_ready.offset"):
        rom_profile.parse_rom_profile(bad)

    # Zero title_badge_ready.mask
    bad = _load_raw_profile("eu")
    bad["rom_hooks"]["title_badge_ready"]["mask"] = "0x0"
    with pytest.raises(ValueError, match="title_badge_ready.mask"):
        rom_profile.parse_rom_profile(bad)

    # Non-boolean title_badge_ready.invert
    bad = _load_raw_profile("eu")
    bad["rom_hooks"]["title_badge_ready"]["invert"] = 1
    with pytest.raises(ValueError, match="title_badge_ready.invert"):
        rom_profile.parse_rom_profile(bad)

    # Missing destroy callback in title_badge_callbacks
    bad = _load_raw_profile("us")
    bad["rom_hooks"]["title_badge_callbacks"] = [bad["rom_hooks"]["title_badge_callbacks"][0]]
    with pytest.raises(ValueError, match="title_badge_callbacks"):
        rom_profile.parse_rom_profile(bad)

    # Misaligned callback offset
    bad = copy.deepcopy(_load_raw_profile("jp-rev1"))
    bad["rom_hooks"]["title_badge_callbacks"][0]["offset"] = "0x149D1A"
    with pytest.raises(ValueError, match="4-byte aligned"):
        rom_profile.parse_rom_profile(bad)


def test_ap_payload_uses_ewram_state_and_profile_ready_predicate() -> None:
    payload_src = (PAYLOAD_DIR / "ap_payload.c").read_text(encoding="utf-8")
    assert '#include "title_badge_runtime_logic.h"' in payload_src
    assert "KIRBY_TRANSPORT_TITLE_BADGE_STATE" in payload_src
    assert "KIRBY_TITLE_BADGE_READY_OFFSET" in payload_src
    assert "KIRBY_TITLE_BADGE_READY_MASK" in payload_src
    assert "KIRBY_TITLE_BADGE_READY_INVERT" in payload_src
    assert "title + 0x0Cu" not in payload_src
    assert "ap_title_task_data(task) + 0x0Cu" not in payload_src


def test_title_badge_runtime_logic_host_c_lifecycles(tmp_path: Path) -> None:
    compiler = (
        None
        if os.name == "nt"
        else (shutil.which("cc") or shutil.which("clang") or shutil.which("gcc"))
    )
    if not compiler:
        compiler = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if not compiler:
        pytest.skip("requires a host C compiler")

    source = r"""
#include <stdint.h>
#include <string.h>
#include "title_badge_runtime_logic.h"

#define CHECK(cond) do { if (!(cond)) return __LINE__; } while (0)

static void set_u32(uint8_t *buf, uint32_t off, uint32_t val) {
    memcpy(buf + off, &val, sizeof(val));
}

int main(void) {
    /* 1. US / JP-Rev1 lifecycle: unk4 = 0 (fade-in) -> 1 (idle) -> 2 (exit).
     * Confirm +0x0C (JP sprites[0].tilesVram) is never modified. */
    uint8_t jp_title[0x144];
    memset(jp_title, 0, sizeof(jp_title));
    const uint32_t native_sprite0_vram = 0x06010400u;
    set_u32(jp_title, 0x0Cu, native_sprite0_vram);

    struct ApTitleBadgeState state = {0xDEADBEEFu, 0xCAFEBABEu};
    const uint32_t task_a = 0x03003A24u;

    /* Frame 0 resets stale EWRAM state; unk4 == 0 => not ready. */
    set_u32(jp_title, 0x00u, 0u);
    set_u32(jp_title, 0x04u, 0u);
    ap_title_badge_prepare_frame(&state, task_a, 0u);
    CHECK(state.owner_task == 0u && state.vram == 0u);
    CHECK(!ap_title_badge_is_ready(jp_title, 0x04u, 0xFFFFFFFFu, 0u));

    /* Fade-in completes: unk4 becomes 1 => ready, allocate once, preserve +0x0C. */
    set_u32(jp_title, 0x00u, 16u);
    set_u32(jp_title, 0x04u, 1u);
    ap_title_badge_prepare_frame(&state, task_a, 16u);
    CHECK(ap_title_badge_is_ready(jp_title, 0x04u, 0xFFFFFFFFu, 0u));
    state.owner_task = task_a;
    state.vram = 0x06013000u;

    /* Soft-reset with identical task pointer (frame_counter == 0) clears state. */
    ap_title_badge_prepare_frame(&state, task_a, 0u);
    CHECK(state.owner_task == 0u && state.vram == 0u);

    /* Re-acquire and verify wrong-task destroy does not free or clear owner. */
    state.owner_task = task_a;
    state.vram = 0x06013000u;
    CHECK(ap_title_badge_take_vram_for_destroy(&state, 0x03004000u) == 0u);
    CHECK(state.owner_task == task_a && state.vram == 0x06013000u);
    CHECK(ap_title_badge_take_vram_for_destroy(&state, task_a) == 0x06013000u);
    CHECK(state.owner_task == 0u && state.vram == 0u);

    uint32_t check_sprite0 = 0u;
    memcpy(&check_sprite0, jp_title + 0x0Cu, sizeof(check_sprite0));
    CHECK(check_sprite0 == native_sprite0_vram);

    /* 2. EU lifecycle: flags |= 0x50 on CreateTitleScreen, bit 0x10 clears after
     * fade-in (flags == 0x40), bit 0x40 clears at frame 75 (flags == 0x00),
     * language submenu sets 0x08, language reload sets 0x50 again, exit sets 0x20. */
    uint8_t eu_title[0x380];
    memset(eu_title, 0, sizeof(eu_title));
    set_u32(eu_title, 0x0Cu, native_sprite0_vram);

    /* Frame 0 (fade-in active: flags == 0x50 => bit 0x10 set => NOT ready). */
    set_u32(eu_title, 0x00u, 0u);
    set_u32(eu_title, 0x04u, 0x50u);
    ap_title_badge_prepare_frame(&state, task_a, 0u);
    CHECK(!ap_title_badge_is_ready(eu_title, 0x04u, 0x00000010u, 1u));

    /* Post-fade-in (flags == 0x40 => bit 0x10 clear => READY). */
    set_u32(eu_title, 0x00u, 16u);
    set_u32(eu_title, 0x04u, 0x40u);
    ap_title_badge_prepare_frame(&state, task_a, 16u);
    CHECK(ap_title_badge_is_ready(eu_title, 0x04u, 0x00000010u, 1u));
    state.owner_task = task_a;
    state.vram = 0x06014000u;

    /* Past 75-frame input lock (flags == 0x00 => bit 0x10 clear => STILL READY!). */
    set_u32(eu_title, 0x00u, 90u);
    set_u32(eu_title, 0x04u, 0x00u);
    ap_title_badge_prepare_frame(&state, task_a, 90u);
    CHECK(ap_title_badge_is_ready(eu_title, 0x04u, 0x00000010u, 1u));
    CHECK(state.vram == 0x06014000u);

    /* Language menu open (flags == 0x08 => READY) and fade-out (flags == 0x20 => READY). */
    set_u32(eu_title, 0x04u, 0x08u);
    CHECK(ap_title_badge_is_ready(eu_title, 0x04u, 0x00000010u, 1u));
    set_u32(eu_title, 0x04u, 0x20u);
    CHECK(ap_title_badge_is_ready(eu_title, 0x04u, 0x00000010u, 1u));

    /* Destroy frees VRAM once and preserves native sprites[0].tilesVram. */
    CHECK(ap_title_badge_take_vram_for_destroy(&state, task_a) == 0x06014000u);
    CHECK(ap_title_badge_take_vram_for_destroy(&state, task_a) == 0u);
    memcpy(&check_sprite0, eu_title + 0x0Cu, sizeof(check_sprite0));
    CHECK(check_sprite0 == native_sprite0_vram);

    return 0;
}
"""
    c_file = tmp_path / "test_title_badge.c"
    exe_file = tmp_path / ("test_title_badge.exe" if os.name == "nt" else "test_title_badge")
    c_file.write_text(source, encoding="utf-8")
    subprocess.run(
        [compiler, "-Wall", "-Wextra", "-Werror", f"-I{PAYLOAD_DIR}", str(c_file), "-o", str(exe_file)],
        check=True,
    )
    subprocess.run([str(exe_file)], check=True)
