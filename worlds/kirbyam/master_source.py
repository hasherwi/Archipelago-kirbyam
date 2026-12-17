"""The post-clear Central stand contracts, not a general fixed-source API.

Availability inherits the world's reached-boss completion model. It is not a
native clear receipt, selected objective, equipment item, or helper provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .data import SPECIAL_ROUTE_PROFILES, counts_as_carry_transition

_PROFILE = SPECIAL_ROUTE_PROFILES["central_master_carrot_5_13"]

CENTRAL_RETURN_EVENT = _PROFILE["prerequisite_event"]
CENTRAL_MASTER_SOURCE = _PROFILE["source_key"]
CENTRAL_MASTER_IDENTITY = _PROFILE["stand_identity"]
CENTRAL_REGION = _PROFILE["central_region"]
MASTER719_CAPABILITY = _PROFILE["charged_wave_capability"]
MASTER719_PREFIX = _PROFILE["node_prefix"]
MASTER719_NODES = tuple((row["name"], row["native_room"]) for row in _PROFILE["ordered_compartments"])
RAINBOW_WEST_HUB = _PROFILE["west_hub_item"]
CARROT_HUB = _PROFILE["carrot_hub_item"]
CARROT_KEY = _PROFILE["carrot_area_key"]


@dataclass(frozen=True)
class CentralMasterProfile:
    """Validated post-clear Central Master Sword stand carry witness profile."""

    target_id: str
    kind: str
    native_room: int
    region: str
    exit: str | None
    location: str | None
    node_prefix: str
    capability: str
    ordered_compartments: tuple[tuple[str, int], ...]
    step_items: tuple[tuple[str, ...], ...]
    step_area_key_items: tuple[tuple[str, ...], ...]
    capability_step: int
    enforce_carry_limit: bool = True

    @property
    def carry_transitions(self) -> int:
        """Count gameplay room transitions required to carry Master through its capability action (hub-to-hub excluded)."""
        carry_path = self.ordered_compartments[: self.capability_step + 2]
        return sum(
            counts_as_carry_transition(prev_room, next_room)
            for (_, prev_room), (_, next_room) in zip(carry_path, carry_path[1:])
        )

    def exceeds_carry_limit(self, limit: int) -> bool:
        """Return True iff *carry_transitions* exceeds *limit* and limits are enforced."""
        return self.enforce_carry_limit and self.carry_transitions > limit

    def expected_nodes(self) -> dict[str, int]:
        """Map prefixed node keys to their native room IDs."""
        return {self.node_prefix + name: room for name, room in self.ordered_compartments}

    def target_key(self) -> str:
        """Return the terminal prefixed compartment key reached by the Master carry."""
        return self.node_prefix + self.ordered_compartments[-1][0]

    def owner_tuple(self) -> tuple[Any, ...]:
        """Return canonical target ownership identity tuple for catalog cross-checks."""
        return (self.target_id, self.kind, self.native_room, self.region, self.exit, self.location)


def _build_central_master_profiles() -> dict[str, CentralMasterProfile]:
    step_count_719 = len(MASTER719_NODES) - 1
    profiles: dict[str, CentralMasterProfile] = {
        "bomb_719_room13": CentralMasterProfile(
            target_id="bomb_719_room13",
            kind="block",
            native_room=719,
            region="REGION_CARROT_CASTLE/ROOM_5_07",
            exit="REGION_CARROT_CASTLE/ROOM_5_13__LOGIC__ENTRY_FROM_5_07",
            location=None,
            node_prefix=MASTER719_PREFIX,
            capability=MASTER719_CAPABILITY,
            ordered_compartments=MASTER719_NODES,
            step_items=tuple(
                (RAINBOW_WEST_HUB,) if i == 1 else (CARROT_HUB,) if i == 2 else ()
                for i in range(step_count_719)
            ),
            step_area_key_items=tuple(
                (CARROT_KEY,) if i == 2 else () for i in range(step_count_719)
            ),
            capability_step=step_count_719 - 1,
        )
    }
    for target_id, raw in SPECIAL_ROUTE_PROFILES.get("central_master_routes", {}).items():
        compartments = tuple((row["name"], int(row["native_room"])) for row in raw["ordered_compartments"])
        step_count = len(compartments) - 1
        step_reqs = raw.get("step_requirements", {})
        cap_step = int(raw.get("capability_step", -1))
        if cap_step < 0:
            cap_step += step_count
        profiles[target_id] = CentralMasterProfile(
            target_id=target_id,
            kind=raw["kind"],
            native_room=int(raw["native_room"]),
            region=raw["region"],
            exit=raw["exit"],
            location=raw["location"],
            node_prefix=raw["node_prefix"],
            capability=raw["capability"],
            ordered_compartments=compartments,
            step_items=tuple(
                tuple(step_reqs.get(str(i), {}).get("items", ())) for i in range(step_count)
            ),
            step_area_key_items=tuple(
                tuple(step_reqs.get(str(i), {}).get("area_key_items", ())) for i in range(step_count)
            ),
            capability_step=cap_step,
        )
    return profiles


CENTRAL_MASTER_PROFILES = _build_central_master_profiles()
CENTRAL_MASTER_CAPABILITIES = frozenset(profile.capability for profile in CENTRAL_MASTER_PROFILES.values())


def central_master_profile_for_nodes(nodes: Iterable[Any]) -> CentralMasterProfile | None:
    """Return the registered ``CentralMasterProfile`` matching *nodes*' prefix, if any."""
    keys = [getattr(node, "key", None) for node in nodes]
    for profile in CENTRAL_MASTER_PROFILES.values():
        if keys and all(isinstance(k, str) and k.startswith(profile.node_prefix) for k in keys):
            return profile
    return None
