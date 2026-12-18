"""Multi-region (USA/EU) patching, packaging, client, and protocol test coverage."""

from __future__ import annotations

import base64
from io import BytesIO
import random
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock, patch

import bsdiff4  # type: ignore[import-untyped]
import pytest

import worlds._bizhawk as bizhawk
from worlds.Files import APTokenMixin, APTokenTypes

from .. import KirbyAmSettings
from ..ability_randomization import build_enemy_copy_ability_policy
from ..build import _validate_regional_patch_parity
from ..client import KirbyAmClient
from ..conditional_routes import CANDY_FUSE, Room16TimerContract
from ..copy_room_protocol import (
    COPY_ROOM_CONTEXT_ADDRESS,
    COPY_ROOM_MARKER,
    COPY_ROOM_MARKER_OFFSET,
    COPY_ROOM_PROTOCOL_VERSION,
    COPY_ROOM_REQUEST_ADDRESS,
    sync_copy_room_ownership,
)
from ..enemy_ability_data import ABILITY_SOURCES, ability_source_addr_to_key, translate_enemy_ability_address
from ..enemy_ability_runtime_patch import (
    ENEMY_SOURCE_CONFIG_LEGACY,
    STATUE_CONFIG_EMPTY,
    statue_slot_addresses,
)
from ..enemy_health_scaling import (
    BOSS_HEALTH_TABLE_OFFSET,
    BOSS_METER_TABLE_OFFSET,
    DARK_MIND_FORM1_HEALTH_TABLE_OFFSET,
    DARK_MIND_FORM1_METER_TABLE_OFFSET,
    REGULAR_ENEMY_ENTRY_SIZE,
    REGULAR_ENEMY_HP_OFFSET,
    REGULAR_ENEMY_METER_TABLE_OFFSET,
    REGULAR_ENEMY_TABLE_OFFSET,
    scale_enemy_health_tables,
)
from ..goal_game_protocol import (
    GOAL_LOCATION_BASE,
    GOAL_MARKER,
    GOAL_MARKER_OFFSET,
    GOAL_PROTOCOL_VERSION,
    GOAL_RECORD_ADDRESS,
    poll_goal_games,
)
from ..area_boss_goal import AREA_BOSS_GOAL_CONFIG_OFF
from ..hub_protocol import HUB_MARKER, HUB_MARKER_OFFSET, HUB_PROTOCOL_VERSION
from ..item_sanity import ITEM_SANITY_CONFIG_OFF, ITEM_SANITY_HOOK_INFO_MAGIC
from ..options import AbilityRandomizationMode
from ..phone_protocol import (
    PHONE_CONFIG_BUS_ADDRESS,
    PHONE_CONTEXT_ADDRESS,
    PHONE_COOKIE,
    PHONE_DISABLED_CONFIG,
    PHONE_ENABLED_CONFIG,
    PHONE_PROTOCOL_VERSION,
    PHONE_REQUEST_ADDRESS,
    sync_phone_ownership,
)
from ..retain_ability import RETAIN_ABILITY_CONFIG_OFF, RETAIN_ABILITY_CONFIG_ON
from ..reward_art_config import REWARD_ART_CONFIG_EMPTY
from ..rom import (
    AREA_KEYS_CONFIG_ON,
    KirbyAmPatchExtension,
    KirbyAmProcedurePatch,
    ROOM_VISIT_ART_CORE_ONLY,
    _scale_enemy_health_tables_for_profile,
    write_tokens,
)
from ..rom_profile import (
    DEFAULT_ROM_PROFILE,
    RomProfile,
    active_rom_profile,
    all_rom_profiles,
    base_patch_member_name,
    base_patch_resource_path,
    detect_rom_profile_from_bytes,
    load_rom_profile,
    load_rom_profile_by_game_code,
    load_rom_profile_by_md5,
    supported_game_codes,
    supported_rom_md5s,
)
from ..vitality import HEALTH_CONFIG_MAGIC, HEALTH_ROM_TITLE, VitalityPlan, health_config_offset
from . import patch_client_loggers
from .support.fake_bizhawk_connector import FakeBizHawkConnector
from .test_rom_tokens import _make_world


def _synthetic_clean_rom(profile: RomProfile, size: int = 0x1020000) -> bytes:
    buf = bytearray(size)
    buf[0xA0:0xAC] = profile.provenance.rom_title.encode("ascii").ljust(12, b"\0")
    buf[0xAC:0xB0] = profile.provenance.game_code.encode("ascii")
    buf[0xB0:0xB2] = profile.provenance.maker_code.encode("ascii")
    buf[0xBC] = profile.provenance.software_version
    tables = profile.enemy_health_table_offsets()
    for index in range(4):
        hp = 10 + index * 3
        off = tables.boss_health + index * 2
        buf[off:off + 2] = hp.to_bytes(2, "little", signed=True)
        moff = tables.boss_meter + index * 2
        buf[moff:moff + 2] = (512).to_bytes(2, "little")
        dm_off = tables.dark_mind_form1_health + index * 2
        buf[dm_off:dm_off + 2] = (20 + index).to_bytes(2, "little", signed=True)
        dm_moff = tables.dark_mind_form1_meter + index * 2
        buf[dm_moff:dm_moff + 2] = (320).to_bytes(2, "little")
        reg_off = tables.regular_enemy + index * REGULAR_ENEMY_ENTRY_SIZE + REGULAR_ENEMY_HP_OFFSET
        buf[reg_off:reg_off + 2] = (6 + index).to_bytes(2, "little", signed=True)
        reg_moff = tables.regular_enemy_meter + index * 2
        buf[reg_moff:reg_moff + 2] = (256).to_bytes(2, "little")
    return bytes(buf)


def _synthetic_post_base_rom(profile: RomProfile, size: int = 0x1020000) -> bytes:
    buf = bytearray(_synthetic_clean_rom(profile, size=size))
    buf[profile.extension_offset("phone_config"):profile.extension_offset("phone_config") + 12] = PHONE_DISABLED_CONFIG
    statue_off = profile.extension_offset("world_statue_config")
    buf[statue_off:statue_off + len(STATUE_CONFIG_EMPTY)] = STATUE_CONFIG_EMPTY
    candy_off = profile.extension_offset("candy912_config")
    buf[candy_off:candy_off + 4] = CANDY_FUSE.STOCK_CONFIG
    retain_off = profile.extension_offset("retain_ability_config")
    buf[retain_off:retain_off + 4] = RETAIN_ABILITY_CONFIG_OFF
    ab_off = profile.extension_offset("area_boss_goal_config")
    buf[ab_off:ab_off + 4] = AREA_BOSS_GOAL_CONFIG_OFF
    item_hook_off = profile.extension_offset("item_sanity_hook_info")
    buf[item_hook_off:item_hook_off + 8] = (
        ITEM_SANITY_HOOK_INFO_MAGIC + (profile.linker.rom_base + profile.bonus_code_range()[0] + 1).to_bytes(4, "little")
    )
    item_cfg_off = profile.extension_offset("item_sanity_config")
    buf[item_cfg_off:item_cfg_off + len(ITEM_SANITY_CONFIG_OFF)] = ITEM_SANITY_CONFIG_OFF
    from ..room_transition_rom import ROOM_RANDO_CONFIG_OFF
    rr_off = profile.extension_offset("room_rando_config")
    buf[rr_off:rr_off + len(ROOM_RANDO_CONFIG_OFF)] = ROOM_RANDO_CONFIG_OFF
    from ..battery_capacity import BATTERY_CAPACITY_CONFIG_ALWAYS_ON
    bat_off = profile.extension_offset("battery_capacity_config")
    buf[bat_off:bat_off + len(BATTERY_CAPACITY_CONFIG_ALWAYS_ON)] = BATTERY_CAPACITY_CONFIG_ALWAYS_ON
    from ..player_palettes import PLAYER_PALETTE_EMPTY_TABLE
    pp_off = profile.extension_offset("player_palette_table")
    buf[pp_off:pp_off + 16] = PLAYER_PALETTE_EMPTY_TABLE[:16]
    from ..ability_decay import ABILITY_DECAY_CONFIG_OFF
    ad_off = profile.extension_offset("ability_decay_config")
    buf[ad_off:ad_off + len(ABILITY_DECAY_CONFIG_OFF)] = ABILITY_DECAY_CONFIG_OFF
    from ..rom import MASTER_GATE_INFO_MARKER
    mg_off = profile.extension_offset("master_gate_info")
    buf[mg_off:mg_off + len(MASTER_GATE_INFO_MARKER)] = MASTER_GATE_INFO_MARKER
    from ..dark_mind_eye_skip import DARK_MIND_EYE_SKIP_CONFIG_OFF
    dme_off = profile.extension_offset("dark_mind_eye_skip_config")
    buf[dme_off:dme_off + len(DARK_MIND_EYE_SKIP_CONFIG_OFF)] = DARK_MIND_EYE_SKIP_CONFIG_OFF
    from ..miniboss_checks import MINIBOSS_CONFIG_OFF
    mb_off = profile.extension_offset("miniboss_config")
    buf[mb_off:mb_off + len(MINIBOSS_CONFIG_OFF)] = MINIBOSS_CONFIG_OFF
    visit_off = profile.extension_offset("visit_room_art_config")
    buf[visit_off:visit_off + 4] = ROOM_VISIT_ART_CORE_ONLY
    art_off = profile.extension_offset("reward_art_config")
    buf[art_off:art_off + len(REWARD_ART_CONFIG_EMPTY)] = REWARD_ART_CONFIG_EMPTY
    keys_off = profile.linker.area_keys_config_offset
    buf[keys_off:keys_off + 4] = AREA_KEYS_CONFIG_ON.to_bytes(4, "little")
    src_off = profile.extension_offset("enemy_source_config")
    buf[src_off:src_off + 4] = ENEMY_SOURCE_CONFIG_LEGACY.to_bytes(4, "little")
    return bytes(buf)


def test_rom_profile_multi_region_lookup_helpers() -> None:
    us = load_rom_profile("us")
    eu = load_rom_profile("eu")
    jp = load_rom_profile("jp-rev1")
    us_vc = load_rom_profile("us-vc")
    eu_vc = load_rom_profile("eu-vc")

    for regional in (us, eu, jp, us_vc, eu_vc):
        assert len(regional.ground_item_source_ptrs) == 371
        assert list(regional.ground_item_source_ptrs) == sorted(set(regional.ground_item_source_ptrs))

    assert [p.region for p in all_rom_profiles()] == ["us", "eu", "jp-rev1", "eu-vc", "us-vc"]
    assert supported_rom_md5s() == (
        us.provenance.md5,
        eu.provenance.md5,
        jp.provenance.md5,
        eu_vc.provenance.md5,
        us_vc.provenance.md5,
    )
    assert supported_game_codes() == ("b8ke", "b8kp", "b8kj")

    assert load_rom_profile_by_md5(eu.provenance.md5.lower()) == eu
    assert load_rom_profile_by_md5(jp.provenance.md5.lower()) == jp
    assert load_rom_profile_by_md5(us.provenance.md5.upper()) == us
    assert load_rom_profile_by_md5(us_vc.provenance.md5.lower()) == us_vc
    assert load_rom_profile_by_md5(eu_vc.provenance.md5.upper()) == eu_vc
    assert load_rom_profile_by_md5("0" * 32) is None
    assert load_rom_profile_by_md5("not-an-md5") is None

    # Header-only lookups continue to prefer the root retail profiles over derived VC variants.
    assert load_rom_profile_by_game_code("B8KP", "01") == eu
    assert load_rom_profile_by_game_code("b8ke") == us
    assert load_rom_profile_by_game_code("B8KJ", "01", software_version=1) == jp
    assert load_rom_profile_by_game_code("B8KJ", "01", software_version=0) is None
    assert load_rom_profile_by_game_code("B8KP", "99") is None

    eu_header = bytearray(0xC0)
    eu_header[0xAC:0xB0] = b"B8KP"
    eu_header[0xB0:0xB2] = b"01"
    assert detect_rom_profile_from_bytes(bytes(eu_header)) == eu
    jp_v1_header = bytearray(0xC0)
    jp_v1_header[0xAC:0xB0] = b"B8KJ"
    jp_v1_header[0xB0:0xB2] = b"01"
    jp_v1_header[0xBC] = 1
    assert detect_rom_profile_from_bytes(bytes(jp_v1_header)) == jp
    jp_v0_header = bytearray(jp_v1_header)
    jp_v0_header[0xBC] = 0
    assert detect_rom_profile_from_bytes(bytes(jp_v0_header)) is None
    assert detect_rom_profile_from_bytes(b"short") is None
    bad_ascii = bytearray(eu_header)
    bad_ascii[0xAC] = 0xFF
    assert detect_rom_profile_from_bytes(bytes(bad_ascii)) is None

    assert active_rom_profile(None) == us
    assert active_rom_profile(SimpleNamespace(kirbyam_rom_profile=eu)) == eu
    assert active_rom_profile(SimpleNamespace(kirbyam_rom_profile="eu")) == us

    assert base_patch_member_name(" EU ") == "base_patch_eu.bsdiff4"
    assert base_patch_resource_path("us") == "data/base_patch_us.bsdiff4"
    assert eu.room16_switch_timer_offset == Room16TimerContract.rom_offset(eu)
    assert eu.linker.health_config_offset == health_config_offset(eu)


def test_kirby_rom_settings_accepts_all_supported_md5s() -> None:
    us = load_rom_profile("us")
    eu = load_rom_profile("eu")
    us_vc = load_rom_profile("us-vc")
    eu_vc = load_rom_profile("eu-vc")
    rom_type = KirbyAmSettings.KirbyAmRomFile

    expected_md5s = {
        us.provenance.md5,
        eu.provenance.md5,
        load_rom_profile("jp-rev1").provenance.md5,
        us_vc.provenance.md5,
        eu_vc.provenance.md5,
    }
    assert set(rom_type.md5s) >= expected_md5s
    for md5_hex in expected_md5s:
        with patch("hashlib.md5") as mock_md5:
            mock_md5.return_value.hexdigest.return_value = md5_hex.lower()
            mock_md5.return_value.digest.return_value = bytes.fromhex(md5_hex)
            rom_type._validate_stream_hashes(BytesIO(b"stub"))

    with pytest.raises(ValueError, match="Hashes do not match"):
        rom_type._validate_stream_hashes(BytesIO(b"not a valid kirby rom"))


@pytest.mark.parametrize("percent", [50, 100, 175, 500])
def test_regional_enemy_health_scaling_matches_usa_and_shifts_eu(percent: int) -> None:
    usa = load_rom_profile("us")
    eu = load_rom_profile("eu")
    usa_rom = _synthetic_clean_rom(usa, size=0x400000)
    eu_rom = _synthetic_clean_rom(eu, size=0x400000)

    assert _scale_enemy_health_tables_for_profile(usa_rom, percent, usa) == scale_enemy_health_tables(usa_rom, percent)

    eu_scaled = _scale_enemy_health_tables_for_profile(eu_rom, percent, eu)
    eu_tables = eu.enemy_health_table_offsets()
    usa_tables = usa.enemy_health_table_offsets()

    # Non-EU tables must remain zero-untouched when scaling an EU ROM.
    assert eu_scaled[usa_tables.boss_health:usa_tables.boss_health + 8] == bytes(8)
    assert eu_scaled[usa_tables.regular_enemy:usa_tables.regular_enemy + 16] == bytes(16)
    assert int.from_bytes(eu_scaled[eu_tables.boss_health:eu_tables.boss_health + 2], "little", signed=True) == (
        10 if percent == 100 else min(0x7FFF, (10 * percent + 50) // 100)
    )
    if percent != 100:
        assert eu_scaled[eu_tables.boss_meter:eu_tables.boss_meter + 2] != eu_rom[
            eu_tables.boss_meter:eu_tables.boss_meter + 2
        ]
        assert eu_scaled[eu_tables.regular_enemy_meter:eu_tables.regular_enemy_meter + 2] != eu_rom[
            eu_tables.regular_enemy_meter:eu_tables.regular_enemy_meter + 2
        ]

    # Legacy constants keep exact USA positions.
    assert usa_tables.boss_health == BOSS_HEALTH_TABLE_OFFSET
    assert usa_tables.dark_mind_form1_health == DARK_MIND_FORM1_HEALTH_TABLE_OFFSET
    assert usa_tables.regular_enemy == REGULAR_ENEMY_TABLE_OFFSET
    assert usa_tables.regular_enemy_meter == REGULAR_ENEMY_METER_TABLE_OFFSET
    assert usa_tables.boss_meter == BOSS_METER_TABLE_OFFSET
    assert usa_tables.dark_mind_form1_meter == DARK_MIND_FORM1_METER_TABLE_OFFSET


def test_single_archive_patches_both_usa_and_eu_roms(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    usa = load_rom_profile("us")
    eu = load_rom_profile("eu")

    usa_clean = _synthetic_clean_rom(usa)
    eu_clean = _synthetic_clean_rom(eu)
    usa_post = _synthetic_post_base_rom(usa)
    eu_post = _synthetic_post_base_rom(eu)

    world = _make_world(
        AbilityRandomizationMode.option_shuffled,
        randomize_statues=True,
        starting_color_id=3,
        enemy_health_multiplier=150,
    )
    world.options.retain_ability_on_hit = SimpleNamespace(value=1)
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(77), AbilityRandomizationMode.option_shuffled, True, True,
    )

    patch_obj = KirbyAmProcedurePatch(player=1, player_name="MultiRegion")
    patch_obj.write_file("base_patch_us.bsdiff4", bsdiff4.diff(usa_clean, usa_post))
    patch_obj.write_file("base_patch_eu.bsdiff4", bsdiff4.diff(eu_clean, eu_post))
    write_tokens(cast(Any, world), patch_obj)
    archive = tmp_path / "seed.apkirbyam"
    patch_obj.write(str(archive))

    source_by_region = {"us": usa_clean, "eu": eu_clean}
    outputs: dict[str, bytes] = {}
    for region in ("us", "eu"):
        monkeypatch.setattr(
            KirbyAmProcedurePatch,
            "get_source_data_with_cache",
            classmethod(lambda cls, data_bytes=source_by_region[region]: data_bytes),
        )
        out_path = tmp_path / f"out_{region}.gba"
        KirbyAmProcedurePatch(str(archive)).patch(str(out_path))
        outputs[region] = out_path.read_bytes()

    usa_out, eu_out = outputs["us"], outputs["eu"]

    # Cartridge titles upgraded, region game codes preserved, header checksums valid.
    assert usa_out[0xA0:0xB2] == HEALTH_ROM_TITLE.ljust(12, b"\0") + b"B8KE01"
    assert eu_out[0xA0:0xB2] == HEALTH_ROM_TITLE.ljust(12, b"\0") + b"B8KP01"
    for out in (usa_out, eu_out):
        assert out[0xBD] == (-sum(out[0xA0:0xBD]) - 0x19) & 0xFF

    # Auth tokens and .apconfig words landed in each region's native addresses.
    assert usa_out[usa.linker.auth_token_offset:usa.linker.auth_token_offset + 16] == world.auth
    assert eu_out[eu.linker.auth_token_offset:eu.linker.auth_token_offset + 16] == world.auth
    assert eu_out[usa.linker.auth_token_offset:usa.linker.auth_token_offset + 16] == bytes(16)

    expected_health = (HEALTH_CONFIG_MAGIC | (10 << 8) | 6).to_bytes(4, "little")
    assert usa_out[usa.linker.health_config_offset:usa.linker.health_config_offset + 4] == expected_health
    assert eu_out[eu.linker.health_config_offset:eu.linker.health_config_offset + 4] == expected_health
    assert eu_out[eu.linker.starting_color_config_offset] == 3

    # Shared extension slots enabled in both regions.
    for profile, out in ((usa, usa_out), (eu, eu_out)):
        phone_off = profile.extension_offset("phone_config")
        retain_off = profile.extension_offset("retain_ability_config")
        assert out[phone_off:phone_off + 12] == PHONE_ENABLED_CONFIG
        assert out[retain_off:retain_off + 4] == RETAIN_ABILITY_CONFIG_ON
        statue_config = out[
            profile.extension_offset("world_statue_config"):
            profile.extension_offset("world_statue_config") + 28
        ]
        assert statue_config[:9] == b"APST01\0\0\1"

    # Enemy ability writes relocated to EU table offsets (+0x1AE0), leaving USA table offsets zero.
    usa_enemy_off = ABILITY_SOURCES[0].addresses[0]
    eu_enemy_off = translate_enemy_ability_address(usa_enemy_off, eu)
    assert usa_out[usa_enemy_off] != 0
    assert eu_out[eu_enemy_off] == usa_out[usa_enemy_off]
    assert eu_out[usa_enemy_off] == 0

    # Enemy health scaled in EU boss table and untouched at USA offset.
    assert int.from_bytes(eu_out[eu.table_offset("boss_health_table_offset"):][0:2], "little", signed=True) == 15
    assert eu_out[usa.table_offset("boss_health_table_offset"):][0:2] == bytes(2)

    assert len(statue_slot_addresses(eu)) == 19


def test_eu_token_relocation_handles_all_token_ops_and_rejects_unmapped() -> None:
    eu = load_rom_profile("eu")
    rom = bytearray(_synthetic_post_base_rom(eu))

    class _MixedTokens(APTokenMixin):
        pass

    tok = _MixedTokens()
    usa_cfg = DEFAULT_ROM_PROFILE.linker.ap_config_offset
    eu_cfg = eu.linker.ap_config_offset
    usa_auth = DEFAULT_ROM_PROFILE.linker.auth_token_offset
    eu_auth = eu.linker.auth_token_offset
    rom[eu_cfg] = 0x0F
    rom[eu_cfg + 1] = 0x10
    rom[eu_cfg + 2] = 0x55
    tok.write_token(APTokenTypes.AND_8, usa_cfg, 0x03)
    tok.write_token(APTokenTypes.OR_8, usa_cfg + 1, 0x04)
    tok.write_token(APTokenTypes.XOR_8, usa_cfg + 2, 0xFF)
    tok.write_token(APTokenTypes.RLE, usa_auth, (4, 0xAA))
    tok.write_token(APTokenTypes.COPY, usa_auth + 4, (4, usa_auth))

    caller = SimpleNamespace(get_file=lambda _name: tok.get_token_binary())
    out = KirbyAmPatchExtension.apply_tokens(cast(Any, caller), bytes(rom), "token_data.bin")
    assert out[eu_cfg:eu_cfg + 3] == bytes([0x03, 0x14, 0xAA])
    assert out[eu_auth:eu_auth + 8] == bytes([0xAA] * 8)

    bad_tok = _MixedTokens()
    bad_tok.write_token(APTokenTypes.WRITE, 0x00123456, b"\x01")
    bad_caller = SimpleNamespace(get_file=lambda _name: bad_tok.get_token_binary())
    with pytest.raises(ValueError, match="Cannot relocate unmapped token write"):
        KirbyAmPatchExtension.apply_tokens(cast(Any, bad_caller), bytes(rom), "token_data.bin")


def test_regional_base_patch_fails_closed_on_missing_or_wrong_header() -> None:
    eu = load_rom_profile("eu")
    eu_clean = _synthetic_clean_rom(eu, size=0x200)
    wrong_post = bytearray(eu_clean)
    wrong_post[0xAC:0xB0] = b"B8KE"
    caller_wrong_post = SimpleNamespace(get_file=lambda _name: bsdiff4.diff(eu_clean, bytes(wrong_post)))
    with pytest.raises(ValueError, match="incompatible ROM header"):
        KirbyAmPatchExtension.apply_regional_base_patch(cast(Any, caller_wrong_post), eu_clean)

    missing_caller = SimpleNamespace(get_file=Mock(side_effect=KeyError("base_patch_eu.bsdiff4")))
    with pytest.raises(ValueError, match="Missing base patch 'base_patch_eu.bsdiff4'"):
        KirbyAmPatchExtension.apply_regional_base_patch(cast(Any, missing_caller), eu_clean)

    bad_base = bytearray(eu_clean)
    bad_base[0xAC:0xB0] = b"B8KJ"
    with pytest.raises(ValueError, match="Unsupported KirbyAM base ROM"):
        KirbyAmPatchExtension.apply_regional_base_patch(cast(Any, missing_caller), bytes(bad_base))


@pytest.mark.asyncio
async def test_client_validates_eu_rom_and_binds_eu_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    eu = load_rom_profile("eu")
    auth_raw = bytes(range(1, 17))
    connector = FakeBizHawkConnector(system="GBA", rom_hash="eu-patched-hash")
    connector.set_bytes("ROM", 0xA0, HEALTH_ROM_TITLE)
    connector.set_bytes("ROM", 0xAC, b"B8KP")
    connector.set_bytes("ROM", 0xB0, b"01")
    connector.set_bytes("ROM", eu.linker.health_config_offset, VitalityPlan(6, 10).config_word.to_bytes(4, "little"))
    connector.set_bytes("ROM", eu.linker.auth_token_offset, auth_raw)
    connector.set_bytes("ROM", eu.main_hook_offset, b"\x00\xF0\x00\xF8")
    await connector.start()

    monkeypatch.setattr(bizhawk, "BIZHAWK_SOCKET_PORT_RANGE_START", connector.port)
    monkeypatch.setattr(bizhawk, "BIZHAWK_SOCKET_PORT_RANGE_SIZE", 1)
    ctx = bizhawk.BizHawkContext()
    try:
        assert await bizhawk.connect(ctx)
        client_ctx: Any = SimpleNamespace(bizhawk_ctx=ctx, rom_hash="eu-patched-hash")
        client = KirbyAmClient()
        assert await client.validate_rom(client_ctx) is True
        assert client_ctx.kirbyam_rom_profile == eu
        assert client._health_rom_auth == auth_raw

        client_ctx.server = SimpleNamespace(socket=object())
        client_ctx.auth = None
        client_ctx.auth_status = 0
        await client.set_auth(client_ctx)
        assert client_ctx.auth == base64.b64encode(auth_raw).decode("utf-8")
        assert any(
            req.get("type") == "READ" and req.get("address") == eu.linker.auth_token_offset
            for req in connector.request_log
        )
    finally:
        bizhawk.disconnect(ctx)
        await connector.close()


@pytest.mark.asyncio
async def test_client_rejects_unpatched_eu_and_unsupported_regions() -> None:
    eu = load_rom_profile("eu")
    client = KirbyAmClient()

    unpatched_ctx: Any = SimpleNamespace(bizhawk_ctx=SimpleNamespace(), rom_hash=eu.provenance.md5.lower())
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock):
        assert await client.validate_rom(unpatched_ctx) is False
    mock_read.assert_not_awaited()

    for code, maker in ((b"B8KJ", b"01"), (b"B8KP", b"02")):
        bad_ctx: Any = SimpleNamespace(bizhawk_ctx=SimpleNamespace(), rom_hash="patched")
        with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
            mock_read.side_effect = [[HEALTH_ROM_TITLE, code, maker]]
            assert await client.validate_rom(bad_ctx) is False


@pytest.mark.asyncio
async def test_client_runtime_paths_use_eu_offsets() -> None:
    eu = load_rom_profile("eu")
    auth_raw = b"\x55" * 16
    auth_b64 = base64.b64encode(auth_raw).decode("ascii")
    slot_data: dict[str, Any] = {
        "goal_game_protocol_version": GOAL_PROTOCOL_VERSION,
        "physical_check_save_version": 2,
        "copy_ability_room_protocol_version": COPY_ROOM_PROTOCOL_VERSION,
        "hub_connection_protocol_version": HUB_PROTOCOL_VERSION,
        "phone_protocol_version": PHONE_PROTOCOL_VERSION,
        "health_protocol_version": 2,
        "minimum_health": 6,
        "maximum_health": 10,
    }
    ctx: Any = SimpleNamespace(
        bizhawk_ctx=SimpleNamespace(streams=object()),
        server=SimpleNamespace(socket=SimpleNamespace(closed=False)),
        server_seed_name="seed",
        team=0,
        slot=1,
        auth=auth_b64,
        slot_data=slot_data,
        kirbyam_rom_profile=eu,
        items_received=[],
        missing_locations=set(),
        checked_locations=set(),
        send_msgs=AsyncMock(),
    )
    client = KirbyAmClient()
    client.initialize_client()
    client._rom_profile = eu
    cast(Any, client)._health_rom_auth = auth_raw
    client._room_label_by_doors_idx = {9: "REGION_EU_ROOM"}
    client._room_region_key_by_doors_idx = {9: "ROOM_SANITY_1_01"}

    # _health_protocol_ready probes EU health config and EU auth address.
    plan_word = VitalityPlan(6, 10).config_word.to_bytes(4, "little")
    expected_map = {
        (PHONE_CONFIG_BUS_ADDRESS, 12, "System Bus"): PHONE_ENABLED_CONFIG,
        (GOAL_MARKER_OFFSET, len(GOAL_MARKER), "ROM"): GOAL_MARKER,
        (COPY_ROOM_MARKER_OFFSET, len(COPY_ROOM_MARKER), "ROM"): COPY_ROOM_MARKER,
        (HUB_MARKER_OFFSET, len(HUB_MARKER), "ROM"): HUB_MARKER,
        (eu.extension_offset("full_completion_info"), 8, "ROM"): b"APFULL02",
        (0xA0, 12, "ROM"): HEALTH_ROM_TITLE.ljust(12, b"\0"),
        (eu.linker.health_config_offset, 4, "ROM"): plan_word,
        (eu.linker.auth_token_offset, 16, "ROM"): auth_raw,
    }
    with patch("worlds.kirbyam.client.runtime.read", new=AsyncMock(
        side_effect=lambda _conn, probes: [expected_map[p] for p in probes]
    )), patch("worlds.kirbyam.client.runtime.bind_validated_rom") as mock_bind:
        assert await client._health_protocol_ready(ctx) is True
    mock_bind.assert_called_once_with(ctx, (eu.linker.auth_token_offset, auth_raw, "ROM"))

    # _poll_room_entry_logging reads gRoomProps at EU base 0x0093D610.
    native_room = 0x15
    eu_doors_addr = eu.room_props_offset + native_room * 0x28 + 0x24
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch_client_loggers():
        mock_read.side_effect = [[native_room.to_bytes(2, "little")], [(9).to_bytes(2, "little")]]
        await client._poll_room_entry_logging(ctx)
    mock_read.assert_any_await(ctx.bizhawk_ctx, [(eu_doors_addr, 2, "ROM")])

    # _poll_enemy_ability_reroll_events maps EU source addresses back to source keys.
    first_source = ABILITY_SOURCES[0]
    eu_source_addr = 0x08000000 + translate_enemy_ability_address(first_source.addresses[0], eu)
    client._last_ability_reroll_event_counter = 0
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch_client_loggers() as mock_logger:
        mock_read.side_effect = [
            [(1).to_bytes(4, "little")],
            [
                eu_source_addr.to_bytes(4, "little"),
                (1).to_bytes(4, "little"),
                (1).to_bytes(4, "little"),
                (0x08001234).to_bytes(4, "little"),
                (0).to_bytes(4, "little"),
            ],
        ]
        ctx.slot_data = {**slot_data, "ability_randomization_mode": 1}
        await client._poll_enemy_ability_reroll_events(ctx)
    assert any(first_source.key in str(call.args) for call in mock_logger.info.call_args_list)
    assert first_source.key == ability_source_addr_to_key(eu)[eu_source_addr - 0x08000000]

    # _has_live_kirby_task matches EU callback 0x0803EE55, not USA 0x0803EE19.
    task_addr = 0x03001000
    eu_header = bytearray(20)
    eu_header[2:4] = b"\x01\x00"
    eu_header[4:6] = b"\x02\x00"
    eu_header[6:8] = (0x10).to_bytes(2, "little")
    eu_header[8:12] = eu.kirby_task_callback.to_bytes(4, "little")
    eu_header[16:18] = (0x3000).to_bytes(2, "little")
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read:
        mock_read.side_effect = [
            [task_addr.to_bytes(4, "little"), (0x101).to_bytes(2, "little"), (0x101).to_bytes(2, "little")],
            [bytes(eu_header)],
            [b"\0", task_addr.to_bytes(4, "little"), bytes(eu_header), bytes(4), b"\x06",
             (0x101).to_bytes(2, "little"), (0x101).to_bytes(2, "little")],
        ]
        assert await client._post_clear_player_task_active(ctx, 6) is True


@pytest.mark.asyncio
async def test_protocol_helpers_read_eu_auth_offset() -> None:
    eu = load_rom_profile("eu")
    auth_raw = b"\x77" * 16
    auth_b64 = base64.b64encode(auth_raw).decode("ascii")
    snapshot_words = [1, 1, 0, 0, 0, 0x03001000, 0, 0x43504332, 0]
    snapshot_bytes = b"".join(w.to_bytes(4, "little") for w in snapshot_words)
    phone_ctx_bytes = b"".join(w.to_bytes(4, "little") for w in (1, 0, 0, PHONE_COOKIE))
    goal_record_bytes = auth_raw + (0x43540000 | (1 << 2)).to_bytes(4, "little")

    ctx: Any = SimpleNamespace(
        bizhawk_ctx=SimpleNamespace(),
        server=SimpleNamespace(socket=SimpleNamespace(closed=False)),
        server_seed_name="seed",
        team=0,
        slot=1,
        auth=auth_b64,
        kirbyam_rom_profile=eu,
        items_received=[],
        missing_locations={GOAL_LOCATION_BASE},
        checked_locations=set(),
        send_msgs=AsyncMock(),
        slot_data={
            "copy_ability_room_protocol_version": COPY_ROOM_PROTOCOL_VERSION,
            "starting_copy_ability_room_access": True,
            "goal_game_protocol_version": GOAL_PROTOCOL_VERSION,
            "phone_protocol_version": PHONE_PROTOCOL_VERSION,
            "starting_phone_access": True,
        },
    )

    read_calls: list[list[tuple[int, int, str]]] = []
    guard_calls: list[list[tuple[int, bytes, str]]] = []

    async def fake_read(_conn: Any, reqs: list[tuple[int, int, str]]) -> list[bytes]:
        read_calls.append(reqs)
        out = []
        for addr, _size, _domain in reqs:
            if addr == COPY_ROOM_CONTEXT_ADDRESS:
                out.append(snapshot_bytes[:_size])
            elif addr == PHONE_CONTEXT_ADDRESS:
                out.append(phone_ctx_bytes)
            elif addr == GOAL_RECORD_ADDRESS:
                out.append(goal_record_bytes)
            elif addr == eu.linker.auth_token_offset:
                out.append(auth_raw)
            elif addr == PHONE_CONFIG_BUS_ADDRESS or addr == eu.extension_offset("phone_config"):
                out.append(PHONE_ENABLED_CONFIG)
            else:
                raise AssertionError(f"Unexpected read at 0x{addr:08X}")
        return out

    async def fake_guarded_write(_conn: Any, _writes: Any, guards: list[tuple[int, bytes, str]]) -> bool:
        guard_calls.append(guards)
        return True

    with patch("worlds.kirbyam.runtime_session.read", new=fake_read), \
         patch("worlds.kirbyam.runtime_session.guarded_write", new=fake_guarded_write):
        assert await sync_copy_room_ownership(ctx, lambda _c: True) is True
        assert await sync_phone_ownership(ctx, lambda _c: True) is True
        assert await poll_goal_games(ctx) == {GOAL_LOCATION_BASE}

    assert any(
        any(addr == eu.linker.auth_token_offset and domain == "ROM" for addr, _s, domain in call)
        for call in read_calls
    )
    assert all(
        any(addr == eu.linker.auth_token_offset and val == auth_raw for addr, val, _d in call)
        for call in guard_calls
    )
    ctx.send_msgs.assert_awaited_once()
    assert not any(
        req[0] in (COPY_ROOM_REQUEST_ADDRESS, PHONE_REQUEST_ADDRESS) for c in read_calls for req in c
    )


def test_build_regional_patch_parity_validator_rejects_mismatch() -> None:
    balanced = {
        "kirbyam/rom_profiles/us.json",
        "kirbyam/rom_profiles/eu.json",
        "kirbyam/rom_profiles/jp-rev1.json",
        "kirbyam/rom_profiles/us-vc.json",
        "kirbyam/rom_profiles/eu-vc.json",
        "kirbyam/data/base_patch_us.bsdiff4",
        "kirbyam/data/base_patch_eu.bsdiff4",
        "kirbyam/data/base_patch_jp-rev1.bsdiff4",
        "kirbyam/data/base_patch_us-vc.bsdiff4",
        "kirbyam/data/base_patch_eu-vc.bsdiff4",
    }
    _validate_regional_patch_parity(balanced, "kirbyam/")

    for missing in ("kirbyam/data/base_patch_eu.bsdiff4", "kirbyam/data/base_patch_us-vc.bsdiff4"):
        with pytest.raises(ValueError, match="regional profile/patch mismatch"):
            _validate_regional_patch_parity(balanced - {missing}, "kirbyam/")


def test_single_archive_selects_dedicated_vc_patches_and_preserves_vc_bytes(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    usa = load_rom_profile("us")
    eu = load_rom_profile("eu")
    us_vc = load_rom_profile("us-vc")
    eu_vc = load_rom_profile("eu-vc")

    vc_marker_offset = 0x02252C
    us_vc_clean = bytearray(_synthetic_clean_rom(us_vc))
    us_vc_clean[vc_marker_offset] = 0x05
    us_vc_post = bytearray(_synthetic_post_base_rom(us_vc))
    us_vc_post[vc_marker_offset] = 0x05

    eu_vc_clean = bytearray(_synthetic_clean_rom(eu_vc))
    eu_vc_clean[vc_marker_offset] = 0x05
    eu_vc_post = bytearray(_synthetic_post_base_rom(eu_vc))
    eu_vc_post[vc_marker_offset] = 0x05

    world = _make_world(
        AbilityRandomizationMode.option_shuffled,
        randomize_statues=True,
        starting_color_id=4,
        enemy_health_multiplier=150,
    )
    world.options.retain_ability_on_hit = SimpleNamespace(value=1)
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(88), AbilityRandomizationMode.option_shuffled, True, True,
    )

    patch_obj = KirbyAmProcedurePatch(player=1, player_name="VCSupport")
    patch_obj.write_file("base_patch_us-vc.bsdiff4", bsdiff4.diff(bytes(us_vc_clean), bytes(us_vc_post)))
    patch_obj.write_file("base_patch_eu-vc.bsdiff4", bsdiff4.diff(bytes(eu_vc_clean), bytes(eu_vc_post)))
    # Intentionally omit retail base patches so any fallback to retail would fail fast.
    write_tokens(cast(Any, world), patch_obj)
    archive = tmp_path / "vc_seed.apkirbyam"
    patch_obj.write(str(archive))

    md5_by_payload = {
        bytes(us_vc_clean): us_vc.provenance.md5.lower(),
        bytes(eu_vc_clean): eu_vc.provenance.md5.lower(),
    }

    class _FakeMd5:
        def __init__(self, payload: bytes) -> None:
            self._digest_hex = md5_by_payload.get(payload, "0" * 32)

        def hexdigest(self) -> str:
            return self._digest_hex

    monkeypatch.setattr("worlds.kirbyam.rom.hashlib.md5", lambda data: _FakeMd5(data))

    outputs: dict[str, bytes] = {}
    for region, clean_bytes in (("us-vc", bytes(us_vc_clean)), ("eu-vc", bytes(eu_vc_clean))):
        monkeypatch.setattr(
            KirbyAmProcedurePatch,
            "get_source_data_with_cache",
            classmethod(lambda cls, data_bytes=clean_bytes: data_bytes),
        )
        out_path = tmp_path / f"out_{region}.gba"
        KirbyAmProcedurePatch(str(archive)).patch(str(out_path))
        outputs[region] = out_path.read_bytes()

    us_vc_out, eu_vc_out = outputs["us-vc"], outputs["eu-vc"]
    assert us_vc_out[0xA0:0xB2] == HEALTH_ROM_TITLE.ljust(12, b"\0") + b"B8KE01"
    assert eu_vc_out[0xA0:0xB2] == HEALTH_ROM_TITLE.ljust(12, b"\0") + b"B8KP01"
    assert us_vc_out[vc_marker_offset] == 0x05
    assert eu_vc_out[vc_marker_offset] == 0x05
    assert us_vc_out[usa.linker.auth_token_offset:usa.linker.auth_token_offset + 16] == world.auth
    assert eu_vc_out[eu.linker.auth_token_offset:eu.linker.auth_token_offset + 16] == world.auth
    assert int.from_bytes(us_vc_out[usa.table_offset("boss_health_table_offset"):][0:2], "little", signed=True) == 15
    assert int.from_bytes(eu_vc_out[eu.table_offset("boss_health_table_offset"):][0:2], "little", signed=True) == 15


@pytest.mark.asyncio
async def test_client_rejects_unpatched_vc_roms() -> None:
    client = KirbyAmClient()
    for region in ("us-vc", "eu-vc", "jp-rev1"):
        profile = load_rom_profile(region)
        unpatched_ctx: Any = SimpleNamespace(bizhawk_ctx=SimpleNamespace(), rom_hash=profile.provenance.md5.lower())
        with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
             patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock):
            assert await client.validate_rom(unpatched_ctx) is False
        mock_read.assert_not_awaited()


@pytest.mark.asyncio
async def test_client_enforces_b8kj_software_version_guard() -> None:
    jp = load_rom_profile("jp-rev1")
    health_word = (HEALTH_CONFIG_MAGIC | (10 << 8) | 6).to_bytes(4, "little")

    client = KirbyAmClient()
    ctx_v0: Any = SimpleNamespace(bizhawk_ctx=SimpleNamespace(), rom_hash="0" * 32)
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock):
        mock_read.side_effect = [[HEALTH_ROM_TITLE, b"B8KJ", b"01"], [b"\x00"]]
        assert await client.validate_rom(ctx_v0) is False

    ctx_v1: Any = SimpleNamespace(bizhawk_ctx=SimpleNamespace(), rom_hash="1" * 32)
    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock):
        mock_read.side_effect = [
            [HEALTH_ROM_TITLE, b"B8KJ", b"01"],
            [b"\x01"],
            [health_word],
            [b"A" * 16],
            [b"\x00\xf0\x00\xf8"],
        ]
        assert await client.validate_rom(ctx_v1) is True
        assert ctx_v1.kirbyam_rom_profile == jp


def test_single_archive_patches_jp_rev1_and_rejects_v0(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    jp = load_rom_profile("jp-rev1")
    jp_clean = _synthetic_clean_rom(jp)
    jp_post = _synthetic_post_base_rom(jp)
    world = _make_world(AbilityRandomizationMode.option_shuffled, starting_color_id=5, enemy_health_multiplier=150)
    patch_obj = KirbyAmProcedurePatch(player=1, player_name="JPR1")
    patch_obj.write_file("base_patch_jp-rev1.bsdiff4", bsdiff4.diff(jp_clean, jp_post))
    write_tokens(cast(Any, world), patch_obj)
    archive = tmp_path / "jp.apkirbyam"
    patch_obj.write(str(archive))

    monkeypatch.setattr(KirbyAmProcedurePatch, "get_source_data_with_cache", classmethod(lambda cls: jp_clean))
    out_path = tmp_path / "out_jp.gba"
    KirbyAmProcedurePatch(str(archive)).patch(str(out_path))
    jp_out = out_path.read_bytes()
    assert jp_out[0xA0:0xB2] == HEALTH_ROM_TITLE.ljust(12, b"\0") + b"B8KJ01"
    assert jp_out[0xBC] == 1
    assert jp_out[jp.linker.auth_token_offset:jp.linker.auth_token_offset + 16] == world.auth
    assert jp_out[jp.linker.starting_color_config_offset] == 5
    assert int.from_bytes(jp_out[jp.table_offset("boss_health_table_offset"):][0:2], "little", signed=True) == 15

    jp_v0 = bytearray(jp_clean)
    jp_v0[0xBC] = 0
    monkeypatch.setattr(KirbyAmProcedurePatch, "get_source_data_with_cache", classmethod(lambda cls: bytes(jp_v0)))
    with pytest.raises(ValueError, match="Unsupported KirbyAM base ROM"):
        KirbyAmProcedurePatch(str(archive)).patch(str(tmp_path / "out_v0.gba"))


@pytest.mark.parametrize("region", ["eu", "eu-vc", "jp-rev1"])
def test_reward_art_config_relocates_minor_chest_keys_for_eu_and_jp(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, region: str,
) -> None:
    import struct
    from BaseClasses import Item, ItemClassification
    from ..data import LocationCategory, data
    from ..locations import KirbyAmLocation
    from ..reward_art_config import (
        REWARD_ART_CONFIG_MAGIC,
        REWARD_ART_CONFIG_VARIANT_OFFSET,
        reward_art_location_key,
    )
    from ..reward_art_types import RewardArt

    profile = load_rom_profile(region)
    clean = _synthetic_clean_rom(profile)
    post = _synthetic_post_base_rom(profile)
    world = _make_world(AbilityRandomizationMode.option_off)

    minor_meta = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    assert minor_meta.source_rom_offset is not None
    minor_loc = KirbyAmLocation(1, minor_meta.label, minor_meta.location_id, key=minor_meta.name)
    minor_loc.place_locked_item(Item("Bomb Trap", ItemClassification.trap, 3860702, 1))

    switch_meta = data.locations["HUB_SWITCH_MOONLIGHT"]
    switch_loc = KirbyAmLocation(1, switch_meta.label, switch_meta.location_id, key=switch_meta.name)
    switch_loc.place_locked_item(Item("Candy Trap", ItemClassification.trap, 3860703, 1))

    patch_obj = KirbyAmProcedurePatch(player=1, player_name=f"Art_{region}")
    patch_obj.write_file(base_patch_member_name(region), bsdiff4.diff(clean, post))
    write_tokens(cast(Any, world), patch_obj, filled_locations=[minor_loc, switch_loc])
    archive = tmp_path / f"art_{region}.apkirbyam"
    patch_obj.write(str(archive))

    if region == "eu-vc":
        class _Md5Override:
            def __init__(self, payload: bytes) -> None:
                self._hex = profile.provenance.md5.lower() if payload == clean else "0" * 32

            def hexdigest(self) -> str:
                return self._hex

        monkeypatch.setattr("worlds.kirbyam.rom.hashlib.md5", lambda payload: _Md5Override(payload))

    monkeypatch.setattr(KirbyAmProcedurePatch, "get_source_data_with_cache", classmethod(lambda cls: clean))
    out_path = tmp_path / f"art_{region}.gba"
    KirbyAmProcedurePatch(str(archive)).patch(str(out_path))
    patched = out_path.read_bytes()

    cfg_off = profile.extension_offset("reward_art_config")
    magic, count = struct.unpack_from("<4sI", patched, cfg_off)
    assert magic == REWARD_ART_CONFIG_MAGIC
    assert count == 2
    keys = list(struct.unpack_from("<2I", patched, cfg_off + 8))
    assert keys == sorted(keys)

    minor_idx = DEFAULT_ROM_PROFILE.minor_chest_source_ptrs.index(0x08000000 + minor_meta.source_rom_offset)
    expected_minor_offset = profile.minor_chest_source_ptrs[minor_idx] - profile.linker.rom_base
    expected_minor_key = (int(LocationCategory.MINOR_CHEST) << 24) | expected_minor_offset
    expected_switch_key = reward_art_location_key(switch_meta)
    assert expected_switch_key is not None
    assert set(keys) == {expected_minor_key, expected_switch_key}
    for index in range(count):
        assert patched[cfg_off + REWARD_ART_CONFIG_VARIANT_OFFSET + index] == RewardArt.TRAP


@pytest.mark.asyncio
@pytest.mark.parametrize("region", ["eu", "eu-vc", "jp-rev1"])
async def test_client_minor_chest_event_ring_maps_eu_and_jp_source_ptrs(
    mock_bizhawk_context: Any, region: str,
) -> None:
    from ..data import data

    profile = load_rom_profile(region)
    target = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_02"]
    assert target.source_rom_offset is not None and target.location_id is not None
    idx = DEFAULT_ROM_PROFILE.minor_chest_source_ptrs.index(0x08000000 + target.source_rom_offset)
    regional_ptr = profile.minor_chest_source_ptrs[idx]

    client = KirbyAmClient()
    client.initialize_client()
    mock_bizhawk_context.kirbyam_rom_profile = profile
    mock_bizhawk_context.checked_locations = set()
    ring = regional_ptr.to_bytes(4, "little").ljust(32, b"\0")

    with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
         patch.object(mock_bizhawk_context, "send_msgs", new_callable=AsyncMock) as mock_send:
        mock_read.return_value = [(1).to_bytes(4, "little"), ring]
        await client._poll_minor_chest_locations(mock_bizhawk_context)

    mock_send.assert_awaited_once_with([{"cmd": "LocationChecks", "locations": [target.location_id]}])
    assert not client._logged_unknown_minor_chest_source_ptrs


@pytest.mark.asyncio
@pytest.mark.parametrize("region", ["us", "eu", "jp-rev1", "us-vc", "eu-vc"])
async def test_client_rejects_unpatched_base_roms_by_mgba_crc32(region: str) -> None:
    profile = load_rom_profile(region)
    client = KirbyAmClient()
    crc_unpadded = hex(int(profile.provenance.crc32, 16))[2:]
    for candidate_hash in (profile.provenance.crc32.lower(), crc_unpadded):
        ctx: Any = SimpleNamespace(bizhawk_ctx=SimpleNamespace(), rom_hash=candidate_hash)
        with patch("worlds.kirbyam.client.bizhawk.read", new_callable=AsyncMock) as mock_read, \
             patch("worlds.kirbyam.client.bizhawk.display_message", new_callable=AsyncMock) as display:
            assert await client.validate_rom(ctx) is False
        mock_read.assert_not_awaited()
        if display.await_args is not None:
            assert "base ROM detected" in display.await_args.args[1]
        client._last_validation_failure_reason = None
