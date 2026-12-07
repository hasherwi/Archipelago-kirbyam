"""Tests for Retain Ability on Hit (Issue #1132)."""

from __future__ import annotations

import importlib.util
import json
import random
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test.general import gen_steps, setup_multiworld
from worlds.AutoWorld import call_all
from worlds.Files import APTokenTypes

from .. import KirbyAmWorld
from ..ability_randomization import build_enemy_copy_ability_policy
from ..health import resolve_health_range
from ..options import AbilityRandomizationMode, KirbyAmOptions, OPTION_GROUPS, RetainAbilityOnHit
from ..retain_ability import (
    RETAIN_ABILITY_CONFIG_OFF,
    RETAIN_ABILITY_CONFIG_ON,
    RETAIN_ABILITY_CONFIG_ROM_OFFSET,
    retain_ability_config_bytes,
)
from ..rom import KirbyAmPatchExtension, KirbyAmProcedurePatch, write_tokens


PAYLOAD_DIR = Path(__file__).resolve().parents[1] / "kirby_ap_payload"


class _DummyPatch:
    def __init__(self) -> None:
        self.token_writes: list[tuple[int, int, bytes]] = []
        self.files: dict[str, bytes] = {}

    def write_token(self, token_type: int, address: int, payload: bytes) -> None:
        self.token_writes.append((token_type, address, payload))

    def get_token_binary(self) -> bytes:
        return b"dummy-token-binary"

    def write_file(self, name: str, data: bytes) -> None:
        self.files[name] = data


def _load_patch_rom() -> Any:
    spec = importlib.util.spec_from_file_location("kirbyam_patch_rom_retain_test", PAYLOAD_DIR / "patch_rom.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_world(*, retain_ability_on_hit: bool) -> SimpleNamespace:
    world = SimpleNamespace(
        auth=b"0123456789ABCDEF",
        options=SimpleNamespace(
            ability_randomization_mode=SimpleNamespace(value=AbilityRandomizationMode.option_off),
            ability_randomization_statues=SimpleNamespace(value=False),
            ability_gating=SimpleNamespace(value=1),
            minimum_health=SimpleNamespace(value=6),
            maximum_health=SimpleNamespace(value=10),
            room_sanity=SimpleNamespace(value=0),
            enemy_health_multiplier=SimpleNamespace(value=100),
            retain_ability_on_hit=SimpleNamespace(value=int(retain_ability_on_hit)),
        ),
    )
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(1132), AbilityRandomizationMode.option_off, include_boss_spawns=True, include_minibosses=True,
    )
    world._get_resolved_starting_kirby_color = lambda: (0, "Pink")
    world._starting_kirby_color_randomize_on_room_transition_enabled = lambda: False
    world._health_range = lambda: resolve_health_range()
    return world


def test_retain_ability_option_defaults_and_group() -> None:
    assert RetainAbilityOnHit.default == 0
    assert RetainAbilityOnHit.display_name == "Retain Ability on Hit"
    assert "retain_ability_on_hit" in KirbyAmOptions.__annotations__
    assert [group.name for group in OPTION_GROUPS if RetainAbilityOnHit in group.options] == [
        "Make the game easier"
    ]


@pytest.mark.parametrize("enabled,expected", [
    (False, RETAIN_ABILITY_CONFIG_OFF),
    (True, RETAIN_ABILITY_CONFIG_ON),
])
def test_write_tokens_encodes_retain_ability_config(enabled: bool, expected: bytes) -> None:
    assert retain_ability_config_bytes(enabled) == expected
    patch = _DummyPatch()
    write_tokens(cast(Any, _make_world(retain_ability_on_hit=enabled)), cast(Any, patch))
    assert (APTokenTypes.WRITE, RETAIN_ABILITY_CONFIG_ROM_OFFSET, expected) in patch.token_writes


def test_validate_retain_ability_base_guard_ordering_and_rejection() -> None:
    steps = KirbyAmProcedurePatch.procedure
    assert steps.index(("validate_retain_ability_base", [])) < steps.index(("apply_tokens", ["token_data.bin"]))

    rom = bytearray(RETAIN_ABILITY_CONFIG_ROM_OFFSET + 4)
    rom[RETAIN_ABILITY_CONFIG_ROM_OFFSET:RETAIN_ABILITY_CONFIG_ROM_OFFSET + 4] = RETAIN_ABILITY_CONFIG_OFF
    valid = bytes(rom)
    assert KirbyAmPatchExtension.validate_retain_ability_base(cast(Any, None), valid) is valid

    for bad_marker in (bytes(4), RETAIN_ABILITY_CONFIG_ON, b"\x02HAR", b"\xff\xff\xff\xff"):
        bad = bytearray(valid)
        bad[RETAIN_ABILITY_CONFIG_ROM_OFFSET:RETAIN_ABILITY_CONFIG_ROM_OFFSET + 4] = bad_marker
        with pytest.raises(ValueError, match="Retain Ability on Hit config marker missing"):
            KirbyAmPatchExtension.validate_retain_ability_base(cast(Any, None), bytes(bad))


def test_build_retain_ability_writes_validates_all_sites_and_targets() -> None:
    patch_rom = _load_patch_rom()
    rom = bytearray(0x400000)
    for offset, expected_hex, _, _ in patch_rom.RETAIN_ABILITY_DAMAGE_SITES:
        expected = bytes.fromhex(expected_hex)
        rom[offset:offset + len(expected)] = expected
    for offset, expected_hex, _, _ in patch_rom.RETAIN_ABILITY_PROLOGUE_HOOKS:
        expected = bytes.fromhex(expected_hex)
        rom[offset:offset + len(expected)] = expected
    for offset, _ in patch_rom.RETAIN_ABILITY_HURT_ANIM_FIXES:
        rom[offset:offset + 4] = patch_rom.RETAIN_ABILITY_HURT_ANIM_ORIGINAL

    damage_target = 0x0815E900
    prologue_targets = {
        "ap_retain_water_entry": 0x09003100,
        "ap_retain_recovery_hop_entry": 0x09003130,
        "ap_retain_ufo_hover_entry": 0x09003160,
    }
    writes = patch_rom.build_retain_ability_writes(rom, damage_target, prologue_targets)
    assert len(writes) == (
        len(patch_rom.RETAIN_ABILITY_DAMAGE_SITES)
        + len(patch_rom.RETAIN_ABILITY_PROLOGUE_HOOKS)
        + len(patch_rom.RETAIN_ABILITY_HURT_ANIM_FIXES)
    )

    for offset, _, mov_kirby_hex, _ in patch_rom.RETAIN_ABILITY_DAMAGE_SITES:
        replacement = writes[offset]
        assert replacement[:2] == bytes.fromhex(mov_kirby_hex)
        assert patch_rom.decode_thumb_bl_target(0x08000000 + offset + 2, replacement[2:]) == damage_target

    for offset, _, symbol, _ in patch_rom.RETAIN_ABILITY_PROLOGUE_HOOKS:
        assert writes[offset] == bytes.fromhex("00 4b 18 47") + (prologue_targets[symbol] | 1).to_bytes(4, "little")

    for offset, _ in patch_rom.RETAIN_ABILITY_HURT_ANIM_FIXES:
        assert writes[offset] == bytes.fromhex("0a 00 01 00")

    # Mutating any single validated retail byte must fail fast.
    for offset in writes:
        mutated = bytearray(rom)
        mutated[offset] ^= 0xFF
        with pytest.raises(SystemExit):
            patch_rom.build_retain_ability_writes(mutated, damage_target, prologue_targets)

    # Targets outside the verified payload/extension bounds must be rejected.
    with pytest.raises(SystemExit):
        patch_rom.build_retain_ability_writes(rom, 0x0815F688, prologue_targets)
    with pytest.raises(SystemExit):
        patch_rom.build_retain_ability_writes(
            rom, damage_target, {**prologue_targets, "ap_retain_water_entry": 0x09006FF4}
        )


@pytest.mark.parametrize("retain", [0, 1])
def test_retain_ability_slot_data_and_tracker_roundtrip(retain: int) -> None:
    original = setup_multiworld(KirbyAmWorld, seed=1132, options={"retain_ability_on_hit": retain})
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot["retain_ability_on_hit"] is bool(retain)
    assert slot["tracker"]["options"]["retain_ability_on_hit"] == retain

    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    rebuilt.generation_is_fake = True
    for step in gen_steps:
        call_all(rebuilt, step)
    assert cast(KirbyAmWorld, rebuilt.worlds[1]).options.retain_ability_on_hit.value == retain

    # Legacy tracker payloads that predate retain_ability_on_hit still restore cleanly as off.
    if retain == 0:
        legacy_slot = json.loads(json.dumps(slot))
        del legacy_slot["tracker"]["options"]["retain_ability_on_hit"]
        legacy_rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
        legacy_rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(legacy_slot)}
        legacy_rebuilt.generation_is_fake = True
        for step in gen_steps:
            call_all(legacy_rebuilt, step)
        assert cast(KirbyAmWorld, legacy_rebuilt.worlds[1]).options.retain_ability_on_hit.value == 0


def test_retain_ability_c_runtime_logic(tmp_path: Path) -> None:
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("Host C compiler unavailable")
    source = r'''
#include <stdint.h>
#include "retain_ability_runtime_logic.h"
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)

int main(void) {
    /* Only exact AP_RETAIN_ABILITY_CONFIG_ON enables retention. */
    CHECK(ap_retain_ability_is_enabled(AP_RETAIN_ABILITY_CONFIG_OFF) == 0u);
    CHECK(ap_retain_ability_is_enabled(AP_RETAIN_ABILITY_CONFIG_ON) == 1u);
    CHECK(ap_retain_ability_is_enabled(0u) == 0u);
    CHECK(ap_retain_ability_is_enabled(0xFFFFFFFFu) == 0u);
    CHECK(ap_retain_ability_is_enabled(AP_RETAIN_ABILITY_CONFIG_ON ^ 2u) == 0u);

    /* Disabled: every ability and player index keeps exact vanilla behavior. */
    for (unsigned ability = 0; ability <= 26; ++ability) {
        for (unsigned player = 0; player < 4; ++player) {
            CHECK(ap_retain_ability_effective_drop_ability(
                AP_RETAIN_ABILITY_CONFIG_OFF, (uint8_t)player, 1u, (uint8_t)ability) == ability);
            CHECK(ap_retain_ability_redirect_ufo_state(
                AP_RETAIN_ABILITY_CONFIG_OFF, (uint8_t)player, 1u, (uint8_t)ability) == 0u);
            CHECK(ap_retain_ability_needs_ufo_palette_restore(
                AP_RETAIN_ABILITY_CONFIG_OFF, (uint8_t)player, 1u, (uint8_t)ability, 126u) == 0u);
        }
    }

    /* Enabled: human players retain every non-Normal, non-Sleep ability; CPU Kirbys still drop. */
    for (unsigned humans = 1; humans <= 4; ++humans) {
        for (unsigned player = 0; player < 4; ++player) {
            uint8_t is_human = player < humans ? 1u : 0u;
            for (unsigned ability = 0; ability <= 26; ++ability) {
                uint8_t effective = ap_retain_ability_effective_drop_ability(
                    AP_RETAIN_ABILITY_CONFIG_ON, (uint8_t)player, (uint8_t)humans, (uint8_t)ability);
                if (is_human && ability != AP_RETAIN_ABILITY_NORMAL && ability != AP_RETAIN_ABILITY_SLEEP) {
                    CHECK(effective == AP_RETAIN_ABILITY_NORMAL);
                } else {
                    CHECK(effective == ability);
                }

                uint8_t ufo_redirect = ap_retain_ability_redirect_ufo_state(
                    AP_RETAIN_ABILITY_CONFIG_ON, (uint8_t)player, (uint8_t)humans, (uint8_t)ability);
                CHECK(ufo_redirect == ((is_human && ability == AP_RETAIN_ABILITY_UFO) ? 1u : 0u));

                CHECK(ap_retain_ability_needs_ufo_palette_restore(
                    AP_RETAIN_ABILITY_CONFIG_ON, (uint8_t)player, (uint8_t)humans, (uint8_t)ability, 0x37u) == 0u);
                CHECK(ap_retain_ability_needs_ufo_palette_restore(
                    AP_RETAIN_ABILITY_CONFIG_ON, (uint8_t)player, (uint8_t)humans, (uint8_t)ability, 0x38u)
                    == ((is_human && ability == AP_RETAIN_ABILITY_UFO) ? 1u : 0u));
            }
        }
    }
    return 0;
}
'''
    c_file = tmp_path / "test_retain_ability.c"
    exe = tmp_path / "test_retain_ability"
    c_file.write_text(source, encoding="utf-8")
    subprocess.run([cc, "-Wall", "-Wextra", "-Werror", "-I", str(PAYLOAD_DIR), str(c_file), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
