"""One qualified Phone cooperation witness, not a generic helper capability.

All seeds require Phone and a charge source on the 146 lower-pocket edge.
Only the qualified profile adds the reviewed cooperation witness. This does not
assert Phone necessity: unqualified solo/ambient-helper histories remain
unmodeled, not physically impossible. Generation requires a repeatable Goal
Game before the Phone gate; battery consumables do not replace that route.
Helpers do not supply attacks, equipment or discarded-star sources to this
rule.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
import json
from typing import TYPE_CHECKING, Any

from BaseClasses import ItemClassification
from Options import OptionError

from .data import LocationCategory, data, format_entrance_label, format_region_label, load_json_data
from .enemy_ability_data import ABILITY_SOURCES
from .options import AbilityGating, AbilityRandomizationMode

if TYPE_CHECKING:
    from .traversal import TraversalGraph


@dataclass(frozen=True)
class PhoneCooperationWitness:
    """Published room/policy witness required to cooperate with a phone-call route."""

    hub_connection: str
    area_key: str
    source_region: str
    options: tuple[tuple[str, int], ...]
    source_key: str
    ability: str


@dataclass(frozen=True)
class PhoneAlternativeCheck:
    """Fallback location check reachable through the same phone route."""

    check: str
    region: str
    native_room: int
    traversal_target: str


@dataclass(frozen=True)
class PhoneChargeData:
    """Logical descriptors linking a phone item, battery, pocket check, and witnesses."""

    phone: str
    battery: str
    main: str
    pocket: str
    check: str
    witness: PhoneCooperationWitness
    alternatives: tuple[PhoneAlternativeCheck, ...] = ()


def _item_label(key: object, tag: str, classification: ItemClassification) -> str:
    code = data.item_key_to_id.get(key) if isinstance(key, str) else None
    item = data.items.get(code) if code is not None else None
    if item is None or tag not in item.tags or item.classification != classification:
        raise ValueError(f"Phone logic item {key!r} must resolve to a {tag} {classification.name} item")
    return item.label


def _cooperation_witness(raw: object) -> PhoneCooperationWitness:
    if not isinstance(raw, dict) or set(raw) != {
        "hub_connection", "area_key", "source_region", "options", "guaranteed_source"
    }:
        raise ValueError("Invalid Phone cooperation witness fields")
    region = raw["source_region"]
    if not isinstance(region, str) or region not in data.regions:
        raise ValueError("Phone cooperation source_region must be a known region")
    # Only the witnessed stock enemy-assignment profile is reviewed. Do not infer
    # support for another profile from a merely well-typed JSON edit.
    stock_profile = {
        "ability_randomization_mode": AbilityRandomizationMode.option_off,
        "ability_gating": AbilityGating.option_false,
    }
    options = raw["options"]
    if (not isinstance(options, dict) or options != stock_profile
            or any(type(value) is not int for value in options.values())):
        raise ValueError("Phone cooperation options must declare the exact stock profile")
    pair = raw["guaranteed_source"]
    if (not isinstance(pair, dict) or set(pair) != {"source_key", "ability"}
            or not all(isinstance(value, str) and value for value in pair.values())
            or not any(source.key == pair["source_key"] and source.can_be_swallowed
                       and source.default_ability_name == pair["ability"] for source in ABILITY_SOURCES)):
        raise ValueError("Phone cooperation guaranteed_source must match a canonical native copy grant")
    return PhoneCooperationWitness(
        _item_label(raw["hub_connection"], "HubConnections", ItemClassification.progression),
        _item_label(raw["area_key"], "AreaKeys", ItemClassification.progression),
        region, tuple((name, options[name]) for name in stock_profile), pair["source_key"], pair["ability"],
    )


def _validate_phone_alternatives(raw: dict[str, Any]) -> tuple[PhoneAlternativeCheck, ...]:
    alt_rows = raw.get("phone_alternative_checks", ())
    if not isinstance(alt_rows, (list, tuple)):
        raise ValueError("phone_alternative_checks must be a list")
    alternatives: list[PhoneAlternativeCheck] = []
    seen_checks: set[str] = set()
    for alt in alt_rows:
        if not isinstance(alt, dict) or alt.keys() != {
            "check", "region", "native_room", "traversal_target", "requires_repeatable_goal_game", "note",
        }:
            raise ValueError("Invalid Phone alternative check declaration")
        alt_check, alt_region = alt["check"], alt["region"]
        alt_loc = data.locations.get(alt_check) if isinstance(alt_check, str) else None
        if (alt_loc is None or not isinstance(alt_region, str) or alt_region not in data.regions
                or alt_loc.parent_region != alt_region or alt_check not in data.regions[alt_region].locations
                or alt_check in seen_checks):
            raise ValueError("Phone alternative check must uniquely reference a known check and region")
        if (type(alt["native_room"]) is not int or alt["native_room"] <= 0
                or not isinstance(alt["traversal_target"], str) or not alt["traversal_target"].strip()
                or alt["requires_repeatable_goal_game"] is not True
                or not isinstance(alt["note"], str) or not alt["note"].strip()):
            raise ValueError("Phone alternative check requires valid room, target, note, and Goal Game refill")
        seen_checks.add(alt_check)
        alternatives.append(PhoneAlternativeCheck(
            alt_check, alt_region, alt["native_room"], alt["traversal_target"],
        ))
    return tuple(alternatives)


@cache
def _charge_data() -> PhoneChargeData:
    raw = load_json_data("phone_logic.json")
    if not isinstance(raw, dict) or type(raw.get("schema")) is not int or raw["schema"] != 1:
        raise ValueError("Unsupported Phone charge logic data")
    rows = raw.get("phone_required_checks")
    # This version binds the single currently modeled Phone route.
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("Phone charge schema 1 requires exactly one check")
    row = rows[0]
    if not isinstance(row, dict) or row.keys() != {"from_region", "to_region", "check", "check_route"}:
        raise ValueError("Invalid Phone check and entrance declaration")
    phone = _item_label(raw.get("phone_item"), "Phone", ItemClassification.progression)
    battery = _item_label(raw.get("battery_item"), "Battery", ItemClassification.useful)
    witness = _cooperation_witness(raw.get("cooperation_witness"))
    if raw.get("repeatable_refill_category") != "GOAL_GAME":
        raise ValueError("Phone refill category must be GOAL_GAME")
    main, pocket, check = row["from_region"], row["to_region"], row["check"]
    if main not in data.regions or pocket not in data.regions[main].exits:
        raise ValueError("Phone charge data refers to an unknown entrance")
    route = row["check_route"]
    if not isinstance(route, list) or any(not isinstance(region, str) for region in route):
        raise ValueError("Phone-required check route must list region keys")
    # The Phone is needed at the gate, not when opening the downstream chest.
    # Verify its directed exit sequence without moving the gate onto the award.
    owner = pocket
    visited = {main, pocket}
    for region in route:
        if region in visited or region not in data.regions[owner].exits:
            raise ValueError("Phone-required check route must follow directed exits from the gate")
        visited.add(region)
        owner = region
    location = data.locations.get(check)
    if location is None or location.parent_region != owner or check not in data.regions[owner].locations:
        raise ValueError("Phone-required check must belong to the end of its declared route")
    return PhoneChargeData(phone, battery, main, pocket, check, witness, _validate_phone_alternatives(raw))


_PHONE_DATA = _charge_data()
_WITNESS = _PHONE_DATA.witness
PHONE, BATTERY = _PHONE_DATA.phone, _PHONE_DATA.battery
MAIN = format_region_label(_PHONE_DATA.main)
POCKET = format_region_label(_PHONE_DATA.pocket)
PHONE_CHECK = _PHONE_DATA.check
EAST_HUB, MOONLIGHT_KEY = _WITNESS.hub_connection, _WITNESS.area_key
SOURCE_REGION = format_region_label(_WITNESS.source_region)
_REFILL_CATEGORY = LocationCategory.GOAL_GAME
ENTRANCE = format_entrance_label(_PHONE_DATA.main, _PHONE_DATA.pocket)


_ALTERNATIVES_BY_CHECK = {alt.check: alt for alt in _PHONE_DATA.alternatives}


def _repeatable_goal_games(world: Any) -> tuple[Any, ...]:
    locations = getattr(world.multiworld, "get_locations", None)
    games: list[Any] = []
    for location in (locations(world.player) if callable(locations) else ()):
        key = getattr(location, "key", None)
        if isinstance(key, str):
            meta = data.locations.get(key)
            if meta is not None and meta.category == _REFILL_CATEGORY:
                games.append(location)
    return tuple(games)


def phone_alternative_rule(world: Any, check_key: str) -> Callable[[Any], bool] | None:
    """Return an OR Phone-summon rule for reviewed switch alternatives, or None.

    Kirby stays Normal and summons a helper with R after reaching the switch
    compartment; Phone a Friend and an independently reachable repeatable Goal
    Game charge source are required. One-time Battery items do not substitute.
    """
    alt = _ALTERNATIVES_BY_CHECK.get(check_key)
    if alt is None:
        return None
    player = world.player
    goal_games = _repeatable_goal_games(world)

    def rule(state: Any) -> bool:
        return state.has(PHONE, player) and any(game.can_reach(state) for game in goal_games)

    return rule


def _value(world: Any, name: str, default: Any = None) -> Any:
    option = getattr(world.options, name, default)
    return getattr(option, "value", option)


# Player damage in a replay is execution history, not an acquisition prerequisite.
_SIGNATURE_OPTIONS = (*(name for name, _ in _WITNESS.options), "room_sanity")


def validate_phone_profile(world: Any, *, require_policy: bool = False) -> bool:
    """Return witness eligibility, not permission to generate the Phone item.

    Valid other profiles remain supported. Malformed or changed installed
    profiles cannot publish a stale qualified rule.
    """
    values = {name: _value(world, name) for name in _SIGNATURE_OPTIONS}
    for name, value in values.items():
        if type(value) is not int:
            raise OptionError(f"Phone route profile requires canonical {name}")
    for name in ("ability_gating", "room_sanity"):
        if values[name] not in (0, 1):
            raise OptionError(f"Phone route profile requires canonical {name}")
    if values["ability_randomization_mode"] not in (0, 1, 2):
        raise OptionError("Phone route profile requires canonical ability_randomization_mode")
    raw = getattr(world, "_enemy_copy_ability_policy", None)
    if raw is None:
        if require_policy:
            raise ValueError("Phone route requires resolved source policy before publication")
        return False
    from .traversal import SourcePolicy
    if (not isinstance(raw, dict) or type(raw.get("mode")) is not int
            or raw["mode"] != values["ability_randomization_mode"]):
        raise ValueError("Phone route source policy differs from selected mode")
    source = SourcePolicy(raw)
    signature = (tuple(values.items()), json.dumps(raw, sort_keys=True, separators=(",", ":")))
    installed = getattr(world, "_phone_route_signature", None)
    if installed is not None and signature != installed:
        raise ValueError("Phone route profile changed after rule installation")
    return (all(values[name] == value for name, value in _WITNESS.options)
            and source.grant(_WITNESS.source_key, lambda _: True).guaranteed == frozenset({_WITNESS.ability}))


_HEAVE_HO_HAMMER_PAYLOADS: tuple[dict[str, Any], ...] = (
    {
        "version": 1,
        "status": "reviewed",
        "access": {"region": "REGION_COPY_ABILITY_ROOM/MAIN"},
        "nodes": [
            {"id": "heave_ho_146_copy:970", "native_room": 970},
            {"id": "heave_ho_146_copy:801", "native_room": 801},
            {"id": "heave_ho_146_copy:190", "native_room": 190},
            {"id": "heave_ho_146_copy:143", "native_room": 143},
            {"id": "heave_ho_146_copy:141", "native_room": 141},
            {"id": "heave_ho_146_copy:141_east", "native_room": 141},
            {"id": "heave_ho_146_copy:144", "native_room": 144},
            {"id": "heave_ho_146_copy:146", "native_room": 146},
            {"id": "heave_ho_146_copy:bottom_right", "native_room": 146},
        ],
        "starts": ["heave_ho_146_copy:970"],
        "required_targets": ["heave_ho_146_copy:bottom_right"],
        "source_sets": [
            {
                "id": "statues_970",
                "node": "heave_ho_146_copy:970",
                "retry_evidence": (
                    "Permanent 970 statue retouch before departure; eventual positive-support "
                    "Hammer acquisition is the existing documented fairness assumption."
                ),
            }
        ],
        "routes": [
            {
                "from": "heave_ho_146_copy:970",
                "to": "heave_ho_146_copy:801",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Copy Ability Room 970 -> Central Circle 801 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_copy:801",
                "to": "heave_ho_146_copy:190",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "items": ["Rainbow Route East - Hub Connection"],
                "evidence": "Central Circle 801 -> Rainbow Route East Hub 190 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_copy:190",
                "to": "heave_ho_146_copy:143",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Rainbow Route East Hub 190 -> 143 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_copy:143",
                "to": "heave_ho_146_copy:141",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Room 143 -> 141 retaining Hammer without rope-cut dependency.",
            },
            {
                "from": "heave_ho_146_copy:141",
                "to": "heave_ho_146_copy:141_east",
                "required_equipment": ["Hammer"],
                "capability": "metal",
                "allowed_abilities": ["Hammer"],
                "metal_evidence": {
                    "Hammer": (
                        "Hammer breaks left F5 and east F5 (27..28,9..10) in Room 141 "
                        "to open 141 -> 144 Moonlight (#1058, #1131)."
                    ),
                },
                "evidence": "Break 141 metal and star blocks and clear Mirra pocket retaining Hammer.",
            },
            {
                "from": "heave_ho_146_copy:141_east",
                "to": "heave_ho_146_copy:144",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "area_key_items": ["Moonlight Mansion - Area Key"],
                "evidence": "Room 141 east exit -> Moonlight 2-16 (144) retaining Hammer.",
            },
            {
                "from": "heave_ho_146_copy:144",
                "to": "heave_ho_146_copy:146",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Moonlight 2-16 (144) -> 2-18 (146) retaining Hammer.",
            },
            {
                "from": "heave_ho_146_copy:146",
                "to": "heave_ho_146_copy:bottom_right",
                "required_equipment": ["Hammer"],
                "capability": "heave_ho_146_hammer_quake",
                "evidence": "Grounded Hammer quake nudges the 2-18 Heave-Ho block (#1131).",
            },
        ],
    },
    {
        "version": 1,
        "status": "reviewed",
        "access": {"region": "REGION_PEPPERMINT_PALACE/ROOM_7_05"},
        "nodes": [
            {"id": "heave_ho_146_bonkers:210", "native_room": 210},
            {"id": "heave_ho_146_bonkers:290", "native_room": 290},
            {"id": "heave_ho_146_bonkers:801", "native_room": 801},
            {"id": "heave_ho_146_bonkers:190", "native_room": 190},
            {"id": "heave_ho_146_bonkers:143", "native_room": 143},
            {"id": "heave_ho_146_bonkers:141", "native_room": 141},
            {"id": "heave_ho_146_bonkers:141_east", "native_room": 141},
            {"id": "heave_ho_146_bonkers:144", "native_room": 144},
            {"id": "heave_ho_146_bonkers:146", "native_room": 146},
            {"id": "heave_ho_146_bonkers:bottom_right", "native_room": 146},
        ],
        "starts": ["heave_ho_146_bonkers:210"],
        "required_targets": ["heave_ho_146_bonkers:bottom_right"],
        "sources": [
            {
                "inventory_id": "room:210/template:0x088BF730",
                "node": "heave_ho_146_bonkers:210",
                "renewable": False,
                "acquisition_evidence": "Original Peppermint 7-05 Bonkers (0x088BF730) copy grant.",
            }
        ],
        "routes": [
            {
                "from": "heave_ho_146_bonkers:210",
                "to": "heave_ho_146_bonkers:290",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Peppermint 7-05 (210) -> Peppermint East Hub 290 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:290",
                "to": "heave_ho_146_bonkers:801",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "items": ["Peppermint Palace East - Hub Connection"],
                "area_key_items": ["Rainbow Route - Area Key"],
                "evidence": "Peppermint East Hub 290 -> Central Circle 801 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:801",
                "to": "heave_ho_146_bonkers:190",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "items": ["Rainbow Route East - Hub Connection"],
                "evidence": "Central Circle 801 -> Rainbow Route East Hub 190 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:190",
                "to": "heave_ho_146_bonkers:143",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Rainbow Route East Hub 190 -> 143 retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:143",
                "to": "heave_ho_146_bonkers:141",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Room 143 -> 141 retaining Hammer without rope-cut dependency.",
            },
            {
                "from": "heave_ho_146_bonkers:141",
                "to": "heave_ho_146_bonkers:141_east",
                "required_equipment": ["Hammer"],
                "capability": "metal",
                "allowed_abilities": ["Hammer"],
                "metal_evidence": {
                    "Hammer": (
                        "Hammer breaks left F5 and east F5 (27..28,9..10) in Room 141 "
                        "to open 141 -> 144 Moonlight (#1058, #1131)."
                    ),
                },
                "evidence": "Break 141 metal and star blocks and clear Mirra pocket retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:141_east",
                "to": "heave_ho_146_bonkers:144",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "area_key_items": ["Moonlight Mansion - Area Key"],
                "evidence": "Room 141 east exit -> Moonlight 2-16 (144) retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:144",
                "to": "heave_ho_146_bonkers:146",
                "required_equipment": ["Hammer"],
                "room_transition": True,
                "evidence": "Moonlight 2-16 (144) -> 2-18 (146) retaining Hammer.",
            },
            {
                "from": "heave_ho_146_bonkers:146",
                "to": "heave_ho_146_bonkers:bottom_right",
                "required_equipment": ["Hammer"],
                "capability": "heave_ho_146_hammer_quake",
                "evidence": "Grounded Hammer quake nudges the 2-18 Heave-Ho block (#1131).",
            },
        ],
    },
)


@cache
def heave_ho_hammer_graphs(area_keys: bool) -> tuple[TraversalGraph, ...]:
    """Return compiled traversal graphs for Heave-Ho phone-boost Hammer routes."""
    from .traversal_data import _room_catalog, compile_room_graph

    _, source_sets, _ = _room_catalog()
    return tuple(
        compile_room_graph(payload, source_sets, area_keys=area_keys, advanced=True, require_inventory=True)
        for payload in _HEAVE_HO_HAMMER_PAYLOADS
    )


_VANILLA_COOP_ROOM_EDGES = frozenset({
    (801, 190),
    (190, 143),
    (143, 142),
    (142, 141),
    (141, 144),
    (144, 146),
})


def install_phone_rules(world: Any) -> None:
    """Validate phone shuffle options and attach phone access rules to world regions."""
    from worlds.generic.Rules import add_rule
    from .traversal import SourcePolicy
    from .traversal_data import graph_access_regions
    from .traversal_rules import advanced_traversal_enabled, witness_access_rule

    qualified = validate_phone_profile(world, require_policy=True)
    bundle = getattr(world, "_dynamic_traversal_bundle", None)
    if qualified and bundle is not None:
        if not (_VANILLA_COOP_ROOM_EDGES <= bundle.unchanged_room_edges):
            qualified = False
    values = {name: _value(world, name) for name in _SIGNATURE_OPTIONS}
    world._phone_route_signature = (tuple(values.items()), json.dumps(
        world._enemy_copy_ability_policy, sort_keys=True, separators=(",", ":")))
    mw, player = world.multiworld, world.player
    entrance = mw.get_entrance(ENTRANCE, player)
    # Ask whether the actually instantiated Goal Game location is reachable,
    # not merely its room. The AP region search computes a least fixed point
    # and retries this gate when a relevant parent region becomes reachable.
    goal_games = _repeatable_goal_games(world)

    def phone_rule(state: Any) -> bool:
        if not state.has(PHONE, player):
            return False
        if qualified and not (
                state.has(EAST_HUB, player)
                and (not world._area_keys_enabled() or state.has(MOONLIGHT_KEY, player))
                and state.can_reach_region(SOURCE_REGION, player)):
            return False
        return any(game.can_reach(state) for game in goal_games)

    dependencies = {game.parent_region for game in goal_games}
    if qualified:
        dependencies.add(mw.get_region(SOURCE_REGION, player))
    if advanced_traversal_enabled(world):
        from .traversal_rules import _graph_still_live

        hammer_graphs = heave_ho_hammer_graphs(bool(world._area_keys_enabled()))
        if getattr(world, "_dynamic_traversal_bundle", None) is not None:
            hammer_graphs = tuple(g for g in hammer_graphs if _graph_still_live(world, g))
        if hammer_graphs:
            policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
            gating = bool(
                world._any_ability_gating_enabled()
                if hasattr(world, "_any_ability_gating_enabled")
                else world._ability_gating_enabled()
            )
            hammer_rule = witness_access_rule(
                world, policy, hammer_graphs, gating,
                retries=True, advanced=True, shared_route_items=True,
            )
            add_rule(entrance, lambda state: phone_rule(state) or hammer_rule(state))
            for graph in hammer_graphs:
                for region_name in graph_access_regions(graph):
                    dependencies.add(mw.get_region(format_region_label(region_name), player))
        else:
            add_rule(entrance, phone_rule)
    else:
        add_rule(entrance, phone_rule)
    for region in sorted(dependencies, key=lambda region: region.name):
        mw.register_indirect_condition(region, entrance)
