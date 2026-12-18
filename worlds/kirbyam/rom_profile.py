"""Typed loader and validator for regional KirbyAM ROM payload profiles.

Each supported GBA localization defines a single JSON profile under
``rom_profiles/<region>.json`` containing every ROM/RAM address, native
function symbol, hook callsite, byte/hash precondition, sprite/palette/script
contract, and ObjectTemplate/door pointer table needed to compile the native
C/ASM payload and patch a clean retail ROM.

Keeping all regional offsets in one validated profile allows:
- ``generate_rom_profile.py`` to emit C (``generated_rom_symbols.h``),
  GNU Assembler (``generated_rom_symbols.inc``), GNU Linker
  (``generated_rom_layout.ld``), and pointer-table ``.inc`` headers.
- ``patch_rom.py``, ``color_patch.py``, ``collectible_art.py``,
  ``world_statue_assets.py``, and ``vitality_patch.py`` to parameterize every
  native hook and asset read by region while preserving USA defaults.
"""

from __future__ import annotations

import copy
import json
import pkgutil
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any, Literal, Mapping

MemoryDomain = Literal["ROM", "System Bus"]
MemoryRead = tuple[int, int, MemoryDomain]


def rom_read(offset: int, size: int) -> MemoryRead:
    """Describe a ROM-domain read tuple ``(offset, size, 'ROM')``."""
    return (offset, size, "ROM")


def bus_read(address: int, size: int) -> MemoryRead:
    """Describe a System Bus-domain read tuple ``(address, size, 'System Bus')``."""
    return (address, size, "System Bus")


@dataclass(frozen=True)
class ExtensionSlotBounds:
    """Contiguous ROM-space bounds for a named `.apcolors` extension slot."""

    name: str
    start_addr: int
    end_addr: int
    start_offset: int
    capacity: int

    @property
    def end_offset(self) -> int:
        """Exclusive zero-based ROM file offset ending this extension slot."""
        return self.start_offset + self.capacity

ROM_PROFILES_DIR = Path(__file__).resolve().parent / "rom_profiles"
SUPPORTED_SCHEMA_VERSION = 1

_EWRAM_START = 0x02000000
_EWRAM_END = 0x02040000
_IWRAM_START = 0x03000000
_IWRAM_END = 0x03008000
_ROM_BUS_START = 0x08000000
_ROM_BUS_END = 0x0A000000
_REGION_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_HEX32_RE = re.compile(r"^[0-9a-fA-F]{8}$")
_HEX128_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_HEX160_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_HEX256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def parse_hex_int(value: Any, *, field: str) -> int:
    """Parse an integer or ``0x``-prefixed hex string."""
    if isinstance(value, bool):
        raise ValueError(f"{field}: expected int or hex string, got bool")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lower().startswith("0x"):
            return int(text, 16)
        return int(text, 10)
    raise ValueError(f"{field}: expected int or hex string, got {type(value).__name__}")


def parse_hex_bytes(value: Any, *, field: str) -> bytes:
    """Parse a whitespace-tolerant hexadecimal byte string."""
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected hex string, got {type(value).__name__}")
    try:
        return bytes.fromhex(value)
    except ValueError as exc:
        raise ValueError(f"{field}: invalid hex byte string {value!r}") from exc


def _parse_int_mapping(raw: Any, *, section: str) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{section}: expected JSON object")
    return {str(k): parse_hex_int(v, field=f"{section}.{k}") for k, v in raw.items()}


def _require_range(value: int, low: int, high: int, *, field: str, align: int = 1) -> None:
    if not (low <= value < high):
        raise ValueError(
            f"{field}: address 0x{value:08X} outside valid range [0x{low:08X}, 0x{high:08X})"
        )
    if align > 1 and (value % align) != 0:
        raise ValueError(f"{field}: address 0x{value:08X} must be {align}-byte aligned")


@dataclass(frozen=True)
class RomProvenance:
    """Retail ROM identification and checksum metadata."""

    decomp_repo: str
    rom_title: str
    game_code: str
    maker_code: str
    software_version: int
    expected_rom_size: int
    crc32: str
    md5: str
    sha1: str
    sha256: str


@dataclass(frozen=True)
class LinkerLayout:
    """Fixed ROM payload, configuration, auth-token, and extension layout."""

    rom_base: int
    payload_offset: int
    payload_legacy_offset: int
    payload_max_size: int
    ap_config_addr: int
    extension_offset: int
    extension_addr: int
    extension_limit: int
    auth_token_addr: int
    extension_slots: Mapping[str, int]

    @property
    def payload_rom_addr(self) -> int:
        """GBA ROM bus address where the compiled C/ASM payload begins."""
        return self.rom_base + self.payload_offset

    @property
    def ap_config_offset(self) -> int:
        """Zero-based ROM file offset of the seed AP config block."""
        return self.ap_config_addr - self.rom_base

    @property
    def area_keys_config_offset(self) -> int:
        """ROM file offset of the Area Keys configuration word."""
        return self.ap_config_offset

    @property
    def minny_config_offset(self) -> int:
        """ROM file offset of the Minny/Phone/palette config word."""
        return self.ap_config_offset + 0x04

    @property
    def health_config_addr(self) -> int:
        """GBA ROM bus address of the Vitality health-range config word."""
        return self.ap_config_addr + 0x08

    @property
    def health_config_offset(self) -> int:
        """ROM file offset of the Vitality health-range config word."""
        return self.ap_config_offset + 0x08

    @property
    def starting_color_config_addr(self) -> int:
        """GBA ROM bus address of the starting Kirby color config word."""
        return self.ap_config_addr + 0x0C

    @property
    def starting_color_config_offset(self) -> int:
        """ROM file offset of the starting Kirby color config word."""
        return self.ap_config_offset + 0x0C

    @property
    def ability_gate_mask_config_offset(self) -> int:
        """ROM file offset of the seed ability-gate bitmask word."""
        return self.ap_config_offset + 0x10

    @property
    def statue_allowed_mask_config_offset(self) -> int:
        """ROM file offset of the seed Copy-Room statue-allowed bitmask word."""
        return self.ap_config_offset + 0x14

    @property
    def auth_token_offset(self) -> int:
        """Zero-based ROM file offset of the 16-byte per-seed auth token."""
        return self.auth_token_addr - self.rom_base

    def extension_slot_addr(self, name: str) -> int:
        """Return the GBA ROM bus address of a named `.apcolors` extension slot."""
        return self.extension_slots[name]

    def extension_slot_offset(self, name: str) -> int:
        """Return the zero-based ROM file offset of a named `.apcolors` extension slot."""
        return self.extension_slots[name] - self.rom_base

    def extension_slot_bounds(self) -> dict[str, ExtensionSlotBounds]:
        """Compute contiguous ROM bounds and capacities for all extension slots."""
        limit_end = self.extension_addr + self.extension_limit
        ordered = sorted(self.extension_slots.items(), key=lambda item: (item[1], item[0]))
        bounds: dict[str, ExtensionSlotBounds] = {}
        for idx, (name, start_addr) in enumerate(ordered):
            if not self.extension_addr <= start_addr < limit_end:
                raise ValueError(
                    f"Extension slot {name!r} (0x{start_addr:08X}) falls outside "
                    f"0x{self.extension_addr:08X}..0x{limit_end:08X}"
                )
            if idx + 1 < len(ordered) and ordered[idx + 1][1] == start_addr:
                raise ValueError(
                    f"Extension slots {name!r} and {ordered[idx + 1][0]!r} share 0x{start_addr:08X}"
                )
            end_addr = ordered[idx + 1][1] if idx + 1 < len(ordered) else limit_end
            bounds[name] = ExtensionSlotBounds(
                name=name,
                start_addr=start_addr,
                end_addr=end_addr,
                start_offset=start_addr - self.rom_base,
                capacity=end_addr - start_addr,
            )
        return bounds

    def extension_slot_capacity(self, name: str) -> int:
        """Return the reserved byte capacity for extension slot *name*."""
        return self.extension_slot_bounds()[name].capacity


@dataclass(frozen=True)
class HookGroupSpec:
    """One payload entry symbol replacing callsites to a native ROM function."""

    symbol: str
    native_function: str
    callsites: tuple[int, ...]


@dataclass(frozen=True)
class FileSelectorEditSpec:
    """One verified raw byte edit inside the native file selector."""

    offset: int
    expected: bytes
    replacement: bytes
    label: str


@dataclass(frozen=True)
class TitleBadgeCallbackSpec:
    """One title-screen task callback pointer literal to replace."""

    offset: int
    native_function: str
    symbol: str


@dataclass(frozen=True)
class TitleBadgeReadySpec:
    """TitleStruct readiness word predicate used by ap_title_badge_main."""

    offset: int
    mask: int
    invert: bool


@dataclass(frozen=True)
class CopyRoomCallSpec:
    """One native save/state call family wrapped by the Copy Room guards."""

    native_function: str
    target_key: str
    offsets: tuple[int, ...]


@dataclass(frozen=True)
class BatterySiteSpec:
    """One native battery read/write instruction window dispatched by return LR."""

    symbol: str
    offset: int
    expected: bytes
    return_lr: int


@dataclass(frozen=True)
class AreaObjectSpawnSpec:
    """One native room/strip object-spawner callsite and surrounding ABI bytes."""

    offset: int
    adapter: str
    expected: bytes


@dataclass(frozen=True)
class AreaObjectTaskPointerSpec:
    """One native object task-main callback literal redirected for Area Keys."""

    offset: int
    native_function: str
    symbol: str


@dataclass(frozen=True)
class HubTeleportContractSpec:
    """SHA-256 precondition pinning a native hub-teleport routine byte range."""

    start: int
    end: int
    sha256: str


@dataclass(frozen=True)
class LeverSpec:
    """One verified physical lever ObjectTemplate pointer and chest ID."""

    name: str
    source_ptr: int
    chest_id: int
    bit_mask: int


@dataclass(frozen=True)
class GoalGameDoorSpec:
    """One verified Goal Game doorway transition entry."""

    door_ptr: int
    source_room: int
    dest_room: int
    bit_index: int


@dataclass(frozen=True)
class EnemyHealthTableOffsets:
    """File offsets for the six regional enemy HP and meter coefficient tables."""

    boss_health: int
    dark_mind_form1_health: int
    regular_enemy: int
    regular_enemy_meter: int
    boss_meter: int
    dark_mind_form1_meter: int


@dataclass(frozen=True)
class RomProfile:
    """Complete, validated regional ROM profile for native payload & patcher builds."""

    schema_version: int
    region: str
    description: str
    provenance: RomProvenance
    linker: LinkerLayout
    ram_transport: Mapping[str, int]
    ram_ewram: Mapping[str, int]
    ram_iwram: Mapping[str, int]
    rom_functions: Mapping[str, int]
    rom_tables: Mapping[str, Any]
    rom_hooks: Mapping[str, Any]
    rom_assets: Mapping[str, Any]
    minor_chest_source_ptrs: tuple[int, ...]
    ground_item_source_ptrs: tuple[int, ...]
    levers: tuple[LeverSpec, ...]
    goal_game_doors: tuple[GoalGameDoorSpec, ...]

    # Typed helper accessors for structured hook tables
    boss_shard_art_hook_groups: tuple[HookGroupSpec, ...]
    world_statue_hook_groups: tuple[HookGroupSpec, ...]
    file_selector_edits: tuple[FileSelectorEditSpec, ...]
    title_badge_callbacks: tuple[TitleBadgeCallbackSpec, ...]
    title_badge_ready: TitleBadgeReadySpec
    copy_room_native_calls: tuple[CopyRoomCallSpec, ...]
    battery_sites: tuple[BatterySiteSpec, ...]
    area_object_spawn_sites: tuple[AreaObjectSpawnSpec, ...]
    area_object_task_pointers: tuple[AreaObjectTaskPointerSpec, ...]
    hub_teleport_contracts: tuple[HubTeleportContractSpec, ...]
    inherits: str | None = None
    base_region: str = ""

    def fn(self, name: str) -> int:
        """Return the even (2-byte aligned) GBA bus address of a native function."""
        return self.rom_functions[name]

    def thumb_fn(self, name: str) -> int:
        """Return the Thumb-entry address (``addr | 1``) of a native function."""
        return self.rom_functions[name] | 1

    def table_addr(self, name: str) -> int:
        """Return the GBA bus address of a native ROM table."""
        return parse_hex_int(self.rom_tables[name], field=f"rom_tables.{name}")

    def table_offset(self, name: str) -> int:
        """Return the file offset of a native ROM table (strips ``rom_base`` if bus addr)."""
        val = self.table_addr(name)
        return val - self.linker.rom_base if val >= self.linker.rom_base else val

    def hook_int(self, name: str) -> int:
        """Return an integer/offset from ``rom_hooks``."""
        return parse_hex_int(self.rom_hooks[name], field=f"rom_hooks.{name}")

    def hook_bytes(self, name: str) -> bytes:
        """Return decoded raw bytes from ``rom_hooks``."""
        return parse_hex_bytes(self.rom_hooks[name], field=f"rom_hooks.{name}")

    def asset_int(self, name: str) -> int:
        """Return an integer/offset from ``rom_assets``."""
        return parse_hex_int(self.rom_assets[name], field=f"rom_assets.{name}")

    def extension_addr(self, name: str) -> int:
        """Return the GBA ROM bus address of a named `.apcolors` extension slot."""
        return self.linker.extension_slot_addr(name)

    def extension_offset(self, name: str) -> int:
        """Return the zero-based ROM file offset of a named `.apcolors` extension slot."""
        return self.linker.extension_slot_offset(name)

    def transport_addr(self, name: str) -> int:
        """Return the EWRAM address of a named AP transport mailbox field."""
        return self.ram_transport[name]

    def ewram_addr(self, name: str) -> int:
        """Return the EWRAM address of a named native global symbol."""
        return self.ram_ewram[name]

    def iwram_addr(self, name: str) -> int:
        """Return the IWRAM address of a named native global symbol."""
        return self.ram_iwram[name]

    def hub_unlock_callbacks(self) -> tuple[int, ...]:
        """Expand the expected native hub-unlock callback table addresses."""
        first = parse_hex_int(
            self.rom_tables["hub_unlock_callback_first"],
            field="rom_tables.hub_unlock_callback_first",
        )
        stride = int(self.rom_tables["hub_unlock_callback_stride"])
        count = int(self.rom_tables["hub_unlock_callback_count"])
        return tuple(first + stride * idx for idx in range(count))

    @property
    def enemy_ability_table_base_offset(self) -> int:
        """Zero-based ROM file offset of the enemy copy-ability table base."""
        return self.table_offset("enemy_ability_table_base_offset")

    @property
    def statue_ability_table_offsets(self) -> tuple[int, ...]:
        """ROM file offsets of the Copy-Room statue ability tables."""
        return tuple(
            parse_hex_int(entry, field=f"rom_tables.statue_ability_table_offsets[{idx}]")
            for idx, entry in enumerate(self.rom_tables["statue_ability_table_offsets"])
        )

    @property
    def room16_switch_timer_offset(self) -> int:
        """ROM file offset of the Room 16 switch-timer instruction/data word."""
        return self.table_offset("room16_switch_timer_offset")

    @property
    def room_props_offset(self) -> int:
        """ROM file offset of ``gRoomProps`` for this ROM region."""
        return self.table_offset("room_props_offset")

    @property
    def main_hook_offset(self) -> int:
        """ROM file offset of the primary payload BL hook in ``AgbMain``/task loop."""
        return self.hook_int("main_hook_offset")

    @property
    def kirby_task_callback(self) -> int:
        """Thumb-bit bus address of ``kirby_task_main`` for active-gameplay checks."""
        return self.thumb_fn("kirby_task_main")

    def extension_slot_bounds(self) -> dict[str, ExtensionSlotBounds]:
        """Return contiguous ``ExtensionSlotBounds`` for every named extension slot."""
        return self.linker.extension_slot_bounds()

    def extension_slot_capacity(self, name: str) -> int:
        """Return the reserved byte capacity for extension slot *name*."""
        return self.linker.extension_slot_capacity(name)

    def room_props_doors_idx_read(
        self, native_room_id: int, *, stride: int = 0x28, doors_idx_offset: int = 0x24,
    ) -> MemoryRead:
        """Return the typed ROM-domain slice reading ``gRoomProps[native_room_id].doorsIdx``."""
        return rom_read(self.room_props_offset + native_room_id * stride + doors_idx_offset, 2)

    def auth_token_read(self, size: int = 16) -> MemoryRead:
        """Return the typed ROM-domain slice reading this profile's seed auth token."""
        return rom_read(self.linker.auth_token_offset, size)

    def health_config_read(self) -> MemoryRead:
        """Return the typed ROM-domain slice reading this profile's health config word."""
        return rom_read(self.linker.health_config_offset, 4)

    def extension_read(self, name: str, size: int) -> MemoryRead:
        """Return the typed ROM-domain slice reading *size* bytes from extension slot *name*."""
        return rom_read(self.extension_offset(name), size)

    def minor_chest_offset_to_regional(self, canonical_offset: int) -> int | None:
        """Translate a canonical USA minor-chest file offset onto this profile."""
        if self.base_region == DEFAULT_ROM_PROFILE.region:
            return canonical_offset
        return _minor_chest_offset_to_regional_map(self.region).get(canonical_offset)

    def minor_chest_ptr_to_canonical(self, regional_ptr: int) -> int | None:
        """Translate a regional minor-chest bus pointer or file offset to its canonical USA offset."""
        offset = regional_ptr - self.linker.rom_base if regional_ptr >= self.linker.rom_base else regional_ptr
        if self.base_region == DEFAULT_ROM_PROFILE.region:
            return offset if offset in _canonical_minor_chest_offset_set() else None
        return _minor_chest_offset_to_canonical_map(self.region).get(offset)

    def ground_item_offset_to_regional(self, canonical_offset: int) -> int | None:
        """Translate a canonical USA ground-item file offset onto this profile."""
        if self.base_region == DEFAULT_ROM_PROFILE.region:
            return canonical_offset
        return _ground_item_offset_to_regional_map(self.region).get(canonical_offset)

    def ground_item_ptr_to_canonical(self, regional_ptr: int) -> int | None:
        """Translate a regional ground-item bus pointer or file offset to its canonical USA offset."""
        offset = regional_ptr - self.linker.rom_base if regional_ptr >= self.linker.rom_base else regional_ptr
        if self.base_region == DEFAULT_ROM_PROFILE.region:
            return offset if offset in _canonical_ground_item_offset_set() else None
        return _ground_item_offset_to_canonical_map(self.region).get(offset)

    def bonus_code_range(self) -> tuple[int, int]:
        """Return validated (start, end) ROM file-offset bounds for native bonus code."""
        raw_range = self.rom_hooks["bonus_code_range"]
        return (
            parse_hex_int(raw_range[0], field="rom_hooks.bonus_code_range[0]"),
            parse_hex_int(raw_range[1], field="rom_hooks.bonus_code_range[1]"),
        )

    def enemy_health_table_offsets(self) -> EnemyHealthTableOffsets:
        """Return all ROM file offsets required for per-seed enemy health scaling."""
        return EnemyHealthTableOffsets(
            boss_health=self.table_offset("boss_health_table_offset"),
            dark_mind_form1_health=self.table_offset("dark_mind_form1_health_table_offset"),
            regular_enemy=self.table_offset("object2_metadata_table"),
            regular_enemy_meter=self.table_offset("regular_enemy_meter_table_offset"),
            boss_meter=self.table_offset("boss_meter_table_offset"),
            dark_mind_form1_meter=self.table_offset("dark_mind_form1_meter_table_offset"),
        )


@lru_cache(maxsize=1)
def _canonical_minor_chest_offset_set() -> frozenset[int]:
    rom_base = DEFAULT_ROM_PROFILE.linker.rom_base
    return frozenset(ptr - rom_base for ptr in DEFAULT_ROM_PROFILE.minor_chest_source_ptrs)


@lru_cache(maxsize=16)
def _minor_chest_offset_to_regional_map(region: str) -> dict[int, int]:
    profile = load_rom_profile(region)
    default_base = DEFAULT_ROM_PROFILE.linker.rom_base
    target_base = profile.linker.rom_base
    return {
        canonical_ptr - default_base: regional_ptr - target_base
        for canonical_ptr, regional_ptr in zip(
            DEFAULT_ROM_PROFILE.minor_chest_source_ptrs,
            profile.minor_chest_source_ptrs,
            strict=True,
        )
    }


@lru_cache(maxsize=16)
def _minor_chest_offset_to_canonical_map(region: str) -> dict[int, int]:
    profile = load_rom_profile(region)
    default_base = DEFAULT_ROM_PROFILE.linker.rom_base
    target_base = profile.linker.rom_base
    return {
        regional_ptr - target_base: canonical_ptr - default_base
        for canonical_ptr, regional_ptr in zip(
            DEFAULT_ROM_PROFILE.minor_chest_source_ptrs,
            profile.minor_chest_source_ptrs,
            strict=True,
        )
    }


@lru_cache(maxsize=1)
def _canonical_ground_item_offset_set() -> frozenset[int]:
    rom_base = DEFAULT_ROM_PROFILE.linker.rom_base
    return frozenset(ptr - rom_base for ptr in DEFAULT_ROM_PROFILE.ground_item_source_ptrs)


@lru_cache(maxsize=16)
def _ground_item_offset_to_regional_map(region: str) -> dict[int, int]:
    profile = load_rom_profile(region)
    default_base = DEFAULT_ROM_PROFILE.linker.rom_base
    target_base = profile.linker.rom_base
    return {
        canonical_ptr - default_base: regional_ptr - target_base
        for canonical_ptr, regional_ptr in zip(
            DEFAULT_ROM_PROFILE.ground_item_source_ptrs,
            profile.ground_item_source_ptrs,
            strict=True,
        )
    }


@lru_cache(maxsize=16)
def _ground_item_offset_to_canonical_map(region: str) -> dict[int, int]:
    profile = load_rom_profile(region)
    default_base = DEFAULT_ROM_PROFILE.linker.rom_base
    target_base = profile.linker.rom_base
    return {
        regional_ptr - target_base: canonical_ptr - default_base
        for canonical_ptr, regional_ptr in zip(
            DEFAULT_ROM_PROFILE.ground_item_source_ptrs,
            profile.ground_item_source_ptrs,
            strict=True,
        )
    }


def available_rom_profiles(profiles_dir: Path = ROM_PROFILES_DIR) -> tuple[str, ...]:
    """Return sorted region keys for all JSON profiles under ``rom_profiles/``."""
    effective_dir = (
        Path(__file__).resolve().parent / "rom_profiles"
        if profiles_dir == ROM_PROFILES_DIR
        else profiles_dir
    )
    if effective_dir.is_dir():
        return tuple(sorted(p.stem for p in effective_dir.glob("*.json") if p.is_file()))
    if profiles_dir == ROM_PROFILES_DIR:
        try:
            base = resources.files(__package__ or "worlds.kirbyam").joinpath("rom_profiles")
            if base.is_dir():
                return tuple(
                    sorted(
                        Path(entry.name).stem
                        for entry in base.iterdir()
                        if entry.is_file() and entry.name.endswith(".json")
                    )
                )
        except Exception:
            return ()
    return ()


def _read_raw_profile_dict(
    region: str,
    *,
    profiles_dir: Path = ROM_PROFILES_DIR,
) -> tuple[dict[str, Any], str]:
    normalized = region.strip().lower()
    if not _REGION_NAME_RE.fullmatch(normalized):
        raise ValueError(f"Invalid ROM profile region name: {region!r}")

    effective_dir = (
        Path(__file__).resolve().parent / "rom_profiles"
        if profiles_dir == ROM_PROFILES_DIR
        else profiles_dir
    )
    profile_path = effective_dir / f"{normalized}.json"
    raw_text: str | None = None
    source = str(profile_path)
    if profile_path.is_file():
        raw_text = profile_path.read_text(encoding="utf-8")
    elif profiles_dir == ROM_PROFILES_DIR:
        resource_name = f"rom_profiles/{normalized}.json"
        try:
            package_bytes = pkgutil.get_data(__package__ or "worlds.kirbyam", resource_name)
        except (FileNotFoundError, ModuleNotFoundError, OSError, ValueError):
            package_bytes = None
        if package_bytes is not None:
            raw_text = package_bytes.decode("utf-8-sig")
            source = f"worlds/kirbyam/{resource_name}"

    if raw_text is None:
        available = ", ".join(available_rom_profiles(profiles_dir)) or "<none>"
        raise FileNotFoundError(
            f"Unknown ROM profile {region!r} (expected {profile_path}; available: {available})"
        )

    raw = json.loads(raw_text)
    if not isinstance(raw, dict):
        raise ValueError(f"{source}: profile root must be a JSON object")
    return raw, source


def _deep_merge_dicts(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge *override* onto *base* (mappings merge; scalars/lists replace)."""
    merged: dict[str, Any] = {str(k): copy.deepcopy(v) for k, v in base.items()}
    for key, val in override.items():
        key_str = str(key)
        existing = merged.get(key_str)
        if isinstance(existing, Mapping) and isinstance(val, Mapping):
            merged[key_str] = _deep_merge_dicts(existing, val)
        else:
            merged[key_str] = copy.deepcopy(val)
    return merged


def _parse_inherits_field(raw: Mapping[str, Any], *, source: str) -> str | None:
    parent = raw.get("inherits")
    if parent is None:
        return None
    if not isinstance(parent, str):
        raise ValueError(f"{source}: inherits must be a region string, got {type(parent).__name__}")
    normalized = parent.strip().lower()
    if not _REGION_NAME_RE.fullmatch(normalized):
        raise ValueError(f"{source}: invalid inherits region identifier {parent!r}")
    return normalized


def _resolve_raw_profile(
    region: str,
    *,
    profiles_dir: Path = ROM_PROFILES_DIR,
    seen: tuple[str, ...] = (),
) -> tuple[dict[str, Any], str, str]:
    normalized = region.strip().lower()
    if not _REGION_NAME_RE.fullmatch(normalized):
        raise ValueError(f"Invalid ROM profile region name: {region!r}")
    if normalized in seen:
        chain = " -> ".join((*seen, normalized))
        raise ValueError(f"Circular ROM profile inheritance detected: {chain}")

    raw, source = _read_raw_profile_dict(normalized, profiles_dir=profiles_dir)
    schema_version = raw.get("schema_version")
    if schema_version != SUPPORTED_SCHEMA_VERSION:
        raise ValueError(
            f"{source}: unsupported schema_version {schema_version!r} "
            f"(expected {SUPPORTED_SCHEMA_VERSION})"
        )
    declared_region = str(raw.get("region", "")).strip().lower()
    if declared_region != normalized:
        raise ValueError(
            f"{source}: profile region {declared_region!r} does not match requested region {normalized!r}"
        )
    parent = _parse_inherits_field(raw, source=source)
    if parent is None:
        return raw, source, normalized

    parent_raw, _, root_region = _resolve_raw_profile(
        parent,
        profiles_dir=profiles_dir,
        seen=(*seen, normalized),
    )
    merged = _deep_merge_dicts(parent_raw, raw)
    return merged, source, root_region


def load_rom_profile(
    region: str = "us",
    *,
    profiles_dir: Path = ROM_PROFILES_DIR,
) -> RomProfile:
    """Load and validate ``rom_profiles/<region>.json`` (resolving ``inherits``)."""
    raw, source, root_region = _resolve_raw_profile(region, profiles_dir=profiles_dir)
    return parse_rom_profile(raw, source=source, base_region=root_region)


def _parse_provenance(prov_raw: Mapping[str, Any], *, source: str) -> RomProvenance:
    game_code = str(prov_raw["game_code"])
    maker_code = str(prov_raw["maker_code"])
    crc32 = str(prov_raw["crc32"])
    md5 = str(prov_raw["md5"])
    sha1 = str(prov_raw["sha1"])
    sha256 = str(prov_raw["sha256"])
    if len(game_code) != 4 or not game_code.isascii():
        raise ValueError(f"{source}: provenance.game_code must be 4 ASCII chars, got {game_code!r}")
    if len(maker_code) != 2 or not maker_code.isascii():
        raise ValueError(f"{source}: provenance.maker_code must be 2 ASCII chars, got {maker_code!r}")
    if not _HEX32_RE.fullmatch(crc32):
        raise ValueError(f"{source}: provenance.crc32 must be 8 hex chars, got {crc32!r}")
    if not _HEX128_RE.fullmatch(md5):
        raise ValueError(f"{source}: provenance.md5 must be 32 hex chars, got {md5!r}")
    if not _HEX160_RE.fullmatch(sha1):
        raise ValueError(f"{source}: provenance.sha1 must be 40 hex chars, got {sha1!r}")
    if not _HEX256_RE.fullmatch(sha256):
        raise ValueError(f"{source}: provenance.sha256 must be 64 hex chars, got {sha256!r}")
    return RomProvenance(
        decomp_repo=str(prov_raw["decomp_repo"]),
        rom_title=str(prov_raw["rom_title"]),
        game_code=game_code,
        maker_code=maker_code,
        software_version=int(prov_raw["software_version"]),
        expected_rom_size=parse_hex_int(
            prov_raw["expected_rom_size"], field="provenance.expected_rom_size"
        ),
        crc32=crc32,
        md5=md5,
        sha1=sha1,
        sha256=sha256,
    )


def _parse_linker_layout(lnk_raw: Mapping[str, Any], *, source: str) -> LinkerLayout:
    extension_slots = _parse_int_mapping(
        lnk_raw["extension_slots"], section="linker.extension_slots"
    )
    linker = LinkerLayout(
        rom_base=parse_hex_int(lnk_raw["rom_base"], field="linker.rom_base"),
        payload_offset=parse_hex_int(lnk_raw["payload_offset"], field="linker.payload_offset"),
        payload_legacy_offset=parse_hex_int(
            lnk_raw["payload_legacy_offset"], field="linker.payload_legacy_offset"
        ),
        payload_max_size=parse_hex_int(
            lnk_raw["payload_max_size"], field="linker.payload_max_size"
        ),
        ap_config_addr=parse_hex_int(lnk_raw["ap_config_addr"], field="linker.ap_config_addr"),
        extension_offset=parse_hex_int(
            lnk_raw["extension_offset"], field="linker.extension_offset"
        ),
        extension_addr=parse_hex_int(lnk_raw["extension_addr"], field="linker.extension_addr"),
        extension_limit=parse_hex_int(lnk_raw["extension_limit"], field="linker.extension_limit"),
        auth_token_addr=parse_hex_int(lnk_raw["auth_token_addr"], field="linker.auth_token_addr"),
        extension_slots=extension_slots,
    )
    if linker.rom_base != _ROM_BUS_START:
        raise ValueError(f"{source}: linker.rom_base must be 0x08000000, got 0x{linker.rom_base:08X}")
    _require_range(
        linker.payload_rom_addr, _ROM_BUS_START, _ROM_BUS_END,
        field="linker.payload_offset", align=4,
    )
    if linker.payload_legacy_offset < linker.payload_offset:
        raise ValueError(f"{source}: linker.payload_legacy_offset < payload_offset")
    _require_range(
        linker.ap_config_addr, linker.payload_rom_addr,
        linker.payload_rom_addr + linker.payload_max_size,
        field="linker.ap_config_addr", align=4,
    )
    if linker.ap_config_addr + 24 != linker.payload_rom_addr + linker.payload_max_size:
        raise ValueError(
            f"{source}: linker.ap_config_addr (0x{linker.ap_config_addr:08X}) + 24 must match "
            f"payload window end (0x{linker.payload_rom_addr + linker.payload_max_size:08X})"
        )
    _require_range(
        linker.auth_token_addr, _ROM_BUS_START, _ROM_BUS_END,
        field="linker.auth_token_addr", align=4,
    )
    for slot_name, slot_addr in extension_slots.items():
        _require_range(
            slot_addr, linker.extension_addr, linker.extension_addr + linker.extension_limit,
            field=f"linker.extension_slots.{slot_name}", align=4,
        )
    return linker


def _parse_ram_and_functions(
    raw: Mapping[str, Any], *, source: str
) -> tuple[dict[str, int], dict[str, int], dict[str, int], dict[str, int]]:
    ram_transport = _parse_int_mapping(raw["ram_transport"], section="ram_transport")
    for name, addr in ram_transport.items():
        _require_range(addr, _EWRAM_START, _EWRAM_END, field=f"ram_transport.{name}", align=4)
    if "title_badge_state" not in ram_transport:
        raise ValueError(f"{source}: ram_transport.title_badge_state is required")
    title_badge_state = ram_transport["title_badge_state"]
    if title_badge_state + 8 > _EWRAM_END:
        raise ValueError(
            f"{source}: ram_transport.title_badge_state 0x{title_badge_state:08X} + 8 exceeds EWRAM"
        )
    if "perf_cache" in ram_transport and title_badge_state < ram_transport["perf_cache"] + 0x200:
        raise ValueError(
            f"{source}: ram_transport.title_badge_state (0x{title_badge_state:08X}) overlaps "
            f"perf_cache window (0x{ram_transport['perf_cache']:08X}..0x{ram_transport['perf_cache'] + 0x1FF:08X})"
        )
    if "ground_item_state" not in ram_transport:
        raise ValueError(f"{source}: ram_transport.ground_item_state is required")
    ground_item_state = ram_transport["ground_item_state"]
    if ground_item_state + 0x70 > _EWRAM_END:
        raise ValueError(
            f"{source}: ram_transport.ground_item_state 0x{ground_item_state:08X} + 0x70 exceeds EWRAM"
        )
    if ground_item_state < title_badge_state + 8:
        raise ValueError(
            f"{source}: ram_transport.ground_item_state (0x{ground_item_state:08X}) overlaps "
            f"title_badge_state (0x{title_badge_state:08X}..0x{title_badge_state + 7:08X})"
        )
    if "ability_decay_state" in ram_transport:
        ability_decay_state = ram_transport["ability_decay_state"]
        if ability_decay_state + 0x30 > _EWRAM_END:
            raise ValueError(
                f"{source}: ram_transport.ability_decay_state 0x{ability_decay_state:08X} + 0x30 exceeds EWRAM"
            )
        if ability_decay_state < ground_item_state + 0x70:
            raise ValueError(
                f"{source}: ram_transport.ability_decay_state (0x{ability_decay_state:08X}) overlaps "
                f"ground_item_state (0x{ground_item_state:08X}..0x{ground_item_state + 0x6F:08X})"
            )
    if "amnesia_state" in ram_transport:
        amnesia_state = ram_transport["amnesia_state"]
        if amnesia_state + 0x20 > _EWRAM_END:
            raise ValueError(
                f"{source}: ram_transport.amnesia_state 0x{amnesia_state:08X} + 0x20 exceeds EWRAM"
            )
        if "ability_decay_state" in ram_transport and amnesia_state < ram_transport["ability_decay_state"] + 0x30:
            ability_decay_state = ram_transport["ability_decay_state"]
            raise ValueError(
                f"{source}: ram_transport.amnesia_state (0x{amnesia_state:08X}) overlaps "
                f"ability_decay_state (0x{ability_decay_state:08X}..0x{ability_decay_state + 0x2F:08X})"
            )

    ram_native_raw = raw["ram_native"]
    ram_ewram = _parse_int_mapping(ram_native_raw["ewram"], section="ram_native.ewram")
    ram_iwram = _parse_int_mapping(ram_native_raw["iwram"], section="ram_native.iwram")
    for name, addr in ram_ewram.items():
        _require_range(addr, _EWRAM_START, _EWRAM_END, field=f"ram_native.ewram.{name}")
    for name, addr in ram_iwram.items():
        _require_range(addr, _IWRAM_START, _IWRAM_END, field=f"ram_native.iwram.{name}")

    ewram_overlap = set(ram_transport.values()) & set(ram_ewram.values())
    if ewram_overlap:
        raise ValueError(
            f"{source}: transport RAM overlaps native EWRAM at "
            + ", ".join(f"0x{a:08X}" for a in sorted(ewram_overlap))
        )

    rom_functions = _parse_int_mapping(raw["rom_functions"], section="rom_functions")
    for name, addr in rom_functions.items():
        _require_range(
            addr, _ROM_BUS_START, _ROM_BUS_END,
            field=f"rom_functions.{name}", align=2,
        )
    return ram_transport, ram_ewram, ram_iwram, rom_functions


def _parse_hook_groups(
    rom_hooks: Mapping[str, Any],
    rom_functions: Mapping[str, int],
    key: str,
    *,
    source: str,
) -> tuple[HookGroupSpec, ...]:
    groups = []
    for idx, item in enumerate(rom_hooks[key]):
        fn_name = str(item["native_function"])
        if fn_name not in rom_functions:
            raise ValueError(f"{source}: rom_hooks.{key}[{idx}] unknown function {fn_name!r}")
        groups.append(
            HookGroupSpec(
                symbol=str(item["symbol"]),
                native_function=fn_name,
                callsites=tuple(
                    parse_hex_int(off, field=f"rom_hooks.{key}[{idx}].callsites")
                    for off in item["callsites"]
                ),
            )
        )
    return tuple(groups)


def _parse_battery_and_phone_hooks(
    rom_hooks: Mapping[str, Any],
    linker: LinkerLayout,
    *,
    source: str,
) -> tuple[BatterySiteSpec, ...]:
    battery_sites = tuple(
        BatterySiteSpec(
            symbol=str(s["symbol"]),
            offset=parse_hex_int(s["offset"], field=f"rom_hooks.battery_sites[{i}].offset"),
            expected=parse_hex_bytes(
                s["expected_hex"], field=f"rom_hooks.battery_sites[{i}].expected_hex"
            ),
            return_lr=parse_hex_int(
                s["return_lr"], field=f"rom_hooks.battery_sites[{i}].return_lr"
            ),
        )
        for i, s in enumerate(rom_hooks["battery_sites"])
    )
    for site in battery_sites:
        expected_lr = (linker.rom_base + site.offset + 4) | 1
        if site.return_lr != expected_lr:
            raise ValueError(
                f"{source}: battery site {site.symbol} return_lr 0x{site.return_lr:08X} != "
                f"expected (rom_base + offset + 4) | 1 = 0x{expected_lr:08X}"
            )

    phone_gate = rom_hooks["phone_gate"]
    phone_entry_offset = parse_hex_int(
        phone_gate["entry_offset"], field="rom_hooks.phone_gate.entry_offset"
    )
    phone_resume = parse_hex_int(
        phone_gate["resume_thumb_addr"], field="rom_hooks.phone_gate.resume_thumb_addr"
    )
    expected_phone_resume = (linker.rom_base + phone_entry_offset + 8) | 1
    if phone_resume != expected_phone_resume:
        raise ValueError(
            f"{source}: phone_gate.resume_thumb_addr 0x{phone_resume:08X} != "
            f"expected 0x{expected_phone_resume:08X}"
        )

    retain_cfg = rom_hooks.get("retain_ability")
    if isinstance(retain_cfg, Mapping):
        for i, site in enumerate(retain_cfg.get("damage_sites", ())):
            off = parse_hex_int(
                site["offset"], field=f"rom_hooks.retain_ability.damage_sites[{i}].offset"
            )
            _require_range(
                linker.rom_base + off, _ROM_BUS_START, _ROM_BUS_END,
                field=f"rom_hooks.retain_ability.damage_sites[{i}].offset", align=2,
            )
            expected = parse_hex_bytes(
                site["expected_hex"],
                field=f"rom_hooks.retain_ability.damage_sites[{i}].expected_hex",
            )
            mov_kirby = parse_hex_bytes(
                site["mov_kirby_hex"],
                field=f"rom_hooks.retain_ability.damage_sites[{i}].mov_kirby_hex",
            )
            if len(expected) != 6:
                raise ValueError(
                    f"{source}: retain_ability damage_sites[{i}] expected_hex must be 6 bytes, "
                    f"got {len(expected)}"
                )
            if len(mov_kirby) != 2:
                raise ValueError(
                    f"{source}: retain_ability damage_sites[{i}] mov_kirby_hex must be 2 bytes, "
                    f"got {len(mov_kirby)}"
                )
        for i, hook in enumerate(retain_cfg.get("prologue_hooks", ())):
            off = parse_hex_int(
                hook["offset"], field=f"rom_hooks.retain_ability.prologue_hooks[{i}].offset"
            )
            _require_range(
                linker.rom_base + off, _ROM_BUS_START, _ROM_BUS_END,
                field=f"rom_hooks.retain_ability.prologue_hooks[{i}].offset", align=2,
            )
            expected = parse_hex_bytes(
                hook["expected_hex"],
                field=f"rom_hooks.retain_ability.prologue_hooks[{i}].expected_hex",
            )
            if len(expected) != 8:
                raise ValueError(
                    f"{source}: retain_ability prologue {hook['symbol']} expected_hex must be "
                    f"8 bytes, got {len(expected)}"
                )
            resume = parse_hex_int(
                hook["resume_thumb_addr"],
                field=f"rom_hooks.retain_ability.prologue_hooks[{i}].resume_thumb_addr",
            )
            expected_resume = (linker.rom_base + off + 8) | 1
            if resume != expected_resume:
                raise ValueError(
                    f"{source}: retain_ability prologue {hook['symbol']} resume_thumb_addr "
                    f"0x{resume:08X} != expected 0x{expected_resume:08X}"
                )

    _validate_engine_optimizations(rom_hooks, linker, source=source)
    return battery_sites


def _validate_engine_optimizations(
    rom_hooks: Mapping[str, Any],
    linker: LinkerLayout,
    *,
    source: str,
) -> None:
    """Validate optional native engine-optimization callsite and prologue entries."""
    opt_cfg = rom_hooks.get("engine_optimizations")
    if not isinstance(opt_cfg, Mapping):
        return
    cpuset_addr = parse_hex_int(
        opt_cfg["cpuset_fn_addr"], field="rom_hooks.engine_optimizations.cpuset_fn_addr"
    )
    _require_range(
        cpuset_addr, _ROM_BUS_START, _ROM_BUS_END,
        field="rom_hooks.engine_optimizations.cpuset_fn_addr", align=2,
    )
    cpuset_exp = parse_hex_bytes(
        opt_cfg["cpuset_expected_hex"],
        field="rom_hooks.engine_optimizations.cpuset_expected_hex",
    )
    if len(cpuset_exp) != 4:
        raise ValueError(
            f"{source}: engine_optimizations.cpuset_expected_hex must be 4 bytes, got {len(cpuset_exp)}"
        )
    if int(opt_cfg["cpuset_expected_callsites"]) <= 0:
        raise ValueError(f"{source}: engine_optimizations.cpuset_expected_callsites must be > 0")
    for key in ("obj_pal_transform", "bg_pal_transform"):
        off = parse_hex_int(
            opt_cfg[f"{key}_offset"], field=f"rom_hooks.engine_optimizations.{key}_offset"
        )
        _require_range(
            linker.rom_base + off, _ROM_BUS_START, _ROM_BUS_END,
            field=f"rom_hooks.engine_optimizations.{key}_offset", align=4,
        )
        expected = parse_hex_bytes(
            opt_cfg[f"{key}_expected_hex"],
            field=f"rom_hooks.engine_optimizations.{key}_expected_hex",
        )
        if len(expected) != 8:
            raise ValueError(
                f"{source}: engine_optimizations.{key}_expected_hex must be 8 bytes, got {len(expected)}"
            )


def _parse_pointer_tables(
    raw: Mapping[str, Any], *, source: str
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[LeverSpec, ...], tuple[GoalGameDoorSpec, ...]]:
    minor_chest_source_ptrs = tuple(
        parse_hex_int(ptr, field=f"minor_chest_source_ptrs[{i}]")
        for i, ptr in enumerate(raw["minor_chest_source_ptrs"])
    )
    if len(set(minor_chest_source_ptrs)) != len(minor_chest_source_ptrs):
        raise ValueError(f"{source}: duplicate pointer in minor_chest_source_ptrs")
    for chest_ptr in minor_chest_source_ptrs:
        _require_range(
            chest_ptr, _ROM_BUS_START, _ROM_BUS_END,
            field="minor_chest_source_ptrs", align=4,
        )

    ground_item_source_ptrs = tuple(
        parse_hex_int(ptr, field=f"ground_item_source_ptrs[{i}]")
        for i, ptr in enumerate(raw["ground_item_source_ptrs"])
    )
    if len(ground_item_source_ptrs) != 371:
        raise ValueError(
            f"{source}: ground_item_source_ptrs must have 371 entries, got {len(ground_item_source_ptrs)}"
        )
    if len(set(ground_item_source_ptrs)) != len(ground_item_source_ptrs):
        raise ValueError(f"{source}: duplicate pointer in ground_item_source_ptrs")
    for item_ptr in ground_item_source_ptrs:
        _require_range(
            item_ptr, _ROM_BUS_START, _ROM_BUS_END,
            field="ground_item_source_ptrs", align=4,
        )
    if not all(a < b for a, b in zip(ground_item_source_ptrs, ground_item_source_ptrs[1:])):
        raise ValueError(f"{source}: ground_item_source_ptrs must be strictly ascending")
    if (ground_item_source_ptrs[-1] - ground_item_source_ptrs[0]) > 0x3FFFC:
        raise ValueError(
            f"{source}: ground_item_source_ptrs span exceeds u16 word-offset range (0x3FFFC)"
        )

    levers = tuple(
        LeverSpec(
            name=str(lv["name"]),
            source_ptr=parse_hex_int(lv["source_ptr"], field=f"levers[{i}].source_ptr"),
            chest_id=int(lv["chest_id"]),
            bit_mask=int(lv["bit_mask"]),
        )
        for i, lv in enumerate(raw["levers"])
    )
    for lv in levers:
        _require_range(
            lv.source_ptr, _ROM_BUS_START, _ROM_BUS_END,
            field=f"levers.{lv.name}.source_ptr", align=4,
        )

    goal_game_doors = tuple(
        GoalGameDoorSpec(
            door_ptr=parse_hex_int(d["door_ptr"], field=f"goal_game_doors[{i}].door_ptr"),
            source_room=int(d["source_room"]),
            dest_room=int(d["dest_room"]),
            bit_index=int(d["bit_index"]),
        )
        for i, d in enumerate(raw["goal_game_doors"])
    )
    for d in goal_game_doors:
        _require_range(d.door_ptr, _ROM_BUS_START, _ROM_BUS_END, field="goal_game_doors", align=2)

    return minor_chest_source_ptrs, ground_item_source_ptrs, levers, goal_game_doors


def _require_known_functions(
    names: tuple[str, ...],
    rom_functions: Mapping[str, int],
    *,
    label: str,
    source: str,
) -> None:
    for fn_name in names:
        if fn_name not in rom_functions:
            raise ValueError(f"{source}: unknown {label} function {fn_name!r}")


def parse_rom_profile(
    raw: Mapping[str, Any],
    *,
    source: str = "<dict>",
    base_region: str | None = None,
) -> RomProfile:
    """Parse and validate an in-memory ROM profile dictionary."""
    schema_version = raw.get("schema_version")
    if schema_version != SUPPORTED_SCHEMA_VERSION:
        raise ValueError(
            f"{source}: unsupported schema_version {schema_version!r} "
            f"(expected {SUPPORTED_SCHEMA_VERSION})"
        )

    region = str(raw["region"]).strip().lower()
    if not _REGION_NAME_RE.fullmatch(region):
        raise ValueError(f"{source}: invalid region identifier {region!r}")
    inherits = _parse_inherits_field(raw, source=source)
    resolved_base = (
        base_region
        if base_region is not None
        else (inherits if inherits is not None else region)
    )
    description = str(raw.get("description", "")).strip()

    provenance = _parse_provenance(raw["provenance"], source=source)
    linker = _parse_linker_layout(raw["linker"], source=source)
    ram_transport, ram_ewram, ram_iwram, rom_functions = _parse_ram_and_functions(raw, source=source)

    rom_tables = dict(raw["rom_tables"])
    rom_hooks = dict(raw["rom_hooks"])
    rom_assets = dict(raw["rom_assets"])

    if "room_rando_config" not in linker.extension_slots:
        raise ValueError(f"{source}: linker.extension_slots.room_rando_config is required")
    if "cannon_launch" not in rom_functions:
        raise ValueError(f"{source}: rom_functions.cannon_launch is required")
    for table_key in (
        "solidity_table",
        "object_table",
        "completion_table",
        "foreground_table",
        "area_map_tilemap_offsets",
        "area_map_tilemaps",
    ):
        if table_key not in rom_tables:
            raise ValueError(f"{source}: rom_tables.{table_key} is required")
        table_addr = parse_hex_int(rom_tables[table_key], field=f"rom_tables.{table_key}")
        _require_range(
            table_addr, _ROM_BUS_START, _ROM_BUS_END,
            field=f"rom_tables.{table_key}", align=4,
        )
    for table_key, align in (
        ("area_map_text_label_offsets", 2),
        ("area_map_text_label_counts", 1),
        ("area_map_text_labels", 4),
    ):
        if table_key not in rom_tables:
            raise ValueError(f"{source}: rom_tables.{table_key} is required")
        table_addr = parse_hex_int(rom_tables[table_key], field=f"rom_tables.{table_key}")
        _require_range(
            table_addr, _ROM_BUS_START, _ROM_BUS_END,
            field=f"rom_tables.{table_key}", align=align,
        )
    if int(rom_hooks["expected_cannon_launch_callsites"]) <= 0:
        raise ValueError(
            f"{source}: rom_hooks.expected_cannon_launch_callsites must be > 0"
        )

    obj2_meta_offset = parse_hex_int(
        rom_tables["object2_metadata_table"], field="rom_tables.object2_metadata_table"
    ) - linker.rom_base
    enemy_ability_base = parse_hex_int(
        rom_tables["enemy_ability_table_base_offset"],
        field="rom_tables.enemy_ability_table_base_offset",
    )
    if enemy_ability_base != obj2_meta_offset + 6:
        raise ValueError(
            f"{source}: rom_tables.enemy_ability_table_base_offset (0x{enemy_ability_base:06X}) "
            f"must equal object2_metadata_table offset + 6 (0x{obj2_meta_offset + 6:06X})"
        )

    statue_table_offsets = tuple(
        parse_hex_int(entry, field=f"rom_tables.statue_ability_table_offsets[{i}]")
        for i, entry in enumerate(rom_tables["statue_ability_table_offsets"])
    )
    if len(statue_table_offsets) != 4:
        raise ValueError(
            f"{source}: rom_tables.statue_ability_table_offsets must list 4 segments, "
            f"got {len(statue_table_offsets)}"
        )
    statue_art_ability_offset = parse_hex_int(
        rom_assets["statue_art"]["ability_table_offset"],
        field="rom_assets.statue_art.ability_table_offset",
    )
    if statue_table_offsets[0] != statue_art_ability_offset:
        raise ValueError(
            f"{source}: rom_tables.statue_ability_table_offsets[0] "
            f"(0x{statue_table_offsets[0]:06X}) must equal rom_assets.statue_art.ability_table_offset "
            f"(0x{statue_art_ability_offset:06X})"
        )

    boss_shard_art_hook_groups = _parse_hook_groups(
        rom_hooks, rom_functions, "boss_shard_art_hook_groups", source=source
    )
    world_statue_hook_groups = _parse_hook_groups(
        rom_hooks, rom_functions, "world_statue_hook_groups", source=source
    )

    file_selector_edits = tuple(
        FileSelectorEditSpec(
            offset=parse_hex_int(e["offset"], field=f"rom_hooks.file_selector.edits[{i}].offset"),
            expected=parse_hex_bytes(
                e["expected_hex"], field=f"rom_hooks.file_selector.edits[{i}].expected_hex"
            ),
            replacement=parse_hex_bytes(
                e["replacement_hex"], field=f"rom_hooks.file_selector.edits[{i}].replacement_hex"
            ),
            label=str(e["label"]),
        )
        for i, e in enumerate(rom_hooks["file_selector"]["edits"])
    )

    title_badge_callbacks = tuple(
        TitleBadgeCallbackSpec(
            offset=parse_hex_int(c["offset"], field=f"rom_hooks.title_badge_callbacks[{i}].offset"),
            native_function=str(c["native_function"]),
            symbol=str(c["symbol"]),
        )
        for i, c in enumerate(rom_hooks["title_badge_callbacks"])
    )
    _require_known_functions(
        tuple(cb.native_function for cb in title_badge_callbacks),
        rom_functions, label="title_badge", source=source,
    )
    for cb in title_badge_callbacks:
        _require_range(
            linker.rom_base + cb.offset, _ROM_BUS_START, _ROM_BUS_END,
            field=f"rom_hooks.title_badge_callbacks.{cb.symbol}", align=4,
        )
    expected_title_pairs = {
        ("ap_title_badge_main", "title_screen_main"),
        ("ap_title_badge_destroy", "title_screen_destroy"),
    }
    actual_title_pairs = {(cb.symbol, cb.native_function) for cb in title_badge_callbacks}
    if not expected_title_pairs <= actual_title_pairs:
        raise ValueError(
            f"{source}: rom_hooks.title_badge_callbacks must bind ap_title_badge_main->title_screen_main "
            f"and ap_title_badge_destroy->title_screen_destroy"
        )

    raw_ready = rom_hooks.get("title_badge_ready")
    if not isinstance(raw_ready, Mapping):
        raise ValueError(f"{source}: rom_hooks.title_badge_ready must be a JSON object")
    ready_offset = parse_hex_int(
        raw_ready["offset"], field="rom_hooks.title_badge_ready.offset"
    )
    if ready_offset < 0 or (ready_offset % 4) != 0:
        raise ValueError(
            f"{source}: rom_hooks.title_badge_ready.offset 0x{ready_offset:X} must be >= 0 and 4-byte aligned"
        )
    ready_mask = parse_hex_int(
        raw_ready["mask"], field="rom_hooks.title_badge_ready.mask"
    )
    if not (1 <= ready_mask <= 0xFFFFFFFF):
        raise ValueError(
            f"{source}: rom_hooks.title_badge_ready.mask 0x{ready_mask:X} must be in 1..0xFFFFFFFF"
        )
    ready_invert = raw_ready.get("invert")
    if not isinstance(ready_invert, bool):
        raise ValueError(
            f"{source}: rom_hooks.title_badge_ready.invert must be bool, got {type(ready_invert).__name__}"
        )
    title_badge_ready = TitleBadgeReadySpec(
        offset=ready_offset,
        mask=ready_mask,
        invert=ready_invert,
    )

    copy_room_native_calls = tuple(
        CopyRoomCallSpec(
            native_function=str(c["native_function"]),
            target_key=str(c["target_key"]),
            offsets=tuple(
                parse_hex_int(o, field=f"rom_hooks.copy_room_native_calls[{i}].offsets")
                for o in c["offsets"]
            ),
        )
        for i, c in enumerate(rom_hooks["copy_room_native_calls"])
    )
    _require_known_functions(
        tuple(call.native_function for call in copy_room_native_calls),
        rom_functions, label="copy_room", source=source,
    )

    battery_sites = _parse_battery_and_phone_hooks(rom_hooks, linker, source=source)

    area_object_spawn_sites = tuple(
        AreaObjectSpawnSpec(
            offset=parse_hex_int(s["offset"], field=f"rom_hooks.area_object_spawn_sites[{i}]"),
            adapter=str(s["adapter"]),
            expected=parse_hex_bytes(
                s["expected_hex"], field=f"rom_hooks.area_object_spawn_sites[{i}].expected_hex"
            ),
        )
        for i, s in enumerate(rom_hooks["area_object_spawn_sites"])
    )

    area_object_task_pointers = tuple(
        AreaObjectTaskPointerSpec(
            offset=parse_hex_int(p["offset"], field=f"rom_hooks.area_object_task_pointers[{i}]"),
            native_function=str(p["native_function"]),
            symbol=str(p["symbol"]),
        )
        for i, p in enumerate(rom_hooks["area_object_task_pointers"])
    )
    _require_known_functions(
        tuple(ptr.native_function for ptr in area_object_task_pointers),
        rom_functions, label="area_object", source=source,
    )

    hub_teleport_contracts = tuple(
        HubTeleportContractSpec(
            start=parse_hex_int(c["start"], field=f"rom_hooks.hub_teleport.contracts[{i}].start"),
            end=parse_hex_int(c["end"], field=f"rom_hooks.hub_teleport.contracts[{i}].end"),
            sha256=str(c["sha256"]),
        )
        for i, c in enumerate(rom_hooks["hub_teleport"]["contracts"])
    )

    minor_chest_source_ptrs, ground_item_source_ptrs, levers, goal_game_doors = _parse_pointer_tables(
        raw, source=source
    )
    bonus_table_off = parse_hex_int(
        rom_hooks["bonus_spawn_table_offset"], field="rom_hooks.bonus_spawn_table_offset"
    )
    _require_range(
        bonus_table_off, 0, provenance.expected_rom_size - 28,
        field="rom_hooks.bonus_spawn_table_offset", align=4,
    )
    bonus_count = int(rom_hooks["bonus_spawn_table_count"])
    if bonus_count != 7:
        raise ValueError(f"{source}: rom_hooks.bonus_spawn_table_count must be 7, got {bonus_count}")
    bonus_range_raw = rom_hooks["bonus_code_range"]
    if not isinstance(bonus_range_raw, list) or len(bonus_range_raw) != 2:
        raise ValueError(f"{source}: rom_hooks.bonus_code_range must be a 2-element list")
    bonus_start = parse_hex_int(bonus_range_raw[0], field="rom_hooks.bonus_code_range[0]")
    bonus_end = parse_hex_int(bonus_range_raw[1], field="rom_hooks.bonus_code_range[1]")
    _require_range(bonus_start, 0, provenance.expected_rom_size, field="rom_hooks.bonus_code_range[0]", align=2)
    _require_range(bonus_end, bonus_start + 2, provenance.expected_rom_size, field="rom_hooks.bonus_code_range[1]", align=2)
    linker.extension_slot_bounds()

    return RomProfile(
        schema_version=schema_version,
        region=region,
        description=description,
        provenance=provenance,
        linker=linker,
        ram_transport=ram_transport,
        ram_ewram=ram_ewram,
        ram_iwram=ram_iwram,
        rom_functions=rom_functions,
        rom_tables=rom_tables,
        rom_hooks=rom_hooks,
        rom_assets=rom_assets,
        minor_chest_source_ptrs=minor_chest_source_ptrs,
        ground_item_source_ptrs=ground_item_source_ptrs,
        levers=levers,
        goal_game_doors=goal_game_doors,
        boss_shard_art_hook_groups=boss_shard_art_hook_groups,
        world_statue_hook_groups=world_statue_hook_groups,
        file_selector_edits=file_selector_edits,
        title_badge_callbacks=title_badge_callbacks,
        title_badge_ready=title_badge_ready,
        copy_room_native_calls=copy_room_native_calls,
        battery_sites=battery_sites,
        area_object_spawn_sites=area_object_spawn_sites,
        area_object_task_pointers=area_object_task_pointers,
        hub_teleport_contracts=hub_teleport_contracts,
        inherits=inherits,
        base_region=resolved_base,
    )


DEFAULT_ROM_PROFILE = load_rom_profile("us")


def _load_all_profiles_uncached(profiles_dir: Path) -> tuple[RomProfile, ...]:
    profiles = [
        load_rom_profile(region, profiles_dir=profiles_dir)
        for region in available_rom_profiles(profiles_dir)
    ]
    profiles.sort(
        key=lambda profile: (
            profile.region != DEFAULT_ROM_PROFILE.region,
            profile.inherits is not None,
            profile.region,
        )
    )
    return tuple(profiles)


@lru_cache(maxsize=1)
def _default_profiles_cache() -> tuple[RomProfile, ...]:
    return _load_all_profiles_uncached(ROM_PROFILES_DIR)


def all_rom_profiles(profiles_dir: Path = ROM_PROFILES_DIR) -> tuple[RomProfile, ...]:
    """Return all validated ROM profiles ordered with the default region (us) first."""
    if profiles_dir == ROM_PROFILES_DIR:
        return _default_profiles_cache()
    return _load_all_profiles_uncached(profiles_dir)


def supported_rom_md5s(profiles_dir: Path = ROM_PROFILES_DIR) -> tuple[str, ...]:
    """Return uppercase MD5 hex digests for all supported regional ROM profiles."""
    return tuple(profile.provenance.md5 for profile in all_rom_profiles(profiles_dir))


def supported_game_codes(profiles_dir: Path = ROM_PROFILES_DIR) -> tuple[str, ...]:
    """Return unique lowercase 4-character GBA game codes for all supported regional profiles."""
    return tuple(
        dict.fromkeys(
            profile.provenance.game_code.lower() for profile in all_rom_profiles(profiles_dir)
        )
    )


def load_rom_profile_by_md5(
    md5_hex: str,
    *,
    profiles_dir: Path = ROM_PROFILES_DIR,
) -> RomProfile | None:
    """Return the regional ROM profile matching *md5_hex* (case-insensitive), or None."""
    normalized = md5_hex.strip().lower()
    if not _HEX128_RE.fullmatch(normalized):
        return None
    for profile in all_rom_profiles(profiles_dir):
        if profile.provenance.md5.lower() == normalized:
            return profile
    return None


def game_code_requires_software_version_check(
    game_code: str,
    *,
    profiles_dir: Path = ROM_PROFILES_DIR,
) -> bool:
    """Return True when matching *game_code* requires a cartridge revision byte check at 0xBC."""
    normalized_code = game_code.strip().lower()
    if len(normalized_code) != 4 or not normalized_code.isascii():
        return False
    versions = {
        profile.provenance.software_version
        for profile in all_rom_profiles(profiles_dir)
        if profile.provenance.game_code.lower() == normalized_code
    }
    return any(version != 0 for version in versions) or len(versions) > 1


def load_rom_profile_by_game_code(
    game_code: str,
    maker_code: str | None = None,
    *,
    software_version: int | None = None,
    profiles_dir: Path = ROM_PROFILES_DIR,
) -> RomProfile | None:
    """Return the regional ROM profile matching GBA *game_code* (maker and revision if given)."""
    normalized_code = game_code.strip().lower()
    if len(normalized_code) != 4 or not normalized_code.isascii():
        return None
    for profile in all_rom_profiles(profiles_dir):
        if profile.provenance.game_code.lower() != normalized_code:
            continue
        if maker_code is not None and profile.provenance.maker_code != maker_code:
            continue
        if (
            software_version is not None
            and profile.provenance.software_version != software_version
        ):
            continue
        return profile
    return None


def detect_rom_profile_from_bytes(
    rom: bytes,
    *,
    profiles_dir: Path = ROM_PROFILES_DIR,
) -> RomProfile | None:
    """Detect a supported regional ROM profile from the cartridge header (0xAC..0xB2, 0xBC)."""
    if len(rom) < 0xB2:
        return None
    try:
        game_code = rom[0xAC:0xB0].decode("ascii")
        maker_code = rom[0xB0:0xB2].decode("ascii")
    except UnicodeDecodeError:
        return None
    software_version = rom[0xBC] if len(rom) > 0xBC else None
    return load_rom_profile_by_game_code(
        game_code,
        maker_code,
        software_version=software_version,
        profiles_dir=profiles_dir,
    )


def active_rom_profile(ctx: Any = None) -> RomProfile:
    """Return the active regional profile bound to *ctx*, falling back to us."""
    candidate = getattr(ctx, "kirbyam_rom_profile", None)
    if isinstance(candidate, RomProfile):
        return candidate
    return DEFAULT_ROM_PROFILE


def base_patch_member_name(region: str) -> str:
    """Return the per-region bsdiff4 member name inside `.apkirbyam` archives."""
    normalized = region.strip().lower()
    if not _REGION_NAME_RE.fullmatch(normalized):
        raise ValueError(f"Invalid ROM profile region name: {region!r}")
    return f"base_patch_{normalized}.bsdiff4"


def base_patch_resource_path(region: str) -> str:
    """Return the package resource path for a regional base patch."""
    return f"data/{base_patch_member_name(region)}"
