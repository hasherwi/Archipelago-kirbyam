"""Health option, pool, and client contracts for issue #778."""

from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from ..client import KirbyAmClient, _CHALLENGE_RUNTIME_CONFIG_REVALIDATE_TICKS
from ..vitality import resolve_vitality_plan
from ..health import HealthRange, reconcile_health, resolve_health_range
from ..options import KirbyAmOptions, MaximumHealth, MinimumHealth, OPTION_GROUPS, RandomizeShards
from .test_item_pool import _build_world_for_create_items, _vitality_item_codes


VALID_RANGES = [
    (minimum, maximum)
    for minimum in range(1, 11)
    for maximum in range(minimum, 11)
]


def test_health_option_defaults_and_registration() -> None:
    assert (MinimumHealth.default, MaximumHealth.default) == (6, 10)
    assert resolve_health_range() == HealthRange(6, 10)
    for name, option in (("minimum_health", MinimumHealth), ("maximum_health", MaximumHealth)):
        assert KirbyAmOptions.type_hints[name] is option
        assert option.range_start == 1
        assert option.range_end == 10
        assert option.from_any(1).value == 1
        assert option.from_any(10).value == 10
        assert any(option in group.options for group in OPTION_GROUPS)
        for invalid in (0, 11):
            with pytest.raises(Exception):
                option.from_any(invalid)


@pytest.mark.parametrize("minimum,maximum,message", [
    (0, 4, "within 1..10"), (7, 11, "within 1..10"),
    (8, 7, "at least minimum_health"),
    ("6", 10, "whole numbers"), (True, 4, "whole numbers"),
])
def test_invalid_health_ranges_are_rejected(minimum, maximum, message) -> None:
    with pytest.raises(ValueError, match=message):
        resolve_health_range(minimum, maximum)


@pytest.mark.parametrize("shards", [RandomizeShards.option_vanilla, RandomizeShards.option_completely_random])
@pytest.mark.parametrize("minimum,maximum", VALID_RANGES)
def test_custom_health_pool_contains_exact_unique_counter_prefix(shards, minimum, maximum) -> None:
    world, locations = _build_world_for_create_items(shards, enable_traps=1)
    world.options.minimum_health = SimpleNamespace(value=minimum)
    world.options.maximum_health = SimpleNamespace(value=maximum)
    world.create_items()

    all_counter_codes = _vitality_item_codes()
    expected = Counter({code: 1 for code in sorted(all_counter_codes)[:maximum - minimum]})
    actual = Counter(item.code for item in world.multiworld.itempool if item.code in all_counter_codes)
    assert actual == expected
    assert len(world.multiworld.itempool) == sum(location.item is None for location in locations)
    assert len(all_counter_codes) == 9  # Each upgrade has a unique identity.


def test_custom_one_hp_filters_healing_and_health_traps() -> None:
    world, _ = _build_world_for_create_items(RandomizeShards.option_completely_random)
    world.options.minimum_health = SimpleNamespace(value=1)
    world.options.maximum_health = SimpleNamespace(value=1)
    assert not {"Small Food", "Energy Drink", "Hunk of Meat", "Max Tomato"}.intersection(world._active_filler_pool())
    assert "Health Down Trap" not in world._active_trap_pool()
    world.options.minimum_health.value = 6
    world.options.maximum_health.value = 6
    assert "Small Food" in world._active_filler_pool()
    assert "Health Down Trap" in world._active_trap_pool()


@pytest.mark.parametrize("minimum,maximum,vitality,hp,max_hp,expected", [
    (3, 5, 0, 6, 6, (0, 3, 3)),  # Start lower.
    (8, 10, 0, 6, 6, (0, 8, 8)),  # Start higher / native full-health respawn.
    (8, 10, 0, 4, 6, (0, 6, 8)),  # Preserve two points of damage when raising cap.
    (8, 10, 0, 6, 8, (0, 6, 8)),  # Repeated polls cannot heal.
    (8, 10, 1, 7, 7, (1, 9, 9)),  # Native vitality full heal uses a six-HP base.
    (3, 5, 1, 7, 7, (1, 4, 4)),
    (3, 5, 99, 10, 10, (2, 5, 5)),  # Clamp leaked/native excess counters.
    (1, 1, 4, 1, 1, (0, 1, 1)),
    (8, 10, 0, 0, 6, (0, 0, 8)),  # Do not revive.
    (8, 10, 0, -1, 6, (0, -1, 8)),
    (8, 10, 0, -128, 6, (0, -128, 8)),
    (8, 10, 0, 4, 0, (0, 4, 8)),  # Invalid native capacity is not an excuse to heal.
])
def test_health_reconciliation(minimum, maximum, vitality, hp, max_hp, expected) -> None:
    assert reconcile_health(resolve_health_range(minimum, maximum), vitality, hp, max_hp) == expected


@pytest.mark.asyncio
@patch.object(KirbyAmClient, "_health_protocol_ready", new=AsyncMock(return_value=True))
async def test_client_guards_health_snapshot_and_retries_changed_state(mock_bizhawk_context) -> None:
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data.update(minimum_health=8, maximum_health=10)
    initial = [b"\0\0", b"\x06", b"\x06"]
    dead = [b"\0\0", b"\0", b"\x06"]
    responses = [initial, dead]
    with patch("worlds.kirbyam.client.bizhawk.read", AsyncMock(side_effect=responses)), \
         patch("worlds.kirbyam.client.bizhawk.guarded_write", AsyncMock(side_effect=[False, True])) as write:
        await client._enforce_health_range(mock_bizhawk_context)
        await client._enforce_health_range(mock_bizhawk_context)
    first = write.await_args_list[0]
    assert first.args[1] == [(0x02020FE1, b"\x08", "System Bus"), (0x02020FE0, b"\x08", "System Bus")]
    assert first.args[2] == [
        (0x02038980, initial[0], "System Bus"),
        (0x02020FE0, initial[1], "System Bus"),
        (0x02020FE1, initial[2], "System Bus"),
    ]
    assert write.await_args_list[1].args[1] == [(0x02020FE1, b"\x08", "System Bus")]


@pytest.mark.asyncio
@pytest.mark.parametrize("slot_data", [
    {}, {"minimum_health": 6, "maximum_health": 10},
    {"minimum_health": 1, "maximum_health": 10},
    {"minimum_health": None, "maximum_health": 10},
])
async def test_client_does_not_touch_no_protocol_or_invalid_ranges(mock_bizhawk_context, slot_data) -> None:
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data = slot_data
    with patch("worlds.kirbyam.client.bizhawk.read", AsyncMock(return_value=[bytes(12)])) as read, \
         patch("worlds.kirbyam.client.bizhawk.guarded_write", AsyncMock()) as write:
        await client._enforce_health_range(mock_bizhawk_context)
    read.assert_not_awaited()  # Missing protocol metadata fails before connector I/O.
    write.assert_not_awaited()


# PR smoke crosses both extrema, equal/no-upgrade and varying ranges, and
# the default. The exhaustive run restores all 55 pairs at the same entry point.
_ARCHIVE_SMOKE_RANGES = ((1, 1), (1, 10), (2, 3), (3, 5), (6, 6), (6, 10), (9, 10), (10, 10))


def pytest_generate_tests(metafunc):
    if "health_yaml_range" in metafunc.fixturenames:
        ranges = VALID_RANGES if metafunc.config.getoption("--kirby-exhaustive") else _ARCHIVE_SMOKE_RANGES
        metafunc.parametrize("health_yaml_range", ranges, ids=[f"{low}-{high}" for low, high in ranges])


def test_custom_health_yaml_generates_patch_and_slot_data(tmp_path: Path, health_yaml_range) -> None:
    minimum, maximum = health_yaml_range
    import zipfile
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    player_file = tmp_path / "health.yaml"
    player_file.write_text(
        "name: Health Test\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        f"  minimum_health: {minimum}\n  maximum_health: {maximum}\n",
        encoding="utf-8",
    )
    archive = generate_archive_from_fixture(player_file, tmp_path / "output", seed=778)
    decoded = load_multidata_from_archive(archive)
    slot_data = decoded["slot_data"][1]
    expected_range = resolve_health_range(minimum, maximum)
    assert slot_data["minimum_health"] == expected_range.minimum
    assert slot_data["maximum_health"] == expected_range.maximum
    assert "one_hit_mode" not in slot_data
    expected_count = expected_range.vitality_count
    item_codes = [item[0] for item in decoded["locations"][1].values()]
    assert sum(code in _vitality_item_codes() for code in item_codes) == expected_count
    with zipfile.ZipFile(archive) as generated:
        assert any(name.endswith(".apkirbyam") for name in generated.namelist())


@pytest.mark.parametrize("minimum,maximum", [(8, 3)])
def test_invalid_health_pair_fails_early_before_generation(minimum: int, maximum: int, caplog) -> None:
    import json
    import logging

    from Options import OptionError
    from ..generation_logging import GENERATION_DIAGNOSTIC

    caplog.set_level(logging.INFO, logger="Kirby & The Amazing Mirror")
    world, _ = _build_world_for_create_items(RandomizeShards.option_completely_random)
    world.options.minimum_health = SimpleNamespace(value=minimum)
    world.options.maximum_health = SimpleNamespace(value=maximum)
    # A canonical Phone profile lets this fixture reach the health-range guard.
    for name, value in {"ability_randomization_mode": 0, "ability_gating": 1,
                        "goal": 0, "ability_randomization_no_ability_weight": 0,
                        "room_sanity": 0, "enemy_health_multiplier": 100}.items():
        setattr(world.options, name, SimpleNamespace(value=value))
    with pytest.raises(OptionError, match="maximum_health"):
        world.generate_early()
    assert world.multiworld.itempool == []
    (diagnostic,) = [record.message for record in caplog.records if record.message.startswith(GENERATION_DIAGNOSTIC)]
    report = json.loads(diagnostic.removeprefix(GENERATION_DIAGNOSTIC))
    assert (report["kind"], report["stage"]) == ("invalid_settings", "option_validation")
    assert (report["profile"]["minimum_health"], report["profile"]["maximum_health"]) == (minimum, maximum)


@pytest.mark.asyncio
@pytest.mark.parametrize('minimum,maximum', [(1, 1), (1, 10), (6, 6), (6, 10), (10, 10)])
async def test_new_health_bounds_drive_native_trap_policy(mock_bizhawk_context, minimum, maximum):
    ctx = mock_bizhawk_context
    ctx.slot_data = {'minimum_health': minimum, 'maximum_health': maximum, 'no_extra_lives': False}
    client = KirbyAmClient()
    client.initialize_client()
    memory = {}

    async def write(_ctx, requests):
        for address, value, _domain in requests:
            memory[address] = value

    async def read(_ctx, requests):
        return [memory.get(address, bytes(size)) for address, size, _domain in requests]

    with patch('worlds.kirbyam.client.bizhawk.write', side_effect=write), \
         patch('worlds.kirbyam.client.bizhawk.read', side_effect=read):
        for _ in range(2):
            # Native cold boot initializes both config words to the sentinel.
            for key in ('one_hit_mode_runtime', 'no_extra_lives_runtime'):
                memory[client._transport_addr(key)] = b'\xff' * 4
            for _tick in range(_CHALLENGE_RUNTIME_CONFIG_REVALIDATE_TICKS):
                await client._sync_challenge_runtime_config(ctx)
            assert int.from_bytes(memory[client._transport_addr('one_hit_mode_runtime')], 'little') == (minimum == 1)
    assert resolve_vitality_plan(minimum, maximum).count == maximum - minimum


@pytest.mark.asyncio
async def test_invalid_canonical_bounds_do_not_write_trap_policy(mock_bizhawk_context):
    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.slot_data = {'minimum_health': 8, 'maximum_health': 3}
    with patch('worlds.kirbyam.client.bizhawk.write', new_callable=AsyncMock) as write:
        await client._sync_challenge_runtime_config(mock_bizhawk_context)
    write.assert_not_awaited()
