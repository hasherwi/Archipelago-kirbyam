"""Shared evaluator for conditional witnesses declared on exact room targets."""

from functools import lru_cache
import hashlib
import json
from typing import Any

from .ability_source_inventory import source_inventory
from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile
from .traversal import SourcePolicy, TraversalGraph, compile_traversal_graph
from .traversal_data import _room_catalog, compile_room_graph, graph_items


def _guaranteed(policy: SourcePolicy, source: dict[str, str]) -> bool:
    return policy.grant(source["source_key"], lambda _: True).guaranteed == frozenset({source["ability"]})


@lru_cache(maxsize=None)
def contract(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    entries = [(row, profile) for row in _room_catalog()[0]
               for profile in row.get("conditional_routes", ()) if profile["contract"] == name]
    if len(entries) != 1:
        raise ValueError(f"Expected one room target for traversal contract: {name}")
    return entries[0]


def activate(name: str, raw: dict[str, Any], *, minor_chests: bool) -> bool:
    """Select a generation contract; the caller owns any persisted/native effect."""
    from .data import data
    from .traversal_rules import target_applies

    row, profile = contract(name)
    condition = profile["activation"]
    if condition.get("physical_minor_check") and (
        not minor_chests or data.locations[row["location"]].source_rom_offset is None
    ):
        return False
    return condition.get("reviewed_source") != "missing" or not target_applies(row, SourcePolicy(raw))


def policy_with_contract(name: str, raw: dict[str, Any], *, runtime_key: str) -> dict[str, Any]:
    condition = contract(name)[1]["activation"]
    if set(condition["source_policy_values"]) != {runtime_key}:
        raise ValueError(f"Unexpected runtime key for traversal contract: {name}")
    if raw.get("mode") != condition["source_policy_mode"]:
        return raw
    return {**raw, **condition["source_policy_values"]}


def _policy_matches_values(policy: SourcePolicy, values: dict[str, int]) -> bool:
    return all(type(policy.policy.get(key)) is type(value) and policy.policy[key] == value
               for key, value in values.items())


def policy_has_contract(name: str, policy: SourcePolicy) -> bool:
    condition = contract(name)[1]["activation"]
    return (policy.mode == condition["source_policy_mode"]
            and _policy_matches_values(policy, condition["source_policy_values"]))


def signed_world_profile(name: str, world: Any) -> tuple[bool, tuple[Any, ...]]:
    """Match an exact witnessed slot without accepting a mixed/partial match."""
    condition = contract(name)[1]["activation"]
    options = getattr(world, "options", None)
    expected = {key: value for key, value in condition["fixture_options"].items()
                if key not in condition["fixture_only_options"]}
    values = tuple(getattr(option, "value", option) for key in expected
                   for option in (getattr(options, key, None),))
    raw = getattr(world, "_enemy_copy_ability_policy", None)
    serialized = json.dumps(raw, sort_keys=True, separators=(",", ":"))
    signature = (tuple((type(value).__name__, value) for value in values), serialized)
    qualified = (bool(getattr(world, "ENABLE_MINOR_CHESTS", False))
                 and all(
                     type(value) is int and value in ((0, 1) if key in condition["any_boolean_options"] else (item,))
                     for key, value, item in zip(expected, values, expected.values())
                 )
                 and isinstance(raw, dict)
                 and hashlib.sha256(serialized.encode()).hexdigest() == condition["policy_sha256"]
                 and _guaranteed(SourcePolicy(raw), condition["guaranteed_source"]))
    return qualified, signature


MUSTARD_MAP_LIVE_CUTTER = "mustard_map_hub4_live_cutter"


def live_statue_enabled(name: str, world: Any, policy: SourcePolicy) -> bool:
    condition = contract(name)[1]["activation"]
    options = getattr(world, "options", None)

    def matches_option(name: str, expected: int) -> bool:
        selected = getattr(options, name, None)
        value = getattr(selected, "value", selected)
        return type(value) is int and value == expected

    fixture = condition["fixture_options"]
    if not (all(matches_option(name, value) for name, value in fixture.items()
                if name != "enemy_health_multiplier")
            and policy.mode == fixture["ability_randomization_mode"]
            and policy.policy.get("ability_randomization_no_ability_weight")
            == fixture["ability_randomization_no_ability_weight"]):
        return False
    source = condition["live_statue"]
    native_room = source_inventory()[source["inventory_id"]]["native_room"]
    grant = policy.grant(source["source_key"], lambda _: True, native_room=native_room)
    return grant.randomized and source["ability"] in grant.abilities


def mustard_map_live_cutter_enabled(world: Any, policy: SourcePolicy) -> bool:
    return live_statue_enabled(MUSTARD_MAP_LIVE_CUTTER, world, policy)


@lru_cache(maxsize=None)
def graph(name: str, index: int = 0, *, area_keys: bool = False) -> TraversalGraph:
    profile = contract(name)[1]
    payload = profile["witnesses"][index]["graph"]
    if set(profile["activation"]) & {"live_statue", "fixed_source_modes"}:
        return compile_room_graph(payload, {}, area_keys=area_keys, graph_parts=_room_catalog()[2],
                                  require_inventory=True)
    return compile_traversal_graph(payload)


def matches_target(name: str, row: dict[str, Any]) -> bool:
    owner, _ = contract(name)
    fields = ("id", "region", "native_room", "location", "exit")
    return row.get("id") == owner["id"] and all(
        row[field] == owner.get(field) for field in fields if field in row
    )


def mode_scoped_graphs(row: dict[str, Any], policy: SourcePolicy, *, area_keys: bool = False,
                       options: Any = None) -> tuple[TraversalGraph, ...]:
    eligible = []
    for profile in row.get("conditional_routes", ()):
        activation = profile["activation"]
        if (policy.mode not in activation.get("fixed_source_modes", ())
                or not _policy_matches_values(policy, activation.get("source_policy_values", {}))):
            continue
        require_source = activation.get("requires_guaranteed_witness", False)
        for index in range(len(profile["witnesses"])):
            witness = graph(profile["contract"], index, area_keys=area_keys)
            # A bounded optional check must not replace its prior rule when
            # the slot has no copy from that exact source.
            if not require_source or witness.source_condition_met(policy):
                eligible.append(witness)
    return tuple(eligible)


def active_graphs(row: dict[str, Any], active: frozenset[str], policy: SourcePolicy) -> tuple[TraversalGraph, ...]:
    return tuple(graph(name, index)
                 for name in sorted(active) if matches_target(name, row)
                 for index, witness in enumerate(contract(name)[1]["witnesses"])
                 if "guaranteed_source" not in witness or _guaranteed(policy, witness["guaranteed_source"]))


class CandyFuseContract:
    """Fixed Candy ROM marker and historical slot codec; route logic is room data."""

    CONTRACT = "candy_9_12_linked_fuse"
    _TARGET, _ = contract(CONTRACT)
    TARGET = _TARGET["id"]
    LOCATION = _TARGET["location"]
    SLOT_KEY = "candy912_linked_west_fuse"
    ROM_OFFSET = DEFAULT_ROM_PROFILE.extension_offset("candy912_config")
    STOCK_CONFIG = b"\x00" b"19C"
    LINKED_CONFIG = b"\x01" b"19C"

    @staticmethod
    def needs_linked_fuse(raw: dict[str, Any], *, minor_chests: bool) -> bool:
        return activate(CandyFuseContract.CONTRACT, raw, minor_chests=minor_chests)

    @classmethod
    def enabled(cls, slot_data: dict[str, Any]) -> bool:
        """Missing intent is stock for seeds prepared before this patch."""
        if cls.SLOT_KEY in slot_data and slot_data[cls.SLOT_KEY] is not True:
            raise ValueError("Invalid Candy 9-12 linked fuse patch contract")
        return slot_data.get(cls.SLOT_KEY) is True

    @classmethod
    def config_bytes(cls, linked: bool) -> bytes:
        return cls.LINKED_CONFIG if linked else cls.STOCK_CONFIG

    @staticmethod
    def graph() -> TraversalGraph:
        return graph(CandyFuseContract.CONTRACT, 0)

    @staticmethod
    def fire_graph() -> TraversalGraph:
        return graph(CandyFuseContract.CONTRACT, 1)

    @staticmethod
    def target_graphs(row: dict[str, Any], linked: bool, policy: SourcePolicy) -> tuple[TraversalGraph, ...]:
        return active_graphs(row, frozenset({CandyFuseContract.CONTRACT}) if linked else frozenset(), policy)


CANDY_FUSE = CandyFuseContract()


class Room16TimerContract:
    """Exact Completely Random ROM timer; historical slots keep native timing."""

    CONTRACT = "mustard_room_4_16_timer"
    STOCK_FIRE = "mustard_room_4_16_stock_fire"
    _TARGET, _AUTHORED = contract(CONTRACT)
    TARGET = _TARGET["id"]
    POLICY_KEY = "room16_switch_timer_frames"
    TIMER_FRAMES: int = int(_AUTHORED["activation"]["source_policy_values"][POLICY_KEY])
    # native533 switch 0x088C26F0, template+0x18
    ROM_OFFSET = DEFAULT_ROM_PROFILE.table_offset("room16_switch_timer_offset")

    @classmethod
    def rom_offset(cls, profile: RomProfile = DEFAULT_ROM_PROFILE) -> int:
        return profile.room16_switch_timer_offset

    @classmethod
    def configure_policy(cls, raw: dict[str, Any]) -> dict[str, Any]:
        return policy_with_contract(cls.CONTRACT, raw, runtime_key=cls.POLICY_KEY)

    @classmethod
    def select_stock_fire(cls, world: Any, raw: dict[str, Any]) -> dict[str, Any]:
        timer_frames = raw.get(cls.POLICY_KEY)
        if (raw.get("mode") != 2 or type(timer_frames) is not int or timer_frames != cls.TIMER_FRAMES
                or world.options.ability_randomization_statues.value
                or any(slot.options.plando_items.value for slot in world.multiworld.worlds.values())):
            return raw
        witness = graph(cls.STOCK_FIRE, area_keys=world._area_keys_enabled())
        # Main precollects named counts from start_inventory after generate_early
        # and before regions/fill. Do not use hints, pool plans or random draws.
        starting = world.options.start_inventory.value
        required = set(graph_items(witness))
        if world._ability_gating_enabled():
            required.add("Fire Ability")
        if (not all(starting.get(item, 0) > 0 for item in required)
                or not witness.source_condition_met(SourcePolicy(raw, False))):
            return raw
        return {**raw, cls.POLICY_KEY: 0}

    @classmethod
    def enabled(cls, policy: SourcePolicy) -> bool:
        return policy_has_contract(cls.CONTRACT, policy)

    @classmethod
    def timer_bytes(cls, raw: dict[str, Any]) -> bytes:
        policy = SourcePolicy(raw)
        if cls.enabled(policy):
            return cls.TIMER_FRAMES.to_bytes(2, "little")
        if cls.POLICY_KEY in raw and not (
            policy.mode == 2 and _policy_matches_values(policy, {cls.POLICY_KEY: 0})
        ):
            raise ValueError("Invalid Room16 switch timer patch contract")
        return bytes(2)

    @classmethod
    def graph(cls) -> TraversalGraph:
        return graph(cls.CONTRACT)

    @classmethod
    def target_graphs(cls, row: dict[str, Any], policy: SourcePolicy) -> tuple[TraversalGraph, ...]:
        return active_graphs(row, frozenset({cls.CONTRACT}) if cls.enabled(policy) else frozenset(), policy)


class YellowCupidContract:
    """Exact-profile Yellow Paint witness; no generic Cupid or Phone grant."""

    CONTRACT = "carrot_yellow_cupid"
    _TARGET, _AUTHORED = contract(CONTRACT)
    TARGET = _TARGET["id"]
    LOCATION = _TARGET["location"]
    OWNER = _TARGET["region"]
    SOURCE_REGION = _AUTHORED["activation"]["source_region"]
    POLICY_SHA256 = _AUTHORED["activation"]["policy_sha256"]
    PROFILE = _AUTHORED["activation"]["fixture_options"]

    @classmethod
    def validate_profile(cls, world: Any, *, install: bool = False) -> bool:
        """Refuse stale installed rules before validation, slot or ROM publication."""
        qualified, signature = signed_world_profile(cls.CONTRACT, world)
        installed = getattr(world, "_yellow_cupid_signature", None)
        if installed is not None and (installed[0] or qualified) and installed != (qualified, signature):
            raise ValueError("Yellow Cupid profile changed after rule installation")
        if install:
            world._yellow_cupid_signature = (qualified, signature)
        return qualified

    @classmethod
    def graph(cls) -> TraversalGraph:
        return graph(cls.CONTRACT)

    @classmethod
    def target_graphs(cls, world: Any, row: dict[str, Any]) -> tuple[TraversalGraph, ...]:
        """Join the existing target's OR witnesses, never install another AND gate."""
        if not matches_target(cls.CONTRACT, row) or not cls.validate_profile(world):
            return ()
        return active_graphs(row, frozenset({cls.CONTRACT}), SourcePolicy(world._enemy_copy_ability_policy))
