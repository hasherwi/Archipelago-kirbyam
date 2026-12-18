"""Tests for optional Gate Master Ability unlock (Issue #1162)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from BaseClasses import ItemClassification
from NetUtils import NetworkItem
from test.general import setup_multiworld
from worlds._bizhawk.context import BizHawkClientCommandProcessor

from .. import KirbyAmWorld
from ..client import KirbyAmClient, _build_kirbyam_command_processor
from ..data import data
from ..enemy_ability_data import (
    ABILITY_NAME_TO_ID,
    ALL_GATEABLE_ABILITIES,
    GATEABLE_ENEMY_COPY_ABILITIES,
    OPTIONAL_GATEABLE_ABILITIES,
    validate_slot_ability_gates,
)
from ..master_source import CENTRAL_MASTER_SOURCE
from ..reward_art_types import KIRBY_NATIVE_ART_BY_ITEM_CODE, RewardArt, reward_art_for_item
from ..rom import _initial_ability_gate_mask
from ..rom_profile import DEFAULT_ROM_PROFILE
from ..tracker import SLOT_OPTION_NAMES, _OPTIONAL_TRACKER_OPTIONS
from ..traversal import SourcePolicy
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
    "-Wno-unused-local-typedefs",
]

_ABILITY_RUNTIME_FIELDS = (
    "ability_randomization_mode_runtime",
    "ability_randomization_seed_lo_runtime",
    "ability_randomization_seed_hi_runtime",
    "ability_randomization_no_ability_weight_runtime",
    "ability_randomization_allowed_mask_runtime",
    "ability_gate_mask_runtime",
    "ability_unlock_mask_runtime",
    "ability_randomization_rng_state_runtime",
)


def _extract_ap_apply_item(source: str) -> str:
    start = source.index("static HUB_EXT uint8_t ap_apply_item(")
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


def _written_u32_by_address(mock_write: AsyncMock) -> dict[int, int]:
    assert mock_write.await_args is not None
    writes: list[tuple[int, bytes, str]] = mock_write.await_args.args[1]
    return {
        address: int.from_bytes(payload, "little")
        for address, payload, domain in writes
        if domain == "System Bus"
    }


def _run_abilities(ctx: Any) -> list[str]:
    processor = _build_kirbyam_command_processor(BizHawkClientCommandProcessor)(ctx)
    with patch.object(processor, "output") as output:
        assert processor("/abilities") is True
    lines = [call.args[0] for call in output.call_args_list]
    assert lines[0] == f"Unlocked Abilities for {KirbyAmClient.game}"
    return lines[1:]


def test_master_ability_catalog_reservation_and_gem_reward_art() -> None:
    master_item = data.items[3860126]
    assert master_item.label == "Master Ability"
    assert master_item.classification == ItemClassification.progression
    assert "Abilities" in master_item.tags
    assert "Unique" in master_item.tags
    assert 3860126 not in KIRBY_NATIVE_ART_BY_ITEM_CODE

    world = setup_multiworld(
        KirbyAmWorld,
        seed=1162,
        options={"ability_gating": 0, "gate_master_ability": 1},
    ).worlds[1]
    created = world.create_item("Master Ability")
    assert created.code == 3860126
    assert reward_art_for_item(created, 1) == RewardArt.GEM

    abilities_raw = json.loads(
        (Path(__file__).resolve().parents[1] / "data" / "abilities.json").read_text(encoding="utf-8")
    )
    master_entry = abilities_raw["Master"]
    assert master_entry["unlock_item"] == "ABILITY_UNLOCK_MASTER"
    assert master_entry["optional_gate"] is True
    assert master_entry["enemy_copy_allowed"] is False
    assert master_entry["safe_to_gate"] is False

    assert len(GATEABLE_ENEMY_COPY_ABILITIES) == 25
    assert "Master" not in GATEABLE_ENEMY_COPY_ABILITIES
    assert OPTIONAL_GATEABLE_ABILITIES == ("Master",)
    assert len(ALL_GATEABLE_ABILITIES) == 26
    assert set(ALL_GATEABLE_ABILITIES) == set(GATEABLE_ENEMY_COPY_ABILITIES) | {"Master"}


@pytest.mark.parametrize(
    ("ability_gating", "gate_master", "expected_gateable", "expected_mask"),
    [
        (False, False, [], 0),
        (False, True, ["Master"], 1 << 26),
        (True, False, list(GATEABLE_ENEMY_COPY_ABILITIES), 0x03FFFFFE),
        (True, True, [*GATEABLE_ENEMY_COPY_ABILITIES, "Master"], 0x07FFFFFE),
    ],
)
def test_gating_combination_matrix_pool_slot_and_rom_mask(
    ability_gating: bool,
    gate_master: bool,
    expected_gateable: list[str],
    expected_mask: int,
) -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=4201,
        options={
            "ability_gating": int(ability_gating),
            "gate_master_ability": int(gate_master),
        },
    )
    world = mw.worlds[1]
    assert isinstance(world, KirbyAmWorld)
    slot_data = world.fill_slot_data()

    assert slot_data["ability_gating"] is ability_gating
    assert slot_data["gate_master_ability"] is gate_master
    assert slot_data["ability_gateable_abilities"] == expected_gateable
    validate_slot_ability_gates(slot_data)
    assert _initial_ability_gate_mask(world) == expected_mask

    pool_names = {item.name for item in mw.itempool}
    assert ("Master Ability" in pool_names) is gate_master
    assert ("Beam Ability" in pool_names) is ability_gating


def test_validate_slot_ability_gates_legacy_and_mismatch_cases() -> None:
    # Legacy slot_data omitting gate_master_ability defaults to False.
    validate_slot_ability_gates({
        "ability_gating": True,
        "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES),
    })
    validate_slot_ability_gates({
        "ability_gating": False,
        "ability_gateable_abilities": [],
    })

    bad_slots: list[dict[str, object]] = [
        {"ability_gating": False, "gate_master_ability": True, "ability_gateable_abilities": []},
        {"ability_gating": True, "gate_master_ability": True, "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES)},
        {"ability_gating": False, "gate_master_ability": False, "ability_gateable_abilities": ["Master"]},
        {"ability_gating": True, "gate_master_ability": False, "ability_gateable_abilities": [*GATEABLE_ENEMY_COPY_ABILITIES, "Master"]},
        {"ability_gating": False, "gate_master_ability": True, "ability_gateable_abilities": ["Beam", "Master"]},
    ]
    for slot in bad_slots:
        with pytest.raises(ValueError, match="Invalid Kirby ability gate catalog"):
            validate_slot_ability_gates(slot)


def test_random_starting_abilities_with_only_gate_master_ability() -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=5150,
        options={
            "ability_gating": 0,
            "gate_master_ability": 1,
            "random_starting_abilities": 1,
        },
    )
    precollected = [item.name for item in mw.precollected_items[1]]
    assert "Master Ability" in precollected
    assert "Master Ability" not in [item.name for item in mw.itempool]

    slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    rebuilt = reconstruct(slot)
    assert "Master Ability" in [item.name for item in rebuilt.precollected_items[1]]


@pytest.mark.parametrize("gate_master", [False, True])
def test_universal_tracker_roundtrip_and_legacy_default(gate_master: bool) -> None:
    assert "gate_master_ability" in SLOT_OPTION_NAMES
    assert "gate_master_ability" in _OPTIONAL_TRACKER_OPTIONS

    original = setup_multiworld(
        KirbyAmWorld,
        seed=1162,
        options={"ability_gating": 0, "gate_master_ability": int(gate_master)},
    )
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert slot["gate_master_ability"] is gate_master
    rebuilt = reconstruct(slot)
    rebuilt_world = rebuilt.worlds[1]
    assert isinstance(rebuilt_world, KirbyAmWorld)
    assert bool(rebuilt_world.options.gate_master_ability.value) is gate_master

    # Legacy slot omitting gate_master_ability and tracker key defaults cleanly to False.
    if not gate_master:
        legacy_slot = json.loads(json.dumps(slot))
        legacy_slot.pop("gate_master_ability")
        legacy_slot["tracker"]["options"].pop("gate_master_ability")
        rebuilt_legacy = reconstruct(legacy_slot)
        legacy_world = rebuilt_legacy.worlds[1]
        assert isinstance(legacy_world, KirbyAmWorld)
        assert bool(legacy_world.options.gate_master_ability.value) is False


def test_source_policy_grants_central_master_according_to_gating() -> None:
    ungated = SourcePolicy({"mode": 0}, gateable_abilities=GATEABLE_ENEMY_COPY_ABILITIES)
    assert ungated.grant(CENTRAL_MASTER_SOURCE, lambda _name: False).guaranteed == {"Master"}

    gated = SourcePolicy({"mode": 0}, gateable_abilities=("Master",))
    assert gated.grant(CENTRAL_MASTER_SOURCE, lambda _name: False).guaranteed == set()
    assert gated.grant(CENTRAL_MASTER_SOURCE, lambda name: name == "Master").guaranteed == {"Master"}


@pytest.mark.parametrize("ability_gating", [False, True])
@pytest.mark.parametrize("goal", ["dark_mind", "full_completion"])
def test_gate_master_ability_generation_without_self_lock(ability_gating: bool, goal: str) -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=9012,
        options={
            "ability_gating": int(ability_gating),
            "gate_master_ability": 1,
            "goal": goal,
        },
    )
    assert any(item.name == "Master Ability" for item in mw.itempool)
    assert mw.worlds[1].fill_slot_data()["gate_master_ability"] is True


def test_native_c_dark_mind_master_exemption_and_unlock(tmp_path: Path) -> None:
    compiler = shutil.which("cc") or shutil.which("gcc")
    if not compiler or not sys.platform.startswith("linux"):
        pytest.skip("requires Linux low-address test memory and a native C compiler")

    source = (PAYLOAD_DIR / "ap_payload.c").read_text(encoding="utf-8")
    names = (
        "ap_mix_u32",
        "ap_next_rng_u32",
        "ap_select_random_allowed_ability",
        "ap_is_locked_gated_ability",
        "ap_select_random_allowed_ability_excluding",
        "ap_enemy_seed_source_allows",
        "ap_enemy_restore_shuffled_ability",
        "ap_on_request_copy_ability_transition_c",
        "ap_on_start_copy_ability_transition",
        "ap_on_commit_copy_ability_transition",
    )
    functions = "\n\n".join(_function(source, name) for name in names)
    functions = functions.replace("noinline, long_call,", "noinline,")
    functions = functions.replace(
        '((KirbyCommitAbilityFn)KIRBY_FN_COMMIT_ABILITY_TRANSITION_THUMB)',
        'native_commit',
    )
    functions = functions.replace(
        '__asm__ volatile("mov %0, lr" : "=r"(caller_lr_snapshot));',
        'caller_lr_snapshot = test_start_caller_lr;',
    )
    constants = source[
        source.index("#define ABILITY_RANDOMIZATION_MODE_SHUFFLED"):
        source.rfind("\n", 0, source.index("uint32_t ap_mix_u32"))
    ]
    apply_item_src = _extract_ap_apply_item(source)

    harness = r'''
#define _GNU_SOURCE
#include <stdint.h>
#include <string.h>
#include "enemy_runtime_logic.h"
#include "statue_runtime_logic.h"

#define CHECK(c) do { if (!(c)) return __LINE__; } while (0)
#define HUB_EXT
#define KIRBY_ITEM_ID_BASE_OFFSET 3860000u
#define KIRBY_PLAYER_COUNT 4u
#define KIRBY_TRANSITIONING_ABILITY_OFFSET 0xDDu
#define KIRBY_ABILITY_MASK 0x1Fu
#define KIRBY_STRUCT_ROOM_OFFSET 0x60u
#define AP_PHONE_ITEM 3860501u
#define AP_COPY_ROOM_ITEM 3860500u
#define AP_SLEEP_ITEM 3860301u
#define AP_RANDOM_TELEPORT_ITEM 3860302u
#define AP_AMNESIA_ITEM 3860303u
#define AP_PROGRESSIVE_CELL_BATTERY_ITEM 3860502u
#define AP_COLOR_SPRAY_PAINT_BASE 3860032u
#define AP_CUSTOM_PALETTE_ITEM_BASE 3860700u
#define AP_RAINBOW_ROUTE_KEY_ITEM 3860056u
#define AP_RAINBOW_ROUTE_KEY_BIT 1u
#define AP_STARTING_MIRROR_ITEM 3860416u
#define AP_STARTING_MIRROR_ITEM_MASK 1u
#define AP_HUB_CONNECTION_ITEM_MASK_UNINITIALIZED 0xFFFFFFFFu

static uint32_t AP_ABILITY_RANDOMIZATION_MODE, AP_ABILITY_RANDOMIZATION_SEED_LO;
static uint32_t AP_ABILITY_RANDOMIZATION_SEED_HI, AP_ABILITY_RANDOMIZATION_NO_ABILITY_WEIGHT;
static uint32_t AP_ABILITY_RANDOMIZATION_ALLOWED_MASK, AP_ABILITY_RANDOMIZATION_RNG_STATE;
static uint32_t AP_ABILITY_GATE_MASK, AP_ABILITY_UNLOCK_MASK, gApRandomizeMinny;
static uint32_t AP_ABILITY_REROLL_SOURCE_ADDR, AP_ABILITY_REROLL_ABILITY_ID;
static uint32_t AP_ABILITY_REROLL_SOURCE_KIND, AP_ABILITY_REROLL_CALLSITE_PC;
static uint32_t AP_ABILITY_REROLL_KIRBY_INDEX, AP_ABILITY_REROLL_EVENT_COUNTER;
static uint32_t gApAbilityRandomizationStatueAllowedMask, test_start_caller_lr;
static uint32_t KIRBY_CURRENT_PLAYER, AP_DELIVERED_SHARD_BITFIELD, AP_SHARD_BITFIELD;
static uint32_t AP_DELIVERED_VITALITY_ITEM_BITS, KIRBY_SPRAY_PAINT_FLAGS;
static uint32_t KIRBY_MUSIC_PLAYER_AND_SHEETS_FLAGS;
static uint32_t AP_AREA_KEY_BITFIELD_RUNTIME, AP_HUB_CONNECTION_ITEM_MASK;
static uint8_t KIRBY_SHARD_FLAGS;
static const uint32_t gApEnemySourceConfig[9] = { AP_ENEMY_SOURCE_CONFIG_LEGACY };
static uint32_t requested_flags, started_count, committed_count;
static uint8_t mock_kirby[0x1A8];

static void native_request(void *k, uint32_t flags) { (void)k; requested_flags = flags; }
static void native_start(void *k) { (void)k; started_count++; }
static void native_commit(void *k) {
    uint8_t *bytes = (uint8_t *)k;
    bytes[0x103] = (uint8_t)(bytes[0xDD] & 0x1Fu);
    bytes[0xDD] = 0u;
    committed_count++;
}
static uint8_t ap_world_statue_mode(uint16_t r) { (void)r; return 1u; }
static uint8_t ap_amnesia_filter_ability(const void *k, uint8_t a) { (void)k; return a; }
static uint32_t ap_phone_owned(void) { return 0u; }
static uint32_t ap_copy_room_owned(void) { return 0u; }
static uint8_t ap_trap_sleep(void) { return 1u; }
static uint8_t ap_trap_random_teleport(void) { return 1u; }
static uint8_t ap_trap_amnesia(void) { return 1u; }
static void ap_grant_lives(uint32_t n) { (void)n; }
static void ap_unlock_area_map(uint32_t a) { (void)a; }
static uint32_t ap_vitality_item_bit(uint32_t id) { (void)id; return 0u; }
static void ap_grant_vitality_counter(void) {}
static void KIRBY_COLLECT_SOUND_PLAYER_FN(uint32_t idx) { (void)idx; }
static void ap_grant_small_food(void) {}
static uint8_t ap_grant_battery(void) { return 1u; }
static void ap_grant_max_tomato(void) {}
static uint8_t ap_invincibility_candy_ready(void) { return 1u; }
static void ap_grant_invincibility_candy(void) {}
static void ap_grant_energy_drink(void) {}
static void ap_grant_hunk_of_meat(void) {}
static void ap_trap_health_down(void) {}
static void ap_trap_life_down(void) {}
static void ap_trap_bomb(void) {}
static void ap_trap_battery_drain(void) {}
static void ap_trap_lives_wipeout(void) {}
static void ap_collect_small_chest_native(uint32_t chest_id) { (void)chest_id; }
static uint8_t ap_area_keys_enabled(void) { return 0u; }
static uint8_t ap_combined_area_keys_hub_enabled(void) { return 0u; }
static uint32_t ap_combined_hub_door_mask(uint32_t area_index) { (void)area_index; return 0u; }
static uint8_t ap_progress_receive_mask(uint32_t mask) { (void)mask; return 1u; }
static uint32_t ap_progress_owned(void) { return 0u; }
static void ap_project_hub_doors(uint32_t owned) { (void)owned; }
static uint8_t ap_progress_receive(uint32_t bit) { (void)bit; return 1u; }
static uint8_t ap_random_starting_mirror_enabled(void) { return 0u; }
static uint8_t ap_copy_room_receive_starting_mirror(void) { return 1u; }
static uint8_t ap_apply_collection_item(uint32_t rel_id, volatile uint32_t *paint, volatile uint32_t *sheet) {
    (void)rel_id; (void)paint; (void)sheet; return 0u;
}
#define KIRBY_REQUEST_ABILITY_TRANSITION_FN native_request
#define KIRBY_START_ABILITY_TRANSITION_FN native_start
''' + constants + functions + "\n\n" + apply_item_src + r'''
int main(void) {
    uint16_t rooms_exempt[] = {909u, 912u, 919u};
    uint16_t rooms_gated[] = {101u, 908u, 920u};
    size_t i;

    /* Helper unit contracts */
    CHECK(ap_is_dark_mind_master_exempt(0, 26u) == 0u);
    for (i = 0; i < sizeof(rooms_gated) / sizeof(rooms_gated[0]); i++) {
        *(uint16_t *)(mock_kirby + KIRBY_STRUCT_ROOM_OFFSET) = rooms_gated[i];
        CHECK(ap_is_dark_mind_master_exempt(mock_kirby, 26u) == 0u);
        CHECK(ap_is_dark_mind_master_exempt(mock_kirby, 18u) == 0u);
        CHECK(ap_is_dark_mind_master_exempt(mock_kirby, 0u) == 0u);
        CHECK(ap_effective_ability_gate_mask((1u << 26) | (1u << 18), rooms_gated[i])
              == ((1u << 26) | (1u << 18)));
    }
    for (i = 0; i < sizeof(rooms_exempt) / sizeof(rooms_exempt[0]); i++) {
        *(uint16_t *)(mock_kirby + KIRBY_STRUCT_ROOM_OFFSET) = rooms_exempt[i];
        CHECK(ap_is_dark_mind_master_exempt(mock_kirby, 26u) == 1u);
        CHECK(ap_is_dark_mind_master_exempt(mock_kirby, 18u) == 0u);
        CHECK(ap_is_dark_mind_master_exempt(mock_kirby, 0u) == 0u);
        CHECK(ap_effective_ability_gate_mask((1u << 26) | (1u << 18), rooms_exempt[i])
              == (1u << 18));
    }

    /* Request/start/commit hooks outside Dark Mind: room 101 gates Master until unlocked. */
    AP_ABILITY_GATE_MASK = (1u << 26) | (1u << 18);
    AP_ABILITY_UNLOCK_MASK = 0u;
    *(uint16_t *)(mock_kirby + KIRBY_STRUCT_ROOM_OFFSET) = 101u;
    test_start_caller_lr = (AP_STATUE_TOUCH_CALLSITE_END + 0x20u) | 1u;

    ap_on_request_copy_ability_transition_c(mock_kirby, 26u, 0u, 0u);
    CHECK((requested_flags & 0x1Fu) == 0u);

    mock_kirby[0xDD] = 0x20u | 26u;
    ap_on_start_copy_ability_transition(mock_kirby);
    CHECK(mock_kirby[0xDD] == 0x20u);

    mock_kirby[0xDD] = 26u;
    ap_on_commit_copy_ability_transition(mock_kirby);
    CHECK(mock_kirby[0x103] == 0u);

    /* Inside Dark Mind rooms 909..919: Master is exempt even while locked, while Smash (18) stays gated. */
    for (i = 0; i < sizeof(rooms_exempt) / sizeof(rooms_exempt[0]); i++) {
        *(uint16_t *)(mock_kirby + KIRBY_STRUCT_ROOM_OFFSET) = rooms_exempt[i];
        ap_on_request_copy_ability_transition_c(mock_kirby, 26u, 0u, 0u);
        CHECK((requested_flags & 0x1Fu) == 26u);

        mock_kirby[0xDD] = 26u;
        ap_on_start_copy_ability_transition(mock_kirby);
        CHECK(mock_kirby[0xDD] == 26u);
        ap_on_commit_copy_ability_transition(mock_kirby);
        CHECK(mock_kirby[0x103] == 26u);

        mock_kirby[0x103] = 0u;
        ap_on_request_copy_ability_transition_c(mock_kirby, 18u, 0u, 0u);
        CHECK((requested_flags & 0x1Fu) == 0u);
        mock_kirby[0xDD] = 18u;
        ap_on_start_copy_ability_transition(mock_kirby);
        CHECK(mock_kirby[0xDD] == 0u);
        mock_kirby[0xDD] = 18u;
        ap_on_commit_copy_ability_transition(mock_kirby);
        CHECK(mock_kirby[0x103] == 0u);
    }

    /* Receiving Master Ability (3860126) unlocks bit 26 without forcing current ability = 26. */
    *(uint16_t *)(mock_kirby + KIRBY_STRUCT_ROOM_OFFSET) = 101u;
    mock_kirby[0x103] = 0u;
    CHECK(ap_apply_item(3860126u) == 1u);
    CHECK((AP_ABILITY_UNLOCK_MASK & (1u << 26)) != 0u);
    CHECK(mock_kirby[0x103] == 0u);

    ap_on_request_copy_ability_transition_c(mock_kirby, 26u, 0u, 0u);
    CHECK((requested_flags & 0x1Fu) == 26u);
    mock_kirby[0xDD] = 26u;
    ap_on_start_copy_ability_transition(mock_kirby);
    CHECK(mock_kirby[0xDD] == 26u);
    ap_on_commit_copy_ability_transition(mock_kirby);
    CHECK(mock_kirby[0x103] == 26u);

    return 0;
}
'''
    src = tmp_path / "master_ability_contract.c"
    exe = tmp_path / "master_ability_contract"
    src.write_text(harness, encoding="utf-8")
    compiled = subprocess.run(
        [compiler, *_GCC_STRICT_FLAGS, "-I", str(PAYLOAD_DIR), str(src), "-o", str(exe)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    result = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"Master native C contract failed at line modulo 256: {result.returncode}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("marker", "received", "expected_gate_mask", "expected_unlock_mask", "expect_warning"),
    [
        (b"APM1", False, 1 << 26, 0, False),
        (b"APM1", True, 1 << 26, 1 << 26, False),
        (b"\x00\x00\x00\x00", False, 0, 0, True),
    ],
)
async def test_client_sync_respects_apm1_rom_marker_and_unlock(
    mock_bizhawk_context: Any,
    marker: bytes,
    received: bool,
    expected_gate_mask: int,
    expected_unlock_mask: int,
    expect_warning: bool,
) -> None:
    ctx = mock_bizhawk_context
    ctx.game = KirbyAmClient.game
    ctx.slot_data = {
        "ability_gating": False,
        "gate_master_ability": True,
        "ability_gateable_abilities": ["Master"],
        "enemy_copy_ability_policy": {
            "mode": 0,
            "seed": 0,
            "ability_randomization_no_ability_weight": 0,
            "allowed_abilities": [],
        },
    }
    ctx.items_received = [NetworkItem(3860126, -2, 0, 1)] if received else []
    client = KirbyAmClient()
    client.initialize_client()
    master_info_offset = DEFAULT_ROM_PROFILE.extension_offset("master_gate_info")

    async def fake_read(_ctx: Any, requests: list[tuple[int, int, str]]) -> list[bytes]:
        responses: list[bytes] = []
        for address, size, domain in requests:
            if domain == "ROM" and address == master_info_offset:
                responses.append(marker)
            else:
                responses.append(b"\xff" * size)
        return responses

    with patch("worlds.kirbyam.client.bizhawk.read", side_effect=fake_read), \
         patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write, \
         patch.object(client, "_log_client") as mock_log:
        await client._sync_enemy_copy_ability_runtime_config(ctx)

    written = _written_u32_by_address(mock_write)
    assert set(written) == {data.transport_ram_addresses[name] for name in _ABILITY_RUNTIME_FIELDS}
    assert written[data.transport_ram_addresses["ability_gate_mask_runtime"]] == expected_gate_mask
    assert written[data.transport_ram_addresses["ability_unlock_mask_runtime"]] == expected_unlock_mask
    if expect_warning:
        mock_log.assert_called_once()
        assert "Dark Mind softlock" in mock_log.call_args.args[1]
    else:
        mock_log.assert_not_called()


def test_abilities_command_handles_master_only_and_unlocked_states(mock_bizhawk_context: Any) -> None:
    ctx = mock_bizhawk_context
    ctx.game = KirbyAmClient.game

    ctx.slot_data = {
        "ability_gating": False,
        "gate_master_ability": True,
        "ability_gateable_abilities": ["Master"],
    }
    ctx.items_received = []
    locked_lines = _run_abilities(ctx)
    assert "Master" not in locked_lines
    assert "Beam" in locked_lines
    assert locked_lines == sorted(set(ABILITY_NAME_TO_ID) - {"Wait", "Master"})

    ctx.items_received = [NetworkItem(3860126, -2, 0, 1)]
    unlocked_lines = _run_abilities(ctx)
    assert "Master" in unlocked_lines
    assert unlocked_lines == sorted(set(ABILITY_NAME_TO_ID) - {"Wait"})

    ctx.slot_data = {
        "ability_gating": False,
        "gate_master_ability": False,
        "ability_gateable_abilities": [],
    }
    ctx.items_received = []
    assert "Master" in _run_abilities(ctx)
