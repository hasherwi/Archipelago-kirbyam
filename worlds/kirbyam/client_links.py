"""Pure protocol helpers, constants, and WRAM snapshot decoders for interactive AP links.

Implements wire-compatible handling for:
- DamageLink (Archipelago ``SharedDamage`` bounce protocol, Issue #1189)
- EnergyLink (``EnergyLink{team}`` shared storage pool for Cell Phone Battery, Issue #1190)
- KnockbackLink (Archipelago ``KnockbackLink`` bounce protocol, Issue #1191)
"""

from __future__ import annotations

import math
import struct
from collections import deque
from dataclasses import dataclass
from typing import Any, TypeGuard

# --------------------------
# Shared native Kirby struct & transport constants
# --------------------------

KIRBY_STRUCT_SNAPSHOT_SIZE = 0x114
KIRBY_FLAGS_OFFSET = 0x08
KIRBY_UNKC_OFFSET = 0x0C
KIRBY_XSPEED_OFFSET = 0x50
KIRBY_YSPEED_OFFSET = 0x52
KIRBY_UNK5C_OFFSET = 0x5C
KIRBY_ROOM_ID_OFFSET = 0x60
KIRBY_UNK62_OFFSET = 0x62
KIRBY_MOVEMENT_OVERRIDE_OFFSET = 0xD0
KIRBY_ANIMATION_INDEX_OFFSET = 0xD4
KIRBY_BATTERY_OFFSET = 0xDC
KIRBY_HP_OFFSET = 0x100
KIRBY_MAX_HP_OFFSET = 0x101
KIRBY_ABILITY_OFFSET = 0x103
KIRBY_UNK110_OFFSET = 0x110

KIRBY_FLAGS_FACING_LEFT = 0x00000001
KIRBY_FLAGS_UNSAFE_MASK = 0x03800B00
KIRBY_UNKC_CANDY_MASK = 0x00000040
KIRBY_UNKC_DYING_MASK = 0x00008000
KIRBY_UNK5C_IFRAME_MASK = 0x00000007
KIRBY_UNK5C_IFRAME_VALUE = 6
KIRBY_UNK62_PENDING_DOORWAY = 0x10
KIRBY_PAUSE_FLAGS_MASK = 0x11
KIRBY_MAIN_FLAGS_MASK = 0x4C00

AP_COPY_CONTEXT_COOKIE = 0x43504332  # "CPC2"
AP_PHONE_CONTEXT_COOKIE = 0x50484E31  # "PHN1"
AP_BATTERY_CONTEXT_COOKIE = 0x42415431  # "BAT1"
AP_COPY_CONTEXT_SIZE = 36
AP_PHONE_CONTEXT_SIZE = 16
AP_BATTERY_CONTEXT_SIZE = 20

# --------------------------
# DamageLink ("SharedDamage")
# --------------------------

DAMAGE_LINK_TAG = "SharedDamage"
DAMAGE_POINTS_PER_HP = 20
DAMAGE_LINK_MAX_INCOMING_PACKET_POINTS = 60
DAMAGE_LINK_MAX_BUFFERED_POINTS = 120
DAMAGE_LINK_APPLY_COOLDOWN_SECONDS = 1.0

# --------------------------
# EnergyLink ("EnergyLink{team}")
# --------------------------

ENERGY_LINK_TAG = "EnergyLink"
ENERGY_LINK_CHARGE_COST = 500_000_000
ENERGY_LINK_DEPOSIT_VALUE = (ENERGY_LINK_CHARGE_COST * 3) // 4  # 375_000_000 (25% tax)
BATTERY_STANDARD_CAPACITY = 3
BATTERY_MAX_SAFE_COUNT = 255
BATTERY_DRAIN_TRAP_COOLDOWN_SECONDS = 5.0
ENERGY_LINK_AUTO_WITHDRAW_COOLDOWN_SECONDS = 2.0

# --------------------------
# KnockbackLink ("KnockbackLink")
# --------------------------

KNOCKBACK_LINK_TAG = "KnockbackLink"
KNOCKBACK_LINK_SEND_STRENGTH = 40.0
KNOCKBACK_LINK_LIFETIME_SECONDS = 3.0
KNOCKBACK_LINK_RECEIVE_COOLDOWN_SECONDS = 1.5
KNOCKBACK_LINK_SEND_COOLDOWN_SECONDS = 1.5
KNOCKBACK_LINK_DEDUPE_WINDOW_SECONDS = 30.0
KNOCKBACK_LINK_MAX_SEEN = 256
KNOCKBACK_LINK_BASE_VX = 0x280
KNOCKBACK_LINK_BASE_VY = 0x1E0
KNOCKBACK_LINK_MAX_VX = 0x300
KNOCKBACK_LINK_MIN_VY = -0x180
KNOCKBACK_LINK_MAX_VY = 0x240
KIRBY_HURT_ANIMATION_INDICES: frozenset[int] = frozenset({39, 123, 124, 125})


def _is_finite_number(value: object) -> TypeGuard[int | float]:
    """Return True if *value* is a finite non-boolean int or float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _parse_event_time(value: object, *, default: float | None = None) -> float | None:
    """Parse an Archipelago bounce event timestamp into a finite float or *default*."""
    if _is_finite_number(value):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return default
        return parsed if math.isfinite(parsed) else default
    return default


def _parse_uuid(value: object) -> str:
    """Normalize an optional bounce sender UUID into a bounded string identifier."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value[:256]
    if type(value) is int:
        return str(value)
    return ""


@dataclass(frozen=True)
class KirbyPhysicsSnapshot:
    """Decoded WRAM snapshot of Player 1 Kirby and gameplay state guards."""

    flags: int
    unk_c: int
    xspeed: int
    yspeed: int
    unk_5c: int
    room_id: int
    unk_62: int
    movement_override_x: int
    movement_override_y: int
    animation_index: int
    battery_proxy: int
    hp: int
    max_hp: int
    ability: int
    unk_110: int
    current_room: int
    interlude_task: int
    pause_flags: int
    main_flags: int

    @property
    def facing_left(self) -> bool:
        """Return whether Kirby is currently facing left."""
        return bool(self.flags & KIRBY_FLAGS_FACING_LEFT)

    @property
    def invincibility_candy_active(self) -> bool:
        """Return whether Invincibility Candy is currently active on Kirby."""
        return bool(self.unk_c & KIRBY_UNKC_CANDY_MASK)

    @property
    def iframes_active(self) -> bool:
        """Return whether Kirby currently has post-damage invulnerability frames."""
        return (self.unk_5c & KIRBY_UNK5C_IFRAME_MASK) == KIRBY_UNK5C_IFRAME_VALUE


def decode_kirby_physics_snapshot(
    kirby_raw: bytes,
    *,
    current_room_raw: bytes,
    interlude_raw: bytes,
    pause_raw: bytes,
    main_flags_raw: bytes,
) -> KirbyPhysicsSnapshot | None:
    """Decode Player 1 Kirby physics/status fields from raw System Bus reads."""
    if (
        len(kirby_raw) < KIRBY_STRUCT_SNAPSHOT_SIZE
        or len(current_room_raw) < 2
        or len(interlude_raw) < 4
        or len(pause_raw) < 1
        or len(main_flags_raw) < 4
    ):
        return None

    flags = int.from_bytes(kirby_raw[KIRBY_FLAGS_OFFSET:KIRBY_FLAGS_OFFSET + 4], "little")
    unk_c = int.from_bytes(kirby_raw[KIRBY_UNKC_OFFSET:KIRBY_UNKC_OFFSET + 4], "little")
    xspeed = int.from_bytes(kirby_raw[KIRBY_XSPEED_OFFSET:KIRBY_XSPEED_OFFSET + 2], "little", signed=True)
    yspeed = int.from_bytes(kirby_raw[KIRBY_YSPEED_OFFSET:KIRBY_YSPEED_OFFSET + 2], "little", signed=True)
    unk_5c = int.from_bytes(kirby_raw[KIRBY_UNK5C_OFFSET:KIRBY_UNK5C_OFFSET + 4], "little")
    room_id = int.from_bytes(kirby_raw[KIRBY_ROOM_ID_OFFSET:KIRBY_ROOM_ID_OFFSET + 2], "little")
    unk_62 = kirby_raw[KIRBY_UNK62_OFFSET]
    movement_override_x, movement_override_y = struct.unpack_from(
        "<hh", kirby_raw, KIRBY_MOVEMENT_OVERRIDE_OFFSET
    )
    animation_index = int.from_bytes(
        kirby_raw[KIRBY_ANIMATION_INDEX_OFFSET:KIRBY_ANIMATION_INDEX_OFFSET + 2], "little"
    )
    battery_proxy = kirby_raw[KIRBY_BATTERY_OFFSET]
    hp = int.from_bytes(kirby_raw[KIRBY_HP_OFFSET:KIRBY_HP_OFFSET + 1], "little", signed=True)
    max_hp = int.from_bytes(kirby_raw[KIRBY_MAX_HP_OFFSET:KIRBY_MAX_HP_OFFSET + 1], "little", signed=True)
    ability = kirby_raw[KIRBY_ABILITY_OFFSET]
    unk_110 = int.from_bytes(kirby_raw[KIRBY_UNK110_OFFSET:KIRBY_UNK110_OFFSET + 4], "little")

    current_room = int.from_bytes(current_room_raw[:2], "little")
    interlude_task = int.from_bytes(interlude_raw[:4], "little")
    pause_flags = pause_raw[0]
    main_flags = int.from_bytes(main_flags_raw[:4], "little")

    return KirbyPhysicsSnapshot(
        flags=flags,
        unk_c=unk_c,
        xspeed=xspeed,
        yspeed=yspeed,
        unk_5c=unk_5c,
        room_id=room_id,
        unk_62=unk_62,
        movement_override_x=movement_override_x,
        movement_override_y=movement_override_y,
        animation_index=animation_index,
        battery_proxy=battery_proxy,
        hp=hp,
        max_hp=max_hp,
        ability=ability,
        unk_110=unk_110,
        current_room=current_room,
        interlude_task=interlude_task,
        pause_flags=pause_flags,
        main_flags=main_flags,
    )


@dataclass(frozen=True)
class BatteryContextSnapshot:
    """Validated AP Copy/Phone/Battery context snapshot from WRAM."""

    epoch: int
    task: int
    phone_owned: bool
    battery_capacity: int
    count: int
    battery_proxy: int


def decode_battery_context_snapshot(
    copy_raw: bytes,
    phone_raw: bytes,
    battery_raw: bytes,
    battery_proxy_raw: bytes,
) -> BatteryContextSnapshot | None:
    """Validate and decode ``ApCopyContext``, ``ApPhoneContext``, and ``ApBatteryContext``."""
    if (
        len(copy_raw) != AP_COPY_CONTEXT_SIZE
        or len(phone_raw) != AP_PHONE_CONTEXT_SIZE
        or len(battery_raw) != AP_BATTERY_CONTEXT_SIZE
        or len(battery_proxy_raw) < 1
    ):
        return None

    copy_epoch, copy_serial, copy_slot, copy_dirty, copy_loaded_slot, copy_task, _copy_owned, copy_cookie, _ = (
        int.from_bytes(copy_raw[i:i + 4], "little") for i in range(0, 36, 4)
    )
    if (
        not copy_epoch
        or copy_epoch != copy_serial
        or copy_slot > 2
        or copy_loaded_slot != copy_slot
        or copy_dirty not in (0, 1)
        or copy_cookie != AP_COPY_CONTEXT_COOKIE
        or not 0x03000000 <= copy_task <= 0x03007FEC
        or copy_task & 3
    ):
        return None

    phone_epoch, phone_slot, phone_owned, phone_cookie = (
        int.from_bytes(phone_raw[i:i + 4], "little") for i in range(0, 16, 4)
    )
    if (
        phone_cookie != AP_PHONE_CONTEXT_COOKIE
        or phone_epoch != copy_epoch
        or phone_slot != copy_slot
        or phone_owned not in (0, 1, 2, 3)
    ):
        return None

    bat_cookie, bat_task, bat_epoch, bat_count, bat_active = (
        int.from_bytes(battery_raw[i:i + 4], "little") for i in range(0, 20, 4)
    )
    if (
        bat_cookie != AP_BATTERY_CONTEXT_COOKIE
        or bat_active != 1
        or bat_epoch != copy_epoch
        or bat_task != copy_task
    ):
        return None

    return BatteryContextSnapshot(
        epoch=copy_epoch,
        task=copy_task,
        phone_owned=phone_owned >= 1,
        battery_capacity=phone_owned,
        count=bat_count,
        battery_proxy=battery_proxy_raw[0],
    )


# --------------------------
# DamageLink helpers
# --------------------------


def parse_incoming_damage_link_packet(
    args: dict[str, Any],
    *,
    local_uuid: str,
    local_player_name: str,
    seen_identities: deque[tuple[str, str, float]],
) -> tuple[int, str, str | None] | None:
    """Validate and deduplicate an inbound ``SharedDamage`` Bounce packet."""
    tags = args.get("tags")
    if not isinstance(tags, (list, tuple, set)) or DAMAGE_LINK_TAG not in tags:
        return None

    payload = args.get("data")
    if not isinstance(payload, dict):
        return None

    points_raw = payload.get("damage_points")
    if not _is_finite_number(points_raw):
        return None
    raw_points = int(math.floor(float(points_raw)))
    if raw_points <= 0:
        return None

    source = payload.get("source")
    if not isinstance(source, str) or not source.strip() or len(source) > 256:
        return None

    sender_uuid = _parse_uuid(payload.get("uuid"))
    if sender_uuid:
        if sender_uuid == local_uuid:
            return None
    elif source == local_player_name:
        return None

    event_time = _parse_event_time(payload.get("time"), default=0.0)
    if event_time is None:
        return None

    identity = (source, sender_uuid, event_time)
    if identity in seen_identities:
        return None
    seen_identities.append(identity)

    cause_raw = payload.get("cause")
    cause = cause_raw if isinstance(cause_raw, str) and cause_raw.strip() else None
    capped_points = min(raw_points, DAMAGE_LINK_MAX_INCOMING_PACKET_POINTS)
    return capped_points, source, cause


def build_outgoing_damage_link_packet(
    *,
    damage_hp: int,
    source: str,
    local_uuid: str,
    event_time: float,
) -> dict[str, Any]:
    """Construct an outbound ``SharedDamage`` Bounce packet."""
    points = max(1, int(damage_hp)) * DAMAGE_POINTS_PER_HP
    return {
        "cmd": "Bounce",
        "tags": [DAMAGE_LINK_TAG],
        "data": {
            "time": event_time,
            "uuid": local_uuid,
            "source": source,
            "damage_points": points,
            "cause": f"{source} took {int(damage_hp)} HP of damage",
        },
    }


def can_apply_damage_link(snapshot: KirbyPhysicsSnapshot) -> tuple[bool, str]:
    """Return whether incoming DamageLink damage can safely apply right now."""
    if snapshot.hp <= 0:
        return False, "dead"
    if snapshot.hp <= 1:
        return False, "at_minimum_hp"
    if snapshot.invincibility_candy_active:
        return False, "invincibility_candy"
    if snapshot.iframes_active:
        return False, "iframes"
    if (
        snapshot.pause_flags & KIRBY_PAUSE_FLAGS_MASK
        or snapshot.main_flags & KIRBY_MAIN_FLAGS_MASK
        or snapshot.interlude_task != 0
        or snapshot.current_room == 0
        or snapshot.room_id != snapshot.current_room
        or snapshot.flags & KIRBY_FLAGS_UNSAFE_MASK
        or snapshot.unk_c & KIRBY_UNKC_DYING_MASK
        or snapshot.unk_62 & KIRBY_UNK62_PENDING_DOORWAY
        or snapshot.unk_110 != 0
        or snapshot.animation_index == 39
        or snapshot.animation_index > 122
    ):
        return False, "unsafe_state"
    return True, "ok"


# --------------------------
# EnergyLink helpers
# --------------------------


def energy_link_storage_key(team: int) -> str:
    """Return the shared Archipelago DataStorage key for EnergyLink on *team*."""
    return f"EnergyLink{team}"


def format_energy_joules(joules: int) -> str:
    """Format an integer EnergyLink pool value in human-readable SI units."""
    value = max(0, int(joules))
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f} GJ"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f} MJ"
    if value >= 1_000:
        return f"{value / 1_000:.1f} kJ"
    return f"{value} J"


def build_energy_deposit_packet(team: int, charges: int, *, request_id: str) -> dict[str, Any]:
    """Build an atomic ``Set`` packet depositing *charges* (with 25% transfer tax)."""
    deposit_amount = max(1, int(charges)) * ENERGY_LINK_DEPOSIT_VALUE
    return {
        "cmd": "Set",
        "key": energy_link_storage_key(team),
        "default": 0,
        "want_reply": True,
        "operations": [
            {"operation": "add", "value": deposit_amount},
            {"operation": "max", "value": 0},
        ],
        "kirbyam_energy_req": request_id,
    }


def build_energy_withdraw_packet(team: int, charges: int, *, request_id: str) -> dict[str, Any]:
    """Build an atomic ``Set`` packet requesting *charges* from ``EnergyLink{team}``."""
    cost = max(1, int(charges)) * ENERGY_LINK_CHARGE_COST
    return {
        "cmd": "Set",
        "key": energy_link_storage_key(team),
        "default": 0,
        "want_reply": True,
        "operations": [
            {"operation": "add", "value": -cost},
            {"operation": "max", "value": 0},
        ],
        "kirbyam_energy_req": request_id,
    }


def build_energy_refund_packet(team: int, amount: int) -> dict[str, Any]:
    """Build a ``Set`` packet returning partial energy after a concurrent withdrawal race."""
    return {
        "cmd": "Set",
        "key": energy_link_storage_key(team),
        "default": 0,
        "want_reply": False,
        "operations": [
            {"operation": "add", "value": max(0, int(amount))},
            {"operation": "max", "value": 0},
        ],
    }


def resolve_withdraw_reply(
    requested_charges: int,
    original_value: int,
    new_value: int,
) -> tuple[int, int]:
    """Compute confirmed battery charges granted and any unspent partial remainder to refund."""
    spent = max(0, int(original_value) - int(new_value))
    granted_charges = min(max(0, int(requested_charges)), spent // ENERGY_LINK_CHARGE_COST)
    refund_energy = spent - (granted_charges * ENERGY_LINK_CHARGE_COST)
    return granted_charges, refund_energy


# --------------------------
# KnockbackLink helpers
# --------------------------


def parse_incoming_knockback_link_packet(
    args: dict[str, Any],
    *,
    local_uuid: str,
    local_player_name: str,
    seen_identities: dict[tuple[str, str, float], float],
    now: float,
) -> tuple[float, float, str, str | None] | None:
    """Validate and deduplicate an inbound ``KnockbackLink`` Bounce packet."""
    tags = args.get("tags")
    if not isinstance(tags, (list, tuple, set)) or KNOCKBACK_LINK_TAG not in tags:
        return None

    payload = args.get("data")
    if not isinstance(payload, dict):
        return None

    source = payload.get("source")
    if not isinstance(source, str) or not source.strip() or len(source) > 256:
        return None

    sender_uuid = _parse_uuid(payload.get("uuid"))
    if sender_uuid:
        if sender_uuid == local_uuid:
            return None
    elif source == local_player_name:
        return None

    event_time = _parse_event_time(payload.get("time"), default=None)
    if event_time is None:
        return None

    value = payload.get("value")
    if not isinstance(value, dict):
        return None
    raw_x = value.get("x")
    raw_y = value.get("y")
    raw_z = value.get("z", 0.0)
    if not (_is_finite_number(raw_x) and _is_finite_number(raw_y) and _is_finite_number(raw_z)):
        return None

    vx = float(raw_x)
    vy = float(raw_y)
    vz = float(raw_z)
    if vx == 0.0 and vy == 0.0 and vz != 0.0:
        vx = vz

    stale_keys = [
        key for key, seen_at in seen_identities.items()
        if now - seen_at > KNOCKBACK_LINK_DEDUPE_WINDOW_SECONDS
    ]
    for key in stale_keys:
        del seen_identities[key]

    identity = (source, sender_uuid, event_time)
    if identity in seen_identities or len(seen_identities) >= KNOCKBACK_LINK_MAX_SEEN:
        return None
    seen_identities[identity] = now

    cause_raw = payload.get("cause")
    cause = cause_raw if isinstance(cause_raw, str) and cause_raw.strip() else None
    return vx, vy, source, cause


def map_knockback_to_kirby_override(
    vx_in: float,
    vy_in: float,
    *,
    facing_left: bool,
) -> tuple[int, int]:
    """Map an inbound KnockbackLink vector onto safe KatAM ``movementOverride`` (s16, s16)."""
    mag = math.hypot(vx_in, vy_in)
    if mag <= 1e-6:
        nx = 1.0 if facing_left else -1.0
        ny = 0.5
        fallback_len = math.hypot(nx, ny)
        nx /= fallback_len
        ny /= fallback_len
        scale = 1.0
    else:
        nx = vx_in / mag
        ny = vy_in / mag
        if mag <= 2.0:
            scale = 1.0
        else:
            scale = max(0.6, min(1.25, mag / KNOCKBACK_LINK_SEND_STRENGTH))

    override_x = int(round(nx * KNOCKBACK_LINK_BASE_VX * scale))
    override_y = int(round(ny * KNOCKBACK_LINK_BASE_VY * scale))

    override_x = max(-KNOCKBACK_LINK_MAX_VX, min(KNOCKBACK_LINK_MAX_VX, override_x))
    override_y = max(KNOCKBACK_LINK_MIN_VY, min(KNOCKBACK_LINK_MAX_VY, override_y))
    if override_x == 0 and override_y == 0:
        override_x = KNOCKBACK_LINK_BASE_VX if facing_left else -KNOCKBACK_LINK_BASE_VX
    return override_x, override_y


def build_outgoing_knockback_link_packet(
    *,
    xspeed: int,
    yspeed: int,
    facing_left: bool,
    source: str,
    local_uuid: str,
    event_time: float,
) -> dict[str, Any]:
    """Construct an outbound ``KnockbackLink`` Bounce packet scaled to standard strength."""
    vx = float(xspeed)
    vy = float(yspeed)
    mag = math.hypot(vx, vy)
    if mag <= 1e-6:
        vx = 1.0 if facing_left else -1.0
        vy = 0.5
        mag = math.hypot(vx, vy)
    out_x = round((vx / mag) * KNOCKBACK_LINK_SEND_STRENGTH, 2)
    out_y = round((vy / mag) * KNOCKBACK_LINK_SEND_STRENGTH, 2)
    return {
        "cmd": "Bounce",
        "tags": [KNOCKBACK_LINK_TAG],
        "data": {
            "time": event_time,
            "uuid": local_uuid,
            "source": source,
            "cause": f"{source} was knocked back",
            "value": {
                "x": out_x,
                "y": out_y,
                "z": 0.0,
            },
        },
    }


def can_apply_knockback_link(snapshot: KirbyPhysicsSnapshot) -> bool:
    """Return whether incoming KnockbackLink ``movementOverride`` can safely apply."""
    if snapshot.hp <= 0:
        return False
    if snapshot.movement_override_x != 0 or snapshot.movement_override_y != 0:
        return False
    if (
        snapshot.pause_flags & KIRBY_PAUSE_FLAGS_MASK
        or snapshot.main_flags & KIRBY_MAIN_FLAGS_MASK
        or snapshot.interlude_task != 0
        or snapshot.current_room == 0
        or snapshot.room_id != snapshot.current_room
        or snapshot.flags & KIRBY_FLAGS_UNSAFE_MASK
        or snapshot.unk_c & (KIRBY_UNKC_DYING_MASK | KIRBY_UNKC_CANDY_MASK)
        or snapshot.unk_62 & KIRBY_UNK62_PENDING_DOORWAY
        or snapshot.unk_110 != 0
        or snapshot.animation_index == 39
        or snapshot.animation_index > 122
    ):
        return False
    return True
