"""CI inventory of reviewed stock witnesses still sensitive to the carry cap."""

import warnings

import pytest

from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..traversal import ADVANCED_ONLY_ABILITIES, SourcePolicy
from ..traversal_data import _room_catalog, graph_items, room_traversal_graph
from ..traversal_rules import target_applies, target_uses_standard_carry_limit


# Known migration debt, not a second route catalog. When a target is safely
# migrated, remove only its resolved witnesses and keep the exact audit diff.
_UNCAPPED_STOCK_WITNESSES = {
    "bomb_719_room13": ("central_master",),
    "frozen_825_sound_effects": ("central_statues", "peppermint290_statues"),
    "metal_141_left_forward": ("central_statues", "rainbow190_statues"),
    "metal_141_left_reverse": ("central_statues", "rainbow190_statues"),
    "metal_141_right_forward": ("central_statues", "rainbow190_statues"),
    "metal_176_goal2_drink": ("cabbage592_statues", "central_statues"),
    "metal_205_to_209_top": ("central_statues", "peppermint290_statues", "rainbow190_statues"),
    "metal_228_chest": ("bonkers_joint", "copy_room_statues"),
    "metal_229_left1up": ("bonkers_joint", "copy_room_statues"),
    "metal_537_beginning_notes": ("central_statues", "rainbow190_statues"),
    "metal_557_goal1_tomato": ("central_statues", "rainbow190_statues"),
    "metal_707_to_712": ("cabbage592_statues", "central_statues"),
    "metal_708_743_dead_end": ("cabbage592_statues", "central_statues"),
    "metal_708_743_main": ("cabbage592_statues", "central_statues"),
    "metal_708_forward": ("cabbage592_statues", "central_statues"),
    "metal_742_lower_to_warp": ("cabbage592_statues", "central_statues"),
    "metal_742_sparerib": ("cabbage592_statues", "central_statues"),
    "peg_149_35_18": ("statues",),
    "peg_204_62_4": ("carry",),
    "peg_221_41_12": ("carry",),
    "peg_401_28_30": ("carry",),
    "peg_510_7_7": ("carry",),
    "peg_605_12_24": ("carry",),
    "peg_816_26_3": ("carry",),
    "rope_217_6_5": ("hub_statues", "statues_290"),
    "rope_316_35_5": ("hub_statues", "statues_194_left_upper"),
    "rope_553_26_7": ("hub_statues", "statues_191"),
    "wheel_108_chest": ("statues",),
}
_ACTIVE_STOCK_CONTROLS = {
    ("fuse_126", "rainbow_hub592_burning"),
    ("fuse_827", "olive_hub592_burning"),
}


def _stock_carry_audit(area_keys: bool) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    # Deny Crash/Magic in both runs so their independent tier restriction cannot
    # masquerade as carry distance. Other owned items only satisfy prerequisites
    # of the authored graph; they cannot equip Kirby or prove seed accessibility.
    gateable = tuple(sorted(set(GATEABLE_ENEMY_COPY_ABILITIES) | ADVANCED_ONLY_ABILITIES))
    policy = SourcePolicy({"mode": 0}, gateable_abilities=gateable)
    denied = {f"{ability} Ability" for ability in ADVANCED_ONLY_ABILITIES}
    permissions = {f"{ability} Ability" for ability in gateable} - denied
    uncapped: set[tuple[str, str]] = set()
    capped: set[tuple[str, str]] = set()
    for row in _room_catalog()[0]:
        if not target_applies(row, policy):
            continue
        for witness in row["graphs"]:
            if witness in row.get("advanced_graphs", ()):
                continue
            target = row["id"]
            graph = room_traversal_graph(target, witness, area_keys)
            if not graph.required_targets:
                continue
            owned = (graph_items(graph) | permissions) - denied
            unlimited = graph.evaluate(policy, owned, True, advanced_logic=True)
            if not all(unlimited.reaches(node) for node in graph.required_targets):
                continue
            limited = graph.evaluate(policy, owned, True, advanced_logic=False)
            if all(limited.reaches(node) for node in graph.required_targets):
                continue
            assert not any(
                pos.equipment_outcomes & ADVANCED_ONLY_ABILITIES for pos in unlimited.positions
            ), f"{target}/{witness} must isolate carry from Advanced-only abilities"
            bucket = capped if target_uses_standard_carry_limit(row, advanced=False) else uncapped
            bucket.add((target, witness))
    return uncapped, capped


def test_reviewed_stock_carry_gaps_match_documented_baseline() -> None:
    """Break CI for new or stale gaps; list existing exact gaps in its warning summary."""
    expected = {(target, witness) for target, witnesses in _UNCAPPED_STOCK_WITNESSES.items()
                for witness in witnesses}
    for area_keys in (False, True):
        gaps, capped = _stock_carry_audit(area_keys)
        assert gaps == expected, (
            f"Area Keys={area_keys}: new uncapped witnesses: {sorted(gaps - expected)}; "
            f"retired uncapped witnesses: {sorted(expected - gaps)}"
        )
        assert _ACTIVE_STOCK_CONTROLS <= capped
    detail = "; ".join(f"{target}: {', '.join(witnesses)}"
                       for target, witnesses in sorted(_UNCAPPED_STOCK_WITNESSES.items()))
    warnings.warn(f"Known three-room policy gaps (#1090), stock graph witnesses only "
                  f"({len(expected)} across {len(_UNCAPPED_STOCK_WITNESSES)} targets): {detail}",
                  pytest.PytestWarning, stacklevel=1)
