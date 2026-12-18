"""Verification suite for Issue #1205 v1.0.0 goals, Require Dark Mind, and Goal Rooms."""
from __future__ import annotations

from argparse import Namespace
import base64
import hashlib
import importlib.util
from pathlib import Path
import shutil
import struct
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bsdiff4  # type: ignore[import-untyped]
import pytest
from BaseClasses import CollectionState, MultiWorld
from NetUtils import ClientStatus, decode, encode
from worlds._bizhawk.context import AuthStatus, BizHawkClientCommandProcessor

from .. import KirbyAmWorld
from ..area_boss_goal import (
    AREA_BOSS_GOAL_CONFIG_OFF,
    AREA_BOSS_GOAL_CONFIG_ROM_OFFSET,
    area_boss_dark_mind_mode,
    encode_area_boss_goal_config,
)
from ..client import KirbyAmClient, _build_kirbyam_command_processor
from ..completion import PHYSICAL_SAVE_ADDRESS, PHYSICAL_SAVE_AREA_BOSS_TAG, SAVE_ID_ADDRESS
from ..data import data
from ..goal_reporting_data import GOAL_GAME_LOCATION_IDS
from ..options import Goal, RANDOM_AREA_BOSS_SLOT_KEY
from ..runtime_session import ConnectedSlot
from ..tracker import validate_tracker_data
from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive


ROM_AUTH = b"test-rom-auth456"
_BOSS_DEFEAT_KEYS = tuple(f"BOSS_DEFEAT_{n}" for n in range(1, 9))
_SHARD_ITEM_NAMES = frozenset(
    data.items[data.item_key_to_id[f"SHARD_{n}"]].label for n in range(1, 9)
)


def _create_early_and_items_world(goal: int, *, require_dark_mind: bool, shards: int,
                                  required_area_bosses: int = 3,
                                  required_goal_rooms: int = 8) -> KirbyAmWorld:
    mw = MultiWorld(1)
    mw.game[1] = KirbyAmWorld.game
    mw.player_name = {1: "v1GoalTest"}
    mw.set_seed(1205)
    args = Namespace()
    overrides = {
        "goal": goal,
        "require_dark_mind": require_dark_mind,
        "shards": shards,
        "required_area_bosses": required_area_bosses,
        "required_goal_rooms": required_goal_rooms,
        "ability_randomization_mode": 0,
        "ability_randomization_statues": False,
    }
    for name, cls in KirbyAmWorld.options_dataclass.type_hints.items():
        setattr(args, name, {1: cls.from_any(overrides.get(name, cls.default))})
    mw.set_options(args)
    mw.state = CollectionState(mw)
    world = mw.worlds[1]
    assert isinstance(world, KirbyAmWorld)
    world.generate_early()
    world.create_regions()
    world.create_items()
    world.set_rules()
    return world


def _make_client_context(goal: int, active: set[int], checked: set[int], **slot_fields):
    ctx = SimpleNamespace(
        game=KirbyAmClient.game,
        slot_data={
            "goal": goal,
            "require_dark_mind": slot_fields.pop("require_dark_mind", True),
            "required_goal_rooms": slot_fields.pop("required_goal_rooms", 8),
            **slot_fields,
        },
        server=SimpleNamespace(socket=SimpleNamespace(open=True, closed=False)),
        checked_locations=checked,
        missing_locations=active - checked,
        server_locations=active,
        auth=base64.b64encode(ROM_AUTH).decode(),
        team=0,
        slot=1,
        finished_game=False,
        send_msgs=AsyncMock(),
        items_received=[],
        server_seed_name="current-seed",
        connected_identity=("current-seed", 0, 1),
        auth_status=AuthStatus.AUTHENTICATED,
        bizhawk_ctx=object(),
    )
    ctx._kirby_connected_slot = ConnectedSlot.from_context(ctx)
    return ctx


def _run_goal_command(ctx, command: str = "/goal", expected: bool = True) -> list[str]:
    processor = _build_kirbyam_command_processor(BizHawkClientCommandProcessor)(ctx)
    with patch.object(processor, "output") as output:
        assert processor(command) is expected
    ctx.send_msgs.assert_not_awaited()
    return [call.args[0] for call in output.call_args_list]


def test_capture_the_flag_removed_completely() -> None:
    assert not hasattr(Goal, "option_capture_the_flag")
    assert "capture_the_flag" not in Goal.options
    assert importlib.util.find_spec("worlds.kirbyam.capture_the_flag") is None


@pytest.mark.parametrize("goal", [
    Goal.option_defeat_any_area_boss,
    Goal.option_defeat_area_boss,
    Goal.option_defeat_area_boss_count,
])
@pytest.mark.parametrize("shards", [0, 2])
def test_area_boss_goals_require_dark_mind_true_vs_false(goal: int, shards: int) -> None:
    dm_world = _create_early_and_items_world(goal, require_dark_mind=True, shards=shards, required_area_bosses=2)
    dm_boss_locs = [dm_world.get_location(data.locations[k].label) for k in _BOSS_DEFEAT_KEYS]
    assert all(loc.address is None and loc.locked for loc in dm_boss_locs)
    assert all(loc.item is not None and loc.item.code is None for loc in dm_boss_locs)
    assert not any(item.name in _SHARD_ITEM_NAMES for item in dm_world.multiworld.itempool)

    # Confirm non-boss locations match unplaced pool items 1:1.
    dm_unfilled = [
        loc for loc in dm_world.multiworld.get_unfilled_locations(dm_world.player) if loc.address is not None
    ]
    assert len(dm_unfilled) == len(dm_world.multiworld.itempool)

    no_dm_world = _create_early_and_items_world(goal, require_dark_mind=False, shards=shards, required_area_bosses=2)
    no_dm_boss_locs = [no_dm_world.get_location(data.locations[k].label) for k in _BOSS_DEFEAT_KEYS]
    assert all(loc.address is not None for loc in no_dm_boss_locs)
    pool_shards = [item.name for item in no_dm_world.multiworld.itempool if item.name in _SHARD_ITEM_NAMES]
    if shards == 0:
        assert all(
            loc.locked and loc.item is not None and loc.item.name in _SHARD_ITEM_NAMES for loc in no_dm_boss_locs
        )
        assert pool_shards == []
    else:
        assert all(not loc.locked for loc in no_dm_boss_locs)
        assert len(pool_shards) == 8


@pytest.mark.parametrize("goal", [
    Goal.option_dark_mind,
    Goal.option_full_completion,
    Goal.option_clear_goal_rooms,
])
@pytest.mark.parametrize("require_dark_mind", [True, False])
@pytest.mark.parametrize("shards", [0, 2])
def test_non_area_boss_goals_keep_shards_and_boss_checks(goal: int, require_dark_mind: bool, shards: int) -> None:
    world = _create_early_and_items_world(goal, require_dark_mind=require_dark_mind, shards=shards)
    boss_locs = [world.get_location(data.locations[k].label) for k in _BOSS_DEFEAT_KEYS]
    assert all(loc.address is not None for loc in boss_locs)
    pool_shards = [item.name for item in world.multiworld.itempool if item.name in _SHARD_ITEM_NAMES]
    if shards == 0:
        assert all(loc.locked and loc.item is not None and loc.item.name in _SHARD_ITEM_NAMES for loc in boss_locs)
        assert pool_shards == []
    else:
        assert len(pool_shards) == 8


def test_host_c_area_boss_goal_runtime_logic(tmp_path: Path) -> None:
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("C compiler unavailable")
    source = r'''
#include <stdint.h>
#include "area_boss_goal_runtime_logic.h"
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)

static uint32_t encode(uint8_t mode, uint8_t param) {
    return 0x41u | (0x42u << 8) | ((uint32_t)mode << 16) | ((uint32_t)param << 24);
}

int main(void) {
    CHECK(!ap_area_boss_goal_enabled(encode(0, 0)));
    CHECK(!ap_area_boss_goal_enabled(0x00014341u));
    CHECK(!ap_area_boss_goal_enabled(encode(4, 0)));
    CHECK(!ap_area_boss_goal_enabled(encode(2, 8)));
    CHECK(!ap_area_boss_goal_enabled(encode(3, 0)));
    CHECK(!ap_area_boss_goal_enabled(encode(3, 9)));

    CHECK(ap_area_boss_goal_enabled(encode(1, 0)));
    CHECK(!ap_area_boss_goal_satisfied(encode(1, 0), 0));
    CHECK(ap_area_boss_goal_satisfied(encode(1, 0), 1u << 4));

    uint32_t specific = encode(2, 5);
    CHECK(ap_area_boss_goal_enabled(specific));
    CHECK(!ap_area_boss_goal_satisfied(specific, 0xFFu & ~(1u << 5)));
    CHECK(ap_area_boss_goal_satisfied(specific, 1u << 5));

    uint32_t count = encode(3, 3);
    CHECK(ap_area_boss_goal_enabled(count));
    CHECK(!ap_area_boss_goal_satisfied(count, (1u << 0) | (1u << 2)));
    CHECK(ap_area_boss_goal_satisfied(count, (1u << 0) | (1u << 2) | (1u << 7)));
    return 0;
}
'''
    cfile, exe = tmp_path / "ab_logic.c", tmp_path / "ab_logic"
    cfile.write_text(source, encoding="utf-8")
    include = Path(__file__).resolve().parents[1] / "kirby_ap_payload"
    res = subprocess.run(
        [cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I", str(include), str(cfile), "-o", str(exe)],
        capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr


def test_base_patch_has_area_boss_goal_off_marker() -> None:
    from ..rom import KirbyAmPatchExtension, KirbyAmProcedurePatch
    from ..rom_profile import all_rom_profiles, base_patch_member_name

    # bsdiff4 matches substrings of the appended extension against the 16 MiB retail source ROM,
    # so patching bytes(0x1000000) does not reliably recover diff-encoded extension bytes.
    world_root = Path(__file__).parents[1]
    for profile in all_rom_profiles():
        patch_bytes = (world_root / "data" / base_patch_member_name(profile.region)).read_bytes()
        magic, _ctrl_len, _diff_len, new_size = struct.unpack_from("<8sQQQ", patch_bytes, 0)
        assert magic == b"BSDIFF40"
        assert new_size >= profile.extension_offset("area_boss_goal_config") + 4

    steps = KirbyAmProcedurePatch.procedure
    assert steps.index(("apply_regional_base_patch", [])) < steps.index(("validate_area_boss_goal_base", []))
    assert steps.index(("validate_area_boss_goal_base", [])) < steps.index(("apply_tokens", ["token_data.bin"]))

    patch_inst = KirbyAmProcedurePatch()
    synthetic = bytearray(AREA_BOSS_GOAL_CONFIG_ROM_OFFSET + 4)
    synthetic[0xAC:0xB0] = b"B8KE"
    synthetic[0xB0:0xB2] = b"01"
    synthetic[AREA_BOSS_GOAL_CONFIG_ROM_OFFSET:AREA_BOSS_GOAL_CONFIG_ROM_OFFSET + 4] = AREA_BOSS_GOAL_CONFIG_OFF
    assert KirbyAmPatchExtension.validate_area_boss_goal_base(patch_inst, bytes(synthetic)) == bytes(synthetic)

    for bad_marker in (b"\x00B\x00\x00", bytes(4)):
        bad = bytearray(synthetic)
        bad[AREA_BOSS_GOAL_CONFIG_ROM_OFFSET:AREA_BOSS_GOAL_CONFIG_ROM_OFFSET + 4] = bad_marker
        with pytest.raises(ValueError, match="Area Boss goal"):
            KirbyAmPatchExtension.validate_area_boss_goal_base(patch_inst, bytes(bad))

    payload_dir = world_root / "kirby_ap_payload"
    expected_u32_hex = f"0x{int.from_bytes(AREA_BOSS_GOAL_CONFIG_OFF, 'little'):08X}u".lower()
    assert expected_u32_hex in (payload_dir / "area_boss_goal_runtime_logic.h").read_text(encoding="utf-8").lower()
    payload_c = (payload_dir / "ap_payload.c").read_text(encoding="utf-8")
    assert "gApAreaBossGoalConfig" in payload_c
    assert '.apareabossgoalconfig' in payload_c
    assert "AP_AREA_BOSS_GOAL_CONFIG_OFF" in payload_c
    assert "ASSERT(gApAreaBossGoalConfig == AP_EXT_AREA_BOSS_GOAL_CONFIG_ADDR" in (
        payload_dir / "linker.ld"
    ).read_text(encoding="utf-8")
    assert 'extension[area_boss_off:area_boss_off + 4] != b"AB\\x00\\x00"' in (
        payload_dir / "patch_rom.py"
    ).read_text(encoding="utf-8")

    local_us_rom = payload_dir / "kirby.gba"
    if local_us_rom.is_file():
        rom_bytes = local_us_rom.read_bytes()
        us_profile = next(p for p in all_rom_profiles() if p.region == "us")
        if hashlib.md5(rom_bytes).hexdigest().lower() == us_profile.provenance.md5.lower():
            patch_bytes = (world_root / "data/base_patch_us.bsdiff4").read_bytes()
            image = bsdiff4.patch(rom_bytes, patch_bytes)
            assert image[AREA_BOSS_GOAL_CONFIG_ROM_OFFSET:AREA_BOSS_GOAL_CONFIG_ROM_OFFSET + 4] == (
                AREA_BOSS_GOAL_CONFIG_OFF
            )


@pytest.mark.parametrize("require_dark_mind", [True, False])
def test_random_boss_spoiler_requires_explicit_command(require_dark_mind: bool) -> None:
    ctx = _make_client_context(
        Goal.option_defeat_area_boss,
        {3960004},
        set(),
        require_dark_mind=require_dark_mind,
        **{RANDOM_AREA_BOSS_SLOT_KEY: True, "goal_configured_area_boss_key": "BOSS_DEFEAT_5"},
    )
    plain = _run_goal_command(ctx)[0]
    assert "Wiz" not in plain and "Peppermint Palace" not in plain
    assert "/goal reveal" in plain and "spoiler" in plain
    expected = "Goal: Defeat Wiz (Peppermint Palace)" + (", then defeat Dark Mind." if require_dark_mind else ".")
    assert _run_goal_command(ctx, "/goal reveal") == [expected]
    ctx.slot = None
    assert "waiting" in _run_goal_command(ctx, "/goal reveal", False)[0]


@pytest.mark.parametrize("require_dark_mind", [True, False])
def test_fixed_boss_still_named_without_reveal(require_dark_mind: bool) -> None:
    ctx = _make_client_context(
        Goal.option_defeat_area_boss,
        {3960004},
        set(),
        require_dark_mind=require_dark_mind,
        goal_configured_area_boss_key="BOSS_DEFEAT_5",
    )
    expected = "Goal: Defeat Wiz (Peppermint Palace)" + (", then defeat Dark Mind." if require_dark_mind else ".")
    assert _run_goal_command(ctx) == [expected]
    assert "Usage:" in _run_goal_command(ctx, "/goal reveal", False)[0]


def test_generated_random_boss_keeps_hidden_intent_in_slot_data(tmp_path: Path) -> None:
    fixture = tmp_path / "boss.yaml"
    fixture.write_text(
        "name: BossTest\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        "  goal: defeat_area_boss\n  configured_area_boss: random\n",
        encoding="utf-8",
    )
    archive = generate_archive_from_fixture(fixture, tmp_path / "boss-out", seed=367)
    slot_data = decode(encode(load_multidata_from_archive(archive)["slot_data"][1]))
    assert slot_data[RANDOM_AREA_BOSS_SLOT_KEY] is True
    assert slot_data["require_dark_mind"] is True
    assert "goal_flag_location_id" not in slot_data
    key = slot_data["goal_configured_area_boss_key"]
    assert key.startswith("BOSS_DEFEAT_")
    assert type(slot_data["configured_area_boss"]) is int


@pytest.mark.asyncio
async def test_area_boss_dark_mind_mode_skips_boss_checks_notifies_and_requires_dark_mind() -> None:
    boss_id = data.locations["BOSS_DEFEAT_5"].location_id
    assert boss_id is not None
    ctx = _make_client_context(
        Goal.option_defeat_area_boss,
        {min(GOAL_GAME_LOCATION_IDS)},
        set(),
        require_dark_mind=True,
        goal_configured_area_boss_key="BOSS_DEFEAT_5",
    )
    client = KirbyAmClient()
    client.initialize_client()
    client._health_rom_auth = ROM_AUTH
    client._display_client_message = AsyncMock()
    client._log_client = lambda level, msg, *args: client._logged.append(msg % args if args else msg)
    client._logged = []
    config = encode_area_boss_goal_config(
        Goal.option_defeat_area_boss, require_dark_mind=True, configured_boss_key="BOSS_DEFEAT_5"
    )
    assert area_boss_dark_mind_mode(Goal.option_defeat_area_boss, True)

    defeated_mask = 0

    async def mock_guarded(_emu, reads, guards):
        assert (AREA_BOSS_GOAL_CONFIG_ROM_OFFSET, config, "ROM") in guards
        if reads == [(PHYSICAL_SAVE_ADDRESS, 20, "System Bus"), (SAVE_ID_ADDRESS, 2, "System Bus")]:
            return [ROM_AUTH + (PHYSICAL_SAVE_AREA_BOSS_TAG | (defeated_mask << 19)).to_bytes(4, "little"), bytes(2)]
        return None

    with patch("worlds.kirbyam.client.runtime.read", new_callable=AsyncMock, return_value=[b"\xff\x00\x00\x00"]), \
         patch("worlds.kirbyam.client.runtime.guarded_read", side_effect=mock_guarded):
        # Step 1: Boss polling must NOT send LocationChecks for BOSS_DEFEAT_5 even with transport bits set.
        await client._poll_boss_defeat_locations(ctx)
        await client._maybe_report_goal(ctx, ai_state_override=1)
        ctx.send_msgs.assert_not_awaited()
        client._display_client_message.assert_not_awaited()

        # Step 2: Wrong boss defeated (bit 0) -> no notification, no completion.
        defeated_mask = 1 << 0
        await client._maybe_report_goal(ctx, ai_state_override=1)
        client._display_client_message.assert_not_awaited()
        assert not ctx.finished_game

        # Step 3: Target boss Wiz (bit 4) defeated, Dark Mind alive -> notify ONCE.
        defeated_mask = 1 << 4
        await client._poll_boss_defeat_locations(ctx)
        assert client._observed_area_boss_defeats == (1 << 4)
        await client._maybe_report_goal(ctx, ai_state_override=1)
        await client._maybe_report_goal(ctx, ai_state_override=1)
        client._display_client_message.assert_awaited_once_with(ctx, "All Mirror Shards granted! Defeat Dark Mind!")
        assert any("defeat dark mind" in line.lower() for line in client._logged)
        assert not ctx.finished_game
        ctx.send_msgs.assert_not_awaited()

        # Step 4: Dark Mind defeated -> completes goal.
        await client._maybe_report_goal(ctx, ai_state_override=9999)
        assert ctx.finished_game is True
        ctx.send_msgs.assert_awaited_once_with([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])


@pytest.mark.asyncio
async def test_area_boss_without_dark_mind_completes_on_boss_check() -> None:
    boss_id = data.locations["BOSS_DEFEAT_5"].location_id
    assert boss_id is not None
    ctx = _make_client_context(
        Goal.option_defeat_area_boss,
        {boss_id},
        {boss_id},
        require_dark_mind=False,
        goal_configured_area_boss_key="BOSS_DEFEAT_5",
    )
    client = KirbyAmClient()
    client.initialize_client()
    client._display_client_message = AsyncMock()
    await client._maybe_report_goal(ctx)
    assert ctx.finished_game is True
    ctx.send_msgs.assert_awaited_once_with([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])


def test_clear_goal_rooms_generation_tracker_and_client(tmp_path: Path) -> None:
    fixture = tmp_path / "goal_rooms.yaml"
    fixture.write_text(
        "name: GoalRoomTest\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        "  goal: clear_goal_rooms\n  required_goal_rooms: 6\n  shards: completely_random\n",
        encoding="utf-8",
    )
    archive = generate_archive_from_fixture(fixture, tmp_path / "gr-out", seed=1205)
    multidata = load_multidata_from_archive(archive)
    slot_data = decode(encode(multidata["slot_data"][1]))
    assert slot_data["goal"] == Goal.option_clear_goal_rooms
    assert slot_data["required_goal_rooms"] == 6
    assert GOAL_GAME_LOCATION_IDS <= set(multidata["locations"][1])
    validate_tracker_data(slot_data)
    assert KirbyAmWorld.interpret_slot_data(slot_data) == slot_data

    # Client /goal output and CLIENT_GOAL threshold
    sorted_gr = sorted(GOAL_GAME_LOCATION_IDS)
    ctx = _make_client_context(Goal.option_clear_goal_rooms, set(sorted_gr), set(sorted_gr[:5]), required_goal_rooms=6)
    assert _run_goal_command(ctx) == ["Goal: Clear any 6 distinct goal rooms. Goal rooms cleared: 5/6."]

    import asyncio

    client = KirbyAmClient()
    client.initialize_client()
    client._display_client_message = AsyncMock()
    asyncio.run(client._maybe_report_goal(ctx))
    assert not ctx.finished_game
    ctx.checked_locations.add(sorted_gr[5])
    asyncio.run(client._maybe_report_goal(ctx))
    assert ctx.finished_game is True
    ctx.send_msgs.assert_awaited_once_with([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])


@pytest.mark.asyncio
async def test_switching_to_empty_save_clears_observed_area_boss_defeats() -> None:
    ctx = _make_client_context(
        Goal.option_defeat_area_boss_count,
        set(),
        set(),
        require_dark_mind=True,
        required_area_bosses=3,
    )
    client = KirbyAmClient()
    client.initialize_client()
    client._health_rom_auth = ROM_AUTH
    client._observed_area_boss_defeats = (1 << 0) | (1 << 4)

    async def mock_guarded(_emu, _reads, _guards):
        return [bytes(20), bytes(2)]

    with patch("worlds.kirbyam.client.runtime.guarded_read", side_effect=mock_guarded):
        assert await client._read_authenticated_area_boss_defeats(ctx) is None

    assert client._observed_area_boss_defeats == 0
