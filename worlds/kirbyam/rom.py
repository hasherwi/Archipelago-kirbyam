"""ROM patch support for Kirby & The Amazing Mirror.

The world emits AP procedure patches that apply:
- the shipped KirbyAM base bsdiff patch artifact
- per-seed enemy-health table scaling
- per-seed token writes (auth token and selected runtime feature writes)
- strict disabled Phone base and exact per-seed intent checks after all mutations

Issue #338 adds deterministic enemy copy-ability remap token writes for
non-off enemy randomization modes.
Issue #880 scales native enemy/miniboss/boss HP tables after the shared base
patch is applied, so all native table consumers see the same per-seed values.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any
from zipfile import ZipFile

import bsdiff4  # type: ignore[import-untyped]
from settings import get_settings
from worlds.Files import APPatchExtension, APProcedurePatch, APTokenMixin, APTokenTypes

from .area_boss_goal import (
    AREA_BOSS_GOAL_CONFIG_OFF,
    AREA_BOSS_GOAL_CONFIG_ROM_OFFSET,
    encode_area_boss_goal_config,
)
from .conditional_routes import CANDY_FUSE as candy912_fuse
from .colors import encode_color_config
from .player_palettes import (
    PLAYER_PALETTE_EMPTY_TABLE,
    PLAYER_PALETTE_TABLE_ROM_OFFSET,
    encode_player_palette_table,
)
from .data import data
from .enemy_ability_data import (
    ABILITY_SOURCES, GATEABLE_ENEMY_COPY_ABILITIES, runtime_ability_mask,
)
from .enemy_ability_runtime_patch import (
    STATUE_CONFIG_EMPTY, STATUE_CONFIG_ROM_OFFSET, STATUE_SLOT_ADDRESSES,
    build_statue_seed_config,
    build_enemy_copy_runtime_patch_writes,
    build_enemy_source_runtime_config,
    ENEMY_SOURCE_CONFIG_ROM_OFFSET,
    ENEMY_SOURCE_CONFIG_LEGACY,
    build_statue_runtime_allowed_mask,
    statue_slot_addresses,
)
from .enemy_health_scaling import (
    BOSS_HEALTH_DIFFICULTY_COUNT,
    BOSS_HEALTH_ROW_COUNT,
    BOSS_METER_DIFFICULTY_COUNT,
    BOSS_METER_ROW_COUNT,
    DARK_MIND_FORM1_HEALTH_DIFFICULTY_COUNT,
    DARK_MIND_FORM1_METER_DIFFICULTY_COUNT,
    DARK_MIND_FORM1_METER_ROW_COUNT,
    DARK_MIND_FORM1_ROW_COUNT,
    ENEMY_HEALTH_MULTIPLIER_DEFAULT,
    ENEMY_HEALTH_MULTIPLIER_MAX,
    ENEMY_HEALTH_MULTIPLIER_MIN,
    REGULAR_ENEMY_COUNT,
    REGULAR_ENEMY_ENTRY_SIZE,
    REGULAR_ENEMY_HP_OFFSET,
    REGULAR_ENEMY_METER_ENTRY_COUNT,
    scale_enemy_health_tables,
    scale_hp_value,
)
from .item_sanity import (
    ITEM_SANITY_CONFIG_ROM_OFFSET,
    build_item_sanity_config,
    validate_item_sanity_base_bytes,
)
from .options import AbilityRandomizationMode
from .phone_protocol import (
    PHONE_CONFIG_FILE, PHONE_CONFIG_OFFSET, PHONE_DISABLED_CONFIG, PHONE_ENABLED_CONFIG, validate_phone_patch_intent,
)
from .retain_ability import (
    RETAIN_ABILITY_CONFIG_OFF, RETAIN_ABILITY_CONFIG_ROM_OFFSET, retain_ability_config_bytes,
)
from .reward_art_config import (
    REWARD_ART_CONFIG_EMPTY,
    REWARD_ART_CONFIG_ROM_OFFSET,
    REWARD_ART_CONFIG_SIZE,
    build_reward_art_config,
    relocate_reward_art_config,
)
from .room_transition_rom import ROOM_RANDO_CONFIG_OFF, ROOM_TRANSITIONS_FILE, apply_room_transitions_to_rom
from .rom_profile import (
    DEFAULT_ROM_PROFILE,
    RomProfile,
    base_patch_member_name,
    detect_rom_profile_from_bytes,
    load_rom_profile_by_md5,
    supported_rom_md5s,
)
from .battery_capacity import BATTERY_CAPACITY_CONFIG_ALWAYS_ON
from .ability_decay import (
    ABILITY_DECAY_CONFIG_OFF,
    ABILITY_DECAY_CONFIG_ROM_OFFSET,
    ABILITY_DECAY_DEFAULT_TIMER,
    ABILITY_DECAY_DEFAULT_TRANSITIONS,
    ABILITY_DECAY_MODE_OFF,
    encode_ability_decay_config,
)
from .dark_mind_eye_skip import (
    DARK_MIND_EYE_SKIP_CONFIG_OFF,
    DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET,
    dark_mind_eye_skip_config_bytes,
    skip_to_dark_mind_eye_enabled,
)
from .miniboss_checks import (
    MINIBOSS_CONFIG_OFF,
    MINIBOSS_CONFIG_ROM_OFFSET,
    miniboss_checks_enabled,
    miniboss_config_bytes,
)
from .vitality import HEALTH_CONFIG_MAGIC, HEALTH_ROM_TITLE

if TYPE_CHECKING:
    from BaseClasses import Location
    from . import KirbyAmWorld


# Fixed per-seed words reserved by kirby_ap_payload/linker.ld. Starting color
# is consumed before CreateKirby so the first gameplay palette is correct. The
# gate and statue masks retain their existing offsets for patch compatibility.
AREA_KEYS_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.linker.area_keys_config_offset
AREA_KEYS_CONFIG_OFF = 0x414B0100
AREA_KEYS_CONFIG_ON = 0x414B0101
RANDOM_STARTING_MIRROR_CONFIG_BIT = 0x2
STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT = 4
COMBINED_AREA_KEY_HUB_CONFIG_BIT = 8

HEALTH_INITIAL_ROM_OFFSET = DEFAULT_ROM_PROFILE.linker.health_config_offset
STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET = DEFAULT_ROM_PROFILE.linker.starting_color_config_offset
ABILITY_GATE_MASK_INITIAL_ROM_OFFSET = DEFAULT_ROM_PROFILE.linker.ability_gate_mask_config_offset
ABILITY_RANDOMIZATION_MINNY_ROM_OFFSET = DEFAULT_ROM_PROFILE.linker.minny_config_offset
ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET = (
    DEFAULT_ROM_PROFILE.linker.statue_allowed_mask_config_offset
)
ENEMY_HEALTH_MULTIPLIER_FILE = "enemy_health_multiplier.bin"
ROOM_VISIT_ART_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("visit_room_art_config")
ROOM_VISIT_ART_CORE_ONLY = b"APR0"
ROOM_VISIT_ART_ALL = b"APR1"


_S16_SIZE = 2
_MAX_UNSIGNED_16 = 0xFFFF
_CANONICAL_ENEMY_ABILITY_OFFSETS: frozenset[int] = frozenset(
    address for source in ABILITY_SOURCES for address in source.addresses
)
_CANONICAL_STATUE_INDEX_BY_OFFSET: dict[int, int] = {
    offset: idx for idx, offset in enumerate(STATUE_SLOT_ADDRESSES)
}


def _detect_base_rom_profile(rom: bytes) -> RomProfile:
    """Resolve the regional profile of a clean base ROM from MD5 or GBA header."""
    profile = load_rom_profile_by_md5(hashlib.md5(rom).hexdigest())
    if profile is None:
        profile = detect_rom_profile_from_bytes(rom)
    if profile is None:
        raise ValueError(
            "Unsupported KirbyAM base ROM; expected a supported North American (B8KE) retail/VC, "
            "European (B8KP) retail/VC, or Japanese Rev 1 (B8KJ v1) ROM."
        )
    return profile


def _resolve_rom_profile(rom: bytes) -> RomProfile:
    """Resolve the active regional profile for an intermediate or patched ROM buffer.

    Synthetic unit-test buffers without a recognized cartridge header fall back to
    ``DEFAULT_ROM_PROFILE``, while ``_detect_base_rom_profile`` and
    ``apply_regional_base_patch`` enforce strict base/post-base header checks.
    """
    detected = detect_rom_profile_from_bytes(rom)
    return detected if detected is not None else DEFAULT_ROM_PROFILE


def _scale_s16_table_at(rom: bytearray, offset: int, entry_count: int, percent: int) -> None:
    for index in range(entry_count):
        entry_offset = offset + index * _S16_SIZE
        native_hp = int.from_bytes(rom[entry_offset:entry_offset + _S16_SIZE], "little", signed=True)
        scaled_hp = scale_hp_value(native_hp, percent)
        if scaled_hp != native_hp:
            rom[entry_offset:entry_offset + _S16_SIZE] = scaled_hp.to_bytes(_S16_SIZE, "little", signed=True)


def _scale_meter_coefficients_at(
    rom: bytearray,
    native_rom: bytes,
    offset: int,
    entry_count: int,
    hp_offset: int,
    hp_stride: int,
) -> None:
    for index in range(entry_count):
        entry_offset = offset + index * _S16_SIZE
        native_coefficient = int.from_bytes(native_rom[entry_offset:entry_offset + _S16_SIZE], "little")
        health_offset = hp_offset + index * hp_stride
        native_hp = int.from_bytes(native_rom[health_offset:health_offset + _S16_SIZE], "little", signed=True)
        if native_coefficient == 0 or native_hp <= 0:
            continue

        scaled_hp = int.from_bytes(rom[health_offset:health_offset + _S16_SIZE], "little", signed=True)
        native_product = native_coefficient * native_hp
        scaled = (native_product + scaled_hp // 2) // scaled_hp
        max_fill = min(127, (native_product + 255) // 256)
        max_coefficient = min(_MAX_UNSIGNED_16, max_fill * 256 // scaled_hp)
        scaled = min(max_coefficient, max(1, scaled))
        if scaled != native_coefficient:
            rom[entry_offset:entry_offset + _S16_SIZE] = scaled.to_bytes(_S16_SIZE, "little")


def _scale_enemy_health_tables_for_profile(rom: bytes, percent: int, profile: RomProfile) -> bytes:
    """Scale native enemy HP and meter tables at the offsets declared by *profile*."""
    if profile.base_region == DEFAULT_ROM_PROFILE.region:
        return scale_enemy_health_tables(rom, percent)

    scale_hp_value(1, percent)
    tables = profile.enemy_health_table_offsets()
    required_size = max(
        tables.boss_health + BOSS_HEALTH_ROW_COUNT * BOSS_HEALTH_DIFFICULTY_COUNT * _S16_SIZE,
        tables.dark_mind_form1_health
        + DARK_MIND_FORM1_ROW_COUNT * DARK_MIND_FORM1_HEALTH_DIFFICULTY_COUNT * _S16_SIZE,
        tables.regular_enemy
        + (REGULAR_ENEMY_COUNT - 1) * REGULAR_ENEMY_ENTRY_SIZE
        + REGULAR_ENEMY_HP_OFFSET
        + _S16_SIZE,
        tables.regular_enemy_meter + REGULAR_ENEMY_METER_ENTRY_COUNT * _S16_SIZE,
        tables.boss_meter + BOSS_METER_ROW_COUNT * BOSS_METER_DIFFICULTY_COUNT * _S16_SIZE,
        tables.dark_mind_form1_meter
        + DARK_MIND_FORM1_METER_ROW_COUNT * DARK_MIND_FORM1_METER_DIFFICULTY_COUNT * _S16_SIZE,
    )
    if len(rom) < required_size:
        raise ValueError(
            f"ROM is too small for KirbyAM enemy-health tables: "
            f"{len(rom):#x} < {required_size:#x}"
        )
    if percent == ENEMY_HEALTH_MULTIPLIER_DEFAULT:
        return rom

    scaled_rom = bytearray(rom)
    _scale_s16_table_at(
        scaled_rom, tables.boss_health, BOSS_HEALTH_ROW_COUNT * BOSS_HEALTH_DIFFICULTY_COUNT, percent,
    )
    _scale_s16_table_at(
        scaled_rom,
        tables.dark_mind_form1_health,
        DARK_MIND_FORM1_ROW_COUNT * DARK_MIND_FORM1_HEALTH_DIFFICULTY_COUNT,
        percent,
    )
    for object_type in range(REGULAR_ENEMY_COUNT):
        hp_offset = tables.regular_enemy + object_type * REGULAR_ENEMY_ENTRY_SIZE + REGULAR_ENEMY_HP_OFFSET
        native_hp = int.from_bytes(scaled_rom[hp_offset:hp_offset + _S16_SIZE], "little", signed=True)
        scaled_hp = scale_hp_value(native_hp, percent)
        if scaled_hp != native_hp:
            scaled_rom[hp_offset:hp_offset + _S16_SIZE] = scaled_hp.to_bytes(_S16_SIZE, "little", signed=True)

    _scale_meter_coefficients_at(
        scaled_rom, rom, tables.regular_enemy_meter, REGULAR_ENEMY_METER_ENTRY_COUNT,
        tables.regular_enemy + REGULAR_ENEMY_HP_OFFSET, REGULAR_ENEMY_ENTRY_SIZE,
    )
    _scale_meter_coefficients_at(
        scaled_rom, rom, tables.boss_meter, BOSS_METER_ROW_COUNT * BOSS_METER_DIFFICULTY_COUNT,
        tables.boss_health, _S16_SIZE,
    )
    _scale_meter_coefficients_at(
        scaled_rom,
        rom,
        tables.dark_mind_form1_meter,
        DARK_MIND_FORM1_METER_ROW_COUNT * DARK_MIND_FORM1_METER_DIFFICULTY_COUNT,
        tables.dark_mind_form1_health,
        _S16_SIZE,
    )
    return bytes(scaled_rom)


def _translate_canonical_offset(offset: int, length: int, profile: RomProfile) -> int:
    """Relocate a canonical USA token span onto *profile*, failing closed on unmapped writes."""
    if profile.base_region == DEFAULT_ROM_PROFILE.region:
        return offset
    if length <= 0:
        raise ValueError(f"Token length must be positive when relocating 0x{offset:06X}")

    default_ext = DEFAULT_ROM_PROFILE.linker.extension_offset
    default_ext_end = default_ext + DEFAULT_ROM_PROFILE.linker.extension_limit
    if default_ext <= offset and offset + length <= default_ext_end:
        return profile.linker.extension_offset + (offset - default_ext)

    default_auth = DEFAULT_ROM_PROFILE.linker.auth_token_offset
    if default_auth <= offset and offset + length <= default_auth + 16:
        return profile.linker.auth_token_offset + (offset - default_auth)

    default_cfg = DEFAULT_ROM_PROFILE.linker.ap_config_offset
    if default_cfg <= offset and offset + length <= default_cfg + 24:
        return profile.linker.ap_config_offset + (offset - default_cfg)

    default_r16 = DEFAULT_ROM_PROFILE.room16_switch_timer_offset
    if default_r16 <= offset and offset + length <= default_r16 + 2:
        return profile.room16_switch_timer_offset + (offset - default_r16)

    if length == 1 and offset in _CANONICAL_ENEMY_ABILITY_OFFSETS:
        return profile.enemy_ability_table_base_offset + (offset - DEFAULT_ROM_PROFILE.enemy_ability_table_base_offset)

    if length == 1 and offset in _CANONICAL_STATUE_INDEX_BY_OFFSET:
        return statue_slot_addresses(profile)[_CANONICAL_STATUE_INDEX_BY_OFFSET[offset]]

    raise ValueError(
        f"Cannot relocate unmapped token write at 0x{offset:06X} (len={length}) for region {profile.region!r}"
    )


def _apply_relocated_token(
    rom_data: bytearray,
    token_type: int,
    offset: int,
    data_bytes: bytes,
    profile: RomProfile,
) -> None:
    if token_type in (APTokenTypes.AND_8, APTokenTypes.OR_8, APTokenTypes.XOR_8):
        target = _translate_canonical_offset(offset, 1, profile)
        arg = data_bytes[0]
        if token_type == APTokenTypes.AND_8:
            rom_data[target] &= arg
        elif token_type == APTokenTypes.OR_8:
            rom_data[target] |= arg
        else:
            rom_data[target] ^= arg
        return
    if token_type in (APTokenTypes.COPY, APTokenTypes.RLE):
        length = int.from_bytes(data_bytes[:4], "little")
        value = int.from_bytes(data_bytes[4:], "little")
        dst = _translate_canonical_offset(offset, length, profile)
        if token_type == APTokenTypes.COPY:
            src = _translate_canonical_offset(value, length, profile)
            rom_data[dst:dst + length] = rom_data[src:src + length]
        else:
            rom_data[dst:dst + length] = bytes([value] * length)
        return
    if token_type == APTokenTypes.WRITE:
        dst = _translate_canonical_offset(offset, len(data_bytes), profile)
        if offset == REWARD_ART_CONFIG_ROM_OFFSET and len(data_bytes) == REWARD_ART_CONFIG_SIZE:
            data_bytes = relocate_reward_art_config(data_bytes, profile)
        rom_data[dst:dst + len(data_bytes)] = data_bytes
        return
    raise ValueError(f"Unknown token type {token_type}")


def _initial_ability_gate_mask(world: "KirbyAmWorld") -> int:
    """Return the seed's gateable ability-ID mask, or zero when gating is off."""
    if hasattr(world, "_active_gateable_abilities"):
        return runtime_ability_mask(world._active_gateable_abilities())

    gating_opt = getattr(getattr(world, "options", None), "ability_gating", True)
    gating = bool(getattr(gating_opt, "value", gating_opt))
    master_opt = getattr(getattr(world, "options", None), "gate_master_ability", False)
    gate_master = bool(getattr(master_opt, "value", master_opt))
    names: tuple[str, ...] = (GATEABLE_ENEMY_COPY_ABILITIES if gating else ()) + (("Master",) if gate_master else ())
    return runtime_ability_mask(names)


MASTER_GATE_INFO_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("master_gate_info")
MASTER_GATE_INFO_MARKER = b"APM1"


@dataclass(frozen=True)
class BaseAbiCheck:
    """One declarative base-patch byte precondition checked before seed token writes."""

    offset_for_profile: Callable[[RomProfile], int]
    expected: bytes
    error_message: str


_BASE_ABI_CHECKS: dict[str, BaseAbiCheck] = {
    "production_phone_disabled": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("phone_config"),
        expected=PHONE_DISABLED_CONFIG,
        error_message=(
            "KirbyAM production Phone must remain disabled with the exact APPHN01 marker and zero enable word; "
            "rebuild the base patch and regenerate the seed"
        ),
    ),
    "area_keys": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.linker.area_keys_config_offset,
        expected=AREA_KEYS_CONFIG_ON.to_bytes(4, "little"),
        error_message="Area Keys config marker missing from base patch; rebuild the base patch",
    ),
    "room16_timer": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.room16_switch_timer_offset,
        expected=bytes(2),
        error_message="Room16 native switch timer differs from the expected base",
    ),
    "enemy_source": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("enemy_source_config"),
        expected=ENEMY_SOURCE_CONFIG_LEGACY.to_bytes(4, "little") + bytes(32),
        error_message="Enemy source config marker missing from base patch; rebuild the base patch",
    ),
    "statue_seed": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("world_statue_config"),
        expected=STATUE_CONFIG_EMPTY,
        error_message="Statue assignment marker missing from base patch; rebuild the base patch",
    ),
    "room_visit_art": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("visit_room_art_config"),
        expected=ROOM_VISIT_ART_CORE_ONLY,
        error_message="RoomSanity reward sprite config missing from base patch; rebuild the base patch",
    ),
    "candy912_fuse": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("candy912_config"),
        expected=candy912_fuse.STOCK_CONFIG,
        error_message="Candy 9-12 fuse marker missing from base patch; rebuild the base patch",
    ),
    "retain_ability": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("retain_ability_config"),
        expected=RETAIN_ABILITY_CONFIG_OFF,
        error_message="Retain Ability on Hit config marker missing from base patch; rebuild the base patch",
    ),
    "area_boss_goal": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("area_boss_goal_config"),
        expected=AREA_BOSS_GOAL_CONFIG_OFF,
        error_message="Area Boss goal config marker missing from base patch; rebuild the base patch",
    ),
    "reward_art": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("reward_art_config"),
        expected=REWARD_ART_CONFIG_EMPTY,
        error_message="Location reward art config missing from base patch; rebuild the base patch",
    ),
    "battery_capacity": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("battery_capacity_config"),
        expected=BATTERY_CAPACITY_CONFIG_ALWAYS_ON,
        error_message="Progressive Cell Battery config marker missing from base patch; rebuild the base patch",
    ),
    "player_palette_table": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("player_palette_table"),
        expected=PLAYER_PALETTE_EMPTY_TABLE[:16],
        error_message="Player palette table marker missing from base patch; rebuild the base patch",
    ),
    "ability_decay": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("ability_decay_config"),
        expected=ABILITY_DECAY_CONFIG_OFF,
        error_message="Ability Decay config marker missing from base patch; rebuild the base patch",
    ),
    "master_gate_info": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("master_gate_info"),
        expected=MASTER_GATE_INFO_MARKER,
        error_message="Master Ability gate marker missing from base patch; rebuild the base patch",
    ),
    "dark_mind_eye_skip_config": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("dark_mind_eye_skip_config"),
        expected=DARK_MIND_EYE_SKIP_CONFIG_OFF,
        error_message="Dark Mind Eye skip config marker missing from base patch; rebuild the base patch",
    ),
    "miniboss_config": BaseAbiCheck(
        offset_for_profile=lambda profile: profile.extension_offset("miniboss_config"),
        expected=MINIBOSS_CONFIG_OFF,
        error_message="Mini-Boss Checks config marker missing from base patch; rebuild the base patch",
    ),
}


def _validate_base_abi(rom: bytes, check_name: str) -> bytes:
    spec = _BASE_ABI_CHECKS[check_name]
    profile = _resolve_rom_profile(rom)
    offset = spec.offset_for_profile(profile)
    if rom[offset:offset + len(spec.expected)] != spec.expected:
        raise ValueError(spec.error_message)
    return rom


def _validate_all_base_abi(rom: bytes, check_names: Sequence[str]) -> bytes:
    for check_name in check_names:
        _validate_base_abi(rom, check_name)
    return rom


class KirbyAmPatchExtension(APPatchExtension):
    """KirbyAM-specific AP procedure steps used while applying `.apkirbyam`."""

    game = "Kirby & The Amazing Mirror"

    @staticmethod
    def apply_regional_base_patch(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Detect the base ROM region and apply the matching regional base patch."""
        profile = _detect_base_rom_profile(rom)
        member = base_patch_member_name(profile.region)
        try:
            patch_bytes = caller.get_file(member)
        except (KeyError, FileNotFoundError) as exc:
            raise ValueError(
                f"Missing base patch '{member}' for ROM region '{profile.region}'; regenerate the seed."
            ) from exc
        patched = bytes(bsdiff4.patch(rom, patch_bytes))
        post_profile = detect_rom_profile_from_bytes(patched)
        if (
            post_profile is None
            or post_profile.base_region != profile.base_region
            or post_profile.provenance.game_code != profile.provenance.game_code
            or post_profile.provenance.maker_code != profile.provenance.maker_code
            or post_profile.provenance.software_version != profile.provenance.software_version
        ):
            raise ValueError(
                f"Base patch '{member}' produced an incompatible ROM header for region '{profile.region}'."
            )
        return patched

    @staticmethod
    def apply_tokens(caller: APProcedurePatch, rom: bytes, token_file: str) -> bytes:
        """Apply token writes, relocating canonical USA offsets when patching another region."""
        profile = _resolve_rom_profile(rom)
        if profile.base_region == DEFAULT_ROM_PROFILE.region:
            return APPatchExtension.apply_tokens(caller, rom, token_file)

        token_data = caller.get_file(token_file)
        rom_data = bytearray(rom)
        token_count = int.from_bytes(token_data[0:4], "little")
        bpr = 4
        for _ in range(token_count):
            token_type = token_data[bpr]
            offset = int.from_bytes(token_data[bpr + 1:bpr + 5], "little")
            size = int.from_bytes(token_data[bpr + 5:bpr + 9], "little")
            entry_data = token_data[bpr + 9:bpr + 9 + size]
            _apply_relocated_token(rom_data, token_type, offset, entry_data, profile)
            bpr += 9 + size
        return bytes(rom_data)

    @staticmethod
    def validate_production_phone_disabled(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject noncanonical Phone artifacts without repairing or enabling them."""
        return _validate_base_abi(rom, "production_phone_disabled")

    @staticmethod
    def validate_phone_seed_config(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Compare final bytes with explicit seed intent; never repair the base.

        Generation profile admission precedes writing this archive intent.
        """
        profile = _resolve_rom_profile(rom)
        offset = profile.extension_offset("phone_config")
        try:
            expected = validate_phone_patch_intent(caller.get_file(PHONE_CONFIG_FILE))
        except (KeyError, FileNotFoundError) as exc:
            raise ValueError("missing Phone patch intent; regenerate the seed") from exc
        if rom[offset:offset + len(expected)] != expected:
            raise ValueError("Phone ROM differs from seed intent; regenerate the seed")
        return rom

    @staticmethod
    def validate_area_keys_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches before per-seed tokens conceal their ABI."""
        return _validate_base_abi(rom, "area_keys")

    @staticmethod
    def validate_room16_timer_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Room 16 switch-timer ABI."""
        return _validate_base_abi(rom, "room16_timer")

    @staticmethod
    def validate_enemy_source_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Require the native source-policy ABI before applying seed tokens."""
        return _validate_base_abi(rom, "enemy_source")

    @staticmethod
    def validate_statue_seed_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the statue-room seed ABI."""
        return _validate_base_abi(rom, "statue_seed")

    @staticmethod
    def validate_room_visit_art_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """A new seed token must not conceal a base lacking the native art hook."""
        return _validate_base_abi(rom, "room_visit_art")

    @staticmethod
    def validate_candy912_fuse_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Candy room 912 fuse hook."""
        return _validate_base_abi(rom, "candy912_fuse")

    @staticmethod
    def validate_retain_ability_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Retain Ability on Hit ABI."""
        return _validate_base_abi(rom, "retain_ability")

    @staticmethod
    def validate_area_boss_goal_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Area Boss Goal ABI."""
        return _validate_base_abi(rom, "area_boss_goal")

    @staticmethod
    def validate_room_rando_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Room Transition Randomizer ABI."""
        profile = _resolve_rom_profile(rom)
        offset = profile.extension_offset("room_rando_config")
        if rom[offset:offset + len(ROOM_RANDO_CONFIG_OFF)] != ROOM_RANDO_CONFIG_OFF:
            raise ValueError("Room transition config marker missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_battery_capacity_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Progressive Cell Battery ABI."""
        return _validate_base_abi(rom, "battery_capacity")

    @staticmethod
    def validate_player_palette_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Player Custom Palette table ABI."""
        return _validate_base_abi(rom, "player_palette_table")

    @staticmethod
    def validate_ability_decay_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Ability Decay config ABI."""
        return _validate_base_abi(rom, "ability_decay")

    @staticmethod
    def validate_master_gate_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Master Ability gate ABI."""
        return _validate_base_abi(rom, "master_gate_info")

    @staticmethod
    def validate_dark_mind_eye_skip_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Dark Mind Eye skip config ABI."""
        return _validate_base_abi(rom, "dark_mind_eye_skip_config")

    @staticmethod
    def validate_miniboss_checks_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Mini-Boss Checks config ABI."""
        return _validate_base_abi(rom, "miniboss_config")

    @staticmethod
    def validate_reward_art_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject a stale base before seed tokens can conceal its missing marker."""
        return _validate_base_abi(rom, "reward_art")

    @staticmethod
    def validate_item_sanity_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Item Sanity hook/config ABI."""
        validate_item_sanity_base_bytes(rom, _resolve_rom_profile(rom))
        return rom

    @staticmethod
    def finalize_health_header(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Version the ROM contract and recalculate the GBA header checksum."""
        from .vitality import decode_health_config
        profile = _resolve_rom_profile(rom)
        offset = profile.linker.health_config_offset
        decode_health_config(int.from_bytes(rom[offset:offset + 4], "little"))
        result = bytearray(rom)
        result[0xA0:0xAC] = HEALTH_ROM_TITLE.ljust(12, b"\0")
        result[0xBD] = (-sum(result[0xA0:0xBD]) - 0x19) & 0xFF
        return bytes(result)

    @staticmethod
    def apply_enemy_health_scaling(
        caller: APProcedurePatch,
        rom: bytes,
        multiplier_file: str,
    ) -> bytes:
        """Scale native enemy HP tables using the seed-resolved percentage."""
        multiplier_data = caller.get_file(multiplier_file)
        if len(multiplier_data) != 2:
            raise ValueError(
                "KirbyAM enemy-health multiplier metadata must contain exactly "
                f"2 bytes, got {len(multiplier_data)}"
            )

        percent = int.from_bytes(multiplier_data, "little")
        profile = _resolve_rom_profile(rom)
        return _scale_enemy_health_tables_for_profile(rom, percent, profile)

    @staticmethod
    def apply_room_transitions(
        caller: APProcedurePatch,
        rom: bytes,
        transitions_file: str,
    ) -> bytes:
        """Apply randomized room transitions and clear pause-map arrows and AREA-X badges when enabled."""
        try:
            raw = caller.get_file(transitions_file)
        except (KeyError, FileNotFoundError):
            return rom
        payload = json.loads(raw.decode("utf-8"))
        if not payload.get("enabled"):
            return rom
        profile = _resolve_rom_profile(rom)
        return apply_room_transitions_to_rom(rom, payload, profile)


_BASE_ROM_PROMPT: ContextVar[bool | None] = ContextVar("kirbyam_base_rom_prompt", default=None)


@contextmanager
def base_rom_prompt(allowed: bool) -> Iterator[None]:
    """Use a launcher's explicit GUI policy only for its current patch call."""
    token = _BASE_ROM_PROMPT.set(allowed)
    try:
        yield
    finally:
        _BASE_ROM_PROMPT.reset(token)


def _install_base_rom(destination: Path, selected: Path, contents: bytes) -> None:
    """Install only the validated snapshot; failure leaves an existing copy alone."""
    try:
        if destination.samefile(selected):
            return  # The stock picker would attempt to copy this file onto itself.
    except FileNotFoundError:
        pass
    try:
        if destination.read_bytes() == contents:
            return
    except FileNotFoundError:
        pass

    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.", suffix=".tmp",
                                delete=False) as staged:
            temporary = Path(staged.name)
            staged.write(contents)
        # Windows must release the file before replacing the destination.
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class KirbyAmProcedurePatch(APProcedurePatch, APTokenMixin):
    """AP procedure patch container producing a seeded KirbyAM ``.gba`` ROM."""

    game = "Kirby & The Amazing Mirror"
    hash = DEFAULT_ROM_PROFILE.provenance.md5  # MD5 digest of the canonical USA base ROM
    hashes: tuple[str, ...] = supported_rom_md5s()
    patch_file_ending = ".apkirbyam"
    result_file_ending = ".gba"

    # Execution order matters: apply the regional bsdiff base first, verify every
    # base ABI marker before seed mutations can mask missing hooks, scale HP tables
    # and apply per-seed tokens, finalize header checksums, and re-verify Phone last.
    procedure = [
        ("apply_regional_base_patch", []),
        # Reject the base before later tokens can conceal a bad Phone config.
        ("validate_production_phone_disabled", []),
        ("validate_area_keys_base", []),
        ("validate_enemy_source_base", []),
        ("validate_room16_timer_base", []),
        ("validate_room_visit_art_base", []),
        ("validate_reward_art_base", []),
        ("validate_statue_seed_base", []),
        ("validate_candy912_fuse_base", []),
        ("validate_retain_ability_base", []),
        ("validate_area_boss_goal_base", []),
        ("validate_item_sanity_base", []),
        ("validate_room_rando_base", []),
        ("validate_battery_capacity_base", []),
        ("validate_player_palette_base", []),
        ("validate_ability_decay_base", []),
        ("validate_master_gate_base", []),
        ("validate_dark_mind_eye_skip_base", []),
        ("validate_miniboss_checks_base", []),
        ("apply_enemy_health_scaling", [ENEMY_HEALTH_MULTIPLIER_FILE]),
        ("apply_tokens", ["token_data.bin"]),
        ("apply_room_transitions", [ROOM_TRANSITIONS_FILE]),
        ("finalize_health_header", []),
        # Keep this last: no later mutation may bypass artifact rejection.
        ("validate_phone_seed_config", []),
    ]

    def read_contents(self, opened_zipfile: ZipFile) -> dict[str, Any]:
        """Load the patch manifest and require an exact match against ``procedure``."""
        manifest = super().read_contents(opened_zipfile)
        expected = [[step, args] for step, args in type(self).procedure]
        if manifest.get("procedure") != expected:
            raise ValueError("unsupported KirbyAM patch procedure; regenerate the seed")
        return manifest

    @classmethod
    def get_source_data(cls) -> bytes:
        """Read, hash-validate, and optionally prompt for a supported regional base ROM."""
        import settings
        import Utils

        cfg = get_settings()
        kirby_settings = cfg.kirby_am_settings
        rom_type = kirby_settings.KirbyAmRomFile
        # AP Group validates and can open a picker when a required Path is
        # read normally. Take the configured value without that implicit IO.
        candidate = rom_type(object.__getattribute__(kirby_settings, "rom_file"))

        def read_validated(path: Path) -> bytes:
            with open(path, "rb") as infile:
                contents = infile.read()
            # Validate exactly the immutable buffer AP will patch and cache.
            # A second file read could pick up a newer, unchecked ROM.
            try:
                rom_type._validate_stream_hashes(BytesIO(contents))
            except ValueError as error:
                raise ValueError(f"File hash does not match for {path}") from error
            return contents

        try:
            return read_validated(Path(candidate.resolve()))
        except (ValueError, OSError) as error:
            allow_prompt = _BASE_ROM_PROMPT.get()
            if allow_prompt is None:
                allow_prompt = Utils.gui_enabled
            if settings.no_gui or not allow_prompt:
                raise
            selection = Utils.open_filename(f"Select {rom_type.description}", [("GBA ROM", [".gba"])], candidate)
            if not selection:
                raise FileNotFoundError("No replacement KirbyAM base ROM selected.") from error
            selected = Path(selection)
            contents = read_validated(selected)
            replacement = rom_type(rom_type.copy_to) if rom_type.copy_to else rom_type(str(selected))
            if rom_type.copy_to:
                _install_base_rom(Path(replacement.resolve()), selected, contents)
            kirby_settings.rom_file = replacement
            cfg.save()
            return contents


def write_tokens(world: "KirbyAmWorld", patch: KirbyAmProcedurePatch, *,
                 filled_locations: Iterable["Location"] = ()) -> None:
    """Serialize all per-seed ROM writes, auth token, and enemy HP multipliers into *patch*."""
    from .phone_traversal import validate_phone_profile
    validate_phone_profile(world, require_policy=True)
    config = PHONE_ENABLED_CONFIG
    patch.write_file(PHONE_CONFIG_FILE, config)
    patch.write_token(APTokenTypes.WRITE, PHONE_CONFIG_OFFSET + 8, config[8:])
    room_sanity = getattr(world.options, "room_sanity", False)
    all_rooms = bool(getattr(room_sanity, "value", room_sanity))
    patch.write_token(APTokenTypes.WRITE, ROOM_VISIT_ART_CONFIG_ROM_OFFSET,
                      ROOM_VISIT_ART_ALL if all_rooms else ROOM_VISIT_ART_CORE_ONLY)
    patch.write_token(APTokenTypes.WRITE, REWARD_ART_CONFIG_ROM_OFFSET,
                      build_reward_art_config(filled_locations))
    item_sanity_opt = getattr(world.options, "item_sanity", False)
    item_sanity_enabled = bool(getattr(item_sanity_opt, "value", item_sanity_opt))
    patch.write_token(
        APTokenTypes.WRITE,
        ITEM_SANITY_CONFIG_ROM_OFFSET,
        build_item_sanity_config(item_sanity_enabled, filled_locations),
    )
    health_multiplier = int(world.options.enemy_health_multiplier.value)
    if not ENEMY_HEALTH_MULTIPLIER_MIN <= health_multiplier <= ENEMY_HEALTH_MULTIPLIER_MAX:
        raise ValueError(
            "enemy health multiplier must be within "
            f"{ENEMY_HEALTH_MULTIPLIER_MIN}..{ENEMY_HEALTH_MULTIPLIER_MAX}: "
            f"{health_multiplier}"
        )
    # The custom procedure consumes this after applying the shared base patch
    # and before per-seed token writes. Two bytes cover the full supported range.
    patch.write_file(
        ENEMY_HEALTH_MULTIPLIER_FILE,
        health_multiplier.to_bytes(2, "little"),
    )

    goal_option = getattr(world.options, "goal", 0)
    goal_value = int(getattr(goal_option, "value", goal_option))
    require_dark_mind_opt = getattr(world.options, "require_dark_mind", True)
    require_dark_mind = bool(getattr(require_dark_mind_opt, "value", require_dark_mind_opt))
    req_bosses_opt = getattr(world.options, "required_area_bosses", 3)
    req_bosses = int(getattr(req_bosses_opt, "value", req_bosses_opt))
    configured_key = getattr(world, "_resolved_configured_area_boss_goal_key", None)
    if configured_key is None and hasattr(world, "_get_resolved_configured_area_boss_goal_key"):
        configured_key = world._get_resolved_configured_area_boss_goal_key()
    patch.write_token(
        APTokenTypes.WRITE,
        AREA_BOSS_GOAL_CONFIG_ROM_OFFSET,
        encode_area_boss_goal_config(
            goal_value,
            require_dark_mind=require_dark_mind,
            configured_boss_key=configured_key,
            required_area_bosses=req_bosses,
        ),
    )

    # Only write the auth token if a ROM address has been configured.
    # The injected base patch is expected to reserve 16 bytes for this.
    auth_addr = data.rom_addresses.get("auth_token") or data.rom_addresses.get("gArchipelagoInfo")
    if auth_addr is not None:
        patch.write_token(APTokenTypes.WRITE, auth_addr, world.auth)

    area_keys_option = getattr(world.options, "area_keys", True)
    area_keys_enabled = bool(getattr(area_keys_option, "value", area_keys_option))
    combine_option = getattr(world.options, "combine_area_keys_and_hub_connections", False)
    combine_enabled = area_keys_enabled and bool(getattr(combine_option, "value", combine_option))
    from .starting_mirror import random_starting_mirror_enabled
    area_keys_config = AREA_KEYS_CONFIG_ON if area_keys_enabled else AREA_KEYS_CONFIG_OFF
    if area_keys_enabled:
        area_keys_config |= STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT
        if combine_enabled:
            area_keys_config |= COMBINED_AREA_KEY_HUB_CONFIG_BIT
    if random_starting_mirror_enabled(world):
        area_keys_config |= RANDOM_STARTING_MIRROR_CONFIG_BIT
    patch.write_token(
        APTokenTypes.WRITE, AREA_KEYS_CONFIG_ROM_OFFSET,
        area_keys_config.to_bytes(4, "little"),
    )

    health = world._health_range()
    patch.write_token(
        APTokenTypes.WRITE, HEALTH_INITIAL_ROM_OFFSET,
        (HEALTH_CONFIG_MAGIC | (health.maximum << 8) | health.minimum).to_bytes(4, "little"),
    )

    player_palettes = tuple(getattr(world, "_resolved_player_palettes", ()) or ())
    patch.write_token(
        APTokenTypes.WRITE,
        PLAYER_PALETTE_TABLE_ROM_OFFSET,
        encode_player_palette_table(player_palettes),
    )

    resolved_color_id, _ = world._get_resolved_starting_kirby_color()
    dynamic_color = (
        world._dynamic_kirby_color_enabled()
        if hasattr(world, "_dynamic_kirby_color_enabled")
        else (
            world._starting_kirby_color_randomize_on_room_transition_enabled()
            or (
                world._starting_kirby_color_randomize_on_hit_enabled()
                if hasattr(world, "_starting_kirby_color_randomize_on_hit_enabled")
                else False
            )
            or (
                world._starting_kirby_color_randomize_on_death_enabled()
                if hasattr(world, "_starting_kirby_color_randomize_on_death_enabled")
                else False
            )
        )
    )
    patch.write_token(
        APTokenTypes.WRITE,
        STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET,
        encode_color_config(
            int(resolved_color_id),
            dynamic_color,
            player_palette_count=len(player_palettes),
        ).to_bytes(4, "little"),
    )

    mode = int(world.options.ability_randomization_mode.value)
    include_statues = bool(world.options.ability_randomization_statues.value)

    policy = getattr(world, "_enemy_copy_ability_policy", None)
    if mode != AbilityRandomizationMode.option_off and not isinstance(policy, dict):
        raise ValueError(
            "enemy_copy_ability_policy must be initialized before writing enemy "
            "copy-ability runtime patch tokens when ability randomization is enabled"
        )

    patch.write_token(APTokenTypes.WRITE, candy912_fuse.ROM_OFFSET,
                      candy912_fuse.config_bytes(getattr(world, "_candy912_linked_west_fuse", False)))

    retain_option = getattr(world.options, "retain_ability_on_hit", False)
    retain_enabled = bool(getattr(retain_option, "value", retain_option))
    patch.write_token(APTokenTypes.WRITE, RETAIN_ABILITY_CONFIG_ROM_OFFSET,
                      retain_ability_config_bytes(retain_enabled))

    patch.write_token(
        APTokenTypes.WRITE,
        DARK_MIND_EYE_SKIP_CONFIG_ROM_OFFSET,
        dark_mind_eye_skip_config_bytes(skip_to_dark_mind_eye_enabled(world)),
    )

    patch.write_token(
        APTokenTypes.WRITE,
        MINIBOSS_CONFIG_ROM_OFFSET,
        miniboss_config_bytes(miniboss_checks_enabled(world)),
    )

    decay_mode_opt = getattr(world.options, "ability_decay_mode", ABILITY_DECAY_MODE_OFF)
    decay_mode = int(getattr(decay_mode_opt, "value", decay_mode_opt))
    decay_timer_opt = getattr(world.options, "ability_decay_timer", ABILITY_DECAY_DEFAULT_TIMER)
    decay_timer = int(getattr(decay_timer_opt, "value", decay_timer_opt))
    decay_trans_opt = getattr(world.options, "ability_decay_transitions", ABILITY_DECAY_DEFAULT_TRANSITIONS)
    decay_transitions = int(getattr(decay_trans_opt, "value", decay_trans_opt))
    patch.write_token(
        APTokenTypes.WRITE,
        ABILITY_DECAY_CONFIG_ROM_OFFSET,
        encode_ability_decay_config(decay_mode, decay_timer, decay_transitions),
    )
    from .conditional_routes import Room16TimerContract
    patch.write_token(APTokenTypes.WRITE, Room16TimerContract.ROM_OFFSET,
                      Room16TimerContract.timer_bytes(policy if isinstance(policy, dict) else {"mode": 0}))

    patch.write_token(
        APTokenTypes.WRITE, ENEMY_SOURCE_CONFIG_ROM_OFFSET,
        build_enemy_source_runtime_config(policy if isinstance(policy, dict) else {}),
    )

    # Seed the gating mask in ROM as a deny-by-default fallback before the
    # BizHawk client can synchronize live gate/unlock state. The client remains
    # authoritative after connection and may add unlock bits at runtime.
    patch.write_token(
        APTokenTypes.WRITE,
        ABILITY_GATE_MASK_INITIAL_ROM_OFFSET,
        _initial_ability_gate_mask(world).to_bytes(4, "little"),
    )

    # Keep the source inclusion policy in the generated ROM, independently of
    # client connection/reset timing. Match the static policy's legacy default.
    randomize_minny = False  # Reserved legacy config word; Minny now always grants Mini.
    patch.write_token(
        APTokenTypes.WRITE,
        ABILITY_RANDOMIZATION_MINNY_ROM_OFFSET,
        int(randomize_minny).to_bytes(4, "little"),
    )

    # Always overwrite the reserved statue word so a reused base patch cannot
    # retain another seed's policy. Off mode has no policy requirement and
    # therefore writes the explicit disabled mask directly.
    statue_allowed_mask = (
        build_statue_runtime_allowed_mask(policy, include_statues=include_statues)
        if isinstance(policy, dict)
        else 0
    )
    patch.write_token(
        APTokenTypes.WRITE,
        ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET,
        statue_allowed_mask.to_bytes(4, "little"),
    )

    ability_writes = (build_enemy_copy_runtime_patch_writes(policy, include_statues=include_statues)
                      if isinstance(policy, dict) else {})
    # Preserve the shared vanilla table for the exempt Copy Ability Room.
    # World-statue spawn and art code consume the exact same seed assignment.
    patch.write_token(APTokenTypes.WRITE, STATUE_CONFIG_ROM_OFFSET,
                      build_statue_seed_config(mode, include_statues, ability_writes))
    for rom_offset, ability_id in sorted(ability_writes.items()):
        if rom_offset not in STATUE_SLOT_ADDRESSES:
            patch.write_token(APTokenTypes.WRITE, rom_offset, bytes([ability_id]))

    room_plan = getattr(world, "room_transition_plan", None)
    room_payload = (
        {"enabled": True, **room_plan.to_dict()}
        if room_plan is not None
        else {"enabled": False}
    )
    patch.write_file(
        ROOM_TRANSITIONS_FILE,
        json.dumps(room_payload, separators=(",", ":")).encode("utf-8"),
    )

    patch.write_file("token_data.bin", patch.get_token_binary())
