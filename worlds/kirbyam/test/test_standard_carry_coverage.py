"""CI inventory of reviewed stock witnesses still sensitive to the carry cap."""

import warnings

import pytest

from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..traversal import ADVANCED_ONLY_ABILITIES, Node, Placement, Position, Route, SourcePolicy, TraversalGraph
from ..traversal_data import (
    _room_catalog, graph_items, is_advanced_witness, room_traversal_graph, room_traversal_target,
)
from ..traversal_rules import target_applies, target_uses_standard_carry_limit


# Known migration debt, not a second route catalog. When a target is safely
# migrated, remove only its resolved witnesses and keep the exact audit diff.
_UNCAPPED_STOCK_WITNESSES = {
    "bomb_733_yellow": ("copy_room_statues", "stock_cupid_5_13"),
    "metal_708_743_dead_end": ("cabbage592_statues", "central_statues"),
    "metal_708_743_main": ("cabbage592_statues", "central_statues"),
    "metal_708_forward": ("cabbage592_statues", "central_statues"),
    "peg_204_62_4": ("carry",),
}
_ACTIVE_STOCK_CONTROLS = {
    ("fuse_126", "rainbow_hub592_burning"),
    ("fuse_827", "olive_hub592_burning"),
    ("metal_141_left_forward", "central_statues"),
    ("metal_141_right_forward", "central_statues"),
    ("metal_205_to_209_top", "central_statues"),
    ("metal_707_to_712", "central_statues"),
    ("peg_149_35_18", "statues"),
    ("peg_605_12_24", "carry"),
    ("wheel_108_chest", "statues"),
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
            target = row["id"]
            graph = room_traversal_graph(target, witness, area_keys)
            if is_advanced_witness(row, witness, graph) or not graph.required_targets:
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
            bucket = capped if target_uses_standard_carry_limit(row, advanced=False, policy=policy) else uncapped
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


def _linear_carry_graph(transitions: int) -> TraversalGraph:
    nodes = tuple(Node(f"r{i}", 100 + i) for i in range(transitions + 1)) + (Node("goal", 100 + transitions),)
    routes = tuple(Route(f"r{i}", f"r{i + 1}", room_transition=True) for i in range(transitions)) + (
        Route(f"r{transitions}", "goal", capability="peg"),
    )
    return TraversalGraph(
        nodes=nodes,
        routes=routes,
        placements=(Placement(node="r0", source_key="BONKERS"),),
        starts=(Position("r0"),),
        required_targets=frozenset({"goal"}),
    )


def test_issue1090_three_vs_four_transition_forward_boundary() -> None:
    vanilla = SourcePolicy({"mode": 0})
    standard_graph = _linear_carry_graph(3)
    standard_result = standard_graph.evaluate(vanilla, frozenset(), False, advanced_logic=False)
    assert standard_result.reaches("goal")
    assert {
        pos.carried_room_transitions
        for pos in standard_result.positions if pos.node == "goal" and pos.equipped == "Hammer"
    } == {3}

    advanced_graph = _linear_carry_graph(4)
    assert not advanced_graph.evaluate(vanilla, frozenset(), False, advanced_logic=False).reaches("goal")
    advanced_result = advanced_graph.evaluate(vanilla, frozenset(), False, advanced_logic=True)
    assert advanced_result.reaches("goal")
    assert any(pos.node == "goal" and pos.equipped == "Hammer" for pos in advanced_result.positions)


def test_issue1090_one_way_reverse_short_does_not_qualify_forward_route() -> None:
    vanilla = SourcePolicy({"mode": 0})
    detour_graph = TraversalGraph(
        nodes=(
            Node("src", 401),
            Node("central", 900),
            Node("hop1", 402),
            Node("hop2", 403),
            Node("obstacle", 400),
            Node("goal", 400),
        ),
        routes=(
            Route("obstacle", "src", room_transition=True),  # 1-transition reverse-only door
            Route("src", "central", room_transition=True),
            Route("central", "hop1", room_transition=True),
            Route("hop1", "hop2", room_transition=True),
            Route("hop2", "obstacle", room_transition=True),
            Route("obstacle", "goal", capability="peg"),
        ),
        placements=(Placement(node="src", source_key="BONKERS"),),
        starts=(Position("src"),),
        required_targets=frozenset({"goal"}),
    )
    assert not detour_graph.evaluate(vanilla, frozenset(), False, advanced_logic=False).reaches("goal")
    detour_adv = detour_graph.evaluate(vanilla, frozenset(), False, advanced_logic=True)
    assert detour_adv.reaches("goal")
    assert any(pos.node == "goal" and pos.equipped == "Hammer" for pos in detour_adv.positions)

    unreachable_forward = TraversalGraph(
        nodes=(Node("src", 401), Node("obstacle", 400), Node("goal", 400)),
        routes=(
            Route("obstacle", "src", room_transition=True),
            Route("obstacle", "goal", capability="peg"),
        ),
        placements=(Placement(node="src", source_key="BONKERS"),),
        starts=(Position("src"),),
        required_targets=frozenset({"goal"}),
    )
    for advanced in (False, True):
        assert not unreachable_forward.evaluate(vanilla, frozenset(), False, advanced_logic=advanced).reaches("goal")


@pytest.mark.parametrize("loses_equipment", [False, True])
def test_issue1090_transition_counting_area_intra_room_and_retention(loses_equipment: bool) -> None:
    vanilla = SourcePolicy({"mode": 0})
    graph = TraversalGraph(
        nodes=(
            Node("r141_a", 141),
            Node("r141_b", 141),
            Node("r141_c", 141),
            Node("r501", 501),  # Cross-area room transition (adds 1, not an extra area penalty)
            Node("r701", 701),
            Node("r801_a", 801),
            Node("r801_b", 801),  # Intra-room compartment transition (adds 0)
            Node("goal", 801),
        ),
        routes=(
            Route("r141_a", "r141_b", room_transition=False),
            Route("r141_b", "r141_c", room_transition=False),
            Route("r141_c", "r501", room_transition=True),
            Route("r501", "r701", room_transition=True, loses_equipment=loses_equipment),
            Route("r701", "r801_a", room_transition=True),
            Route("r801_a", "r801_b", room_transition=False),
            Route("r801_b", "goal", capability="peg"),
        ),
        placements=(Placement(node="r141_a", source_key="BONKERS"),),
        starts=(Position("r141_a"),),
        required_targets=frozenset({"goal"}),
    )
    result = graph.evaluate(vanilla, frozenset(), False, advanced_logic=False)
    if loses_equipment:
        assert not result.reaches("goal")
    else:
        assert result.reaches("goal")
        assert {
            pos.carried_room_transitions
            for pos in result.positions if pos.node == "goal" and pos.equipped == "Hammer"
        } == {3}


def test_issue1090_olive_goal2_ufo_audit() -> None:
    row = room_traversal_target("frozen_825_sound_effects")
    local_ufo = room_traversal_graph(row["id"], "ufo_entry", False)
    ufo_policy = SourcePolicy({
        "mode": 1,
        "seed": 0,
        "allowed_abilities": ["UFO"],
        "ability_randomization_no_ability_weight": 0,
    }, include_statues=True)
    assert ufo_policy.grant("MR_FROSTY", lambda _: True).guaranteed == frozenset({"UFO"})
    local_end, = local_ufo.required_targets
    local_res = local_ufo.evaluate(ufo_policy, graph_items(local_ufo) | {"UFO Ability"}, True, advanced_logic=False)
    assert local_res.reaches(local_end)
    assert {
        pos.carried_room_transitions
        for pos in local_res.positions
        if pos.node == local_end and pos.equipped == "UFO"
    } == {0}

    ice_vanilla = SourcePolicy({"mode": 0})
    for statue_witness in ("central_statues", "peppermint290_statues"):
        statue_graph = room_traversal_graph(row["id"], statue_witness, False)
        statue_end, = statue_graph.required_targets
        owned = graph_items(statue_graph) | {"Ice Ability"}
        assert not statue_graph.evaluate(ice_vanilla, owned, True, advanced_logic=False).reaches(statue_end)
        assert statue_graph.evaluate(ice_vanilla, owned, True, advanced_logic=True).reaches(statue_end)


@pytest.mark.parametrize("target_id,local_witness,master_witness", [
    ("metal_141_left_forward", "local", "central_master"),
    ("metal_141_right_forward", "lower_carry", "central_master"),
])
def test_issue1090_newly_capped_metal_targets_enforce_three_transition_limit(
    target_id: str, local_witness: str, master_witness: str,
) -> None:
    row = room_traversal_target(target_id)
    assert row.get("enforce_standard_carry_limit") is True
    assert target_uses_standard_carry_limit(row, advanced=False) is True
    assert target_uses_standard_carry_limit(row, advanced=True) is False

    vanilla = SourcePolicy({"mode": 0})
    for witness, expected_max in ((local_witness, 0), (master_witness, 3)):
        short_graph = room_traversal_graph(target_id, witness, True)
        end, = short_graph.required_targets
        short_owned = graph_items(short_graph) | ({"Burning Ability"} if witness == local_witness else set())
        short_result = short_graph.evaluate(vanilla, short_owned, True, advanced_logic=False)
        assert short_result.reaches(end)
        assert any(
            pos.node == end and pos.carried_room_transitions <= expected_max for pos in short_result.positions
        )

    statues_graph = room_traversal_graph(target_id, "central_statues", True)
    statues_owned = graph_items(statues_graph) | {f"{ability} Ability" for ability in GATEABLE_ENEMY_COPY_ABILITIES}
    statues_end, = statues_graph.required_targets
    assert not statues_graph.evaluate(vanilla, statues_owned, True, advanced_logic=False).reaches(statues_end)
    assert statues_graph.evaluate(vanilla, statues_owned, True, advanced_logic=True).reaches(statues_end)


def test_issue1090_universal_and_mode_scoped_carry_limits() -> None:
    from ..traversal_data import _validate_target

    off = SourcePolicy({"mode": 0})
    shuffle = SourcePolicy({"mode": 1, "seed": 0, "allowed_abilities": ["Beam"]})
    random_mode = SourcePolicy({"mode": 2, "seed": 0, "allowed_abilities": ["Beam"]})

    row = room_traversal_target("metal_707_to_712")
    assert row.get("enforce_standard_carry_limit") is True
    for pol in (None, off, shuffle, random_mode):
        assert target_uses_standard_carry_limit(row, advanced=False, policy=pol) is True
        assert target_uses_standard_carry_limit(row, advanced=True, policy=pol) is False

    for target_id in (
        "bomb_719_room13", "frozen_825_sound_effects", "metal_141_left_reverse",
        "metal_176_goal2_drink", "metal_205_to_209_top", "metal_228_chest",
        "metal_229_left1up", "metal_537_beginning_notes", "metal_557_goal1_tomato",
        "metal_742_lower_to_warp", "metal_742_sparerib",
        "peg_149_35_18", "peg_221_41_12", "peg_401_28_30",
        "peg_510_7_7", "peg_816_26_3", "rope_217_6_5",
        "rope_316_35_5", "rope_553_26_7", "wheel_108_chest",
    ):
        row = room_traversal_target(target_id)
        assert row.get("enforce_standard_carry_limit_modes") == [0]
        assert target_uses_standard_carry_limit(row, advanced=False, policy=off) is True
        assert target_uses_standard_carry_limit(row, advanced=False, policy=shuffle) is False
        assert target_uses_standard_carry_limit(row, advanced=False, policy=random_mode) is False
        assert target_uses_standard_carry_limit(row, advanced=False, policy=None) is False
        assert target_uses_standard_carry_limit(row, advanced=True, policy=off) is False

    base = dict(room_traversal_target("metal_742_sparerib"))
    for bad_modes in ([], [0, 0], [3], ["0"], True):
        with pytest.raises(ValueError, match="enforce_standard_carry_limit_modes"):
            _validate_target({**base, "enforce_standard_carry_limit_modes": bad_modes})
    with pytest.raises(ValueError, match="mutually exclusive"):
        _validate_target({**base, "enforce_standard_carry_limit": True,
                          "enforce_standard_carry_limit_modes": [0]})
