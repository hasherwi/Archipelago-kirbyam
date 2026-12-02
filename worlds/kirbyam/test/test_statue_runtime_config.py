"""Client mailbox regression tests for ability-statue gating configuration."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock, patch

import pytest
from typing import Any, cast

from ..client import KirbyAmClient
from ..data import data
from ..enemy_ability_data import ABILITY_NAME_TO_ID, GATEABLE_ENEMY_COPY_ABILITIES


def _written_u32_by_address(mock_write: AsyncMock) -> dict[int, int]:
    assert mock_write.await_args is not None
    writes = cast(list[tuple[int, bytes, str]], mock_write.await_args.args[1])
    return {
        address: int.from_bytes(payload, "little")
        for address, payload, domain in writes
        if domain == "System Bus"
    }


@pytest.mark.asyncio
async def test_current_vanilla_policy_syncs_statue_gating_masks(
    mock_bizhawk_context: Any,
) -> None:
    """Current vanilla worlds still enforce statue gating (Issue #874)."""
    client = KirbyAmClient()
    client.initialize_client()

    magic_item_id = next(
        item_id
        for item_id, item_data in data.items.items()
        if item_data.label == "Magic Ability"
    )
    magic_ability_id = ABILITY_NAME_TO_ID["Magic"]
    allowed_mask = (
        (1 << ABILITY_NAME_TO_ID["Beam"])
        | (1 << magic_ability_id)
    )

    mock_bizhawk_context.slot_data = {
        "ability_gating": True,
        "ability_gateable_abilities": list(GATEABLE_ENEMY_COPY_ABILITIES),
        "enemy_copy_ability_policy": {
            "mode": 0,
            "seed": 0,
            "ability_randomization_no_ability_weight": 0,
            "allowed_abilities": ["Beam", "Magic"],
        },
    }
    mock_bizhawk_context.items_received = [Mock(item=magic_item_id)]

    with patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write:
        await client._sync_enemy_copy_ability_runtime_config(mock_bizhawk_context)

    gate_mask = 0x03FFFFFE  # Current gate catalog.
    assert client._last_ability_runtime_config_signature == (
        0,
        0,
        0,
        0,
        allowed_mask,
        True,
        gate_mask,
        1 << magic_ability_id,
    )
    written = _written_u32_by_address(mock_write)
    assert written[data.transport_ram_addresses["ability_randomization_allowed_mask_runtime"]] == allowed_mask
    assert written[data.transport_ram_addresses["ability_gate_mask_runtime"]] == gate_mask
    assert written[data.transport_ram_addresses["ability_unlock_mask_runtime"]] == (1 << magic_ability_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("slot_unlock_map", [None, {}, {"Beam": "Beam Ability"}, "not a map"])
async def test_gating_disabled_keeps_zero_gate_and_tracks_received_ownership(
    mock_bizhawk_context: Any, slot_unlock_map: object,
) -> None:
    """Explicitly disabled gating must not suppress any statue ability."""
    client = KirbyAmClient()
    client.initialize_client()

    magic_item_id = next(
        item_id
        for item_id, item_data in data.items.items()
        if item_data.label == "Magic Ability"
    )
    mock_bizhawk_context.slot_data = {
        "ability_gating": False,
        # Gateability is ignored, but received ownership is still tracked.
        "ability_gateable_abilities": ["Magic"],
        "ability_unlock_items": slot_unlock_map,
        "enemy_copy_ability_policy": {
            "mode": 2,
            "seed": 7,
            "ability_randomization_no_ability_weight": 55,
            "allowed_abilities": ["Beam", "Magic"],
        },
    }
    mock_bizhawk_context.items_received = [Mock(item=magic_item_id)]

    with patch("worlds.kirbyam.client.bizhawk.write", new_callable=AsyncMock) as mock_write:
        await client._sync_enemy_copy_ability_runtime_config(mock_bizhawk_context)

    assert client._last_ability_runtime_config_signature is not None
    assert client._last_ability_runtime_config_signature[-3:] == (False, 0, 1 << ABILITY_NAME_TO_ID["Magic"])
    written = _written_u32_by_address(mock_write)
    assert written[data.transport_ram_addresses["ability_gate_mask_runtime"]] == 0
    assert written[data.transport_ram_addresses["ability_unlock_mask_runtime"]] == 1 << ABILITY_NAME_TO_ID["Magic"]
