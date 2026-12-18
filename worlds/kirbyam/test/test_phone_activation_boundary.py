"""ROM-free universal Phone generation/token boundary checks.

The synthetic post-base buffer starts disabled; actual seed tokens enable it.
These checks invoke the production Phone validator around serialized tokens.
They do not apply the base BSDIFF, validate a real ROM, or prove native helper
routes in an emulator.
"""
from pathlib import Path
from typing import Any

import pytest

from test.general import setup_multiworld
from worlds.Files import APPatchExtension, APTokenTypes
from .. import KirbyAmWorld
from ..data import data
from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..traversal import CAPABILITY_ABILITIES
from ..traversal_data import compile_room_graph, graph_items, load_room_traversal
from ..rom_profile import DEFAULT_ROM_PROFILE
from ..options import AbilityRandomizationMode
from ..phone_protocol import (
    PHONE_CONFIG_OFFSET, PHONE_ENABLED_CONFIG, PHONE_ITEM_ID, PHONE_MARKER, validate_phone_pairing,
)
from ..rom import KirbyAmPatchExtension, KirbyAmProcedurePatch, write_tokens


DISABLED_PHONE_CONFIG = PHONE_MARKER + bytes(4)


@pytest.fixture(scope="module")
def synthetic_post_base() -> bytes:
    """Share immutable synthetic bytes, never a ROM or a BSDIFF reconstruction."""
    # Cover the full declared ROM extension window so valid seed token writes
    # stay in-bounds while any out-of-range write still trips the length guard.
    buffer = bytearray(
        DEFAULT_ROM_PROFILE.linker.extension_offset + DEFAULT_ROM_PROFILE.linker.extension_limit
    )
    buffer[PHONE_CONFIG_OFFSET:PHONE_CONFIG_OFFSET + 12] = DISABLED_PHONE_CONFIG
    return bytes(buffer)


def _assert_phone_enabled(
        patch: KirbyAmProcedurePatch, slot_data: dict[str, Any], synthetic_post_base: bytes) -> None:
    KirbyAmPatchExtension.validate_production_phone_disabled(patch, synthetic_post_base)
    patched = APPatchExtension.apply_tokens(patch, synthetic_post_base, "token_data.bin")
    assert KirbyAmPatchExtension.validate_phone_seed_config(patch, patched) is patched
    assert len(patched) == len(synthetic_post_base)
    config = patched[PHONE_CONFIG_OFFSET:PHONE_CONFIG_OFFSET + 12]
    assert config == PHONE_ENABLED_CONFIG
    assert validate_phone_pairing(slot_data, config) == 2


@pytest.mark.parametrize("ability_gating", [0, 1])
@pytest.mark.parametrize("area_keys", [0, 1])
@pytest.mark.parametrize("ability_randomization_mode,room_sanity", [
    pytest.param(AbilityRandomizationMode.option_off, 0, id="off-no-rooms"),
    pytest.param(AbilityRandomizationMode.option_off, 1, id="off-rooms"),
    pytest.param(AbilityRandomizationMode.option_shuffled, 0, id="shuffled-no-rooms"),
    pytest.param(AbilityRandomizationMode.option_shuffled, 1, id="shuffled-rooms"),
    pytest.param(AbilityRandomizationMode.option_completely_random, 0, id="completely-random-no-rooms"),
])
@pytest.mark.parametrize("ability_randomization_statues", [0, 1])
def test_all_supported_profiles_generate_phone(
        ability_gating: int, area_keys: int, room_sanity: int,
        ability_randomization_mode: int, ability_randomization_statues: int,
        synthetic_post_base: bytes) -> None:
    multiworld = setup_multiworld(KirbyAmWorld, seed=1086, options={
        "ability_gating": ability_gating, "area_keys": area_keys, "room_sanity": room_sanity,
        "ability_randomization_mode": ability_randomization_mode,
        "ability_randomization_statues": ability_randomization_statues,
    })
    world = multiworld.worlds[1]
    assert isinstance(world, KirbyAmWorld)
    slot_data = world.fill_slot_data()
    # Main's source-aware starts and universal Phone ownership must coexist.
    assert [item.name for item in multiworld.precollected_items[1]
            if item.name.endswith(" Ability")] == []
    assert tuple(slot_data["ability_gateable_abilities"]) == (
        GATEABLE_ENEMY_COPY_ABILITIES if ability_gating else ())
    assert world.item_name_to_id["Progressive Cell Battery"] == PHONE_ITEM_ID
    assert slot_data["starting_phone_access"] is False
    assert slot_data["starting_battery_capacity"] == 0
    assert "phone_progression" not in slot_data
    assert "Progressive Cell Battery" not in slot_data["unique_items"]
    assert "Phone a Friend" not in slot_data["unique_items"]
    assert all(item.code != PHONE_ITEM_ID for item in multiworld.precollected_items[1])
    assert data.items[PHONE_ITEM_ID].label == "Progressive Cell Battery"
    assert sum(item.code == PHONE_ITEM_ID for item in multiworld.itempool) == 3
    assert slot_data["phone_protocol_version"] == 2
    assert len(multiworld.itempool) == len(multiworld.get_unfilled_locations())

    patch = KirbyAmProcedurePatch()
    write_tokens(world, patch)  # Includes the production token binary serialization.
    _assert_phone_enabled(patch, slot_data, synthetic_post_base)

    source = Path(__file__).resolve().parents[1] / "kirby_ap_payload" / "phone.c"
    assert 'gApPhoneConfig = {"APPHN01", 0u}' in source.read_text()


@pytest.mark.parametrize("relative_offset,payload", [
    (8, b"\0\0\0\0"),
    (0, b"X"),
], ids=["disable", "corrupt-marker"])
def test_phone_guard_rejects_disabling_or_corrupting_tokens(
        relative_offset: int, payload: bytes, synthetic_post_base: bytes) -> None:
    """Negative controls mutate serialized tokens, never production code or a ROM."""
    multiworld = setup_multiworld(KirbyAmWorld, seed=1086)
    world = multiworld.worlds[1]
    assert isinstance(world, KirbyAmWorld)
    patch = KirbyAmProcedurePatch()
    write_tokens(world, patch)
    patch.write_token(APTokenTypes.WRITE, PHONE_CONFIG_OFFSET + relative_offset, payload)
    patch.write_file("token_data.bin", patch.get_token_binary())

    with pytest.raises(ValueError, match="differs from seed intent"):
        _assert_phone_enabled(patch, world.fill_slot_data(), synthetic_post_base)


def test_base_catalog_has_no_generic_phone_helper_provider_or_requirement() -> None:
    """Keep helper observations out of active source-aware progression logic."""
    assert not any("phone" in capability.lower() or "helper" in capability.lower()
                   for capability in CAPABILITY_ABILITIES)
    assert all("Phone a Friend" not in abilities and "Progressive Cell Battery" not in abilities
               for abilities in CAPABILITY_ABILITIES.values())
    targets, sources, parts = load_room_traversal({
        name: {"traversal": region.traversal} for name, region in data.regions.items()
    })
    assert targets  # Exercise the real merged catalog, not an empty stand-in.
    for target in targets:
        assert target["kind"] != "phone"
        for name, definition in target["graphs"].items():
            graph = compile_room_graph(definition, sources, area_keys=True, graph_parts=parts,
                                       advanced=name in target.get("advanced_graphs", ()))
            items = graph_items(graph)
            assert "Phone a Friend" not in items, target["id"]
            assert "Progressive Cell Battery" not in items, target["id"]
