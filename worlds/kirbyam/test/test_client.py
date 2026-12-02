# mypy: ignore-errors

"""Integration tests for client polling and delivery logic."""
import json
import logging
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import AsyncMock, Mock, call, patch

from . import patch_client_loggers
from typing import Any

import pytest
from NetUtils import NetworkItem

import worlds._bizhawk as bizhawk
from worlds._bizhawk.context import BizHawkClientCommandProcessor

from ..area_keys import AREA_KEY_AREA_ID_BY_LABEL
from ..data import LocationCategory, data, format_room_region_label, load_json_data
from ..client import (
    KirbyAmClient,
    _AREA_KEY_ITEM_ID_TO_AREA_ID,
    _build_kirbyam_command_processor,
    _is_exact_minor_chest_location,
    _MANAGED_AREA_KEY_BITMASK,
    _MAP_ITEM_ID_TO_AREA_ID,
    _ROOM_PROPS_DOORS_IDX_OFFSET,
    _ROOM_PROPS_ROM_BASE,
    _ROOM_PROPS_STRIDE,
    _ROOM_UPDATE_BOUNCE_TYPE,
)
from ..rom import KirbyAmProcedurePatch
from ..enemy_ability_data import ABILITY_NAME_TO_ID, GATEABLE_ENEMY_COPY_ABILITIES


def _load_world_version_from_manifest() -> str:
    manifest_path = Path(__file__).resolve().parents[1] / "archipelago.json"
    with manifest_path.open("r", encoding="utf-8") as handle:
        return str(json.load(handle)["world_version"])


WORLD_VERSION = _load_world_version_from_manifest()


def _mark_received_item_history_ready(client, ctx):
    """Model a complete server ReceivedItems replay for watcher tests."""
    client.on_package(ctx, "ReceivedItems", {"index": 0})


@pytest.fixture
def isolated_watcher_protocols(monkeypatch):
    """Isolate watcher behavior from the seed-authenticated ROM mailbox operations."""
    monkeypatch.setattr(KirbyAmClient, "_health_protocol_ready", AsyncMock(return_value=True))
    for name in ("sync_copy_room_ownership", "sync_phone_ownership", "poll_goal_games"):
        monkeypatch.setattr(f"worlds.kirbyam.client.{name}", AsyncMock(return_value=None))


_GOAL_TARGET_CASES = [
    (0, "BOSS_DEFEAT_2", "King Golem (Moonlight Mansion)"),
    (1, "BOSS_DEFEAT_6", "Moley (Cabbage Cavern)"),
    (2, "BOSS_DEFEAT_1", "Kracko (Mustard Mountain)"),
    (3, "BOSS_DEFEAT_7", "Mega Titan (Carrot Castle)"),
    (4, "BOSS_DEFEAT_4", "Gobbler (Olive Ocean)"),
    (5, "BOSS_DEFEAT_5", "Wiz (Peppermint Palace)"),
    (6, "BOSS_DEFEAT_8", "Dark Meta Knight (Radish Ruins)"),
    (7, "BOSS_DEFEAT_3", "Master Hand + Crazy Hand (Candy Constellation)"),
]


def _run_goal_command(slot_data: Any, game: str | None = KirbyAmClient.game, expected: bool = True, *,
                      checked_locations: set[int] | None = None) -> list[str]:
    from copy import deepcopy
    from types import SimpleNamespace

    # A minimal context deliberately has no transport or game-state methods.
    ctx = SimpleNamespace(game=game, slot_data=slot_data, finished_game=False,
                          checked_locations=set() if checked_locations is None else checked_locations,
                          items_received=[])
    before = deepcopy(vars(ctx))
    processor = _build_kirbyam_command_processor(BizHawkClientCommandProcessor)(ctx)
    with patch.object(processor, "output") as output:
        assert processor("/goal") is expected
    assert vars(ctx) == before
    return [entry.args[0] for entry in output.call_args_list]


@pytest.mark.parametrize("goal,message", [
    (0, "Defeat Dark Mind."),
    (1, "Defeat any one area boss."),
])
def test_goal_command_modes(goal, message):
    assert _run_goal_command({"goal": goal}) == [f"Goal: {message}"]


@pytest.mark.parametrize("option,key,boss", _GOAL_TARGET_CASES)
def test_goal_command_names_every_resolved_boss(option, key, boss):
    from types import SimpleNamespace
    from .. import KirbyAmWorld

    world = SimpleNamespace(options=SimpleNamespace(configured_area_boss=SimpleNamespace(value=option)))
    resolved = KirbyAmWorld._get_resolved_configured_area_boss_goal_key(world)
    assert resolved == key
    assert _run_goal_command({"goal": 2, "goal_configured_area_boss_key": resolved}) == [f"Goal: Defeat {boss}."]


def test_goal_command_uses_random_choice_resolved_at_generation():
    from types import SimpleNamespace
    from .. import KirbyAmWorld
    from ..options import ConfiguredAreaBoss

    with patch("Options.random.choice", return_value=ConfiguredAreaBoss.option_wiz):
        option = ConfiguredAreaBoss.from_text("random")
    world = SimpleNamespace(options=SimpleNamespace(configured_area_boss=option))
    resolved = KirbyAmWorld._get_resolved_configured_area_boss_goal_key(world)
    assert _run_goal_command({"goal": 2, "configured_area_boss": "random",
                              "goal_configured_area_boss_key": resolved}) == [
        "Goal: Defeat Wiz (Peppermint Palace).",
    ]


def test_goal_command_prefers_authoritative_target_over_option():
    assert _run_goal_command({"goal": 2, "configured_area_boss": 7,
                              "goal_configured_area_boss_key": "BOSS_DEFEAT_2"}) == [
        "Goal: Defeat King Golem (Moonlight Mansion).",
    ]


def test_goal_command_rejects_retired_hidden_boss():
    from ..client import _REGENERATE_SEED_MESSAGE
    assert _run_goal_command({"goal": 3, "goal_hidden_area_boss_key": "BOSS_DEFEAT_1"},
                             expected=False) == [_REGENERATE_SEED_MESSAGE]


@pytest.mark.parametrize("slot_data", [None, {}, [], "invalid", 0])
def test_goal_command_missing_slot_data(slot_data):
    assert _run_goal_command(slot_data, expected=False) == [
        "Goal unavailable: waiting for KirbyAM slot data from the server.",
    ]


@pytest.mark.parametrize("goal", [None, True, False, 0.0, 2.5, "0", "random", [], {}, -1, 7, 999])
def test_goal_command_rejects_malformed_or_unsupported_goal(goal):
    assert _run_goal_command({"goal": goal}, expected=False) == [
        "Goal unavailable: unsupported or malformed KirbyAM goal data.",
    ]


@pytest.mark.parametrize("key", [None, "", [], {}, 2, True, "BOSS_DEFEAT_9", "GOAL_DARK_MIND"])
def test_goal_command_rejects_missing_or_invalid_boss_without_guessing(key):
    assert _run_goal_command({"goal": 2, "configured_area_boss": 7,
                              "goal_configured_area_boss_key": key}, expected=False) == [
        "Goal: Defeat the configured area boss; target missing or unsupported in slot data.",
    ]


@pytest.mark.parametrize("game", [None, "Some Other Game"])
def test_goal_command_handles_non_kirby_context(game):
    assert _run_goal_command({"goal": 0}, game=game, expected=False) == [
        "Goal unavailable: no KirbyAM slot is active.",
    ]


def test_goal_command_runtime_patch_dispatch_help_and_slot_changes():
    from types import SimpleNamespace
    from ..client import _patch_kirbyam_command_processor

    class Processor(BizHawkClientCommandProcessor):
        pass

    ctx = SimpleNamespace(game=KirbyAmClient.game, slot_data={"goal": 0})
    processor = Processor(ctx)  # Existing UI processors must gain the command too.
    assert _patch_kirbyam_command_processor(Processor) is Processor
    assert _patch_kirbyam_command_processor(Processor) is Processor
    with patch.object(processor, "output") as output:
        assert processor("/goal") is True
        ctx.slot_data = {"goal": 1}
        assert processor("/goal") is True
        del ctx.slot_data
        assert processor("/goal") is False
        processor("/help")
    lines = [entry.args[0] for entry in output.call_args_list]
    assert lines[:3] == ["Goal: Defeat Dark Mind.", "Goal: Defeat any one area boss.",
                         "Goal unavailable: waiting for KirbyAM slot data from the server."]
    assert any("/goal" in line and "victory condition" in line for line in lines[3:])


def _run_abilities_command(ctx):
    processor_cls = _build_kirbyam_command_processor(BizHawkClientCommandProcessor)
    processor = processor_cls(ctx)
    with patch.object(processor, "output") as mock_output:
        assert processor("/abilities") is True
    return [call.args[0] for call in mock_output.call_args_list]


def test_abilities_command_lists_unlocked_and_always_available_abilities(mock_bizhawk_context):
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.slot_data = {"ability_gating": True, "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES)}
    mock_bizhawk_context.items_received = []

    unlocked = sorted(set(ABILITY_NAME_TO_ID) - set(GATEABLE_ENEMY_COPY_ABILITIES) - {"Wait"})
    assert _run_abilities_command(mock_bizhawk_context) == [
        f"Unlocked Abilities for {KirbyAmClient.game}",
        *unlocked,
    ]


def test_abilities_command_includes_received_unlocks_once_and_ignores_other_items(mock_bizhawk_context):
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.slot_data = {"ability_gating": True, "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES)}
    gated_ability = next(
        item for item in data.items.values()
        if item.label.endswith(" Ability") and item.label.removesuffix(" Ability") in GATEABLE_ENEMY_COPY_ABILITIES
    )
    filler_item = next(item for item in data.items.values() if "Abilities" not in item.tags)
    mock_bizhawk_context.items_received = [
        Mock(item=gated_ability.item_id),
        Mock(item=gated_ability.item_id),
        Mock(item=filler_item.item_id),
        Mock(item=None),
    ]

    unlocked = sorted(
        (set(ABILITY_NAME_TO_ID) - set(GATEABLE_ENEMY_COPY_ABILITIES) - {"Wait"})
        | {gated_ability.label.removesuffix(" Ability")}
    )
    assert _run_abilities_command(mock_bizhawk_context) == [
        f"Unlocked Abilities for {KirbyAmClient.game}",
        *unlocked,
    ]


def test_abilities_command_lists_every_ability_when_gating_is_disabled(mock_bizhawk_context):
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.slot_data = {"ability_gating": False, "ability_gateable_abilities": []}
    mock_bizhawk_context.items_received = []

    assert _run_abilities_command(mock_bizhawk_context) == [
        f"Unlocked Abilities for {KirbyAmClient.game}",
        *sorted(set(ABILITY_NAME_TO_ID) - {"Wait"}),
    ]


@pytest.mark.parametrize("gating", [False, True])
@pytest.mark.parametrize("received_cutter", [False, True])
def test_abilities_command_hides_wait_without_removing_real_abilities(
    mock_bizhawk_context, gating, received_cutter,
):
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.slot_data = {
        "ability_gating": gating,
        "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES) if gating else [],
    }
    mock_bizhawk_context.items_received = (
        [NetworkItem(3860106, -2, 0)] if received_cutter else []
    )

    output = _run_abilities_command(mock_bizhawk_context)

    assert "Wait" not in output
    assert ("Beam" in output) == (not gating)
    assert ("Ice" in output) == (not gating)
    assert ("Cutter" in output) == (received_cutter or not gating)
    assert output[1:] == sorted(set(output[1:]))
    # Wait is still needed by native ability logic; hide it only in this display.
    assert "Wait" in ABILITY_NAME_TO_ID


@pytest.mark.parametrize("slot_data", [None, {}, {"ability_gating": True}])
def test_abilities_command_waits_for_declared_gate_catalog(mock_bizhawk_context, slot_data):
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.slot_data = slot_data
    assert _run_abilities_command(mock_bizhawk_context) == [
        "Unlocked abilities unavailable: waiting for valid KirbyAM slot data from the server."
    ]


def test_abilities_command_is_noop_for_other_games(mock_bizhawk_context):
    processor_cls = _build_kirbyam_command_processor(BizHawkClientCommandProcessor)
    processor = processor_cls(mock_bizhawk_context)
    mock_bizhawk_context.game = "Some Other Game"

    with patch.object(processor, "output") as mock_output:
        assert processor("/abilities") is False

    mock_output.assert_not_called()


@pytest.mark.asyncio
async def test_validate_rom_accepts_patched_kirby_header(mock_bizhawk_context):
    class TestBizHawkClientCommandProcessor(BizHawkClientCommandProcessor):
        pass

    client = KirbyAmClient()
    mock_bizhawk_context.command_processor = TestBizHawkClientCommandProcessor

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            [b'\x01' + (b'\x00' * 15)],
            [b'\x00\xF0\x00\xF8'],
        ]

        assert await client.validate_rom(mock_bizhawk_context) is True
        assert mock_bizhawk_context.game == client.game
        assert mock_bizhawk_context.items_handling == 0b111
        assert mock_bizhawk_context.want_slot_data is True
        assert mock_bizhawk_context.command_processor is TestBizHawkClientCommandProcessor
        assert getattr(mock_bizhawk_context.command_processor, "_kirbyam_runtime_patched", False) is True


def test_locations_command_lists_only_active_server_locations_for_kirbyam(mock_bizhawk_context):
    class BaseCommandProcessor:
        def __init__(self, ctx):
            self.ctx = ctx

        def _cmd_locations(self):
            return False

        def output(self, text):
            return None

    processor_cls = _build_kirbyam_command_processor(BaseCommandProcessor)
    processor = processor_cls(mock_bizhawk_context)
    room_sanity_location = next(
        loc for loc in data.locations.values() if loc.category == LocationCategory.ROOM_SANITY
    )
    active_location = next(
        loc
        for loc in data.locations.values()
        if loc.location_id is not None and loc.category == LocationCategory.BOSS_DEFEAT
    )
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.server_locations = {active_location.location_id}
    mock_bizhawk_context.location_names = {
        KirbyAmClient.game: {
            active_location.location_id: active_location.label,
            room_sanity_location.location_id: room_sanity_location.label,
        }
    }
    mock_bizhawk_context.slot_data = {
        "locations": {
            "active": {
                "label": active_location.label,
                "location_id": active_location.location_id,
                "category": active_location.category.name,
                "tags": [],
            },
            "inactive_room": {
                "label": room_sanity_location.label,
                "location_id": room_sanity_location.location_id,
                "category": room_sanity_location.category.name,
                "tags": [],
            },
        }
    }

    with patch.object(processor, "output") as mock_output:
        assert processor._cmd_locations() is True

    outputs = [call.args[0] for call in mock_output.call_args_list]
    assert outputs[0] == f"Active Locations for {KirbyAmClient.game}"
    assert active_location.label in outputs
    assert room_sanity_location.label not in outputs


def test_locations_command_falls_back_to_datapackage_without_server_state(mock_bizhawk_context):
    class BaseCommandProcessor:
        def __init__(self, ctx):
            self.ctx = ctx

        def _cmd_locations(self):
            self.output(f"Location Names for {self.ctx.game}")
            for name in self.ctx.location_names[self.ctx.game].values():
                self.output(name)
            return True

        def output(self, text):
            return None

    processor_cls = _build_kirbyam_command_processor(BaseCommandProcessor)
    processor = processor_cls(mock_bizhawk_context)
    room_sanity_location = next(
        loc for loc in data.locations.values() if loc.category == LocationCategory.ROOM_SANITY
    )
    active_location = next(
        loc
        for loc in data.locations.values()
        if loc.location_id is not None and loc.category == LocationCategory.BOSS_DEFEAT
    )
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.server_locations = set()
    mock_bizhawk_context.location_names = {
        KirbyAmClient.game: {
            active_location.location_id: active_location.label,
            room_sanity_location.location_id: room_sanity_location.label,
        }
    }
    mock_bizhawk_context.slot_data = {"locations": {}}

    with patch.object(processor, "output") as mock_output:
        assert processor._cmd_locations() is True

    outputs = [call.args[0] for call in mock_output.call_args_list]
    assert outputs[0] == f"Location Names for {KirbyAmClient.game}"
    assert active_location.label in outputs
    assert room_sanity_location.label in outputs


def test_locations_command_supports_name_lookup_dict_style_access(mock_bizhawk_context):
    class BaseCommandProcessor:
        def __init__(self, ctx):
            self.ctx = ctx

        def _cmd_locations(self):
            return False

        def output(self, text):
            return None

    class NameLookupStub:
        def __init__(self, mapping):
            self._mapping = mapping

        def __getitem__(self, key):
            return self._mapping[key]

    processor_cls = _build_kirbyam_command_processor(BaseCommandProcessor)
    processor = processor_cls(mock_bizhawk_context)
    active_location = next(
        loc
        for loc in data.locations.values()
        if loc.location_id is not None and loc.category == LocationCategory.BOSS_DEFEAT
    )
    mock_bizhawk_context.game = KirbyAmClient.game
    mock_bizhawk_context.server_locations = {active_location.location_id}
    mock_bizhawk_context.location_names = NameLookupStub({
        KirbyAmClient.game: {active_location.location_id: active_location.label}
    })
    mock_bizhawk_context.slot_data = {"locations": {}}

    with patch.object(processor, "output") as mock_output:
        assert processor._cmd_locations() is True

    outputs = [call.args[0] for call in mock_output.call_args_list]
    assert outputs[0] == f"Active Locations for {KirbyAmClient.game}"
    assert active_location.label in outputs


def test_build_location_ids_by_bit_filters_exact_minor_chest_locations():
    filtered_map = KirbyAmClient._build_location_ids_by_bit(
        LocationCategory.MINOR_CHEST,
        include_predicate=lambda loc: not _is_exact_minor_chest_location(loc),
    )

    filtered_ids = {location_id for location_ids in filtered_map.values() for location_id in location_ids}
    report_only_ids = {
        loc.location_id
        for loc in data.locations.values()
        if loc.category == LocationCategory.MINOR_CHEST and _is_exact_minor_chest_location(loc)
    }

    assert not filtered_ids  # All 65 physical minor checks now have exact sources.
    assert len(report_only_ids) == 65
    assert filtered_ids.isdisjoint(report_only_ids)


def test_build_room_metadata_maps_returns_sorted_boss_location_lists():
    _, _, _, boss_room_lookup = KirbyAmClient._build_room_metadata_maps()

    assert boss_room_lookup
    for location_ids in boss_room_lookup.values():
        assert location_ids == sorted(location_ids)


def test_runtime_room_maps_use_authored_visits_without_reparsing(monkeypatch):
    from .. import client as client_module

    rooms = load_json_data("regions/rooms.json")
    expected_visits = {}
    for key, room in rooms.items():
        metadata = room.get("room_sanity")
        if not isinstance(metadata, dict) and isinstance(room.get("locations"), dict):
            metadata = room["locations"].get("room_sanity")
        if isinstance(metadata, dict) and metadata.get("bit_index") is not None:
            expected_visits[int(metadata["bit_index"])] = key
    expected_bosses: dict[str, list[int]] = {}
    for location in data.locations.values():
        if location.category == LocationCategory.BOSS_DEFEAT and location.parent_region in rooms:
            expected_bosses.setdefault(location.parent_region, []).append(location.location_id)

    def fail_if_reparsed(path):
        pytest.fail(f"Client should not read {path} when assembling room lookup maps")

    monkeypatch.setattr(client_module, "load_json_data", fail_if_reparsed)
    labels, visits, areas, bosses = KirbyAmClient._build_room_metadata_maps()
    assert visits == expected_visits
    assert labels == {index: format_room_region_label(key) for index, key in expected_visits.items()}
    assert bosses == {key: sorted(ids) for key, ids in expected_bosses.items()}
    assert len(visits) == len(areas) == 263
    enabled_checks = {loc.bit_index for loc in data.locations.values() if loc.category == LocationCategory.ROOM_SANITY}
    assert enabled_checks <= visits.keys()
    assert len(enabled_checks) == 263


def test_runtime_room_map_keeps_physical_visit_without_enabled_check(monkeypatch):
    from ..data import AuthoredRoom

    key = "REGION_RAINBOW_ROUTE/ROOM_1_99"
    monkeypatch.setitem(data.authored_rooms, key, AuthoredRoom("Test-only label", (), "", None, 287))
    labels, visits, areas, _ = KirbyAmClient._build_room_metadata_maps()
    assert labels[287] == key
    assert visits[287] == key
    assert areas[287] == 1


@pytest.mark.asyncio
async def test_validate_rom_reads_auth_from_rom_domain_offset(mock_bizhawk_context):
    client = KirbyAmClient()

    original_auth_addr = data.rom_addresses.get("gArchipelagoInfo")
    data.rom_addresses["gArchipelagoInfo"] = 0x00F00000
    try:
        with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
            mock_read.side_effect = [
                [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
                [b'\x01' + (b'\x00' * 15)],
                [b'\x00\xF0\x00\xF8'],
            ]

            assert await client.validate_rom(mock_bizhawk_context) is True

        mock_read.assert_any_await(
            mock_bizhawk_context.bizhawk_ctx,
            [(0x00F00000, 16, "ROM")],
        )
    finally:
        if original_auth_addr is None:
            data.rom_addresses.pop("gArchipelagoInfo", None)
        else:
            data.rom_addresses["gArchipelagoInfo"] = original_auth_addr


@pytest.mark.asyncio
async def test_validate_rom_rejects_missing_auth_address(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    original_auth_addr = data.rom_addresses.pop("gArchipelagoInfo", None)
    try:
        with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
             patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
            mock_read.side_effect = [
                [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            ]

            with caplog.at_level(logging.ERROR):
                assert await client.validate_rom(mock_bizhawk_context) is False

            mock_display.assert_awaited_once_with(
                mock_bizhawk_context.bizhawk_ctx,
                "Unable to load ROM: patch metadata address is missing.",
            )
        assert "missing rom address 'gArchipelagoInfo'" in caplog.text
    finally:
        if original_auth_addr is not None:
            data.rom_addresses["gArchipelagoInfo"] = original_auth_addr


@pytest.mark.asyncio
async def test_validate_rom_rejects_unpatched_kirby_rom(mock_bizhawk_context, caplog):
    client = KirbyAmClient()
    mock_bizhawk_context.rom_hash = KirbyAmProcedurePatch.hash

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_read.assert_not_awaited()
    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Unable to load ROM: base ROM detected. Please use a patched ROM.",
    )
    assert "unpatched Kirby & The Amazing Mirror ROM" in caplog.text


@pytest.mark.asyncio
async def test_validate_rom_rejects_missing_auth_block_read(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.side_effect = [
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            bizhawk.RequestFailedError("Connection closed"),
        ]

        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Unable to load ROM: could not read patch metadata.",
    )
    assert "unpatched Kirby & The Amazing Mirror ROM" not in caplog.text
    assert "ROM auth read failed during validation" in caplog.text


@pytest.mark.asyncio
async def test_validate_rom_rejects_non_kirby_header(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.side_effect = [
            [b'POKEMON EMER', b'BPEE', b'01'],
        ]

        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_display.assert_not_awaited()
    assert "ROM validation failed" in caplog.text


@pytest.mark.asyncio
async def test_validate_rom_rejects_empty_patch_metadata(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.side_effect = [
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            [b'\x00' * 16],
        ]

        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Unable to load ROM: missing patch metadata. Rebuild your patched ROM.",
    )
    assert "KirbyAM patch metadata was missing" in caplog.text


@pytest.mark.asyncio
async def test_validate_rom_rejects_missing_main_hook_patch(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.side_effect = [
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            [b'\x01' + (b'\x00' * 15)],
            [b'\x00\x00\x00\x00'],
        ]

        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Unable to load ROM: this is not a compatible KirbyAM patched ROM.",
    )
    assert "main hook callsite" in caplog.text


@pytest.mark.asyncio
async def test_validate_rom_rejects_main_hook_probe_read_failure(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.side_effect = [
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            [b'\x01' + (b'\x00' * 15)],
            bizhawk.RequestFailedError("Connection closed"),
        ]

        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Unable to load ROM: could not verify patch compatibility.",
    )
    assert "main hook opcode probe failed during validation" in caplog.text


@pytest.mark.asyncio
async def test_validate_rom_rejects_empty_patch_metadata_logs_once(mock_bizhawk_context, caplog):
    client = KirbyAmClient()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.side_effect = [
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            [b'\x00' * 16],
            [b'KIRBYAM APV2', b'B8KE', b'01'], [bytes.fromhex('060a02a9')],
            [b'\x00' * 16],
        ]

        with caplog.at_level(logging.INFO):
            assert await client.validate_rom(mock_bizhawk_context) is False
            assert await client.validate_rom(mock_bizhawk_context) is False

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Unable to load ROM: missing patch metadata. Rebuild your patched ROM.",
    )
    assert caplog.text.count("KirbyAM patch metadata was missing") == 1


@pytest.mark.asyncio
async def test_poll_locations_is_noop_and_does_not_read_ram(mock_bizhawk_context):
    """Shard polling is disabled for AP checks and should no-op without RAM reads."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client._poll_locations(mock_bizhawk_context)
        mock_read.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_locations_does_not_send_location_checks(mock_bizhawk_context):
    """No LocationChecks should ever be emitted by shard polling."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.checked_locations = set()

    with patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_locations(mock_bizhawk_context)
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_native_map_ownership_sets_all_map_bits_for_starting_option(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["start_with_all_maps"] = True

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [(1).to_bytes(4, 'little')]

        await client._reconcile_native_map_ownership(mock_bizhawk_context)

    expected_bits = 1
    for area_id in range(1, 10):
        expected_bits |= 1 << area_id
    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(
            data.native_ram_addresses["big_chest_bitfield_native"],
            expected_bits.to_bytes(4, 'little'),
            "System Bus",
        )],
    )


@pytest.mark.asyncio
async def test_reconcile_native_map_ownership_uses_only_delivered_map_items(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 2
    mock_bizhawk_context.items_received = [
        Mock(item=3860010, player=1),
        Mock(item=3860024, player=1),
        Mock(item=3860017, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [(0).to_bytes(4, 'little')]

        await client._reconcile_native_map_ownership(mock_bizhawk_context)

    expected_bits = (1 << 1) | (1 << 4)
    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(
            data.native_ram_addresses["big_chest_bitfield_native"],
            expected_bits.to_bytes(4, 'little'),
            "System Bus",
        )],
    )


@pytest.mark.asyncio
async def test_reconcile_native_map_ownership_skips_write_when_native_bits_match(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 1
    mock_bizhawk_context.items_received = [Mock(item=3860013, player=1)]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [((1 << 6)).to_bytes(4, 'little')]

        await client._reconcile_native_map_ownership(mock_bizhawk_context)

    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_native_map_ownership_does_not_clear_existing_managed_bits_when_cursor_is_behind(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 0
    mock_bizhawk_context.items_received = [Mock(item=3860013, player=1)]

    # Existing Olive Ocean map bit is already present in native state.
    current_bits = 1 << 6

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [current_bits.to_bytes(4, 'little')]

        await client._reconcile_native_map_ownership(mock_bizhawk_context)

    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_native_shard_ownership_restores_bits_after_save_loss(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    shard_items = sorted(
        (item.item_id, item.label)
        for item in data.items.values()
        if "Shards" in item.tags
    )
    assert len(shard_items) >= 2

    client._delivered_item_index = 2
    mock_bizhawk_context.items_received = [
        Mock(item=shard_items[0][0], player=1),
        Mock(item=shard_items[1][0], player=1),
    ]

    expected_bits = client._ap_owned_native_shard_bits(mock_bizhawk_context)
    assert expected_bits != 0

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        # Native + delivered shard transport are both zeroed (fresh SaveRAM style state).
        mock_read.return_value = [b'\x00', (0).to_bytes(4, 'little')]

        await client._reconcile_native_shard_ownership(mock_bizhawk_context)

    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [
            (
                data.native_ram_addresses["shard_bitfield_native"],
                bytes([expected_bits & 0xFF]),
                "System Bus",
            ),
            (
                data.transport_ram_addresses["delivered_shard_bitfield"],
                int(expected_bits).to_bytes(4, 'little'),
                "System Bus",
            ),
        ],
    )


@pytest.mark.asyncio
async def test_reconcile_native_shard_ownership_skips_when_state_matches(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    shard_item = next(item.item_id for item in data.items.values() if "Shards" in item.tags)
    client._delivered_item_index = 1
    mock_bizhawk_context.items_received = [Mock(item=shard_item, player=1)]
    expected_bits = client._ap_owned_native_shard_bits(mock_bizhawk_context)

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [bytes([expected_bits & 0xFF]), int(expected_bits).to_bytes(4, 'little')]

        await client._reconcile_native_shard_ownership(mock_bizhawk_context)

    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_native_shard_ownership_does_not_clear_existing_bits_when_cursor_is_behind(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 0

    # Existing native + delivered shard bit 6 is present while AP desired bits are empty.
    current_native = 1 << 6
    current_delivered = 1 << 6

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [bytes([current_native & 0xFF]), int(current_delivered).to_bytes(4, 'little')]

        await client._reconcile_native_shard_ownership(mock_bizhawk_context)

    mock_write.assert_not_awaited()


def test_ap_owned_native_map_bits_updates_cache_incrementally(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.items_received = [
        Mock(item=3860010, player=1),
        Mock(item=3860024, player=1),
        Mock(item=3860017, player=1),
    ]
    client._delivered_item_index = 2

    with patch.object(client, '_extract_delivery_item_fields', wraps=client._extract_delivery_item_fields) as wrapped_extract:
        first_bits = client._ap_owned_native_map_bits(mock_bizhawk_context)
        first_call_count = wrapped_extract.call_count

        second_bits = client._ap_owned_native_map_bits(mock_bizhawk_context)

        client._delivered_item_index = 3
        third_bits = client._ap_owned_native_map_bits(mock_bizhawk_context)

    first_expected = (
        (1 << _MAP_ITEM_ID_TO_AREA_ID[3860010])
        | (1 << _MAP_ITEM_ID_TO_AREA_ID[3860024])
    )
    third_expected = first_expected | (1 << _MAP_ITEM_ID_TO_AREA_ID[3860017])
    assert first_bits == first_expected
    assert second_bits == first_bits
    assert third_bits == third_expected
    assert first_call_count == 2
    assert wrapped_extract.call_count == 3


def test_ap_owned_native_map_bits_rebuilds_after_delivered_index_rewind(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.items_received = [
        Mock(item=3860010, player=1),
        Mock(item=3860024, player=1),
        Mock(item=3860017, player=1),
    ]

    client._delivered_item_index = 3
    _ = client._ap_owned_native_map_bits(mock_bizhawk_context)

    client._delivered_item_index = 1
    rewound_bits = client._ap_owned_native_map_bits(mock_bizhawk_context)

    assert rewound_bits == (1 << _MAP_ITEM_ID_TO_AREA_ID[3860010])


def test_area_key_client_mapping_follows_item_catalog_and_shared_label_contract():
    expected_mapping = {
        item.item_id: AREA_KEY_AREA_ID_BY_LABEL[item.label]
        for item in data.items.values()
        if item.item_id is not None and item.label in AREA_KEY_AREA_ID_BY_LABEL
    }

    assert _AREA_KEY_ITEM_ID_TO_AREA_ID == expected_mapping
    assert sorted(_AREA_KEY_ITEM_ID_TO_AREA_ID) == [*range(3860041, 3860049), 3860056]
    assert _AREA_KEY_ITEM_ID_TO_AREA_ID[3860056] == 1
    assert set(_AREA_KEY_ITEM_ID_TO_AREA_ID.values()) == set(range(1, 10))


def test_ap_owned_area_key_bits_uses_starting_and_confirmed_delivery_prefix(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["area_keys"] = True
    mock_bizhawk_context.slot_data["starting_area_key_bitfield"] = (1 << 2) | (1 << 31)
    mock_bizhawk_context.items_received = [
        Mock(item=3860042, player=77),
        Mock(item=3860048, player=22),
        Mock(item=3860044, player=1),
    ]
    client._delivered_item_index = 2

    owned_bits = client._ap_owned_area_key_bits(mock_bizhawk_context)

    assert owned_bits == (1 << 2) | (1 << 3) | (1 << 9)
    assert owned_bits & ~_MANAGED_AREA_KEY_BITMASK == 0
    assert not owned_bits & (1 << _AREA_KEY_ITEM_ID_TO_AREA_ID[3860044])


def test_ap_owned_area_key_bits_never_reads_network_item_sender(mock_bizhawk_context):
    class ReceivedAreaKey:
        item = 3860041

        @property
        def player(self):
            raise AssertionError("NetworkItem.player is the sender, not the receiving slot")

    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["area_keys"] = True
    mock_bizhawk_context.slot_data["starting_area_key_bitfield"] = 0
    mock_bizhawk_context.items_received = [ReceivedAreaKey()]
    client._delivered_item_index = 1

    assert client._ap_owned_area_key_bits(mock_bizhawk_context) == 1 << 2


def test_ap_owned_area_key_bits_rebuilds_exact_mask_after_delivery_cursor_rewind(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["area_keys"] = True
    mock_bizhawk_context.slot_data["starting_area_key_bitfield"] = 1 << 7
    mock_bizhawk_context.items_received = [
        Mock(item=3860041, player=9),
        Mock(item=3860042, player=8),
        Mock(item=3860048, player=7),
    ]

    client._delivered_item_index = 3
    assert client._ap_owned_area_key_bits(mock_bizhawk_context) == (
        (1 << 2) | (1 << 3) | (1 << 7) | (1 << 9)
    )

    client._delivered_item_index = 1
    assert client._ap_owned_area_key_bits(mock_bizhawk_context) == (1 << 2) | (1 << 7)


def test_area_key_delivery_cache_resets_for_reconnect_rebuild(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["area_keys"] = True
    mock_bizhawk_context.slot_data["starting_area_key_bitfield"] = 0
    mock_bizhawk_context.items_received = [
        Mock(item=3860041, player=1),
        Mock(item=3860042, player=1),
    ]
    client._delivered_item_index = 2
    assert client._ap_owned_area_key_bits(mock_bizhawk_context) == (1 << 2) | (1 << 3)

    client._reset_reconnect_transient_state()

    assert client._cached_delivered_area_key_bits == 0
    assert client._cached_area_key_bits_index == 0
    assert client._cached_area_key_bits_items_len == 0

    mock_bizhawk_context.items_received = [Mock(item=3860048, player=99)]
    client._delivered_item_index = 1
    assert client._ap_owned_area_key_bits(mock_bizhawk_context) == 1 << 9


@pytest.mark.asyncio
async def test_sync_area_key_runtime_config_writes_exact_confirmed_mask(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["area_keys"] = True
    mock_bizhawk_context.slot_data["starting_area_key_bitfield"] = 1 << 2
    mock_bizhawk_context.items_received = [
        Mock(item=3860042, player=88),
        Mock(item=3860048, player=1),
    ]
    client._delivered_item_index = 1
    area_key_addr = 0x0203B0C0

    with patch.dict(
        data.transport_ram_addresses,
        {"area_key_bitfield_runtime": area_key_addr},
        clear=False,
    ), patch(
        'worlds.kirbyam.client.bizhawk.read',
        new_callable=AsyncMock,
        return_value=[(1 << 9).to_bytes(4, 'little')],
    ) as mock_read, patch(
        'worlds.kirbyam.client.bizhawk.write',
        new_callable=AsyncMock,
    ) as mock_write:
        await client._sync_area_key_runtime_config(mock_bizhawk_context)

    desired_bits = (1 << 2) | (1 << 3)
    mock_read.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(area_key_addr, 4, "System Bus")],
    )
    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(area_key_addr, desired_bits.to_bytes(4, "little"), "System Bus")],
    )


@pytest.mark.asyncio
async def test_sync_area_key_runtime_config_skips_write_when_mask_matches(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["area_keys"] = True
    mock_bizhawk_context.slot_data["starting_area_key_bitfield"] = 1 << 2
    client._delivered_item_index = 0
    area_key_addr = 0x0203B0C0

    with patch.dict(
        data.transport_ram_addresses,
        {"area_key_bitfield_runtime": area_key_addr},
        clear=False,
    ), patch(
        'worlds.kirbyam.client.bizhawk.read',
        new_callable=AsyncMock,
        return_value=[(1 << 2).to_bytes(4, 'little')],
    ) as mock_read, patch(
        'worlds.kirbyam.client.bizhawk.write',
        new_callable=AsyncMock,
    ) as mock_write:
        await client._sync_area_key_runtime_config(mock_bizhawk_context)

    mock_read.assert_awaited_once()
    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_major_chest_sends_location_checks_for_set_bits(mock_bizhawk_context):
    """Set transport major-chest bits should map to major-chest LocationChecks."""
    client = KirbyAmClient()
    client.initialize_client()

    world_map = data.locations["MAJOR_CHEST_WORLD_MAP"].location_id
    cabbage = data.locations["MAJOR_CHEST_CABBAGE_CAVERN"].location_id
    olive = data.locations["MAJOR_CHEST_OLIVE_OCEAN"].location_id
    peppermint = data.locations["MAJOR_CHEST_PEPPERMINT_PALACE"].location_id
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"major_chest_flags": 0x0203B028}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        # Bits 0, 3, 6, 7 set => World Map, Cabbage, Olive, Peppermint major chests.
        mock_read.return_value = [((1 << 0) | (1 << 3) | (1 << 6) | (1 << 7)).to_bytes(4, 'little')]

        await client._poll_major_chest_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [cabbage, olive, peppermint, world_map]}
    ])


@pytest.mark.asyncio
async def test_poll_major_chest_tutorial_mode_sends_only_world_map_check(mock_bizhawk_context):
    """Tutorial polling must ignore every major-chest flag except bit 0."""
    client = KirbyAmClient()
    client.initialize_client()
    world_map = data.locations["MAJOR_CHEST_WORLD_MAP"].location_id

    with patch.dict(data.transport_ram_addresses, {"major_chest_flags": 0x0203B028}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        # Bit 3 belongs to Cabbage Cavern and must not be reported from tutorial mode.
        mock_read.return_value = [((1 << 0) | (1 << 3)).to_bytes(4, 'little')]

        await client._poll_major_chest_locations(mock_bizhawk_context, tutorial_world_map_only=True)

    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [world_map]}])


@pytest.mark.asyncio
async def test_poll_major_chest_skips_already_server_acknowledged(mock_bizhawk_context):
    """No major-chest resend when server already acknowledges all mapped transport checks."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    olive = data.locations["MAJOR_CHEST_OLIVE_OCEAN"].location_id
    mock_bizhawk_context.checked_locations = {olive}

    with patch.dict(data.transport_ram_addresses, {"major_chest_flags": 0x0203B028}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [((1 << 6)).to_bytes(4, 'little')]

        await client._poll_major_chest_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()
    assert mock_logger.debug.called
    assert "dedupe suppressed major-chest LocationChecks" in mock_logger.debug.call_args.args[0]
    assert mock_logger.debug.call_args.args[1] == [olive]


@pytest.mark.asyncio
async def test_poll_major_chest_skips_when_address_missing(mock_bizhawk_context):
    """Missing transport major chest address should no-op safely."""
    client = KirbyAmClient()
    client.initialize_client()

    transport_without_chests = {k: v for k, v in data.transport_ram_addresses.items() if k != "major_chest_flags"}
    ram_without_chests = {k: v for k, v in data.ram_addresses.items() if k != "major_chest_flags"}

    with patch.dict(data.transport_ram_addresses, transport_without_chests, clear=True), \
         patch.dict(data.ram_addresses, ram_without_chests, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_major_chest_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_shard_poll_does_not_trigger_major_chest_locations(mock_bizhawk_context):
    """Shard polling should not emit major-chest location IDs."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.checked_locations = set()

    with patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()


def _minor_chest_event_ring(*source_ptrs: int) -> bytes:
    slots = [0] * 8
    for sequence, source_ptr in enumerate(source_ptrs):
        slots[sequence & 7] = source_ptr
    return b"".join(value.to_bytes(4, "little") for value in slots)


@pytest.mark.asyncio
async def test_poll_minor_chest_event_sends_exact_source_location(mock_bizhawk_context):
    """A full GBA ROM source pointer should map to exactly its physical chest check."""
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    mock_bizhawk_context.checked_locations = set()

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [
            (1).to_bytes(4, "little"),
            _minor_chest_event_ring(0x08000000 + target.source_rom_offset),
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [target.location_id]}])
    assert client._last_minor_chest_event_counter == 1


def test_minor_chest_source_ptr_map_contains_only_unique_verified_sources():
    client = KirbyAmClient()
    client.initialize_client()

    active_locations = [
        loc for loc in data.locations.values()
        if loc.category == LocationCategory.MINOR_CHEST and loc.source_rom_offset is not None
    ]
    assert len(active_locations) == 65
    assert len({loc.source_rom_offset for loc in active_locations}) == 65
    assert sorted(loc.location_id for loc in active_locations) == list(range(3960500, 3960524)) + list(range(3960566, 3960607))
    assert sum("NativeRewardConsumable" in loc.tags for loc in active_locations) == 41
    assert sum("NativeRewardCollection" in loc.tags for loc in active_locations) == 24
    assert len(client._minor_chest_location_id_by_source_ptr) == 65
    assert client._minor_chest_location_id_by_source_ptr == {
        loc.source_rom_offset: loc.location_id for loc in active_locations
    }


@pytest.mark.asyncio
async def test_poll_minor_chest_event_rejects_nearby_unverified_source_alias(mock_bizhawk_context):
    """A pointer offset by 0xC must not be guessed as a different chest."""
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [
            (1).to_bytes(4, "little"),
            _minor_chest_event_ring(0x08000000 + target.source_rom_offset + 0xC),
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()
    assert client._last_minor_chest_event_counter == 1


@pytest.mark.asyncio
async def test_poll_minor_chest_event_deduplicates_unchanged_counter(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_MOONLIGHT_MANSION_2_20"]
    raw_counter = (1).to_bytes(4, "little")
    raw_ring = _minor_chest_event_ring(0x08000000 + target.source_rom_offset)

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [raw_counter, raw_ring]
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        mock_bizhawk_context.checked_locations.add(target.location_id)
        await client._poll_minor_chest_locations(mock_bizhawk_context)

    assert mock_send.await_count == 1
    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [target.location_id]}])


@pytest.mark.asyncio
async def test_minor_chest_retries_until_server_acknowledges(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (1).to_bytes(4, "little"),
            _minor_chest_event_ring(0x08000000 + target.source_rom_offset),
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        assert mock_bizhawk_context.send_msgs.await_count == 2
        assert client._pending_minor_chest_locations == {target.location_id}
        mock_bizhawk_context.checked_locations.add(target.location_id)
        await client._poll_minor_chest_locations(mock_bizhawk_context)
    assert mock_bizhawk_context.send_msgs.await_count == 2
    assert not client._pending_minor_chest_locations


@pytest.mark.asyncio
async def test_minor_chest_retains_check_when_send_raises(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    mock_bizhawk_context.send_msgs.side_effect = [ConnectionError("socket closed"), None]
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (1).to_bytes(4, "little"),
            _minor_chest_event_ring(0x08000000 + target.source_rom_offset),
        ]
        with pytest.raises(ConnectionError, match="socket closed"):
            await client._poll_minor_chest_locations(mock_bizhawk_context)
        await client._poll_minor_chest_locations(mock_bizhawk_context)
    assert mock_bizhawk_context.send_msgs.await_count == 2
    assert client._pending_minor_chest_locations == {target.location_id}


@pytest.mark.asyncio
async def test_minor_chest_pending_check_survives_ring_overwrite(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(1).to_bytes(4, "little"), _minor_chest_event_ring(0x08000000 + target.source_rom_offset)],
            [(10).to_bytes(4, "little"), _minor_chest_event_ring()],
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        await client._poll_minor_chest_locations(mock_bizhawk_context)
    assert mock_bizhawk_context.send_msgs.await_count == 2
    mock_bizhawk_context.send_msgs.assert_awaited_with([
        {"cmd": "LocationChecks", "locations": [target.location_id]}
    ])


@pytest.mark.asyncio
async def test_minor_chest_pending_check_survives_transient_reconnect(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(1).to_bytes(4, "little"), _minor_chest_event_ring(0x08000000 + target.source_rom_offset)],
            [(0).to_bytes(4, "little"), _minor_chest_event_ring()],
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        client._reset_reconnect_transient_state()
        await client._poll_minor_chest_locations(mock_bizhawk_context)
    assert mock_bizhawk_context.send_msgs.await_count == 2
    assert client._pending_minor_chest_locations == {target.location_id}


@pytest.mark.asyncio
@pytest.mark.parametrize("field,new_value", [("auth", "different ROM"), ("slot", 2), ("team", 1),
                                             ("server_seed_name", "different seed")])
async def test_minor_chest_pending_check_does_not_cross_sessions(mock_bizhawk_context, field, new_value):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(1).to_bytes(4, "little"), _minor_chest_event_ring(0x08000000 + target.source_rom_offset)],
            [(0).to_bytes(4, "little"), _minor_chest_event_ring()],
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        setattr(mock_bizhawk_context, field, new_value)
        await client._poll_minor_chest_locations(mock_bizhawk_context)
    assert mock_bizhawk_context.send_msgs.await_count == 1
    assert not client._pending_minor_chest_locations


@pytest.mark.asyncio
async def test_minor_chest_pending_check_respects_updated_active_locations(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (1).to_bytes(4, "little"),
            _minor_chest_event_ring(0x08000000 + target.source_rom_offset),
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)
        mock_bizhawk_context.server_locations = {data.locations["MINOR_CHEST_CABBAGE_CAVERN_3_09"].location_id}
        await client._poll_minor_chest_locations(mock_bizhawk_context)
    assert mock_bizhawk_context.send_msgs.await_count == 1
    assert not client._pending_minor_chest_locations


@pytest.mark.asyncio
async def test_poll_minor_chest_event_respects_active_slot_locations(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    target = data.locations["MINOR_CHEST_CABBAGE_CAVERN_3_09"]
    other = data.locations["MINOR_CHEST_OLIVE_OCEAN_6_16"]
    mock_bizhawk_context.server_locations = {target.location_id}

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [
            (2).to_bytes(4, "little"),
            _minor_chest_event_ring(
                0x08000000 + target.source_rom_offset,
                0x08000000 + other.source_rom_offset,
            ),
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [target.location_id]}])
    assert other.location_id not in mock_send.await_args.args[0][0]["locations"]


@pytest.mark.asyncio
async def test_poll_minor_chest_event_counter_regression_resets_baseline(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._last_minor_chest_event_counter = 5

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [
            (1).to_bytes(4, "little"),
            _minor_chest_event_ring(),
        ]
        await client._poll_minor_chest_locations(mock_bizhawk_context)

    assert client._last_minor_chest_event_counter == 1
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_vitality_chest_sends_location_checks_for_set_bits(mock_bizhawk_context):
    """Set transport vitality-chest bits should map to vitality-chest LocationChecks."""
    client = KirbyAmClient()
    client.initialize_client()

    carrot = data.locations["VITALITY_CHEST_CARROT_CASTLE"].location_id
    olive = data.locations["VITALITY_CHEST_OLIVE_OCEAN"].location_id
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"vitality_chest_flags": 0x0203B02C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        # Bits 0 and 1 set => Carrot Castle and Olive Ocean vitality chests.
        mock_read.return_value = [((1 << 0) | (1 << 1)).to_bytes(4, 'little')]

        await client._poll_vitality_chest_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [carrot, olive]}
    ])


@pytest.mark.asyncio
async def test_poll_vitality_chest_skips_already_server_acknowledged(mock_bizhawk_context):
    """No vitality-chest resend when server already acknowledges all mapped transport checks."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    carrot = data.locations["VITALITY_CHEST_CARROT_CASTLE"].location_id
    mock_bizhawk_context.checked_locations = {carrot}

    with patch.dict(data.transport_ram_addresses, {"vitality_chest_flags": 0x0203B02C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [((1 << 0)).to_bytes(4, 'little')]

        await client._poll_vitality_chest_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()
    assert mock_logger.debug.called
    assert "dedupe suppressed vitality-chest LocationChecks" in mock_logger.debug.call_args.args[0]
    assert mock_logger.debug.call_args.args[1] == [carrot]


@pytest.mark.asyncio
async def test_poll_vitality_chest_skips_when_address_missing(mock_bizhawk_context):
    """Missing transport vitality chest address should no-op safely."""
    client = KirbyAmClient()
    client.initialize_client()

    transport_without_chests = {k: v for k, v in data.transport_ram_addresses.items() if k != "vitality_chest_flags"}
    ram_without_chests = {k: v for k, v in data.ram_addresses.items() if k != "vitality_chest_flags"}

    with patch.dict(data.transport_ram_addresses, transport_without_chests, clear=True), \
         patch.dict(data.ram_addresses, ram_without_chests, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_vitality_chest_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_sound_player_chest_sends_location_checks_for_set_bits(mock_bizhawk_context):
    """Set transport sound-player bit should map to Sound Player chest LocationChecks."""
    client = KirbyAmClient()
    client.initialize_client()

    sound_player = data.locations["SOUND_PLAYER_CHEST"].location_id
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"sound_player_chest_flags": 0x0203B030}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [((1 << 0)).to_bytes(4, 'little')]

        await client._poll_sound_player_chest_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [sound_player]}
    ])


@pytest.mark.asyncio
async def test_poll_sound_player_chest_skips_when_address_missing(mock_bizhawk_context):
    """Missing transport Sound Player chest address should no-op safely."""
    client = KirbyAmClient()
    client.initialize_client()

    transport_without_chests = {
        k: v for k, v in data.transport_ram_addresses.items() if k != "sound_player_chest_flags"
    }
    ram_without_chests = {k: v for k, v in data.ram_addresses.items() if k != "sound_player_chest_flags"}

    with patch.dict(data.transport_ram_addresses, transport_without_chests, clear=True), \
         patch.dict(data.ram_addresses, ram_without_chests, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_sound_player_chest_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_lever_locations_sends_location_checks_for_transport_bits(mock_bizhawk_context):
    """Physical lever activation transport bits should map to lever LocationChecks."""
    client = KirbyAmClient()
    client.initialize_client()

    moonlight = data.locations["LEVER_MOONLIGHT_MANSION_2_11"].location_id
    olive = data.locations["LEVER_OLIVE_OCEAN_6_13"].location_id
    carrot = data.locations["LEVER_CARROT_CASTLE_5_12"].location_id
    radish = data.locations["LEVER_RADISH_RUINS_8_12"].location_id
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"lever_activation_flags": 0x0203B0BC}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [((1 << 0) | (1 << 1) | (1 << 2) | (1 << 3)).to_bytes(4, 'little')]

        await client._poll_lever_locations(mock_bizhawk_context)

    mock_read.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(0x0203B0BC, 4, "System Bus")],
    )
    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [moonlight, olive, carrot, radish]}
    ])


@pytest.mark.asyncio
async def test_poll_lever_locations_skips_when_transport_address_missing(mock_bizhawk_context):
    """Missing lever activation transport address should no-op safely."""
    client = KirbyAmClient()
    client.initialize_client()

    transport_without_levers = {
        k: v for k, v in data.transport_ram_addresses.items() if k != "lever_activation_flags"
    }
    ram_without_levers = {k: v for k, v in data.ram_addresses.items() if k != "lever_activation_flags"}

    with patch.dict(data.transport_ram_addresses, transport_without_levers, clear=True), \
         patch.dict(data.ram_addresses, ram_without_levers, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_lever_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.parametrize(("transport_bit", "location_id"), [
    (11, 3960401),  # Native door 1: Moonlight Mansion.
    (1, 3960411),   # Native door 2: Rainbow Route East.
])
@pytest.mark.asyncio
async def test_poll_hub_switch_reports_only_the_pressed_switch(mock_bizhawk_context, transport_bit, location_id):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.side_effect = [
            [(0).to_bytes(4, 'little')],
            [(1 << transport_bit).to_bytes(4, 'little')],
        ]

        await client._poll_hub_switch_locations(mock_bizhawk_context)
        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [location_id]}
    ])


@pytest.mark.parametrize(("transport_bit", "location_id"), [(11, 3960401), (1, 3960411)])
@pytest.mark.asyncio
async def test_poll_hub_switch_reads_existing_saved_bits_without_migration(
    mock_bizhawk_context, transport_bit, location_id,
):
    client = KirbyAmClient()
    client.initialize_client()
    # Simulate reconnect to a seed with existing checks and a restored ROM flag.
    mock_bizhawk_context.checked_locations = {data.locations["HUB_SWITCH_CARROT"].location_id}

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [(1 << transport_bit).to_bytes(4, 'little')]
        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [location_id]}
    ])


@pytest.mark.asyncio
async def test_poll_hub_switch_ignores_retired_bit15_and_reports_canonical_rainbow_route_north(mock_bizhawk_context):
    """Only canonical bit 6 reports the Rainbow Route North switch."""
    client = KirbyAmClient()
    client.initialize_client()

    rr_north = data.locations["HUB_SWITCH_RAINBOW_ROUTE_NORTH"].location_id
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.side_effect = [
            [(0).to_bytes(4, 'little')],
            [(1 << 15).to_bytes(4, 'little')],
            [((1 << 15) | (1 << 6)).to_bytes(4, 'little')],
        ]

        await client._poll_hub_switch_locations(mock_bizhawk_context)
        await client._poll_hub_switch_locations(mock_bizhawk_context)

        mock_send.assert_not_awaited()
        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [rr_north]}
    ])


@pytest.mark.asyncio
async def test_poll_hub_switch_suppresses_pre_session_stale_bits(mock_bizhawk_context):
    """First hub-switch poll with empty checked_locations should baseline and suppress stale bits."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [((1 << 0)).to_bytes(4, 'little')]

        await client._poll_hub_switch_locations(mock_bizhawk_context)
        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()
    assert mock_logger.info.called
    assert "hub-switch baseline initialized" in mock_logger.info.call_args.args[0]
    assert mock_logger.info.call_args.kwargs.get("extra", {}).get("NoStream") is True


@pytest.mark.asyncio
async def test_poll_hub_switch_resends_with_unrelated_server_checks(mock_bizhawk_context):
    """First-poll hub-switch bits should resend when any server checks are already acknowledged."""
    client = KirbyAmClient()
    client.initialize_client()

    unrelated_location = next(
        loc.location_id
        for loc in data.locations.values()
        if loc.location_id is not None and loc.category != LocationCategory.HUB_SWITCH
    )
    peppermint_west = data.locations["HUB_SWITCH_PEPPERMINT_WEST"].location_id
    mock_bizhawk_context.checked_locations = {unrelated_location}

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [((1 << 0)).to_bytes(4, 'little')]

        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [peppermint_west]}
    ])


@pytest.mark.asyncio
async def test_poll_hub_switch_skips_already_server_acknowledged(mock_bizhawk_context):
    """No hub-switch resend when server already acknowledges all mapped transport checks."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    moonlight = data.locations["HUB_SWITCH_MOONLIGHT"].location_id
    moonlight_bit = 11  # ROM/SRAM transport bit, not the catalog index.
    mock_bizhawk_context.checked_locations = {moonlight}

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [((1 << moonlight_bit)).to_bytes(4, 'little')]

        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()
    assert mock_logger.debug.called
    assert "dedupe suppressed hub-switch LocationChecks" in mock_logger.debug.call_args.args[0]
    assert mock_logger.debug.call_args.args[1] == [moonlight]


@pytest.mark.asyncio
async def test_poll_hub_switch_skips_when_address_missing(mock_bizhawk_context):
    """Missing transport hub-switch address should no-op safely."""
    client = KirbyAmClient()
    client.initialize_client()

    transport_without_hub_switch = {k: v for k, v in data.transport_ram_addresses.items() if k != "hub_switch_flags"}
    ram_without_hub_switch = {k: v for k, v in data.ram_addresses.items() if k != "hub_switch_flags"}

    with patch.dict(data.transport_ram_addresses, transport_without_hub_switch, clear=True), \
         patch.dict(data.ram_addresses, ram_without_hub_switch, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_hub_switch_rebaselines_on_stream_marker_change(mock_bizhawk_context):
    """Hub-switch baseline persists across AP reconnect, but stream change forces re-baseline."""
    client = KirbyAmClient()
    client.initialize_client()

    rainbow_east = data.locations["HUB_SWITCH_RAINBOW_ROUTE_EAST"].location_id
    rainbow_east_bit = 1  # ROM/SRAM transport bit, not the catalog index.
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.bizhawk_ctx.streams = object()

    with patch.dict(data.transport_ram_addresses, {"hub_switch_flags": 0x0203B04C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.side_effect = [
            [((1 << 10)).to_bytes(4, 'little')],
            [((1 << 10)).to_bytes(4, 'little')],
            [((1 << 10) | (1 << rainbow_east_bit)).to_bytes(4, 'little')],
        ]

        await client._poll_hub_switch_locations(mock_bizhawk_context)

        # Simulate BizHawk stream identity change (ROM resync / reconnect).
        mock_bizhawk_context.bizhawk_ctx.streams = object()
        await client._poll_hub_switch_locations(mock_bizhawk_context)
        await client._poll_hub_switch_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [rainbow_east]}
    ])


@pytest.mark.asyncio
async def test_poll_room_entry_logging_logs_only_on_room_change(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {42: "REGION_TEST_ROOM"}
    client._room_region_key_by_doors_idx = {42: "ROOM_SANITY_1_20"}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(0x0010).to_bytes(2, 'little')],
            [(42).to_bytes(2, 'little')],
            [(0x0010).to_bytes(2, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)
        await client._poll_room_entry_logging(mock_bizhawk_context)

    assert mock_read.await_count == 3
    mock_bizhawk_context.send_msgs.assert_awaited_once_with([{
        "cmd": "Bounce",
        "slots": [mock_bizhawk_context.slot],
        "data": {
            "type": _ROOM_UPDATE_BOUNCE_TYPE,
            "nativeRoomId": 0x0010,
            "doorsIdx": 42,
            "roomRegionKey": "ROOM_SANITY_1_20",
            "roomLabel": "REGION_TEST_ROOM",
        },
    }])
    mock_logger.info.assert_called_once_with(
        "KirbyAM: entered room %s (native=0x%04x, doorsIdx=%d)",
        "REGION_TEST_ROOM",
        0x0010,
        42,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_room_entry_logging_reads_doors_idx_from_rom_lookup(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {7: "REGION_LOOKUP_ROOM"}
    client._room_region_key_by_doors_idx = {7: "ROOM_SANITY_2_01"}

    native_room_id = 0x0021
    expected_rom_addr = _ROOM_PROPS_ROM_BASE + native_room_id * _ROOM_PROPS_STRIDE + _ROOM_PROPS_DOORS_IDX_OFFSET

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [native_room_id.to_bytes(2, 'little')],
            [(7).to_bytes(2, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)

    mock_read.assert_any_await(
        mock_bizhawk_context.bizhawk_ctx,
        [(expected_rom_addr, 2, "ROM")],
    )
    mock_bizhawk_context.send_msgs.assert_awaited_once_with([{
        "cmd": "Bounce",
        "slots": [mock_bizhawk_context.slot],
        "data": {
            "type": _ROOM_UPDATE_BOUNCE_TYPE,
            "nativeRoomId": native_room_id,
            "doorsIdx": 7,
            "roomRegionKey": "ROOM_SANITY_2_01",
            "roomLabel": "REGION_LOOKUP_ROOM",
        },
    }])
    mock_logger.info.assert_called_once_with(
        "KirbyAM: entered room %s (native=0x%04x, doorsIdx=%d)",
        "REGION_LOOKUP_ROOM",
        native_room_id,
        7,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_room_entry_logging_handles_rom_lookup_failure(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._last_native_room_id = 0x0002
    client._last_room_region_key = "REGION_MUSTARD_MOUNTAIN/ROOM_4_WARP"

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(0x0003).to_bytes(2, 'little')],
            bizhawk.SyncError("lookup failed"),
            [(0x00).to_bytes(4, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)

    mock_logger.info.assert_called_once_with(
        "KirbyAM: room entry — native=0x%04x (doorsIdx lookup failed)",
        0x0003,
        extra={"NoStream": True, "skip_gui": True},
    )
    assert client._last_room_region_key == ""


@pytest.mark.asyncio
async def test_poll_room_entry_logging_clears_room_region_key_on_short_rom_read(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._last_native_room_id = 0x0002
    client._last_room_region_key = "REGION_MUSTARD_MOUNTAIN/ROOM_4_WARP"

    with patch.dict(
        data.transport_ram_addresses,
        {"shard_bitfield": 0x0203B000},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(0x0008).to_bytes(2, 'little')],
            [b'\x0b'],
            [(0x00000000).to_bytes(4, 'little')],  # shard_bitfield for fallback
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)

    assert client._last_room_region_key == ""


@pytest.mark.asyncio
async def test_poll_room_entry_logging_retries_after_short_rom_read(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {11: "REGION_RETRY_ROOM"}
    client._room_region_key_by_doors_idx = {11: "ROOM_SANITY_3_02"}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(0x0008).to_bytes(2, 'little')],
            [b'\x0b'],
            [(0x0008).to_bytes(2, 'little')],
            [(11).to_bytes(2, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)
        await client._poll_room_entry_logging(mock_bizhawk_context)

    assert client._last_native_room_id == 0x0008
    mock_bizhawk_context.send_msgs.assert_awaited_once_with([{
        "cmd": "Bounce",
        "slots": [mock_bizhawk_context.slot],
        "data": {
            "type": _ROOM_UPDATE_BOUNCE_TYPE,
            "nativeRoomId": 0x0008,
            "doorsIdx": 11,
            "roomRegionKey": "ROOM_SANITY_3_02",
            "roomLabel": "REGION_RETRY_ROOM",
        },
    }])
    mock_logger.info.assert_called_once_with(
        "KirbyAM: entered room %s (native=0x%04x, doorsIdx=%d)",
        "REGION_RETRY_ROOM",
        0x0008,
        11,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_room_entry_logging_re_emits_on_reconnect_state_reset(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {9: "REGION_RECONNECT_ROOM"}
    client._room_region_key_by_doors_idx = {9: "ROOM_SANITY_4_01"}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(0x0015).to_bytes(2, 'little')],
            [(9).to_bytes(2, 'little')],
            [(0x0015).to_bytes(2, 'little')],
            [(9).to_bytes(2, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)
        client._reset_reconnect_transient_state()
        await client._poll_room_entry_logging(mock_bizhawk_context)

    assert mock_bizhawk_context.send_msgs.await_count == 2
    first_payload = mock_bizhawk_context.send_msgs.await_args_list[0].args[0][0]
    second_payload = mock_bizhawk_context.send_msgs.await_args_list[1].args[0][0]
    assert first_payload["cmd"] == "Bounce"
    assert second_payload["cmd"] == "Bounce"
    assert first_payload["data"]["type"] == _ROOM_UPDATE_BOUNCE_TYPE
    assert second_payload["data"]["type"] == _ROOM_UPDATE_BOUNCE_TYPE
    assert first_payload["data"]["nativeRoomId"] == 0x0015
    assert second_payload["data"]["nativeRoomId"] == 0x0015


@pytest.mark.asyncio
async def test_poll_room_entry_logging_retries_after_bounce_send_failure(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {12: "REGION_SEND_RETRY_ROOM"}
    client._room_region_key_by_doors_idx = {12: "ROOM_SANITY_5_10"}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(0x0020).to_bytes(2, 'little')],
            [(12).to_bytes(2, 'little')],
            [(0x0020).to_bytes(2, 'little')],
            [(12).to_bytes(2, 'little')],
        ]
        mock_send.side_effect = [RuntimeError("socket down"), None]

        await client._poll_room_entry_logging(mock_bizhawk_context)
        assert client._last_native_room_id == 0x0020
        assert client._last_sent_room_update_native_room_id is None

        await client._poll_room_entry_logging(mock_bizhawk_context)

    assert client._last_native_room_id == 0x0020
    assert client._last_sent_room_update_native_room_id == 0x0020
    assert mock_send.await_count == 2
    mock_logger.info.assert_called_once_with(
        "KirbyAM: entered room %s (native=0x%04x, doorsIdx=%d)",
        "REGION_SEND_RETRY_ROOM",
        0x0020,
        12,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_room_entry_logging_is_always_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {9: "REGION_NOSTREAM_ROOM"}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(0x0012).to_bytes(2, 'little')],
            [(9).to_bytes(2, 'little')],
        ]
        await client._poll_room_entry_logging(mock_bizhawk_context)

    mock_logger.info.assert_called_once()
    assert mock_logger.info.call_args.kwargs.get("extra", {}).get("NoStream") is True


@pytest.mark.asyncio
async def test_poll_room_entry_logging_sends_tracker_room_storage_update(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {14: "REGION_TRACKER_ROOM"}
    client._room_region_key_by_doors_idx = {14: "ROOM_SANITY_6_01"}
    mock_bizhawk_context.stored_data = {}
    mock_bizhawk_context.set_notify = Mock()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(0x0017).to_bytes(2, 'little')],
            [(14).to_bytes(2, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)

    room_key = f"KirbyAM{mock_bizhawk_context.team}_{mock_bizhawk_context.slot}"
    assert client._current_room_key == room_key
    mock_bizhawk_context.set_notify.assert_called_once_with(room_key)
    assert mock_bizhawk_context.send_msgs.await_count == 2

    first_payload = mock_bizhawk_context.send_msgs.await_args_list[0].args[0][0]
    second_payload = mock_bizhawk_context.send_msgs.await_args_list[1].args[0][0]
    assert first_payload["cmd"] == "Bounce"
    assert first_payload["data"]["nativeRoomId"] == 0x0017
    assert second_payload == {
        "cmd": "Set",
        "key": room_key,
        "default": "0_S",
        "want_reply": False,
        "operations": [{"operation": "replace", "value": 0x0017}],
    }


@pytest.mark.asyncio
async def test_poll_room_entry_logging_retries_tracker_storage_until_stored_data_matches(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._room_label_by_doors_idx = {15: "REGION_TRACKER_RETRY_ROOM"}
    client._room_region_key_by_doors_idx = {15: "ROOM_SANITY_6_02"}
    room_key = f"KirbyAM{mock_bizhawk_context.team}_{mock_bizhawk_context.slot}"
    mock_bizhawk_context.stored_data = {}
    mock_bizhawk_context.set_notify = Mock()

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [(0x0018).to_bytes(2, 'little')],
            [(15).to_bytes(2, 'little')],
            [(0x0018).to_bytes(2, 'little')],
            [(15).to_bytes(2, 'little')],
            [(0x0018).to_bytes(2, 'little')],
            [(15).to_bytes(2, 'little')],
        ]

        await client._poll_room_entry_logging(mock_bizhawk_context)
        await client._poll_room_entry_logging(mock_bizhawk_context)
        mock_bizhawk_context.stored_data[room_key] = 0x0018
        await client._poll_room_entry_logging(mock_bizhawk_context)

    assert mock_bizhawk_context.send_msgs.await_count == 3
    first_payload = mock_bizhawk_context.send_msgs.await_args_list[0].args[0][0]
    second_payload = mock_bizhawk_context.send_msgs.await_args_list[1].args[0][0]
    third_payload = mock_bizhawk_context.send_msgs.await_args_list[2].args[0][0]

    assert first_payload["cmd"] == "Bounce"
    assert second_payload["cmd"] == "Set"
    assert second_payload["key"] == room_key
    assert third_payload["cmd"] == "Set"
    assert third_payload["key"] == room_key


def test_major_chest_data_sanity():
    """Major-chest entries should have explicit unique IDs and unique mapped bits."""
    major_chests = [
        loc for loc in data.locations.values()
        if loc.category.name == "MAP_CHEST"
    ]

    assert major_chests

    ids = [loc.location_id for loc in major_chests]
    assert all(loc_id is not None for loc_id in ids)
    assert len(ids) == len(set(ids))

    bits = [loc.bit_index for loc in major_chests]
    assert all(bit is not None for bit in bits)
    assert len(bits) == len(set(bits))


def test_vitality_chest_data_sanity():
    """Vitality-chest entries should have explicit unique IDs and unique mapped bits."""
    vitality_chests = [
        loc for loc in data.locations.values()
        if loc.category.name == "VITALITY_CHEST"
    ]

    assert len(vitality_chests) == 4

    ids = [loc.location_id for loc in vitality_chests]
    assert all(loc_id is not None for loc_id in ids)
    assert len(ids) == len(set(ids))

    bits = [loc.bit_index for loc in vitality_chests]
    assert all(bit is not None for bit in bits)
    assert len(bits) == len(set(bits))


def test_sound_player_chest_data_sanity():
    """Sound Player chest entry should have explicit unique ID and mapped transport bit."""
    sound_player_chests = [
        loc for loc in data.locations.values()
        if loc.category.name == "SOUND_PLAYER_CHEST"
    ]

    assert len(sound_player_chests) == 1

    sound_player = sound_player_chests[0]
    assert sound_player.location_id is not None
    assert sound_player.bit_index == 0


def test_hub_switch_data_sanity():
    """Hub-switch entries should have explicit unique IDs and unique mapped bits."""
    hub_switches = [
        loc for loc in data.locations.values()
        if loc.category.name == "HUB_SWITCH"
    ]

    assert len(hub_switches) == 15

    ids = [loc.location_id for loc in hub_switches]
    assert all(loc_id is not None for loc_id in ids)
    assert len(ids) == len(set(ids))

    bits = [loc.bit_index for loc in hub_switches]
    assert all(bit is not None for bit in bits)
    assert len(bits) == len(set(bits))


def test_area_visit_data_sanity():
    """Area-first-visit entries should have explicit unique IDs and area IDs 1..9."""
    area_visits = [
        loc for loc in data.locations.values()
        if loc.category.name == "AREA_VISIT"
    ]

    assert len(area_visits) == 9

    ids = [loc.location_id for loc in area_visits]
    assert all(loc_id is not None for loc_id in ids)
    assert len(ids) == len(set(ids))

    bits = sorted(loc.bit_index for loc in area_visits if loc.bit_index is not None)
    assert bits == [1, 2, 3, 4, 5, 6, 7, 8, 9]


def test_client_initialization():
    """Test client state is properly initialized."""
    client = KirbyAmClient()
    client.initialize_client()

    assert client._checked_location_bits == set()
    assert client._delivered_item_index == 0
    assert client._delivery_pending is False
    assert client._delivery_pending_frame is None
    assert client._goal_reported is False


@pytest.mark.asyncio
async def test_deliver_items_resyncs_after_save_loss(mock_bizhawk_context):
    """If ROM counter regresses, client should rewind delivery cursor and resend."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 3
    client._delivery_pending = False

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
        Mock(item=3860002, player=1),
        Mock(item=3860003, player=1),
        Mock(item=3860004, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        # mailbox empty, ROM says only one item was actually applied
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (1).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        assert client._delivered_item_index == 1
        assert client._delivery_pending is True
        written = mock_write.await_args.args[1]
        assert written[0][1] == int(3860002).to_bytes(4, 'little')


@pytest.mark.asyncio
async def test_hub_connection_ownership_sync_uses_complete_received_item_history(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.items_received = [
        Mock(item=3860401, player=1),  # Native door index 1 -> mask bit 1.
        Mock(item=3860402, player=2),  # Remote items still belong to this recipient.
        Mock(item=3860415, player=1),  # Native door index 15 -> mask bit 15.
        Mock(item=3860001, player=1),  # Non-connection item is ignored.
    ]
    client._notification_settings_loaded = True
    client.on_package(mock_bizhawk_context, "ReceivedItems", {"index": 0})

    with patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)

    mask = (1 << 1) | (1 << 2) | (1 << 15)
    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(data.transport_ram_addresses["hub_connection_item_mask"], mask.to_bytes(4, "little"), "System Bus")],
    )


@pytest.mark.asyncio
async def test_hub_connection_ownership_waits_for_current_connection_item_history(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._notification_settings_loaded = True
    mask_addr = data.transport_ram_addresses["hub_connection_item_mask"]

    with patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        # slot_data and an empty item list are not enough to establish that
        # this socket's server history is empty; Connected/index zero is still pending.
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)
        mock_write.assert_awaited_once_with(
            mock_bizhawk_context.bizhawk_ctx,
            [(mask_addr, (0xFFFFFFFF).to_bytes(4, "little"), "System Bus")],
        )

        mock_bizhawk_context.items_received = [Mock(item=3860401, player=1)]
        client.on_package(mock_bizhawk_context, "ReceivedItems", {"index": 0})
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)
        assert mock_write.await_args.args[1] == [(mask_addr, (1 << 1).to_bytes(4, "little"), "System Bus")]


@pytest.mark.asyncio
async def test_empty_index_zero_snapshot_marks_known_empty_inventory_ready(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._notification_settings_loaded = True
    mock_bizhawk_context.items_received = []

    # Keep accepting an explicit empty index-zero snapshot from compatible
    # servers; the standard host instead omits ReceivedItems for this case.
    client.on_package(mock_bizhawk_context, "ReceivedItems", {"index": 0, "items": []})

    assert client._received_item_history_ready(mock_bizhawk_context) is True
    with patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)

    assert mock_write.await_args.args[1] == [
        (data.transport_ram_addresses["hub_connection_item_mask"], (0).to_bytes(4, "little"), "System Bus")
    ]


@pytest.mark.asyncio
async def test_hub_connection_reconnect_clears_mask_until_index_zero_replay(mock_bizhawk_context, synthetic_slot_admission):
    client = KirbyAmClient()
    client.initialize_client()
    client._notification_settings_loaded = True
    mask_addr = data.transport_ram_addresses["hub_connection_item_mask"]
    mock_bizhawk_context.items_received = [Mock(item=3860401, player=1)]
    client.on_package(mock_bizhawk_context, "ReceivedItems", {"index": 0})

    with patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)
        old_socket = mock_bizhawk_context.server.socket
        mock_bizhawk_context.server.socket = Mock(closed=False)
        mock_bizhawk_context.items_received = []

        # The new socket must not inherit the old connection's complete mask.
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)
        assert mock_write.await_args.args[1] == [(mask_addr, (0xFFFFFFFF).to_bytes(4, "little"), "System Bus")]
        assert client._received_item_history_ready(mock_bizhawk_context) is False

        client.on_package(mock_bizhawk_context, "Connected", {})
        mock_bizhawk_context.items_received = [Mock(item=3860415, player=1)]
        client.on_package(mock_bizhawk_context, "ReceivedItems", {"index": 0})
        await client._sync_hub_connection_item_ownership(mock_bizhawk_context)
        assert mock_write.await_args.args[1] == [(mask_addr, (1 << 15).to_bytes(4, "little"), "System Bus")]
        assert client._received_item_history_ready(mock_bizhawk_context) is True
        assert old_socket is not mock_bizhawk_context.server.socket


def test_received_item_history_requires_the_same_authenticated_slot(mock_bizhawk_context, synthetic_slot_admission):
    client = KirbyAmClient()
    client.initialize_client()
    client._notification_settings_loaded = True
    ctx = mock_bizhawk_context
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": []})
    assert client._received_item_history_ready(ctx)

    # Matching the socket alone does not establish the new slot's history.
    ctx.slot += 1
    assert not client._received_item_history_ready(ctx)
    client.on_package(ctx, "ReceivedItems", {"index": 1, "items": []})
    assert not client._received_item_history_ready(ctx)
    assert not client._server_session_ready(ctx)
    ctx.connected_identity = (ctx.server_seed_name, ctx.team, ctx.slot)
    client.on_package(ctx, "Connected", {})
    client.on_package(ctx, "ReceivedItems", {"index": 0, "items": []})
    assert client._received_item_history_ready(ctx)


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_waits_for_received_item_history_before_polling(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._notification_settings_loaded = True

    with patch.object(client, "_load_debug_settings"), \
         patch.object(client, "_log_slot_metadata_once"), \
         patch.object(client, "_sync_death_link_setting", new_callable=AsyncMock), \
         patch.object(client, "_sync_enemy_copy_ability_runtime_config", new_callable=AsyncMock), \
         patch.object(client, "_sync_challenge_runtime_config", new_callable=AsyncMock), \
         patch.object(client, "_runtime_gameplay_state", new_callable=AsyncMock) as mock_runtime_state, \
         patch.object(client, "_deliver_items", new_callable=AsyncMock) as mock_deliver_items, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        await client.game_watcher(mock_bizhawk_context)

    assert mock_write.await_args.args[1] == [
        (
            data.transport_ram_addresses["hub_connection_item_mask"],
            (0xFFFFFFFF).to_bytes(4, "little"),
            "System Bus",
        )
    ]
    mock_runtime_state.assert_not_awaited()
    mock_deliver_items.assert_not_awaited()


@pytest.mark.asyncio
async def test_deliver_items_does_not_fast_forward_when_not_pending(mock_bizhawk_context):
    """In-range forward ROM counters are advisory unless a pending mailbox ACK is in flight."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 0
    client._delivery_pending = False

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
        Mock(item=3860002, player=1),
        Mock(item=3860003, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        # mailbox empty, ROM counter is ahead but no pending ACK exists
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        assert client._delivered_item_index == 0
        assert client._delivery_pending is True
        written = mock_write.await_args.args[1]
        assert written[0][1] == int(3860001).to_bytes(4, 'little')


@pytest.mark.asyncio
async def test_deliver_items_continues_when_rom_counter_ahead_of_received_items(mock_bizhawk_context, caplog):
    """A stale/high ROM counter should not permanently suppress mailbox writes."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    client._delivered_item_index = 0
    client._delivery_pending = False

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    caplog.set_level(logging.INFO, logger="Client")

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
            (333).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        assert client._delivered_item_index == 0
        assert client._delivery_pending is True
        assert client._delivery_pending_frame == 333
        mock_write.assert_awaited_once()
        written = mock_write.await_args.args[1]
        assert written == [
            (data.transport_ram_addresses["incoming_item_id"], int(3860001).to_bytes(4, 'little'), "System Bus"),
            (data.transport_ram_addresses["incoming_item_player"], (1).to_bytes(4, 'little'), "System Bus"),
            (data.transport_ram_addresses["incoming_item_flag"], (1).to_bytes(4, 'little'), "System Bus"),
        ]

    assert "ROM delivery counter is ahead of received items" in caplog.text
    assert "ROM counter fallback active; continuing mailbox delivery" in caplog.text


@pytest.mark.asyncio
async def test_deliver_items_logs_when_rom_counter_returns_in_range(mock_bizhawk_context, caplog):
    """Ahead-counter fallback should clear once ROM and server state are plausibly aligned again."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    client._delivered_item_index = 0
    client._delivery_counter_ahead_fallback_active = True
    client._delivery_counter_ahead_resume_logged = True

    caplog.set_level(logging.INFO, logger="Client")

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (500).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context, allow_new_writes=False)

    assert client._delivery_counter_ahead_fallback_active is False
    assert client._delivery_counter_ahead_resume_logged is False
    assert "ROM delivery counter is back in range" in caplog.text


@pytest.mark.asyncio
async def test_deliver_items_rom_counter_logs_hidden_from_stream_when_debug_disabled(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 0
    client._delivery_pending = False

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
            (333).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert any(
        call.args and isinstance(call.args[0], str) and "ROM delivery counter" in call.args[0]
        for call in mock_logger.info.call_args_list
    )
    assert any(
        call.args and isinstance(call.args[0], str) and "ROM counter fallback active" in call.args[0]
        for call in mock_logger.info.call_args_list
    )
    assert all(
        call.kwargs.get("extra", {}).get("NoStream") is True
        for call in mock_logger.info.call_args_list
        if call.args and isinstance(call.args[0], str) and (
            "ROM delivery counter" in call.args[0] or "ROM counter fallback active" in call.args[0]
        )
    )


@pytest.mark.asyncio
async def test_deliver_items_skips_malformed_entries_and_logs_warning(mock_bizhawk_context, caplog):
    """Malformed ReceivedItems entries should be skipped, logged, and not crash delivery."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item="bad", player=1),
        Mock(item=3860001, player=1),
    ]

    caplog.set_level(logging.WARNING, logger="Client")

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        assert client._delivery_pending is True
        assert client._delivered_item_index == 1
        written = mock_write.await_args.args[1]
        assert written[0][1] == int(3860001).to_bytes(4, 'little')

    assert "Skipping malformed ReceivedItems entry" in caplog.text


@pytest.mark.asyncio
async def test_deliver_items_clears_stuck_mailbox_after_timeout(mock_bizhawk_context, caplog):
    """A stuck mailbox flag should time out, clear, and keep the same item index for retry."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivery_pending = True
    client._delivery_pending_frame = 100
    client._delivered_item_index = 0

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    caplog.set_level(logging.WARNING, logger="Client")

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (1).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (131).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        mock_write.assert_awaited_once_with(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["incoming_item_flag"], (0).to_bytes(4, 'little'), 'System Bus')]
        )
        assert client._delivery_pending is False
        assert client._delivery_pending_frame is None
        assert client._delivered_item_index == 0

    assert "Mailbox ACK timeout" in caplog.text


@pytest.mark.asyncio
async def test_deliver_items_clears_stuck_mailbox_after_wall_clock_timeout(mock_bizhawk_context, caplog):
    """A stuck mailbox flag should time out via wall-clock fallback when frame_counter is stuck."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivery_pending = True
    client._delivery_pending_frame = 0
    client._delivery_pending_time = 100.0
    client._delivered_item_index = 0

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    caplog.set_level(logging.WARNING, logger="Client")

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch('worlds.kirbyam.client.time.monotonic', return_value=101.1):
        mock_read.return_value = [
            (1).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (1).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        mock_write.assert_awaited_once_with(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["incoming_item_flag"], (0).to_bytes(4, 'little'), 'System Bus')]
        )
        assert client._delivery_pending is False
        assert client._delivery_pending_frame is None
        assert client._delivery_pending_time is None
        assert client._delivery_pending_item_index is None
        assert client._delivered_item_index == 0
        assert client._delivery_retry_not_before == pytest.approx(101.6)

    assert "Mailbox ACK timeout" in caplog.text
    assert "time timeout (1.1s >= 1.0s)" in caplog.text


@pytest.mark.asyncio
async def test_deliver_items_does_not_use_time_fallback_when_frame_advances(mock_bizhawk_context):
    """Monotonic timeout fallback should not trigger while frame_counter advances."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivery_pending = True
    client._delivery_pending_frame = 100
    client._delivery_pending_time = 100.0
    client._delivered_item_index = 0

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch('worlds.kirbyam.client.time.monotonic', return_value=101.5):
        mock_read.return_value = [
            (1).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (101).to_bytes(4, 'little'),
            (1).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        mock_write.assert_not_awaited()
        assert client._delivery_pending is True
        assert client._delivery_pending_frame == 100
        assert client._delivery_pending_time == 100.0


@pytest.mark.asyncio
async def test_deliver_items_records_pending_frame_when_writing(mock_bizhawk_context):
    """Writing a mailbox item should capture the current frame for timeout tracking."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (1234).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        mock_write.assert_awaited_once()
        assert client._delivery_pending is True
        assert client._delivery_pending_frame == 1234


@pytest.mark.asyncio
async def test_deliver_items_ack_clears_pending_and_advances_cursor(mock_bizhawk_context):
    """ROM ACK should clear pending state, persist cursor, and emit receive notification once."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivery_pending = True
    client._delivery_pending_item_index = 0
    client._delivered_item_index = 0

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    with patch.dict(data.transport_ram_addresses, {"debug_item_counter": None}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch.object(client, '_emit_receive_notification', new_callable=AsyncMock) as mock_emit:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (250).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivery_pending is False
    assert client._delivery_pending_frame is None
    assert client._delivery_pending_item_index is None
    assert client._delivered_item_index == 1
    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(data.transport_ram_addresses["delivered_item_index"], (1).to_bytes(4, 'little'), 'System Bus')]
    )
    mock_emit.assert_awaited_once_with(mock_bizhawk_context, 0)


@pytest.mark.asyncio
async def test_deliver_items_pending_ack_credits_only_its_history_entry(mock_bizhawk_context):
    """A physical counter cannot acknowledge an unrelated history entry."""
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 0
    client._delivery_pending = True
    client._delivery_pending_item_index = 0

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
        Mock(item=3860002, player=1),
        Mock(item=3860003, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
            (900).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivered_item_index == 1
    assert client._delivery_pending is True
    assert client._delivery_pending_item_index == 1
    assert client._delivery_pending_frame == 900

    written_batches = [call.args[1] for call in mock_write.await_args_list]
    assert [
        (data.transport_ram_addresses["delivered_item_index"], (1).to_bytes(4, 'little'), 'System Bus')
    ] in written_batches
    assert [
        (data.transport_ram_addresses["incoming_item_id"], int(3860002).to_bytes(4, 'little'), 'System Bus'),
        (data.transport_ram_addresses["incoming_item_player"], (1).to_bytes(4, 'little'), 'System Bus'),
        (data.transport_ram_addresses["incoming_item_flag"], (1).to_bytes(4, 'little'), 'System Bus'),
    ] in written_batches
    assert [
        (data.transport_ram_addresses["incoming_item_flag"], (0).to_bytes(4, 'little'), 'System Bus')
    ] not in written_batches


@pytest.mark.asyncio
async def test_deliver_items_pending_ack_log_is_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._delivered_item_index = 0
    client._delivery_pending = True
    client._delivery_pending_item_index = 0

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
        Mock(item=3860002, player=1),
        Mock(item=3860003, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    matching_disabled = [
        call
        for call in mock_logger.info.call_args_list
        if call.args and isinstance(call.args[0], str) and "Mailbox delivery confirmed" in call.args[0]
    ]
    assert matching_disabled
    assert all(call.kwargs.get("extra", {}).get("NoStream") is True for call in matching_disabled)
    assert all(call.kwargs.get("extra", {}).get("skip_gui") is True for call in matching_disabled)
    mock_logger.info.assert_any_call(
        "KirbyAM: Mailbox delivery confirmed at history index %s (ROM count=%s)",
        0,
        2,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_deliver_items_mailbox_write_log_is_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (1234).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    matching_disabled = [
        call
        for call in mock_logger.info.call_args_list
        if call.args and isinstance(call.args[0], str) and "Delivering mailbox item index" in call.args[0]
    ]
    assert matching_disabled
    assert all(call.kwargs.get("extra", {}).get("NoStream") is True for call in matching_disabled)
    mock_logger.info.assert_any_call(
        "KirbyAM: Delivering mailbox item index %s (%s from %s)",
        0,
        "1 Up",
        "Player 1",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_deliver_items_skips_entry_missing_player_and_continues(mock_bizhawk_context, caplog):
    """Entries missing required fields should be skipped and delivery should continue."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860001),
        Mock(item=3860002, player=1),
    ]

    caplog.set_level(logging.WARNING, logger="Client")

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (777).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivered_item_index == 1
    assert client._delivery_pending is True
    written = mock_write.await_args.args[1]
    assert written[0][1] == int(3860002).to_bytes(4, 'little')
    assert "Skipping malformed ReceivedItems entry" in caplog.text


@pytest.mark.asyncio
async def test_goal_dark_mind_native_signal_reports_client_goal_for_addressless_event(mock_bizhawk_context):
    """Dark Mind goal should send CLIENT_GOAL directly when the goal is an addressless runtime event."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = set()
    mock_bizhawk_context.finished_game = False

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert mock_bizhawk_context.finished_game is True
    assert client._goal_reported is True


@pytest.mark.asyncio
async def test_goal_dark_mind_server_exposed_goal_reports_location_then_goal_status(mock_bizhawk_context):
    """Dark Mind goal should preserve legacy location-check flow when the server exposes a numeric goal location."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    dark_mind_goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = {dark_mind_goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)

        mock_bizhawk_context.send_msgs.assert_awaited_once_with([
            {"cmd": "LocationChecks", "locations": [dark_mind_goal_id]}
        ])

    mock_bizhawk_context.send_msgs.reset_mock()
    mock_bizhawk_context.checked_locations.add(dark_mind_goal_id)

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert mock_bizhawk_context.finished_game is True
    assert client._goal_reported is True


@pytest.mark.asyncio
async def test_goal_dark_mind_falls_back_to_10000_when_9999_was_missed(mock_bizhawk_context):
    """Dark Mind goal mode should accept 10000 as a fallback post-clear goal signal."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = set()
    mock_bizhawk_context.finished_game = False

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(10000).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert mock_bizhawk_context.finished_game is True


@pytest.mark.asyncio
async def test_goal_dark_mind_reports_client_goal_after_10000_fallback_ack(mock_bizhawk_context):
    """Dark Mind goal mode should still send CLIENT_GOAL after a 10000 fallback goal check is acknowledged."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = {goal_id}
    mock_bizhawk_context.server_locations = {goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(10000).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert mock_bizhawk_context.finished_game is True
    assert client._goal_reported is True


@pytest.mark.asyncio
async def test_goal_any_area_boss_server_exposed_goal_reports_location_then_goal_status(mock_bizhawk_context):
    """Any-area-boss goal should wait for goal-location acknowledgement before sending CLIENT_GOAL."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    any_boss_goal_id = data.locations["GOAL_ANY_AREA_BOSS"].location_id
    first_boss_id = data.locations["BOSS_DEFEAT_1"].location_id

    mock_bizhawk_context.slot_data["goal"] = 1
    mock_bizhawk_context.checked_locations = {first_boss_id}
    mock_bizhawk_context.server_locations = {any_boss_goal_id}
    mock_bizhawk_context.finished_game = False

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [any_boss_goal_id]}
    ])

    mock_bizhawk_context.send_msgs.reset_mock()
    mock_bizhawk_context.checked_locations.add(any_boss_goal_id)

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert mock_bizhawk_context.finished_game is True
    assert client._goal_reported is True


@pytest.mark.asyncio
async def test_goal_any_area_boss_does_not_trigger_without_acknowledged_boss_check(mock_bizhawk_context):
    """Any-area-boss goal should not report until at least one boss-defeat check is acknowledged."""
    client = KirbyAmClient()
    client.initialize_client()

    any_boss_goal_id = data.locations["GOAL_ANY_AREA_BOSS"].location_id
    mock_bizhawk_context.slot_data["goal"] = 1
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = {any_boss_goal_id}
    mock_bizhawk_context.finished_game = False

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_not_awaited()
    assert mock_bizhawk_context.finished_game is False
    assert client._goal_reported is False


@pytest.mark.asyncio
async def test_goal_area_boss_server_exposed_goal_reports_location_then_goal_status(mock_bizhawk_context):
    """Configured area-boss goal should wait for goal-location acknowledgement before sending CLIENT_GOAL."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    configured_goal_key = "BOSS_DEFEAT_3"
    configured_goal_id = data.locations["GOAL_CONFIGURED_AREA_BOSS"].location_id

    mock_bizhawk_context.slot_data["goal"] = 2
    mock_bizhawk_context.slot_data["goal_configured_area_boss_key"] = configured_goal_key
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = {configured_goal_id}
    mock_bizhawk_context.finished_game = False

    client._native_goal_signal_seen = True

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [configured_goal_id]}
    ])

    mock_bizhawk_context.send_msgs.reset_mock()
    mock_bizhawk_context.checked_locations.add(configured_goal_id)

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert mock_bizhawk_context.finished_game is True
    assert client._goal_reported is True


@pytest.mark.asyncio
async def test_goal_area_boss_does_not_trigger_for_non_target_boss(mock_bizhawk_context):
    """Configured area-boss goal should ignore non-target boss defeats."""
    client = KirbyAmClient()
    client.initialize_client()

    configured_goal_key = "BOSS_DEFEAT_3"
    non_target_key = "BOSS_DEFEAT_1"
    configured_goal_id = data.locations["GOAL_CONFIGURED_AREA_BOSS"].location_id

    mock_bizhawk_context.slot_data["goal"] = 2
    mock_bizhawk_context.slot_data["goal_configured_area_boss_key"] = configured_goal_key
    mock_bizhawk_context.checked_locations = {data.locations[non_target_key].location_id}
    mock_bizhawk_context.server_locations = {configured_goal_id}
    mock_bizhawk_context.finished_game = False

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_not_awaited()
    assert mock_bizhawk_context.finished_game is False
    assert client._goal_reported is False


@pytest.mark.asyncio
async def test_goal_area_boss_rejects_an_acknowledged_non_boss_target(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    chest_key = "MAJOR_CHEST_CABBAGE_CAVERN"
    chest_id = data.locations[chest_key].location_id
    mock_bizhawk_context.slot_data.update(goal=2, goal_configured_area_boss_key=chest_key)
    mock_bizhawk_context.checked_locations = {chest_id}
    mock_bizhawk_context.server_locations = {chest_id}
    mock_bizhawk_context.finished_game = False

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_not_awaited()
    assert not mock_bizhawk_context.finished_game
    assert not client._native_goal_signal_seen


@pytest.mark.asyncio
async def test_goal_area_boss_target_acknowledgement_activates_goal_signal(mock_bizhawk_context):
    """The selected boss check itself must activate the consolidated area-boss goal."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    configured_goal_key = "BOSS_DEFEAT_5"
    target_boss_id = data.locations[configured_goal_key].location_id

    mock_bizhawk_context.slot_data["goal"] = 2
    mock_bizhawk_context.slot_data["goal_configured_area_boss_key"] = configured_goal_key
    mock_bizhawk_context.checked_locations = {target_boss_id}
    # Exercise the direct CLIENT_GOAL fallback too; older generated worlds may
    # not expose the addressless goal event in server_locations.
    mock_bizhawk_context.server_locations = set()
    mock_bizhawk_context.finished_game = False

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    assert client._native_goal_signal_seen is True
    assert mock_bizhawk_context.finished_game is True


@pytest.mark.asyncio
async def test_retired_hidden_area_boss_never_reports_goal(mock_bizhawk_context):
    """Retired random boss goal no longer sends an AP completion."""
    client = KirbyAmClient()
    client.initialize_client()

    hidden_goal_key = "BOSS_DEFEAT_3"
    hidden_goal_id = data.locations["GOAL_HIDDEN_AREA_BOSS"].location_id

    mock_bizhawk_context.slot_data["goal"] = 3
    mock_bizhawk_context.slot_data["goal_hidden_area_boss_key"] = hidden_goal_key
    mock_bizhawk_context.checked_locations = {data.locations[hidden_goal_key].location_id}
    mock_bizhawk_context.server_locations = {hidden_goal_id}
    mock_bizhawk_context.finished_game = False

    await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_not_awaited()
    assert mock_bizhawk_context.finished_game is False
    assert client._goal_reported is False


@pytest.mark.asyncio
async def test_goal_native_signal_missing_falls_back_to_noop(mock_bizhawk_context):
    """If native goal signal address is unavailable, goal reporting should no-op safely."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {}, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client._maybe_report_goal(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_bizhawk_context.send_msgs.assert_not_awaited()


@pytest.mark.asyncio
async def test_goal_location_check_sent_once_before_ack(mock_bizhawk_context):
    """Native signal should not spam duplicate goal location checks before server acknowledgement."""
    client = KirbyAmClient()
    client.initialize_client()

    goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.server_locations = {goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]
        await client._maybe_report_goal(mock_bizhawk_context)
        await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [goal_id]}
    ])


@pytest.mark.asyncio
async def test_goal_location_uses_locations_checked_for_reconnect_safe_dedup(mock_bizhawk_context):
    """Goal location checks should dedupe via ctx.locations_checked when available."""
    client = KirbyAmClient()
    client.initialize_client()

    goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.locations_checked = set()
    mock_bizhawk_context.server_locations = {goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)
        await client._maybe_report_goal(mock_bizhawk_context)

    assert goal_id in mock_bizhawk_context.locations_checked
    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "LocationChecks", "locations": [goal_id]}
    ])


@pytest.mark.asyncio
async def test_probe_boss_candidates_no_address_no_read(mock_bizhawk_context):
    """Boss probe should no-op when native candidate address is not configured."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {}, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)

        mock_read.assert_not_awaited()


@pytest.mark.asyncio
async def test_goal_reporting_logs_native_signal_seen(mock_bizhawk_context):
    """Info log should fire exactly once when native goal signal is first observed."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = set()
    mock_bizhawk_context.finished_game = False

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]
        await client._maybe_report_goal(mock_bizhawk_context)

    signal_calls = [
        c for c in mock_logger.info.call_args_list
        if "native goal signal seen" in c.args[0]
    ]
    assert len(signal_calls) == 1
    assert signal_calls[0].args[1:] == (0,)  # goal_option=0
    assert signal_calls[0].kwargs.get("extra", {}).get("NoStream") is True


@pytest.mark.asyncio
async def test_goal_reporting_logs_target_trace_once(mock_bizhawk_context):
    """Goal target trace should log once per session to aid option/key diagnostics."""
    client = KirbyAmClient()
    client.initialize_client()

    goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = {goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(9999).to_bytes(4, 'little')],
            [(9999).to_bytes(4, 'little')],
        ]
        await client._maybe_report_goal(mock_bizhawk_context)
        await client._maybe_report_goal(mock_bizhawk_context)

    trace_calls = [
        c for c in mock_logger.info.call_args_list
        if c.args and isinstance(c.args[0], str) and "goal target trace" in c.args[0]
    ]
    assert len(trace_calls) == 1


@pytest.mark.asyncio
async def test_goal_reporting_logs_location_check_sent(mock_bizhawk_context):
    """Info log should fire when goal location check is sent to server."""
    client = KirbyAmClient()
    client.initialize_client()

    goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = {goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]
        await client._maybe_report_goal(mock_bizhawk_context)

    check_calls = [
        c for c in mock_logger.info.call_args_list
        if "sending goal location check" in c.args[0]
    ]
    assert len(check_calls) == 1
    assert check_calls[0].args[1:] == (goal_id,)
    assert check_calls[0].kwargs.get("extra", {}).get("NoStream") is True


@pytest.mark.asyncio
async def test_goal_reporting_logs_client_goal_status(mock_bizhawk_context):
    """Info log should fire when CLIENT_GOAL status is sent."""
    client = KirbyAmClient()
    client.initialize_client()

    goal_id = data.locations["GOAL_DARK_MIND"].location_id
    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = {goal_id}
    mock_bizhawk_context.server_locations = {goal_id}

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]
        # Prime the native signal so it was "seen" before this call.
        client._native_goal_signal_seen = True
        await client._maybe_report_goal(mock_bizhawk_context)

    complete_calls = [
        c for c in mock_logger.info.call_args_list
        if "goal complete" in c.args[0]
    ]
    assert len(complete_calls) == 1
    assert complete_calls[0].args[1:] == (0,)  # goal_option=0


@pytest.mark.asyncio
async def test_goal_reporting_logs_direct_client_goal_for_addressless_event(mock_bizhawk_context):
    """Info log should explain direct CLIENT_GOAL reporting when the goal is addressless."""
    from NetUtils import ClientStatus

    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()
    mock_bizhawk_context.server_locations = set()
    mock_bizhawk_context.finished_game = False

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]
        await client._maybe_report_goal(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once_with([
        {"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}
    ])
    direct_calls = [
        c for c in mock_logger.info.call_args_list
        if "goal location is addressless in this world" in c.args[0]
    ]
    assert len(direct_calls) == 1
    assert direct_calls[0].args[1:] == (0,)
    assert direct_calls[0].kwargs.get("extra", {}).get("NoStream") is True


@pytest.mark.asyncio
async def test_goal_reporting_emits_goal_complete_popup(mock_bizhawk_context):
    """CLIENT_GOAL status send should also emit a concise player popup."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["goal"] = 0
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [(9999).to_bytes(4, 'little')]

        await client._maybe_report_goal(mock_bizhawk_context)

    mock_display.assert_awaited_once_with(mock_bizhawk_context.bizhawk_ctx, "Goal complete")


@pytest.mark.asyncio
async def test_receive_notification_emits_once_per_delivery_index(mock_bizhawk_context):
    """Receive notification should fire on ACK once per delivered item index."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [Mock(item=3860001, player=2)]
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    client._delivery_pending = True
    client._delivery_pending_item_index = 0
    client._delivered_item_index = 0

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

        # Simulate an ACK replay for the same pending index; should dedupe.
        client._delivery_pending = True
        client._delivery_pending_item_index = 0
        client._delivered_item_index = 0
        await client._deliver_items(mock_bizhawk_context)

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Received Mirror Shard from PlayerTwo",
    )


@pytest.mark.asyncio
async def test_receive_notification_honors_slot_data_toggle(mock_bizhawk_context):
    """Receive notifications should be suppressible by slot-data toggle."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot_data["enable_receive_notifications"] = False
    mock_bizhawk_context.items_received = [Mock(item=3860001, player=2)]
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    client._load_notification_settings(mock_bizhawk_context)

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        await client._emit_receive_notification(mock_bizhawk_context, 0)

    mock_display.assert_not_awaited()


@pytest.mark.asyncio
async def test_receive_notification_uses_local_slot_for_item_name_lookup(mock_bizhawk_context):
    """Receive item-name lookup should use the local slot context, not sender slot."""
    client = KirbyAmClient()
    client.initialize_client()

    if not data.items:
        pytest.skip("KirbyAM dataset has no items; skipping receive-notification item-name lookup test.")

    first_item_id = next(iter(data.items.keys()))
    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.items_received = [Mock(item=first_item_id, player=2)]
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        await client._emit_receive_notification(mock_bizhawk_context, 0)

    mock_bizhawk_context.item_names.lookup_in_slot.assert_called_once_with(first_item_id, 1)
    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "Received Mirror Shard from PlayerTwo",
    )


@pytest.mark.asyncio
async def test_receive_notification_uses_single_line_wording_for_self_send(mock_bizhawk_context):
    """Self-send receives should emit a single local wording line."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.items_received = [Mock(item=3860001, player=1)]
    mock_bizhawk_context.player_names = {1: "LocalPlayer"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        await client._emit_receive_notification(mock_bizhawk_context, 0)

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        "You found your Mirror Shard.",
    )


@pytest.mark.asyncio
async def test_receive_notification_queue_log_emitted_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.items_received = [Mock(item=3860001, player=2)]
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock), \
         patch_client_loggers() as mock_logger:
        await client._emit_receive_notification(mock_bizhawk_context, 0)

    mock_logger.info.assert_any_call(
        "KirbyAM: receive notification queued (index=%s, item=%s, sender=%s, lookup_slot=%s)",
        0,
        "Mirror Shard",
        "PlayerTwo",
        1,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_receive_notification_not_emitted_for_malformed_skipped_item(mock_bizhawk_context):
    """Malformed ReceivedItems entries should be skipped without receive notification output."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [Mock(item="bad", player=2)]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    mock_display.assert_not_awaited()


@pytest.mark.asyncio
async def test_receive_notification_reconnect_replay_dedupes_on_rewind(mock_bizhawk_context):
    """Replayed ACK for an already-notified index should not emit another receive notification."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=2),
        Mock(item=3860002, player=2),
    ]
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    client._notified_receive_indices.add(1)
    client._delivery_pending = True
    client._delivery_pending_item_index = 1
    client._delivered_item_index = 1

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (1).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    mock_display.assert_not_awaited()


@pytest.mark.asyncio
async def test_deliver_items_skips_already_acked_trap_when_rom_counter_not_advanced(mock_bizhawk_context):
    """Regression guard (Issue #753): do not redeliver trap after reload when ROM counter rewinds."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860032, player=2),
    ]

    client._acknowledged_non_redeliverable_indices.add(0)
    client._delivered_item_index = 1

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivered_item_index == 1
    assert client._delivery_pending is False
    mock_display.assert_not_awaited()
    assert mock_write.await_args_list == [
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["delivered_item_index"], (0).to_bytes(4, 'little'), 'System Bus')],
        ),
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["delivered_item_index"], (1).to_bytes(4, 'little'), 'System Bus')],
        ),
    ]


@pytest.mark.asyncio
async def test_deliver_items_skips_already_acked_trap_when_rom_counter_already_applied(mock_bizhawk_context):
    """Still skip trap replay when ROM counter already indicates slot applied."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860032, player=2),
    ]

    client._acknowledged_non_redeliverable_indices.add(0)
    client._delivered_item_index = 0

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (1).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivered_item_index == 1
    assert client._delivery_pending is False
    mock_display.assert_not_awaited()
    assert mock_write.await_args_list == [
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["delivered_item_index"], (1).to_bytes(4, 'little'), 'System Bus')],
        ),
    ]


@pytest.mark.asyncio
async def test_deliver_items_skips_already_acked_filler_when_rom_counter_not_advanced(mock_bizhawk_context):
    """Do not redeliver filler after reload when ROM counter rewinds."""
    client = KirbyAmClient()
    client.initialize_client()

    filler_item_id = next(
        item.item_id
        for item in data.items.values()
        if item.item_id is not None and type(item.classification).filler in item.classification
    )
    mock_bizhawk_context.items_received = [
        Mock(item=filler_item_id, player=2),
    ]

    client._acknowledged_non_redeliverable_indices.add(0)
    client._delivered_item_index = 1

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivered_item_index == 1
    assert client._delivery_pending is False
    mock_display.assert_not_awaited()
    assert mock_write.await_args_list == [
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["delivered_item_index"], (0).to_bytes(4, 'little'), 'System Bus')],
        ),
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["delivered_item_index"], (1).to_bytes(4, 'little'), 'System Bus')],
        ),
    ]


@pytest.mark.asyncio
async def test_deliver_items_replays_progression_when_rom_counter_not_advanced(mock_bizhawk_context):
    """Non-filler/non-trap items remain replayable after rewind."""
    client = KirbyAmClient()
    client.initialize_client()

    replayable_item_id = next(
        item.item_id
        for item in data.items.values()
        if item.item_id is not None and not client._is_non_redeliverable_item(item.item_id)
    )
    mock_bizhawk_context.items_received = [
        Mock(item=replayable_item_id, player=2),
    ]

    client._acknowledged_non_redeliverable_indices.add(0)
    client._delivered_item_index = 1

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    assert client._delivered_item_index == 0
    assert client._delivery_pending is True
    mock_display.assert_not_awaited()
    assert mock_write.await_args_list == [
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [(data.transport_ram_addresses["delivered_item_index"], (0).to_bytes(4, 'little'), 'System Bus')],
        ),
        call(
            mock_bizhawk_context.bizhawk_ctx,
            [
                (data.transport_ram_addresses["incoming_item_id"], int(replayable_item_id).to_bytes(4, 'little'), 'System Bus'),
                (data.transport_ram_addresses["incoming_item_player"], int(2).to_bytes(4, 'little'), 'System Bus'),
                (data.transport_ram_addresses["incoming_item_flag"], (1).to_bytes(4, 'little'), 'System Bus'),
            ],
        ),
    ]


@pytest.mark.asyncio
async def test_receive_notification_not_emitted_on_fast_forward_only(mock_bizhawk_context):
    """Fast-forward cursor reconciliation without ACK should not emit receive notifications."""
    client = KirbyAmClient()
    client.initialize_client()

    client._delivered_item_index = 0
    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=2),
        Mock(item=3860002, player=2),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context)

    mock_display.assert_not_awaited()


@pytest.mark.asyncio
async def test_receive_notification_emits_via_counter_advance_ack(mock_bizhawk_context):
    # Realistic ACK path: ROM clears flag AND advances counter in the same frame.
    # The fast-forward branch runs before the delivery_pending check, so without the
    # fix the notification was silently dropped.  Captures _ff_was_pending before
    # clearing and emits notification when _ff_was_pending and flag == 0.
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [Mock(item=3860001, player=2)]
    mock_bizhawk_context.player_names = {2: 'PlayerTwo'}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = 'Mirror Shard'

    client._delivery_pending = True
    client._delivery_pending_item_index = 0
    client._delivered_item_index = 0

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        # flag == 0 (cleared by ROM), counter == 1 (incremented by ROM - ACK signal)
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),   # incoming_item_flag = 0
            (1).to_bytes(4, 'little'),   # debug_item_counter = 1
        ]
        await client._deliver_items(mock_bizhawk_context)

    mock_display.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        'Received Mirror Shard from PlayerTwo',
    )


@pytest.mark.asyncio
async def test_receive_notification_not_emitted_on_fast_forward_stale_flag(mock_bizhawk_context):
    # Abnormal fast-forward: counter advanced but flag is still set (save-state
    # interference).  Client clears the stale flag but must not emit a notification
    # because the normal flag-clear ACK was not observed.
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [Mock(item=3860001, player=2)]
    mock_bizhawk_context.player_names = {2: 'PlayerTwo'}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = 'Mirror Shard'

    client._delivery_pending = True
    client._delivery_pending_item_index = 0
    client._delivered_item_index = 0

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        # flag = 1 (stale, not cleared), counter = 1 (advanced - abnormal state)
        mock_read.return_value = [
            (1).to_bytes(4, 'little'),   # incoming_item_flag = 1 (stale)
            (1).to_bytes(4, 'little'),   # debug_item_counter = 1
        ]
        await client._deliver_items(mock_bizhawk_context)

    mock_display.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_notification_dedupes_outgoing_printjson_events(mock_bizhawk_context):
    """Outgoing ItemSend PrintJSON should notify once and dedupe reconnect echoes."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    item_payload = Mock(item=3860001, player=1, location=123)
    printjson_payload = {
        "type": "ItemSend",
        "item": item_payload,
        "receiving": 2,
    }

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display, \
         patch('worlds.kirbyam.client.Utils.async_start') as mock_async_start:
        client.on_package(mock_bizhawk_context, "PrintJSON", printjson_payload)
        client.on_package(mock_bizhawk_context, "PrintJSON", printjson_payload)

        mock_async_start.assert_called_once()
        await mock_async_start.call_args.args[0]

    mock_display.assert_awaited_once()
    display_args = mock_display.call_args.args
    # Format: "You sent <item> to <receiver> at <location>"
    message = display_args[1]
    assert "You sent" in message and "Mirror Shard" in message and "PlayerTwo" in message and "Location 123" in message, \
        f"Expected message to contain item, receiver, and location: {message}"
    # Ensure ItemSend item-name lookup uses the receiving slot context.
    mock_bizhawk_context.item_names.lookup_in_slot.assert_called_once_with(
        item_payload.item,
        printjson_payload["receiving"],
    )


def test_send_notification_ignores_unrelated_itemsend_traffic(mock_bizhawk_context):
    """ItemSend traffic not sent by local slot should not emit local send notifications."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    unrelated_payload = {
        "type": "ItemSend",
        "item": Mock(item=3860001, player=3, location=123),
        "receiving": 2,
    }

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display, \
         patch('worlds.kirbyam.client.Utils.async_start') as mock_async_start:
        mock_async_start.side_effect = lambda coro: coro.close()
        client.on_package(mock_bizhawk_context, "PrintJSON", unrelated_payload)

    assert mock_async_start.call_count == 0
    assert mock_display.call_count == 0


def test_self_send_printjson_queues_fallback_received_item(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.items_received = []

    payload = {
        "type": "ItemSend",
        "item": Mock(item=3860001, player=1, location=3961000, flags=0),
        "receiving": 1,
    }

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.Utils.async_start') as mock_async_start:
        mock_async_start.side_effect = lambda coro: coro.close()
        client.on_package(mock_bizhawk_context, "PrintJSON", payload)

    assert len(mock_bizhawk_context.items_received) == 1
    queued = mock_bizhawk_context.items_received[0]
    assert queued.item == 3860001
    assert queued.location == 3961000
    assert queued.player == 1
    assert queued.flags == 0


def test_self_send_printjson_fallback_dedupes_identical_packet(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.items_received = []

    payload = {
        "type": "ItemSend",
        "item": Mock(item=3860001, player=1, location=3961000, flags=0),
        "receiving": 1,
    }

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.Utils.async_start') as mock_async_start:
        mock_async_start.side_effect = lambda coro: coro.close()
        client.on_package(mock_bizhawk_context, "PrintJSON", payload)
        client.on_package(mock_bizhawk_context, "PrintJSON", payload)

    assert len(mock_bizhawk_context.items_received) == 1


def test_send_notification_rate_limit_suppresses_burst(mock_bizhawk_context):
    """Burst sends should be rate-limited with summary notification when window rolls over."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display, \
         patch('worlds.kirbyam.client.Utils.async_start') as mock_async_start, \
         patch('worlds.kirbyam.client.time.monotonic') as mock_monotonic:
        mock_async_start.side_effect = lambda coro: coro.close()

        # First 6 sends inside same 2s window: 5 visible + 1 suppressed.
        mock_monotonic.return_value = 100.0
        for idx in range(6):
            payload = {
                "type": "ItemSend",
                "item": Mock(item=3860000 + idx, player=1, location=200 + idx),
                "receiving": 2,
            }
            client.on_package(mock_bizhawk_context, "PrintJSON", payload)

        # Advance time to roll window and flush suppression summary.
        mock_monotonic.return_value = 103.0
        payload = {
            "type": "ItemSend",
            "item": Mock(item=3860999, player=1, location=999),
            "receiving": 2,
        }
        client.on_package(mock_bizhawk_context, "PrintJSON", payload)

    # 5 visible in first window, 1 summary on rollover, 1 visible after rollover.
    assert mock_async_start.call_count == 7


def test_send_notification_queue_log_emitted_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.slot = 1
    mock_bizhawk_context.player_names = {2: "PlayerTwo"}
    mock_bizhawk_context.item_names = Mock()
    mock_bizhawk_context.item_names.lookup_in_slot.return_value = "Mirror Shard"
    payload = {
        "type": "ItemSend",
        "item": Mock(item=3860001, player=1, location=123),
        "receiving": 2,
    }

    with patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.Utils.async_start') as mock_async_start, \
         patch_client_loggers() as mock_logger:
        mock_async_start.side_effect = lambda coro: coro.close()
        client.on_package(mock_bizhawk_context, "PrintJSON", payload)

    mock_logger.info.assert_any_call(
        "KirbyAM: send notification queued (item=%s, sender=%s, receiver=%s, location=%s)",
        "Mirror Shard",
        "Player 1",
        "PlayerTwo",
        "Location 123",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_room_sanity_resend_log_is_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["room_sanity"] = True
    client._room_sanity_location_ids_by_bit = {0: [3961000]}
    client._room_sanity_bits_sorted = [0]

    raw = bytearray(0x120 * 2)
    raw[0:2] = (0x8000).to_bytes(2, 'little')

    with patch.dict(data.native_ram_addresses, {"room_visit_flags_native": 0x02028CA0}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [bytes(raw)]

        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [3961000]}])
    matching_disabled = [
        call
        for call in mock_logger.info.call_args_list
        if call.args and isinstance(call.args[0], str) and "resending room-sanity LocationChecks missing on server" in call.args[0]
    ]
    assert matching_disabled
    assert all(call.kwargs.get("extra", {}).get("NoStream") is True for call in matching_disabled)
    assert all(call.kwargs.get("extra", {}).get("skip_gui") is True for call in matching_disabled)


@pytest.mark.asyncio
async def test_core_landmark_room_visit_polls_when_full_room_sanity_is_off(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    landmark_bit, landmark_location_ids = next(
        iter(client._core_landmark_location_ids_by_bit.items())
    )
    landmark_location_id = landmark_location_ids[0]
    non_landmark_bit, non_landmark_location_ids = next(
        (bit_index, location_ids)
        for bit_index, location_ids in client._room_sanity_location_ids_by_bit.items()
        if not set(location_ids) & client._core_landmark_location_ids
    )

    mock_bizhawk_context.slot_data["room_sanity"] = False
    mock_bizhawk_context.slot_data["core_landmark_location_ids"] = [landmark_location_id]
    mock_bizhawk_context.server_locations = {
        landmark_location_id,
        non_landmark_location_ids[0],
    }
    mock_bizhawk_context.checked_locations = set()
    raw = bytearray(0x120 * 2)
    raw[landmark_bit * 2:landmark_bit * 2 + 2] = (0x8000).to_bytes(2, "little")
    raw[non_landmark_bit * 2:non_landmark_bit * 2 + 2] = (0x8000).to_bytes(2, "little")

    with patch.dict(
        data.native_ram_addresses,
        {"room_visit_flags_native": 0x02028CA0},
        clear=False,
    ), patch(
        "worlds.kirbyam.client.bizhawk.read",
        new_callable=AsyncMock,
        return_value=[bytes(raw)],
    ), patch.object(
        mock_bizhawk_context,
        "send_msgs",
        new_callable=AsyncMock,
    ) as mock_send:
        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with(
        [{"cmd": "LocationChecks", "locations": [landmark_location_id]}]
    )


@pytest.mark.asyncio
async def test_old_seed_without_core_landmark_contract_keeps_room_sanity_off(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["room_sanity"] = False
    mock_bizhawk_context.slot_data.pop("core_landmark_location_ids", None)

    with patch(
        "worlds.kirbyam.client.bizhawk.read",
        new_callable=AsyncMock,
    ) as mock_read, patch.object(
        mock_bizhawk_context,
        "send_msgs",
        new_callable=AsyncMock,
    ) as mock_send:
        await client._poll_room_sanity_locations(mock_bizhawk_context)

    mock_read.assert_not_awaited()
    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_probe_boss_candidates_logs_rising_edges(mock_bizhawk_context):
    """Boss probe should log rising bit transitions for candidate mapping."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"boss_mirror_table_native": 0x02028C14}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        # First probe establishes baseline with all zeros.
        mock_read.return_value = [bytes(32)]
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)

        # Second probe sets one bit at first byte (bit 3).
        payload = bytearray(32)
        payload[0] = 0x08
        mock_read.return_value = [bytes(payload)]
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)

        assert mock_logger.debug.called
        matching_calls = [
            call
            for call in mock_logger.debug.call_args_list
            if call.args and isinstance(call.args[0], str) and "KirbyAM: boss candidate probe rising bits" in call.args[0]
        ]
        assert matching_calls
        assert "0x02028C14[bit3]" in matching_calls[-1].args[1]


@pytest.mark.asyncio
async def test_probe_boss_candidates_resets_baseline_on_stream_change(mock_bizhawk_context):
    """Changing BizHawk stream identity should re-baseline probe snapshots."""
    client = KirbyAmClient()
    client.initialize_client()

    first_stream = object()
    second_stream = object()
    mock_bizhawk_context.bizhawk_ctx.streams = first_stream

    with patch.dict(data.native_ram_addresses, {"boss_mirror_table_native": 0x02028C14}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        # Baseline with first stream.
        mock_read.return_value = [bytes(32)]
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)

        # Switch stream identity and present non-zero state; should be treated as new baseline.
        mock_bizhawk_context.bizhawk_ctx.streams = second_stream
        payload = bytearray(32)
        payload[0] = 0x08
        mock_read.return_value = [bytes(payload)]
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)

        mock_logger.info.assert_not_called()


@pytest.mark.asyncio
async def test_probe_unsafe_delivery_candidates_no_addresses_no_read(mock_bizhawk_context):
    """Unsafe-delivery candidate probe should no-op when no optional addresses are configured."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {}, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client._probe_unsafe_delivery_candidates(mock_bizhawk_context)

    mock_read.assert_not_awaited()


@pytest.mark.asyncio
async def test_probe_unsafe_delivery_candidates_logs_counter_changes(mock_bizhawk_context):
    """Configured unsafe-delivery candidate counters should log when values change."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(
        data.native_ram_addresses,
        {
            "shadow_kirby_encounters_native": 0x020229D0,
            "mirra_encounters_native": 0x020229D8,
        },
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]
        await client._probe_unsafe_delivery_candidates(mock_bizhawk_context)

        mock_read.return_value = [
            (1).to_bytes(4, 'little'),
            (2).to_bytes(4, 'little'),
        ]
        await client._probe_unsafe_delivery_candidates(mock_bizhawk_context)

    assert mock_logger.debug.call_count == 2
    first_args = mock_logger.debug.call_args_list[0].args
    second_args = mock_logger.debug.call_args_list[1].args
    assert "unsafe-delivery candidate probe" in first_args[0]
    assert first_args[1:] == ("shadow_kirby_encounters", 0, 1)
    assert second_args[1:] == ("mirra_encounters", 0, 2)


@pytest.mark.asyncio
async def test_probe_unsafe_delivery_candidates_rebaseline_on_stream_change(mock_bizhawk_context):
    """Unsafe-delivery candidate probe should re-baseline on BizHawk reconnect."""
    client = KirbyAmClient()
    client.initialize_client()

    first_stream = object()
    second_stream = object()
    mock_bizhawk_context.bizhawk_ctx.streams = first_stream

    with patch.dict(
        data.native_ram_addresses,
        {"shadow_kirby_encounters_native": 0x020229D0},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(0).to_bytes(4, 'little')]
        await client._probe_unsafe_delivery_candidates(mock_bizhawk_context)

        mock_bizhawk_context.bizhawk_ctx.streams = second_stream
        mock_read.return_value = [(3).to_bytes(4, 'little')]
        await client._probe_unsafe_delivery_candidates(mock_bizhawk_context)

    mock_logger.info.assert_not_called()


def test_load_debug_settings_defaults_to_disabled(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    with patch_client_loggers() as mock_logger:
        mock_logger.getEffectiveLevel.return_value = logging.INFO
        client._load_debug_settings(mock_bizhawk_context)

    assert client._debug_logging_enabled is False


def test_load_debug_settings_honors_logger_debug_level(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    with patch_client_loggers() as mock_logger:
        mock_logger.getEffectiveLevel.return_value = logging.DEBUG
        client._load_debug_settings(mock_bizhawk_context)

    assert client._debug_logging_enabled is True


def test_load_debug_settings_honors_inherited_root_debug_level(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    inherited_logger = logging.getLogger("worlds.kirbyam.test.inherited_debug")
    inherited_logger.setLevel(logging.NOTSET)

    root_logger = logging.getLogger()
    original_root_level = root_logger.level
    try:
        root_logger.setLevel(logging.DEBUG)
        with patch.object(client, '_get_logger', return_value=inherited_logger):
            client._load_debug_settings(mock_bizhawk_context)
    finally:
        root_logger.setLevel(original_root_level)

    assert client._debug_logging_enabled is True


def test_no_extra_lives_enabled_defaults_to_false(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    assert client._no_extra_lives_enabled(mock_bizhawk_context) is False


def test_no_extra_lives_enabled_honors_slot_data_toggle(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["no_extra_lives"] = True

    assert client._no_extra_lives_enabled(mock_bizhawk_context) is True


@pytest.mark.asyncio
async def test_enforce_no_extra_lives_writes_zero_to_life_counter(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["no_extra_lives"] = True

    with patch.dict(data.native_ram_addresses, {"kirby_lives_native": 0x02020FE2}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [(2).to_bytes(1, 'little')]

        await client._enforce_no_extra_lives(mock_bizhawk_context)

    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(0x02020FE2, (0).to_bytes(1, 'little'), 'System Bus')]
    )


@pytest.mark.asyncio
async def test_enforce_no_extra_lives_skips_write_when_already_zero(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["no_extra_lives"] = True

    with patch.dict(data.native_ram_addresses, {"kirby_lives_native": 0x02020FE2}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [(0).to_bytes(1, 'little')]

        await client._enforce_no_extra_lives(mock_bizhawk_context)

    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_enforce_no_extra_lives_log_is_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["no_extra_lives"] = True

    with patch.dict(data.native_ram_addresses, {"kirby_lives_native": 0x02020FE2}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(1).to_bytes(1, 'little')]

        await client._enforce_no_extra_lives(mock_bizhawk_context)

    mock_write.assert_awaited_once()
    mock_logger.info.assert_any_call(
        "KirbyAM debug: no-extra-lives clamped native lives from %s to 0",
        1,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_enforce_low_health_clamps_max_hp_and_current_hp(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data.update(minimum_health=1, maximum_health=1)

    with patch.dict(
        data.native_ram_addresses,
        {
            "kirby_vitality_counter_native": 0x02038980,
            "kirby_hp_native": 0x02020FE0,
            "kirby_max_hp_native": 0x02020FE1,
        },
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(2, 'little'),
            (4).to_bytes(1, 'little', signed=True),
            (6).to_bytes(1, 'little', signed=True),
        ]

        await client._enforce_health_range(mock_bizhawk_context)

    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [
            (0x02020FE1, bytes([1]), 'System Bus'),
            (0x02020FE0, bytes([1]), 'System Bus'),
        ],
        [
            (0x02038980, mock_read.return_value[0], 'System Bus'),
            (0x02020FE0, mock_read.return_value[1], 'System Bus'),
            (0x02020FE1, mock_read.return_value[2], 'System Bus'),
        ],
    )


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_fixed_health_range_scrubs_native_vitality_counter(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data.update(minimum_health=1, maximum_health=1)

    with patch.dict(
        data.native_ram_addresses,
        {
            "kirby_vitality_counter_native": 0x02038980,
            "kirby_hp_native": 0x02020FE0,
            "kirby_max_hp_native": 0x02020FE1,
        },
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (3).to_bytes(2, 'little'),
            (1).to_bytes(1, 'little', signed=True),
            (1).to_bytes(1, 'little', signed=True),
        ]

        await client._enforce_health_range(mock_bizhawk_context)

    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [
            (0x02038980, (0).to_bytes(2, 'little'), 'System Bus'),
        ],
        [
            (0x02038980, mock_read.return_value[0], 'System Bus'),
            (0x02020FE0, mock_read.return_value[1], 'System Bus'),
            (0x02020FE1, mock_read.return_value[2], 'System Bus'),
        ],
    )


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_enforce_low_health_preserves_dead_hp_state(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data.update(minimum_health=1, maximum_health=5)

    with patch.dict(
        data.native_ram_addresses,
        {
            "kirby_vitality_counter_native": 0x02038980,
            "kirby_hp_native": 0x02020FE0,
            "kirby_max_hp_native": 0x02020FE1,
        },
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (1).to_bytes(2, 'little'),
            (-1).to_bytes(1, 'little', signed=True),
            (6).to_bytes(1, 'little', signed=True),
        ]

        await client._enforce_health_range(mock_bizhawk_context)

    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [
            (0x02020FE1, bytes([2]), 'System Bus'),
        ],
        [
            (0x02038980, mock_read.return_value[0], 'System Bus'),
            (0x02020FE0, mock_read.return_value[1], 'System Bus'),
            (0x02020FE1, mock_read.return_value[2], 'System Bus'),
        ],
    )


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_enforce_low_health_skips_writes_when_already_within_cap(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data.update(minimum_health=1, maximum_health=5)

    with patch.dict(
        data.native_ram_addresses,
        {
            "kirby_vitality_counter_native": 0x02038980,
            "kirby_hp_native": 0x02020FE0,
            "kirby_max_hp_native": 0x02020FE1,
        },
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (2).to_bytes(2, 'little'),
            (2).to_bytes(1, 'little', signed=True),
            (3).to_bytes(1, 'little', signed=True),
        ]

        await client._enforce_health_range(mock_bizhawk_context)

    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_runtime_gameplay_state_logs_ai_and_demo_changes_with_heartbeat(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    with patch.dict(
        data.native_ram_addresses,
        {
            "ai_kirby_state_native": 0x0203AD2C,
            "demo_playback_flags_native": 0x0203AD10,
        },
        clear=False,
    ), patch.dict(
        data.transport_ram_addresses,
        {"hook_heartbeat": 0x0203B034},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [
                (100).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (10).to_bytes(1, 'little'),
                (7).to_bytes(4, 'little'),
            ],
            [
                (300).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (10).to_bytes(1, 'little'),
                (8).to_bytes(4, 'little'),
            ],
            [
                (300).to_bytes(4, 'little'),
                (0x10).to_bytes(4, 'little'),
                (10).to_bytes(1, 'little'),
                (9).to_bytes(4, 'little'),
            ],
        ]

        await client._runtime_gameplay_state(mock_bizhawk_context)
        await client._runtime_gameplay_state(mock_bizhawk_context)
        await client._runtime_gameplay_state(mock_bizhawk_context)

    ai_logs = [
        c for c in mock_logger.info.call_args_list
        if c.args and isinstance(c.args[0], str) and "ai_kirby_state_native changed" in c.args[0]
    ]
    demo_logs = [
        c for c in mock_logger.info.call_args_list
        if c.args and isinstance(c.args[0], str) and "demo_playback_flags_native changed" in c.args[0]
    ]

    assert len(ai_logs) == 2
    assert len(demo_logs) == 2

    assert ai_logs[0].args[1] == 100
    assert ai_logs[0].args[4] == 7
    assert ai_logs[1].args[1] == 300
    assert ai_logs[1].args[4] == 8

    assert demo_logs[0].args[1] == 0
    assert demo_logs[0].args[3] == 7
    assert demo_logs[1].args[1] == 0x10
    assert demo_logs[1].args[3] == 9


@pytest.mark.asyncio
async def test_log_boss_shard_debug_window_emits_per_frame_while_active(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    with patch.dict(
        data.transport_ram_addresses,
        {
            "boss_defeat_flags": 0x0203B024,
            "shard_scrub_delay_frames": 0x0203B03C,
            "delivered_shard_bitfield": 0x0203B038,
            "shard_bitfield": 0x0203B000,
            "hook_heartbeat": 0x0203B034,
            "boss_temp_shard_bitfield": 0x0203B044,
        },
        clear=False,
    ), patch.dict(
        data.native_ram_addresses,
        {"shard_bitfield_native": 0x02038970},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [
                (5).to_bytes(4, 'little'),
                (0x02).to_bytes(4, 'little'),
            ],
            [
                (1).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (0x02).to_bytes(4, 'little'),
                (100).to_bytes(4, 'little'),
                (0x02).to_bytes(1, 'little'),
            ],
            [
                (4).to_bytes(4, 'little'),
                (0x02).to_bytes(4, 'little'),
            ],
            [
                (1).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (0x02).to_bytes(4, 'little'),
                (101).to_bytes(4, 'little'),
                (0x02).to_bytes(1, 'little'),
            ],
        ]

        await client._log_boss_shard_debug_window(
            mock_bizhawk_context,
            gameplay_active=False,
            defer_reason="non_gameplay_cutscene",
            ai_state=200,
        )
        await client._log_boss_shard_debug_window(
            mock_bizhawk_context,
            gameplay_active=False,
            defer_reason="non_gameplay_cutscene",
            ai_state=200,
        )

    frame_logs = [
        c for c in mock_logger.info.call_args_list
        if c.args and isinstance(c.args[0], str) and "boss-shard window frame" in c.args[0]
    ]
    assert len(frame_logs) == 2


@pytest.mark.asyncio
async def test_log_boss_shard_debug_window_logs_completion_on_resume(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    with patch.dict(
        data.transport_ram_addresses,
        {
            "boss_defeat_flags": 0x0203B024,
            "shard_scrub_delay_frames": 0x0203B03C,
            "delivered_shard_bitfield": 0x0203B038,
            "shard_bitfield": 0x0203B000,
            "hook_heartbeat": 0x0203B034,
            "boss_temp_shard_bitfield": 0x0203B044,
        },
        clear=False,
    ), patch.dict(
        data.native_ram_addresses,
        {"shard_bitfield_native": 0x02038970},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [
                (1).to_bytes(4, 'little'),
                (0x02).to_bytes(4, 'little'),
            ],
            [
                (1).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (0x02).to_bytes(4, 'little'),
                (200).to_bytes(4, 'little'),
                (0x02).to_bytes(1, 'little'),
            ],
            [
                (0).to_bytes(4, 'little'),
                (0x00).to_bytes(4, 'little'),
            ],
            [
                (1).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (0x00).to_bytes(4, 'little'),
                (201).to_bytes(4, 'little'),
                (0x00).to_bytes(1, 'little'),
            ],
        ]

        await client._log_boss_shard_debug_window(
            mock_bizhawk_context,
            gameplay_active=False,
            defer_reason="non_gameplay_cutscene",
            ai_state=200,
        )
        await client._log_boss_shard_debug_window(
            mock_bizhawk_context,
            gameplay_active=True,
            defer_reason="gameplay_active",
            ai_state=300,
        )

    completion_logs = [
        c for c in mock_logger.info.call_args_list
        if c.args and isinstance(c.args[0], str) and "boss-shard window complete" in c.args[0]
    ]
    assert len(completion_logs) == 1


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_skips_when_server_is_none(mock_bizhawk_context):
    """game_watcher should do nothing when ctx.server is None (AP not connected)."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.server = None

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client.game_watcher(mock_bizhawk_context)
        mock_read.assert_not_awaited()


def test_log_slot_metadata_once_emits_file_only_diagnostics(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data = {
        "world_version": WORLD_VERSION,
        "goal": 0,
        "configured_area_boss": 7,
        "shards": 2,
        "start_with_all_maps": False,
        "starting_kirby_color": 3,
        "no_extra_lives": False,
        "ability_gating": True,
        "enable_traps": False,
        "trap_fill_percentage": 25,
        "death_link": True,
        "ability_randomization_mode": 1,
        "ability_randomization_boss_spawns": True,
        "ability_randomization_minibosses": False,
        "ability_randomization_passive_enemies": False,
        "ability_randomization_no_ability_weight": 55,
        "ability_randomization_statues": False,
        "room_sanity": False,
    }

    with patch_client_loggers() as mock_logger:
        client._log_slot_metadata_once(mock_bizhawk_context)

    mock_logger.info.assert_called_once()
    call_args = mock_logger.info.call_args
    assert call_args.args[0] == "KirbyAM: slot metadata loaded (world_version=%s, game_options=%s)"
    assert call_args.args[1] == WORLD_VERSION
    payload = json.loads(call_args.args[2])
    assert payload["goal"] == 0
    assert payload["ability_gating"] is True
    assert payload["ability_randomization_mode"] == 1
    assert call_args.kwargs.get("extra", {}).get("NoStream") is True
    assert call_args.kwargs.get("extra", {}).get("skip_gui") is True


def test_log_slot_metadata_once_deduplicates_signature(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data = {
        "world_version": WORLD_VERSION,
        "goal": 0,
    }

    with patch_client_loggers() as mock_logger:
        client._log_slot_metadata_once(mock_bizhawk_context)
        client._log_slot_metadata_once(mock_bizhawk_context)
        mock_bizhawk_context.slot_data["goal"] = 1
        client._log_slot_metadata_once(mock_bizhawk_context)

    assert mock_logger.info.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raised_exception", "expected_log_call", "expected_log_kwargs"),
    [
        (
            bizhawk.RequestFailedError("Connection timed out"),
            (
                "KirbyAM: BizHawk request failed during watcher tick; waiting for reconnect (%s)",
                "Connection timed out",
            ),
            {"extra": {"NoStream": True, "skip_gui": True}},
        ),
        (
            bizhawk.NotConnectedError(),
            ("KirbyAM: BizHawk disconnected during watcher tick; waiting for reconnect",),
            {"extra": {"NoStream": True, "skip_gui": True}},
        ),
    ],
)
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_recovers_locally_from_transport_errors(
    mock_bizhawk_context,
    raised_exception,
    expected_log_call,
    expected_log_kwargs,
):
    """KirbyAM's shipped handler should absorb transient BizHawk disconnects without crashing the watcher."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)
    client._watcher_server_ready = True
    client._ram_state_loaded = True
    client._delivery_pending = True
    client._delivery_pending_frame = 17
    client._delivery_pending_item_index = 3

    with patch_client_loggers() as mock_logger, \
         patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock), \
         patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate:
        mock_gate.side_effect = raised_exception

        await client.game_watcher(mock_bizhawk_context)

    assert client._watcher_requires_bizhawk_resync is True
    assert client._ram_state_loaded is False
    assert client._delivery_pending is False
    assert client._delivery_pending_frame is None
    assert client._delivery_pending_item_index is None
    mock_logger.info.assert_any_call(*expected_log_call, **expected_log_kwargs)


@pytest.mark.asyncio
@pytest.mark.usefixtures("isolated_watcher_protocols")
async def test_game_watcher_reloads_state_after_transport_recovery(mock_bizhawk_context):
    """After a transport error, the next successful tick should reload RAM-backed state and clear recovery flags."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)
    client._watcher_server_ready = True
    client._watcher_requires_bizhawk_resync = True
    client._last_watcher_transport_error = "Connection timed out"
    mock_sync_area_keys = AsyncMock()
    client._sync_area_key_runtime_config = mock_sync_area_keys

    with patch.object(client, '_reset_reconnect_transient_state') as mock_reset, \
         patch.object(client, '_load_persistent_state', new_callable=AsyncMock) as mock_load, \
         patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock) as mock_reconcile_maps, \
            patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock), \
            patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock), \
         patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate, \
         patch.object(client, '_apply_pending_death_link', new_callable=AsyncMock) as mock_apply_death_link, \
         patch.object(client, '_poll_and_send_local_death_link', new_callable=AsyncMock) as mock_send_death_link, \
         patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock) as mock_poll_boss, \
         patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock) as mock_poll_major, \
         patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock) as mock_poll_minor, \
         patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock) as mock_poll_vitality, \
         patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock) as mock_poll_sound_player, \
         patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock) as mock_poll_hub_switch, \
         patch.object(client, '_poll_lever_locations', new_callable=AsyncMock) as mock_poll_lever, \
         patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock) as mock_poll_area_visit, \
         patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock) as mock_probe_boss, \
         patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock) as mock_probe_unsafe, \
         patch.object(client, '_deliver_items', new_callable=AsyncMock) as mock_deliver, \
         patch.object(client, '_maybe_report_goal', new_callable=AsyncMock) as mock_goal:
        mock_gate.return_value = (True, "gameplay_active", 300)

        await client.game_watcher(mock_bizhawk_context)

    mock_reset.assert_called_once_with()
    mock_load.assert_awaited_once_with(mock_bizhawk_context)
    mock_sync_area_keys.assert_awaited_once_with(mock_bizhawk_context)
    mock_reconcile_maps.assert_awaited_once_with(mock_bizhawk_context)
    mock_apply_death_link.assert_awaited_once_with(mock_bizhawk_context)
    mock_send_death_link.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_boss.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_major.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_minor.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_vitality.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_sound_player.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_hub_switch.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_lever.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_area_visit.assert_awaited_once_with(mock_bizhawk_context)
    mock_probe_boss.assert_awaited_once_with(mock_bizhawk_context)
    mock_probe_unsafe.assert_awaited_once_with(mock_bizhawk_context)
    mock_deliver.assert_awaited_once_with(mock_bizhawk_context)
    mock_goal.assert_awaited_once_with(mock_bizhawk_context, ai_state_override=300)
    assert client._watcher_requires_bizhawk_resync is False
    assert client._ram_state_loaded is True
    assert client._last_watcher_transport_error is None


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_skips_when_slot_data_is_none(mock_bizhawk_context):
    """game_watcher should do nothing when ctx.slot_data is None (handshake not complete)."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data = None

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client.game_watcher(mock_bizhawk_context)
        mock_read.assert_not_awaited()


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_skips_when_server_socket_is_missing(mock_bizhawk_context):
    """game_watcher should do nothing when ctx.server.socket is temporarily unavailable."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.server.socket = None

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client.game_watcher(mock_bizhawk_context)
        mock_read.assert_not_awaited()


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_skips_when_server_socket_is_closed(mock_bizhawk_context):
    """game_watcher should do nothing when AP socket is closed."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.server.socket.closed = True

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client.game_watcher(mock_bizhawk_context)
        mock_read.assert_not_awaited()



@pytest.mark.asyncio
@pytest.mark.usefixtures("isolated_watcher_protocols")
async def test_game_watcher_reconnect_entry_resets_transient_state_once(mock_bizhawk_context):
    """First watcher tick after AP session readiness should reset transient reconnect state and log once."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)

    client._last_runtime_gate_reason = "non_gameplay_cutscene"
    client._last_shard_poll_log = ("resend", (1,), ())
    client._last_boss_poll_log = ("resend", (2,), ())
    client._last_major_chest_poll_log = ("resend", (3,), ())
    client._last_vitality_chest_poll_log = ("resend", (4,), ())
    client._last_sound_player_chest_poll_log = ("resend", (5,), ())
    client._last_hub_switch_poll_log = ("resend", (6,), ())
    client._hub_switch_baseline_mask = 0x00000400
    client._hub_switch_session_initialized = True
    hub_stream_marker = object()
    client._hub_switch_stream_marker = hub_stream_marker
    client._last_boss_probe_snapshot = bytes(32)
    client._boss_probe_stream_marker = object()
    client._unsafe_delivery_probe_stream_marker = object()
    client._last_unsafe_delivery_counter_values = {"shadow_kirby_encounters": 2}

    with patch_client_loggers() as mock_logger, \
         patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate, \
         patch.object(client, '_load_persistent_state', new_callable=AsyncMock) as mock_load, \
         patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock) as mock_reconcile_maps, \
            patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock), \
            patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock), \
         patch.object(client, '_poll_locations', new_callable=AsyncMock) as mock_poll_locations, \
         patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock) as mock_poll_boss, \
            patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock) as mock_poll_major_chests, \
                patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock) as mock_poll_minor_chests, \
            patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock) as mock_poll_vitality_chests, \
            patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock) as mock_poll_sound_player_chests, \
                patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock) as mock_poll_hub_switches, \
                patch.object(client, '_poll_lever_locations', new_callable=AsyncMock) as mock_poll_levers, \
                patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock) as mock_poll_area_visits, \
         patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock) as mock_probe, \
         patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock) as mock_probe_unsafe, \
         patch.object(client, '_deliver_items', new_callable=AsyncMock) as mock_deliver, \
         patch.object(client, '_maybe_report_goal', new_callable=AsyncMock) as mock_goal:
        mock_gate.return_value = (True, "gameplay_active", 300)

        await client.game_watcher(mock_bizhawk_context)

        assert client._watcher_server_ready is True
        assert client._last_runtime_gate_reason is None
        assert client._last_shard_poll_log is None
        assert client._last_boss_poll_log is None
        assert client._last_major_chest_poll_log is None
        assert client._last_vitality_chest_poll_log is None
        assert client._last_sound_player_chest_poll_log is None
        assert client._last_hub_switch_poll_log is None
        assert client._hub_switch_baseline_mask == 0x00000400
        assert client._hub_switch_session_initialized is True
        assert client._hub_switch_stream_marker is hub_stream_marker
        assert client._last_boss_probe_snapshot is None
        assert client._boss_probe_stream_marker is None
        assert client._unsafe_delivery_probe_stream_marker is None
        assert client._last_unsafe_delivery_counter_values == {}
        mock_logger.info.assert_any_call(
            "KirbyAM: AP session ready; reconnect-safe reconciliation active",
            extra={"NoStream": True, "skip_gui": True},
        )
        mock_load.assert_awaited_once()
        mock_reconcile_maps.assert_awaited()
        mock_poll_locations.assert_not_awaited()
        mock_poll_boss.assert_awaited_once()
        mock_poll_major_chests.assert_awaited_once()
        mock_poll_minor_chests.assert_awaited_once()
        mock_poll_vitality_chests.assert_awaited_once()
        mock_poll_sound_player_chests.assert_awaited_once()
        mock_poll_hub_switches.assert_awaited_once()
        mock_poll_levers.assert_awaited_once()
        mock_poll_area_visits.assert_awaited_once()
        mock_probe.assert_awaited_once()
        mock_probe_unsafe.assert_awaited_once()
        mock_deliver.assert_awaited_once_with(mock_bizhawk_context)
        mock_goal.assert_awaited_once_with(mock_bizhawk_context, ai_state_override=300)

        mock_logger.info.reset_mock()
        await client.game_watcher(mock_bizhawk_context)
        assert not any(call.args and call.args[0] == "KirbyAM: AP session ready; reconnect-safe reconciliation active"
                       for call in mock_logger.info.call_args_list)


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_reconnect_entry_emits_file_only_session_ready_log(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()

    with ExitStack() as stack:
        mock_logger = stack.enter_context(patch_client_loggers())
        mock_gate = stack.enter_context(
            patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock)
        )
        stack.enter_context(patch.object(client, '_load_persistent_state', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_apply_pending_death_link', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_and_send_local_death_link', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_lever_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_room_sanity_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_deliver_items', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_maybe_report_goal', new_callable=AsyncMock))

        mock_gate.return_value = (True, "gameplay_active", 300)
        await client.game_watcher(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "KirbyAM: AP session ready; reconnect-safe reconciliation active",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_runtime_gameplay_state_active_on_normal_state(mock_bizhawk_context):
    """AI state 300 should be treated as gameplay-active."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (300).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is True
    assert reason == "gameplay_active"
    assert ai_state == 300


@pytest.mark.asyncio
async def test_runtime_gameplay_state_non_gameplay_on_title_demo_state(mock_bizhawk_context):
    """AI state 300 should defer polling when the title-demo playback flag is active."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (300).to_bytes(4, 'little'),
            (0x10).to_bytes(4, 'little'),
        ]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is False
    assert reason == "non_gameplay_title_demo"
    assert ai_state == 300


@pytest.mark.asyncio
async def test_runtime_gameplay_state_fail_open_when_demo_signal_unavailable(mock_bizhawk_context):
    """Missing demo_playback_flags_native should fail open for state 300."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(
        data.native_ram_addresses,
        {
            "ai_kirby_state_native": 0x0203AD2C,
            "demo_playback_flags_native": None,
        },
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(300).to_bytes(4, 'little')]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is True
    assert reason == "gameplay_active"
    assert ai_state == 300


@pytest.mark.asyncio
async def test_runtime_gameplay_state_non_gameplay_on_cutscene_state(mock_bizhawk_context):
    """AI state 200 should defer gameplay polling/delivery as non-gameplay."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(200).to_bytes(4, 'little')]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is False
    assert reason == "non_gameplay_cutscene"
    assert ai_state == 200


@pytest.mark.asyncio
async def test_runtime_gameplay_state_non_gameplay_on_tutorial_or_menu_state(mock_bizhawk_context):
    """AI state below cutscene threshold should be classified as tutorial/menu non-gameplay."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(100).to_bytes(4, 'little')]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is False
    assert reason == "non_gameplay_tutorial_or_menu"
    assert ai_state == 100


@pytest.mark.asyncio
@pytest.mark.parametrize("goal_clear_state", [9999, 10000])
async def test_runtime_gameplay_state_non_gameplay_on_goal_clear_state(mock_bizhawk_context, goal_clear_state):
    """Goal-clear AI states should remain classified as non-gameplay."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(goal_clear_state).to_bytes(4, 'little')]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is False
    assert reason == "non_gameplay_goal_clear"
    assert ai_state == goal_clear_state


@pytest.mark.asyncio
async def test_runtime_gameplay_state_non_gameplay_when_kirby_dead(mock_bizhawk_context):
    """Kirby HP <= 0 should defer gameplay polling even if AI state is normal."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {
        "ai_kirby_state_native": 0x0203AD2C,
        "kirby_hp_native": 0x02020FE0,
    }, clear=False), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [
            (300).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(1, 'little'),
        ]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is False
    assert reason == "non_gameplay_kirby_dead"
    assert ai_state == 300


@pytest.mark.asyncio
async def test_runtime_gameplay_state_fail_open_on_unknown_post_normal_state(mock_bizhawk_context):
    """Unknown post-300 AI states should fail open so item delivery is not blocked."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {"ai_kirby_state_native": 0x0203AD2C}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.return_value = [(301).to_bytes(4, 'little')]

        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is True
    assert reason == "gameplay_active"
    assert ai_state == 301


@pytest.mark.asyncio
async def test_runtime_gameplay_state_fail_open_when_signal_unavailable(mock_bizhawk_context):
    """Missing ai_kirby_state_native should fail open for compatibility."""
    client = KirbyAmClient()
    client.initialize_client()

    with patch.dict(data.native_ram_addresses, {}, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        active, reason, ai_state = await client._runtime_gameplay_state(mock_bizhawk_context)

    assert active is True
    assert reason == "gate_signal_unavailable"
    assert ai_state is None
    mock_read.assert_not_awaited()


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_defers_polling_and_new_writes_when_non_gameplay(mock_bizhawk_context):
    """In non-gameplay state, watcher defers location/boss polling and new mailbox writes."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)

    with patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate, \
         patch.object(client, '_load_persistent_state', new_callable=AsyncMock) as mock_load, \
            patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock), \
         patch.object(client, '_poll_locations', new_callable=AsyncMock) as mock_poll_locations, \
         patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock) as mock_poll_boss, \
         patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock) as mock_probe, \
            patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock) as mock_probe_unsafe, \
         patch.object(client, '_deliver_items', new_callable=AsyncMock) as mock_deliver, \
            patch.object(client, '_maybe_report_goal', new_callable=AsyncMock) as mock_goal, \
            patch.object(client, '_poll_tutorial_color_room_transition', new_callable=AsyncMock) as mock_poll_tutorial_color, \
            patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock) as mock_display:
        mock_gate.return_value = (False, "non_gameplay_cutscene", 200)

        await client.game_watcher(mock_bizhawk_context)

    mock_load.assert_awaited_once()
    mock_poll_locations.assert_not_awaited()
    mock_poll_tutorial_color.assert_not_awaited()
    mock_poll_boss.assert_not_awaited()
    mock_probe.assert_not_awaited()
    mock_probe_unsafe.assert_not_awaited()
    mock_deliver.assert_awaited_once_with(mock_bizhawk_context, allow_new_writes=False)
    mock_goal.assert_awaited_once_with(mock_bizhawk_context, ai_state_override=200)
    mock_display.assert_awaited_once_with(mock_bizhawk_context.bizhawk_ctx, "Item sending paused by game state")


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
@pytest.mark.parametrize("starting_ready", [False, True])
async def test_game_watcher_polls_tutorial_room_color_and_world_map_chest_without_opening_gameplay_gate(
    mock_bizhawk_context, starting_ready,
):
    """Tutorial color and World Map chest polling remain narrow while gameplay stays deferred."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)
    client._watcher_server_ready = True
    client._ram_state_loaded = True

    with ExitStack() as stack:
        stack.enter_context(patch.object(client, "_tutorial_starting_abilities_ready",
                                         new_callable=AsyncMock, return_value=starting_ready))
        stack.enter_context(patch.object(client, '_sync_death_link_setting', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_sync_enemy_copy_ability_runtime_config', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_sync_challenge_runtime_config', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_sync_starting_kirby_color_runtime_config', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_log_starting_kirby_color_config_once'))
        stack.enter_context(patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock))
        mock_gate = stack.enter_context(patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock))
        mock_poll_tutorial_color = stack.enter_context(
            patch.object(client, '_poll_tutorial_color_room_transition', new_callable=AsyncMock)
        )
        mock_poll_major = stack.enter_context(
            patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock)
        )
        mock_poll_boss = stack.enter_context(
            patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock)
        )
        mock_poll_locations = stack.enter_context(patch.object(client, '_poll_locations', new_callable=AsyncMock))
        mock_deliver = stack.enter_context(patch.object(client, '_deliver_items', new_callable=AsyncMock))
        mock_goal = stack.enter_context(patch.object(client, '_maybe_report_goal', new_callable=AsyncMock))
        stack.enter_context(patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock))
        mock_gate.return_value = (False, "non_gameplay_tutorial_or_menu", 100)

        await client.game_watcher(mock_bizhawk_context)

    mock_poll_tutorial_color.assert_awaited_once_with(mock_bizhawk_context)
    mock_poll_major.assert_awaited_once_with(mock_bizhawk_context, tutorial_world_map_only=True)
    mock_poll_boss.assert_not_awaited()
    mock_poll_locations.assert_not_awaited()
    expected = {"allow_starting_abilities": True} if starting_ready else {}
    mock_deliver.assert_awaited_once_with(mock_bizhawk_context, allow_new_writes=False, **expected)
    mock_goal.assert_awaited_once_with(mock_bizhawk_context, ai_state_override=100)


@pytest.mark.asyncio
@pytest.mark.parametrize(("room_bytes", "expected_room_id"), [(b"\x23\x03", 0x0323), (b"\xff\xff", None)])
async def test_poll_tutorial_color_room_transition_uses_valid_native_room_only(
    mock_bizhawk_context,
    room_bytes,
    expected_room_id,
):
    client = KirbyAmClient()
    client.initialize_client()

    with patch.object(client, '_native_addr', return_value=0x02023B28), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock, return_value=[room_bytes]), \
         patch.object(client, '_maybe_randomize_kirby_color_on_room_transition', new_callable=AsyncMock) as mock_randomize:
        await client._poll_tutorial_color_room_transition(mock_bizhawk_context)

    if expected_room_id is None:
        mock_randomize.assert_not_awaited()
    else:
        mock_randomize.assert_awaited_once_with(mock_bizhawk_context, expected_room_id)


@pytest.mark.asyncio
async def test_tutorial_room_transition_rerolls_color_and_releases_payload_latch(mock_bizhawk_context):
    """A tutorial room change reaches the existing runtime color update mailbox."""
    client = KirbyAmClient()
    client.initialize_client()
    client._curated_color_rom_confirmed = True
    mock_bizhawk_context.slot_data = {
        "starting_kirby_color_randomize_on_room_transition": True,
        "starting_kirby_color": 2,
        "kirby_color_catalog_version": 4,
        "starting_kirby_color_name": "Green",
    }
    client._starting_kirby_color_synced_id = 2
    client._room_transition_color_last_native_room_id = 0x0323
    transport_addresses = {
        "starting_kirby_color_id": 0x0203B050,
        "starting_kirby_color_applied": 0x0203B0B8,
    }

    with patch.object(client, '_native_addr', return_value=0x02023B28), \
         patch.object(client, '_transport_addr', side_effect=transport_addresses.get), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock, return_value=[b"\x24\x03"]), \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        await client._poll_tutorial_color_room_transition(mock_bizhawk_context)

    mock_write.assert_awaited_once()
    writes = mock_write.await_args.args[1]
    assert writes[0][0] == 0x0203B050
    assert writes[0][1] != (2).to_bytes(4, "little")
    assert 0 <= int.from_bytes(writes[0][1], "little") < 65
    assert writes[1] == (0x0203B0B8, (0).to_bytes(4, "little"), "System Bus")
    assert client._room_transition_color_last_native_room_id == 0x0324
    assert client._starting_kirby_color_synced_id == int.from_bytes(writes[0][1], "little")


@pytest.mark.asyncio
@pytest.mark.usefixtures("isolated_watcher_protocols")
async def test_game_watcher_emits_pause_then_resume_popups_on_transition(mock_bizhawk_context):
    """Watcher should emit one pause and one resume popup across gameplay gate transitions."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)

    with ExitStack() as stack:
        mock_gate = stack.enter_context(
            patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock)
        )
        stack.enter_context(patch.object(client, '_load_persistent_state', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_apply_pending_death_link', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_and_send_local_death_link', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_lever_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_deliver_items', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_maybe_report_goal', new_callable=AsyncMock))
        mock_display = stack.enter_context(
            patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock)
        )

        mock_gate.side_effect = [
            (False, "non_gameplay_cutscene", 200),
            (True, "gameplay_active", 300),
        ]

        await client.game_watcher(mock_bizhawk_context)
        await client.game_watcher(mock_bizhawk_context)

    mock_display.assert_any_await(mock_bizhawk_context.bizhawk_ctx, "Item sending paused by game state")
    mock_display.assert_any_await(mock_bizhawk_context.bizhawk_ctx, "Item sending resumed")


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_dedupes_pause_popup_while_non_gameplay_reason_changes(mock_bizhawk_context):
    """Pause popup should emit once while deferred, even if defer reason changes."""
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)

    with ExitStack() as stack:
        mock_gate = stack.enter_context(
            patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock)
        )
        stack.enter_context(patch.object(client, '_load_persistent_state', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_deliver_items', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_maybe_report_goal', new_callable=AsyncMock))
        mock_display = stack.enter_context(
            patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock)
        )

        mock_gate.side_effect = [
            (False, "non_gameplay_cutscene", 200),
            (False, "non_gameplay_kirby_dead", 300),
        ]

        await client.game_watcher(mock_bizhawk_context)
        await client.game_watcher(mock_bizhawk_context)

    mock_display.assert_awaited_once_with(mock_bizhawk_context.bizhawk_ctx, "Item sending paused by game state")


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_emits_file_only_runtime_gate_logs(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)

    with patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate, \
         patch.object(client, '_load_persistent_state', new_callable=AsyncMock), \
         patch.object(client, '_deliver_items', new_callable=AsyncMock), \
         patch.object(client, '_maybe_report_goal', new_callable=AsyncMock), \
         patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock), \
         patch_client_loggers() as mock_logger:
        mock_gate.return_value = (False, "non_gameplay_tutorial_or_menu", 0)

        await client.game_watcher(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "KirbyAM: deferring location polling/new item writes (%s, ai_state=%s)",
        "non_gameplay_tutorial_or_menu",
        0,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("isolated_watcher_protocols")
async def test_game_watcher_emits_runtime_gate_logs_file_only(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    _mark_received_item_history_ready(client, mock_bizhawk_context)

    with ExitStack() as stack:
        mock_gate = stack.enter_context(
            patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock)
        )
        stack.enter_context(patch.object(client, '_load_persistent_state', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_apply_pending_death_link', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_and_send_local_death_link', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_lever_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_poll_room_sanity_locations', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_deliver_items', new_callable=AsyncMock))
        stack.enter_context(patch.object(client, '_maybe_report_goal', new_callable=AsyncMock))
        stack.enter_context(patch('worlds.kirbyam.client.bizhawk.display_message', new_callable=AsyncMock))
        mock_logger = stack.enter_context(patch_client_loggers())
        mock_gate.side_effect = [
            (False, "non_gameplay_tutorial_or_menu", 0),
            (True, "gameplay_active", 300),
        ]

        await client.game_watcher(mock_bizhawk_context)
        await client.game_watcher(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "KirbyAM: deferring location polling/new item writes (%s, ai_state=%s)",
        "non_gameplay_tutorial_or_menu",
        0,
        extra={"NoStream": True, "skip_gui": True},
    )
    mock_logger.info.assert_any_call(
        "KirbyAM: gameplay-active state restored; resuming normal watcher flow",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_syncs_death_link_enabled_from_slot_data(mock_bizhawk_context):
    """DeathLink tag state should be enabled when slot_data.death_link is true."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["death_link"] = 1

    with patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate, \
         patch.object(client, '_load_persistent_state', new_callable=AsyncMock), \
            patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock), \
         patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock), \
            patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock), \
            patch.object(client, '_apply_pending_death_link', new_callable=AsyncMock), \
            patch.object(client, '_poll_and_send_local_death_link', new_callable=AsyncMock), \
         patch.object(client, '_poll_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_lever_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock), \
         patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock), \
         patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock), \
         patch.object(client, '_deliver_items', new_callable=AsyncMock), \
         patch.object(client, '_maybe_report_goal', new_callable=AsyncMock):
        mock_gate.return_value = (True, "gameplay_active", 300)
        await client.game_watcher(mock_bizhawk_context)

    mock_bizhawk_context.update_death_link.assert_awaited_once_with(True)


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_game_watcher_death_link_sync_is_deduped_until_value_changes(mock_bizhawk_context):
    """DeathLink tag update should not repeat every frame when slot_data value is unchanged."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["death_link"] = False

    with patch.object(client, '_runtime_gameplay_state', new_callable=AsyncMock) as mock_gate, \
         patch.object(client, '_load_persistent_state', new_callable=AsyncMock), \
            patch.object(client, '_log_boss_shard_debug_window', new_callable=AsyncMock), \
         patch.object(client, '_reconcile_native_map_ownership', new_callable=AsyncMock), \
            patch.object(client, '_reconcile_native_shard_ownership', new_callable=AsyncMock), \
            patch.object(client, '_apply_pending_death_link', new_callable=AsyncMock), \
            patch.object(client, '_poll_and_send_local_death_link', new_callable=AsyncMock), \
         patch.object(client, '_poll_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_boss_defeat_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_major_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_minor_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_vitality_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_sound_player_chest_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_hub_switch_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_lever_locations', new_callable=AsyncMock), \
         patch.object(client, '_poll_area_visit_locations', new_callable=AsyncMock), \
         patch.object(client, '_probe_boss_defeat_candidates', new_callable=AsyncMock), \
         patch.object(client, '_probe_unsafe_delivery_candidates', new_callable=AsyncMock), \
         patch.object(client, '_deliver_items', new_callable=AsyncMock), \
         patch.object(client, '_maybe_report_goal', new_callable=AsyncMock):
        mock_gate.return_value = (True, "gameplay_active", 300)
        await client.game_watcher(mock_bizhawk_context)
        await client.game_watcher(mock_bizhawk_context)

        # Change slot_data runtime value and ensure one additional sync call.
        mock_bizhawk_context.slot_data["death_link"] = True
        await client.game_watcher(mock_bizhawk_context)

    assert mock_bizhawk_context.update_death_link.await_count == 2
    mock_bizhawk_context.update_death_link.assert_any_await(False)
    mock_bizhawk_context.update_death_link.assert_any_await(True)


def test_on_package_queues_incoming_death_link_when_enabled(mock_bizhawk_context):
    """DeathLink Bounced packets should queue one pending incoming kill event."""
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data["death_link"] = True

    client.on_package(
        mock_bizhawk_context,
        "Bounced",
        {"tags": ["DeathLink"], "data": {"time": 123.0, "source": "Other Player"}},
    )

    assert client._incoming_death_link_pending is True
    assert list(client._received_death_links) == [(123.0, "Other Player")]


def test_death_link_flavor_templates_loaded_from_data_file():
    """DeathLink flavor text templates should be loaded through the JSON data loader."""
    sentinel_templates = [
        "{player} was defeated by a mysterious force.",
        "{player} found the wrong kind of shortcut.",
    ]

    with patch("worlds.kirbyam.client.load_json_data", return_value=sentinel_templates) as mock_loader:
        client = KirbyAmClient()
        client.initialize_client()

    mock_loader.assert_any_call("deathlink_flavor_text.json")
    assert client._death_link_flavor_templates == sentinel_templates


def _death_link_native_sample(hp):
    return [(300).to_bytes(4, "little"), bytes(4), bytes([hp])]


@pytest.mark.asyncio
async def test_apply_pending_death_link_writes_zero_hp(mock_bizhawk_context):
    """Incoming DeathLink should write Kirby HP to zero when gameplay is active."""
    client = KirbyAmClient()
    client.initialize_client()
    client._death_link_enabled = True
    client._incoming_death_link_pending = True

    with patch.dict(data.native_ram_addresses, {"kirby_hp_native": 0x02020FE0}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', AsyncMock(return_value=True)) as mock_write:
        mock_read.return_value = _death_link_native_sample(5)

        await client._apply_pending_death_link(mock_bizhawk_context)

    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [(0x02020FE0, b"\0", "System Bus")],
        [(address, value, "System Bus") for address, value in zip(
            (data.native_ram_addresses["ai_kirby_state_native"],
             data.native_ram_addresses["demo_playback_flags_native"], 0x02020FE0),
            _death_link_native_sample(5),
        )],
    )
    assert client._incoming_death_link_pending is False
    assert client._suppress_next_local_death_send is True


@pytest.mark.asyncio
async def test_local_death_transition_sends_death_link_once(mock_bizhawk_context):
    """Outgoing DeathLink should send once on an alive->dead transition."""
    client = KirbyAmClient()
    client.initialize_client()
    client._death_link_enabled = True
    client._death_link_flavor_templates = ["{player} got lost in the mirror world."]
    mock_bizhawk_context.player_names = {1: "hasherwi"}

    with patch.dict(data.native_ram_addresses, {"kirby_hp_native": 0x02020FE0}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            _death_link_native_sample(5),
            _death_link_native_sample(0),
            _death_link_native_sample(0),
        ]

        await client._poll_and_send_local_death_link(mock_bizhawk_context)
        await client._poll_and_send_local_death_link(mock_bizhawk_context)
        await client._poll_and_send_local_death_link(mock_bizhawk_context)

    mock_bizhawk_context.send_msgs.assert_awaited_once()
    [packet] = mock_bizhawk_context.send_msgs.await_args.args[0]
    assert packet == {"cmd": "Bounce", "tags": ["DeathLink"], "data": {
        "time": mock_bizhawk_context.last_death_link,
        "source": "hasherwi", "cause": "hasherwi got lost in the mirror world.",
    }}


@pytest.mark.asyncio
async def test_incoming_death_link_suppresses_echo_send(mock_bizhawk_context):
    """Applying incoming DeathLink should not immediately re-send an outgoing DeathLink."""
    client = KirbyAmClient()
    client.initialize_client()
    client._death_link_enabled = True
    client._incoming_death_link_pending = True
    client._last_local_alive_state = True

    with patch.dict(data.native_ram_addresses, {"kirby_hp_native": 0x02020FE0}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', AsyncMock(return_value=True)) as mock_write:
        mock_read.side_effect = [
            _death_link_native_sample(5),
            _death_link_native_sample(0),
        ]

        await client._apply_pending_death_link(mock_bizhawk_context)
        await client._poll_and_send_local_death_link(mock_bizhawk_context)

    mock_write.assert_awaited_once()
    mock_bizhawk_context.send_msgs.assert_not_awaited()
    assert client._suppress_next_local_death_send is False


@pytest.mark.asyncio
async def test_apply_pending_death_link_already_dead_does_not_suppress(mock_bizhawk_context):
    """Receiving DeathLink while already dead should not suppress the next real local death."""
    client = KirbyAmClient()
    client.initialize_client()
    client._death_link_enabled = True
    client._incoming_death_link_pending = True

    with patch.dict(data.native_ram_addresses, {"kirby_hp_native": 0x02020FE0}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.guarded_write', AsyncMock(return_value=True)) as mock_write:
        mock_read.return_value = _death_link_native_sample(0)

        await client._apply_pending_death_link(mock_bizhawk_context)

    mock_write.assert_not_awaited()
    assert client._incoming_death_link_pending is False
    assert client._suppress_next_local_death_send is False


@pytest.mark.asyncio
async def test_deliver_items_defers_new_write_when_gated(mock_bizhawk_context):
    """Delivery gating should preserve state and avoid writing a new mailbox item."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.items_received = [
        Mock(item=3860001, player=1),
    ]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (100).to_bytes(4, 'little'),
        ]

        await client._deliver_items(mock_bizhawk_context, allow_new_writes=False)

    assert client._delivery_pending is False
    assert client._delivered_item_index == 0
    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_boss_defeat_sends_location_checks_for_set_bits(mock_bizhawk_context):
    """Boss defeat transport register with a set bit should produce a LocationChecks send."""
    client = KirbyAmClient()
    client.initialize_client()

    boss1_loc = data.locations["BOSS_DEFEAT_1"].location_id
    mock_bizhawk_context.checked_locations = set()

    with patch.dict(data.transport_ram_addresses, {"boss_defeat_flags": 0x0203B024}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        # Bit 0 set — Mustard Mountain boss defeated
        mock_read.return_value = [(0x01).to_bytes(4, 'little')]

        await client._poll_boss_defeat_locations(mock_bizhawk_context)

        mock_send.assert_awaited_once_with([
            {"cmd": "LocationChecks", "locations": [boss1_loc]}
        ])
        assert mock_logger.info.called
        assert "resending boss-defeat LocationChecks missing on server" in mock_logger.info.call_args.args[0]
        assert mock_logger.info.call_args.args[1] == [boss1_loc]


@pytest.mark.asyncio
async def test_poll_boss_defeat_skips_already_server_acknowledged(mock_bizhawk_context):
    """No LocationChecks sent when boss defeat bit is set but server already acknowledged it."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True

    boss1_loc = data.locations["BOSS_DEFEAT_1"].location_id
    mock_bizhawk_context.checked_locations = {boss1_loc}

    with patch.dict(data.transport_ram_addresses, {"boss_defeat_flags": 0x0203B024}, clear=False), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send, \
         patch_client_loggers() as mock_logger:
        mock_read.return_value = [(0x01).to_bytes(4, 'little')]

        await client._poll_boss_defeat_locations(mock_bizhawk_context)

        mock_send.assert_not_awaited()
        assert mock_logger.debug.called
        assert "dedupe suppressed boss-defeat LocationChecks" in mock_logger.debug.call_args.args[0]
        assert mock_logger.debug.call_args.args[1] == [boss1_loc]


@pytest.mark.asyncio
async def test_poll_boss_defeat_ignores_probe_rises_when_transport_bit_missing(mock_bizhawk_context):
    """Boss checks are transport-authoritative; probe rises alone must not emit checks."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.checked_locations = set()
    client._last_room_region_key = "REGION_MUSTARD_MOUNTAIN/ROOM_4_WARP"

    with patch.dict(
        data.transport_ram_addresses,
        {"boss_defeat_flags": 0x0203B024},
        clear=False,
    ), patch.dict(
        data.native_ram_addresses,
        {"boss_mirror_table_native": 0x02028C14},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        # Probe baseline then a rising edge while the client is in the Mustard boss-defeat room.
        mock_read.side_effect = [
            [bytes(32)],
            [bytes([0x01]) + bytes(31)],
            [(0x00).to_bytes(4, 'little')],
        ]

        await client._probe_boss_defeat_candidates(mock_bizhawk_context)
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)
        await client._poll_boss_defeat_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_boss_defeat_ignores_probe_rises_outside_boss_room(mock_bizhawk_context):
    """Probe rises outside boss rooms also remain transport-no-op."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.checked_locations = set()
    client._last_room_region_key = "REGION_MOONLIGHT_MANSION/ROOM_2_10"

    with patch.dict(
        data.transport_ram_addresses,
        {"boss_defeat_flags": 0x0203B024},
        clear=False,
    ), patch.dict(
        data.native_ram_addresses,
        {"boss_mirror_table_native": 0x02028C14},
        clear=False,
    ), patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        mock_read.side_effect = [
            [bytes(32)],
            [bytes([0x01]) + bytes(31)],
            [(0x00).to_bytes(4, 'little')],
        ]

        await client._probe_boss_defeat_candidates(mock_bizhawk_context)
        await client._probe_boss_defeat_candidates(mock_bizhawk_context)
        await client._poll_boss_defeat_locations(mock_bizhawk_context)

    mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_boss_defeat_skips_when_address_missing(mock_bizhawk_context):
    """When boss_defeat_flags address is not in addresses.json the method should no-op."""
    client = KirbyAmClient()
    client.initialize_client()

    transport_without_boss = {k: v for k, v in data.transport_ram_addresses.items() if k != "boss_defeat_flags"}

    with patch.dict(data.transport_ram_addresses, transport_without_boss, clear=True), \
         patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read:
        await client._poll_boss_defeat_locations(mock_bizhawk_context)
        mock_read.assert_not_awaited()


@pytest.mark.asyncio
async def test_shard_poll_does_not_trigger_boss_defeat_locations(mock_bizhawk_context):
    """Shard bitfield polling must not send boss-defeat location checks."""
    client = KirbyAmClient()
    client.initialize_client()

    mock_bizhawk_context.checked_locations = set()

    with patch.object(mock_bizhawk_context, 'send_msgs', new_callable=AsyncMock) as mock_send:
        await client._poll_locations(mock_bizhawk_context)
        mock_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_treats_counter_rollback_as_reset(mock_bizhawk_context):
    """Counter rollback after mailbox reset must not produce a false missed-events log."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    counter_addr = data.transport_ram_addresses["ability_reroll_event_counter_runtime"]
    source_addr_addr = data.transport_ram_addresses["ability_reroll_source_addr_runtime"]
    ability_id_addr = data.transport_ram_addresses["ability_reroll_ability_id_runtime"]
    source_kind_addr = data.transport_ram_addresses["ability_reroll_source_kind_runtime"]
    callsite_addr = data.transport_ram_addresses["ability_reroll_callsite_pc_runtime"]
    kirby_index_addr = data.transport_ram_addresses["ability_reroll_kirby_index_runtime"]

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(5).to_bytes(4, 'little')],
            [(0).to_bytes(4, 'little')],
            [(1).to_bytes(4, 'little')],
            [
                (0x00123456).to_bytes(4, 'little'),
                (3).to_bytes(4, 'little'),
                (2).to_bytes(4, 'little'),
                (0x0806F7A0).to_bytes(4, 'little'),
                (2).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    assert client._last_ability_reroll_event_counter == 1
    assert len(mock_read.await_args_list) == 4
    assert mock_read.await_args_list[0].args == (
        mock_bizhawk_context.bizhawk_ctx,
        [(counter_addr, 4, "System Bus")],
    )
    assert mock_read.await_args_list[1].args == (
        mock_bizhawk_context.bizhawk_ctx,
        [(counter_addr, 4, "System Bus")],
    )
    assert mock_read.await_args_list[2].args == (
        mock_bizhawk_context.bizhawk_ctx,
        [(counter_addr, 4, "System Bus")],
    )
    assert mock_read.await_args_list[3].args == (
        mock_bizhawk_context.bizhawk_ctx,
        [
            (source_addr_addr, 4, "System Bus"),
            (ability_id_addr, 4, "System Bus"),
            (source_kind_addr, 4, "System Bus"),
            (callsite_addr, 4, "System Bus"),
            (kirby_index_addr, 4, "System Bus"),
        ],
    )

    unexpected_missed_event_logs = [
        call
        for call in mock_logger.info.call_args_list
        if call.args and isinstance(call.args[0], str) and "occurred between polls" in call.args[0]
    ]
    assert unexpected_missed_event_logs == []
    mock_logger.info.assert_any_call(
        "%s swallowed a %s. Ability was rerolled to %s.",
        "Kirby P3",
        "UNKNOWN_NULL_SRC_0x00123456",
        "Burning",
        extra={"NoStream": True, "skip_gui": True},
    )
    mock_logger.info.assert_any_call(
        "KirbyAM reroll telemetry detail: kirby_index=%d, source_kind=%s(%d), callsite=0x%08X, raw_source=0x%08X.",
        2,
        "NULL_SOURCE_PTR",
        2,
        0x0806F7A0,
        0x00123456,
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_resolves_rom_domain_source_address(mock_bizhawk_context):
    """ROM-bus source addresses should resolve to canonical enemy keys in telemetry logs."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(1).to_bytes(4, 'little')],
            [(2).to_bytes(4, 'little')],
            [
                (0x08351816).to_bytes(4, 'little'),
                (3).to_bytes(4, 'little'),
                (1).to_bytes(4, 'little'),
                (0x08017BA4).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "%s swallowed a %s. Ability was rerolled to %s.",
        "Kirby P1",
        "FLAMER",
        "Burning",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_logs_statue_grants_in_shuffled_mode(mock_bizhawk_context):
    """Statue ability-grant telemetry should also log in shuffled mode."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 1}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(7).to_bytes(4, 'little')],
            [(8).to_bytes(4, 'little')],
            [
                (2).to_bytes(4, 'little'),
                (5).to_bytes(4, 'little'),
                (4).to_bytes(4, 'little'),
                (0x00000000).to_bytes(4, 'little'),
                (1).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "%s touched %s Statue. Ability grant resolved to %s.",
        "Kirby P2",
        "Ice",
        "Parasol",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_does_not_emit_unknown_detail_for_statues(mock_bizhawk_context):
    """Dedicated statue telemetry should not emit unknown-source detail logs."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(3).to_bytes(4, 'little')],
            [(4).to_bytes(4, 'little')],
            [
                (1).to_bytes(4, 'little'),
                (4).to_bytes(4, 'little'),
                (4).to_bytes(4, 'little'),
                (0x08012345).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    detail_logs = [
        call
        for call in mock_logger.info.call_args_list
        if call.args and isinstance(call.args[0], str) and "reroll telemetry detail" in call.args[0]
    ]
    assert detail_logs == []


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_logs_statue_gate_suppression_reason(mock_bizhawk_context):
    """Statue telemetry should log an explicit reason when ability gating suppresses the grant."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(5).to_bytes(4, 'little')],
            [(6).to_bytes(4, 'little')],
            [
                (3).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (4).to_bytes(4, 'little'),
                (0x08015555).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "%s statue grant for %s was suppressed by ability gating (resolved to no ability).",
        "Kirby P1",
        "Burning",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_resolves_alternate_golem_form_address(mock_bizhawk_context):
    """Alternate Golem form source addresses should resolve to the canonical GOLEM key."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(1).to_bytes(4, 'little')],
            [(2).to_bytes(4, 'little')],
            [
                (0x08351936).to_bytes(4, 'little'),
                (4).to_bytes(4, 'little'),
                (1).to_bytes(4, 'little'),
                (0x08017BA4).to_bytes(4, 'little'),
                (1).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "%s swallowed a %s. Ability was rerolled to %s.",
        "Kirby P2",
        "GOLEM",
        "Wheel",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_resolves_large_mr_frosty_ice_cube(mock_bizhawk_context):
    """Large Mr. Frosty ice-cube source addresses should resolve to the canonical spawned-object key."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(1).to_bytes(4, 'little')],
            [(2).to_bytes(4, 'little')],
            [
                (0x083525F6).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
                (1).to_bytes(4, 'little'),
                (0x08017BA4).to_bytes(4, 'little'),
                (3).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "%s swallowed a %s. Ability was rerolled to %s.",
        "Kirby P4",
        "MR_FROSTY_ICE_CUBE",
        "Normal",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_poll_enemy_ability_reroll_events_resolves_boxy_spawned_object(mock_bizhawk_context):
    """Boxy spawned-object source address should resolve to a Boxy-specific key."""
    client = KirbyAmClient()
    client.initialize_client()
    client._debug_logging_enabled = True
    mock_bizhawk_context.slot_data = {"ability_randomization_mode": 2}

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(1).to_bytes(4, 'little')],
            [(2).to_bytes(4, 'little')],
            [
                (0x083526CE).to_bytes(4, 'little'),
                (5).to_bytes(4, 'little'),
                (1).to_bytes(4, 'little'),
                (0x08017BA4).to_bytes(4, 'little'),
                (0).to_bytes(4, 'little'),
            ],
        ]

        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)
        await client._poll_enemy_ability_reroll_events(mock_bizhawk_context)

    mock_logger.info.assert_any_call(
        "%s swallowed a %s. Ability was rerolled to %s.",
        "Kirby P1",
        "BOXY_SPAWNED_OBJECT",
        "Parasol",
        extra={"NoStream": True, "skip_gui": True},
    )


@pytest.mark.asyncio
async def test_sync_enemy_copy_ability_runtime_config_revalidates_each_tick_for_unchanged_signature(mock_bizhawk_context):
    """Unchanged signatures should still be read-validated each watcher tick."""
    client = KirbyAmClient()
    client.initialize_client()

    policy = {
        "mode": 2,
        "seed": 0x0000000100000002,
        "ability_randomization_no_ability_weight": 55,
        "allowed_abilities": [],
    }
    mock_bizhawk_context.slot_data = {
        "enemy_copy_ability_policy": policy,
        "ability_gating": True,
        "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES),
    }

    mode = 2
    seed_lo = 2
    seed_hi = 1
    no_ability_weight = 55
    allowed_mask = 0
    ability_gating_enabled = True
    gated_mask = 0x03FFFFFE  # Current gate catalog.
    unlocked_mask = 0
    client._last_ability_runtime_config_signature = (
        mode,
        seed_lo,
        seed_hi,
        no_ability_weight,
        allowed_mask,
        ability_gating_enabled,
        gated_mask,
        unlocked_mask,
    )
    client._ability_runtime_config_revalidate_counter = 0

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (mode).to_bytes(4, 'little'),
            (seed_lo).to_bytes(4, 'little'),
            (seed_hi).to_bytes(4, 'little'),
            (no_ability_weight).to_bytes(4, 'little'),
            (allowed_mask).to_bytes(4, 'little'),
            (gated_mask).to_bytes(4, 'little'),
            (unlocked_mask).to_bytes(4, 'little'),
        ]

        await client._sync_enemy_copy_ability_runtime_config(mock_bizhawk_context)

    mock_read.assert_awaited_once()
    mock_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_enemy_copy_ability_runtime_config_rewrites_when_revalidation_detects_mailbox_drift(mock_bizhawk_context):
    """When signature is unchanged, periodic read-back should still rewrite drifted mailbox state."""
    client = KirbyAmClient()
    client.initialize_client()

    policy = {
        "mode": 2,
        "seed": 0x0000000100000002,
        "ability_randomization_no_ability_weight": 55,
        "allowed_abilities": [],
    }
    mock_bizhawk_context.slot_data = {
        "enemy_copy_ability_policy": policy,
        "ability_gating": True,
        "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES),
    }

    mode = 2
    seed_lo = 2
    seed_hi = 1
    no_ability_weight = 55
    allowed_mask = 0
    ability_gating_enabled = True
    gated_mask = 0x03FFFFFE  # Current gate catalog.
    unlocked_mask = 0
    client._last_ability_runtime_config_signature = (
        mode,
        seed_lo,
        seed_hi,
        no_ability_weight,
        allowed_mask,
        ability_gating_enabled,
        gated_mask,
        unlocked_mask,
    )
    client._ability_runtime_config_revalidate_counter = 999

    with patch('worlds.kirbyam.client.bizhawk.read', new_callable=AsyncMock) as mock_read, \
         patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as mock_write:
        mock_read.return_value = [
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
            (0).to_bytes(4, 'little'),
        ]

        await client._sync_enemy_copy_ability_runtime_config(mock_bizhawk_context)

    mode_addr = data.transport_ram_addresses["ability_randomization_mode_runtime"]
    seed_lo_addr = data.transport_ram_addresses["ability_randomization_seed_lo_runtime"]
    seed_hi_addr = data.transport_ram_addresses["ability_randomization_seed_hi_runtime"]
    weight_addr = data.transport_ram_addresses["ability_randomization_no_ability_weight_runtime"]
    mask_addr = data.transport_ram_addresses["ability_randomization_allowed_mask_runtime"]
    gate_addr = data.transport_ram_addresses["ability_gate_mask_runtime"]
    unlock_addr = data.transport_ram_addresses["ability_unlock_mask_runtime"]
    rng_state_addr = data.transport_ram_addresses["ability_randomization_rng_state_runtime"]

    mock_read.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [
            (mode_addr, 4, "System Bus"),
            (seed_lo_addr, 4, "System Bus"),
            (seed_hi_addr, 4, "System Bus"),
            (weight_addr, 4, "System Bus"),
            (mask_addr, 4, "System Bus"),
            (gate_addr, 4, "System Bus"),
            (unlock_addr, 4, "System Bus"),
        ],
    )
    mock_write.assert_awaited_once_with(
        mock_bizhawk_context.bizhawk_ctx,
        [
            (mode_addr, (mode).to_bytes(4, "little"), "System Bus"),
            (seed_lo_addr, (seed_lo).to_bytes(4, "little"), "System Bus"),
            (seed_hi_addr, (seed_hi).to_bytes(4, "little"), "System Bus"),
            (weight_addr, (no_ability_weight).to_bytes(4, "little"), "System Bus"),
            (mask_addr, (allowed_mask).to_bytes(4, "little"), "System Bus"),
            (gate_addr, (gated_mask).to_bytes(4, "little"), "System Bus"),
            (unlock_addr, (unlocked_mask).to_bytes(4, "little"), "System Bus"),
            (rng_state_addr, (0).to_bytes(4, "little"), "System Bus"),
        ],
    )


def test_vitality_chest_locations_defined_in_regions():
    """Regression test: all VITALITY_CHEST locations must be registered in their regions.

    Issue #428 occurred because vitality chest locations were defined in locations.json
    but not referenced in areas.json. This test prevents that regression from silently
    recurring during future region edits.
    """
    # Derive vitality chest keys from locations data to keep this test future-proof.
    location_category_enum = getattr(data, "LocationCategory", None)
    vitality_category = getattr(location_category_enum, "VITALITY_CHEST", None) if location_category_enum else None
    vitality_chest_keys = {
        key
        for key, loc in data.locations.items()
        if key.startswith("VITALITY_CHEST_")
        or (vitality_category is not None and getattr(loc, "category", None) == vitality_category)
    }

    # Verify vitality chests were found (derivation logic sanity check).
    assert vitality_chest_keys, "No VITALITY_CHEST locations found in locations.json"

    # Verify each vitality chest is registered in a region.
    all_region_locations = set()
    for region_data in data.regions.values():
        all_region_locations.update(region_data.locations)

    for key in vitality_chest_keys:
        assert key in all_region_locations, \
            f"VITALITY_CHEST location '{key}' defined in locations.json but not registered in any region in areas.json"


def test_hub_switch_locations_defined_in_regions():
    """Regression test: all HUB_SWITCH locations must be registered in their regions."""
    location_category_enum = getattr(data, "LocationCategory", None)
    hub_switch_category = getattr(location_category_enum, "HUB_SWITCH", None) if location_category_enum else None
    hub_switch_keys = {
        key
        for key, loc in data.locations.items()
        if key.startswith("HUB_SWITCH_")
        or (hub_switch_category is not None and getattr(loc, "category", None) == hub_switch_category)
    }

    assert hub_switch_keys, "No HUB_SWITCH locations found in locations.json"

    all_region_locations = set()
    for region_data in data.regions.values():
        all_region_locations.update(region_data.locations)

    for key in hub_switch_keys:
        assert key in all_region_locations, \
            f"HUB_SWITCH location '{key}' defined in locations.json but not registered in any region in areas.json"


def test_minor_chest_locations_defined_in_regions_when_present():
    """All MINOR_CHEST locations (when enabled) must be registered in some data/regions entry."""
    minor_chest_keys = {
        key
        for key, loc in data.locations.items()
        if key.startswith("MINOR_CHEST_")
        or (getattr(loc, "category", None) == LocationCategory.MINOR_CHEST)
    }

    if not minor_chest_keys:
        return

    all_region_locations = set()
    for region_data in data.regions.values():
        all_region_locations.update(region_data.locations)

    for key in minor_chest_keys:
        assert key in all_region_locations, \
            f"MINOR_CHEST location '{key}' defined in locations.json but not registered in any data/regions/*.json entry"

    physical_minor_chests = {
        key: loc for key, loc in data.locations.items()
        if loc.category == LocationCategory.MINOR_CHEST and loc.source_rom_offset is not None
    }
    room_topology = load_json_data("regions/rooms.json")
    assert len(physical_minor_chests) == 65
    for key, loc in physical_minor_chests.items():
        if "__LOGIC__" in loc.parent_region:
            room_name, logical_key = loc.parent_region.split("__LOGIC__", 1)
            assert key in room_topology[room_name]["logical_subregions"][logical_key].get("locations", []), \
                f"Physical small chest '{key}' is missing from its logical room topology entry"
        else:
            assert key in room_topology[loc.parent_region]["locations"], \
                f"Physical small chest '{key}' is missing from its room topology entry"


def test_minor_chest_locations_have_unique_bit_indices_when_present():
    """Non-report MINOR_CHEST locations must not reuse native bit indices."""
    minor_chest_with_bits = [
        loc for loc in data.locations.values()
        if getattr(loc, "category", None) == LocationCategory.MINOR_CHEST
        and getattr(loc, "bit_index", None) is not None
        and not _is_exact_minor_chest_location(loc)
    ]
    if not minor_chest_with_bits:
        return

    bit_indices = [loc.bit_index for loc in minor_chest_with_bits if loc.bit_index is not None]
    assert len(bit_indices) == len(set(bit_indices)), (
        "MINOR_CHEST locations must use unique bit_index values to avoid duplicate AP checks: "
        f"{bit_indices}"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("counter", [1, 9])
async def test_minor_chest_reset_recovers_retained_sources_until_ack(mock_bizhawk_context, counter):
    client = KirbyAmClient()
    client.initialize_client()
    client._last_minor_chest_event_counter = counter + 4
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    ctx = mock_bizhawk_context
    # Repeated exact sources also exercise a reset window larger than the ring.
    ring = _minor_chest_event_ring(*([0x08000000 + target.source_rom_offset] * 8))
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as read:
        read.return_value = [counter.to_bytes(4, "little"), ring]
        await client._poll_minor_chest_locations(ctx)
        await client._poll_minor_chest_locations(ctx)
        assert ctx.send_msgs.await_count == 2
        ctx.send_msgs.assert_awaited_with([{"cmd": "LocationChecks", "locations": [target.location_id]}])
        ctx.checked_locations.add(target.location_id)
        await client._poll_minor_chest_locations(ctx)
        assert ctx.send_msgs.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["unlock", "reconnect", "ownership_drift", "seed"])
async def test_completely_random_ability_rng_resets_only_for_roll_policy(mock_bizhawk_context, change):
    client = KirbyAmClient()
    client.initialize_client()
    ctx = mock_bizhawk_context
    ctx.slot_data = {"ability_gating": True, "enemy_copy_ability_policy": {
        "mode": 2, "seed": 123, "ability_randomization_no_ability_weight": 0,
        "allowed_abilities": ["Sword", "Fire"],
    }}
    ctx.items_received = []
    memory = {}
    writes = []

    def addr(key):
        return data.transport_ram_addresses[key]

    async def read(_ctx, reqs):
        return [memory.get(address, bytes(length)) for address, length, _ in reqs]

    async def write(_ctx, reqs):
        for address, value, _ in reqs:
            memory[address] = value
            writes.append(address)

    with patch("worlds.kirbyam.client.bizhawk.read", side_effect=read), \
         patch("worlds.kirbyam.client.bizhawk.write", side_effect=write):
        await client._sync_enemy_copy_ability_runtime_config(ctx)
        rng = addr("ability_randomization_rng_state_runtime")
        memory[rng] = (0x12345678).to_bytes(4, "little")
        writes.clear()
        if change == "unlock":
            item = next(entry for entry in data.items.values() if entry.label == "Sword Ability")
            ctx.items_received.append(NetworkItem(item.item_id, -2, 0))
        elif change == "reconnect":
            client._last_ability_runtime_config_signature = None
        elif change == "ownership_drift":
            memory[addr("ability_unlock_mask_runtime")] = b"\xff" * 4
            client._ability_runtime_config_revalidate_counter = 999
        else:
            ctx.slot_data["enemy_copy_ability_policy"]["seed"] = 124

        await client._sync_enemy_copy_ability_runtime_config(ctx)
        assert (rng in writes) is (change == "seed")
        assert memory[rng] == (bytes(4) if change == "seed" else (0x12345678).to_bytes(4, "little"))
        if change == "reconnect":
            assert not writes
        if change in {"unlock", "ownership_drift"}:
            unlock = addr("ability_unlock_mask_runtime")
            assert unlock in writes and bool(int.from_bytes(memory[unlock], "little")) == (change == "unlock")
