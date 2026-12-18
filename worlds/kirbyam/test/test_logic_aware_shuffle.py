"""Standard shuffle repairs the assignment, not the world seed or grant counts."""
from collections import Counter
import json
from pathlib import Path
import random

import pytest

from .. import KirbyAmWorld
from ..ability_randomization import build_enemy_copy_ability_policy
from ..data import format_entrance_label
from ..enemy_ability_data import ABILITY_SOURCES, ABILITY_NAME_TO_ID
from ..enemy_ability_runtime_patch import (
    MAX_SHUFFLE_SOURCE_SWAPS, SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS,
    build_enemy_copy_runtime_patch_writes, build_enemy_copy_spoiler_rows,
    shuffled_source_grants,
)
from ..logic_aware_shuffle import Assignment, constrain_shuffled_abilities, select_source_assignment
from ..traversal import SourcePolicy
from ..traversal_rules import static_room16_witness
from .support.integration_generation import (
    capture_generated_worlds, generate_archive_from_fixture, load_multidata_from_archive,
)


def base_policy(seed=2, mode=1, weight=0):
    return build_enemy_copy_ability_policy(random.Random(seed), mode, False, False, no_ability_weight=weight)


def counts_by_pool(policy, statues):
    grants = shuffled_source_grants(policy, statues)
    return tuple(Counter(v for k, v in grants.items() if k.startswith("STATUE:") is pool)
                 for pool in (False, True))


def test_compact_exploratory_swaps_keeps_exact_grants_and_frees_repair_headroom():
    raw = base_policy()
    grants = shuffled_source_grants(raw, True)
    initial = Assignment(grants, {key: key for key in grants})
    pairs = []
    for statue in (False, True):
        first, *rest = [key for key in grants if key.startswith("STATUE:") == statue]
        second = next(key for key in rest if grants[key] != grants[first])
        pairs.append((first, second))
    state = initial
    for _ in range((MAX_SHUFFLE_SOURCE_SWAPS - len(pairs)) // 2):
        state = state.swap(*pairs[0]).swap(*pairs[0])
    for pair in pairs:
        state = state.swap(*pair)
    assert len(state.swaps) == MAX_SHUFFLE_SOURCE_SWAPS

    compacted = state.compact_swaps(initial)
    assert len(compacted.swaps) == len(pairs)
    assert compacted.grants == state.grants == shuffled_source_grants(compacted.policy(raw), True)
    assert counts_by_pool(compacted.policy(raw), True) == counts_by_pool(raw, True)


@pytest.mark.parametrize(("weight", "room16"), [(0, True), (100, False)])
def test_repair_preserves_each_pool_and_reconstructs_exact_outputs(weight, room16):
    raw = base_policy(weight=weight)
    plan = constrain_shuffled_abilities(
        raw, include_statues=True, require_all=True, room16=room16, area_keys=False)
    assert plan["seed"] == raw["seed"] and plan[SHUFFLE_SOURCE_SWAPS]
    assert SHUFFLE_POOL_EXCHANGE not in plan
    assert plan == constrain_shuffled_abilities(
        raw, include_statues=True, require_all=True, room16=room16, area_keys=False)
    decoded = json.loads(json.dumps(plan))
    assert counts_by_pool(decoded, True) == counts_by_pool(raw, True)
    assert build_enemy_copy_spoiler_rows(plan, True) == build_enemy_copy_spoiler_rows(decoded, True)
    writes = build_enemy_copy_runtime_patch_writes(decoded, True)
    assert writes == build_enemy_copy_runtime_patch_writes(plan, True)
    for source in ABILITY_SOURCES:
        name = shuffled_source_grants(decoded, True).get(source.key)
        if name is not None:
            assert all(writes[address] == ABILITY_NAME_TO_ID[name] for address in source.addresses)
    if room16:
        assert not static_room16_witness(SourcePolicy(raw, True))
        assert static_room16_witness(SourcePolicy(decoded, True))


def test_no_policy_redraw_even_with_room16_and_whole_catalog():
    raw = base_policy()

    def draw():
        pytest.fail("logic-aware shuffle must not draw a replacement policy seed")
    selected = select_source_assignment(raw, draw, True, require_room16=True, logic_aware_shuffle=True)
    assert selected[SHUFFLE_SOURCE_SWAPS]
    assert selected["seed"] == raw["seed"]


@pytest.mark.parametrize(("mode", "advanced"), [(0, False), (2, False), (1, True)])
def test_new_shuffle_not_run_in_other_modes_or_advanced(monkeypatch, mode, advanced):
    from .. import logic_aware_shuffle

    def forbidden(*args, **kwargs):
        pytest.fail("constraint shuffle used outside Standard Shuffled")
    monkeypatch.setattr(logic_aware_shuffle, "constrain_shuffled_abilities", forbidden)
    raw = base_policy(seed=1, mode=mode)
    selected = select_source_assignment(
        raw, lambda: raw, False, logic_aware_shuffle=True, advanced=advanced, max_attempts=1,
    )
    assert selected is raw
    assert SHUFFLE_SOURCE_SWAPS not in selected


@pytest.mark.parametrize("swaps", [
    [["FOLEY", "NOT_A_SOURCE"]], [["FOLEY", "FOLEY"]],
    [["FOLEY", "STATUE:353900"]], [["STATUE:353900", "STATUE:3538FC"]],
])
def test_invalid_or_disabled_swaps_fail_closed(swaps):
    raw = {**base_policy(), SHUFFLE_SOURCE_SWAPS: swaps}
    with pytest.raises(ValueError, match="shuffle|swap"):
        shuffled_source_grants(raw, include_statues=False)


def test_real_room16_archive_keeps_first_policy_seed(monkeypatch, tmp_path):
    from .. import check_accessibility
    from .support.check_accessibility import audit_local_checks
    import worlds.kirbyam as kirby

    early = kirby.select_source_assignment
    finalize = check_accessibility.validate_all_checks
    base = []
    audited = []

    def choose(initial, factory, include_statues, **options):
        assert options["logic_aware_shuffle"] and not options["advanced"]
        base.append(initial)

        def fail():
            pytest.fail("production attempted to redraw a whole source policy")
        return early(initial, fail, include_statues, **options)

    def verify(world, players):
        audited.append(world)
        return finalize(world, players)

    monkeypatch.setattr(kirby, "select_source_assignment", choose)
    monkeypatch.setattr(check_accessibility, "validate_all_checks", verify)
    fixture = Path(__file__).parent / "data" / "fuzz_room16_source_budget_202.yaml"
    archive = generate_archive_from_fixture(fixture, tmp_path, seed=587276755)
    slot_policy = load_multidata_from_archive(archive)["slot_data"][1]["enemy_copy_ability_policy"]
    assert slot_policy["seed"] == base[0]["seed"]
    assert slot_policy[SHUFFLE_SOURCE_SWAPS]
    assert counts_by_pool(slot_policy, True) == counts_by_pool(base[0], True)
    check = audit_local_checks(audited[0], 1)
    assert check.unfilled == check.inventory_unreachable == check.progression_unreachable == ()
    assert audited[0].worlds[1].game == KirbyAmWorld.game


def test_missing_burning_can_be_reserved_only_in_exact_statue_profile():
    from ..enemy_ability_runtime_patch import SHUFFLE_STATUE_RESERVATIONS

    raw = {**base_policy(weight=100), "seed": 907056349273356545}
    before = shuffled_source_grants(raw, True)
    assert "Burning" not in {grant for key, grant in before.items() if key.startswith("STATUE:")}
    selected = constrain_shuffled_abilities(
        raw, include_statues=True, require_all=True, room16=False, area_keys=True)
    reserves = selected[SHUFFLE_STATUE_RESERVATIONS]
    assert "Burning" in reserves.values()
    assert selected["seed"] == raw["seed"]
    roster_with_reserved_grants = {**raw, SHUFFLE_STATUE_RESERVATIONS: reserves}
    assert counts_by_pool(selected, True) == counts_by_pool(roster_with_reserved_grants, True)
    assert counts_by_pool(selected, True)[0] == counts_by_pool(raw, True)[0]
    assert len(shuffled_source_grants(selected, True)) == len(before)
    with pytest.raises(ValueError, match="reservation"):
        build_enemy_copy_runtime_patch_writes(
            {**selected, "ability_randomization_no_ability_weight": 99}, include_statues=True)


def test_advanced_high_weight_shuffle_never_sets_statue_reservations():
    from ..enemy_ability_runtime_patch import SHUFFLE_STATUE_RESERVATIONS
    from .test_mini_traversal import make_world

    world = make_world(1, False, advanced_logic=1, ability_randomization_statues=1,
                       ability_randomization_no_ability_weight=100)
    assert SHUFFLE_STATUE_RESERVATIONS not in world._enemy_copy_ability_policy
    assert SHUFFLE_SOURCE_SWAPS not in world._enemy_copy_ability_policy


@pytest.mark.parametrize("seed,weight,passive,keys", [
    (4142342124837059238, 29, True, True),
    (4794201909486144105, 50, False, False),
])
def test_short_cabbage_sources_repair_earlier_hosted_peg_rosters(
    seed: int, weight: int, passive: bool, keys: bool,
) -> None:
    from ..logic_aware_shuffle import _constraints, proven_roster_shortage

    raw = build_enemy_copy_ability_policy(
        random.Random(0), 1, False, False, include_passive_enemies=passive, no_ability_weight=weight,
    )
    raw["seed"] = seed
    initial = SourcePolicy(raw, include_statues=True)
    settings = dict(include_statues=True, require_all=True, room16=True, area_keys=keys)
    assert proven_roster_shortage(raw, **settings) is None
    repaired = SourcePolicy(constrain_shuffled_abilities(raw, **settings), include_statues=True)
    assert all(rule.accepts(repaired) for rule in _constraints(initial, True, True, keys))


@pytest.mark.parametrize("second_key,capacity,bypass,conflict", [
    ("BATAFIRE", 1, False, True),
    ("BATAFIRE", 2, False, False),
    ("FLAMER", 1, False, False),
    ("BATAFIRE", 1, True, False),
])
def test_capacity_certificate_needs_disjoint_families_and_no_alternative(
    second_key: str, capacity: int, bypass: bool, conflict: bool,
) -> None:
    from ..logic_aware_shuffle import _graph_constraint, _shared_roster_cut
    from ..traversal import Node, Placement, Position, Route, TraversalGraph

    def graph(key: str, bypass: bool = False) -> TraversalGraph:
        required = Route("start", "end", capability="metal",
                         allowed_abilities=frozenset({"Burning"}))
        return TraversalGraph(
            (Node("start", 141), Node("end", 141)),
            (required, Route("start", "end")) if bypass else (required,),
            (Placement(node="start", source_key=key, identity=key),),
            (Position("start"),), frozenset({"end"}),
        )

    movable = {"FLAMER": "Burning", "BATAFIRE": "Burning" if capacity == 2 else "Sword"}
    pools = {False: set(movable.values()), True: set()}
    constraints = (_graph_constraint("a", (graph("FLAMER"),)),
                   _graph_constraint("b", (graph(second_key, bypass),)))
    got = _shared_roster_cut(constraints, SourcePolicy({"mode": 0}), movable, pools)
    if conflict:
        assert got == {"ability": "Burning", "pool": "enemy", "available": 1,
                       "targets": {"a": ["FLAMER"], "b": ["BATAFIRE"]}}
    else:
        assert got is None


def _omit_gsheet_playtest_routes(monkeypatch):
    """Replay historical fuzzer controls without the later #1058/#1043/#1112 playtest routes."""
    from copy import deepcopy
    from .support.gsheet_playtest_history import _ADDED_ADVANCED, _ADDED_GRAPHS, _RESTORED_TARGET_FIELDS
    from .. import traversal_rules
    from ..traversal_data import room_traversal_targets
    from ..traversal_rules import extra_traversal_targets

    added_permission_routes = {
        "mustard_map_ice", "mustard_map_fighter_1hp", "olive_goal_2_fighter_1hp",
        "olive_goal_2_crash",
        "fuse_323_crash_cannon", "fuse_502_crash_cannon", "fuse_827_crash_cannon",
        "rainbow_1_41_left_missile", "rainbow_1_41_left_ufo",
        "rainbow_1_41_right_missile", "rainbow_1_41_right_ufo", "rainbow_1_41_right_throw",
        "moonlight_2_04_doo_ufo", "moonlight_2_15_flamer_missile", "moonlight_2_15_flamer_ufo",
        "rainbow_goal_1_missile", "rainbow_goal_1_ufo", "rainbow_goal_1_throw",
        "rainbow_goal_2_batafire_missile", "rainbow_goal_2_batafire_ufo",
        "peppermint_7_07_bonkers_missile",
        "peppermint_7_09_bonkers_missile", "peppermint_7_09_bonkers_ufo",
        "peppermint_7_10_bonkers_missile", "peppermint_7_10_bonkers_ufo",
    }
    orig_routes, orig_items = traversal_rules._progression_permissions()
    filtered_routes = {k: v for k, v in orig_routes.items() if k not in added_permission_routes}
    filtered_items = {
        code: tuple(n for n in names if n not in added_permission_routes
                    and not (code in {3860102, 3860114} and n == "carrot_5_13_local_source"))
        for code, names in orig_items.items()
    }
    monkeypatch.setattr(traversal_rules, "_progression_permissions", lambda: (filtered_routes, filtered_items))

    for row in (*extra_traversal_targets(), *room_traversal_targets("peg")):
        target = row["id"]
        for witness in _ADDED_GRAPHS.get(target, ()):
            if witness in row["graphs"]:
                monkeypatch.delitem(row["graphs"], witness)
        if target in _ADDED_ADVANCED:
            adv = row.get("advanced_graphs", [])
            expected_adv = _ADDED_ADVANCED[target]
            if adv[-len(expected_adv):] == expected_adv:
                remaining = adv[: len(adv) - len(expected_adv)]
                if remaining:
                    monkeypatch.setitem(row, "advanced_graphs", remaining)
                else:
                    monkeypatch.delitem(row, "advanced_graphs")
        for field, value in _RESTORED_TARGET_FIELDS.get(target, {}).items():
            if field not in row:
                monkeypatch.setitem(row, field, deepcopy(value))


def _omit_short_flamer_557(monkeypatch):
    """Replay older route discoveries without the later fixed Flamer alternative."""
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_557_goal1_tomato")
    monkeypatch.delitem(row["graphs"], "short_first_flamer_burning")


def _omit_short_sparky_557(monkeypatch):
    """Restore the prior Goal 1 route family for the relevant archive controls."""
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_557_goal1_tomato")
    monkeypatch.delitem(row["graphs"], "short_sparky_burning")


def _omit_short_rocky_557(monkeypatch):
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_557_goal1_tomato")
    monkeypatch.delitem(row["graphs"], "short_first_rocky_hammer")


def test_hosted_fuzz_210_proves_historical_joint_enemy_roster_shortage(tmp_path, caplog, monkeypatch):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError, ROSTER_EVIDENCE, proven_roster_shortage
    from ..traversal_data import room_traversal_targets

    _omit_short_sparky_557(monkeypatch)
    _omit_short_rocky_557(monkeypatch)

    top = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_205_to_209_top")
    _omit_ufo_witness(monkeypatch, top, "short_fixed_bonkers_ufo", "peppermint_7_07_bonkers_ufo")
    spray = next(row for row in room_traversal_targets("peg") if row["id"] == "peg_221_41_12")
    monkeypatch.delitem(spray["graphs"], "short_ordinary_ufo_stone")
    # The frozen cut predates both Hammer lanes to Candy Sound Player.
    # Leave those witnesses in place for the current recovery replay below.
    candy = next(row for row in room_traversal_targets("peg") if row["id"] == "peg_401_28_30")
    monkeypatch.delitem(candy["graphs"], "hub_490_east_hammer")
    monkeypatch.delitem(candy["graphs"], "lower_401_fixed_cupie_hammer")
    caplog.set_level("INFO", logger=KirbyAmWorld.game)
    fixture = Path(__file__).parent / "data" / "fuzz_shuffle_roster_210.yaml"
    with pytest.raises(KirbyAmShuffleRosterError):
        generate_archive_from_fixture(fixture, tmp_path, seed=591143686)
    assert not list(tmp_path.glob("*.zip"))

    records = [record.message for record in caplog.records if record.message.startswith(ROSTER_EVIDENCE)]
    assert len(records) == 1
    proof = json.loads(records[0][len(ROSTER_EVIDENCE):])
    raw = proof["source_policy"]
    assert raw["seed"] == 412849140287264548
    assert proof["shortage"] == {
        "abilities": ["Hammer", "Smash", "Stone"],
        "pool": "enemy",
        "available": 3,
        "targets": {
            "metal_205_to_209_top": ["BONKERS"],
            "metal_557_goal1_tomato": ["MASTER_HAND"],
            "peg_221_41_12": ["GIANT_ROCKY"],
            "peg_401_28_30": ["ROCKY"],
        },
    }
    assert proof["shortage"] == proven_roster_shortage(
        raw, include_statues=True, require_all=True, room16=True, area_keys=False)


def test_hosted_fuzz_210_recovers_from_independent_short_sparky(tmp_path, monkeypatch):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from ..traversal_data import has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    worlds = capture_generated_worlds(monkeypatch)
    fixture = Path(__file__).parent / "data" / "fuzz_shuffle_roster_210.yaml"
    archive = generate_archive_from_fixture(fixture, tmp_path, seed=591143686)
    original, = worlds
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    targets = frozenset(decoded["locations"][1])
    assert len(targets) == 395 and 3960581 in targets
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == 412849140287264548 and SHUFFLE_POOL_EXCHANGE not in raw
    original_grants = shuffled_source_grants({k: v for k, v in raw.items() if k != SHUFFLE_SOURCE_SWAPS}, True)
    actual_grants = shuffled_source_grants(raw, True)
    assert actual_grants.keys() == original_grants.keys()
    assert Counter(actual_grants.values()) == Counter(original_grants.values())
    assert actual_grants["SPARKY"] == "Burning" and actual_grants["MASTER_HAND"] == "Laser"
    graph = room_traversal_graph("metal_557_goal1_tomato", "short_sparky_burning")
    for multiworld in (original, tracker):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (targets, True)
        world = multiworld.worlds[1]
        policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert has_graph_access(world, state, graph) and state.has("Burning Ability", 1)
        witness = graph.evaluate(policy, frozenset({"Burning Ability"}), world._ability_gating_enabled(),
                                 advanced_logic=False)
        assert witness.reaches("metal_557_goal1_tomato:chest")


def _omit_local_smash_216(monkeypatch):
    """Keep historical exact assignment proofs separate from the added alternative."""
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_216_chest")
    monkeypatch.delitem(row["graphs"], "peppermint291_local_fixed_smash")
    monkeypatch.delitem(row, "repair_fallback_excludes")


def _omit_east_hammer_707(monkeypatch):
    """Restore only the prior n707 gate for historical before/after replays."""
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_707_to_712")
    monkeypatch.delitem(row["graphs"], "east_statue_hammer")


def _omit_short_batty_707(monkeypatch):
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_707_to_712")
    monkeypatch.delitem(row["graphs"], "short_upper_batty_smash")


def _omit_later_local_537(monkeypatch):
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_537_beginning_notes")
    monkeypatch.delitem(row["graphs"], "local_fixed_sparky_stone")
    monkeypatch.delitem(row["graphs"], "local_fixed_cookin_smash")
    monkeypatch.delitem(row["graphs"], "local_fixed_sparky_ufo")


def _omit_later_frosty_708(monkeypatch):
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_708_743_main")
    _omit_permission_witness(monkeypatch, row, "short_frosty_missile",
                             "moonlight_2_01_frosty_missile", "ABILITY_UNLOCK_MISSILE")


def test_hosted_fuzz_63_proves_four_independent_missile_demands(tmp_path, caplog, monkeypatch):
    _omit_gsheet_playtest_routes(monkeypatch)
    from .. import logic_aware_shuffle
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError, ROSTER_EVIDENCE, proven_roster_shortage
    _omit_east_hammer_707(monkeypatch)
    _omit_short_batty_707(monkeypatch)
    _omit_local_smash_216(monkeypatch)
    _omit_fixed_ufo_216(monkeypatch)
    _omit_fixed_foley_216(monkeypatch)
    _omit_later_local_537(monkeypatch)
    _omit_later_frosty_708(monkeypatch)
    monkeypatch.setattr(logic_aware_shuffle, "_pool_exchange_candidates", lambda *_, **__: ())

    caplog.set_level("INFO", logger=KirbyAmWorld.game)
    fixture = Path(__file__).parent / "data" / "fuzz_shuffle_roster_63.yaml"
    with pytest.raises(KirbyAmShuffleRosterError):
        generate_archive_from_fixture(fixture, tmp_path, seed=98094939, player_filename="63-0.yaml")
    assert not list(tmp_path.glob("*.zip"))
    line, = (record.message for record in caplog.records if record.message.startswith(ROSTER_EVIDENCE))
    proof = json.loads(line[len(ROSTER_EVIDENCE):])
    raw = proof["source_policy"]
    assert raw["seed"] == 6888569353697909288
    assert counts_by_pool(raw, True)[0]["Missile"] == 3
    assert proof["shortage"] == {
        "ability": "Missile", "pool": "enemy", "available": 3,
        "targets": {
            "metal_216_chest": ["SIR_KIBBLE"],
            "metal_537_beginning_notes": ["BOMBAR"],
            "metal_707_to_712": ["WADDLE_DOO"],
            "metal_708_743_main": ["GOLEM"],
        },
    }
    assert proof["shortage"] == proven_roster_shortage(
        raw, include_statues=True, require_all=True, room16=False, area_keys=False)


@pytest.mark.parametrize("enforce_carry_limit", (False, True))
def test_hosted_fuzz_63_repaired_with_one_exchange(tmp_path, monkeypatch, enforce_carry_limit):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_east_hammer_707(monkeypatch)
    _omit_short_batty_707(monkeypatch)
    _omit_local_smash_216(monkeypatch)
    _omit_fixed_ufo_216(monkeypatch)
    _omit_fixed_foley_216(monkeypatch)
    _omit_later_local_537(monkeypatch)
    _omit_later_frosty_708(monkeypatch)
    import Main

    from ..traversal_data import room_traversal_targets
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    originals = []
    generate = Main.main

    def capture(*args, **kwargs):
        originals.append(generate(*args, **kwargs))

    monkeypatch.setattr(Main, "main", capture)
    # The verified two-crossing Bombar route must suffice even without the
    # currently grandfathered six-crossing Stone alternative.
    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_537_beginning_notes")
    if enforce_carry_limit:
        monkeypatch.setitem(row, "enforce_standard_carry_limit", True)
    fixture = Path(__file__).parent / "data" / "fuzz_shuffle_roster_63.yaml"
    archive = generate_archive_from_fixture(fixture, tmp_path, seed=98094939, player_filename="63-0.yaml")
    original, = originals
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    assert _swept_state(tracker)[1:] == _swept_state(original)[1:] == (frozenset(decoded["locations"][1]), True)
    assert len(decoded["locations"][1]) == 140

    policy = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    enemy, statue = policy[SHUFFLE_POOL_EXCHANGE]
    raw = {k: v for k, v in policy.items() if k not in (SHUFFLE_SOURCE_SWAPS, SHUFFLE_POOL_EXCHANGE)}
    before = shuffled_source_grants(raw, True)
    after = shuffled_source_grants(json.loads(json.dumps(policy)), True)
    assert policy["seed"] == 6888569353697909288
    assert before[statue] == "Missile"
    assert before[enemy] not in ("Normal", "Mini", "Missile")
    assert before.keys() == after.keys()
    assert Counter(before.values()) == Counter(after.values())
    assert counts_by_pool(policy, True)[0]["Missile"] == 4
    missile_enemies = {key for key, value in after.items() if value == "Missile" and not key.startswith("STATUE:")}
    if enforce_carry_limit:
        assert missile_enemies == {"SIR_KIBBLE", "BOMBAR", "WADDLE_DOO", "GOLEM"}
    writes = build_enemy_copy_runtime_patch_writes(policy, True)
    assert writes[int(statue.split(":")[1], 16)] == ABILITY_NAME_TO_ID[after[statue]]
    for source in ABILITY_SOURCES:
        if source.key in missile_enemies:
            assert all(writes[address] == ABILITY_NAME_TO_ID["Missile"] for address in source.addresses)
    assert build_enemy_copy_spoiler_rows(policy, True) == build_enemy_copy_spoiler_rows(
        json.loads(json.dumps(policy)), True)

    bare_plan = {**raw, SHUFFLE_POOL_EXCHANGE: (enemy, statue)}
    normal = next(key for key, grant in before.items() if grant == "Normal")
    for invalid, statues in (
        (bare_plan, False), ({**bare_plan, "mode": 2}, True),
        ({**bare_plan, SHUFFLE_POOL_EXCHANGE: (statue, enemy)}, True),
        ({**bare_plan, SHUFFLE_POOL_EXCHANGE: (enemy, enemy)}, True),
        ({**bare_plan, SHUFFLE_POOL_EXCHANGE: (normal, statue)}, True),
        ({**bare_plan, SHUFFLE_POOL_EXCHANGE: ("MINNY", statue)}, True),
    ):
        for inspect in (build_enemy_copy_runtime_patch_writes, build_enemy_copy_spoiler_rows):
            with pytest.raises(ValueError, match="exchange"):
                inspect(invalid, statues)


def test_latest_catalog_archived_fuzz_63_preserves_complete_archive(tmp_path, monkeypatch):
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    worlds = capture_generated_worlds(monkeypatch)
    fixture = Path(__file__).parent / "data" / "fuzz_shuffle_roster_63.yaml"
    archive = generate_archive_from_fixture(fixture, tmp_path, seed=98094939, player_filename="63-0.yaml")
    original, = worlds
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    checks = frozenset(decoded["locations"][1])
    assert len(checks) == 140 and {3960514, 3960572} <= checks
    assert _swept_state(tracker)[1:] == _swept_state(original)[1:] == (checks, True)
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == 6888569353697909288 and SHUFFLE_POOL_EXCHANGE not in raw
    before = shuffled_source_grants({k: v for k, v in raw.items() if k != SHUFFLE_SOURCE_SWAPS}, True)
    assert Counter(shuffled_source_grants(raw, True).values()) == Counter(before.values())


def test_room16_shuffle_can_trade_unused_single_copy_enemy_grant(monkeypatch):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_local_smash_216(monkeypatch)
    # Seed 453082770, case 319 in the expanded 2,000-seed solo run.
    raw = {**base_policy(weight=34), "seed": 12982040749460247816}
    from ..logic_aware_shuffle import _constraints, _pool_exchange_candidates, proven_roster_shortage

    settings = dict(include_statues=True, require_all=True, room16=True, area_keys=True)
    initial = shuffled_source_grants(raw, True)
    proof = proven_roster_shortage(raw, **settings)
    assert proof is not None and proof["ability"] == "Missile"
    degree = Counter(key for c in _constraints(SourcePolicy(raw, True), True, True, True)
                     for key in c.source_keys)
    candidates = _pool_exchange_candidates(proof, initial, degree)
    assert ("METAL_GUARDIAN", "STATUE:35390D") in candidates
    for enemy, statue in candidates:
        assert degree[enemy] == 0 or counts_by_pool(raw, True)[0][initial[enemy]] > 1
        assert initial[statue] == "Missile"
    selected = constrain_shuffled_abilities(raw, **settings)
    assert selected[SHUFFLE_POOL_EXCHANGE] in candidates
    assert selected[SHUFFLE_POOL_EXCHANGE][1] == "STATUE:35390D"
    assert Counter(shuffled_source_grants(selected, True).values()) == Counter(initial.values())
    assert static_room16_witness(SourcePolicy(selected, True))


@pytest.fixture
def shuffle_roster_replay(tmp_path, monkeypatch):
    import settings
    import Utils
    import yaml

    monkeypatch.setattr(settings, "skip_autosave", True)
    monkeypatch.setattr(settings, "no_gui", True)
    monkeypatch.setattr(Utils, "init_logging", lambda *args, **kwargs: None)
    fixtures = Path(__file__).with_name("data") / "shuffle_roster_replays.yaml"
    replays = yaml.safe_load(fixtures.read_text(encoding="utf-8"))

    def load(case):
        replay = replays[str(case)]
        player = tmp_path / f"{case}-0.yaml"
        player.write_text(yaml.safe_dump(replay["player_yaml"], sort_keys=False), encoding="utf-8")
        return player, replay

    return load


@pytest.mark.parametrize("case", (201, 319, 487, 493, 736, 832, 998, 1050, 1162, 1657, 1665))
def test_expanded_fuzz_repairs_archive_and_tracker(tmp_path, monkeypatch, caplog, shuffle_roster_replay, case):
    _omit_gsheet_playtest_routes(monkeypatch)
    import Main

    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    originals = []
    generate = Main.main

    def capture(*args, **kwargs):
        originals.append(generate(*args, **kwargs))

    monkeypatch.setattr(Main, "main", capture)
    player, replay = shuffle_roster_replay(case)
    if replay.get("closest_repair"):
        caplog.set_level("INFO", logger=KirbyAmWorld.game)
    archive = generate_archive_from_fixture(player, tmp_path, seed=replay["seed"], player_filename=player.name)
    original, = originals
    decoded = load_multidata_from_archive(archive)
    locations = frozenset(decoded["locations"][1])
    assert len(locations) == replay["checks"]
    tracker = _rebuild_filled_archive(decoded, original)
    assert _swept_state(tracker)[1:] == _swept_state(original)[1:] == (locations, True)
    policy = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert policy["seed"] == replay["policy_seed"]
    exchange = policy.get(SHUFFLE_POOL_EXCHANGE)
    if replay.get("require_exchange"):
        assert exchange is not None and list(exchange) == replay["exchange"]
    if replay["exchange"] is None:
        assert exchange is None  # Native routes in these cases never required a trade.
    if exchange is not None:
        donor, statue = exchange
        assert not donor.startswith("STATUE:") and statue.startswith("STATUE:")
    # Newly verified alternatives can remove or change a formerly needed
    # trade; the archive and unchanged combined roster remain the contract.
    raw = {k: v for k, v in policy.items() if k not in (SHUFFLE_SOURCE_SWAPS, SHUFFLE_POOL_EXCHANGE)}
    before, after = shuffled_source_grants(raw, True), shuffled_source_grants(policy, True)
    assert Counter(before.values()) == Counter(after.values())
    assert counts_by_pool(raw, True)[0]["Normal"] == counts_by_pool(policy, True)[0]["Normal"]

    if exchange is None:
        assert counts_by_pool(raw, True) == counts_by_pool(policy, True)
    elif replay.get("require_exchange"):
        # Exactly one new statue grant, never more abilities overall.
        _, before_statues = counts_by_pool(raw, True)
        _, after_statues = counts_by_pool(policy, True)
        assert sum((after_statues - before_statues).values()) == 1
        assert sum((before_statues - after_statues).values()) == 1
        assert after_statues[before[donor]] == 1 and before_statues[before[donor]] == 0
    if replay.get("closest_repair"):
        assert "recovered the closest assignment" in caplog.text


def test_expanded_fuzz_493_historical_east_hammer_707(tmp_path, monkeypatch, caplog, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    import Main

    from ..logic_aware_shuffle import KirbyAmShuffleRosterError, ROSTER_EVIDENCE
    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    caplog.set_level("INFO", logger=KirbyAmWorld.game)
    # The new independent Batty route is covered in current catalog replay
    # above. Reproduce the historic before/after proof of the Hammer route.
    _omit_short_batty_707(monkeypatch)
    _omit_fixed_foley_216(monkeypatch)
    player, replay = shuffle_roster_replay(493)
    _omit_local_smash_216(monkeypatch)  # Isolate the independently verified Hammer route.
    _omit_fixed_ufo_216(monkeypatch)
    baseline = tmp_path / "without_hammer_route"
    with monkeypatch.context() as control:
        _omit_east_hammer_707(control)
        with pytest.raises(KirbyAmShuffleRosterError) as rejected:
            generate_archive_from_fixture(player, baseline, seed=replay["seed"], player_filename=player.name)
    assert not list(baseline.glob("*.zip"))
    line, = (record.message for record in caplog.records if record.message.startswith(ROSTER_EVIDENCE))
    proof = json.loads(line[len(ROSTER_EVIDENCE):])
    raw = proof["source_policy"]
    assert raw["seed"] == replay["policy_seed"]
    assert proof["shortage"]["ability"] == "Missile"
    assert proof["shortage"]["available"] == 1

    grants = shuffled_source_grants(raw, True)
    assert Counter(grants.values())["Missile"] == 2
    kind, evidence = rejected.value._kirby_source_planning
    assert kind == "reviewed_roster_shortage"
    audit = evidence["exchange_audit"]
    assert audit["proven_short"] == audit["eligible"] == 31
    assert audit["unsearched_viable"] == 0 and audit["attempts"] == []
    assert audit["post_exchange_cuts"]
    for row in audit["post_exchange_cuts"]:
        assert row["statue_grant_moved"] == "Missile"
        assert row["shortage"] == {
            "ability": "Missile",
            "pool": "enemy",
            "available": 2,
            "targets": {
                "metal_216_chest": ["SIR_KIBBLE"],
                "metal_707_to_712": ["WADDLE_DOO"],
                "metal_708_743_main": ["GOLEM"],
            },
        }

    # The same archived input now fills, with no Missile on the old n707
    # feeder, and the only moved Missile comes from an existing statue grant.
    originals = []
    generate = Main.main

    def capture(*args, **kwargs):
        originals.append(generate(*args, **kwargs))

    monkeypatch.setattr(Main, "main", capture)
    archive = generate_archive_from_fixture(
        player, tmp_path / "with_hammer_route", seed=replay["seed"], player_filename=player.name)
    decoded = load_multidata_from_archive(archive)
    original, = originals
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert len(locations) == 140
    policy = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert policy["seed"] == replay["policy_seed"]
    assert policy[SHUFFLE_POOL_EXCHANGE][1] == "STATUE:353903"
    before, after = shuffled_source_grants(raw, True), shuffled_source_grants(policy, True)
    assert before.keys() == after.keys() and Counter(before.values()) == Counter(after.values())
    assert counts_by_pool(raw, True)[0]["Normal"] == counts_by_pool(policy, True)[0]["Normal"]
    assert after["STATUE:353901"] == "Hammer"
    assert after["WADDLE_DOO"] == "Normal"
    assert after["SIR_KIBBLE"] == after["GOLEM"] == "Missile"

    graph = room_traversal_graph("metal_707_to_712", "east_statue_hammer", True)
    for world in (original, tracker):
        state, checks, goal = _swept_state(world)
        assert (checks, goal) == (locations, True)
        kirby = world.worlds[1]
        assert has_graph_access(kirby, state, graph)
        owned = frozenset(item for item in graph_items(graph) if state.has(item, 1))
        assert owned == {"Moonlight Mansion - Hub Connection", "Moonlight Mansion - Area Key"}
        assert graph.evaluate(SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy),
                              owned, False, advanced_logic=False).reaches(next(iter(graph.required_targets)))
        # Source access must not be derived from the very entrance repaired.
        name = format_entrance_label(
            "REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL",
            "REGION_MOONLIGHT_MANSION/ROOM_2_13",
        )
        with monkeypatch.context() as no_destination:
            no_destination.setattr(world.get_entrance(name, 1), "access_rule", lambda _: False)
            pre_target, _, _ = _swept_state(world)
            assert has_graph_access(kirby, pre_target, graph)
            assert all(pre_target.has(item, 1) for item in owned)


def test_unresolved_post_exchange_search_is_not_certified_as_a_shortage(
    tmp_path, monkeypatch, caplog, shuffle_roster_replay,
):
    _omit_gsheet_playtest_routes(monkeypatch)
    from .. import logic_aware_shuffle

    # Force the preferred trade list and the extra search budget to miss the
    # feasible exchanges for this real profile. The original cut is still
    # valid, but must not be used to assert that reviewed repair is impossible.
    _omit_local_smash_216(monkeypatch)
    _omit_fixed_foley_216(monkeypatch)
    exchanges = logic_aware_shuffle._pool_exchange_candidates
    monkeypatch.setattr(logic_aware_shuffle, "_pool_exchange_candidates",
                        lambda *args, bounded=True: () if bounded else exchanges(*args, bounded=False))
    monkeypatch.setattr(logic_aware_shuffle, "_MAX_ADDITIONAL_FEASIBLE_EXCHANGES", 0)
    caplog.set_level("INFO", logger=KirbyAmWorld.game)
    player, replay = shuffle_roster_replay(832)
    with pytest.raises(ValueError, match="bounded assignment search") as unresolved:
        generate_archive_from_fixture(player, tmp_path, seed=replay["seed"], player_filename=player.name)
    assert not isinstance(unresolved.value, logic_aware_shuffle.KirbyAmShuffleRosterError)
    assert not any(record.message.startswith(logic_aware_shuffle.ROSTER_EVIDENCE) for record in caplog.records)
    assert not list(tmp_path.glob("*.zip"))
    kind, evidence = unresolved.value._kirby_source_planning
    assert kind == "source_search_exhausted"
    audit = evidence["exchange_audit"]
    assert 0 < audit["unsearched_viable"] <= audit["eligible"]
    assert audit["proven_short"] + audit["unsearched_viable"] == audit["eligible"]
    assert audit["attempts"] == []


def test_full_catalog_gets_first_pass_and_validates_a_fallback_repair(monkeypatch, tmp_path, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from .. import logic_aware_shuffle

    # Case 832 now succeeds on the first search. Restore the prior route
    # catalog to keep exercising the literal, historically used fallback.
    _omit_short_sparky_557(monkeypatch)
    _omit_short_rocky_557(monkeypatch)
    _omit_fixed_foley_216(monkeypatch)
    searched = []
    solver = logic_aware_shuffle._constrain_shuffled_abilities

    def track(raw, *, fallback=False, **settings):
        searched.append(fallback)
        return solver(raw, fallback=fallback, **settings)

    monkeypatch.setattr(logic_aware_shuffle, "_constrain_shuffled_abilities", track)
    player, replay = shuffle_roster_replay(832)
    archive = generate_archive_from_fixture(player, tmp_path, seed=replay["seed"], player_filename=player.name)
    assert searched == [False, True]
    assert len(load_multidata_from_archive(archive)["locations"][1]) == 395


def test_expanded_fuzz_1418_recovers_with_short_throw_from_independent_175(
        tmp_path, monkeypatch, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from ..data import data
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError
    from ..traversal_data import has_graph_access, room_traversal_graph, room_traversal_targets
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    import Main

    archive_input, replay = shuffle_roster_replay(1418)
    originals = []
    run = Main.main

    def capture(*args, **kwargs):
        originals.append(run(*args, **kwargs))

    monkeypatch.setattr(Main, "main", capture)
    archive = generate_archive_from_fixture(archive_input, tmp_path, seed=replay["seed"],
                                            player_filename=archive_input.name)
    original, = originals
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    expected = frozenset(decoded["locations"][1])
    assert len(expected) == replay["checks"] and 3960583 in expected
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == replay["policy_seed"]
    enemy, statue = raw[SHUFFLE_POOL_EXCHANGE]
    assert statue == replay["exchange"][1] and not enemy.startswith("STATUE:")
    original_grants = shuffled_source_grants({k: v for k, v in raw.items()
                                              if k not in (SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS)}, True)
    grants = shuffled_source_grants(raw, True)
    assert grants.keys() == original_grants.keys() and Counter(grants.values()) == Counter(original_grants.values())
    assert grants["GIANT_ROCKY"] == "Throw" and grants["BATAFIRE"] == "Parasol"
    target_id = "metal_176_goal2_drink"
    graph = room_traversal_graph(target_id, "short_giant_rocky_throw", True)
    for multiworld in (original, tracker):
        kirby = multiworld.worlds[1]
        filled, checks, goal = _swept_state(multiworld)
        assert (checks, goal) == (expected, True)
        assert not kirby._ability_gating_enabled() and not filled.has("Throw Ability", 1)
        assert has_graph_access(kirby, filled, graph)
        policy = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert graph.evaluate(policy, frozenset(), False,
                              advanced_logic=False).reaches("metal_176_goal2_drink:chest")
        with monkeypatch.context() as cut:
            label = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_GOAL_2_OBJECT_01"].label
            cut.setattr(multiworld.get_location(label, 1), "access_rule", lambda _: False)
            separate, filtered, _ = _swept_state(multiworld)
            assert has_graph_access(kirby, separate, graph) and 3960583 not in filtered

    row = next(r for r in room_traversal_targets("metal") if r["id"] == target_id)
    with monkeypatch.context() as omitted:
        _omit_fixed_ufo_216(omitted)
        omitted.delitem(row["graphs"], "short_giant_rocky_throw")
        with pytest.raises(ValueError, match="bounded assignment search") as refusal:
            generate_archive_from_fixture(archive_input, tmp_path / "without_throw", seed=replay["seed"],
                                          player_filename=archive_input.name)
        assert not isinstance(refusal.value, KirbyAmShuffleRosterError)


def test_archived_fuzz_2_recovers_with_the_fixed_olive_map_route(
        tmp_path, monkeypatch, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError
    from ..traversal_data import has_graph_access, room_traversal_graph, room_traversal_targets
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    player, replay = shuffle_roster_replay(2)
    rows = {row["id"]: row for kind in ("metal", "peg") for row in room_traversal_targets(kind)}
    witnesses = {
        "metal_205_to_209_top": "short_fixed_bonkers_ufo",
        "metal_216_chest": "peppermint291_short_fixed_foley_hammer",
        "peg_221_41_12": "short_ordinary_ufo_stone",
        "peg_513_4_7": "local_fixed_foley_hammer",
        "peg_204_62_4": "short_local_cookin_smash",
        "peg_605_12_24": "short_lower_foley_hammer",
        "metal_537_beginning_notes": "local_fixed_cookin_smash",
        "metal_708_743_main": "short_frosty_missile",
        "peg_527_56_16": "short_upper_foley_hammer",
        "peg_527_18_13": "short_upper_foley_hammer",
        "peg_816_26_3": "local_bonkers_ufo_bomb",
    }
    goal1 = "metal_557_goal1_tomato"
    olive_map = "peg_816_26_3"

    def omit(patch, target):
        graph = witnesses[target]
        if target == "metal_205_to_209_top":
            _omit_ufo_witness(patch, rows[target], graph, "peppermint_7_07_bonkers_ufo")
        elif target == "metal_708_743_main":
            _omit_later_frosty_708(patch)
        else:
            patch.delitem(rows[target]["graphs"], graph)

    def generate(directory):
        return generate_archive_from_fixture(
            player, tmp_path / directory, seed=replay["seed"], player_filename=player.name,
        )

    with monkeypatch.context() as historical:
        historical.delitem(rows["peg_510_7_7"]["graphs"], "short_sparky_burning")
        _omit_short_rocky_557(historical)
        historical.delitem(rows[goal1]["graphs"], "short_sparky_burning")
        for target in witnesses:
            omit(historical, target)
        with pytest.raises(KirbyAmShuffleRosterError) as cut:
            generate("without_short_routes")
    kind, evidence = cut.value._kirby_source_planning
    assert kind == "reviewed_roster_shortage"
    assert evidence["roster_shortage"] == {
        "abilities": ["Hammer", "Smash", "Stone"], "pool": "enemy", "available": 3,
        "targets": {"metal_205_to_209_top": ["BONKERS"], goal1: ["MASTER_HAND"],
                    "peg_221_41_12": ["GIANT_ROCKY"], "peg_513_4_7": ["FOLEY", "ROCKY"]},
    }

    def unresolved(directory):
        from .. import logic_aware_shuffle

        # This comparison measures the historical route change, not the later
        # trade fallback. The current archive below still uses the real planner.
        with monkeypatch.context() as historic_planner:
            historic_planner.setattr(logic_aware_shuffle, "_missing_statue_exchanges", lambda *a: ())
            with pytest.raises(ValueError, match="bounded assignment search") as failure:
                generate(directory)
        assert not isinstance(failure.value, KirbyAmShuffleRosterError)
        kind, details = failure.value._kirby_source_planning
        assert kind == "source_search_exhausted" and details["candidate_limit_reached"]
        assert details["initial_roster_shortage"] is None
        return set(details["initial_unsatisfied_targets"])

    with monkeypatch.context() as no_olive:
        omit(no_olive, olive_map)
        current_without_olive = unresolved("without_olive_current")
    # Keep the earlier catalog fixed while measuring what adding Olive did.
    with monkeypatch.context() as before_olive:
        before_olive.delitem(rows["peg_510_7_7"]["graphs"], "short_sparky_burning")
        omit(before_olive, olive_map)
        present = unresolved("without_olive_historical")
        assert current_without_olive == present - {"peg_510_7_7"}
        assert len(present) == 11 and olive_map in present
        earlier = witnesses.keys() - {olive_map}
        assert not ({goal1} | earlier) & present
        for target in earlier:
            with monkeypatch.context() as patch:
                omit(patch, target)
                assert unresolved(f"without_olive_and_{target}") == present | {target}
    assert not list(tmp_path.rglob("*.zip"))

    originals = capture_generated_worlds(monkeypatch)
    decoded = load_multidata_from_archive(generate("with_olive"))
    original, = originals
    tracker = _rebuild_filled_archive(decoded, original)
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == replay["policy_seed"]
    before = shuffled_source_grants(
        {k: v for k, v in raw.items() if k not in (SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS)}, True,
    )
    assert Counter(shuffled_source_grants(raw, True).values()) == Counter(before.values())
    assert raw.get(SHUFFLE_SOURCE_SWAPS)
    assert shuffled_source_grants(raw, True)["BONKERS"] == "UFO"
    olive = room_traversal_graph(olive_map, witnesses[olive_map], area_keys=True)
    assert len(decoded["locations"][1]) == 395
    for multiworld in (original, tracker):
        state, checks, goal = _swept_state(multiworld)
        assert (checks, goal) == (frozenset(decoded["locations"][1]), True)
        assert 3960201 in checks
        world = multiworld.worlds[1]
        assert has_graph_access(world, state, olive)
        assert state.has("UFO Ability", 1)
        policy = SourcePolicy.for_world(world, raw)
        assert olive.evaluate(policy, frozenset({"UFO Ability"}), world._ability_gating_enabled(),
                              advanced_logic=False).reaches("olive816:map")


def _omit_ufo_witness(monkeypatch, target, graph, permission_name):
    _omit_permission_witness(monkeypatch, target, graph, permission_name, "ABILITY_UNLOCK_UFO")


def _omit_permission_witness(monkeypatch, target, graph, permission_name, item_key):
    from .. import traversal_rules
    from ..data import data

    routes, permissions = traversal_rules._progression_permissions()
    code = data.item_key_to_id[item_key]

    def earlier_permissions():
        return ({name: rule for name, rule in routes.items() if name != permission_name},
                {**permissions, code: tuple(name for name in permissions[code] if name != permission_name)})

    monkeypatch.setattr(traversal_rules, "_progression_permissions", earlier_permissions)
    monkeypatch.delitem(target["graphs"], graph)


def _omit_fixed_ufo_216(monkeypatch):
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_216_chest")
    _omit_ufo_witness(monkeypatch, row, "peppermint291_east_fixed_ufo", "peppermint_7_19_east_statue_ufo")


def _omit_fixed_foley_216(monkeypatch):
    from ..traversal_data import room_traversal_targets

    row = next(row for row in room_traversal_targets("metal") if row["id"] == "metal_216_chest")
    monkeypatch.delitem(row["graphs"], "peppermint291_short_fixed_foley_hammer")


def test_archived_fuzz_498_recovers_with_verified_east_statue_ufo(
        tmp_path, monkeypatch, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError
    from ..traversal_data import graph_items, has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    player, replay = shuffle_roster_replay(498)
    target_id = "metal_707_to_712"
    shared_families = {"metal_141_left_reverse": ["FLAMER"], "metal_216_chest": ["SIR_KIBBLE"],
                       target_id: ["BATTY", "WADDLE_DOO"]}

    def shortage(selected_dir):
        with pytest.raises(KirbyAmShuffleRosterError) as refusal:
            generate_archive_from_fixture(player, tmp_path / selected_dir, seed=replay["seed"],
                                          player_filename=player.name)
        kind, details = refusal.value._kirby_source_planning
        assert kind == "reviewed_roster_shortage" and details["exchange_audit"]["eligible"] == 0
        return details["roster_shortage"]

    with monkeypatch.context() as prior:
        _omit_fixed_ufo_216(prior)
        _omit_fixed_foley_216(prior)
        assert shortage("without_ufo") == {
            "abilities": ["Burning", "Missile", "Smash"], "pool": "enemy", "available": 3,
            "targets": {**shared_families, "metal_708_743_dead_end": ["GOLEM"]},
        }
        _omit_short_rocky_557(prior)
        assert shortage("after_batty_before_rocky") == {
            "abilities": ["Burning", "Missile", "Smash"], "pool": "enemy", "available": 3,
            "targets": {**shared_families, "metal_557_goal1_tomato": ["MASTER_HAND", "SPARKY"]},
        }
        _omit_short_batty_707(prior)
        assert shortage("before_batty") == {
            "ability": "Missile", "pool": "enemy", "available": 1,
            "targets": {target_id: ["WADDLE_DOO"], "metal_708_743_dead_end": ["GOLEM"]},
        }

    assert not list(tmp_path.rglob("*.zip"))
    worlds = capture_generated_worlds(monkeypatch)
    archive = generate_archive_from_fixture(player, tmp_path / "with_ufo", seed=replay["seed"],
                                            player_filename=player.name)
    original, = worlds
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    checks = frozenset(decoded["locations"][1])
    assert len(checks) == 395 and 3960572 in checks
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == 11356048271808969069 and SHUFFLE_POOL_EXCHANGE not in raw
    assert shuffled_source_grants(raw, True)["STATUE:3538FD"] == "UFO"
    before = shuffled_source_grants({k: v for k, v in raw.items() if k != SHUFFLE_SOURCE_SWAPS}, True)
    assert Counter(shuffled_source_grants(raw, True).values()) == Counter(before.values())
    for multiworld in (original, tracker):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (checks, True)
        world = multiworld.worlds[1]
        graph = room_traversal_graph("metal_216_chest", "peppermint291_east_fixed_ufo",
                                     world._area_keys_enabled())
        owned = frozenset(item for item in graph_items(graph) | {"UFO Ability"} if state.has(item, 1))
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert has_graph_access(world, state, graph)
        result = graph.evaluate(resolver, owned, world._ability_gating_enabled(), advanced_logic=False)
        assert any(p.node in graph.required_targets and p.carried_room_transitions == 3
                   for p in result.positions)


@pytest.mark.parametrize("case", [86, 1837])
def test_short_rocky_hammer_recovers_archived_goal1_shortage(tmp_path, monkeypatch, shuffle_roster_replay, case):
    _omit_gsheet_playtest_routes(monkeypatch)
    _omit_short_flamer_557(monkeypatch)
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError
    from ..traversal_data import has_graph_access, room_traversal_graph
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    player, replay = shuffle_roster_replay(case)
    with monkeypatch.context() as prior:
        _omit_fixed_ufo_216(prior)
        _omit_fixed_foley_216(prior)
        _omit_short_rocky_557(prior)
        with pytest.raises(KirbyAmShuffleRosterError):
            generate_archive_from_fixture(player, tmp_path / "without_rocky", seed=replay["seed"],
                                          player_filename=player.name)

    worlds = capture_generated_worlds(monkeypatch)
    archive = generate_archive_from_fixture(player, tmp_path / "with_rocky", seed=replay["seed"],
                                            player_filename=player.name)
    original, = worlds
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    targets = frozenset(decoded["locations"][1])
    assert len(targets) == replay["checks"] and 3960581 in targets
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == replay["policy_seed"] and SHUFFLE_POOL_EXCHANGE not in raw
    original_grants = shuffled_source_grants({k: v for k, v in raw.items() if k != SHUFFLE_SOURCE_SWAPS}, True)
    actual_grants = shuffled_source_grants(raw, True)
    assert actual_grants.keys() == original_grants.keys()
    assert Counter(actual_grants.values()) == Counter(original_grants.values())
    assert actual_grants["ROCKY"] == "Hammer"
    graph = room_traversal_graph("metal_557_goal1_tomato", "short_first_rocky_hammer")
    for multiworld in (original, tracker):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (targets, True)
        kirby = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert has_graph_access(kirby, state, graph)
        owned = frozenset({"Hammer Ability"}) if state.has("Hammer Ability", 1) else frozenset()
        assert graph.evaluate(resolver, owned, kirby._ability_gating_enabled(),
                              advanced_logic=False).reaches("metal_557_goal1_tomato:chest")


def test_archived_fuzz_463_recovers_with_exact_wheelie_beam(
        tmp_path, monkeypatch, shuffle_roster_replay):
    from ..logic_aware_shuffle import KirbyAmShuffleRosterError
    from ..peg_traversal import short_peg_graphs
    from ..data import SPECIAL_ROUTE_PROFILES
    from ..traversal_data import graph_items, has_graph_access, room_traversal_targets
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    player, replay = shuffle_roster_replay(463)
    target_id = "peg_605_12_24"
    wheel = SPECIAL_ROUTE_PROFILES["short_peg_witnesses"][target_id]["alternatives"][0]
    with monkeypatch.context() as prior:
        # Restore the immediate predecessor; lower Foley was reviewed later and
        # Central Master is now Standard-eligible after hub-to-hub carry exemption.
        radish = next(row for row in room_traversal_targets("peg") if row["id"] == target_id)
        prior.delitem(radish["graphs"], "short_lower_foley_hammer")
        prior.delitem(radish["graphs"], "central_master")
        prior.delitem(wheel, "equipment_alternatives")
        short_peg_graphs.cache_clear()
        try:
            output = tmp_path / "without_beam"
            with pytest.raises(KirbyAmShuffleRosterError) as refusal:
                generate_archive_from_fixture(player, output, seed=replay["seed"], player_filename=player.name)
            kind, evidence = refusal.value._kirby_source_planning
            assert kind == "reviewed_roster_shortage" and evidence["exchange_audit"]["eligible"] == 0
            assert evidence["roster_shortage"] == {
                "target": target_id, "abilities": ["Hammer", "Master", "Smash", "Stone", "Wheel"],
            }
            assert not list(output.glob("*.zip"))
        finally:
            short_peg_graphs.cache_clear()

    originals = capture_generated_worlds(monkeypatch)
    archive = generate_archive_from_fixture(player, tmp_path / "with_beam", seed=replay["seed"],
                                            player_filename=player.name)
    original, = originals
    decoded = load_multidata_from_archive(archive)
    tracker = _rebuild_filled_archive(decoded, original)
    checks = frozenset(decoded["locations"][1])
    assert len(checks) == replay["checks"] and {3960302, 3961206} <= checks
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == replay["policy_seed"] and SHUFFLE_POOL_EXCHANGE not in raw
    before = shuffled_source_grants({k: v for k, v in raw.items() if k != SHUFFLE_SOURCE_SWAPS}, True)
    assert Counter(shuffled_source_grants(raw, True).values()) == Counter(before.values())
    graph, = (graph for graph in short_peg_graphs(target_id, True)
              if graph.required_guaranteed_source == ("WHEELIE", "Beam"))
    for multiworld in (original, tracker):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (checks, True)
        world = multiworld.worlds[1]
        policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert policy.grant("WHEELIE", lambda _: True).guaranteed == {"Beam"}
        assert policy.grant("BONKERS", lambda _: True).guaranteed == {"Hammer"}
        assert world._ability_gating_enabled() and world._area_keys_enabled()
        owned = graph_items(graph) | {"Beam Ability", "Hammer Ability"}
        assert all(state.has(item, 1) for item in owned) and has_graph_access(world, state, graph)
        result = graph.evaluate(policy, owned, True, advanced_logic=False)
        assert any(p.node == "target" and p.equipped == "Hammer" and p.carried_room_transitions == 2
                   for p in result.positions)
        # The proposed carrier does not bootstrap from the prize. Separate
        # test: removing the only untyped lower n606 ingress loses the source.
        target_entrance = multiworld.get_entrance(
            format_entrance_label("REGION_RADISH_RUINS/ROOM_8_03", "REGION_RADISH_RUINS/ROOM_8_CHEST_1"), 1)
        inlet = multiworld.get_entrance(
            format_entrance_label("REGION_RADISH_RUINS/ROOM_8_03", "REGION_RADISH_RUINS/ROOM_8_08"), 1)
        with monkeypatch.context() as cut:
            cut.setattr(target_entrance, "access_rule", lambda _: False)
            pre_peg, _, _ = _swept_state(multiworld)
            assert has_graph_access(world, pre_peg, graph)
            cut.setattr(inlet, "access_rule", lambda _: False)
            no_below_rocks, _, _ = _swept_state(multiworld)
            assert not has_graph_access(world, no_below_rocks, graph)


def test_hosted_fuzz_387_tracks_finite_chocolate_parasol(tmp_path, monkeypatch, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    from .. import traversal_rules
    from ..check_accessibility import KirbyAmCheckAccessibilityError
    from ..data import data
    from ..traversal import SourcePolicy
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    player, replay = shuffle_roster_replay(387)
    original = capture_generated_worlds(monkeypatch)
    archive = generate_archive_from_fixture(player, tmp_path / "fixed", seed=replay["seed"],
                                            player_filename=player.name)
    decoded = load_multidata_from_archive(archive)
    generated, = original
    tracker = _rebuild_filled_archive(decoded, generated)
    assert len(decoded["locations"][1]) == replay["checks"]
    chest_id = 3960511
    code = data.item_key_to_id["ABILITY_UNLOCK_PARASOL"]
    for multiworld in (generated, tracker):
        world = multiworld.worlds[1]
        raw = world._enemy_copy_ability_policy
        state, checks, goal = _swept_state(multiworld)
        assert raw["seed"] == replay["policy_seed"]
        policy = SourcePolicy.for_world(world, raw)
        assert policy.grant("WADDLE_DOO", lambda _: True).guaranteed == {"Parasol"}
        assert policy.grant("STATUE:353906", lambda _: True).guaranteed == {"Hammer"}
        assert policy.grant("STATUE:353901", lambda _: True).guaranteed == {"Cupid"}
        assert traversal_rules.permission_is_progression(world, code)
        assert state.has("Parasol Ability", 1)
        assert (checks, goal) == (frozenset(decoded["locations"][1]), True)
        assert chest_id in checks

    # Remove only the new permission binding. The source and the existing
    # physical graph remain untouched and all-check validation stays active.
    routes, permission_codes = traversal_rules._progression_permissions()
    updated = dict(routes)
    chocolate = routes["cabbage_chocolate_carry"]["all_of"]
    graph_clause = chocolate[1]["reviewed_graph_sources"]
    updated["cabbage_chocolate_carry"] = {
        "all_of": [chocolate[0], {"reviewed_graph_sources": {
            **graph_clause, "witnesses": [name for name in graph_clause["witnesses"] if name != "hub2_parasol_entry"],
        }}],
    }
    monkeypatch.setattr(traversal_rules, "_progression_permissions", lambda: (updated, permission_codes))
    with pytest.raises(KirbyAmCheckAccessibilityError) as failure:
        generate_archive_from_fixture(player, tmp_path / "missing_parasol", seed=replay["seed"],
                                      player_filename=player.name)
    assert ("unavailable even with all inventory=['Cabbage Cavern Room 06 - Small Chest']"
            in str(failure.value))
    assert not list((tmp_path / "missing_parasol").rglob("*.zip"))


def test_archived_fuzz_399_requires_both_local_rainbow_witnesses(tmp_path, monkeypatch, shuffle_roster_replay):
    _omit_gsheet_playtest_routes(monkeypatch)
    from .. import logic_aware_shuffle
    from ..traversal_data import has_graph_access, room_traversal_graph, room_traversal_targets
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    player, replay = shuffle_roster_replay(399)
    witnesses = (
        ("metal_537_beginning_notes", "local_fixed_sparky_ufo", "SPARKY", "UFO", 3960514, 0),
        ("metal_557_goal1_tomato", "short_first_flamer_burning", "FLAMER", "Burning", 3960581, 1),
    )
    rows = {row["id"]: row for row in room_traversal_targets("metal")}
    for target, witness, source, ability, address, carry in witnesses:
        with monkeypatch.context() as prior:
            # Isolate the earlier same-roster route proofs from later trades.
            prior.setattr(logic_aware_shuffle, "_missing_statue_exchanges", lambda *a: ())
            prior.delitem(rows[target]["graphs"], witness)
            with pytest.raises(ValueError) as refusal:
                generate_archive_from_fixture(player, tmp_path / f"without_{source}", seed=replay["seed"],
                                              player_filename=player.name)
            kind, details = refusal.value._kirby_source_planning
            assert kind == "source_search_exhausted"
            assert details["candidate_limit_reached"] and not details["initial_roster_shortage"]

    worlds = capture_generated_worlds(monkeypatch)
    archive = generate_archive_from_fixture(player, tmp_path / "with_both", seed=replay["seed"],
                                            player_filename=player.name)
    original, = worlds
    decoded = load_multidata_from_archive(archive)
    checks = frozenset(decoded["locations"][1])
    assert len(checks) == replay["checks"]
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert raw["seed"] == replay["policy_seed"] and SHUFFLE_POOL_EXCHANGE not in raw
    before = shuffled_source_grants({k: v for k, v in raw.items() if k != SHUFFLE_SOURCE_SWAPS}, True)
    grants = shuffled_source_grants(raw, True)
    assert Counter(grants.values()) == Counter(before.values())
    for multiworld in (original, _rebuild_filled_archive(decoded, original)):
        state, reached, goal = _swept_state(multiworld)
        assert (reached, goal) == (checks, True)
        world = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        for target, witness, source, ability, address, carry in witnesses:
            assert address in checks and grants[source] == ability
            graph = room_traversal_graph(target, witness, world._area_keys_enabled())
            assert has_graph_access(world, state, graph)
            result = graph.evaluate(resolver, frozenset(), False, advanced_logic=False)
            assert any(p.node in graph.required_targets and p.carried_room_transitions == carry
                       for p in result.positions)


@pytest.mark.parametrize("seed,statues,weight,rooms", [
    (1062, 1, 80, 0), (340, 1, 0, 1), (252, 1, 0, 1),
])
def test_post_selection_chocolate_repair_preserves_supported_raw_rosters(
    monkeypatch, tmp_path, seed, statues, weight, rooms,
):
    _omit_gsheet_playtest_routes(monkeypatch)
    from collections import Counter

    from BaseClasses import CollectionState
    from .. import logic_aware_shuffle, traversal_rules
    from ..enemy_ability_runtime_patch import shuffled_source_grants
    from ..traversal import SourcePolicy
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    source = "Cabbage Cavern Room 06 - Small Chest"
    row = next(r for r in traversal_rules.extra_traversal_targets() if r["id"] == "bomb_517_chocolate")
    opts = dict(ability_randomization_mode=1, ability_randomization_statues=statues,
                ability_randomization_no_ability_weight=weight, ability_randomization_minibosses=1,
                ability_gating=0, area_keys=0, room_sanity=rooms, goal=1, advanced_logic=0,
                accessibility="minimal", random_starting_mirror=0)
    older, current = tmp_path / "older", tmp_path / "current"
    older.mkdir()
    current.mkdir()
    select = logic_aware_shuffle.constrain_shuffled_abilities
    with monkeypatch.context() as legacy:
        legacy.setattr(logic_aware_shuffle, "constrain_shuffled_abilities",
                       lambda policy, **kw: select(policy, **{**kw, "repair_chocolate": False}))
        _, before, _ = _generate(legacy, older, seed, [opts])
    world, after, archive = _generate(monkeypatch, current, seed, [opts])
    prior, settled = (data["slot_data"][1]["enemy_copy_ability_policy"] for data in (before, after))

    supported = traversal_rules.target_applies(row, SourcePolicy(prior, bool(statues)))
    assert supported == (seed == 252)
    assert (prior == settled) is supported
    assert traversal_rules.target_applies(row, SourcePolicy(settled, bool(statues)))

    def buckets(policy):
        grants = shuffled_source_grants(policy, bool(statues))
        return tuple(Counter(value for key, value in grants.items() if key.startswith("STATUE:") == statue)
                     for statue in (False, True))

    assert buckets(prior) == buckets(settled)
    exact = frozenset(after["locations"][1])
    assert 3960511 in exact and archive.is_file()
    for multiworld in (world, _rebuild_filled_archive(after, world)):
        assert _swept_state(multiworld)[1:] == (exact, True)
        location = multiworld.get_location(source, 1)
        empty = CollectionState(multiworld)
        empty.can_reach_region = lambda name, player: name == location.parent_region.name
        assert not location.access_rule(empty)


def test_post_selection_chocolate_reports_actual_finite_roster_cut(monkeypatch):
    _omit_gsheet_playtest_routes(monkeypatch)
    from .. import logic_aware_shuffle, traversal_rules
    from .test_traversal import policy

    row = next(r for r in traversal_rules.extra_traversal_targets() if r["id"] == "bomb_517_chocolate")
    raw = policy(1, statues=True, weight=80, pool=["Burning", "Tornado"]).policy
    graph_constraint = logic_aware_shuffle._graph_constraint(
        row["id"], traversal_rules.target_graphs(row, False),
        lambda candidate: traversal_rules.target_applies(row, candidate),
    )
    # Isolate Chocolate so other guarantees do not report the shortage first.
    monkeypatch.setattr(logic_aware_shuffle, "_constraints", lambda *a, **kw: (graph_constraint,))
    assert constrain_shuffled_abilities(raw, include_statues=True, require_all=True,
                                        room16=False, area_keys=False) == raw
    with pytest.raises(logic_aware_shuffle.KirbyAmShuffleRosterError) as failure:
        constrain_shuffled_abilities(raw, include_statues=True, require_all=True,
                                     room16=False, area_keys=False, repair_chocolate=True)
    reason, evidence = failure.value._kirby_source_planning
    assert reason == "reviewed_roster_shortage"
    cut = evidence["roster_shortage"]
    assert cut["target"] == row["id"] and {"Smash", "Fighter", "Fire"} <= set(cut["abilities"])


def test_post_selection_chocolate_does_not_reset_exhausted_assignment_budget(monkeypatch):
    _omit_gsheet_playtest_routes(monkeypatch)
    from .. import logic_aware_shuffle, traversal_rules
    from ..traversal import SourcePolicy
    from .test_traversal import policy

    row = next(r for r in traversal_rules.extra_traversal_targets() if r["id"] == "bomb_517_chocolate")
    template = policy(1, statues=True, weight=80, pool=["Smash", "Tornado"]).policy
    graph_constraint = logic_aware_shuffle._graph_constraint(
        row["id"], traversal_rules.target_graphs(row, False),
        lambda candidate: traversal_rules.target_applies(row, candidate),
    )
    raw = next(candidate for seed in range(128) if not traversal_rules.target_applies(
        row, SourcePolicy(candidate := {**template, "seed": seed}, True))
        and "Smash" in shuffled_source_grants(candidate, True).values())
    monkeypatch.setattr(logic_aware_shuffle, "_constraints", lambda *a, **kw: (graph_constraint,))
    original = logic_aware_shuffle._constrain_shuffled_abilities
    passes = []

    def observe(*args, **kwargs):
        passes.append(kwargs.get("fallback", False))
        return original(*args, **kwargs)

    monkeypatch.setattr(logic_aware_shuffle, "_constrain_shuffled_abilities", observe)
    monkeypatch.setattr(logic_aware_shuffle, "_MAX_CANDIDATES", 0)
    with pytest.raises(ValueError, match="remaining Standard Shuffle") as failure:
        constrain_shuffled_abilities(raw, include_statues=True, require_all=True,
                                     room16=False, area_keys=False, repair_chocolate=True)
    reason, evidence = failure.value._kirby_source_planning
    assert reason == "source_search_exhausted"
    assert evidence["post_selection_target"] == row["id"]
    assert evidence["candidate_evaluations"] == evidence["candidate_limit_per_pass"] == 0
    assert passes == [False]


@pytest.mark.parametrize("close_budget", [1, 640])
def test_close_repair_activates_chocolate_or_preserves_catalog_fallback(monkeypatch, close_budget):
    from .. import logic_aware_shuffle as solver, traversal_rules

    # With this order the primary pass spends its one trial on A/B. The
    # first rescue can satisfy the ordinary graph by moving A/C next, but
    # Chocolate still needs C/D, the reduced catalog's first choice.
    raw = {"mode": 1, "seed": 0, "allowed_abilities": ["X", "Y", "Z", "W"]}
    row = {"id": solver._CHOCOLATE_TARGET, "graphs": {}, "repair_fallback_excludes": ["ordinary_alternative"]}

    def grants(plan, _statues):
        result = dict(zip("ABCD", "XYZW"))
        for a, b in plan.get(SHUFFLE_SOURCE_SWAPS, ()):
            result[a], result[b] = result[b], result[a]
        return result

    def chocolate_applies(policy):
        return policy["D"] == "Z"

    passes = []

    def constraints(*_, fallback=False):
        passes.append(fallback)
        first = (solver.Constraint("first", frozenset("D"), frozenset("Z"), chocolate_applies) if fallback else
                 solver.Constraint("first", frozenset("BD"), frozenset("XZ"),
                                   lambda p: p["B"] == "X" or chocolate_applies(p)))
        return (
            first,
            solver.Constraint("second", frozenset("CD"), frozenset("YZ"),
                              lambda p: p["C"] == "Y" or chocolate_applies(p)),
            solver.Constraint(row["id"], frozenset("D"), frozenset("Z"), lambda _p: True),
        )

    monkeypatch.setattr(solver, "_constraints", constraints)
    monkeypatch.setattr(solver, "_MAX_CANDIDATES", 1)
    monkeypatch.setattr(solver, "_MAX_CLOSE_REPAIR_CANDIDATES", close_budget)
    monkeypatch.setattr(solver, "SourcePolicy", grants)
    monkeypatch.setattr(solver, "shuffled_source_grants", grants)
    monkeypatch.setattr(solver, "room_traversal_target", lambda _: row)
    monkeypatch.setattr(solver, "proven_roster_shortage", lambda *a, **kw: None)
    monkeypatch.setattr(traversal_rules, "target_applies", lambda _, p: chocolate_applies(p))

    plan = constrain_shuffled_abilities(raw, include_statues=True, require_all=True, room16=False,
                                        area_keys=False, repair_chocolate=True)
    assert chocolate_applies(grants(plan, True))
    assert passes == ([False, True, False] if close_budget == 1 else [False])


def test_chocolate_route_lookup_is_shared_between_rescue_and_post_selection(monkeypatch):
    from .. import logic_aware_shuffle as solver, traversal_rules

    traversal_accepts = []
    other = solver.Constraint("other", frozenset("A"), frozenset("X"), lambda _p: True)
    chocolate = solver.Constraint(
        solver._CHOCOLATE_TARGET, frozenset("B"), frozenset("Y"),
        lambda p: (traversal_accepts.append(p["B"]), p["B"] == "Y")[1],
    )
    lookups = []
    row = {"id": solver._CHOCOLATE_TARGET, "graphs": {}}
    monkeypatch.setattr(solver, "room_traversal_target", lambda name: (lookups.append(name), row)[1])
    monkeypatch.setattr(traversal_rules, "target_applies", lambda target, policy: policy["C"] == "Z")
    monkeypatch.setattr(traversal_rules, "target_graphs", lambda target, area_keys, advanced=False: ())

    assert solver._resolve_chocolate_route((chocolate,), enabled=False) is None
    assert solver._resolve_chocolate_route((other,), enabled=True) is None
    assert lookups == []

    route = solver._resolve_chocolate_route((other, chocolate), enabled=True)
    assert route is not None
    assert route.index == 1 and route.target is row
    assert lookups == [solver._CHOCOLATE_TARGET]

    # Activation predicate stays distinct from the traversal check until composed.
    assert route.is_active({"B": "X", "C": "Z"}) is True
    assert route.constraint.accepts({"B": "X", "C": "Z"}) is False
    assert route.reviewed_constraint(False).accepts({"B": "Y", "C": "X"}) is False
    assert route.reviewed_constraint(False).accepts({"B": "Y", "C": "Z"}) is True
    assert traversal_accepts == ["X", "Y"]

    lookups.clear()
    raw = {"mode": 1, "seed": 0, "allowed_abilities": ["X", "Y", "Z", "W"]}

    def grants(plan, _statues):
        result = dict(zip("ABCD", "XYZW"))
        for a, b in plan.get(SHUFFLE_SOURCE_SWAPS, ()):
            result[a], result[b] = result[b], result[a]
        return result

    monkeypatch.setattr(solver, "_MAX_CANDIDATES", 1)
    monkeypatch.setattr(solver, "_MAX_CLOSE_REPAIR_CANDIDATES", 640)
    monkeypatch.setattr(solver, "SourcePolicy", grants)
    monkeypatch.setattr(solver, "shuffled_source_grants", grants)
    monkeypatch.setattr(solver, "proven_roster_shortage", lambda *a, **kw: None)
    monkeypatch.setattr(
        solver, "_constraints", lambda *_, **__: (
            solver.Constraint("first", frozenset("B"), frozenset("Y"), lambda p: p["B"] == "Y"),
            solver.Constraint(row["id"], frozenset("D"), frozenset("Z"), lambda p: p["D"] == "Z"),
        ),
    )
    monkeypatch.setattr(traversal_rules, "target_applies", lambda _, p: p["D"] == "Z")
    monkeypatch.setattr(solver, "room_traversal_target", lambda name: (lookups.append(name), row)[1])

    plan = constrain_shuffled_abilities(
        raw, include_statues=True, require_all=True, room16=False, area_keys=False, repair_chocolate=True,
    )
    assert grants(plan, True)["D"] == "Z"
    assert lookups == [solver._CHOCOLATE_TARGET]
