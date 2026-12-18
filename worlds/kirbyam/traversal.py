"""Source-backed, directional traversal planning.

Inventory grants permission to acquire an ability, not equipment. This planner
keeps one equipped ability and room-instance switches on each search state.
It deliberately does not infer sources from a global enemy-type assignment.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from .data import counts_as_carry_transition, load_carry_exempt_hub_rooms, load_json_data
from .master_source import (
    CENTRAL_MASTER_CAPABILITIES, CENTRAL_MASTER_IDENTITY, CENTRAL_MASTER_PROFILES,
    CENTRAL_MASTER_SOURCE, CENTRAL_REGION, CENTRAL_RETURN_EVENT, CentralMasterProfile,
    central_master_profile_for_nodes,
)
from .enemy_ability_data import (
    ABILITY_NAME_TO_ID,
    ABILITY_SOURCES,
    ENEMY_ABILITY_TABLE_BASE_OFFSET,
    GATEABLE_ENEMY_COPY_ABILITIES,
)
from .enemy_ability_runtime_patch import (
    COPY_ABILITY_ROOM,
    _STATUE_TABLES,
    SHUFFLE_POOL_EXCHANGE, build_enemy_copy_runtime_patch_writes,
    build_enemy_source_runtime_config,
    build_statue_runtime_allowed_mask,
)
from .items import ABILITY_UNLOCK_ITEM_LABEL_BY_NAME


def load_capability_catalog(payload: Any) -> tuple[
    dict[str, frozenset[str]], dict[str, int], dict[str, str],
    dict[str, frozenset[str]], frozenset[str],
]:
    """Validate authored capability facts without inferring unstated equipment."""
    if (not isinstance(payload, dict)
            or set(payload) - {
                "schema", "underwater_attack_abilities", "capabilities", "logic_tiers", "movement_restrictions",
            }
            or not {"schema", "underwater_attack_abilities", "capabilities"} <= payload.keys()
            or type(payload["schema"]) is not int or payload["schema"] != 1):
        raise ValueError("Unsupported traversal capability catalog")
    equipment = {name for name, value in ABILITY_NAME_TO_ID.items()
                 if 0 <= value <= ABILITY_NAME_TO_ID["Master"]}

    def abilities(raw: Any, where: str) -> frozenset[str]:
        if (not isinstance(raw, list) or not raw
                or any(not isinstance(name, str) or name not in equipment for name in raw)
                or len(set(raw)) != len(raw)):
            raise ValueError(f"{where} must name unique native equipment")
        return frozenset(raw)

    rows = payload["capabilities"]
    if not isinstance(rows, dict) or not {"metal", "metal_throw"} <= rows.keys():
        raise ValueError("Missing core traversal capability definitions")
    providers: dict[str, frozenset[str]] = {}
    rooms: dict[str, int] = {}
    water: dict[str, str] = {}
    consumed: dict[str, frozenset[str]] = {}
    for name, raw in rows.items():
        if (not isinstance(name, str) or not name or not isinstance(raw, dict)
                or "allowed_abilities" not in raw
                or raw.keys() - {"allowed_abilities", "consumed_abilities", "native_room", "attack_medium", "note"}):
            raise ValueError(f"Invalid traversal capability: {name!r}")
        if "note" in raw and (not isinstance(raw["note"], str) or not raw["note"].strip()):
            raise ValueError(f"{name} has an invalid capability note")
        providers[name] = abilities(raw["allowed_abilities"], name)
        if "native_room" in raw or "attack_medium" in raw:
            room, medium = raw.get("native_room"), raw.get("attack_medium")
            if type(room) is not int or room < 0 or medium not in ("dry", "swimming"):
                raise ValueError(f"{name} requires both a native room and attack medium")
            rooms[name], water[name] = room, medium
        if "consumed_abilities" in raw:
            spent = abilities(raw["consumed_abilities"], name)
            if not spent <= providers[name]:
                raise ValueError(f"{name} cannot consume equipment it does not accept")
            consumed[name] = spent

    underwater = abilities(payload["underwater_attack_abilities"], "Underwater attacks")
    return providers, rooms, water, consumed, underwater


_CAPABILITY_CATALOG = load_json_data("traversal_capabilities.json")
if not isinstance(_CAPABILITY_CATALOG, dict):
    raise ValueError("Unsupported traversal capability catalog")
(CAPABILITY_ABILITIES, ROOM_SCOPED_CAPABILITIES, ROOM_SCOPED_ATTACK_WATER_STATES,
 CAPABILITY_CONSUMED_ABILITIES, UNDERWATER_ATTACK_ABILITIES) = load_capability_catalog(_CAPABILITY_CATALOG)


def _load_logic_tiers(raw: Any) -> tuple[int, frozenset[str], frozenset[int]]:
    if (not isinstance(raw, dict)
            or set(raw) != {"standard_max_carried_room_transitions", "advanced_only_abilities", "hub_rooms"}):
        raise ValueError("Invalid traversal logic tiers")
    limit, abilities = raw["standard_max_carried_room_transitions"], raw["advanced_only_abilities"]
    if (type(limit) is not int or limit < 0 or not isinstance(abilities, list) or not abilities
            or any(not isinstance(name, str) or name not in ABILITY_NAME_TO_ID
                   or name in {"Normal", "Wait"} for name in abilities)
            or len(set(abilities)) != len(abilities)):
        raise ValueError("Invalid Standard carry limit or Advanced-only abilities")
    hub_rooms = load_carry_exempt_hub_rooms(raw["hub_rooms"])
    return limit, frozenset(abilities), hub_rooms


STANDARD_CARRY_LIMIT, ADVANCED_ONLY_ABILITIES, HUB_CARRY_ROOMS = _load_logic_tiers(
    _CAPABILITY_CATALOG["logic_tiers"]
)
METAL_BREAKING_ABILITIES = CAPABILITY_ABILITIES["metal"] | CAPABILITY_ABILITIES["metal_throw"]


def attack_provider(ability: str, water_state: str) -> str | None:
    """Map carried *ability* and *water_state* (``dry``/``swimming``) to the effective attack provider."""
    if water_state not in {"dry", "swimming"}:
        raise ValueError(f"Unknown traversal water state: {water_state}")
    if water_state == "swimming" and ability == "Mini":
        return None  # Native swimming input excludes Mini; dropping is separate.
    if water_state == "swimming" and ability not in UNDERWATER_ATTACK_ABILITIES:
        return "Normal"
    return ability


_ID_TO_NAME = {value: key for key, value in ABILITY_NAME_TO_ID.items()}
# Wait (27) is AP metadata, never actual native carried equipment.
_NATIVE_EQUIPMENT = frozenset(name for name, value in ABILITY_NAME_TO_ID.items()
                              if 0 <= value <= ABILITY_NAME_TO_ID["Master"])


def _load_movement_restrictions(raw: Any) -> dict[str, frozenset[str]]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError("Missing traversal movement restrictions")
    result: dict[str, frozenset[str]] = {}
    for movement, blocked in raw.items():
        if (not isinstance(movement, str) or not movement.strip()
                or not isinstance(blocked, list) or not blocked
                or any(not isinstance(name, str) or name not in _NATIVE_EQUIPMENT - {"Normal"} for name in blocked)
                or len(set(blocked)) != len(blocked)):
            raise ValueError("Invalid traversal movement restriction")
        result[movement] = frozenset(blocked)
    return result


MOVEMENT_RESTRICTIONS = _load_movement_restrictions(_CAPABILITY_CATALOG["movement_restrictions"])

_SOURCE_BY_KEY = {source.key: source for source in ABILITY_SOURCES}
_STATUE_DEFAULTS = {
    f"STATUE:{base + index:06X}": (base + index, name)
    for base, names in _STATUE_TABLES for index, name in enumerate(names)
}


@dataclass(frozen=True)
class Grant:
    """A set of possible outputs, explicitly distinguished from certainty."""

    abilities: frozenset[str]
    randomized: bool = False
    can_fail: bool = False

    @property
    def guaranteed(self) -> frozenset[str]:
        """Return *abilities* iff deterministic singleton (``not can_fail`` and size 1)."""
        if self.can_fail or len(self.abilities) != 1:
            return frozenset()
        return self.abilities


class SourcePolicy:
    """Use exactly the assignments and eligibility bitmap sent to the ROM.

    Live random grants are not predicted by the static fallback hash. They
    expose possible outputs separately; callers must not silently equate those
    with a finite guarantee. Excluded categories retain their native grant.
    """

    def __init__(self, policy: dict[str, Any], include_statues: bool | None = None, *,
                 gateable_abilities: tuple[str, ...] = GATEABLE_ENEMY_COPY_ABILITIES) -> None:
        # Enemy-only contract checks may not have the world options. An
        # exchange already certifies that world statues participated in Shuffle.
        if include_statues is None:
            include_statues = SHUFFLE_POOL_EXCHANGE in policy
        self.policy = dict(policy)
        self.gateable_abilities = gateable_abilities
        self.mode = int(policy.get("mode", 0))
        self.writes = build_enemy_copy_runtime_patch_writes(policy, include_statues)
        self.source_config = build_enemy_source_runtime_config(policy)
        self.statue_mask = build_statue_runtime_allowed_mask(policy, include_statues)

    @classmethod
    def for_world(cls, world: Any, policy: dict[str, Any]) -> SourcePolicy:
        """Construct a ``SourcePolicy`` bound to *world*'s statue toggle and gateable abilities."""
        if hasattr(world, "_active_gateable_abilities"):
            gateable = world._active_gateable_abilities()
        else:
            gateable = getattr(world, "_seed_gateable_abilities", GATEABLE_ENEMY_COPY_ABILITIES)
        return cls(policy, bool(world.options.ability_randomization_statues.value),
                   gateable_abilities=gateable)

    def grant(self, key: str, permitted: Callable[[str], bool],
              native_grants: tuple[str, ...] = (), *, native_room: int | None = None) -> Grant:
        """Resolve possible/guaranteed ``Grant`` outcomes for source *key* matching ROM behavior."""
        if key == CENTRAL_MASTER_SOURCE:
            # Conditional output only. Physical Normal contact and availability
            # are enforced by the bounded witness, not ordinary permission RNG.
            if "Master" in self.gateable_abilities and not permitted("Master"):
                return Grant(frozenset())
            return Grant(frozenset({"Master"}))
        if key in _STATUE_DEFAULTS:
            address, native_name = _STATUE_DEFAULTS[key]
            if native_room == COPY_ABILITY_ROOM:
                # Exact fixed statue, not the same subtype's global world assignment.
                return Grant(frozenset({native_name}) if permitted(native_name) else frozenset())
            randomized = self.mode == 2 and bool(self.statue_mask)
            pool = frozenset(
                name for ability_id, name in _ID_TO_NAME.items()
                if self.statue_mask & (1 << ability_id) and permitted(name)
            )
            can_fail = not pool
        else:
            source = _SOURCE_BY_KEY[key]
            if not source.can_be_swallowed:
                return Grant(frozenset())
            address, native_name = source.addresses[0], source.default_ability_name
            native_type = (address - ENEMY_ABILITY_TABLE_BASE_OFFSET) // 24
            config_word = int.from_bytes(
                self.source_config[4 + 4 * (native_type // 32):8 + 4 * (native_type // 32)], "little"
            )
            randomized = self.mode == 2 and bool(config_word & (1 << (native_type % 32)))
            pool = frozenset(
                name for name in self.policy.get("allowed_abilities", ()) if permitted(name)
            )
            weight = int(self.policy.get("ability_randomization_no_ability_weight", 0))
            can_fail = weight > 0 or not pool
            if weight >= 100:
                pool = frozenset()
        if randomized:
            return Grant(pool, randomized=True, can_fail=can_fail)
        if native_grants and address not in self.writes:
            # Filtering permission cannot turn an unknown native phase into a
            # convenient singleton. Fixed phase choices are not live RNG retries.
            return Grant(frozenset(name for name in native_grants if name != "Normal" and permitted(name)),
                         can_fail=any(name == "Normal" or not permitted(name) for name in native_grants))
        ability = _ID_TO_NAME[self.writes.get(address, ABILITY_NAME_TO_ID[native_name])]
        return Grant(frozenset({ability}) if ability != "Normal" and permitted(ability) else frozenset())

    def grant_choice(self, keys: tuple[str, ...], permitted: Callable[[str], bool]) -> Grant:
        """A fixed native branch must work for every possible selected source.

        Retouch cannot select a more convenient native branch. It can repeat
        a live runtime draw when every fixed branch has the identical runtime
        outcome contract; that does not reroll the native selection itself.
        """
        if not keys:
            return Grant(frozenset(), can_fail=True)
        grants = tuple(self.grant(key, permitted) for key in keys)
        if grants[0].randomized and all(grant == grants[0] for grant in grants):
            return grants[0]
        return Grant(frozenset().union(*(grant.abilities for grant in grants)),
                     can_fail=any(grant.can_fail or not grant.abilities for grant in grants))

    def dropped_star_grant(self, previous_ability: str, permitted: Callable[[str], bool]) -> Grant:
        """Recovery is conditional on a previously acquired ability.

        Raw Mini stars use the narrow gated recovery exception. Other stars
        retain the existing live-random behavior, including the native 0x80 vs
        legacy detector 0x20 flag mismatch: do not assume weight suppression.
        A star is never an independent initial source.
        """
        if previous_ability == "Normal":
            return Grant(frozenset())
        if previous_ability == "Mini":
            return Grant(frozenset({"Mini"}) if permitted("Mini") else frozenset())
        if self.mode == 2:
            pool = frozenset(name for name in self.policy.get("allowed_abilities", ()) if permitted(name))
            weight = int(self.policy.get("ability_randomization_no_ability_weight", 0))
            if weight >= 100:
                pool = frozenset()
            return Grant(pool, randomized=True, can_fail=weight > 0 or not pool)
        return Grant(frozenset({previous_ability}) if permitted(previous_ability) else frozenset())


def ability_permission(ability: str, owned: frozenset[str], gating: bool,
                       gateable_abilities: tuple[str, ...] = GATEABLE_ENEMY_COPY_ABILITIES) -> bool:
    """Match current runtime gateability without altering starting abilities."""
    return not gating or ability not in gateable_abilities or ABILITY_UNLOCK_ITEM_LABEL_BY_NAME[ability] in owned


@dataclass(frozen=True)
class Node:
    """Physical compartment node inside a native room."""

    key: str
    room: int


@dataclass(frozen=True)
class Route:
    """One directed compartment/entrance to target edge, never a room-wide gate.

    ``opens`` is a room-local peg identity. Once opened, that edge can be used
    without the ability until the search leaves the native room. A reverse edge
    must be supplied independently, including any verified bypass.

    ``required_equipment`` optionally narrows actual carried equipment on a
    reviewed movement edge. Every possible outcome must qualify. It grants no
    attack, does not use swimming attack substitution and defaults to no guard.
    """

    source: str
    target: str
    capability: str | None = None
    opens: str | None = None
    items: frozenset[str] = frozenset()
    allowed_abilities: frozenset[str] | None = None
    recover_dropped_ability: bool = False
    room_transition: bool = False
    resets_room_instance: bool = False
    preserves_room_instance: bool = False
    water_state: str = "dry"
    uses_object: str | None = None
    # Physical carry/ladder state, independent of attack-provider substitution.
    required_equipment: frozenset[str] | None = None
    loses_equipment: bool = False
    ends_lifetimes: frozenset[str] = frozenset()
    revives_lifetimes: frozenset[str] = frozenset()
    activates_lifetimes: frozenset[str] = frozenset()
    movement: str | None = None


@dataclass(frozen=True)
class Placement:
    """A physically reachable source with an audited acquisition predicate.

    ``requirements`` are AP items needed for acquisition (for example a boss
    clear). Geometry belongs in the compartment graph, not this item predicate.
    An object located behind a peg must be assigned to its post-peg node.
    """

    node: str
    source_key: str
    requirements: frozenset[str] = frozenset()
    retry_evidence: str | None = None
    identity: str | None = None
    renewable: bool = False
    lifetime: str | None = None
    source_choices: tuple[str, ...] = ()
    room_reset_respawns: bool = True
    # Witnessed alternatives of native state writes; runtime assignments take precedence.
    native_grants: tuple[str, ...] = ()


@dataclass(frozen=True)
class Position:
    """Immutable BFS search state tracking node, equipment, object lifetimes, and carry count."""

    node: str
    # A frozenset represents unknown-at-runtime native outcomes (e.g. phase grants);
    # transitions must satisfy all outcomes simultaneously.
    equipped: str | frozenset[str] = "Normal"
    opened: frozenset[str] = frozenset()
    consumed: frozenset[str] = frozenset()
    expired: frozenset[str] = frozenset()
    active: frozenset[str] = frozenset()
    carried_room_transitions: int = 0

    @property
    def equipment_outcomes(self) -> frozenset[str]:
        """Normalize *equipped* (single ability or set of outcomes) into a ``frozenset``."""
        return frozenset({self.equipped}) if isinstance(self.equipped, str) else self.equipped


@dataclass(frozen=True)
class TraversalResult:
    """Fixed-point result of ``reachable_positions``, including any retry assumptions used."""

    positions: frozenset[Position]
    retry_assumptions: frozenset[str]

    def reaches(self, node: str) -> bool:
        """Return True iff *node* appears in any reached ``Position``."""
        return any(position.node == node for position in self.positions)


def _has_central_master(placements: Iterable[Placement], routes: Iterable[Route]) -> bool:
    return (any(source.source_key == CENTRAL_MASTER_SOURCE for source in placements)
            or any(route.capability in CENTRAL_MASTER_CAPABILITIES for route in routes))


def _resolve_central_master_profile(nodes: Iterable[Node]) -> CentralMasterProfile:
    return central_master_profile_for_nodes(nodes) or CENTRAL_MASTER_PROFILES["bomb_719_room13"]


def _validate_central_master_witness(nodes: list[Node], routes: list[Route],
                                     placements: list[Placement], starts: list[Position]) -> None:
    """Allow only finite, single-acquisition Central Master witnesses.

    Exact forward topology prevents return/retouch and equipment-cache aliasing.
    This is a restriction on admitted evidence, not a native impossibility claim.
    Ordinary sources, reset bookkeeping and equipment expansion stay unchanged.
    """
    if not _has_central_master(placements, routes):
        return
    profile = _resolve_central_master_profile(nodes)
    expected_nodes = profile.expected_nodes()
    keys = tuple(expected_nodes)
    if len(nodes) != len(keys) or {node.key: node.room for node in nodes} != expected_nodes:
        if profile.target_id == "bomb_719_room13":
            raise ValueError("Central Master witness requires the exact801-to719 compartments")
        raise ValueError(f"Central Master witness requires the exact {profile.target_id} compartments")
    if starts != [Position(keys[0])]:
        raise ValueError("Central Master witness requires one fresh Normal Central entry")
    expected_source = Placement(keys[1], CENTRAL_MASTER_SOURCE,
                                frozenset({CENTRAL_RETURN_EVENT}), identity=CENTRAL_MASTER_IDENTITY)
    if placements != [expected_source]:
        raise ValueError("Central Master requires the sole original nonrenewable stand and return event")
    pairs = tuple(zip(keys, keys[1:]))
    if len(routes) != len(pairs) or {(route.source, route.target) for route in routes} != set(pairs):
        raise ValueError("Central Master witness must be forward-only without loops or reacquisition")
    for route in routes:
        index = pairs.index((route.source, route.target))
        items = set(profile.step_items[index])
        for area_key in profile.step_area_key_items[index]:
            if area_key in route.items:
                items.add(area_key)
        expected = Route(
            route.source, route.target,
            capability=profile.capability if index == profile.capability_step else None,
            items=frozenset(items),
            room_transition=expected_nodes[route.source] != expected_nodes[route.target],
            required_equipment=frozenset({"Normal" if index == 0 else "Master"}),
        )
        if route != expected:
            raise ValueError("Central Master requires exact carrier items, equipment and charged-wave action")


_PROJECTILE_HIT_CAPABILITIES = frozenset({
    "frozen_enemy_hit",
    "metal_throw",
    "bomb_110_upper_normal_spit",
    "mirra_117_upper_payload",
    "mirra_117_lower_payload",
    "normal_534_twister_payload",
    "normal_534_dee_payload",
})
_TIMED_OPEN_CAPABILITIES = frozenset({
    "fuse",
    "switch_533_crash_viewport",
    "switch_310_crash_viewport",
    "switch_825_ufo_top_charge",
    "switch_825_fire_breath",
    "switch_310_cupid_up_left_q0",
    "switch_533_magic_meta_knight",
    "switch_310_cutter_five_roof_returns",
    "switch_310_kibble_cutter_roof_returns",
})
_MIRRA117_ACTIONS = {
    "mirra_117_upper_payload": ("arrival", "ladder", "0x088B9904"),
    "mirra_117_lower_payload": ("ladder", "corridor", "0x088B9874"),
    "mirra_117_normal_clearance": ("corridor", "cleared", None),
}
_NORMAL534_ACTIONS = {
    "normal_534_twister_payload": ("rainbow34", "lower_payload", "0x088B59B4"),
    "normal_534_dee_payload": ("lower_payload", "lower_clear", "0x088B596C"),
}
_EXACT_MIRRA_ROUTES = {
    "mirra_141_top_normal_puff": (
        Route(
            "mirra_141_top_mustard:arrival",
            "mirra_141_top_mustard:cleared",
            capability="mirra_141_top_normal_puff",
            required_equipment=frozenset({"Normal"}),
        ),
        "Mirra141 Normal puff is an exact top-compartment clearance",
    ),
    "mirra_141_east_normal_puff": (
        Route(
            "mirra_141_east_moonlight:arrival",
            "mirra_141_east_moonlight:cleared",
            capability="mirra_141_east_normal_puff",
            required_equipment=frozenset({"Normal"}),
        ),
        "Mirra141 Normal puff is an exact east-compartment clearance",
    ),
    "mirra_811_normal_puff": (
        Route(
            "mirra_811_olive:arrival",
            "mirra_811_olive:cleared",
            capability="mirra_811_normal_puff",
            required_equipment=frozenset({"Normal"}),
        ),
        "Mirra811 requires its exact right-side Normal sequence",
    ),
    "normal_815_vitality_sequence": (
        Route(
            "normal_815_vitality:arrival",
            "normal_815_vitality:chest",
            capability="normal_815_vitality_sequence",
            required_equipment=frozenset({"Normal"}),
        ),
        "Normal815 requires its exact unconsumed-block and timed-puff sequence",
    ),
}


def _validate_route_lifetimes(route_list: list[Route], lifetimes: frozenset[str]) -> None:
    for route in route_list:
        if (
            not isinstance(route.loses_equipment, bool)
            or not isinstance(route.ends_lifetimes, frozenset)
            or not isinstance(route.revives_lifetimes, frozenset)
            or not isinstance(route.activates_lifetimes, frozenset)
            or not (route.ends_lifetimes | route.revives_lifetimes | route.activates_lifetimes) <= lifetimes
            or route.ends_lifetimes & (route.revives_lifetimes | route.activates_lifetimes)
        ):
            raise ValueError("Invalid source lifetime or equipment-loss effect")
        if route.revives_lifetimes and not route.resets_room_instance:
            raise ValueError("Source lifetime revival requires an explicit room-instance reset")


def _group_placement_objects(placement_list: list[Placement]) -> dict[str, list[Placement]]:
    objects: dict[str, list[Placement]] = defaultdict(list)
    for source in placement_list:
        if source.source_choices and (
            not isinstance(source.source_choices, tuple)
            or source.source_key not in source.source_choices
            or len(set(source.source_choices)) != len(source.source_choices)
            or any(key not in _SOURCE_BY_KEY and key not in _STATUE_DEFAULTS for key in source.source_choices)
        ):
            raise ValueError("Fixed native source choices require distinct valid keys")
        identity = source.identity or f"{source.node}:{source.source_key}"
        objects[identity].append(source)
    if any(len({source.lifetime for source in candidates}) > 1 for candidates in objects.values()):
        raise ValueError("One physical source cannot have conflicting output lifetimes")
    return objects


def _collect_traversal_objects(
    node_list: list[Node],
    route_list: list[Route],
    placement_list: list[Placement],
) -> tuple[frozenset[str], dict[str, Node], dict[str, list[Placement]], dict[str, int]]:
    lifetimes = frozenset(source.lifetime for source in placement_list if source.lifetime is not None)
    if any(not isinstance(key, str) or not key.strip() for key in lifetimes):
        raise ValueError("Source lifetime must be a nonempty identity")
    _validate_route_lifetimes(route_list, lifetimes)
    objects = _group_placement_objects(placement_list)
    node_by_key = {node.key: node for node in node_list}
    if len(node_by_key) != len(node_list):
        raise ValueError("Duplicate traversal compartment")

    lifetime_rooms: dict[str, int] = {}
    for source in placement_list:
        if source.node not in node_by_key:
            raise ValueError(f"Unknown source compartment: {source.node}")
        if source.lifetime is not None:
            room = node_by_key[source.node].room
            if source.lifetime in lifetime_rooms and lifetime_rooms[source.lifetime] != room:
                raise ValueError("Generated output lifetime cannot span native rooms")
            lifetime_rooms[source.lifetime] = room
    return lifetimes, node_by_key, objects, lifetime_rooms


def _validate_exact_bomb_route(route: Route) -> None:
    if route.capability == "bomb_138_green_normal_lower_slide" and (
        route.required_equipment != frozenset({"Normal"})
        or route.opens is not None
        or route.room_transition
        or route.items
        or route.recover_dropped_ability
        or route.source != "bomb_138_green:normal_lower_slide"
        or route.target != "bomb_138_green:normal_chest"
    ):
        raise ValueError("Green138 Normal slide is an exact chest-only local action")
    if route.capability == "bomb_617_normal_puff_slide" and (
        route.required_equipment != frozenset({"Normal"})
        or route.opens is not None
        or route.room_transition
        or route.items
        or route.recover_dropped_ability
        or route.source != "bomb_617_radish_map:arrival"
        or route.target != "bomb_617_radish_map:chest"
    ):
        raise ValueError("Radish617 Normal puff/slide is an exact chest-only local action")


def _validate_exact_room_route(route: Route) -> None:
    _validate_exact_bomb_route(route)
    if route.capability in _EXACT_MIRRA_ROUTES:
        expected_route, error_message = _EXACT_MIRRA_ROUTES[route.capability]
        if route != expected_route:
            raise ValueError(error_message)
    if route.capability in _MIRRA117_ACTIONS:
        start, end, payload = _MIRRA117_ACTIONS[route.capability]
        if route != Route(
            "mirra_117_carrot:" + start,
            "mirra_117_carrot:" + end,
            capability=route.capability,
            uses_object=payload,
            required_equipment=frozenset({"Normal"}),
        ):
            raise ValueError("Mirra117 requires its exact finite Normal sequence")
    if route.capability in _NORMAL534_ACTIONS:
        start, end, payload = _NORMAL534_ACTIONS[route.capability]
        if route != Route(
            "normal_534_mustard_entry:" + start,
            "normal_534_mustard_entry:" + end,
            capability=route.capability,
            uses_object=payload,
            required_equipment=frozenset({"Normal"}),
        ):
            raise ValueError("Normal534 requires its exact finite payload sequence")


def _validate_route_object_target(route: Route, objects: dict[str, list[Placement]]) -> None:
    if route.uses_object is None:
        return
    if not isinstance(route.uses_object, str) or not route.uses_object.strip():
        raise ValueError("Route object identity must be a nonempty string")
    candidates = objects.get(route.uses_object, ())
    if len(set(candidates)) > 1:
        raise ValueError("Conflicting physical source identity for projectile target")
    if not candidates or candidates[0].identity is None or candidates[0].node != route.source:
        raise ValueError("Route object must be a physical source in its launch compartment")
    if route.capability == "bomb_110_upper_normal_spit" and (
        candidates[0].source_key != "SWORD_KNIGHT" or candidates[0].identity != "0x088B74CC"
    ):
        raise ValueError("Normal110 spit needs its original finite Sword Knight payload")
    if route.capability == "metal_throw":
        target_source = _SOURCE_BY_KEY.get(candidates[0].source_key)
        if target_source is None or not target_source.can_be_swallowed:
            raise ValueError("Throw target must be a reviewed eligible enemy, not a statue or ineligible source")
    if candidates[0].renewable:
        raise ValueError("Projectile target needs a one-use physical placement")


def _validate_route_mechanic_rules(route: Route, node_by_key: dict[str, Node]) -> None:
    same_room = not route.room_transition and node_by_key[route.source].room == node_by_key[route.target].room
    if route.capability == "heave_ho_pull":
        if route.water_state != "dry":
            raise ValueError("Heave-Ho pulling needs a dry Normal suction approach")
        if route.opens is not None:
            raise ValueError("Heave-Ho pulling does not model a persistent opens event")
        if not same_room:
            raise ValueError("Heave-Ho pulling must be a local mechanism sequence")
    if route.capability in {"metal", "metal_throw"} and not same_room:
        raise ValueError("A metal attack sequence must remain in its native room")
    if route.capability == "ordinary_block_hit":
        if route.opens is not None:
            raise ValueError("Atomic ordinary-block carrier cannot have a persistent opens event")
        if not same_room:
            raise ValueError("An ordinary-block attack sequence must remain in its native room")
    if route.capability == "underwater_block_hit" and route.water_state != "swimming":
        raise ValueError("An underwater block hit needs swimming attack state")


def _validate_route_capability_rules(route: Route, node_by_key: dict[str, Node]) -> None:
    _validate_route_mechanic_rules(route, node_by_key)
    is_projectile = route.capability in _PROJECTILE_HIT_CAPABILITIES
    if is_projectile != (route.uses_object is not None):
        raise ValueError("A projectile hit needs a physical target object and no unrelated capability")
    if is_projectile and route.opens is not None:
        raise ValueError("Projectile hit cannot have a persistent opens event")
    if route.capability in {"bomb_110_upper_normal_spit", "bomb_110_room9_underwater_normal_spray"}:
        if route.required_equipment != frozenset({"Normal"}):
            raise ValueError("Normal110 actions require actual Normal equipment")
        if route.opens is not None or route.room_transition:
            raise ValueError("Normal110 actions are atomic local sequences without persistent opens")
    _validate_exact_room_route(route)
    if route.capability in _TIMED_OPEN_CAPABILITIES and route.opens is not None:
        raise ValueError(
            "Timed fuse ignition cannot have a persistent opens event"
            if route.capability == "fuse"
            else "Timed switch attack cannot have a persistent opens event"
        )
    if route.allowed_abilities is not None and (
        not route.allowed_abilities
        or not route.allowed_abilities <= CAPABILITY_ABILITIES.get(route.capability or "", frozenset())
    ):
        raise ValueError("Allowed abilities must narrow the route capability providers")


def _validate_route_header(
    route: Route,
    node_by_key: dict[str, Node],
    lifetime_rooms: dict[str, int],
) -> None:
    if route.source not in node_by_key or route.target not in node_by_key:
        raise ValueError(f"Unknown traversal endpoint: {route}")
    if any(
        lifetime_rooms[key] != node_by_key[route.target].room
        for key in route.activates_lifetimes | route.revives_lifetimes
    ):
        raise ValueError("Generated activation or revival must enter its native room")
    if route.capability is not None and route.capability not in CAPABILITY_ABILITIES:
        raise ValueError(f"Unknown traversal capability: {route.capability}")
    if route.capability is not None and route.capability in ROOM_SCOPED_CAPABILITIES:
        native_room = ROOM_SCOPED_CAPABILITIES[route.capability]
        medium = ROOM_SCOPED_ATTACK_WATER_STATES[route.capability]
        if (
            node_by_key[route.source].room != native_room
            or node_by_key[route.target].room != native_room
            or route.water_state != medium
        ):
            raise ValueError(f"Room-scoped attack witness requires its native room and {medium} attack pose")
    attack_provider("Normal", route.water_state)
    if route.movement is not None and route.movement not in MOVEMENT_RESTRICTIONS:
        raise ValueError(f"Unknown traversal movement: {route.movement}")
    if (
        route.movement is not None
        and route.required_equipment is not None
        and route.required_equipment & MOVEMENT_RESTRICTIONS[route.movement]
    ):
        raise ValueError("Required equipment conflicts with traversal movement")
    if route.required_equipment is not None and (
        not isinstance(route.required_equipment, frozenset)
        or not route.required_equipment
        or not route.required_equipment <= _NATIVE_EQUIPMENT
    ):
        raise ValueError("Required equipment must be a nonempty set of native ability names")


def _validate_route_contract(
    route: Route,
    node_by_key: dict[str, Node],
    lifetime_rooms: dict[str, int],
    objects: dict[str, list[Placement]],
) -> None:
    _validate_route_header(route, node_by_key, lifetime_rooms)
    _validate_route_capability_rules(route, node_by_key)
    _validate_route_object_target(route, objects)
    transitions = route.room_transition or node_by_key[route.source].room != node_by_key[route.target].room
    if route.revives_lifetimes and not transitions:
        raise ValueError("Source lifetime revival requires an actual room-reset transition")
    if route.resets_room_instance and route.preserves_room_instance:
        raise ValueError("A room instance cannot be both reset and preserved")
    if route.opens and transitions:
        raise ValueError("Open a room-local peg before taking the room transition")
    if route.recover_dropped_ability and transitions:
        raise ValueError("Drop/recovery must be an audited local sequence, not a room transition")


def _validate_traversal_inputs(
    node_list: list[Node],
    route_list: list[Route],
    placement_list: list[Placement],
    start_list: list[Position],
) -> tuple[
    frozenset[str],
    dict[str, Node],
    dict[str, list[Placement]],
    dict[str, list[Route]],
    dict[str, list[Placement]],
]:
    lifetimes, node_by_key, objects, lifetime_rooms = _collect_traversal_objects(
        node_list, route_list, placement_list
    )
    _validate_central_master_witness(node_list, route_list, placement_list, start_list)
    outgoing: dict[str, list[Route]] = defaultdict(list)
    sources: dict[str, list[Placement]] = defaultdict(list)
    for route in route_list:
        _validate_route_contract(route, node_by_key, lifetime_rooms, objects)
        outgoing[route.source].append(route)
    for source in placement_list:
        if source.node not in node_by_key:
            raise ValueError(f"Unknown source compartment: {source.node}")
        sources[source.node].append(source)
    return lifetimes, node_by_key, objects, outgoing, sources


def _grant_at(
    policy: SourcePolicy,
    key: str,
    native_grants: tuple[str, ...],
    room: int | None,
    allow: Callable[[str], bool],
) -> Grant:
    if room == COPY_ABILITY_ROOM:
        return policy.grant(key, allow, native_grants, native_room=room)
    return policy.grant(key, allow, native_grants) if native_grants else policy.grant(key, allow)


def _grants_for_source(
    source: Placement,
    node_by_key: dict[str, Node],
    policy: SourcePolicy,
    permitted: Callable[[str], bool],
    grants: dict[tuple[str, tuple[str, ...], int | None], Grant],
    raw_grants: dict[tuple[str, tuple[str, ...], int | None], Grant],
) -> tuple[Grant, Grant]:
    source_room: int | None = COPY_ABILITY_ROOM if node_by_key[source.node].room == COPY_ABILITY_ROOM else None
    if source.source_choices:
        return (
            policy.grant_choice(source.source_choices, permitted),
            policy.grant_choice(source.source_choices, lambda _: True),
        )
    cache_key = (source.source_key, source.native_grants, source_room)
    if cache_key not in grants:
        grants[cache_key] = _grant_at(policy, *cache_key, permitted)
    if cache_key not in raw_grants:
        raw_grants[cache_key] = _grant_at(policy, *cache_key, lambda _: True)
    return grants[cache_key], raw_grants[cache_key]


def _expand_source_acquisitions(
    position: Position,
    sources_here: list[Placement],
    node_by_key: dict[str, Node],
    policy: SourcePolicy,
    owned: frozenset[str],
    permitted: Callable[[str], bool],
    grants: dict[tuple[str, tuple[str, ...], int | None], Grant],
    raw_grants: dict[tuple[str, tuple[str, ...], int | None], Grant],
    allow_documented_retries: bool,
    queue: deque[Position],
    assumptions: set[str],
) -> None:
    for source in sources_here:
        if source.source_key == CENTRAL_MASTER_SOURCE and position.equipped != "Normal":
            continue
        if not source.requirements <= owned:
            continue
        if source.lifetime is not None and source.lifetime not in position.active:
            continue
        identity = source.identity or f"{source.node}:{source.source_key}"
        if identity in position.consumed:
            continue
        consumed = position.consumed if source.renewable else position.consumed | {identity}
        # Require both permitted grant and raw grant to agree so permission filtering
        # cannot collapse a multi-outcome native source into a fake guarantee.
        grant, raw_grant = _grants_for_source(source, node_by_key, policy, permitted, grants, raw_grants)
        bounded = not raw_grant.can_fail and grant.abilities == raw_grant.abilities
        abilities = grant.guaranteed if bounded else frozenset()
        if (
            allow_documented_retries
            and source.renewable
            and source.retry_evidence
            and grant.randomized
            and grant.abilities
        ):
            abilities = grant.abilities
            assumptions.add(source.retry_evidence)
        for granted_ability in abilities:
            queue.append(
                Position(position.node, granted_ability, position.opened, consumed, position.expired, position.active)
            )
        if bounded and not grant.can_fail and grant.abilities and not abilities:
            queue.append(
                Position(position.node, grant.abilities, position.opened, consumed, position.expired, position.active)
            )


def _route_capability_preconditions_met(
    position: Position,
    route: Route,
    *,
    already_open: bool,
    advanced_logic: bool,
    carry_limited: bool,
    stale: bool,
) -> bool:
    if not route.capability or already_open:
        return True
    abilities = CAPABILITY_ABILITIES[route.capability] if route.allowed_abilities is None else route.allowed_abilities
    # Swimming Hammer is the spin, not the dry Hammer Flip used by our fuse witnesses.
    if route.water_state == "swimming" and route.capability == "fuse":
        return False
    attacks = frozenset(attack_provider(ability, route.water_state) for ability in position.equipment_outcomes)
    if not attacks or not attacks <= abilities:
        return False
    if not advanced_logic and attacks & ADVANCED_ONLY_ABILITIES:
        return False
    return not (carry_limited and stale and attacks - {"Normal"})


def _route_preconditions_met(
    position: Position,
    route: Route,
    owned: frozenset[str],
    objects: dict[str, list[Placement]],
    policy: SourcePolicy,
    permitted: Callable[[str], bool],
    *,
    advanced_logic: bool,
    carry_limited: bool,
    stale: bool,
) -> bool:
    equipment = position.equipment_outcomes
    if not route.items <= owned:
        return False
    if route.movement is not None and equipment & MOVEMENT_RESTRICTIONS[route.movement]:
        return False
    if route.required_equipment is not None and (
        not equipment
        or not equipment <= route.required_equipment
        or (not advanced_logic and bool(equipment & ADVANCED_ONLY_ABILITIES))
        or (carry_limited and stale and bool(equipment - {"Normal"}))
    ):
        return False
    already_open = route.opens is not None and route.opens in position.opened
    if not _route_capability_preconditions_met(
        position, route, already_open=already_open, advanced_logic=advanced_logic,
        carry_limited=carry_limited, stale=stale,
    ):
        return False
    if not already_open and route.uses_object is not None:
        target = objects[route.uses_object][0]
        if (
            route.uses_object in position.consumed
            or (target.lifetime is not None and target.lifetime not in position.active)
            or not target.requirements <= owned
        ):
            return False
    if route.recover_dropped_ability and not all(
        previous in policy.dropped_star_grant(previous, permitted).guaranteed for previous in equipment
    ):
        return False
    return True


def _strip_equipment_names(ability: str | frozenset[str], to_strip: frozenset[str]) -> str | frozenset[str]:
    if isinstance(ability, str):
        return "Normal" if ability in to_strip else ability
    if ability & to_strip:
        return (ability - to_strip) | {"Normal"}
    return ability


def _reset_consumed_on_transition(
    consumed: frozenset[str],
    route: Route,
    node_by_key: dict[str, Node],
    objects: dict[str, list[Placement]],
) -> frozenset[str]:
    return frozenset(
        identity for identity in consumed
        if identity not in objects
        or any(node_by_key[src.node].room != node_by_key[route.target].room for src in objects[identity])
        or not all(src.room_reset_respawns for src in objects[identity])
        or (
            objects[identity][0].lifetime is not None
            and objects[identity][0].lifetime not in route.revives_lifetimes
        )
    )


def _apply_route_transition(
    position: Position,
    route: Route,
    node_by_key: dict[str, Node],
    objects: dict[str, list[Placement]],
    *,
    carry_limited: bool,
) -> Position:
    opened = position.opened | {route.opens} if route.opens else position.opened
    already_open = route.opens is not None and route.opens in position.opened
    ability = position.equipped
    if route.capability and not already_open:
        spent = CAPABILITY_CONSUMED_ABILITIES.get(route.capability, frozenset())
        if spent:
            ability = _strip_equipment_names(ability, spent)

    consumed = (
        position.consumed | {route.uses_object}
        if route.uses_object is not None and not already_open
        else position.consumed
    )
    active = position.active
    crosses_room = node_by_key[position.node].room != node_by_key[route.target].room
    # Room transitions clear local pegs/lifetimes unless preserves_room_instance is set;
    # resets_room_instance also respawns room-resettable consumed placements.
    if route.room_transition or crosses_room:
        if not route.preserves_room_instance:
            opened = frozenset()
            active = frozenset()
        if route.resets_room_instance:
            consumed = _reset_consumed_on_transition(consumed, route, node_by_key, objects)
            active = frozenset()
        ability = _strip_equipment_names(ability, frozenset({"Mini"}))
    if route.loses_equipment:
        ability = "Normal"
    expired = (position.expired | route.ends_lifetimes) - route.revives_lifetimes
    active = (active - route.ends_lifetimes - route.revives_lifetimes) | (route.activates_lifetimes - expired)
    carry = 0
    # Clamp carry count at STANDARD_CARRY_LIMIT + 1 to keep the BFS state space finite.
    if carry_limited and ability not in ("Normal", frozenset({"Normal"})):
        carry_step = counts_as_carry_transition(
            node_by_key[position.node].room, node_by_key[route.target].room,
        )
        carry = min(STANDARD_CARRY_LIMIT + 1, position.carried_room_transitions + carry_step)
    return Position(route.target, ability, opened, consumed, expired, active, carry)


def reachable_positions(
    nodes: Iterable[Node],
    routes: Iterable[Route],
    placements: Iterable[Placement],
    starts: Iterable[Position],
    policy: SourcePolicy,
    owned: frozenset[str] = frozenset(),
    gating: bool = True,
    allow_documented_retries: bool = False,
    *,
    advanced_logic: bool = True,
    enforce_carry_limit: bool | None = None,
) -> TraversalResult:
    """Compute a finite fixed point without consulting AP region reachability.

    Thus a source cannot bootstrap its own barrier through recursive
    ``state.can_reach`` calls. Starts are physical entry states; an unlock item
    must never be converted to an equipped starting state.

    Retry mode is opt-in *and* requires per-placement evidence of safe repeatable
    acquisition. Its result is explicitly conditional, not a bounded guarantee.
    No claim is made that resetting a room/client resets RNG to a new result.
    """
    node_list = list(nodes)
    placement_list = list(placements)
    route_list = list(routes)
    start_list = list(starts)
    lifetimes, node_by_key, objects, outgoing, sources = _validate_traversal_inputs(
        node_list, route_list, placement_list, start_list
    )

    queue = deque(start_list)
    visited: set[Position] = set()
    assumptions: set[str] = set()
    grants: dict[tuple[str, tuple[str, ...], int | None], Grant] = {}
    raw_grants: dict[tuple[str, tuple[str, ...], int | None], Grant] = {}
    # Source expansion keys omit equipped/carry because acquiring a source overwrites
    # equipment and resets carry to 0 (Central Master requires Normal at entry).
    expanded_sources: set[tuple[str, frozenset[str], frozenset[str], frozenset[str], frozenset[str]]] = set()
    carry_limited = (not advanced_logic) if enforce_carry_limit is None else enforce_carry_limit

    def permitted(ability: str) -> bool:
        return ability_permission(
            ability, owned, gating, getattr(policy, "gateable_abilities", GATEABLE_ENEMY_COPY_ABILITIES)
        )

    while queue:
        position = queue.popleft()
        if position in visited:
            continue
        if position.node not in node_by_key:
            raise ValueError(f"Unknown starting compartment: {position.node}")
        if not (position.expired | position.active) <= lifetimes or position.expired & position.active:
            raise ValueError("Unknown or conflicting source lifetime state")
        visited.add(position)
        if position.equipped != "Normal":
            queue.append(
                Position(position.node, "Normal", position.opened, position.consumed, position.expired, position.active)
            )
        source_phase = (position.node, position.opened, position.consumed, position.expired, position.active)
        if source_phase not in expanded_sources:
            expanded_sources.add(source_phase)
            _expand_source_acquisitions(
                position, sources[position.node], node_by_key, policy, owned, permitted,
                grants, raw_grants, allow_documented_retries, queue, assumptions,
            )
        # Stale positions cannot act with or require non-Normal abilities, though Normal remains usable.
        stale = position.carried_room_transitions > STANDARD_CARRY_LIMIT
        for route in outgoing[position.node]:
            if _route_preconditions_met(
                position, route, owned, objects, policy, permitted,
                advanced_logic=advanced_logic, carry_limited=carry_limited, stale=stale,
            ):
                queue.append(
                    _apply_route_transition(position, route, node_by_key, objects, carry_limited=carry_limited)
                )
    return TraversalResult(frozenset(visited), frozenset(assumptions))


@dataclass(frozen=True)
class TraversalGraph:
    """A reviewed graph; compiling it does not install it into world logic."""

    nodes: tuple[Node, ...]
    routes: tuple[Route, ...]
    placements: tuple[Placement, ...]
    starts: tuple[Position, ...]
    required_targets: frozenset[str]
    access_region: str | None = None
    requires_all_hub_switches: bool = False
    unavailable_reason: str | None = None
    required_guaranteed_source: tuple[str, str] | None = None
    requires_fixed_grant: bool = False

    def source_condition_met(self, policy: SourcePolicy) -> bool:
        """Resolve an authored finite source guard without granting equipment."""
        if self.required_guaranteed_source is None:
            return True
        source, ability = self.required_guaranteed_source
        grant = policy.grant(source, lambda _: True)
        return grant.guaranteed == frozenset({ability}) and not (self.requires_fixed_grant and grant.randomized)

    def evaluate(self, policy: SourcePolicy, owned: frozenset[str], gating: bool,
                 allow_documented_retries: bool = False, *, advanced_logic: bool = True,
                 enforce_carry_limit: bool | None = None) -> TraversalResult:
        """Validate Central Master invariants and evaluate reachable positions under *policy*."""
        if _has_central_master(self.placements, self.routes):
            profile = _resolve_central_master_profile(self.nodes)
            if (self.access_region != CENTRAL_REGION or self.requires_all_hub_switches
                    or self.unavailable_reason is not None or self.required_guaranteed_source is not None
                    or self.required_targets != frozenset({profile.target_key()})):
                raise ValueError(
                    f"Central Master requires its independent Central access and exact {profile.target_id} target"
                )
            _validate_central_master_witness(list(self.nodes), list(self.routes),
                                             list(self.placements), list(self.starts))
        if self.unavailable_reason is not None or not self.source_condition_met(policy):
            return TraversalResult(frozenset(), frozenset())
        return reachable_positions(
            self.nodes, self.routes, self.placements, self.starts, policy, owned, gating,
            allow_documented_retries, advanced_logic=advanced_logic,
            enforce_carry_limit=enforce_carry_limit,
        )


def _edge_requires_advanced_ability(edge: Route) -> bool:
    if edge.required_equipment is not None and edge.required_equipment <= ADVANCED_ONLY_ABILITIES:
        return True
    if edge.capability is not None:
        abilities = (
            CAPABILITY_ABILITIES[edge.capability]
            if edge.allowed_abilities is None else edge.allowed_abilities
        )
        if abilities and abilities <= ADVANCED_ONLY_ABILITIES:
            return True
    return False


def graph_requires_advanced_ability(graph: TraversalGraph) -> bool:
    """Return True when no path to required_targets exists without ADVANCED_ONLY_ABILITIES."""
    if not graph.starts or not graph.required_targets:
        return False
    reached = {start.node for start in graph.starts}
    while True:
        expanded = reached | {
            edge.target for edge in graph.routes
            if edge.source in reached and not _edge_requires_advanced_ability(edge)
        }
        if expanded == reached:
            break
        reached = expanded
    return not (graph.required_targets <= reached)


def graph_is_advanced_only(graph: TraversalGraph, *, explicit_advanced: bool = False) -> bool:
    """Single source of truth for whether a witness is excluded from Standard Logic."""
    if explicit_advanced or graph_requires_advanced_ability(graph):
        return True
    if _has_central_master(graph.placements, graph.routes):
        return _resolve_central_master_profile(graph.nodes).exceeds_carry_limit(STANDARD_CARRY_LIMIT)
    return False


def _validate_heave_ho_evidence(row: Mapping[str, Any]) -> None:
    if row.get("capability") == "heave_ho_pull":
        evidence = row.get("heave_ho_evidence")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("Heave-Ho pulling requires object, approach and disposal evidence")
    elif "heave_ho_evidence" in row:
        raise ValueError("Heave-Ho evidence requires the local pulling mechanism")


def _validate_projectile_evidence(row: Mapping[str, Any]) -> None:
    evidence_key = {
        "frozen_enemy_hit": "frozen_enemy_evidence", "metal_throw": "throw_evidence",
        # One atomic capture/carry/spit witness uses the existing evidence field.
        "bomb_110_upper_normal_spit": "evidence",
        "mirra_117_upper_payload": "evidence",
        "mirra_117_lower_payload": "evidence",
        "normal_534_twister_payload": "evidence",
        "normal_534_dee_payload": "evidence",
    }.get(row.get("capability", ""))
    if row.get("uses_object") is not None:
        if evidence_key is None:
            raise ValueError("Physical target object requires a projectile capability")
        evidence = row.get(evidence_key)
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("Projectile requires freeze/kick evidence or capture/throw evidence")
    for key in ("frozen_enemy_evidence", "throw_evidence"):
        if key in row and (key != evidence_key or row.get("uses_object") is None):
            raise ValueError("Projectile evidence requires the matching physical target object")
    if evidence_key is not None and row.get("opens") is not None:
        raise ValueError("Projectile hit cannot have a persistent opens event")


def _validate_metal_evidence(row: Mapping[str, Any]) -> None:
    """Each accepted move is an atomic room witness, not another search state.

    Evidence must cover the launch/capture point, direction, clearance, charge,
    water at initiation and impact, and exact native barrier. The compiler only
    checks completeness of provider attribution; it cannot prove that evidence.
    """
    if row.get("capability") not in {"metal", "metal_throw"}:
        if "metal_evidence" in row:
            raise ValueError("Metal evidence requires an ordinary-metal capability")
        return
    allowed = row.get("allowed_abilities")
    if (not isinstance(allowed, list) or not allowed
            or any(not isinstance(ability, str) for ability in allowed)
            or len(set(allowed)) != len(allowed)):
        raise ValueError("Metal routes need explicit unique reviewed ability providers")
    evidence = row.get("metal_evidence")
    if (not isinstance(evidence, dict) or set(evidence) != set(allowed)
            or any(not isinstance(value, str) or not value.strip() for value in evidence.values())):
        raise ValueError("Metal routes need move and geometry evidence for every allowed ability")


def _compile_route(row: Mapping[str, Any], area_keys: bool) -> Route:  # noqa: C901
    if set(row) - {
        "from", "to", "capability", "opens", "items", "area_key_items", "evidence",
        "allowed_abilities", "recover_dropped_ability", "room_transition",
        "room_instance", "reset_evidence", "water_state", "uses_object",
        "frozen_enemy_evidence", "required_equipment", "heave_ho_evidence", "metal_evidence", "throw_evidence",
        "loses_equipment", "loss_evidence", "ends_lifetimes", "lifetime_evidence",
        "revives_lifetimes", "revival_evidence", "activates_lifetimes", "activation_evidence", "movement",
    }:
        raise ValueError("Unknown traversal route field or effect")
    if not row.get("evidence"):
        raise ValueError("Traversal route is missing evidence")
    if row.get("room_instance") not in (None, "reset", "preserve"):
        raise ValueError("Unknown room instance policy")
    if row.get("room_instance") == "reset" and not row.get("reset_evidence"):
        raise ValueError("Room reset is missing evidence")
    _validate_projectile_evidence(row)
    for key in ("recover_dropped_ability", "room_transition"):
        if not isinstance(row.get(key, False), bool):
            raise ValueError(f"{key} must be a boolean")
    _validate_heave_ho_evidence(row)
    _validate_metal_evidence(row)
    movement = row.get("movement")
    if "movement" in row and (not isinstance(movement, str) or movement not in MOVEMENT_RESTRICTIONS):
        raise ValueError(f"Unknown traversal movement: {movement!r}")
    equipment = row.get("required_equipment")
    if "required_equipment" in row and (
        not isinstance(equipment, list) or not equipment
        or any(not isinstance(name, str) or name not in _NATIVE_EQUIPMENT for name in equipment)
        or len(equipment) != len(set(equipment))
    ):
        raise ValueError("Required equipment must be a nonempty list of distinct native ability names")
    allowed = row.get("allowed_abilities")
    capability = row.get("capability")
    if (capability in {"fuse", "switch_533_crash_viewport", "switch_310_crash_viewport",
                       "switch_825_ufo_top_charge", "switch_825_fire_breath", "switch_310_cupid_up_left_q0",
                       "switch_533_magic_meta_knight", "switch_310_cutter_five_roof_returns",
                       "switch_310_kibble_cutter_roof_returns"}
            and row.get("opens") is not None):
        raise ValueError("Timed fuse ignition cannot have a persistent opens event"
                         if capability == "fuse" else "Timed switch attack cannot have a persistent opens event")
    if capability == "ordinary_block_hit" and row.get("opens") is not None:
        raise ValueError("Atomic ordinary-block carrier cannot have a persistent opens event")
    providers = CAPABILITY_ABILITIES.get(capability, frozenset()) if isinstance(capability, str) else frozenset()
    if allowed is not None and (
        not allowed or not set(allowed) <= providers
    ):
        raise ValueError("Allowed abilities must narrow the route capability providers")
    for field, evidence in (("loses_equipment", "loss_evidence"),
                            ("ends_lifetimes", "lifetime_evidence"),
                            ("revives_lifetimes", "revival_evidence"),
                            ("activates_lifetimes", "activation_evidence")):
        value = row.get(field, False if field == 'loses_equipment' else [])
        if field == 'loses_equipment':
            if not isinstance(value, bool):
                raise ValueError('loses_equipment must be a boolean')
        elif not isinstance(value, list) or any(not isinstance(key, str) or not key.strip() for key in value):
            raise ValueError(f'{field} must contain lifetime identities')
        if value and (not isinstance(row.get(evidence), str) or not row[evidence].strip()):
            raise ValueError(f'{field} requires {evidence}')
    return Route(
        row["from"], row["to"], row.get("capability"), row.get("opens"),
        frozenset(row.get("items", ())) | frozenset(row.get("area_key_items", ()) if area_keys else ()),
        None if "allowed_abilities" not in row else frozenset(row["allowed_abilities"]),
        bool(row.get("recover_dropped_ability", False)),
        bool(row.get("room_transition", False)),
        row.get("room_instance") == "reset",
        row.get("room_instance") == "preserve",
        row.get("water_state", "dry"), row.get("uses_object"),
        None if equipment is None else frozenset(equipment),
        row.get('loses_equipment', False), frozenset(row.get('ends_lifetimes', ())),
        frozenset(row.get('revives_lifetimes', ())),
        frozenset(row.get('activates_lifetimes', ())), movement,
    )


def _compile_placement(row: Mapping[str, Any]) -> Placement:
    if not row.get("acquisition_evidence"):
        raise ValueError("Source is missing acquisition evidence")
    if row["source_key"] == CENTRAL_MASTER_SOURCE:
        if set(row) - {"node", "source_key", "items", "id", "renewable", "acquisition_evidence"}:
            raise ValueError("Unknown Central Master placement field or effect")
    elif row["source_key"] not in _SOURCE_BY_KEY and row["source_key"] not in _STATUE_DEFAULTS:
        raise ValueError(f"Unknown ability source: {row['source_key']}")
    if not isinstance(row.get("room_reset_respawns", True), bool):
        raise ValueError("room_reset_respawns must be a boolean")
    if not isinstance(row.get("renewable", False), bool):
        raise ValueError("renewable must be a boolean")
    if row.get("renewable") and not row.get("renewable_evidence"):
        raise ValueError("Renewable source is missing repeatability evidence")
    if row.get("retry_evidence") and not row.get("renewable"):
        raise ValueError("Retry evidence requires a renewable source")
    native_grants = row.get('native_grants', [])
    if (not isinstance(native_grants, list)
            or any(not isinstance(name, str) or name not in _NATIVE_EQUIPMENT for name in native_grants)
            or len(set(native_grants)) != len(native_grants)):
        raise ValueError('Native phase grants must be distinct native equipment names')
    if native_grants and row.get('source_choices'):
        raise ValueError('Native phases cannot be applied to unrelated fixed source choices')
    return Placement(
        row["node"], row["source_key"], frozenset(row.get("items", ())),
        retry_evidence=row.get("retry_evidence"),
        identity=row.get("id"), renewable=bool(row.get("renewable", False)),
        lifetime=row.get('lifetime'), source_choices=tuple(row.get('source_choices', ())),
        room_reset_respawns=row.get('room_reset_respawns', True),
        native_grants=tuple(native_grants),
    )


def _validate_central_master_metadata(payload: Mapping[str, Any], graph: TraversalGraph) -> None:
    if _has_central_master(graph.placements, graph.routes):
        profile = _resolve_central_master_profile(graph.nodes)
        if set(payload) - {"version", "status", "nodes", "routes", "sources", "starts",
                           "required_targets", "access"}:
            raise ValueError("Unknown Central Master graph field or effect")
        if any(set(node) != {"id", "native_room"} for node in payload["nodes"]):
            raise ValueError("Unknown Central Master compartment field or effect")
        # Compilation and direct evaluation have the same exact access contract.
        graph.evaluate(SourcePolicy({"mode": 0}), frozenset(), True)
        keys = tuple(profile.expected_nodes())
        pairs = tuple(zip(keys, keys[1:]))
        for row in payload["routes"]:
            index = pairs.index((row["from"], row["to"]))
            expected_key = list(profile.step_area_key_items[index])
            if row.get("area_key_items", []) != expected_key:
                if profile.target_id == "bomb_719_room13":
                    raise ValueError("Central Master requires the exact optional192-to193 Carrot Area Key")
                raise ValueError(f"Central Master requires the exact optional Area Key for {profile.target_id}")


def compile_traversal_graph(payload: Mapping[str, Any], *, area_keys: bool = False) -> TraversalGraph:
    """Compile explicitly reviewed route data, refusing unresolved research.

    This is not a tile flood-fill or an automatic enemy-placement join. A source
    record must include its acquisition evidence and the exact compartment.
    """
    if payload.get("version") != 1 or payload.get("status") != "reviewed":
        raise ValueError("Only version 1 reviewed traversal graphs can be compiled")
    nodes = tuple(Node(row["id"], int(row["native_room"])) for row in payload["nodes"])
    keys = {node.key for node in nodes}
    if len(keys) != len(nodes):
        raise ValueError("Duplicate traversal compartment")
    routes = tuple(_compile_route(row, area_keys) for row in payload["routes"])
    placements = tuple(_compile_placement(row) for row in payload.get("sources", ()))
    # Default to Normal. Carried equipment belongs to a predecessor path, not
    # to an inventory grant or an unproved optimistic entry assumption.
    starts = tuple(Position(key) for key in payload["starts"])
    required_targets = frozenset(payload.get("required_targets", ()))
    if not required_targets <= keys or any(position.node not in keys for position in starts):
        raise ValueError("Unknown start or required target")
    access = payload.get("access", {})
    if not isinstance(access, dict) or set(access) - {"region", "all_hub_switches", "unavailable"}:
        raise ValueError("Unknown traversal access prerequisite")
    if set(access) - {"unavailable"} and not isinstance(access.get("region"), str):
        raise ValueError("Traversal access must name an independent region")
    if not isinstance(access.get("all_hub_switches", False), bool):
        raise ValueError("all_hub_switches must be a boolean")
    if "unavailable" in access and (not isinstance(access["unavailable"], str) or not access["unavailable"].strip()):
        raise ValueError("Unavailable traversal source needs a concrete reason")
    condition = payload.get("requires_guaranteed_source")
    required_source = None
    if condition is not None:
        if (not isinstance(condition, dict) or set(condition) not in (
                {"source_key", "ability"}, {"source_key", "ability", "fixed"})
                or type(condition.get("fixed", False)) is not bool
                or not isinstance(condition["source_key"], str)
                or not isinstance(condition["ability"], str)
                or condition["ability"] not in _NATIVE_EQUIPMENT - {"Normal"}
                or not any(p.source_key == condition["source_key"] for p in placements)):
            raise ValueError("Graph guaranteed-source condition must name a placement and native ability")
        required_source = (condition["source_key"], condition["ability"])
    graph = TraversalGraph(
        nodes, tuple(routes), tuple(placements), starts, required_targets,
        access.get("region"), access.get("all_hub_switches", False), access.get("unavailable"),
        required_source, condition.get("fixed", False) if condition else False,
    )
    _validate_central_master_metadata(payload, graph)
    # Validate all endpoints even when this reviewed geometry is currently
    # unavailable on the patched ROM. Availability must not hide malformed data.
    reachable_positions(graph.nodes, graph.routes, graph.placements, graph.starts, SourcePolicy({"mode": 0}))
    return graph


def validated_assignment(
    graph: TraversalGraph,
    candidate_factory: Callable[[], SourcePolicy],
    owned: frozenset[str],
    gating: bool,
    max_attempts: int = 128,
) -> tuple[SourcePolicy, int]:
    """Bounded deterministic assignment rejection, without changing options.

    A seeded factory owns the RNG. The returned policy must be used for *both*
    generation and ROM writes. This tests a supplied acquisition frontier, not
    full multiworld fill accessibility; callers must still run normal fill.
    Fully-random mode is not retried using its irrelevant static fallback seed.
    """
    if max_attempts < 1:
        raise ValueError("Assignment validation needs at least one attempt")
    missing: set[str] = set()
    for attempt in range(1, max_attempts + 1):
        candidate = candidate_factory()
        result = graph.evaluate(candidate, owned, gating)
        missing = {target for target in graph.required_targets if not result.reaches(target)}
        if not missing:
            return candidate, attempt
        if candidate.mode != 1:
            break
    raise ValueError(
        "No source-backed traversal witness for " + ", ".join(sorted(missing))
        + "; options and native source outputs were not changed"
    )
