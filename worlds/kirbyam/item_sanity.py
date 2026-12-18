"""Seed-side ABI, ROM base guard, and EWRAM bitfield codec for Item Sanity (Issue #382)."""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
import struct
from typing import TYPE_CHECKING, Any, Callable

from BaseClasses import Location

from .data import LocationCategory, data, load_json_data
from .locations import KirbyAmLocation
from .reward_art_types import RewardArt, reward_art_for_item
from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile

if TYPE_CHECKING:
    pass


ITEM_SANITY_HOOK_INFO_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("item_sanity_hook_info")
ITEM_SANITY_HOOK_INFO_MAGIC = b"AIB1"
ITEM_SANITY_HOOK_INFO_SIZE = 8

ITEM_SANITY_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("item_sanity_config")
ITEM_SANITY_CONFIG_MAGIC = b"AIS1"
ITEM_SANITY_CONFIG_SIZE = 0x180
ITEM_SANITY_COUNT = 371
ITEM_SANITY_CONFIG_OFF = (
    ITEM_SANITY_CONFIG_MAGIC
    + bytes([0, 0])
    + ITEM_SANITY_COUNT.to_bytes(2, "little")
    + bytes(ITEM_SANITY_CONFIG_SIZE - 8)
)

GROUND_ITEM_STATE_EWRAM_ADDR = DEFAULT_ROM_PROFILE.ram_transport["ground_item_state"]
GROUND_ITEM_STATE_MAGIC = 0x31494741  # "AGI1"
GROUND_ITEM_BITFIELD_WORDS = 12
GROUND_ITEM_BITFIELD_BYTES = GROUND_ITEM_BITFIELD_WORDS * 4
GROUND_ITEM_STATE_SIZE = 0x70

COPY_ABILITY_ROOM_ITEM_LABEL = "Copy Ability Room"
CONSERVATIVE_OBSTACLE_ABILITY_LABELS: dict[str, tuple[str, ...]] = {
    "peg": ("Hammer Ability", "Smash Ability", "Stone Ability"),
    "peg_after_metal": ("Hammer Ability", "Smash Ability"),
    "metal_wall": ("Burning Ability", "Hammer Ability", "Smash Ability"),
    "metal_floor": ("Hammer Ability", "Smash Ability", "Stone Ability"),
    "metal_after_peg": ("Hammer Ability", "Smash Ability"),
    "metal_underwater": ("Hammer Ability",),
    "rope": ("Cupid Ability", "Cutter Ability", "Smash Ability", "Sword Ability"),
}


@lru_cache(maxsize=1)
def _load_ground_item_obstacle_rules() -> dict[str, dict[str, str]]:
    """Load and validate static obstacle rules keyed by ground-item location key."""
    manifest = load_json_data("ground_item_manifest.json")
    if not isinstance(manifest, dict):
        raise ValueError("ground_item_manifest.json must be a JSON object")
    entries = manifest.get("entries")
    if not isinstance(entries, list):
        raise ValueError("ground_item_manifest.json must contain an 'entries' list")
    rules_by_key: dict[str, dict[str, str]] = {}
    for entry in entries:
        loc_key = entry["location_key"]
        obstacle_rule = entry.get("obstacle_rule")
        if obstacle_rule is None:
            continue
        if not isinstance(obstacle_rule, dict):
            raise ValueError(f"Invalid ground-item obstacle_rule for {loc_key!r}: expected dict")
        kind = obstacle_rule.get("kind")
        if kind == "shared_traversal_target":
            target_id = obstacle_rule.get("target_id")
            if not isinstance(target_id, str) or not target_id:
                raise ValueError(f"Invalid shared_traversal_target for {loc_key!r}")
        elif kind == "conservative_obstacle":
            obstacle = obstacle_rule.get("obstacle")
            if obstacle not in CONSERVATIVE_OBSTACLE_ABILITY_LABELS:
                raise ValueError(f"Unknown conservative obstacle {obstacle!r} for {loc_key!r}")
        elif kind == "heave_ho_phone_or_advanced_hammer":
            pass
        elif kind == "rope_with_upstream_entry":
            rope_entry_region = obstacle_rule.get("rope_entry_region")
            if not isinstance(rope_entry_region, str) or rope_entry_region not in data.regions:
                raise ValueError(f"Invalid rope_entry_region {rope_entry_region!r} for {loc_key!r}")
        else:
            raise ValueError(f"Unknown obstacle_rule kind {kind!r} for {loc_key!r}")
        rules_by_key[loc_key] = dict(obstacle_rule)
    return rules_by_key


def _build_conservative_obstacle_rule(player: int, gating: bool, obstacle: str) -> Callable[[Any], bool]:
    """Build a conservative Copy Ability obstacle rule for an audited ground item."""
    required_abilities = CONSERVATIVE_OBSTACLE_ABILITY_LABELS[obstacle]
    if not gating:
        def _no_gating_rule(state: Any) -> bool:
            return bool(state.has(COPY_ABILITY_ROOM_ITEM_LABEL, player))

        return _no_gating_rule

    def _gated_rule(state: Any) -> bool:
        return bool(
            state.has(COPY_ABILITY_ROOM_ITEM_LABEL, player)
            and any(state.has(ability, player) for ability in required_abilities)
        )

    return _gated_rule


def _build_heave_ho_phone_or_advanced_hammer_rule(
    world: Any, gating: bool, advanced: bool
) -> Callable[[Any], bool]:
    """Build rule for the Rainbow 1-46 Large Heave-Ho Block (Phone or Advanced Hammer)."""
    from .phone_traversal import PHONE, _repeatable_goal_games

    player = world.player
    goal_games = _repeatable_goal_games(world)

    def phone_rule(state: Any) -> bool:
        return bool(state.has(PHONE, player) and any(game.can_reach(state) for game in goal_games))

    if not advanced:
        return phone_rule
    hammer_rule = _build_conservative_obstacle_rule(player, gating, "metal_underwater")

    def combined_rule(state: Any) -> bool:
        return phone_rule(state) or hammer_rule(state)

    return combined_rule


def _build_rope_with_upstream_entry_rule(
    player: int, gating: bool, rope_entry_region: str
) -> Callable[[Any], bool]:
    """Build rule for an upstream-cut rope requiring Smash or upstream entry + blade."""
    from .data import format_region_label

    if not gating:
        def _no_gating_rule(state: Any) -> bool:
            return bool(state.has(COPY_ABILITY_ROOM_ITEM_LABEL, player))

        return _no_gating_rule
    entry_label = format_region_label(rope_entry_region)
    non_smash_rope = ("Cupid Ability", "Cutter Ability", "Sword Ability")

    def rule(state: Any) -> bool:
        if not state.has(COPY_ABILITY_ROOM_ITEM_LABEL, player):
            return False
        if state.has("Smash Ability", player):
            return True
        return bool(
            state.can_reach_region(entry_label, player)
            and any(state.has(ability, player) for ability in non_smash_rope)
        )

    return rule


def _build_shared_target_rule(
    world: Any,
    policy: Any,
    target_id: str,
    gating: bool,
    advanced: bool,
) -> Callable[[Any], bool]:
    """Compile a live or static traversal-witness access rule for a shared obstacle target."""
    from . import conditional_routes
    from .conditional_routes import Room16TimerContract
    from .peg_traversal import peg_witness_graphs
    from .phone_traversal import phone_alternative_rule
    from .traversal_data import room_traversal_target
    from .traversal_rules import (
        _or_access_rule,
        target_applies,
        target_graphs,
        target_uses_standard_carry_limit,
        witness_access_rule,
    )

    row = room_traversal_target(target_id)
    area_keys = world._area_keys_enabled()
    bundle = getattr(world, "_dynamic_traversal_bundle", None)
    if row["kind"] == "peg":
        if bundle is not None:
            graphs, carry_limited = bundle.effective_graphs_and_carry_limit(
                target_id, policy, gating=gating, retries=True,
            )
        else:
            carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
            graphs = peg_witness_graphs(row, area_keys, advanced=advanced)
        return witness_access_rule(
            world,
            policy,
            graphs,
            gating,
            retries=True,
            advanced=advanced,
            enforce_carry_limit=carry_limited,
        )

    active_contracts = frozenset(name for name, enabled in (
        (conditional_routes.CANDY_FUSE.CONTRACT, getattr(world, "_candy912_linked_west_fuse", False)),
        (Room16TimerContract.CONTRACT, Room16TimerContract.enabled(policy)),
        (conditional_routes.MUSTARD_MAP_LIVE_CUTTER, conditional_routes.mustard_map_live_cutter_enabled(world, policy)),
    ) if enabled)
    profile_graphs = (
        conditional_routes.active_graphs(row, active_contracts, policy)
        + conditional_routes.mode_scoped_graphs(
            row,
            policy,
            area_keys=area_keys,
            options=world.options,
        )
    )
    applies = target_applies(row, policy)
    if not applies and not profile_graphs:
        if row.get("fail_closed"):
            return lambda state: False
        return lambda state: True

    if bundle is not None:
        from .traversal_rules import _graph_still_live

        extra_live = tuple(g for g in profile_graphs if _graph_still_live(world, g))
        if applies:
            dyn_graphs = bundle.graphs_for_target(target_id, policy=policy)
            graphs, carry_limited = bundle.effective_graphs_and_carry_limit(
                target_id,
                policy,
                gating=gating,
                retries=True,
                extra_graphs=tuple(g for g in extra_live if g not in dyn_graphs),
            )
        else:
            graphs = extra_live
            carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
    else:
        carry_limited = target_uses_standard_carry_limit(row, advanced=advanced, policy=policy)
        graphs = ((target_graphs(row, area_keys, advanced=advanced) if applies else ()) + profile_graphs)
    graphs_rule = witness_access_rule(
        world,
        policy,
        graphs,
        gating,
        retries=True,
        advanced=advanced,
        enforce_carry_limit=carry_limited,
        shared_route_items=True,
    )
    phone_alt = phone_alternative_rule(world, row["location"]) if row.get("location") else None
    if phone_alt is not None:
        return _or_access_rule(graphs_rule, phone_alt)
    return graphs_rule


def install_ground_item_rules(world: Any) -> None:
    """Install obstacle access rules on ground-item locations when ``item_sanity`` is enabled."""
    from worlds.generic.Rules import add_rule
    from .traversal import SourcePolicy
    from .traversal_rules import advanced_traversal_enabled

    if not bool(getattr(getattr(world.options, "item_sanity", None), "value", 0)):
        return

    raw_policy = getattr(world, "_enemy_copy_ability_policy", None)
    policy = SourcePolicy.for_world(world, raw_policy) if isinstance(raw_policy, dict) else None
    gating = world._ability_gating_enabled()
    advanced = advanced_traversal_enabled(world)

    shared_rule_cache: dict[str, Callable[[Any], bool]] = {}
    conservative_rule_cache: dict[str, Callable[[Any], bool]] = {}
    heave_ho_rule: Callable[[Any], bool] | None = None
    rope_entry_rule_cache: dict[str, Callable[[Any], bool]] = {}

    for loc_key, spec in _load_ground_item_obstacle_rules().items():
        loc_meta = data.locations.get(loc_key)
        if loc_meta is None:
            continue
        try:
            location = world.multiworld.get_location(loc_meta.label, world.player)
        except KeyError:
            continue

        kind = spec["kind"]
        if kind == "shared_traversal_target":
            if policy is None:
                continue
            target_id = spec["target_id"]
            if target_id not in shared_rule_cache:
                shared_rule_cache[target_id] = _build_shared_target_rule(
                    world, policy, target_id, gating, advanced
                )
            add_rule(location, shared_rule_cache[target_id])
        elif kind == "conservative_obstacle":
            obstacle = spec["obstacle"]
            if obstacle not in conservative_rule_cache:
                conservative_rule_cache[obstacle] = _build_conservative_obstacle_rule(
                    world.player, gating, obstacle
                )
            add_rule(location, conservative_rule_cache[obstacle])
        elif kind == "heave_ho_phone_or_advanced_hammer":
            if heave_ho_rule is None:
                heave_ho_rule = _build_heave_ho_phone_or_advanced_hammer_rule(
                    world, gating, advanced
                )
            add_rule(location, heave_ho_rule)
        elif kind == "rope_with_upstream_entry":
            rope_entry_region = spec["rope_entry_region"]
            if rope_entry_region not in rope_entry_rule_cache:
                rope_entry_rule_cache[rope_entry_region] = _build_rope_with_upstream_entry_rule(
                    world.player, gating, rope_entry_region
                )
            add_rule(location, rope_entry_rule_cache[rope_entry_region])


def build_item_sanity_config(enabled: bool, filled_locations: Iterable[Location]) -> bytes:
    """Serialize the 0x180-byte per-seed Item Sanity config and reward-art array."""
    if not enabled:
        return ITEM_SANITY_CONFIG_OFF

    variants = bytearray([int(RewardArt.GEM)] * ITEM_SANITY_COUNT)
    seen_bits: set[int] = set()
    for location in filled_locations:
        if not isinstance(location, KirbyAmLocation) or location.key is None or location.address is None:
            continue
        location_data = data.locations.get(location.key)
        if location_data is None or location_data.category != LocationCategory.GROUND_ITEM:
            continue
        if location.address != location_data.location_id or location_data.bit_index is None:
            continue
        bit = location_data.bit_index
        if not 0 <= bit < ITEM_SANITY_COUNT:
            raise ValueError(f"Ground item bit_index out of range: {bit}")
        art = int(reward_art_for_item(location.item, location.player))
        if bit in seen_bits and variants[bit] != art:
            raise ValueError(f"Conflicting Kirby item-sanity reward art for bit {bit}")
        seen_bits.add(bit)
        variants[bit] = art

    buffer = bytearray(ITEM_SANITY_CONFIG_SIZE)
    buffer[0:4] = ITEM_SANITY_CONFIG_MAGIC
    buffer[4] = 1
    buffer[5] = 0
    struct.pack_into("<H", buffer, 6, ITEM_SANITY_COUNT)
    buffer[8:8 + ITEM_SANITY_COUNT] = variants
    return bytes(buffer)


def validate_item_sanity_base_bytes(rom: bytes, profile: RomProfile) -> None:
    """Fail closed unless *rom* carries valid Item Sanity base hooks and disabled config."""
    hook_off = profile.extension_offset("item_sanity_hook_info")
    hook_slice = rom[hook_off:hook_off + ITEM_SANITY_HOOK_INFO_SIZE]
    if len(hook_slice) != ITEM_SANITY_HOOK_INFO_SIZE or hook_slice[:4] != ITEM_SANITY_HOOK_INFO_MAGIC:
        raise ValueError(
            "KirbyAM base ROM is missing the Item Sanity hook descriptor ('AIB1'). "
            "Rebuild the regional base_patch_*.bsdiff4 files."
        )
    orig_create_bonus = int.from_bytes(hook_slice[4:8], "little")
    bonus_start, bonus_end = profile.bonus_code_range()
    rom_offset = orig_create_bonus - profile.linker.rom_base
    if (orig_create_bonus & 1) != 1 or not (bonus_start <= rom_offset < bonus_end):
        raise ValueError(
            f"KirbyAM base ROM has invalid orig_create_bonus pointer 0x{orig_create_bonus:08X} "
            f"(expected Thumb pointer in 0x{profile.linker.rom_base + bonus_start:08X}"
            f"..0x{profile.linker.rom_base + bonus_end:08X}). "
            "Rebuild the regional base_patch_*.bsdiff4 files."
        )

    cfg_off = profile.extension_offset("item_sanity_config")
    cfg_slice = rom[cfg_off:cfg_off + ITEM_SANITY_CONFIG_SIZE]
    if cfg_slice != ITEM_SANITY_CONFIG_OFF:
        raise ValueError(
            "KirbyAM base ROM Item Sanity config must start disabled in the base patch. "
            "Rebuild the regional base_patch_*.bsdiff4 files."
        )


def encode_ground_item_bitfield(bit_indices: Iterable[int]) -> bytes:
    """Encode a set of ground-item bit indices (0..370) as 12 little-endian u32 words."""
    words = [0] * GROUND_ITEM_BITFIELD_WORDS
    for bit in bit_indices:
        if not 0 <= bit < ITEM_SANITY_COUNT:
            raise ValueError(f"Ground item bit index out of range: {bit}")
        words[bit >> 5] |= 1 << (bit & 31)
    return struct.pack(f"<{GROUND_ITEM_BITFIELD_WORDS}I", *words)


def decode_ground_item_bitfield(raw: bytes) -> set[int]:
    """Decode a 48-byte EWRAM ground-item bitfield into valid bit indices (0..370)."""
    if len(raw) != GROUND_ITEM_BITFIELD_BYTES:
        raise ValueError(
            f"Expected {GROUND_ITEM_BITFIELD_BYTES} bytes for ground-item bitfield, got {len(raw)}"
        )
    words = struct.unpack(f"<{GROUND_ITEM_BITFIELD_WORDS}I", raw)
    bits: set[int] = set()
    for word_idx, word in enumerate(words):
        if word == 0:
            continue
        base = word_idx << 5
        for sub_bit in range(32):
            if word & (1 << sub_bit):
                idx = base + sub_bit
                if idx < ITEM_SANITY_COUNT:
                    bits.add(idx)
    return bits
