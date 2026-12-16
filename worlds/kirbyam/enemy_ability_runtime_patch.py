"""Runtime ROM patch generation for copy-ability randomization.

This module converts slot-data policy into deterministic byte writes against
known enemy/object/statue ability table addresses in the Kirby AM ROM.

Address evidence sources:
- kamrandomizer enemy/object ability tables (kamrandomizer.py)
- ability statue lookup tables in katam/src/ability_objects.c

Notes:
- We patch entries that natively grant a non-zero ability, plus zero-id
    sources when `ability_randomization_passive_enemies` is enabled.
- Wait remains excluded via the existing policy whitelist.
- Statue writes are gated by the `ability_randomization_statues` option, inherit
    selected mode, always grant an ability, ignore passive/no-ability toggles,
    and exclude Mini, preserving the former default statue pool.
"""

from __future__ import annotations

import logging
from typing import Any

from .ability_randomization import (
    build_shuffled_enemy_type_assignments,
    ability_for_enemy_grant_event,
)
from .enemy_ability_data import (
    AbilitySource,
    ABILITY_NAME_TO_ID,
    ABILITY_SOURCES,
    ENEMY_ABILITY_TABLE_BASE_OFFSET,
    VALID_ENEMY_COPY_ABILITIES,
    runtime_ability_mask,
)
from .options import AbilityRandomizationMode
from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile, parse_hex_int

_MISSING_RUNTIME_ABILITY_NAMES = set(VALID_ENEMY_COPY_ABILITIES) - set(ABILITY_NAME_TO_ID)

logger = logging.getLogger(__name__)


# Ability statue tables from katam/src/ability_objects.c (USA defaults from rom_profiles/us.json):
_STATUE_TABLE_ABILITY_GROUPS: tuple[tuple[str, ...], ...] = (
    ("Beam", "Burning", "Laser", "Fire", "Stone", "Fighter", "Bomb", "Tornado"),
    ("Wheel", "Ice", "Spark", "Missile", "Smash", "Throw", "Hammer"),
    ("Parasol",),
    ("Sword", "Cutter", "Cupid"),
)
_STATUE_TABLE_OFFSETS = tuple(
    parse_hex_int(raw_off, field=f"rom_tables.statue_ability_table_offsets[{idx}]")
    for idx, raw_off in enumerate(DEFAULT_ROM_PROFILE.rom_tables["statue_ability_table_offsets"])
)
_STATUE_TABLES: tuple[tuple[int, tuple[str, ...]], ...] = tuple(
    zip(_STATUE_TABLE_OFFSETS, _STATUE_TABLE_ABILITY_GROUPS, strict=True)
)

STATUE_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("world_statue_config")
STATUE_CONFIG_MARKER = b"APST01\0\0"


def statue_slot_addresses(profile: RomProfile = DEFAULT_ROM_PROFILE) -> tuple[int, ...]:
    """Return the 19 world-statue ROM ability-table offsets for *profile*."""
    return tuple(
        base_address + index
        for base_address, abilities in zip(
            profile.statue_ability_table_offsets,
            _STATUE_TABLE_ABILITY_GROUPS,
            strict=True,
        )
        for index in range(len(abilities))
    )


STATUE_SLOT_ADDRESSES = statue_slot_addresses(DEFAULT_ROM_PROFILE)
STATUE_CONFIG_EMPTY = STATUE_CONFIG_MARKER + bytes(20)
COPY_ABILITY_ROOM = 970


def build_statue_seed_config(mode: int, enabled: bool, writes: dict[int, int]) -> bytes:
    """Encode the 28-byte world-statue ROM extension slot for *mode* and *writes*."""
    if not enabled or not mode:
        return STATUE_CONFIG_EMPTY
    if mode not in (1, 2):
        raise ValueError(f"Unknown statue randomization mode {mode}")
    try:
        grants = bytes(writes[address] for address in STATUE_SLOT_ADDRESSES)
    except KeyError as exc:
        raise ValueError("Missing verified statue assignment") from exc
    if len(grants) != 19 or any(not 0 < ability < 32 for ability in grants):
        raise ValueError("Invalid statue ability ID in assignment")
    return STATUE_CONFIG_MARKER + bytes([mode]) + grants


_STATUE_SLOT_LABELS: dict[str, str] = {
    f"STATUE:{base_address + index:06X}": f"{default_ability} Statue"
    for base_address, default_abilities in _STATUE_TABLES
    for index, default_ability in enumerate(default_abilities)
}

_MINI_ABILITY_NAME = "Mini"


def _validate_runtime_ability_ids() -> None:
    if _MISSING_RUNTIME_ABILITY_NAMES:
        raise ValueError(
            "runtime ability ID mapping missing for whitelist entries (by name): "
            f"{sorted(_MISSING_RUNTIME_ABILITY_NAMES)}"
        )


def _ability_name_to_id(name: str) -> int:
    if name not in ABILITY_NAME_TO_ID:
        raise ValueError(f"unsupported runtime enemy ability name in policy: {name}")
    return ABILITY_NAME_TO_ID[name]


def _normalized_statue_pool(policy: dict[str, Any]) -> list[str]:
    # Statue randomization always grants an ability and uses the current mode.
    pool = [str(name) for name in policy.get("allowed_abilities", [])]
    # Preserve the former default statue pool, independently of legacy keys.
    pool = [name for name in pool if name != _MINI_ABILITY_NAME]
    if not pool:
        raise ValueError("statue ability pool cannot be empty after Minny filtering")
    return pool


def build_statue_runtime_allowed_mask(
    policy: dict[str, Any],
    include_statues: bool = False,
) -> int:
    """Return the exact ability-ID mask allowed for live statue rerolls.

    A zero mask disables per-touch statue rerolls.  Otherwise the mask is built
    from the same normalized statue pool used for generation-time table writes,
    so runtime behavior automatically honors the mode, statue toggle, custom
    whitelist, and fixed Mini exclusion. Statue-specific
    semantics intentionally ignore passive-enemy and no-ability options.
    """
    mode = int(policy.get("mode", AbilityRandomizationMode.option_off))
    if not include_statues or mode == AbilityRandomizationMode.option_off:
        return 0
    if mode not in (
        AbilityRandomizationMode.option_shuffled,
        AbilityRandomizationMode.option_completely_random,
    ):
        raise ValueError(f"unsupported enemy copy-ability randomization mode: {mode}")

    _validate_runtime_ability_ids()
    return runtime_ability_mask(_normalized_statue_pool(policy))


def _statue_assignment_inputs(policy: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    normalized = {**policy, "allowed_abilities": _normalized_statue_pool(policy),
                  "ability_randomization_no_ability_weight": 0}
    return normalized, list(_STATUE_SLOT_LABELS)


def _build_statue_assignments(policy: dict[str, Any]) -> dict[str, str]:
    normalized, slot_keys = _statue_assignment_inputs(policy)
    return {key: ability_for_enemy_grant_event(normalized, f"statue:{key}", key) for key in slot_keys}


def _is_source_enabled(source: AbilitySource, policy: dict[str, Any]) -> bool:
    # Keep Minny fixed to preserve vanilla Mini corridor access.
    if source.key == "MINNY":
        return False
    if source.kind == "miniboss" and not bool(policy.get("ability_randomization_minibosses", True)):
        return False
    if source.kind == "boss_spawned" and not bool(policy.get("ability_randomization_boss_spawns", True)):
        return False
    return True


def _source_event_key(source: AbilitySource) -> str:
    address_fragment = ",".join(f"{address:06X}" for address in source.addresses)
    return f"{source.kind}:{source.key}:{address_fragment}"


def _included_randomizable_sources(policy: dict[str, Any]) -> tuple[list[AbilitySource], set[str]]:
    randomize_non_ability = bool(policy.get("ability_randomization_passive_enemies", False))

    included_sources: list[AbilitySource] = []
    excluded_unswallowable_sources: set[str] = set()
    for source in ABILITY_SOURCES:
        # Preserve vanilla no-ability entries unless the option explicitly enables them.
        if source.default_ability_id == 0 and not randomize_non_ability:
            continue

        if source.kind == "enemy" and not source.can_be_swallowed:
            excluded_unswallowable_sources.add(source.key)
            continue
        if not _is_source_enabled(source, policy):
            continue

        included_sources.append(source)

    return included_sources, excluded_unswallowable_sources


ROOM16_FOLEY_SWAP = "room16_foley_swap"
SHUFFLE_SOURCE_SWAPS = "shuffle_source_swaps"
SHUFFLE_POOL_EXCHANGE = "shuffle_pool_exchange"
SHUFFLE_STATUE_RESERVATIONS = "shuffle_statue_reservations"
MAX_SHUFFLE_SOURCE_SWAPS = 32
MAX_SHUFFLE_STATUE_RESERVATIONS = 4


def _statue_reservations(policy: dict[str, Any]) -> dict[str, str]:
    if SHUFFLE_STATUE_RESERVATIONS not in policy:
        return {}
    raw = policy[SHUFFLE_STATUE_RESERVATIONS]
    if (policy.get("mode") != AbilityRandomizationMode.option_shuffled or ROOM16_FOLEY_SWAP in policy
            or policy.get("ability_randomization_no_ability_weight") != 100
            or not isinstance(raw, dict) or not 0 < len(raw) <= MAX_SHUFFLE_STATUE_RESERVATIONS
            or any(not isinstance(key, str) or not key.startswith("STATUE:") or not isinstance(value, str)
                   for key, value in raw.items())
            or len(set(raw.values())) != len(raw)):
        raise ValueError("Invalid Standard Shuffle statue roster reservation")
    return raw


def _reserve_statue_grants(policy: dict[str, Any], assignments: dict[str, str]) -> dict[str, str]:
    reservations = _statue_reservations(policy)
    pool = set(_normalized_statue_pool(policy)) if reservations else set()
    if not reservations.keys() <= assignments.keys() or not set(reservations.values()) <= pool:
        raise ValueError("Shuffle reservation must use an enabled world statue and eligible ability")
    if set(reservations.values()) & set(assignments.values()):
        raise ValueError("Shuffle roster may reserve only a missing ability")
    return {**assignments, **reservations} if reservations else assignments


def _source_swaps(policy: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    if SHUFFLE_SOURCE_SWAPS not in policy:
        return ()
    raw = policy[SHUFFLE_SOURCE_SWAPS]
    if (policy.get("mode") != AbilityRandomizationMode.option_shuffled or ROOM16_FOLEY_SWAP in policy
            or not isinstance(raw, (tuple, list)) or not 0 < len(raw) <= MAX_SHUFFLE_SOURCE_SWAPS):
        raise ValueError("Invalid logic-aware ability shuffle plan")
    swaps = []
    for pair in raw:
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2
                or any(not isinstance(key, str) or not key for key in pair) or pair[0] == pair[1]
                or pair[0].startswith("STATUE:") != pair[1].startswith("STATUE:")):
            raise ValueError("Invalid logic-aware ability source swap")
        swaps.append((pair[0], pair[1]))
    return tuple(swaps)


def _apply_source_swaps(policy: dict[str, Any], assignments: dict[str, str], *, statues: bool) -> dict[str, str]:
    """Rearrange only existing grants in the same enabled source pool."""
    for first, second in _source_swaps(policy):
        if first.startswith("STATUE:") != statues:
            continue
        if (first not in assignments or second not in assignments
                or assignments[first] == assignments[second]):
            raise ValueError("Logic-aware shuffle swap has no distinct enabled grants")
        assignments[first], assignments[second] = assignments[second], assignments[first]
    return assignments


def shuffled_source_grants(policy: dict[str, Any], include_statues: bool) -> dict[str, str]:
    """Return the exact movable grants; fixed enemies and Copy Room are not donors."""
    if not include_statues and (_statue_reservations(policy)
                                or any(first.startswith("STATUE:") for first, _ in _source_swaps(policy))):
        raise ValueError("Logic-aware shuffle cannot move disabled statue grants")
    enemies, _ = _included_randomizable_sources(policy)
    return _resolved_shuffle_grants(policy, enemies, include_statues)


def _resolved_shuffle_grants(policy: dict[str, Any], enemies: list[AbilitySource],
                             include_statues: bool) -> dict[str, str]:
    # Repair transforms apply in fixed order (validated mutually exclusive where required):
    # 1) base enemies + optional ROOM16_FOLEY_SWAP, 2) base statues + SHUFFLE_STATUE_RESERVATIONS,
    # 3) SHUFFLE_POOL_EXCHANGE across enemy/statue pools, 4) same-pool SHUFFLE_SOURCE_SWAPS.
    enemy_grants = _base_enemy_assignments(policy, enemies)
    statue_grants: dict[str, str] = {}
    if include_statues:
        normalized, slots = _statue_assignment_inputs(policy)
        statue_grants = _reserve_statue_grants(policy, build_shuffled_enemy_type_assignments(normalized, slots))
    if SHUFFLE_POOL_EXCHANGE in policy:
        _apply_pool_exchange(policy, enemy_grants, statue_grants)
    _apply_source_swaps(policy, enemy_grants, statues=False)
    if include_statues:
        enemy_grants.update(_apply_source_swaps(policy, statue_grants, statues=True))
    return enemy_grants


def _apply_pool_exchange(policy: dict[str, Any], enemies: dict[str, str], statues: dict[str, str]) -> None:
    pair = policy[SHUFFLE_POOL_EXCHANGE]
    if (policy.get("mode") != AbilityRandomizationMode.option_shuffled
            or not 0 <= policy.get("ability_randomization_no_ability_weight", 100) < 100
            or {ROOM16_FOLEY_SWAP, SHUFFLE_STATUE_RESERVATIONS} & policy.keys()
            or not isinstance(pair, (tuple, list)) or len(pair) != 2
            or any(not isinstance(key, str) for key in pair)
            or pair[0] not in enemies or pair[1] not in statues):
        raise ValueError("Invalid Standard Shuffle enemy/statue exchange")
    enemy, statue = pair
    outgoing, incoming = enemies[enemy], statues[statue]
    if (outgoing == incoming or not {outgoing, incoming} <= set(_normalized_statue_pool(policy))
            or "Normal" in (outgoing, incoming)):
        raise ValueError("Shuffle exchange must trade two distinct eligible abilities")
    enemies[enemy], statues[statue] = incoming, outgoing


def _base_enemy_assignments(policy: dict[str, Any], sources: list[AbilitySource]) -> dict[str, str]:
    assignments = build_shuffled_enemy_type_assignments(policy, (source.key for source in sources))
    if ROOM16_FOLEY_SWAP in policy:
        donor = policy[ROOM16_FOLEY_SWAP]
        if (not isinstance(donor, str) or donor == "FOLEY" or donor not in assignments
                or "FOLEY" not in assignments
                or assignments[donor] == "Normal"):
            raise ValueError("Invalid Room 4-16 shuffled Foley donor")
        assignments["FOLEY"], assignments[donor] = assignments[donor], assignments["FOLEY"]
    return assignments


def room16_foley_swap_candidates(policy: dict[str, Any], abilities: frozenset[str]) -> tuple[str, ...]:
    """Return stable eligible enemy donors, without changing the grant multiset."""
    sources, _ = _included_randomizable_sources(policy)
    assignments = _apply_source_swaps(policy, _base_enemy_assignments(policy, sources), statues=False)
    if "FOLEY" not in assignments:
        return ()
    return tuple(key for key, ability in assignments.items()
                 if key != "FOLEY" and ability in abilities and ability != assignments["FOLEY"])


# Versioned immutable extension config. Version zero preserves legacy seeds.
ENEMY_SOURCE_CONFIG_ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("enemy_source_config")
ENEMY_SOURCE_CONFIG_MAGIC = 0x41534501
ENEMY_SOURCE_CONFIG_LEGACY = 0x41534500


def build_enemy_source_runtime_config(policy: dict[str, Any]) -> bytes:
    """Encode the 36-byte eligible source ABI (u32 magic + 8x u32 256-bit bitmap)."""
    words = [0] * 8
    sources, _ = _included_randomizable_sources(policy)
    if int(policy.get("mode", AbilityRandomizationMode.option_off)) == AbilityRandomizationMode.option_off:
        sources = []
    for source in sources:
        for address in source.addresses:
            index, remainder = divmod(address - ENEMY_ABILITY_TABLE_BASE_OFFSET, 24)
            if remainder or not 0 <= index < 256:
                raise ValueError(f"Unverified enemy source table address: {address:#x}")
            words[index >> 5] |= 1 << (index & 31)
    return b"".join(word.to_bytes(4, "little") for word in [ENEMY_SOURCE_CONFIG_MAGIC, *words])


def build_enemy_copy_spoiler_rows(
    policy: dict[str, Any],
    include_statues: bool = False,
) -> list[tuple[str, str, str]]:
    """Return deterministic spoiler rows: (source_kind, source_key, assigned_ability)."""
    mode = int(policy.get("mode", AbilityRandomizationMode.option_off))
    _source_swaps(policy)  # Validate the plan even for an enemy-only projection.
    _statue_reservations(policy)
    if SHUFFLE_POOL_EXCHANGE in policy and mode != AbilityRandomizationMode.option_shuffled:
        raise ValueError("Enemy/statue exchange requires Shuffle")
    if mode == AbilityRandomizationMode.option_off:
        return []

    included_sources, _ = _included_randomizable_sources(policy)

    shuffled_assignments: dict[str, str] = {}
    if mode == AbilityRandomizationMode.option_shuffled:
        shuffled_assignments = _resolved_shuffle_grants(policy, included_sources, include_statues)

    rows: list[tuple[str, str, str]] = []
    for source in included_sources:
        if mode == AbilityRandomizationMode.option_shuffled:
            ability_name = shuffled_assignments[source.key]
        elif mode == AbilityRandomizationMode.option_completely_random:
            ability_name = ability_for_enemy_grant_event(policy, _source_event_key(source), source.key)
        else:
            raise ValueError(f"unsupported enemy ability randomization mode: {mode}")
        rows.append((source.kind, source.key, ability_name))

    if include_statues:
        statue_assignments = (shuffled_assignments if mode == AbilityRandomizationMode.option_shuffled
                              else _build_statue_assignments(policy))
        for base_address, default_abilities in _STATUE_TABLES:
            for index, _ in enumerate(default_abilities):
                slot_key = f"STATUE:{base_address + index:06X}"
                rows.append(("statue", _STATUE_SLOT_LABELS.get(slot_key, slot_key), statue_assignments[slot_key]))

    rows.sort(key=lambda row: (row[0], row[1]))
    return rows


def build_enemy_copy_runtime_patch_writes(
    policy: dict[str, Any],
    include_statues: bool = False,
) -> dict[int, int]:
    """Return deterministic ROM writes for enemy copy-ability randomization.

    Returns a dict of ROM file offsets -> byte value (ability id).

    This function handles the static ROM-patch path: each included enemy ability
    source address is overwritten with a deterministic ability ID at patch time.

    For ``option_shuffled`` mode, each enemy type maps to a fixed ability chosen
    deterministically from the allowed pool.

    For ``option_completely_random`` mode, each patched source entry maps
    independently to a deterministic ability (per source, not per live grant).
    At runtime, the payload's per-swallow reroll hook overrides these static
    values with a fresh random roll on every swallow event using the runtime
    config written by the client (``ability_randomization_*_runtime`` mailbox
    fields); the static writes here serve as a safe fallback when the runtime
    hook has not yet fired.  Included statues likewise receive generation-time
    fallback writes, while the transition-start payload hook uses
    :func:`build_statue_runtime_allowed_mask` for a fresh per-touch roll.
    """
    mode = int(policy.get("mode", AbilityRandomizationMode.option_off))
    _source_swaps(policy)  # Validate the plan even for an enemy-only projection.
    _statue_reservations(policy)
    if SHUFFLE_POOL_EXCHANGE in policy and mode != AbilityRandomizationMode.option_shuffled:
        raise ValueError("Enemy/statue exchange requires Shuffle")
    if mode == AbilityRandomizationMode.option_off:
        return {}

    _validate_runtime_ability_ids()

    included_sources, excluded_unswallowable_sources = _included_randomizable_sources(policy)

    shuffled_assignments: dict[str, str] = {}
    if mode == AbilityRandomizationMode.option_shuffled:
        shuffled_assignments = _resolved_shuffle_grants(policy, included_sources, include_statues)

    writes: dict[int, int] = {}
    for source in included_sources:

        if mode == AbilityRandomizationMode.option_shuffled:
            ability_name = shuffled_assignments[source.key]
        elif mode == AbilityRandomizationMode.option_completely_random:
            # Keep mapping stable per source independent of list ordering and toggles.
            ability_name = ability_for_enemy_grant_event(policy, _source_event_key(source), source.key)
        else:
            raise ValueError(f"unsupported enemy copy-ability randomization mode: {mode}")

        ability_id = _ability_name_to_id(ability_name)
        for address in source.addresses:
            existing = writes.get(address)
            if existing is not None and existing != ability_id:
                raise ValueError(
                    f"conflicting runtime patch writes for address 0x{address:06X}: {existing} vs {ability_id}"
                )
            writes[address] = ability_id

    if include_statues:
        statue_assignments = (shuffled_assignments if mode == AbilityRandomizationMode.option_shuffled
                              else _build_statue_assignments(policy))
        for base_address, default_abilities in _STATUE_TABLES:
            for index, _ in enumerate(default_abilities):
                slot_key = f"STATUE:{base_address + index:06X}"
                ability_name = statue_assignments[slot_key]
                ability_id = _ability_name_to_id(ability_name)
                writes[base_address + index] = ability_id

    if excluded_unswallowable_sources:
        logger.info(
            "Excluded unswallowable enemies from copy-ability randomization pool: %s",
            ", ".join(sorted(excluded_unswallowable_sources)),
        )

    return writes
