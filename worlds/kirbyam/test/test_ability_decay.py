"""Tests for Optional Ability Decay Mode (#410)."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest

from Fill import distribute_items_restrictive
from test.general import gen_steps, setup_multiworld
from worlds.AutoWorld import call_all
from worlds.Files import APTokenTypes

from .. import KirbyAmWorld
from ..ability_decay import (
    ABILITY_DECAY_CONFIG_OFF,
    ABILITY_DECAY_CONFIG_ROM_OFFSET,
    ABILITY_DECAY_CONFIG_SIZE,
    ABILITY_DECAY_DEFAULT_TIMER,
    ABILITY_DECAY_DEFAULT_TRANSITIONS,
    ABILITY_DECAY_MARKER,
    ABILITY_DECAY_MODE_OFF,
    ABILITY_DECAY_MODE_TIMER,
    ABILITY_DECAY_MODE_TRANSITIONS,
    ABILITY_DECAY_STATE_MAGIC,
    ABILITY_DECAY_STATE_SIZE,
    decode_ability_decay_config,
    decode_ability_decay_state,
    encode_ability_decay_config,
    format_ability_decay_countdown,
    format_ability_decay_expired,
    format_ability_decay_pending,
)
from ..client import KirbyAmClient
from ..options import AbilityDecayMode, AbilityDecayTimer, AbilityDecayTransitions, KirbyAmOptions
from ..rom import write_tokens
from ..tracker import validate_tracker_data
from .test_rom_tokens import _DummyPatch, _make_world

WORLD_DIR = Path(__file__).resolve().parents[1]
_STATE_STRUCT = struct.Struct("<IBBBBIIIIIHHII")


def _pack_decay_state(
    *,
    magic: int = ABILITY_DECAY_STATE_MAGIC,
    mode: int = ABILITY_DECAY_MODE_TIMER,
    tracked_ability: int = 1,
    warning_stage: int = 0,
    pending_strip: int = 0,
    remaining_value: int = 3600,
    configured_limit: int = 3600,
    decay_event_counter: int = 0,
    last_decayed_ability: int = 0,
    last_decay_reason: int = 0,
    last_room: int = 101,
    last_epoch: int = 1,
) -> bytes:
    return _STATE_STRUCT.pack(
        magic,
        mode,
        tracked_ability,
        warning_stage,
        pending_strip,
        remaining_value,
        configured_limit,
        decay_event_counter,
        last_decayed_ability,
        last_decay_reason,
        last_room,
        0,
        last_epoch,
        0,
    )


def test_ability_decay_config_and_telemetry_codecs() -> None:
    """Verify binary config/telemetry roundtrip and strict bounds rejection."""
    assert len(ABILITY_DECAY_CONFIG_OFF) == ABILITY_DECAY_CONFIG_SIZE == 16
    assert ABILITY_DECAY_CONFIG_OFF[:8] == ABILITY_DECAY_MARKER
    off_cfg = decode_ability_decay_config(ABILITY_DECAY_CONFIG_OFF)
    assert off_cfg.mode == ABILITY_DECAY_MODE_OFF
    assert off_cfg.timer_seconds == ABILITY_DECAY_DEFAULT_TIMER
    assert off_cfg.transition_limit == ABILITY_DECAY_DEFAULT_TRANSITIONS

    raw_timer = encode_ability_decay_config(ABILITY_DECAY_MODE_TIMER, 45, 7)
    cfg = decode_ability_decay_config(raw_timer)
    assert cfg.mode == ABILITY_DECAY_MODE_TIMER
    assert cfg.timer_seconds == 45
    assert cfg.transition_limit == 7

    for bad_args in [
        (3, 60, 5),
        (ABILITY_DECAY_MODE_TIMER, 9, 5),
        (ABILITY_DECAY_MODE_TIMER, 301, 5),
        (ABILITY_DECAY_MODE_TRANSITIONS, 60, 0),
        (ABILITY_DECAY_MODE_TRANSITIONS, 60, 21),
    ]:
        with pytest.raises(ValueError):
            encode_ability_decay_config(*bad_args)

    with pytest.raises(ValueError, match="16 bytes"):
        decode_ability_decay_config(b"short")
    with pytest.raises(ValueError, match="marker"):
        decode_ability_decay_config(b"BADMARK!" + ABILITY_DECAY_CONFIG_OFF[8:])

    assert decode_ability_decay_state(b"\0" * 10) is None
    assert decode_ability_decay_state(b"\0" * ABILITY_DECAY_STATE_SIZE) is None
    parsed = decode_ability_decay_state(
        _pack_decay_state(
            mode=ABILITY_DECAY_MODE_TRANSITIONS,
            tracked_ability=18,
            warning_stage=2,
            remaining_value=2,
            configured_limit=5,
            decay_event_counter=3,
            last_decayed_ability=2,
            last_decay_reason=ABILITY_DECAY_MODE_TRANSITIONS,
        )
    )
    assert parsed is not None
    assert parsed.mode == ABILITY_DECAY_MODE_TRANSITIONS
    assert parsed.tracked_ability == 18
    assert parsed.warning_stage == 2
    assert parsed.decay_event_counter == 3

    assert (
        format_ability_decay_countdown("Sword", ABILITY_DECAY_MODE_TIMER, 1)
        == "Ability Decay: Sword fades in 1 second!"
    )
    assert (
        format_ability_decay_countdown("Sword", ABILITY_DECAY_MODE_TIMER, 10)
        == "Ability Decay: Sword fades in 10 seconds!"
    )
    assert (
        format_ability_decay_countdown("Beam", ABILITY_DECAY_MODE_TRANSITIONS, 1)
        == "Ability Decay: Beam fades in 1 room transition!"
    )
    assert (
        format_ability_decay_countdown("Beam", ABILITY_DECAY_MODE_TRANSITIONS, 3)
        == "Ability Decay: Beam fades in 3 room transitions!"
    )
    assert format_ability_decay_countdown("Fire", ABILITY_DECAY_MODE_TIMER, 0) is None
    assert format_ability_decay_pending("Mini") == "Ability Decay: Mini is ready to fade once safe!"
    assert (
        format_ability_decay_expired("Fire", ABILITY_DECAY_MODE_TIMER, 45, 5)
        == "Ability Decay: Lost Fire (45s timer expired)."
    )
    assert (
        format_ability_decay_expired("Ice", ABILITY_DECAY_MODE_TRANSITIONS, 60, 4)
        == "Ability Decay: Lost Ice (4 room transitions reached)."
    )


def test_ability_decay_generation_tokens_and_tracker_roundtrip() -> None:
    """Verify options, deterministic generation, ROM tokens, and UT passthrough."""
    assert "ability_decay_mode" in KirbyAmOptions.__annotations__
    assert "ability_decay_timer" in KirbyAmOptions.__annotations__
    assert "ability_decay_transitions" in KirbyAmOptions.__annotations__
    assert AbilityDecayMode.default == 0
    assert AbilityDecayTimer.default == 60
    assert AbilityDecayTransitions.default == 5

    # Default world writes disabled config marker.
    default_world = _make_world(0)
    default_patch = _DummyPatch()
    write_tokens(cast(Any, default_world), cast(Any, default_patch))
    default_writes = [
        (tt, payload) for tt, off, payload in default_patch.token_writes
        if off == ABILITY_DECAY_CONFIG_ROM_OFFSET
    ]
    assert default_writes == [(APTokenTypes.WRITE, ABILITY_DECAY_CONFIG_OFF)]

    slots: list[dict[str, Any]] = []
    tokens_list: list[list[tuple[int, int, bytes]]] = []
    for _ in range(2):
        mw = setup_multiworld(
            KirbyAmWorld,
            seed=41001,
            options={
                "ability_decay_mode": AbilityDecayMode.option_transitions,
                "ability_decay_timer": 30,
                "ability_decay_transitions": 4,
            },
        )
        distribute_items_restrictive(mw)
        call_all(mw, "post_fill")
        world = cast(KirbyAmWorld, mw.worlds[1])
        slot = json.loads(json.dumps(world.fill_slot_data()))
        slots.append(slot)
        patch_obj = _DummyPatch()
        write_tokens(world, cast(Any, patch_obj))
        tokens_list.append(patch_obj.token_writes)

    assert slots[0] == slots[1]
    assert tokens_list[0] == tokens_list[1]
    assert slots[0]["ability_decay_mode"] == AbilityDecayMode.option_transitions
    assert slots[0]["ability_decay_timer"] == 30
    assert slots[0]["ability_decay_transitions"] == 4

    decay_writes = [
        payload for _, off, payload in tokens_list[0]
        if off == ABILITY_DECAY_CONFIG_ROM_OFFSET
    ]
    assert decay_writes == [encode_ability_decay_config(ABILITY_DECAY_MODE_TRANSITIONS, 30, 4)]

    validated = validate_tracker_data(slots[0])
    assert validated["options"]["ability_decay_mode"] == AbilityDecayMode.option_transitions
    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slots[0])}
    setattr(rebuilt, "generation_is_fake", True)
    for step in gen_steps:
        call_all(rebuilt, step)
    restored = cast(KirbyAmWorld, rebuilt.worlds[1])
    assert restored.options.ability_decay_mode.value == AbilityDecayMode.option_transitions
    assert restored.options.ability_decay_timer.value == 30
    assert restored.options.ability_decay_transitions.value == 4

    with pytest.raises(Exception):
        AbilityDecayTimer.from_any(5)
    with pytest.raises(Exception):
        AbilityDecayTransitions.from_any(25)


def test_ability_decay_c_runtime_logic_host(tmp_path: Path) -> None:
    """Compile and run host C tests against ability_decay_runtime_logic.h."""
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("C compiler unavailable")
    assert cc is not None

    c_src = r"""
#include <assert.h>
#include <stdio.h>
#include "ability_decay_runtime_logic.h"

static void test_off_mode(void) {
    ApAbilityDecayConfig cfg = {
        AP_ABILITY_DECAY_MAGIC0, AP_ABILITY_DECAY_MAGIC1,
        AP_ABILITY_DECAY_MODE_OFF, 0u, 60u, 5u, 0u
    };
    ApAbilityDecayState st = {0};
    assert(ap_ability_decay_config_valid(&cfg) == 1u);
    assert(ap_ability_decay_configured_limit(&cfg) == 0u);
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 1u, 0u, 1u, 1u) == 0u);
    assert(st.magic == AP_ABILITY_DECAY_STATE_MAGIC);
    assert(st.mode == AP_ABILITY_DECAY_MODE_OFF);
    assert(st.tracked_ability == 0u);
}

static void test_timer_mode(void) {
    ApAbilityDecayConfig cfg = {
        AP_ABILITY_DECAY_MAGIC0, AP_ABILITY_DECAY_MAGIC1,
        AP_ABILITY_DECAY_MODE_TIMER, 0u, 15u, 5u, 0u
    };
    ApAbilityDecayState st = {0};
    /* First frame with Fire (1) initializes countdown to 15*60 = 900. */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 1u, 0u, 1u, 1u) == 0u);
    assert(st.tracked_ability == 1u);
    assert(st.remaining_value == 900u);
    assert(st.warning_stage == 0u);

    /* Paused frames do not advance countdown. */
    for (int i = 0; i < 120; i++) {
        assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 1u, 0u, 0u, 0u) == 0u);
    }
    assert(st.remaining_value == 900u);

    /* Step down to 10s warning boundary (600 frames left). */
    for (int i = 0; i < 300; i++) {
        assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 1u, 0u, 1u, 1u) == 0u);
    }
    assert(st.remaining_value == 600u);
    assert(st.warning_stage == 10u);

    /* Swapping ability to Ice (2) resets countdown to 900. */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 2u, 0u, 1u, 1u) == 0u);
    assert(st.tracked_ability == 2u);
    assert(st.remaining_value == 900u);

    /* Drain down to 0 while Mini tunnel defers stripping (can_strip=0). */
    for (int i = 0; i < 899; i++) {
        assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 2u, 0u, 1u, 0u) == 0u);
    }
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 2u, 0u, 1u, 0u) == 0u);
    assert(st.remaining_value == 0u);
    assert(st.pending_strip == 1u);
    assert(st.decay_event_counter == 0u);

    /* Safe frame releases pending strip and logs event. */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 2u, 0u, 1u, 1u) == 1u);
    assert(st.decay_event_counter == 1u);
    assert(st.last_decayed_ability == 2u);
    assert(st.last_decay_reason == AP_ABILITY_DECAY_MODE_TIMER);
    assert(st.tracked_ability == 0u);
    assert(st.pending_strip == 0u);
}

static void test_transitions_exemptions_and_epoch(void) {
    ApAbilityDecayConfig cfg = {
        AP_ABILITY_DECAY_MAGIC0, AP_ABILITY_DECAY_MAGIC1,
        AP_ABILITY_DECAY_MODE_TRANSITIONS, 0u, 60u, 3u, 0u
    };
    ApAbilityDecayState st = {0};

    /* Sleep (11) and Master (26) in Dark Mind rooms (909..919) are exempt. */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, AP_ABILITY_ID_SLEEP, 0u, 1u, 1u) == 0u);
    assert(st.tracked_ability == 0u);
    assert(ap_ability_decay_step(&cfg, &st, 1u, 912u, 6, AP_ABILITY_ID_MASTER, 0u, 1u, 1u) == 0u);
    assert(st.tracked_ability == 0u);

    /* Start Sword (18) in room 101 -> remaining=3, stage=3 (<=3 & <= limit). */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(st.remaining_value == 3u);
    assert(st.last_room == 101u);

    /* Same room never decrements transitions. */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(st.remaining_value == 3u);

    /* Cross 2 transitions: 102, 103. */
    assert(ap_ability_decay_step(&cfg, &st, 1u, 102u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(st.remaining_value == 2u && st.warning_stage == 2u);
    assert(ap_ability_decay_step(&cfg, &st, 1u, 103u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(st.remaining_value == 1u && st.warning_stage == 1u);

    /* Epoch change clears tracking cleanly. */
    assert(ap_ability_decay_step(&cfg, &st, 2u, 801u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(st.tracked_ability == 18u && st.remaining_value == 3u);

    /* Cross 3 transitions from 801 -> 101 -> 102 -> 103 to expire. */
    assert(ap_ability_decay_step(&cfg, &st, 2u, 101u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(ap_ability_decay_step(&cfg, &st, 2u, 102u, 6, 18u, 0u, 1u, 1u) == 0u);
    assert(ap_ability_decay_step(&cfg, &st, 2u, 103u, 6, 18u, 0u, 1u, 1u) == 1u);
    assert(st.decay_event_counter == 1u);
    assert(st.last_decayed_ability == 18u);
    assert(st.last_decay_reason == AP_ABILITY_DECAY_MODE_TRANSITIONS);
}

static void test_single_transition_limit(void) {
    ApAbilityDecayConfig cfg = {
        AP_ABILITY_DECAY_MAGIC0, AP_ABILITY_DECAY_MAGIC1,
        AP_ABILITY_DECAY_MODE_TRANSITIONS, 0u, 60u, 1u, 0u
    };
    ApAbilityDecayState st = {0};

    assert(ap_ability_decay_step(&cfg, &st, 1u, 101u, 6, 7u, 0u, 1u, 1u) == 0u);
    assert(st.remaining_value == 1u);
    assert(st.warning_stage == 1u);
    assert(ap_ability_decay_step(&cfg, &st, 1u, 102u, 6, 7u, 0u, 1u, 1u) == 1u);
    assert(st.decay_event_counter == 1u);
    assert(st.last_decayed_ability == 7u);
    assert(st.last_decay_reason == AP_ABILITY_DECAY_MODE_TRANSITIONS);
}

int main(void) {
    test_off_mode();
    test_timer_mode();
    test_transitions_exemptions_and_epoch();
    test_single_transition_limit();
    printf("ability decay C runtime verified\n");
    return 0;
}
"""
    cfile = tmp_path / "ability_decay_host.c"
    cfile.write_text(c_src, encoding="utf-8")
    exe = tmp_path / "ability_decay_host"
    comp = subprocess.run(
        [cc, "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-I", str(WORLD_DIR / "kirby_ap_payload"), str(cfile), "-o",
         str(exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "ability decay C runtime verified" in run.stdout


@pytest.mark.asyncio
async def test_client_ability_decay_telemetry_osd_and_dedup(mock_bizhawk_context: Any) -> None:
    """Verify client performs zero reads when off and deduplicates warning/expiry notices."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data = {"ability_decay_mode": 0}

    with patch("worlds.kirbyam.client.runtime.read", new_callable=AsyncMock) as mock_read:
        await client._poll_ability_decay_telemetry(mock_bizhawk_context)
    assert mock_read.await_count == 0

    mock_bizhawk_context.slot_data = {
        "ability_decay_mode": ABILITY_DECAY_MODE_TIMER,
        "ability_decay_timer": 30,
        "ability_decay_transitions": 5,
    }
    reads = [
        # First poll seeds counter=1 without replaying past expiration; shows 10s warning once.
        [_pack_decay_state(tracked_ability=18, warning_stage=10, remaining_value=600, decay_event_counter=1)],
        # Duplicate warning_stage=10 is suppressed.
        [_pack_decay_state(tracked_ability=18, warning_stage=10, remaining_value=570, decay_event_counter=1)],
        # Pending strip notice emitted once.
        [
            _pack_decay_state(
                tracked_ability=18, warning_stage=0, pending_strip=1, remaining_value=0, decay_event_counter=1
            )
        ],
        [
            _pack_decay_state(
                tracked_ability=18, warning_stage=0, pending_strip=1, remaining_value=0, decay_event_counter=1
            )
        ],
        # Decay completes (counter advances 1 -> 2).
        [
            _pack_decay_state(
                tracked_ability=0,
                warning_stage=0,
                pending_strip=0,
                remaining_value=0,
                decay_event_counter=2,
                last_decayed_ability=18,
                last_decay_reason=ABILITY_DECAY_MODE_TIMER,
            )
        ],
    ]
    shown: list[str] = []

    async def fake_display(_ctx: Any, message: str) -> None:
        shown.append(message)

    with (
        patch("worlds.kirbyam.client.runtime.read", new_callable=AsyncMock, side_effect=reads),
        patch.object(client, "_display_client_message", side_effect=fake_display),
    ):
        for _ in reads:
            await client._poll_ability_decay_telemetry(mock_bizhawk_context)

    assert shown == [
        "Ability Decay: Sword fades in 10 seconds!",
        "Ability Decay: Sword is ready to fade once safe!",
        "Ability Decay: Lost Sword (30s timer expired).",
    ]
