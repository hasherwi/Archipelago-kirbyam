"""Tests for StartingKirbyColor dynamic hit and death modes (#1178)."""

from __future__ import annotations

import json
from random import Random
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest

from Fill import distribute_items_restrictive
from test.general import gen_steps, setup_multiworld
import worlds._bizhawk as bizhawk
from worlds.AutoWorld import call_all
from worlds.Files import APTokenTypes

from .. import KirbyAmWorld
from ..colors import (
    COLOR_CONFIG_MAGIC,
    STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    load_kirby_colors,
)
from ..data import data
from ..options import KirbyAmOptions, StartingKirbyColor
from ..rom import STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET, write_tokens
from ..tracker import validate_tracker_data
from .test_rom_tokens import _DummyPatch, _make_world


def _setup_trigger_client(
    mock_bizhawk_context: Any,
    *,
    starting_color: int = 7,
    per_room: bool = False,
    on_hit: bool = False,
    on_death: bool = False,
) -> Any:
    """Create an initialized KirbyAmClient configured for hit/death color trigger tests."""
    from ..client import KirbyAmClient

    client = KirbyAmClient()
    client.initialize_client()
    client._curated_color_rom_confirmed = True
    client._room_transition_color_rng = Random(1178)
    client._starting_kirby_color_synced_id = starting_color
    mock_bizhawk_context.slot_data = {
        "debug": {"logging": False},
        "kirby_color_catalog_version": 4,
        "starting_kirby_color": starting_color,
        "starting_kirby_color_name": "Sapphire",
        "starting_kirby_color_randomize_on_room_transition": per_room,
        "starting_kirby_color_randomize_on_hit": on_hit,
        "starting_kirby_color_randomize_on_death": on_death,
    }
    return client


def test_dynamic_color_modes_live_on_starting_kirby_color_without_separate_toggles() -> None:
    """random_color_per_hit and random_color_per_death are mutually exclusive StartingKirbyColor values."""
    assert StartingKirbyColor.options["random_color_per_room"] == STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION
    assert StartingKirbyColor.options["random_color_per_hit"] == STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION
    assert StartingKirbyColor.options["random_color_per_death"] == STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION
    assert "random_color" not in StartingKirbyColor.options

    assert "random_kirby_color_on_hit" not in KirbyAmOptions.__annotations__
    assert "random_kirby_color_on_death" not in KirbyAmOptions.__annotations__
    assert "random_kirby_color_on_hit" not in KirbyAmOptions.type_hints
    assert "random_kirby_color_on_death" not in KirbyAmOptions.type_hints

    assert StartingKirbyColor.from_text("random_color_per_hit").value == STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION
    assert StartingKirbyColor.from_text("random_color_per_death").value == STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION


def test_rom_color_config_sets_dynamic_bit_for_per_hit_and_per_death_modes() -> None:
    """ROM initial color word sets dynamic bit 0x100 when StartingKirbyColor uses hit or death mode."""
    world_fixed = _make_world(0)
    patch_fixed = _DummyPatch()
    write_tokens(cast(Any, world_fixed), cast(Any, patch_fixed))
    color_tokens_fixed = [
        payload for _, off, payload in patch_fixed.token_writes
        if off == STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET
    ]
    assert color_tokens_fixed == [(COLOR_CONFIG_MAGIC | 0).to_bytes(4, "little")]

    for option_key, option_value, expected_flags in (
        ("random_color_per_hit", STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION, (False, True, False)),
        ("random_color_per_death", STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION, (False, False, True)),
    ):
        world_dyn = KirbyAmWorld.__new__(KirbyAmWorld)
        world_dyn.random = Random(1178)
        stub_base = _make_world(0)
        world_dyn.auth = stub_base.auth
        world_dyn.options = cast(Any, SimpleNamespace(
            **vars(stub_base.options),
            starting_kirby_color=SimpleNamespace(current_key=option_key, value=option_value),
            retain_ability_on_hit=SimpleNamespace(value=0),
        ))
        world_dyn._enemy_copy_ability_policy = stub_base._enemy_copy_ability_policy
        world_dyn._health_range = stub_base._health_range
        world_dyn._resolved_configured_area_boss_goal_key = "BOSS_DEFEAT_3"

        assert (
            world_dyn._starting_kirby_color_randomize_on_room_transition_enabled(),
            world_dyn._starting_kirby_color_randomize_on_hit_enabled(),
            world_dyn._starting_kirby_color_randomize_on_death_enabled(),
        ) == expected_flags
        assert world_dyn._dynamic_kirby_color_enabled() is True

        resolved_color_id, _ = world_dyn._get_resolved_starting_kirby_color()
        patch_dyn = _DummyPatch()
        write_tokens(world_dyn, cast(Any, patch_dyn))
        color_tokens_dyn = [
            (tt, payload) for tt, off, payload in patch_dyn.token_writes
            if off == STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET
        ]
        assert color_tokens_dyn == [
            (APTokenTypes.WRITE, (COLOR_CONFIG_MAGIC | 0x100 | resolved_color_id).to_bytes(4, "little"))
        ]


@pytest.mark.asyncio
async def test_on_hit_rerolls_once_per_damage_event_without_iframe_repeat(
    mock_bizhawk_context: Any,
) -> None:
    """On-hit trigger establishes a clean baseline and rerolls once per non-lethal HP drop."""
    client = _setup_trigger_client(mock_bizhawk_context, starting_color=7, on_hit=True)
    supported_ids = {c.color_id for c in load_kirby_colors()}

    # Tick sequence of Kirby HP:
    # 6 (baseline) -> 5 (hit!) -> 5 (iframes/contact) -> 6 (heal) -> 4 (2-HP/trap hit!) -> 0 (lethal)
    hp_reads = [[bytes([hp])] for hp in (6, 5, 5, 6, 4, 0)]

    with (
        patch.dict(
            data.native_ram_addresses,
            {"kirby_hp_native": 0x02020FE0},
            clear=False,
        ),
        patch.dict(
            data.transport_ram_addresses,
            {
                "starting_kirby_color_id": 0x0203B050,
                "starting_kirby_color_applied": 0x0203B0B8,
            },
            clear=False,
        ),
        patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock, side_effect=hp_reads),
        patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write,
    ):
        for _ in hp_reads:
            await client._poll_kirby_color_damage_and_respawn_triggers(mock_bizhawk_context)

    assert mock_write.await_count == 2
    first_color = int.from_bytes(mock_write.await_args_list[0].args[1][0][1], "little")
    second_color = int.from_bytes(mock_write.await_args_list[1].args[1][0][1], "little")
    assert first_color in supported_ids and first_color != 7
    assert second_color in supported_ids and second_color != first_color
    assert mock_write.await_args_list[0].args[1][1] == (0x0203B0B8, (0).to_bytes(4, "little"), "System Bus")
    assert client._color_trigger_was_dead is True


@pytest.mark.asyncio
async def test_on_death_rerolls_once_on_respawn_after_death(
    mock_bizhawk_context: Any,
) -> None:
    """On-death trigger arms while dead (HP<=0) and rerolls once on first alive respawn tick."""
    client = _setup_trigger_client(mock_bizhawk_context, starting_color=3, on_death=True)
    supported_ids = {c.color_id for c in load_kirby_colors()}

    # Alive 6 -> take non-lethal hit to 4 (must NOT trigger when only on_death) -> dead 0 -> dead 0 -> respawn 6 -> 6
    hp_reads = [[bytes([hp])] for hp in (6, 4, 0, 0, 6, 6)]

    with (
        patch.dict(
            data.native_ram_addresses,
            {"kirby_hp_native": 0x02020FE0},
            clear=False,
        ),
        patch.dict(
            data.transport_ram_addresses,
            {
                "starting_kirby_color_id": 0x0203B050,
                "starting_kirby_color_applied": 0x0203B0B8,
            },
            clear=False,
        ),
        patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock, side_effect=hp_reads),
        patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write,
    ):
        for _ in hp_reads:
            await client._poll_kirby_color_damage_and_respawn_triggers(mock_bizhawk_context)

    assert mock_write.await_count == 1
    respawn_color = int.from_bytes(mock_write.await_args_list[0].args[1][0][1], "little")
    assert respawn_color in supported_ids and respawn_color != 3
    assert client._color_trigger_was_dead is False
    assert client._color_trigger_prev_hp == 6


@pytest.mark.asyncio
async def test_dynamic_color_sync_preserves_live_rerolled_color_for_hit_and_death_modes(
    mock_bizhawk_context: Any,
) -> None:
    """Reconnect/revalidate sync keeps the live rerolled color when per-hit or per-death mode is active."""
    for on_hit, on_death in ((True, False), (False, True)):
        client = _setup_trigger_client(
            mock_bizhawk_context,
            starting_color=7,
            per_room=False,
            on_hit=on_hit,
            on_death=on_death,
        )
        client._starting_kirby_color_synced_id = None
        with (
            patch.dict(
                data.transport_ram_addresses,
                {"starting_kirby_color_id": 0x0203B050},
                clear=False,
            ),
            patch(
                "worlds.kirbyam.client.bizhawk.read",
                new_callable=AsyncMock,
                side_effect=[[(22).to_bytes(4, "little")]],
            ),
            patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write,
        ):
            await client._sync_starting_kirby_color_runtime_config(mock_bizhawk_context)

        assert mock_write.await_count == 0
        assert client._starting_kirby_color_synced_id == 22


@pytest.mark.asyncio
async def test_write_failure_retries_respawn_trigger_on_next_tick(
    mock_bizhawk_context: Any,
) -> None:
    """Transient BizHawk write failure retains pending respawn trigger until write succeeds."""
    client = _setup_trigger_client(mock_bizhawk_context, starting_color=5, on_death=True)
    client._color_trigger_was_dead = True

    with (
        patch.dict(
            data.native_ram_addresses,
            {"kirby_hp_native": 0x02020FE0},
            clear=False,
        ),
        patch.dict(
            data.transport_ram_addresses,
            {
                "starting_kirby_color_id": 0x0203B050,
                "starting_kirby_color_applied": 0x0203B0B8,
            },
            clear=False,
        ),
        patch(
            "worlds.kirbyam.client.bizhawk.read",
            new_callable=AsyncMock,
            side_effect=[[bytes([6])], [bytes([6])]],
        ),
        patch(
            "worlds.kirbyam.client.bizhawk.write",
            new_callable=AsyncMock,
            side_effect=[bizhawk.RequestFailedError("transient"), None],
        ) as mock_write,
    ):
        await client._poll_kirby_color_damage_and_respawn_triggers(mock_bizhawk_context)
        assert client._color_trigger_was_dead is True
        await client._poll_kirby_color_damage_and_respawn_triggers(mock_bizhawk_context)
        assert client._color_trigger_was_dead is False
        assert mock_write.await_count == 2


@pytest.mark.asyncio
async def test_enforce_health_range_clamp_updates_color_trigger_baseline(
    mock_bizhawk_context: Any,
) -> None:
    """Clamping HP down to maximum_health does not cause a false on-hit color reroll."""
    client = _setup_trigger_client(mock_bizhawk_context, starting_color=4, on_hit=True)
    client._health_rom_auth = True
    mock_bizhawk_context.slot_data["minimum_health"] = 4
    mock_bizhawk_context.slot_data["maximum_health"] = 4

    with (
        patch.object(client, "_health_protocol_ready", new=AsyncMock(return_value=True)),
        patch.dict(
            data.native_ram_addresses,
            {
                "kirby_vitality_counter_native": 0x02038980,
                "kirby_hp_native": 0x02020FE0,
                "kirby_max_hp_native": 0x02020FE1,
            },
            clear=False,
        ),
        patch.dict(
            data.transport_ram_addresses,
            {
                "starting_kirby_color_id": 0x0203B050,
                "starting_kirby_color_applied": 0x0203B0B8,
            },
            clear=False,
        ),
        patch(
            "worlds.kirbyam.client.bizhawk.read",
            new_callable=AsyncMock,
            side_effect=[
                [(0).to_bytes(2, "little"), bytes([6]), bytes([6])],
                [bytes([4])],
            ],
        ),
        patch("worlds.kirbyam.client.bizhawk.guarded_write", new_callable=AsyncMock, return_value=True),
        patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write,
    ):
        await client._enforce_health_range(mock_bizhawk_context)
        assert client._color_trigger_prev_hp == 4
        await client._poll_kirby_color_damage_and_respawn_triggers(mock_bizhawk_context)

    assert mock_write.await_count == 0


@pytest.mark.parametrize(
    ("option_value", "expected_flags"),
    [
        (STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION, (False, True, False)),
        (STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION, (False, False, True)),
    ],
)
def test_color_trigger_universal_tracker_roundtrip(
    option_value: int,
    expected_flags: tuple[bool, bool, bool],
) -> None:
    """Universal Tracker validates and restores random_color_per_hit and random_color_per_death."""
    mw = setup_multiworld(
        KirbyAmWorld,
        seed=117801 + option_value,
        options={"starting_kirby_color": option_value},
    )
    distribute_items_restrictive(mw)
    call_all(mw, "post_fill")
    slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    assert (
        slot["starting_kirby_color_randomize_on_room_transition"],
        slot["starting_kirby_color_randomize_on_hit"],
        slot["starting_kirby_color_randomize_on_death"],
    ) == expected_flags

    validated = validate_tracker_data(slot)
    assert validated["options"]["starting_kirby_color"] == option_value

    rebuilt: Any = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    rebuilt.generation_is_fake = True
    for step in gen_steps:
        call_all(rebuilt, step)
    restored = cast(KirbyAmWorld, rebuilt.worlds[1])
    assert restored.options.starting_kirby_color.value == option_value
