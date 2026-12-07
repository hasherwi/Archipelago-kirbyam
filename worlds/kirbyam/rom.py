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

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any
from zipfile import ZipFile

from settings import get_settings
from worlds.Files import APPatchExtension, APProcedurePatch, APTokenMixin, APTokenTypes

from .conditional_routes import CANDY_FUSE as candy912_fuse
from .capture_the_flag import BOSS_FLAG_CONFIG_ROM_OFFSET, boss_flag_config
from .colors import encode_color_config
from .data import data
from .enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES, runtime_ability_mask
from .enemy_ability_runtime_patch import (
    STATUE_CONFIG_EMPTY, STATUE_CONFIG_ROM_OFFSET, STATUE_SLOT_ADDRESSES,
    build_statue_seed_config,
    build_enemy_copy_runtime_patch_writes,
    build_enemy_source_runtime_config,
    ENEMY_SOURCE_CONFIG_ROM_OFFSET,
    ENEMY_SOURCE_CONFIG_LEGACY,
    build_statue_runtime_allowed_mask,
)
from .enemy_health_scaling import (
    ENEMY_HEALTH_MULTIPLIER_MAX,
    ENEMY_HEALTH_MULTIPLIER_MIN,
    scale_enemy_health_tables,
)
from .options import AbilityRandomizationMode
from .phone_protocol import (
    PHONE_CONFIG_FILE, PHONE_CONFIG_OFFSET, PHONE_DISABLED_CONFIG, PHONE_ENABLED_CONFIG, validate_phone_patch_intent,
)
from .retain_ability import (
    RETAIN_ABILITY_CONFIG_OFF, RETAIN_ABILITY_CONFIG_ROM_OFFSET, retain_ability_config_bytes,
)
from .reward_art_config import REWARD_ART_CONFIG_EMPTY, REWARD_ART_CONFIG_ROM_OFFSET, build_reward_art_config
from .rom_profile import DEFAULT_ROM_PROFILE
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


def _initial_ability_gate_mask(world: "KirbyAmWorld") -> int:
    """Return the seed's gateable ability-ID mask, or zero when gating is off."""
    if not bool(world.options.ability_gating.value):
        return 0

    return runtime_ability_mask(getattr(world, "_seed_gateable_abilities", GATEABLE_ENEMY_COPY_ABILITIES))


class KirbyAmPatchExtension(APPatchExtension):
    """KirbyAM-specific AP procedure steps used while applying `.apkirbyam`."""

    game = "Kirby & The Amazing Mirror"

    @staticmethod
    def validate_production_phone_disabled(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject noncanonical Phone artifacts without repairing or enabling them."""
        expected = PHONE_DISABLED_CONFIG
        if rom[PHONE_CONFIG_OFFSET:PHONE_CONFIG_OFFSET + len(expected)] != expected:
            raise ValueError(
                "KirbyAM production Phone must remain disabled with the exact APPHN01 marker and zero enable word; "
                "rebuild the base patch and regenerate the seed"
            )
        return rom

    @staticmethod
    def validate_phone_seed_config(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Compare final bytes with explicit seed intent; never repair the base.

        Generation profile admission precedes writing this archive intent.
        """
        try:
            expected = validate_phone_patch_intent(caller.get_file(PHONE_CONFIG_FILE))
        except (KeyError, FileNotFoundError) as exc:
            raise ValueError("missing Phone patch intent; regenerate the seed") from exc
        if rom[PHONE_CONFIG_OFFSET:PHONE_CONFIG_OFFSET + len(expected)] != expected:
            raise ValueError("Phone ROM differs from seed intent; regenerate the seed")
        return rom

    @staticmethod
    def validate_area_keys_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches before per-seed tokens conceal their ABI."""
        expected = AREA_KEYS_CONFIG_ON.to_bytes(4, "little")
        if rom[AREA_KEYS_CONFIG_ROM_OFFSET:AREA_KEYS_CONFIG_ROM_OFFSET + 4] != expected:
            raise ValueError("Area Keys config marker missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_room16_timer_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        from .conditional_routes import Room16TimerContract
        if rom[Room16TimerContract.ROM_OFFSET:Room16TimerContract.ROM_OFFSET + 2] != bytes(2):
            raise ValueError("Room16 native switch timer differs from the expected base")
        return rom

    @staticmethod
    def validate_enemy_source_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Require the native source-policy ABI before applying seed tokens."""
        offset = ENEMY_SOURCE_CONFIG_ROM_OFFSET
        expected = ENEMY_SOURCE_CONFIG_LEGACY.to_bytes(4, "little") + bytes(32)
        if rom[offset:offset + 36] != expected:
            raise ValueError("Enemy source config marker missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_statue_seed_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        offset = STATUE_CONFIG_ROM_OFFSET
        if rom[offset:offset + len(STATUE_CONFIG_EMPTY)] != STATUE_CONFIG_EMPTY:
            raise ValueError("Statue assignment marker missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_room_visit_art_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """A new seed token must not conceal a base lacking the native art hook."""
        offset = ROOM_VISIT_ART_CONFIG_ROM_OFFSET
        if rom[offset:offset + 4] != ROOM_VISIT_ART_CORE_ONLY:
            raise ValueError("RoomSanity reward sprite config missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_candy912_fuse_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        offset = candy912_fuse.ROM_OFFSET
        if rom[offset:offset + 4] != candy912_fuse.STOCK_CONFIG:
            raise ValueError("Candy 9-12 fuse marker missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_retain_ability_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject stale base patches lacking the Retain Ability on Hit ABI."""
        offset = RETAIN_ABILITY_CONFIG_ROM_OFFSET
        if rom[offset:offset + 4] != RETAIN_ABILITY_CONFIG_OFF:
            raise ValueError("Retain Ability on Hit config marker missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def validate_reward_art_base(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Reject a stale base before seed tokens can conceal its missing marker."""
        offset = REWARD_ART_CONFIG_ROM_OFFSET
        if rom[offset:offset + len(REWARD_ART_CONFIG_EMPTY)] != REWARD_ART_CONFIG_EMPTY:
            raise ValueError("Location reward art config missing from base patch; rebuild the base patch")
        return rom

    @staticmethod
    def finalize_health_header(caller: APProcedurePatch, rom: bytes) -> bytes:
        """Version the ROM contract and recalculate the GBA header checksum."""
        from .vitality import decode_health_config
        decode_health_config(int.from_bytes(
            rom[HEALTH_INITIAL_ROM_OFFSET:HEALTH_INITIAL_ROM_OFFSET + 4], "little"
        ))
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
        return scale_enemy_health_tables(rom, percent)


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
    game = "Kirby & The Amazing Mirror"
    # Calculated with PowerShell Command:
    # Get-FileHash "D:\\...\\Kirby & The Amazing Mirror (USA).gba" -Algorithm MD5
    hash = DEFAULT_ROM_PROFILE.provenance.md5  # md5 hash of base USA rom
    patch_file_ending = ".apkirbyam"
    result_file_ending = ".gba"

    procedure = [
        ("apply_bsdiff4", ["base_patch.bsdiff4"]),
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
        ("apply_enemy_health_scaling", [ENEMY_HEALTH_MULTIPLIER_FILE]),
        ("apply_tokens", ["token_data.bin"]),
        ("finalize_health_header", []),
        # Keep this last: no later mutation may bypass artifact rejection.
        ("validate_phone_seed_config", []),
    ]

    def read_contents(self, opened_zipfile: ZipFile) -> dict[str, Any]:
        manifest = super().read_contents(opened_zipfile)
        expected = [[step, args] for step, args in type(self).procedure]
        if manifest.get("procedure") != expected:
            raise ValueError("unsupported KirbyAM patch procedure; regenerate the seed")
        return manifest

    @classmethod
    def get_source_data(cls) -> bytes:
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
    from .phone_traversal import validate_phone_profile
    validate_phone_profile(world, require_policy=True)
    from .conditional_routes import YellowCupidContract
    YellowCupidContract.validate_profile(world)
    config = PHONE_ENABLED_CONFIG
    patch.write_file(PHONE_CONFIG_FILE, config)
    patch.write_token(APTokenTypes.WRITE, PHONE_CONFIG_OFFSET + 8, config[8:])
    room_sanity = getattr(world.options, "room_sanity", False)
    all_rooms = bool(getattr(room_sanity, "value", room_sanity))
    patch.write_token(APTokenTypes.WRITE, ROOM_VISIT_ART_CONFIG_ROM_OFFSET,
                      ROOM_VISIT_ART_ALL if all_rooms else ROOM_VISIT_ART_CORE_ONLY)
    patch.write_token(APTokenTypes.WRITE, REWARD_ART_CONFIG_ROM_OFFSET,
                      build_reward_art_config(filled_locations))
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

    flag_config = boss_flag_config(getattr(world, "_flag_location_id", None))
    if flag_config is not None:
        patch.write_token(APTokenTypes.WRITE, BOSS_FLAG_CONFIG_ROM_OFFSET, flag_config)

    # Only write the auth token if a ROM address has been configured.
    # The injected base patch is expected to reserve 16 bytes for this.
    auth_addr = data.rom_addresses.get("auth_token") or data.rom_addresses.get("gArchipelagoInfo")
    if auth_addr is not None:
        patch.write_token(APTokenTypes.WRITE, auth_addr, world.auth)

    area_keys_option = getattr(world.options, "area_keys", True)
    area_keys_enabled = bool(getattr(area_keys_option, "value", area_keys_option))
    from .starting_mirror import random_starting_mirror_enabled
    area_keys_config = AREA_KEYS_CONFIG_ON if area_keys_enabled else AREA_KEYS_CONFIG_OFF
    if area_keys_enabled:
        area_keys_config |= STARTING_RAINBOW_ROUTE_KEY_CONFIG_BIT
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

    resolved_color_id, _ = world._get_resolved_starting_kirby_color()
    patch.write_token(
        APTokenTypes.WRITE,
        STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET,
        encode_color_config(int(resolved_color_id),
                            world._starting_kirby_color_randomize_on_room_transition_enabled()).to_bytes(4, "little"),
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

    patch.write_file("token_data.bin", patch.get_token_binary())
