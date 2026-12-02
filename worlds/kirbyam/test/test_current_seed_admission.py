"""Live connection rejects obsolete Kirby slots before emulator I/O."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from test.general import setup_multiworld
from worlds._bizhawk.context import BizHawkClientContext

from .. import KirbyAmWorld
from ..client import KirbyAmClient, _REGENERATE_SEED_MESSAGE, _current_seed_slot
from ..options import Goal
from ..tracker import SEED_PROTOCOL_VERSIONS, validate_tracker_data


@pytest.fixture
def generated_slot():
    world = setup_multiworld(
        KirbyAmWorld, seed=1170,
        steps=("generate_early", "create_regions", "create_items", "set_rules"),
        options={"goal": Goal.option_full_completion},
    ).worlds[1]
    return world.fill_slot_data()


@pytest.mark.parametrize(("field", "legacy_value"), [
    ("area_keys", None),
    ("starting_area_key_bitfield", None),
    ("health_protocol_version", 1),
    ("minimum_health", None),
    ("goal_game_protocol_version", 2),
    ("goal_game_protocol_version", None),
    ("hub_connection_protocol_version", None),
    ("physical_check_save_version", 1),
    ("phone_protocol_version", None),
    ("copy_ability_room_protocol_version", 1),
    ("copy_ability_room_protocol_version", None),
    ("shared_save_protocol_version", 0),
    ("goal", 3),
    ("enemy_copy_ability_policy", None),
    ("phone_protocol_version", True),
])
def test_current_generated_slot_admission_rejects_downgraded_contract(generated_slot, field, legacy_value):
    assert _current_seed_slot(generated_slot)
    old_slot = {**generated_slot, field: legacy_value}
    if legacy_value is None:
        del old_slot[field]
    assert not _current_seed_slot(old_slot)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_generated_seed_options_and_policy_bind_in_both_consumers(mode):
    world = setup_multiworld(
        KirbyAmWorld, seed=1170,
        steps=("generate_early", "create_regions", "create_items", "set_rules"),
        options={"ability_randomization_mode": mode, "advanced_logic": 1},
    ).worlds[1]
    slot = world.fill_slot_data()
    assert {key: slot[key] for key in SEED_PROTOCOL_VERSIONS} == SEED_PROTOCOL_VERSIONS
    assert slot["enemy_copy_ability_policy"]["mode"] == mode
    assert _current_seed_slot(slot)
    assert validate_tracker_data(slot) is slot["tracker"]


@pytest.mark.parametrize(("field", "replacement"), [
    ("mode", 2),
    ("mode", True),
    ("mode", None),
    ("ability_randomization_boss_spawns", False),
    ("ability_randomization_minibosses", False),
    ("ability_randomization_passive_enemies", False),
    ("ability_randomization_passive_enemies", 1),
    ("ability_randomization_no_ability_weight", 100),
])
def test_generated_seed_consumers_reject_conflicting_enemy_policy(generated_slot, field, replacement):
    slot = deepcopy(generated_slot)
    policy = slot["enemy_copy_ability_policy"]
    assert policy[field] is not replacement
    if replacement is None:
        del policy[field]
    else:
        policy[field] = replacement

    assert not _current_seed_slot(slot)
    with pytest.raises(ValueError, match=f"enemy copy-ability policy: {field}"):
        validate_tracker_data(slot)


@pytest.mark.parametrize("changes", [{"minimum_health": 0}, {"maximum_health": 11},
                                     {"minimum_health": 9, "maximum_health": 5}])
def test_current_seed_bounds_cannot_be_masked_by_legacy_preset(generated_slot, changes):
    assert not _current_seed_slot({**generated_slot, **changes})


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["old_protocol", "contradictory_graph"])
async def test_real_connected_callback_blocks_incompatible_slot_and_allows_current_reconnect(
    generated_slot, mock_bizhawk_context, monkeypatch, fault,
):
    ctx = mock_bizhawk_context
    client = KirbyAmClient()
    client.initialize_client()
    ctx.client_handler = client
    connector_probe = AsyncMock(return_value=False)
    monkeypatch.setattr(client, "_health_protocol_ready", connector_probe)
    log = []
    monkeypatch.setattr(client, "_log_client", lambda level, message, *args: log.append((level, message)))

    rejected = deepcopy(generated_slot)
    if fault == "old_protocol":
        rejected["health_protocol_version"] = 1
    else:
        rejected["tracker"]["options"]["room_sanity"] = int(not rejected["room_sanity"])
    BizHawkClientContext.on_package(ctx, "Connected", {"slot_data": rejected})
    await client.game_watcher(ctx)
    await client.game_watcher(ctx)
    connector_probe.assert_not_awaited()
    ctx.send_msgs.assert_not_awaited()
    assert log == [("error", _REGENERATE_SEED_MESSAGE)]

    ctx.server.socket = type(ctx.server.socket)()
    ctx.server.socket.closed = False
    BizHawkClientContext.on_package(ctx, "Connected", {"slot_data": generated_slot})
    await client.game_watcher(ctx)
    connector_probe.assert_awaited_once_with(ctx)
    assert log == [("error", _REGENERATE_SEED_MESSAGE)]

@pytest.mark.asyncio
async def test_current_slot_and_current_patch_pass_native_identity_contract(
    generated_slot, mock_bizhawk_context, monkeypatch,
):
    from ..client import bizhawk
    from ..completion import FULL_COMPLETION_MARKER_OFFSET, physical_check_save_marker
    from ..copy_room_protocol import COPY_ROOM_MARKER, COPY_ROOM_MARKER_OFFSET
    from ..goal_game_protocol import GOAL_MARKER, GOAL_MARKER_OFFSET
    from ..hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET
    from ..phone_protocol import PHONE_CONFIG_BUS_ADDRESS, PHONE_ENABLED_CONFIG
    from .test_vitality_protocol import _identity

    ctx = mock_bizhawk_context
    client = KirbyAmClient()
    client.initialize_client()
    ctx.client_handler = client
    memory = _identity(client, ctx, 2, generated_slot["minimum_health"], generated_slot["maximum_health"])
    memory.update({
        (GOAL_MARKER_OFFSET, "ROM"): GOAL_MARKER,
        (HUB_MARKER_OFFSET, "ROM"): HUB_MARKER,
        (COPY_ROOM_MARKER_OFFSET, "ROM"): COPY_ROOM_MARKER,
        (FULL_COMPLETION_MARKER_OFFSET, "ROM"):
            physical_check_save_marker(generated_slot["physical_check_save_version"]),
        (PHONE_CONFIG_BUS_ADDRESS, "System Bus"): PHONE_ENABLED_CONFIG,
    })

    batches = []

    async def read(_, requests):
        batches.append(requests)
        return [memory[address, domain] for address, _, domain in requests]

    monkeypatch.setattr(bizhawk, "read", read)
    BizHawkClientContext.on_package(ctx, "Connected", {"slot_data": generated_slot})
    assert not client._connected_slot_rejected
    assert await client._health_protocol_ready(ctx)
    batch, = batches
    assert len(batch) == len(memory)
    assert {(address, domain) for address, _, domain in batch} == set(memory)
