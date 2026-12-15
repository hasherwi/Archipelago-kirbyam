"""707 imports actual statue equipment through a source-free directed carrier."""

from dataclasses import replace
import random
from types import SimpleNamespace
from typing import Any

import pytest
from BaseClasses import CollectionState, Item, ItemClassification

from .. import traversal_rules as rules
from ..data import data, format_entrance_label, format_region_label
from ..traversal import METAL_BREAKING_ABILITIES, Position, SourcePolicy
from ..traversal_data import graph_items, room_traversal_graph, room_traversal_targets
from .test_metal_goal2 import simulate_burning_gating
from .test_mini_traversal import make_world
from .test_traversal import policy


TARGET = "metal_707_to_712"
OWNER = "REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL"
EXIT = "REGION_MOONLIGHT_MANSION/ROOM_2_13"
CENTRAL = "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"
CABBAGE = "REGION_CABBAGE_CAVERN/ROOM_3_HUB_3"
END = "metal_707:712_door"
CONNECTIONS = frozenset({"Cabbage Cavern West - Hub Connection", "Moonlight Mansion - Hub Connection"})
KEYS = frozenset({"Cabbage Cavern - Area Key", "Moonlight Mansion - Area Key"})
PERMISSION = frozenset({"Burning Ability"})
WITNESSES = {"central_statues": CENTRAL, "cabbage592_statues": CABBAGE}


def target_row() -> dict[str, Any]:
    return next(row for row in room_traversal_targets("metal") if row["id"] == TARGET)


@pytest.mark.parametrize("witness", WITNESSES)
@pytest.mark.parametrize("area_keys", [False, True])
def test_minimal_real592_route_and_exact_missing_guards(
    monkeypatch: pytest.MonkeyPatch, witness: str, area_keys: bool,
) -> None:
    simulate_burning_gating(monkeypatch)
    graph = room_traversal_graph(TARGET, witness, area_keys)
    required = CONNECTIONS | PERMISSION
    if area_keys:
        required |= KEYS if witness == "central_statues" else KEYS - {"Cabbage Cavern - Area Key"}
    resolver = SourcePolicy({"mode": 0})
    assert graph.evaluate(resolver, required, True).reaches(END)
    for missing in required:
        assert not graph.evaluate(resolver, required - {missing}, True).reaches(END), missing
    # No all-hub, Copy Ability Room or unrelated area item is necessary.
    assert graph.access_region == WITNESSES[witness]
    assert not graph.requires_all_hub_switches
    assert graph.starts == (Position("hub_801" if witness == "central_statues" else "hub_592"),)


@pytest.mark.parametrize("mode,statues,pool,weight,finite,retry", [
    (0, False, None, 0, True, True),
    (1, False, ["Hammer"], 0, True, True),
    (1, True, ["Burning"], 0, True, True),
    (1, True, ["Smash"], 0, False, False),
    (2, False, ["Hammer"], 100, True, True),
    (2, True, ["Burning"], 100, True, True),
    (2, True, ["Burning", "Hammer"], 0, False, True),
    (2, True, ["Burning", "Hammer"], 100, False, True),
    (2, True, ["Hammer"], 0, False, False),
])
def test_exact_statue_policy_and_documented_retouch_only(
    monkeypatch: pytest.MonkeyPatch, mode: int, statues: bool, pool: list[str] | None,
    weight: int, finite: bool, retry: bool,
) -> None:
    simulate_burning_gating(monkeypatch)
    resolver = policy(mode, statues=statues, pool=pool, weight=weight)  # type: ignore[no-untyped-call]
    graph = room_traversal_graph(TARGET, "central_statues")
    owned = CONNECTIONS | PERMISSION | {"Hammer Ability"}
    assert graph.evaluate(resolver, owned, True).reaches(END) is finite
    result = graph.evaluate(resolver, owned, True, allow_documented_retries=True)
    assert result.reaches(END) is retry
    if retry and not finite:
        assert result.retry_assumptions
    # This target is unconditional: unsupported policies cannot fall back to a
    # legacy permission-only exit. Mode1 feasibility may resample whole policies.
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    assert rules.target_applies(target_row(), resolver)
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (before_gsheet_playtest_target(target_row()),))
    assert rules.static_extra_witness(resolver) is (finite or (mode == 1 and pool == ["Smash"]))


def test_source_identity_and_no_synthetic790_or_local_enemy_credit() -> None:
    graph = room_traversal_graph(TARGET, "central_statues")
    source = next(source for source in graph.placements if source.identity == "0x088CEFC8")
    assert source.source_key == "STATUE:3538FD" and source.node == "hub_592"
    assert source.renewable and source.retry_evidence
    native = SourcePolicy({"mode": 0})
    statue790 = next(source for source in graph.placements if source.identity == "0x088BDDF0")
    assert statue790.source_key == "STATUE:353902"
    assert native.grant(statue790.source_key, lambda _: True).guaranteed == {"Bomb"}
    assert all(source.source_key.startswith("STATUE:") for source in graph.placements)
    assert not any(source.node.startswith("metal_707:") for source in graph.placements)
    owned = graph_items(graph) | PERMISSION
    assert not replace(graph, placements=()).evaluate(native, owned, True).reaches(END)
    assert not replace(graph, placements=(replace(source, node=END),)).evaluate(native, owned, True).reaches(END)
    assert not replace(graph, starts=(Position("metal_707:707_left_arrival"),)).evaluate(
        native, owned, True).reaches(END)


@pytest.mark.parametrize("ability", sorted(METAL_BREAKING_ABILITIES | {"Normal"}))
def test_suffix_requires_continuous_burning_and_never_reexports_state(ability: str) -> None:
    graph = room_traversal_graph(TARGET, "central_statues")
    routes = tuple(route for route in graph.routes if route.target.startswith("metal_707:"))
    assert len(routes) == 3
    assert {(route.source, route.target) for route in routes if route.room_transition} == {
        ("hub_790", "metal_707:706_hub_arrival"),
        ("metal_707:706_hub_arrival", "metal_707:707_left_arrival"),
    }
    final = next(route for route in routes if route.target == END)
    assert final.source == "metal_707:707_left_arrival"
    assert final.capability == "metal" and final.allowed_abilities == frozenset({"Burning"})
    assert all(route.opens is None and not route.recover_dropped_ability and route.uses_object is None
               and not route.preserves_room_instance and not route.resets_room_instance for route in routes)
    assert not any(route.source == END for route in graph.routes)
    isolated = replace(graph, placements=(), routes=routes, starts=(Position("hub_790", ability),))
    result = isolated.evaluate(SourcePolicy({"mode": 0}), frozenset(), True)
    assert result.reaches(END) is (ability == "Burning")
    assert {position.equipped for position in result.positions if position.node == END} <= {"Normal", "Burning"}
    assert any(p.node == END and p.equipped == "Burning" for p in result.positions) is (ability == "Burning")


@pytest.mark.parametrize("advanced", [0, 1])
@pytest.mark.parametrize("access", [CENTRAL, CABBAGE, None])
def test_one_installed_target_ors_access_alternatives_and_keeps_base_rule(
    monkeypatch: pytest.MonkeyPatch, advanced: int, access: str | None,
) -> None:
    simulate_burning_gating(monkeypatch)
    row = target_row()
    assert row["region"] == OWNER and row["exit"] == EXIT
    assert "requires_guaranteed_source" not in row
    assert len([r for r in room_traversal_targets("metal") if r.get("exit") == EXIT]) == 1
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    target = SimpleNamespace(access_rule=lambda state: state.base)
    indirect: list[str] = []
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy={"mode": 0},
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False),
                                advanced_logic=SimpleNamespace(value=advanced)),
        multiworld=SimpleNamespace(
            get_entrance=lambda name, player: target, get_region=lambda name, player: name,
            register_indirect_condition=lambda name, entrance: indirect.append(name),
        ),
    )
    rules.install_extra_traversal_rules(world)
    owned = set(CONNECTIONS | KEYS | PERMISSION)
    state = SimpleNamespace(
        base=True,
        has=lambda name, player: name in owned,
        can_reach_region=lambda name, player: access is not None and name == format_region_label(access),
    )
    assert target.access_rule(state) is (access is not None and bool(advanced))
    assert set(indirect) == {format_region_label(r) for r in (CENTRAL, CABBAGE, "REGION_MOONLIGHT_MANSION/ROOM_2_04")}
    if advanced:
        owned.remove("Burning Ability")
        assert not target.access_rule(state)
        owned.add("Burning Ability")
    else:
        owned.add("Post-clear Central return available")
        assert target.access_rule(state) is (access == CENTRAL)
        owned.remove("Post-clear Central return available")
    state.base = False
    assert not target.access_rule(state)


@pytest.mark.parametrize("advanced", [0, 1])
def test_actual_ap_permission_and_hub_item_cannot_unlock_themselves(
    monkeypatch: pytest.MonkeyPatch, advanced: int,
) -> None:
    simulate_burning_gating(monkeypatch)
    world = make_world(0, 1, advanced_logic=advanced)  # type: ignore[no-untyped-call]
    multiworld = world.multiworld
    menu = multiworld.get_region("Menu", 1)
    menu.exits.clear()
    menu.connect(multiworld.get_region(format_region_label(OWNER), 1))
    menu.connect(multiworld.get_region(format_region_label(CENTRAL), 1))
    target = multiworld.get_entrance(format_entrance_label(OWNER, EXIT), 1)
    state = CollectionState(multiworld)
    for item in CONNECTIONS | KEYS:
        state.collect(world.create_item(item), prevent_sweep=True)
    while state.has("Burning Ability", 1):
        state.remove(world.create_item("Burning Ability"))
    downstream = multiworld.get_location(data.locations["MINOR_CHEST_MOONLIGHT_MANSION_2_15_OBJECT_01"].label, 1)
    permission = world.create_item("Burning Ability")
    permission.classification = ItemClassification.progression  # Future contract fixture only.
    downstream.place_locked_item(permission)
    state.sweep_for_advancements(locations=[downstream])
    assert not target.can_reach(state) and not state.can_reach_region(format_region_label(EXIT), 1)
    assert downstream not in state.advancements and not state.has("Burning Ability", 1)
    state.collect(world.create_item("Burning Ability"), prevent_sweep=True)
    assert (target.can_reach(state) and state.can_reach_region(format_region_label(EXIT), 1)) is bool(advanced)
    if not advanced:
        from BaseClasses import Item
        state.collect(Item("Post-clear Central return available", ItemClassification.progression, None, 1),
                      prevent_sweep=True)
        assert target.can_reach(state) and state.can_reach_region(format_region_label(EXIT), 1)
    state.remove(world.create_item("Moonlight Mansion - Hub Connection"))
    assert not target.can_reach(state)


@pytest.mark.parametrize("target", ["metal_216_chest", TARGET])
def test_shuffled_selection_resamples_whole_policy_without_rewriting_sources(
    monkeypatch: pytest.MonkeyPatch, target: str,
) -> None:
    from .. import logic_aware_shuffle, wheel_traversal
    from ..ability_randomization import build_enemy_copy_ability_policy

    wrong, good = (build_enemy_copy_ability_policy(random.Random(seed), 1, True, True,
                                                   include_passive_enemies=True) for seed in (0, 1))
    assert {key: value for key, value in wrong.items() if key != "seed"} == {
        key: value for key, value in good.items() if key != "seed"}
    from .support.gsheet_playtest_history import before_gsheet_playtest_target
    monkeypatch.setattr(logic_aware_shuffle, "PEG_ROUTES", ())
    monkeypatch.setattr(wheel_traversal, "static_wheel_witness", lambda _: True)
    row = before_gsheet_playtest_target(next(row for row in room_traversal_targets("metal") if row["id"] == target))
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    calls: list[int] = []

    def candidate() -> dict[str, Any]:
        calls.append(1)
        return good

    assert logic_aware_shuffle.select_source_assignment(wrong, candidate, True, max_attempts=2) is good
    assert calls == [1]
    with pytest.raises(ValueError, match="search budget exhausted"):
        logic_aware_shuffle.select_source_assignment(wrong, lambda: wrong, True, max_attempts=2)


@pytest.mark.parametrize("accessibility", ["full", "minimal"])
def test_unsupported_statue_policy_rejects_or_stays_closed_without_fallback(
    monkeypatch: pytest.MonkeyPatch, accessibility: str,
) -> None:
    from Options import Accessibility
    from .support.gsheet_playtest_history import before_gsheet_playtest_target

    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (before_gsheet_playtest_target(target_row()),))
    resolver = policy(1, statues=True, pool=["Sword"])  # type: ignore[no-untyped-call]
    target = SimpleNamespace(access_rule=lambda state: True)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: False, _area_keys_enabled=lambda: False,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=True),
                                accessibility=Accessibility.from_any(accessibility)),
        multiworld=SimpleNamespace(
            get_entrance=lambda name, player: target, get_region=lambda name, player: name,
            register_indirect_condition=lambda name, entrance: None,
        ),
    )
    if accessibility == "full":
        with pytest.raises(ValueError, match="No reviewed source witness for metal_707_to_712"):
            rules.install_extra_traversal_rules(world)
    else:
        rules.install_extra_traversal_rules(world)
        state = SimpleNamespace(has=lambda name, player: True, can_reach_region=lambda name, player: True)
        assert not target.access_rule(state)


def test_local_shuffled_doo_missile_reaches_exact_712_with_permission() -> None:
    graph = room_traversal_graph("metal_707_to_712", "local_doo_missile")
    resolver = policy(1, pool=["Missile"])
    owned = frozenset({"Missile Ability"})
    endpoint, = graph.required_targets
    assert graph.access_region == "REGION_MOONLIGHT_MANSION/ROOM_2_04"
    assert [(s.source_key, s.identity) for s in graph.placements] == [("WADDLE_DOO", "0x088BCCDC")]
    assert sum(route.room_transition for route in graph.routes) == 0
    assert graph.evaluate(resolver, owned, True, advanced_logic=False).reaches(endpoint)
    assert not graph.evaluate(resolver, frozenset(), True, advanced_logic=False).reaches(endpoint)
    assert not graph.evaluate(SourcePolicy({"mode": 0}), owned, True, advanced_logic=False).reaches(endpoint)


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 0), (1, 1)])
def test_east_statue_hammer_exact_712_generator_and_tracker(monkeypatch, tmp_path, gating, keys):
    from ..traversal_rules import witness_access_rule
    from ..traversal_data import graph_items, room_traversal_graph
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    opts = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 174, [opts])
    tracker = _rebuild_filled_archive(decoded, original)
    expected = (frozenset(decoded["locations"][1]), True)
    graph = room_traversal_graph(TARGET, "east_statue_hammer", bool(keys))
    assert graph.access_region == CENTRAL
    source, = graph.placements
    target, = graph.required_targets
    transitions = [route for route in graph.routes if route.room_transition]
    assert source.identity == "0x088BDE14" and len(transitions) == 3  # two after acquisition
    timed = next(route for route in graph.routes if route.target == "metal_707:east_hammer_timed_passage")
    metal = next(route for route in graph.routes if route.capability == "metal")
    assert timed.capability is None and metal.source == timed.target
    owned = graph_items(graph) | {"Hammer Ability"}

    for world in (original, tracker):
        _, checks, goal = _swept_state(world)
        assert (checks, goal) == expected
        kirby = world.worlds[1]
        resolver = SourcePolicy.for_world(kirby, kirby._enemy_copy_ability_policy)
        assert resolver.grant("STATUE:353901", lambda _: True).guaranteed == {"Hammer"}
        assert graph.evaluate(resolver, owned, bool(gating), advanced_logic=False).reaches(target)
        for missing in owned:
            assert graph.evaluate(resolver, owned - {missing}, bool(gating), advanced_logic=False).reaches(target) is (
                not gating and missing == "Hammer Ability"
            ), missing
        for omitted in (timed, metal):
            blocked = replace(graph, routes=tuple(route for route in graph.routes if route != omitted))
            assert not blocked.evaluate(resolver, owned, False).reaches(target)

        # An entrance after the timed wall cannot satisfy independent Central access.
        access = {format_region_label("REGION_MOONLIGHT_MANSION/ROOM_2_04_PAST_SWITCH_WALL"),
                  format_region_label("REGION_MOONLIGHT_MANSION/ROOM_2_13")}
        state = SimpleNamespace(has=lambda item, _: item in owned,
                                can_reach_region=lambda region, _: region in access)
        witness = witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=True, advanced=False)
        assert not witness(state)
        access.add(format_region_label(CENTRAL))
        assert witness(state)


@pytest.mark.parametrize("mode,statues,pool", [(0, False, ["Hammer"]), (1, True, ["Sword"]),
                                               (2, False, ["Hammer"]), (2, True, ["Hammer"])])
def test_east_statue_hammer_707_rejects_wrong_and_live_grants(mode, statues, pool):
    graph = room_traversal_graph(TARGET, "east_statue_hammer")
    resolver = policy(mode, statues=statues, pool=pool, weight=0)
    grant = resolver.grant("STATUE:353901", lambda _: True)
    assert grant.randomized or grant.guaranteed != {"Hammer"}
    target, = graph.required_targets
    assert not graph.evaluate(resolver, graph_items(graph), False, allow_documented_retries=True).reaches(target)


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_short_upper_batty_smash_matches_generator_and_tracker(tmp_path, monkeypatch, gating, keys):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 187, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)
    graph = room_traversal_graph(TARGET, "short_upper_batty_smash", bool(keys))
    assert graph.access_region == CENTRAL
    source, = graph.placements
    assert (source.identity, source.source_key, source.renewable) == ("0x088BCA2C", "BATTY", False)
    node_rooms = {node.key: node.room for node in graph.nodes}
    assert [(node_rooms[r.source], node_rooms[r.target]) for r in graph.routes if r.room_transition] == [
        (801, 790), (790, 706), (706, 707),
    ]
    assert graph.required_guaranteed_source == ("BATTY", "Smash") and graph.requires_fixed_grant
    assert graph.routes[1].required_equipment == {"Normal"}
    timed, bank, mirror = graph.routes[-3:]
    assert timed.capability is None and timed.target == bank.source
    assert bank.allowed_abilities == {"Smash"} and bank.water_state == "dry"
    assert graph.required_targets == {mirror.target}
    assert all(r.opens is None for r in graph.routes) and not any(r.source == mirror.target for r in graph.routes)
    required = {"Moonlight Mansion - Hub Connection"}
    if keys:
        required.add("Moonlight Mansion - Area Key")
    assert graph_items(graph) == required
    owned = frozenset(required | {"Smash Ability"})
    for multiworld in (original, tracker):
        kirby = multiworld.worlds[1]
        raw = kirby._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(kirby, raw)
        assert resolver.grant("BATTY", lambda _: True).guaranteed == {"Smash"}
        result = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(pos.node == mirror.target and pos.carried_room_transitions == 1 for pos in result.positions)
        for missing in required:
            assert not graph.evaluate(resolver, owned - {missing}, bool(gating)).reaches(mirror.target)
        assert graph.evaluate(resolver, frozenset(required), bool(gating)).reaches(mirror.target) is (not gating)
        for omitted in (timed, bank, mirror):
            blocked = replace(graph, routes=tuple(r for r in graph.routes if r != omitted))
            assert not blocked.evaluate(resolver, owned, False).reaches(mirror.target)
        for wrong in (policy(0), policy(1, pool=["Sword"]), policy(2, pool=["Smash"]),
                      policy(2, pool=["Smash"], weight=100)):
            assert not graph.evaluate(wrong, owned, False, allow_documented_retries=True).reaches(mirror.target)
        state = SimpleNamespace(has=lambda item, _: item in owned,
                                can_reach_region=lambda region, _: region == format_region_label(EXIT))
        witness = rules.witness_access_rule(kirby, resolver, (graph,), bool(gating), retries=False, advanced=False)
        assert not witness(state)
        state.can_reach_region = lambda region, _: region == format_region_label(CENTRAL)
        assert witness(state)
        actual, _, _ = _swept_state(multiworld)
        target = multiworld.get_entrance(format_entrance_label(OWNER, EXIT), 1)
        assert target.can_reach(actual)
        with monkeypatch.context() as cut:
            cut.setattr(target, "access_rule", lambda _: False)
            pre_target, _, _ = _swept_state(multiworld)
            assert pre_target.can_reach_region(format_region_label(CENTRAL), 1)
            assert all(pre_target.has(item, 1) for item in required)
