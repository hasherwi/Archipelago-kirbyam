"""Executable C behavior tests for transition-attempt classification helpers."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest


_PAYLOAD_DIR = Path(__file__).resolve().parents[1] / "kirby_ap_payload"


def _native_c_compiler() -> str | None:
    return shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")


def test_transition_attempt_policy_executes_from_payload_header() -> None:
    compiler = _native_c_compiler()
    if compiler is None:
        pytest.skip("no native C compiler available for payload transition policy contract")
    assert compiler is not None

    harness = r'''
#include <stdint.h>
#include "transition_runtime_logic.h"

#define CHECK(condition, code) do { if (!(condition)) return (code); } while (0)

int main(void) {
    /* Idle door contact and non-human helper calls are not player attempts. */
    CHECK(!ap_transition_is_human_up_attempt(0u, 1u, 0u), 1);
    CHECK(!ap_transition_is_human_up_attempt(1u, 1u, 0x40u), 2);
    CHECK(!ap_transition_is_human_up_attempt(0u, 0u, 0x40u), 3);
    CHECK(ap_transition_is_human_up_attempt(0u, 1u, 0x40u), 4);
    CHECK(ap_transition_is_human_up_attempt(1u, 2u, 0xC0u), 5);

    /* Explicit helper telemetry also requires an exact destination and spawn. */
    CHECK(!ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0201u, 3u, 4u), 6);
    CHECK(!ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0200u, 3u, 5u), 7);
    CHECK(ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0200u, 3u, 4u), 8);

    CHECK(!(
        ap_transition_is_human_up_attempt(1u, 1u, 0x40u)
        && ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0200u, 3u, 4u)
    ), 9);
    CHECK(!(
        ap_transition_is_human_up_attempt(0u, 1u, 0u)
        && ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0200u, 3u, 4u)
    ), 10);
    CHECK(!(
        ap_transition_is_human_up_attempt(0u, 1u, 0x40u)
        && ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0200u, 3u, 5u)
    ), 11);
    CHECK(
        ap_transition_is_human_up_attempt(0u, 1u, 0x40u)
        && ap_transition_matches_special_tile(0x0200u, 3u, 4u, 0x0200u, 3u, 4u),
        12
    );
    return 0;
}
'''

    with tempfile.TemporaryDirectory(prefix="kirbyam-transition-contract-") as tmpdir:
        tmp = Path(tmpdir)
        source = tmp / "transition_contract.c"
        executable = tmp / ("transition_contract.exe" if os.name == "nt" else "transition_contract")
        source.write_text(harness, encoding="utf-8")

        compile_result = subprocess.run(
            [
                compiler,
                "-std=c99",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(_PAYLOAD_DIR),
                str(source),
                "-o",
                str(executable),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert compile_result.returncode == 0, compile_result.stdout + compile_result.stderr

        run_result = subprocess.run([str(executable)], check=False, capture_output=True, text=True)
        assert run_result.returncode == 0, run_result.stdout + run_result.stderr


def test_room_rando_runtime_logic_executes_from_payload_header() -> None:
    compiler = _native_c_compiler()
    if compiler is None:
        pytest.skip("no native C compiler available for room_rando runtime logic contract")
    assert compiler is not None

    harness = r'''
#include <stdint.h>
#include <string.h>
#include "room_rando_runtime_logic.h"

#define CHECK(condition, code) do { if (!(condition)) return (code); } while (0)

int main(void) {
    ApRoomRandoConfig cfg;
    memset(&cfg, 0, sizeof(cfg));
    CHECK(!ap_room_rando_is_enabled(&cfg), 1);

    cfg.magic = AP_ROOM_RANDO_MAGIC;
    cfg.version = AP_ROOM_RANDO_VERSION;
    cfg.enabled = 1u;
    CHECK(ap_room_rando_is_enabled(&cfg), 2);
    CHECK(ap_room_rando_is_enabled(0) == 0u, 3);

    /* Unsigned cannon spawn fixup handles coordinates >= 128 without int8 sign-extension. */
    uint8_t kirby_buf[0x120];
    memset(kirby_buf, 0xFF, sizeof(kirby_buf));
    ap_room_rando_fixup_cannon_spawn(kirby_buf, 135u, 9u);
    CHECK(*(uint16_t *)(kirby_buf + AP_KIRBY_STRUCT_DEST_SPAWN_X_OFFSET) == 135u, 4);
    CHECK(*(uint16_t *)(kirby_buf + AP_KIRBY_STRUCT_DEST_SPAWN_Y_OFFSET) == 9u, 5);

    ap_room_rando_fixup_cannon_spawn(kirby_buf, 255u, 19u);
    CHECK(*(uint16_t *)(kirby_buf + AP_KIRBY_STRUCT_DEST_SPAWN_X_OFFSET) == 255u, 6);
    CHECK(*(uint16_t *)(kirby_buf + AP_KIRBY_STRUCT_DEST_SPAWN_Y_OFFSET) == 19u, 7);

    /* All 8 boss arenas and all 13 non-Rainbow Goal rooms are excluded from rainbow return gating. */
    static const uint16_t excluded[21] = {
        129u, 219u, 324u, 417u, 516u, 710u, 738u, 822u,
        135u, 148u, 214u, 224u, 326u, 413u, 420u,
        526u, 531u, 547u, 622u, 745u, 825u,
    };
    for (int i = 0; i < 21; i++) {
        CHECK(ap_room_rando_is_excluded_rainbow_return_source(excluded[i]) == 1u, 10 + i);
    }

    static const uint16_t ordinary[8] = {101u, 190u, 210u, 590u, 700u, 801u, 909u, 920u};
    for (int i = 0; i < 8; i++) {
        CHECK(ap_room_rando_is_excluded_rainbow_return_source(ordinary[i]) == 0u, 40 + i);
    }
    return 0;
}
'''

    with tempfile.TemporaryDirectory(prefix="kirbyam-room-rando-contract-") as tmpdir:
        tmp = Path(tmpdir)
        source = tmp / "room_rando_contract.c"
        executable = tmp / ("room_rando_contract.exe" if os.name == "nt" else "room_rando_contract")
        source.write_text(harness, encoding="utf-8")

        compile_result = subprocess.run(
            [
                compiler,
                "-std=c99",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(_PAYLOAD_DIR),
                str(source),
                "-o",
                str(executable),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert compile_result.returncode == 0, compile_result.stdout + compile_result.stderr

        run_result = subprocess.run([str(executable)], check=False, capture_output=True, text=True)
        assert run_result.returncode == 0, run_result.stdout + run_result.stderr
