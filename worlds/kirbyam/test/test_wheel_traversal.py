"""The exact108 race uses obtainable equipment, never an unlock alone."""

from pathlib import Path
from contextlib import ExitStack
from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from BaseClasses import CollectionState
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..data import format_region_label
from ..traversal import STANDARD_CARRY_LIMIT, Grant, SourcePolicy
from ..traversal_data import graph_items, room_traversal_graph
from ..master_source import CENTRAL_REGION
from ..wheel_traversal import (
    COPY_ROOM_REGION, HUB_SWITCH_LABELS, LOCAL_SOURCE_REGION, RACE, RACE_ENTRANCE, wheel_graph,
)
from .test_mini_traversal import make_world
from .test_universal_tracker import reconstruct


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("statues", [0, 1])
@pytest.mark.parametrize("gating", [0, 1])
def test_all_mode_statue_fallback_uses_actual_assignment(mode: int, statues: bool, gating: bool) -> None:
    world = make_world(mode, gating, ability_randomization_statues=statues,
                       ability_randomization_no_ability_weight=100)
    policy = SourcePolicy(world._enemy_copy_ability_policy, bool(statues))
    reachable = []
    for witness in RACE["graphs"]:
        graph = room_traversal_graph(RACE["id"], witness, True)
        # Source feasibility resampling may put Wheel on a970-only statue
        # (for example Smash). The statues toggle does not guarantee that the
        # ordinary hub graph has a provider; production ORs the graph alternatives.
        providers = []
        for source in graph.placements:
            grant = policy.grant(source.source_key, lambda _: True)
            providers.append("Wheel" in grant.guaranteed or bool(
                source.renewable and source.retry_evidence and grant.randomized and "Wheel" in grant.abilities))
        expected = any(providers)
        items = graph_items(graph)
        actual = graph.evaluate(policy, items | {"Wheel Ability"}, gating,
                                allow_documented_retries=True).reaches("chest")
        assert actual == expected, witness  # Also reject a hub with no actual Wheel source.
        assert graph.evaluate(policy, items, gating,
                              allow_documented_retries=True).reaches("chest") == (expected and not gating)
        reachable.append(actual)
    assert any(reachable)


@pytest.mark.parametrize("gating", [0, 1], ids=["native-profile", "gated-control"])
def test_exact_fixed_hot_head_wheel_route_matches_generator_and_tracker(monkeypatch, tmp_path, gating):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .test_traversal import policy

    options = dict(random_starting_mirror=0, advanced_logic=0, goal="defeat_any_area_boss",
                   area_keys=0, ability_gating=gating, ability_randomization_mode=1,
                   ability_randomization_no_ability_weight=0, ability_randomization_statues=0,
                   ability_randomization_passive_enemies=0, ability_randomization_minibosses=1,
                   room_sanity=0, accessibility="minimal")
    original, decoded, _ = _generate(monkeypatch, tmp_path, 473, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert 3960567 in locations

    local = room_traversal_graph(RACE["id"], "local_fixed_hot_head_wheel")
    assert format_region_label(local.access_region) == LOCAL_SOURCE_REGION == format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_07")
    assert not RACE.get("enforce_standard_carry_limit") and not graph_items(local)
    source, = local.placements
    assert (source.identity, source.source_key, source.renewable) == ("0x088B7144", "HOT_HEAD", False)
    assert local.required_guaranteed_source == ("HOT_HEAD", "Wheel") and local.requires_fixed_grant
    rooms = {node.key: node.room for node in local.nodes}
    approach, race = local.routes
    assert approach.room_transition and approach.required_equipment == {"Normal"}
    assert (rooms[approach.source], rooms[approach.target]) == (140, 108)
    assert rooms[source.node] == rooms[race.source] == rooms[race.target] == 108
    assert race.capability == "wheel_race" and race.allowed_abilities == {"Wheel"}
    assert not any(edge.resets_room_instance for edge in local.routes)

    def probe(items, region=LOCAL_SOURCE_REGION):
        return SimpleNamespace(has=lambda name, player: name in items,
                               can_reach_region=lambda name, player: name == region)

    owned = frozenset({"Wheel Ability"})
    original_grant = SourcePolicy.grant

    def hot_head_only(self, key, permit, native_grants=(), *, native_room=None):
        if key == "HOT_HEAD":
            return original_grant(self, key, permit, native_grants, native_room=native_room)
        return Grant(frozenset())

    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        state, checks, goal = _swept_state(multiworld)
        assert (checks, goal) == (locations, True)
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("HOT_HEAD", lambda _: True).guaranteed == {"Wheel"}
        entrance = multiworld.get_entrance(RACE_ENTRANCE, 1)
        chest = next(loc for loc in multiworld.get_locations(1) if loc.address == 3960567)
        assert entrance.can_reach(state) and chest.can_reach(state)
        result = local.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(position.node == "chest" and position.equipped == "Wheel"
                   and position.carried_room_transitions == 0 for position in result.positions)
        assert not replace(local, placements=()).evaluate(
            resolver, owned, bool(gating), advanced_logic=False).reaches("chest")

        with monkeypatch.context() as isolated:
            isolated.setattr(SourcePolicy, "grant", hot_head_only)
            assert entrance.access_rule(probe(owned))
            assert not entrance.access_rule(probe(owned, format_region_label(RACE["region"])))
            assert entrance.access_rule(probe(frozenset())) is not bool(gating)
            isolated.setattr(SourcePolicy, "grant", lambda *args, **kwargs: Grant(frozenset()))
            assert not entrance.access_rule(probe(owned))

        with monkeypatch.context() as cut:
            cut.setattr(entrance, "access_rule", lambda _: False)
            independent, checks, _ = _swept_state(multiworld)
            assert independent.can_reach_region(LOCAL_SOURCE_REGION, 1)
            assert 3960567 not in checks and not chest.can_reach(independent)

    for wrong in (policy(0), policy(1, pool=["Fire"]), policy(1, pool=["Wheel"], weight=100),
                  policy(2, pool=["Wheel"])):
        assert not local.evaluate(wrong, owned, bool(gating), allow_documented_retries=True).reaches("chest")
    assert wheel_graph(False).evaluate(policy(0), owned, bool(gating),
                                      advanced_logic=False).reaches("chest")


def test_only_audited_return_resets_room_and_retains_wheel() -> None:
    graph = wheel_graph(False)
    resets = [route for route in graph.routes if route.resets_room_instance]
    assert len(resets) == 1
    rooms = {node.key: node.room for node in graph.nodes}
    assert (rooms[resets[0].source], rooms[resets[0].target]) == (110, 108)
    from ..traversal_data import room_traversal_targets
    payload = room_traversal_targets("wheel")[0]["graphs"]["local"]
    assert "unoccupied" in next(row["reset_evidence"] for row in payload["routes"]
                                if row.get("room_instance") == "reset")
    result = graph.evaluate(SourcePolicy({"mode": 0}), frozenset({"Wheel Ability"}), True)
    assert any(position.node == "chest" and position.equipped == "Wheel" for position in result.positions)


def test_970_needs_its_item_even_with_all_physical_switches_and_other_items() -> None:
    world = make_world(2, True, ability_randomization_statues=False,
                       ability_randomization_no_ability_weight=100)
    state = CollectionState(world.multiworld)
    for name in world.item_name_to_id:
        if name != "Copy Ability Room":
            state.collect(world.create_item(name), prevent_sweep=True)
    graph = wheel_graph(True)
    from ..traversal_data import has_graph_access
    assert graph.unavailable_reason is None
    assert not graph.requires_all_hub_switches
    with ExitStack() as stack:
        for name in HUB_SWITCH_LABELS:
            stack.enter_context(patch.object(world.multiworld.get_location(name, 1), "can_reach", return_value=True))
        assert not has_graph_access(world, state, graph)
        target = world.multiworld.get_entrance(RACE_ENTRANCE, 1)
        assert not target.access_rule(state)
        state.collect(world.create_item("Copy Ability Room"), prevent_sweep=True)
        assert has_graph_access(world, state, graph)
        assert target.access_rule(state)


def test_normal_race_witnesses_are_not_wheel_gated() -> None:
    world = make_world(0, True)
    state = CollectionState(world.multiworld)
    assert not state.has("Wheel Ability", 1)
    # Candy16 Music Scores is a tested Normal route, unrelated to108's rule.
    from ..data import data
    location = world.multiworld.get_location(data.locations["MINOR_CHEST_MUSIC_NOTE_07"].label, 1)
    assert location.access_rule(state)


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("statues", [0, 1])
@pytest.mark.parametrize("gating", [0, 1])
@pytest.mark.parametrize("room_sanity", [0, 1])
def test_wheel_and_mini_archive_accessibility(
        tmp_path: Path, monkeypatch, mode: int, statues: bool, gating: bool, room_sanity: int) -> None:
    from .. import check_accessibility
    from ..logic_aware_shuffle import KirbyAmRoom16SourceError
    validated, validate = [], check_accessibility.validate_all_checks

    def capture_validation(multiworld, players):
        validated.append(multiworld)
        return validate(multiworld, players)

    monkeypatch.setattr(check_accessibility, "validate_all_checks", capture_validation)
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
    player = tmp_path / "player.yaml"
    player.write_text(
        "name: Traversal\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        f"  ability_randomization_mode: {mode}\n  ability_randomization_statues: {statues}\n"
        f"  ability_gating: {gating}\n  ability_randomization_no_ability_weight: 100\n"
        f"  room_sanity: {room_sanity}\n", encoding="utf-8",
    )
    seed = 1041 + mode * 4 + statues * 2 + gating
    if room_sanity and mode == 1:
        # Shuffled with 100% no-ability weight retains the finite-source refusal.
        reason = "100% no-ability weight"
        with pytest.raises(KirbyAmRoom16SourceError, match=f"Room 16, but .*{reason}"):
            generate_archive_from_fixture(player, tmp_path / "output", seed=seed)
        assert not validated
        assert not tuple((tmp_path / "output").glob("*.zip"))
        return
    archive = generate_archive_from_fixture(player, tmp_path / "output", seed=seed)
    decoded = load_multidata_from_archive(archive)
    starts = decoded["precollected_items"][1]
    pool = {entry[0] for entry in decoded["locations"][1].values()}
    assert 3860107 not in starts and (3860107 in pool) == bool(gating)
    assert 3860102 not in starts and (3860102 in pool) == bool(gating)
    assert 3860103 not in starts and 3860108 not in starts
    assert 3860104 not in starts and 3860123 not in starts
    assert (3860104 in pool) == bool(gating)
    assert (3860123 in pool) == bool(gating)
    assert (3860103 in pool) == bool(gating)
    assert (3860108 in pool) == bool(gating)


def test_all_indirect_source_regions_are_registered() -> None:
    from ..wheel_traversal import LOCAL_SOURCE_REGION
    world = make_world(0, True)
    entrance = world.multiworld.get_entrance(RACE_ENTRANCE, 1)
    expected = {world.multiworld.get_region(name, 1)
                for name in (LOCAL_SOURCE_REGION, format_region_label(CENTRAL_REGION), COPY_ROOM_REGION)}
    assert all(entrance in world.multiworld.indirect_connections.get(region, set()) for region in expected)


def test_missile_alternative_requires_advanced_and_independent_source_side():
    from ..wheel_traversal import missile_graph

    witness = missile_graph()
    source, = witness.placements
    assert source.identity == "room:503/template:0x088B8E64"
    for advanced in (False, True):
        world = make_world(0, False, advanced_logic=advanced, area_keys=1)
        state = CollectionState(world.multiworld)
        entrance = world.multiworld.get_entrance(RACE_ENTRANCE, 1)
        with patch.object(state, "can_reach_region", side_effect=lambda n, _: n == format_region_label(witness.access_region)):
            assert entrance.access_rule(state) is advanced
        with patch.object(state, "can_reach_region", side_effect=lambda n, _: n == format_region_label(RACE["region"])):
            assert not entrance.access_rule(state)
        with patch.object(state, "can_reach_region", side_effect=lambda n, _: n == LOCAL_SOURCE_REGION):
            assert entrance.access_rule(state)  # Existing Wheel alternative stays Standard.


@pytest.mark.parametrize(("mode", "advanced", "keys", "expected_with_permission"), [
    (0, 1, 1, True), (0, 0, 1, False), (0, 1, 0, False), (2, 1, 1, False),
])
def test_missile_gating_requires_permission_in_supported_profiles(mode, advanced, keys, expected_with_permission):
    from ..wheel_traversal import missile_graph

    world = make_world(mode, True, advanced_logic=advanced, area_keys=keys)
    state = CollectionState(world.multiworld)
    entrance = world.multiworld.get_entrance(RACE_ENTRANCE, 1)
    with patch.object(state, "can_reach_region", side_effect=lambda n, _: n == format_region_label(missile_graph().access_region)):
        assert not entrance.access_rule(state)
        state.collect(world.create_item("Missile Ability"), prevent_sweep=True)
        assert entrance.access_rule(state) is expected_with_permission


def test_missile_witness_depends_on_real_equipment_and_award():
    from dataclasses import replace
    from ..data import data
    from ..data import SPECIAL_ROUTE_PROFILES
    from ..wheel_traversal import missile_graph

    graph = missile_graph()
    profile = SPECIAL_ROUTE_PROFILES["rainbow_wheel_race_missile"]
    location = data.locations[profile["check"]]
    assert location.location_id == profile["location_id"] == 3960567
    assert location.source_rom_offset == 0x008B7288
    target, = graph.required_targets
    policy = SourcePolicy({"mode": 0})
    assert graph.evaluate(policy, frozenset(), False).reaches(target)
    assert not replace(graph, placements=()).evaluate(policy, frozenset({"Missile Ability"}), False).reaches(target)
    assert not replace(graph, routes=graph.routes[:-1]).evaluate(policy, frozenset(), False).reaches(target)


@pytest.mark.parametrize("mode", [0, 1, 2], ids=["off", "shuffle", "completely-random"])
def test_copy_room_wheel_access_and_carry_limit_are_distinct(mode: int) -> None:
    generated = setup_multiworld(KirbyAmWorld, seed=773, options={
        "ability_randomization_mode": mode, "ability_gating": 1, "ability_randomization_statues": 1,
        "ability_randomization_no_ability_weight": 100, "room_sanity": 0, "random_starting_mirror": 0,
        "advanced_logic": 0,
    }).worlds[1]
    rebuilt = reconstruct(json.loads(json.dumps(generated.fill_slot_data()))).worlds[1]
    copy_access = "Copy Ability Room"
    permission = "Wheel Ability"
    east = "Rainbow Route East - Hub Connection"
    long = wheel_graph(True)

    rooms = {node.key: node.room for node in long.nodes}
    crossings = [(rooms[route.source], rooms[route.target]) for route in long.routes
                 if rooms[route.source] != rooms[route.target]]
    assert crossings == [(970, 801), (801, 190), (190, 140), (140, 108), (108, 110), (110, 108)]
    wheel, = (source for source in long.placements if source.source_key == "STATUE:353904")
    assert rooms[wheel.node] == 970 and wheel.identity.endswith("0x088D6078")

    for world in (generated, rebuilt):
        assert world._enemy_copy_ability_policy["mode"] == mode
        entrance = world.multiworld.get_entrance(RACE_ENTRANCE, 1)
        policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert policy.grant(wheel.source_key, lambda _: True, native_room=970).guaranteed == {"Wheel"}

        for names, open_room, can_race in (
            ((east, permission), False, False),
            ((east, copy_access), True, False),
            ((east, copy_access, permission), True, True),
        ):
            state = CollectionState(world.multiworld)
            for item in names:
                state.collect(world.create_item(item), prevent_sweep=True)
            assert state.can_reach_region(COPY_ROOM_REGION, 1) is open_room
            # Select the real production Copy Room branch without crediting the
            # independent Wheelie or hub-statue source, either of which may work.
            only_copy_room = SimpleNamespace(
                has=state.has,
                can_reach_region=lambda name, player: (
                    name == COPY_ROOM_REGION and state.can_reach_region(name, player)),
            )
            assert entrance.access_rule(only_copy_room) is can_race

        # The production Wheel wrapper does not yet opt into this cutoff.
        # Exercise the actual recorded graph with the Standard evaluator and no new routes.
        owned = frozenset({east, permission, copy_access})
        standard = long.evaluate(policy, owned, True, advanced_logic=False)
        assert any(position.node == "step6" and position.equipped == "Wheel"
                   and position.carried_room_transitions == STANDARD_CARRY_LIMIT + 1
                   for position in standard.positions)
        assert not standard.reaches("chest")
        assert long.evaluate(policy, owned, True, advanced_logic=True).reaches("chest")


def test_native_wheelie_three_crossing_route_is_standard_positive_control() -> None:
    graph = wheel_graph(False)
    standard = graph.evaluate(SourcePolicy({"mode": 0}), graph_items(graph) | {"Wheel Ability"},
                              True, advanced_logic=False)
    assert any(position.node == "chest" and position.equipped == "Wheel"
               and position.carried_room_transitions == STANDARD_CARRY_LIMIT
               for position in standard.positions)
