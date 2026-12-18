"""Tests for always-on Progressive Cell Battery replacing Phone a Friend (Issue #1147)."""
from __future__ import annotations

from argparse import Namespace
from contextlib import ExitStack
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from BaseClasses import CollectionState, ItemClassification, MultiWorld
from worlds.AutoWorld import call_all

from .. import KirbyAmWorld
from ..battery_capacity import (
    BATTERY_CAPACITY_CONFIG_ALWAYS_ON,
    BATTERY_CAPACITY_CONFIG_MAGIC,
    BATTERY_CAPACITY_CONFIG_ROM_OFFSET,
    BATTERY_CAPACITY_CONFIG_SIZE,
    BATTERY_CAPACITY_ITEM_COUNT,
    BATTERY_CAPACITY_MAX,
    BATTERY_CAPACITY_WORD_TAG,
    PROGRESSIVE_CELL_BATTERY_ITEM_ID,
    PROGRESSIVE_CELL_BATTERY_ITEM_KEY,
    PROGRESSIVE_CELL_BATTERY_ITEM_LABEL,
    battery_capacity_for_upgrades,
    decode_battery_capacity_upgrades,
)
from ..client_commands import build_kirbyam_command_processor
from ..client_links import ENERGY_LINK_CHARGE_COST, ENERGY_LINK_DEPOSIT_VALUE
from ..data import data, load_json_data
from ..options import OPTION_GROUPS, KirbyAmOptions
from ..phone_protocol import PHONE_PROTOCOL_VERSION
from ..phone_traversal import ENTRANCE
from ..receipts import TRANSIENT_ITEM_IDS
from ..reward_art_types import KIRBY_NATIVE_ART_BY_ITEM_CODE, RewardArt
from ..rom_profile import all_rom_profiles
from ..tracker import SEED_PROTOCOL_VERSIONS, validate_seed_start_contract, validate_tracker_option_binding
from .test_energy_link import _patch_battery_io, _seed_battery_contexts
from .test_receipt_journal import make_client
from .test_reset_counter_gaps import Mailbox


def _create_world(*, seed: int = 1147) -> KirbyAmWorld:
    multiworld = MultiWorld(1)
    multiworld.game[1] = KirbyAmWorld.game
    multiworld.player_name = {1: "Player1"}
    multiworld.set_seed(seed)

    args = Namespace()
    for name, option_cls in KirbyAmOptions.type_hints.items():
        setattr(args, name, {1: option_cls.from_any(option_cls.default)})
    multiworld.set_options(args)
    multiworld.state = CollectionState(multiworld)
    call_all(multiworld, "generate_early")
    call_all(multiworld, "create_regions")
    call_all(multiworld, "create_items")
    call_all(multiworld, "set_rules")
    return multiworld.worlds[1]  # type: ignore[return-value]


def test_always_on_catalog_options_and_pool_contract() -> None:
    assert "progressive_cell_battery" not in KirbyAmOptions.type_hints
    assert all(
        cls.__name__ != "ProgressiveCellBattery"
        for group in OPTION_GROUPS
        for cls in group.options
    )

    assert 3860501 not in data.items
    assert "PHONE_A_FRIEND" not in data.item_key_to_id
    reservations = load_json_data("item_id_reservations.json")
    assert isinstance(reservations, dict)
    reserved = reservations["reserved_items"]
    assert isinstance(reserved, dict)
    assert reserved["PHONE_A_FRIEND"] == 3860501
    assert reserved["PROGRESSIVE_CELL_BATTERY"] == PROGRESSIVE_CELL_BATTERY_ITEM_ID

    item = data.items[PROGRESSIVE_CELL_BATTERY_ITEM_ID]
    assert data.item_key_to_id[PROGRESSIVE_CELL_BATTERY_ITEM_KEY] == PROGRESSIVE_CELL_BATTERY_ITEM_ID
    assert item.label == PROGRESSIVE_CELL_BATTERY_ITEM_LABEL
    assert item.classification == ItemClassification.progression
    assert item.tags == frozenset({"Phone", "Battery"})
    assert PROGRESSIVE_CELL_BATTERY_ITEM_ID not in TRANSIENT_ITEM_IDS
    assert KIRBY_NATIVE_ART_BY_ITEM_CODE[PROGRESSIVE_CELL_BATTERY_ITEM_ID] == RewardArt.PHONE

    world = _create_world()
    prog_count = sum(1 for it in world.multiworld.itempool if it.code == PROGRESSIVE_CELL_BATTERY_ITEM_ID)
    assert prog_count == BATTERY_CAPACITY_ITEM_COUNT == 3

    slot_data = world.fill_slot_data()
    assert "progressive_cell_battery" not in slot_data
    assert "progressive_cell_battery" not in slot_data["tracker"]["options"]
    assert slot_data["phone_protocol_version"] == PHONE_PROTOCOL_VERSION == 2
    assert slot_data["starting_phone_access"] is False
    assert slot_data["starting_battery_capacity"] == 0
    validate_tracker_option_binding(slot_data, slot_data["tracker"]["options"])
    validate_seed_start_contract(slot_data, slot_data["tracker"])


@pytest.mark.parametrize("precollected_count", [0, 1, 2, 3, 4])
def test_seed_start_contract_validates_starting_battery_capacity(precollected_count: int) -> None:
    world = _create_world(seed=1148 + precollected_count)
    for _ in range(precollected_count):
        world.multiworld.push_precollected(world.create_item(PROGRESSIVE_CELL_BATTERY_ITEM_LABEL))
    slot_data = world.fill_slot_data()
    expected_cap = min(BATTERY_CAPACITY_MAX, precollected_count)
    assert slot_data["starting_phone_access"] is (expected_cap >= 1)
    assert slot_data["starting_battery_capacity"] == expected_cap
    tracker = slot_data["tracker"]
    assert tracker["precollected_items"].get(PROGRESSIVE_CELL_BATTERY_ITEM_LABEL, 0) == precollected_count
    validate_seed_start_contract(slot_data, tracker)

    bad_access = dict(slot_data, starting_phone_access=not slot_data["starting_phone_access"])
    with pytest.raises(ValueError, match="starting Phone access"):
        validate_seed_start_contract(bad_access, tracker)

    bad_cap = dict(slot_data, starting_battery_capacity=(expected_cap + 1) % 4)
    with pytest.raises(ValueError, match="starting battery capacity"):
        validate_seed_start_contract(bad_cap, tracker)


def test_only_first_progressive_battery_unlocks_phone_reachability() -> None:
    world = _create_world(seed=42)
    base_state = CollectionState(world.multiworld)
    for it in world.multiworld.itempool:
        if it.code != PROGRESSIVE_CELL_BATTERY_ITEM_ID:
            base_state.collect(it, prevent_sweep=True)
    base_state.sweep_for_advancements()
    phone_entrance = world.multiworld.get_entrance(ENTRANCE, 1)
    assert not phone_entrance.can_reach(base_state)
    before = {loc.name for loc in world.multiworld.get_reachable_locations(base_state, 1)}

    base_state.collect(world.create_item(PROGRESSIVE_CELL_BATTERY_ITEM_LABEL), prevent_sweep=True)
    base_state.sweep_for_advancements()
    assert phone_entrance.can_reach(base_state)
    after_one = {loc.name for loc in world.multiworld.get_reachable_locations(base_state, 1)}
    assert before < after_one

    for _ in range(2):
        base_state.collect(world.create_item(PROGRESSIVE_CELL_BATTERY_ITEM_LABEL), prevent_sweep=True)
    base_state.sweep_for_advancements()
    after_three = {loc.name for loc in world.multiworld.get_reachable_locations(base_state, 1)}
    assert after_one == after_three


def test_config_codec_and_five_region_rom_offsets() -> None:
    assert len(BATTERY_CAPACITY_CONFIG_ALWAYS_ON) == BATTERY_CAPACITY_CONFIG_SIZE == 16
    assert BATTERY_CAPACITY_CONFIG_ALWAYS_ON[:8] == BATTERY_CAPACITY_CONFIG_MAGIC == b"APBAT02\x00"
    assert int.from_bytes(BATTERY_CAPACITY_CONFIG_ALWAYS_ON[8:12], "little") == 1
    assert BATTERY_CAPACITY_CONFIG_ALWAYS_ON[12:16] == bytes(4)

    for profile in all_rom_profiles():
        assert profile.extension_offset("battery_capacity_config") == BATTERY_CAPACITY_CONFIG_ROM_OFFSET

    assert decode_battery_capacity_upgrades(0, slot=0) == 0
    assert decode_battery_capacity_upgrades(BATTERY_CAPACITY_WORD_TAG | (1 << 8) | 3, slot=1) == 3
    assert decode_battery_capacity_upgrades(BATTERY_CAPACITY_WORD_TAG | (1 << 8) | 2, slot=0) == 0
    assert decode_battery_capacity_upgrades(BATTERY_CAPACITY_WORD_TAG | 9, slot=0) == BATTERY_CAPACITY_MAX == 3
    assert decode_battery_capacity_upgrades(BATTERY_CAPACITY_WORD_TAG | (3 << 8) | 1, slot=3) == 0

    assert [battery_capacity_for_upgrades(n) for n in (-1, 0, 1, 2, 3, 99)] == [0, 0, 1, 2, 3, 3]


def test_native_c_progressive_battery_runtime_and_replay_idempotency(tmp_path: Path) -> None:
    cc = shutil.which("cc")
    if not cc or not sys.platform.startswith("linux"):
        pytest.skip("Linux mapped-memory host harness and C compiler required")
    assert cc is not None
    payload = Path(__file__).resolve().parents[1] / "kirby_ap_payload"
    source = "\n".join(
        (payload / filename).read_text()
        for filename in ("copy_room.c", "battery.c", "phone.c")
    )
    for symbol, name in (
        ("KIRBY_FN_SAVE_WRITE_SECTION_THUMB", "fake_save"),
        ("KIRBY_FN_SAVE_LOAD_SECTION_THUMB", "fake_load"),
        ("KIRBY_FN_SAVE_CLEAR_SECTION_THUMB", "fake_clear"),
        ("KIRBY_FN_START_SINGLE_PLAYER_GAME_THUMB", "fake_start"),
    ):
        assert symbol in source, f"expected {symbol} in payload C sources"
        source = source.replace(symbol, "&" + name)
    harness = r'''
#define _GNU_SOURCE
#include <sys/mman.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
static int16_t fake_save(uint32_t, uint16_t);
static int16_t fake_load(uint32_t, uint16_t);
static void fake_clear(uint32_t);
static void fake_start(uint8_t, uint8_t, const uint16_t*, const int32_t*, const uint32_t*);
''' + source + r'''
#define WORLD ((uint32_t*)0x02028C10u)
#define CHECK(x) do { if (!(x)) { printf("failed line %d\n", __LINE__); return 1; } } while (0)
static uint32_t files[3][32];
static unsigned saves[3], fail_save;
void ap_project_hub_doors(uint32_t owned) { (void)owned; }
static int16_t fake_save(uint32_t kind, uint16_t slot) {
    if (kind != 1u || slot > 2u) return -99;
    saves[slot]++;
    if (fail_save) return -1;
    memcpy(files[slot], WORLD, sizeof(files[slot]));
    return 0;
}
static int16_t fake_load(uint32_t kind, uint16_t slot) {
    if (kind != 1u || slot > 2u) return -1;
    memcpy(WORLD, files[slot], sizeof(files[slot]));
    return 0;
}
static void fake_clear(uint32_t kind) {
    if (kind == 1u) memset(WORLD, 0, sizeof(files[0]));
}
static void fake_start(uint8_t humans, uint8_t local, const uint16_t*r, const int32_t*p, const uint32_t*s) {
    (void)r; (void)p; (void)s;
    LOCAL = local; HUMANS = humans;
    U32(KIRBY + 0xCCu) = 0x03001000u;
    U32(0x03001008u) = KIRBY_FN_KIRBY_TASK_MAIN_THUMB;
    U16(0x03001010u) = 0x3000u; U16(0x03001002u) = 1u; U16(0x03001004u) = 1u;
    U16(0x03001006u) = 0x2000u; U16(0x03001012u) = 0u; U8(0x03002000u) = 0u;
}
static void send_level(uint32_t level) {
    AP_PHONE_REQUEST[0] = CTX->epoch;
    AP_PHONE_REQUEST[1] = level;
    ap_phone_poll();
}
static int start_slot(uint16_t slot, uint16_t room) {
    SAVE_SLOT = slot;
    U16(KIRBY + 0x60u) = room;
    CHECK(ap_copy_room_load(1u, slot) == 0);
    ap_copy_room_start(1u, 0u, 0, 0, 0);
    return 0;
}
int main(void) {
    CHECK(mmap((void*)0x02000000u, 0x40000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED, -1, 0) != (void*)-1);
    CHECK(mmap((void*)0x03000000u, 0x8000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED, -1, 0) != (void*)-1);
    CHECK(mmap((void*)0x08F00000u, 0x1000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED, -1, 0) != (void*)-1);
    CHECK(mmap((void*)0x09000000u, 0x20000u, 3, MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED, -1, 0) != (void*)-1);
    memcpy((void*)AUTH, "PROG_BATTERY_KEY", 16);
    U32(KIRBY_EXT_PHONE_CONFIG_ENABLED) = 1u;
    FLAGS = 0u;

    /* 1. Tutorial rooms 803..805 keep native 3 bars on a new save even with 0 copies. */
    ap_copy_room_clear(1u);
    CHECK(start_slot(0u, 803u) == 0);
    CHECK(ap_battery_upgrades_owned() == 0u && !ap_phone_owned());
    CHECK(AP_BATTERY_CONTEXT->count == 3u && U8(LOCAL_BYTE) == 3u && ap_battery_visible(LOCAL_BYTE) == 3u);
    CHECK(!ap_phone_call_blocked(KIRBY));

    /* Leaving Tutorial to Room 801 clamps battery to owned cap (0) and blocks calls. */
    U16(KIRBY + 0x60u) = 801u;
    U8(KIRBY_EWRAM_KIRBY_PARTNER_STATE) = 255u;
    U8(KIRBY_EWRAM_NUM_KIRBYS) = 4u;
    ap_phone_poll();
    CHECK(AP_BATTERY_CONTEXT->count == 0u && U8(LOCAL_BYTE) == 0u && ap_battery_visible(LOCAL_BYTE) == 0u);
    CHECK(ap_phone_call_blocked(KIRBY));
    ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET3);
    CHECK(AP_BATTERY_CONTEXT->count == 0u);
    ap_battery_native(LOCAL_BYTE, AP_BATTERY_PICKUP);
    CHECK(AP_BATTERY_CONTEXT->count == 0u);
    CHECK(ap_battery_grant(KIRBY) == 1u && AP_BATTERY_CONTEXT->count == 0u);

    /* AI Kirby always stays vanilla 3 charges. */
    U8(LOCAL_BYTE + 0x1A8u) = 0u;
    ap_battery_native(LOCAL_BYTE + 0x1A8u, AP_BATTERY_SET3);
    CHECK(U8(LOCAL_BYTE + 0x1A8u) == 3u);

    /* 2. Save failure rolls back both BATTERY_CAP_WORD and RECORD[4] atomically. */
    fail_save = 1u;
    send_level(1u);
    CHECK(AP_PHONE_REQUEST[2] == 0u && ap_battery_upgrades_owned() == 0u && !ap_phone_owned());
    CHECK(WORLD[19] == 0u && !(WORLD[26] & AP_PHONE_OWNED));

    /* 3. Copy 1 succeeds: unlocks Phone, raises cap to 1, grants +1 charge (0->1). */
    fail_save = 0u;
    unsigned saves_before = saves[0];
    send_level(1u);
    CHECK(saves[0] == saves_before + 1u);
    CHECK(AP_PHONE_REQUEST[2] == CTX->epoch && AP_PHONE_REQUEST[3] == 1u);
    CHECK(ap_battery_upgrades_owned() == 1u && ap_phone_owned());
    CHECK(!ap_phone_call_blocked(KIRBY));
    CHECK(files[0][19] == (BATTERY_CAP_TAG | 1u) && (files[0][26] & AP_PHONE_OWNED));
    CHECK(AP_BATTERY_CONTEXT->count == 1u && U8(LOCAL_BYTE) == 1u);

    /* Reconnect replay at level 1 after drain does not save or refill. */
    ap_battery_native(LOCAL_BYTE, AP_BATTERY_DRAIN);
    CHECK(AP_BATTERY_CONTEXT->count == 0u);
    saves_before = saves[0];
    send_level(1u);
    CHECK(saves[0] == saves_before && AP_BATTERY_CONTEXT->count == 0u && ap_battery_upgrades_owned() == 1u);

    /* 4. Copy 2 raises cap to 2 and increments live count (0->1), Copy 3 raises to 3 (1->2). */
    send_level(2u);
    CHECK(ap_battery_upgrades_owned() == 2u && files[0][19] == (BATTERY_CAP_TAG | 2u));
    CHECK(AP_BATTERY_CONTEXT->count == 1u);
    send_level(3u);
    CHECK(ap_battery_upgrades_owned() == 3u && files[0][19] == (BATTERY_CAP_TAG | 3u));
    CHECK(AP_BATTERY_CONTEXT->count == 2u);
    ap_battery_native(LOCAL_BYTE, AP_BATTERY_SET3);
    CHECK(AP_BATTERY_CONTEXT->count == 3u && U8(LOCAL_BYTE) == 3u);

    /* Out-of-range level 4 never writes or exceeds cap 3. */
    saves_before = saves[0];
    send_level(4u);
    CHECK(saves[0] == saves_before && ap_battery_upgrades_owned() == 3u);

    /* 5. Offline save/reload preserves 3-charge cap and Phone ownership; slots stay isolated. */
    CHECK(start_slot(1u, 147u) == 0);
    CHECK(ap_battery_upgrades_owned() == 0u && !ap_phone_owned() && AP_BATTERY_CONTEXT->count == 0u);
    CHECK(start_slot(0u, 147u) == 0);
    CHECK(ap_battery_upgrades_owned() == 3u && ap_phone_owned() && AP_BATTERY_CONTEXT->count == 3u);

    /* Foreign-seed invalidation clears BOTH ownership and capacity. */
    ((uint32_t*)AUTH)[0] ^= 1u;
    CHECK(start_slot(0u, 147u) == 0);
    CHECK(ap_battery_upgrades_owned() == 0u && !ap_phone_owned() && WORLD[19] == 0u && AP_BATTERY_CONTEXT->count == 0u);
    return 0;
}
'''
    cfile = tmp_path / "progressive_battery.c"
    exe = tmp_path / "progressive_battery"
    cfile.write_text(harness)
    comp = subprocess.run(
        [
            cc, "-std=c99", "-Wno-attributes",
            "-Werror=return-type", "-Werror=implicit-function-declaration",
            "-Werror=implicit-int", "-Werror=int-conversion",
            "-Werror=incompatible-pointer-types",
            "-I", str(payload), str(cfile), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert comp.returncode == 0, comp.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.asyncio
async def test_client_energy_link_and_battery_command_follow_progressive_capacity(mock_bizhawk_context: Any) -> None:
    ctx = mock_bizhawk_context
    ctx.game = KirbyAmWorld.game
    ctx.server_seed_name = "prog-battery-seed"
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    ctx.tags = {"AP"}
    ctx.stored_data = {}
    ctx.slot_data.update(
        SEED_PROTOCOL_VERSIONS,
        energy_link=True,
        minimum_health=6,
        maximum_health=6,
    )
    ctx.items_received = []
    client = make_client(ctx)  # type: ignore[no-untyped-call]
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": []})
    client._sync_interactive_link_session(ctx)
    client._watcher_server_ready = True
    client._ram_state_loaded = True

    box = Mailbox(client)  # type: ignore[no-untyped-call]
    battery_addr, proxy_addr = _seed_battery_contexts(
        client, box, slot=0, count=2, phone_owned=True, battery_capacity=1,
    )
    phone_addr = client._active_rom_profile(ctx).transport_addr("phone_context")
    read_fn, gw_fn = _patch_battery_io(box, battery_addr)

    unrelated = (
        "_sync_death_link_setting",
        "_sync_enemy_copy_ability_runtime_config",
        "_sync_challenge_runtime_config",
        "_sync_starting_kirby_color_runtime_config",
        "_log_boss_shard_debug_window",
        "_reconcile_native_shard_ownership",
        "_reconcile_native_map_ownership",
        "_reconcile_vitality_ownership",
        "_enforce_no_extra_lives",
        "_enforce_health_range",
        "_poll_saved_chest_locations",
        "_poll_boss_defeat_locations",
        "_poll_major_chest_locations",
        "_poll_minor_chest_locations",
        "_poll_vitality_chest_locations",
        "_poll_sound_player_chest_locations",
        "_poll_hub_switch_locations",
        "_poll_lever_locations",
        "_poll_area_visit_locations",
        "_poll_room_sanity_locations",
        "_poll_room_entry_logging",
        "_poll_transition_attempt_events",
        "_probe_boss_defeat_candidates",
        "_probe_unsafe_delivery_candidates",
        "_poll_enemy_ability_reroll_events",
        "_maybe_report_goal",
    )
    with ExitStack() as stack:
        for name in unrelated:
            stack.enter_context(patch.object(client, name, new_callable=AsyncMock))
        stack.enter_context(patch.object(client, "_health_protocol_ready", AsyncMock(return_value=True)))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.read", side_effect=read_fn))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.write", side_effect=box.write))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.guarded_write", side_effect=gw_fn))
        stack.enter_context(patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock))

        class _Cmd:
            def __init__(self, c: Any) -> None:
                self.ctx = c
                self.messages: list[str] = []

            def output(self, msg: str) -> None:
                self.messages.append(msg)

        proc: Any = build_kirbyam_command_processor(_Cmd)(ctx)
        client.on_package(ctx, "Retrieved", {"keys": {"EnergyLink0": 3 * ENERGY_LINK_CHARGE_COST}})

        # Level 1: count=2 overflows cap=1 -> deposits 1 charge and clamps battery to 1.
        await client.game_watcher(ctx)
        assert client._effective_battery_capacity(ctx) == 1
        assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 1
        assert box.memory[proxy_addr] == b"\x01"
        assert any(
            pkt.get("cmd") == "Set" and pkt["operations"][0]["value"] == ENERGY_LINK_DEPOSIT_VALUE
            for call in ctx.send_msgs.await_args_list
            for pkt in call.args[0]
        )
        assert proc._cmd_battery() is True
        assert "Kirby battery: 1/1." in proc.messages[-1]
        assert proc._cmd_battery("withdraw", "1") is False
        assert "1/1" in proc.messages[-1]

        # Level 2: raises capacity to 2; queued EnergyLink grants respect cap 2.
        raw_phone = bytearray(box.memory[phone_addr])
        raw_phone[8:12] = (2).to_bytes(4, "little")
        box.memory[phone_addr] = bytes(raw_phone)
        client._session.energy_link_queued_grants = 3
        await client.game_watcher(ctx)
        assert client._effective_battery_capacity(ctx) == 2
        assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 2
        assert client._session.energy_link_queued_grants == 2
        assert proc._cmd_battery() is True
        assert "Kirby battery: 2/2." in proc.messages[-1]

        # Level 3: raises capacity to 3 and delivers one more queued grant.
        raw_phone[8:12] = (3).to_bytes(4, "little")
        box.memory[phone_addr] = bytes(raw_phone)
        await client.game_watcher(ctx)
        assert client._effective_battery_capacity(ctx) == 3
        assert int.from_bytes(box.memory[battery_addr][12:16], "little") == 3
        assert client._session.energy_link_queued_grants == 1
        assert proc._cmd_battery() is True
        assert "Kirby battery: 3/3." in proc.messages[-1]

        # Level 0: phone locked and capacity 0 blocks /battery transfers.
        raw_phone[8:12] = (0).to_bytes(4, "little")
        box.memory[phone_addr] = bytes(raw_phone)
        box.memory[battery_addr + 12] = (0).to_bytes(4, "little")
        await client.game_watcher(ctx)
        assert client._effective_battery_capacity(ctx) == 0
        assert proc._cmd_battery("deposit", "1") is False
        assert "Progressive Cell Battery" in proc.messages[-1]
        assert proc._cmd_battery("withdraw", "1") is False
        assert "Progressive Cell Battery" in proc.messages[-1]
