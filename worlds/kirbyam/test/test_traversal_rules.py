"""Source-backed installer contracts independent of any particular room path."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from .. import traversal_rules as rules
from ..traversal import Node, Placement, Position, Route, SourcePolicy, TraversalGraph


@pytest.fixture
def graph():
    return TraversalGraph(
        (Node("source", 126), Node("done", 126)),
        (Route("source", "done", "fuse"),),
        (Placement("source", "HOT_HEAD", requirements=frozenset({"Source access item"})),),
        (Position("source"),), frozenset({"done"}), access_region="Independent source",
    )


@pytest.fixture
def setup(monkeypatch, graph):
    target = SimpleNamespace(access_rule=lambda state: state.base_rule)
    dependencies = []
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy={"mode": 0},
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: True,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        multiworld=SimpleNamespace(
            get_entrance=lambda name, player: target,
            get_region=lambda name, player: name,
            register_indirect_condition=lambda region, entrance: dependencies.append((region, entrance)),
        ),
    )
    row = {"id": "test-fuse", "kind": "fuse", "region": "Owner", "exit": "Exit", "graphs": {"local": {}}}
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    monkeypatch.setattr(rules, "target_graphs", lambda row, area_keys, **kwargs: (graph,))
    items = set()
    state = SimpleNamespace(base_rule=True, accessible=False)
    state.has = lambda item, player: item in items
    state.can_reach_region = lambda region, player: state.accessible
    return world, target, state, items, dependencies, row


def test_installer_requires_source_item_permission_and_independent_access(setup):
    world, target, state, items, dependencies, _ = setup
    rules.install_extra_traversal_rules(world)
    assert not target.access_rule(state)
    items.add("Fire Ability")
    assert not target.access_rule(state)
    items.add("Source access item")
    assert not target.access_rule(state)
    state.accessible = True
    assert target.access_rule(state)
    items.remove("Source access item")
    assert not target.access_rule(state)
    assert dependencies == [("Independent source", target)]


def test_installer_preserves_existing_rule(setup):
    world, target, state, items, _, _ = setup
    rules.install_extra_traversal_rules(world)
    state.accessible = True
    items.update({"Fire Ability", "Source access item"})
    assert target.access_rule(state)
    state.base_rule = False
    assert not target.access_rule(state)


def test_graph_uses_all_required_targets_not_one_magic_name(graph):
    graph = replace(graph, nodes=graph.nodes + (Node("other", 126),), required_targets=frozenset({"done", "other"}))
    owned = frozenset({"Source access item", "Fire Ability"})
    assert not rules.graph_succeeds(graph, SourcePolicy({"mode": 0}), owned, True, retries=False)
    graph = replace(graph, routes=graph.routes + (Route("done", "other"),))
    assert rules.graph_succeeds(graph, SourcePolicy({"mode": 0}), owned, True, retries=False)


def test_multiple_incomplete_witnesses_do_not_merge(monkeypatch, setup, graph):
    world, _, _, _, _, _ = setup
    nodes = graph.nodes + (Node("other", 126),)
    first = replace(graph, nodes=nodes, required_targets=frozenset({"done", "other"}))
    second = replace(first, routes=(Route("source", "other", "fuse"),))
    monkeypatch.setattr(rules, "target_graphs", lambda row, area_keys, **kwargs: (first, second))
    assert not rules.static_extra_witness(SourcePolicy({"mode": 0}))
    with pytest.raises(ValueError, match="No reviewed source witness"):
        rules.install_extra_traversal_rules(world)


def test_optional_route_fails_closed_without_rejecting_world(monkeypatch, setup, graph):
    world, target, state, items, _, row = setup
    row["required_for_generation"] = False
    monkeypatch.setattr(rules, "target_graphs", lambda row, area_keys, **kwargs: (replace(graph, placements=()),))
    assert rules.static_extra_witness(SourcePolicy({"mode": 0}))
    rules.install_extra_traversal_rules(world)
    items.update({"Fire Ability", "Source access item"})
    state.accessible = True
    assert not target.access_rule(state)


def test_area_key_option_is_passed_to_graph_compiler(monkeypatch, setup, graph):
    world, _, _, _, _, _ = setup
    received = []
    monkeypatch.setattr(rules, "target_graphs", lambda row, area_keys, **kwargs: received.append(area_keys) or (graph,))
    rules.install_extra_traversal_rules(world)
    world._area_keys_enabled = lambda: False
    rules.install_extra_traversal_rules(world)
    assert received == [True, False]


def test_disabled_optional_location_does_not_install_or_validate(monkeypatch, setup):
    world, _, _, _, _, row = setup
    row.pop("exit")
    row["location"] = "LOCATION_TEST"
    monkeypatch.setattr(rules.data, "locations", {"LOCATION_TEST": SimpleNamespace(label="Test location")})

    def missing(*args):
        raise KeyError("disabled")

    world.multiworld.get_location = missing
    monkeypatch.setattr(rules, "target_graphs", lambda *args: pytest.fail("Disabled location evaluated"))
    rules.install_extra_traversal_rules(world)


def test_location_rule_uses_same_source_requirements(monkeypatch, setup):
    world, target, state, items, dependencies, row = setup
    row.pop("exit")
    row["location"] = "LOCATION_TEST"
    monkeypatch.setattr(rules.data, "locations", {"LOCATION_TEST": SimpleNamespace(label="Test location")})
    world.multiworld.get_location = lambda name, player: target
    rules.install_extra_traversal_rules(world)
    items.update({"Fire Ability", "Source access item"})
    state.accessible = True
    assert target.access_rule(state)
    items.remove("Fire Ability")
    assert not target.access_rule(state)
    assert not dependencies


def test_complete_alternatives_on_one_target_are_or_not_separate_and_rules(monkeypatch, setup, graph):
    # Synthetic second source validates composition only, not a Phone or room witness.
    world, target, state, items, _, _ = setup
    alternative = replace(graph, placements=(Placement('source', 'FOLEY'),))
    monkeypatch.setattr(rules, 'target_graphs', lambda row, area_keys, **kwargs: (graph, alternative))
    rules.install_extra_traversal_rules(world)
    state.accessible = True
    items.add('Bomb Ability')
    assert target.access_rule(state)  # No Fire or first source-access item required.
    items.clear()
    items.update({'Fire Ability', 'Source access item'})
    assert target.access_rule(state)  # No Bomb required for the other complete graph.
    items.clear()
    assert not target.access_rule(state)


@pytest.mark.parametrize("shared", [False, True])
def test_shared_witness_rule_keeps_access_permissions_and_item_scope(monkeypatch, graph, shared):
    first = graph
    second = replace(
        graph, access_region="Other source",
        placements=(replace(graph.placements[0], requirements=frozenset({"Other source item"})),),
    )
    seen = []
    evaluate = TraversalGraph.evaluate

    def record(candidate, policy, owned, gating, **flags):
        seen.append((candidate.access_region, owned, gating, flags))
        return evaluate(candidate, policy, owned, gating, **flags)

    monkeypatch.setattr(TraversalGraph, "evaluate", record)
    world = SimpleNamespace(player=1)
    items = {"Fire Ability", "Source access item", "Other source item"}
    state = SimpleNamespace(has=lambda name, _: name in items, can_reach_region=lambda name, _: name == "Other source")
    rule = rules.witness_access_rule(world, SourcePolicy({"mode": 0}), (first, second), True,
                                    retries=False, advanced=False, shared_route_items=shared)
    assert rule(state)
    expected = items if shared else {"Fire Ability", "Other source item"}
    assert seen == [("Other source", expected, True, {"allow_documented_retries": False, "advanced_logic": False})]
    items.remove("Fire Ability")
    assert not rule(state)


def test_region_dependent_permission_promotion_uses_catalog_not_item_whitelist(monkeypatch):
    from argparse import Namespace

    from BaseClasses import CollectionState, ItemClassification, MultiWorld

    from .. import KirbyAmWorld

    multiworld = MultiWorld(1)
    multiworld.game[1] = KirbyAmWorld.game
    multiworld.player_name = {1: "Permission lifecycle"}
    multiworld.set_seed(773)
    args = Namespace()
    overrides = {"ability_randomization_mode": 0, "ability_gating": True, "accessibility": "minimal"}
    for name, option in KirbyAmWorld.options_dataclass.type_hints.items():
        setattr(args, name, {1: option.from_any(overrides.get(name, option.default))})
    multiworld.set_options(args)
    world = multiworld.worlds[1]
    multiworld.state = CollectionState(multiworld)
    world.generate_early()

    # Exercise the documented region gate with an unlisted useful-by-default
    # ability. Update the compiled declaration only, not the rule evaluator.
    target = {"from_region": "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_MID",
              "to_region": "REGION_RAINBOW_ROUTE/ROOM_1_06_LOWER_CHEST"}
    fighter_code = world.item_name_to_id["Fighter Ability"]
    routes, by_code = rules._progression_permissions()
    monkeypatch.setattr(rules, "_progression_permissions", lambda: (
        {**routes, "test_fighter_region": {"entrance_exists": target}},
        {**by_code, fighter_code: ("test_fighter_region",)},
    ))
    for _ in range(2):
        fighter = world.create_item("Fighter Ability")
        assert fighter.classification == ItemClassification.useful
        multiworld.push_precollected(fighter)
    assert multiworld.state.count("Fighter Ability", 1) == 0

    world.create_regions()
    world.set_rules()
    assert multiworld.state.count("Fighter Ability", 1) == 2
    assert all(item.advancement for item in multiworld.precollected_items[1] if item.code == fighter_code)



@pytest.mark.parametrize("ability,seed,options,source_key,witness", [
    pytest.param("Missile", 1169, {"advanced_logic": 1, "area_keys": 1}, "BANG_BANG",
                 None, id="missile-wheel-race"),
    pytest.param("Ice", 149, {"ability_randomization_no_ability_weight": 0, "minimum_health": 1,
                             "maximum_health": 1}, "WADDLE_DOO",
                 ("bomb_517_chocolate", "hub2_ice_entry"), id="ice-chocolate"),
    pytest.param("Fighter", 39, {"ability_randomization_no_ability_weight": 0, "minimum_health": 1,
                                "maximum_health": 1}, "WADDLE_DOO",
                 ("bomb_517_chocolate", "hub2_fighter_entry"), id="fighter-chocolate"),
])
@pytest.mark.parametrize("gating", [0, 1], ids=["ungated", "gated"])
def test_placed_unlock_classification_matches_supported_access(
    monkeypatch, tmp_path, ability, seed, options, source_key, witness, gating,
):
    """The fixed roster, actual filled item and reconstructed rule agree."""
    import json

    import Main
    from BaseClasses import CollectionState, ItemClassification

    from .. import KirbyAmWorld
    from ..data import data
    from ..traversal_data import room_traversal_graph
    from ..wheel_traversal import RACE_ENTRANCE, missile_graph
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
    from .test_universal_tracker import reconstruct

    games = []
    main = Main.main

    def capture(*args, **kwargs):
        world = main(*args, **kwargs)
        games.append(world)
        return world

    monkeypatch.setattr(Main, "main", capture)
    cfg = tmp_path / "Kirby.yaml"
    cfg.write_text(json.dumps({
        "name": "Ability Contract", "game": KirbyAmWorld.game,
        KirbyAmWorld.game: {
            "ability_randomization_mode": 1, "ability_randomization_statues": 0,
            "random_starting_mirror": 0, "accessibility": "full", "ability_gating": gating,
            **options,
        },
    }), encoding="utf-8")
    archive = generate_archive_from_fixture(cfg, tmp_path / "output", seed=seed)
    slot = load_multidata_from_archive(archive)["slot_data"][1]
    original, = games
    tracker = reconstruct(json.loads(json.dumps(slot)))

    name = f"{ability} Ability"
    location_key = ("MINOR_CHEST_RAINBOW_ROUTE_1_06_UPPER" if ability == "Missile"
                    else "MINOR_CHEST_SPRAY_PAINT_12")
    assert any(loc.address == data.locations[location_key].location_id for loc in original.get_locations(1))
    placed = [loc.item for loc in original.get_filled_locations()
              if loc.item is not None and (loc.item.player, loc.item.name) == (1, name)]
    assert len(placed) == gating
    assert not placed or placed[0].advancement

    graph = missile_graph() if witness is None else room_traversal_graph(*witness)
    for mw in (original, tracker):
        world = mw.worlds[1]
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant(source_key, lambda _: True).guaranteed == {ability}
        gate = (mw.get_entrance(RACE_ENTRANCE, 1) if ability == "Missile"
                else mw.get_location(data.locations[location_key].label, 1))

        state = CollectionState(mw)
        state.can_reach_region = lambda region, player: region == graph.access_region
        assert gate.access_rule(state) is (not gating)
        item = world.create_item(name)
        assert item.advancement is bool(gating)
        if gating:
            useful_only = world.create_item(name)
            useful_only.classification = ItemClassification.useful
            state.collect(useful_only, prevent_sweep=True)
            assert not state.has(name, 1)
            assert not gate.access_rule(state)

            state.collect(placed[0] if mw is original else item, prevent_sweep=True)
            assert state.has(name, 1)
            assert gate.access_rule(state)

        state.can_reach_region = lambda region, player: False
        assert not gate.access_rule(state)
