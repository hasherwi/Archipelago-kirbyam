"""Shared evaluator for conditional witnesses declared on exact room targets."""

from functools import lru_cache
from typing import Any

from .ability_source_inventory import source_inventory
from .rom_profile import DEFAULT_ROM_PROFILE, RomProfile
from .traversal import SourcePolicy, TraversalGraph, compile_traversal_graph
from .traversal_data import _room_catalog, compile_room_graph, graph_items


def _guaranteed(policy: SourcePolicy, source: dict[str, str]) -> bool:
    return policy.grant(source["source_key"], lambda _: True).guaranteed == frozenset({source["ability"]})


@lru_cache(maxsize=None)
def contract(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the unique ``(target_row, route_profile)`` pair for contract *name*."""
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
    """Return *raw* merged with contract *name*'s ``source_policy_values`` when mode matches."""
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
    """Return True if *policy* activates contract *name* via its mode and policy values."""
    condition = contract(name)[1]["activation"]
    return (policy.mode == condition["source_policy_mode"]
            and _policy_matches_values(policy, condition["source_policy_values"]))


MUSTARD_MAP_LIVE_CUTTER = "mustard_map_hub4_live_cutter"


def live_statue_enabled(name: str, world: Any, policy: SourcePolicy) -> bool:
    """Return True if *world* matches contract *name*'s live-statue fixture profile."""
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
    """Return True if Mustard Map Hub 4 live-statue Cutter witness is active."""
    return live_statue_enabled(MUSTARD_MAP_LIVE_CUTTER, world, policy)


@lru_cache(maxsize=None)
def graph(name: str, index: int = 0, *, area_keys: bool = False) -> TraversalGraph:
    """Compile and cache witness *index* under conditional contract *name*."""
    profile = contract(name)[1]
    payload = profile["witnesses"][index]["graph"]
    if set(profile["activation"]) & {"live_statue", "live_statue_modes", "fixed_source_modes"}:
        return compile_room_graph(payload, {}, area_keys=area_keys, graph_parts=_room_catalog()[2],
                                  require_inventory=True)
    return compile_traversal_graph(payload)


def matches_target(name: str, row: dict[str, Any]) -> bool:
    """Return True iff *row* describes the same target/surface as contract *name*."""
    owner, _ = contract(name)
    fields = ("id", "region", "native_room", "location", "exit")
    return row.get("id") == owner["id"] and all(
        row[field] == owner.get(field) for field in fields if field in row
    )


def mode_scoped_graphs(row: dict[str, Any], policy: SourcePolicy, *, area_keys: bool = False,
                       options: Any = None) -> tuple[TraversalGraph, ...]:
    """Return mode- or statue-scoped conditional witnesses active for *row* under *policy*."""
    # options is kept for caller signature stability.
    eligible = []
    for profile in row.get("conditional_routes", ()):
        activation = profile["activation"]
        fixed_modes = activation.get("fixed_source_modes", ())
        live_modes = activation.get("live_statue_modes", ())
        if fixed_modes:
            if policy.mode not in fixed_modes:
                continue
        elif live_modes:
            if policy.mode not in live_modes or not policy.statue_mask:
                continue
        else:
            continue
        if not _policy_matches_values(policy, activation.get("source_policy_values", {})):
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
    """Return witnesses from *active* contracts matching *row* and *policy* guarantees."""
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
        """Return True if Candy 9-12 west fuse must be linked under *raw*."""
        return activate(CandyFuseContract.CONTRACT, raw, minor_chests=minor_chests)

    @classmethod
    def enabled(cls, slot_data: dict[str, Any]) -> bool:
        """Missing intent is stock for seeds prepared before this patch."""
        if cls.SLOT_KEY in slot_data and slot_data[cls.SLOT_KEY] is not True:
            raise ValueError("Invalid Candy 9-12 linked fuse patch contract")
        return slot_data.get(cls.SLOT_KEY) is True

    @classmethod
    def config_bytes(cls, linked: bool) -> bytes:
        """Return the 4-byte Candy 9-12 fuse ROM extension payload."""
        return cls.LINKED_CONFIG if linked else cls.STOCK_CONFIG

    @staticmethod
    def graph() -> TraversalGraph:
        """Return the linked-west-fuse traversal witness."""
        return graph(CandyFuseContract.CONTRACT, 0)

    @staticmethod
    def fire_graph() -> TraversalGraph:
        """Return the alternate linked-fuse Fire traversal witness."""
        return graph(CandyFuseContract.CONTRACT, 1)

    @staticmethod
    def target_graphs(row: dict[str, Any], linked: bool, policy: SourcePolicy) -> tuple[TraversalGraph, ...]:
        """Return active Candy 9-12 conditional graphs matching *row*."""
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
        """Return the regional ROM offset of the Room 16 switch timer field."""
        return profile.room16_switch_timer_offset

    @classmethod
    def configure_policy(cls, raw: dict[str, Any]) -> dict[str, Any]:
        """Emit explicit native timing for new Completely Random seeds (#1130)."""
        if raw.get("mode") != 2:
            return raw
        return {**raw, cls.POLICY_KEY: 0}

    @classmethod
    def configure_legacy_timer_policy(cls, raw: dict[str, Any]) -> dict[str, Any]:
        """Build a historical 600-frame Completely Random policy for compatibility tests."""
        return policy_with_contract(cls.CONTRACT, raw, runtime_key=cls.POLICY_KEY)

    @classmethod
    def select_stock_fire(cls, world: Any, raw: dict[str, Any]) -> dict[str, Any]:
        """Reset legacy 600-frame policies to native 0 timing when stock Fire suffices."""
        # Since #1130 configure_policy emits timer_frames=0 for new mode-2 seeds,
        # so this downgrade path only fires on legacy 600-frame policies.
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
        if getattr(world, "_combine_area_keys_and_hub_connections_enabled", lambda: False)():
            from .area_keys import effective_hub_connection_item_label
            required = {effective_hub_connection_item_label(item, combined=True) for item in required}
        if world._ability_gating_enabled():
            required.add("Fire Ability")
        if (not all(starting.get(item, 0) > 0 for item in required)
                or not witness.source_condition_met(SourcePolicy(raw, False))):
            return raw
        return {**raw, cls.POLICY_KEY: 0}

    @classmethod
    def enabled(cls, policy: SourcePolicy) -> bool:
        """Return True iff *policy* carries the 600-frame Room 16 switch timer contract."""
        return policy_has_contract(cls.CONTRACT, policy)

    @classmethod
    def timer_bytes(cls, raw: dict[str, Any]) -> bytes:
        """Encode the 2-byte little-endian switch timer write for ROM patching."""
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
        """Return the timer-extended Room 16 witness graph."""
        return graph(cls.CONTRACT)

    @classmethod
    def target_graphs(cls, row: dict[str, Any], policy: SourcePolicy) -> tuple[TraversalGraph, ...]:
        """Return active Room 16 conditional graphs matching *row*."""
        return active_graphs(row, frozenset({cls.CONTRACT}) if cls.enabled(policy) else frozenset(), policy)
