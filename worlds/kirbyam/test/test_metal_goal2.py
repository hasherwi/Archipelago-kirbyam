"""Batafire source, defeat boundary and the isolated native176 Burning move."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from BaseClasses import CollectionState, ItemClassification

from .. import traversal, traversal_rules as rules
from ..data import data, format_entrance_label, format_region_label
from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from ..traversal import METAL_BREAKING_ABILITIES, Position, SourcePolicy
from ..traversal_data import room_traversal_graph, room_traversal_targets
from .test_mini_traversal import make_world
from .test_traversal import policy


TARGET = "metal_176_goal2_drink"
LOCATION = "MINOR_CHEST_RAINBOW_ROUTE_1_GOAL_2_OBJECT_01"
OWNER = "REGION_RAINBOW_ROUTE/ROOM_1_GOAL_2"


def simulate_burning_gating(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test the later permission contract without changing production options."""
    gateable = tuple(sorted(set(GATEABLE_ENEMY_COPY_ABILITIES) | {"Burning"}))
    monkeypatch.setattr(traversal, "GATEABLE_ENEMY_COPY_ABILITIES", gateable)


@pytest.mark.parametrize("mode,minibosses,pool,weight,applies", [
    (0, True, None, 0, True),
    (1, False, ["Smash"], 0, True),
    (2, False, ["Smash"], 100, True),
    (1, True, ["Burning"], 0, True),
    (1, True, ["Smash"], 0, True),
    (1, True, ["Bomb"], 0, False),
    (2, True, ["Burning"], 0, True),
    (2, True, ["Burning", "Smash"], 0, False),
    (2, True, ["Burning", "Bomb"], 0, False),
    (2, True, ["Burning"], 50, False),
    (2, True, ["Burning"], 100, False),
])
@pytest.mark.parametrize("simulate_future_gate", [False, True])
def test_batafire_policy_and_permission_binding(
    monkeypatch: pytest.MonkeyPatch, mode: int, minibosses: bool, pool: list[str] | None,
    weight: int, applies: bool, simulate_future_gate: bool,
) -> None:
    if simulate_future_gate:
        simulate_burning_gating(monkeypatch)
    resolver = policy(mode, minibosses=minibosses, pool=pool, weight=weight)
    row = next(row for row in room_traversal_targets("metal") if row["id"] == TARGET)
    assert rules.target_applies(row, resolver)  # All assignments now require a reviewed OR witness.
    monkeypatch.setattr(rules, "extra_traversal_targets", lambda: (row,))
    assert rules.static_extra_witness(resolver)

    def original(state: Any) -> bool:
        return bool(state.base_rule)

    target = SimpleNamespace(access_rule=original)
    world = SimpleNamespace(
        player=1, _enemy_copy_ability_policy=resolver.policy,
        _ability_gating_enabled=lambda: True, _area_keys_enabled=lambda: False,
        options=SimpleNamespace(ability_randomization_statues=SimpleNamespace(value=False)),
        multiworld=SimpleNamespace(get_location=lambda name, player: target),
    )
    rules.install_extra_traversal_rules(world)
    owned: set[str] = set()
    state = SimpleNamespace(base_rule=True, has=lambda item, player: item in owned,
                            can_reach_region=lambda region, player: False)
    assert not target.access_rule(state)  # Burning permission is now gated in production.
    owned.add("Burning Ability")
    assert target.access_rule(state) is (applies and not (minibosses and pool == ["Smash"]))
    owned.add("Smash Ability")
    assert target.access_rule(state) is applies  # Mixed finite outcomes remain uncertain.
    state.base_rule = False
    assert not target.access_rule(state)


def test_source_and_defeat_approach_cannot_be_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    simulate_burning_gating(monkeypatch)
    graph = room_traversal_graph(TARGET, "local")
    resolver = SourcePolicy({"mode": 0})
    owned = frozenset({"Burning Ability"})
    assert graph.starts == (Position(TARGET + ":entry"),)
    assert len(graph.nodes) == 4 and len(graph.routes) == 3
    source, = graph.placements
    assert source.node == TARGET + ":defeated_arena"
    assert source.source_key == "BATAFIRE" and source.identity == "0x088BAE50"
    assert not source.renewable and not source.retry_evidence
    assert all(not edge.room_transition and edge.opens is None for edge in graph.routes)
    assert not graph.evaluate(resolver, frozenset(), True).reaches(TARGET + ":chest")
    assert graph.evaluate(resolver, owned, True).reaches(TARGET + ":chest")
    for blocked in (
        replace(graph, placements=()),
        replace(graph, placements=(replace(source, node=TARGET + ":chest"),)),
        replace(graph, routes=graph.routes[1:]),
        replace(graph, starts=(Position(TARGET + ":launch"),)),
    ):
        assert not blocked.evaluate(resolver, owned, True).reaches(TARGET + ":chest")


@pytest.mark.parametrize("ability", sorted(METAL_BREAKING_ABILITIES))
def test_only_reviewed_dry_burning_sequence(ability: str) -> None:
    graph = room_traversal_graph(TARGET, "local")
    isolated = replace(graph, placements=(), starts=(Position(TARGET + ":launch", ability),))
    resolver = SourcePolicy({"mode": 0})
    assert isolated.evaluate(resolver, frozenset(), True).reaches(TARGET + ":chest") is (ability == "Burning")
    swimming = replace(isolated, routes=tuple(
        replace(edge, water_state="swimming") if edge.capability else edge for edge in isolated.routes))
    assert not swimming.evaluate(resolver, frozenset(), True).reaches(TARGET + ":chest")
    reverse = replace(graph, starts=(Position(TARGET + ":chest"),))
    assert not reverse.evaluate(resolver, frozenset(), True).reaches(TARGET + ":defeated_arena")


def test_simulated_future_burning_unlock_cannot_unlock_its_own_chest(monkeypatch: pytest.MonkeyPatch) -> None:
    simulate_burning_gating(monkeypatch)
    world = make_world(0, 1)
    multiworld = world.multiworld
    target = multiworld.get_location(data.locations[LOCATION].label, 1)
    item = world.create_item("Burning Ability")
    assert item.classification == ItemClassification.progression
    target.place_locked_item(item)
    multiworld.get_region("Menu", 1).connect(multiworld.get_region(format_region_label(OWNER), 1))
    state = CollectionState(multiworld)
    while state.has("Burning Ability", 1):
        state.remove(world.create_item("Burning Ability"))
    assert state.can_reach_region(format_region_label(OWNER), 1)
    state.sweep_for_advancements(locations=[target])
    assert not state.has("Burning Ability", 1) and not target.can_reach(state)
    assert target not in state.advancements
    exit_ = multiworld.get_entrance(format_entrance_label(OWNER, "REGION_RAINBOW_ROUTE/ROOM_1_CENTRAL_CIRCLE"), 1)
    assert exit_.access_rule(state)
    state.collect(world.create_item("Burning Ability"), prevent_sweep=True)
    assert target.can_reach(state)
    state.sweep_for_advancements(locations=[target])
    assert target in state.advancements


def test_acceptance_discloses_post_defeat_boundary_substitute() -> None:
    path = Path(__file__).parents[1] / "dev-docs/ordinary-176-burning-acceptance.json"
    record = json.loads(path.read_text())
    assert record["target"] == LOCATION and record["room"] == 176
    assert "NOT a combined actual Batafire defeat/acquisition replay" in record["evidence_level"]
    assert record["entry_approach"]["transition"]["source_room"] == 175
    assert all(run["writes"] == [] for run in record["entry_approach"]["runs"])
    source = record["native_source_contract"]
    assert source["ability_table_rom_offset"] == "0x351BD6" and source["ability_table_u16"] == 3
    boundary = record["arena_release_contract"]
    assert boundary["shared_room_state_slot"] == 1 and boundary["native_unk22"] == 2
    fields = source["native_template_fields"]
    assert fields == {"unk2": 0, "unk3": 6, "unk4": 1}
    assert fields["unk2"] or fields["unk3"] != 31
    assert fields["unk4"] == boundary["native_template_fields"]["unk4"] == 1
    assert "clamped atx248" in boundary["negative_control"]
    isolated = record["isolated_post_defeat_burning_to_chest"]
    assert "not a tested defeat event" in isolated["fixture_changes"][-1]
    assert isolated["run"]["writes"] == []
    assert isolated["observations"][-2]["metal_remaining"] == 0
    chest = isolated["observations"][-1]
    assert chest["native_flag"] == 9 and chest["event_counter"] == 1
    assert chest["event_ring_first"] == "0x088BAEE0"


def test_actual_batafire_replay_binds_native_chest_not_randomized_grants() -> None:
    path = Path(__file__).parents[1] / "dev-docs/ordinary-176-burning-acceptance.json"
    replay = json.loads(path.read_text(encoding="utf-8"))["native_defeat_and_swallow_replay"]
    source, endpoint = replay["source"], replay["endpoint"]
    assert (source["batafire_template"], source["copy_result"]) == ("0x088BAE50", "Burning")
    assert (source["starting_hp"], source["ending_hp"], source["hit_count"]) == (30, 0, 15)
    assert (replay["location_id"], endpoint["chest_template"], endpoint["native_flag"]) == (
        3960583, "0x088BAEE0", 9,
    )
    assert replay["repeat_equal"] and not endpoint["ap_ack"]
    assert replay["damage_guard"]["enabled_intervals"][-1][1] < int(next(iter(endpoint["remaining_tiles_by_frame"])))
    assert list(endpoint["remaining_tiles_by_frame"].values()) == [4, 2, 0]
    assert replay["controls"] == {
        "omit_burning_attack": {"remaining_tiles": 6, "native_flag_set": False},
        "omit_chest_up": {"remaining_tiles": 0, "native_flag_set": False},
    }


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_fixed_batafire_hammer_generation_and_tracker(tmp_path, monkeypatch, gating, keys):
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 105100, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)
    graph = room_traversal_graph(TARGET, "local_fixed_hammer", bool(keys))
    owned = frozenset({"Hammer Ability"})
    end = TARGET + ":chest"
    assert 3960583 in locations
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        resolver = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)
        assert resolver.grant("BATAFIRE", lambda _: True).guaranteed == {"Hammer"}
        assert not room_traversal_graph(TARGET, "local").evaluate(resolver, owned, bool(gating)).reaches(end)
        assert graph.evaluate(resolver, owned, bool(gating), advanced_logic=False).reaches(end)
        assert graph.evaluate(resolver, frozenset(), bool(gating)).reaches(end) is (not gating)
        assert not replace(graph, placements=()).evaluate(resolver, owned, False).reaches(end)
    source, = graph.placements
    assert source.identity == "0x088BAE50"
    assert graph.required_targets == {end}
    assert all(not edge.room_transition for edge in graph.routes)


@pytest.mark.parametrize("mode,pool", [(0, ["Hammer"]), (1, ["Smash"]), (2, ["Hammer"])])
def test_hammer_alternative_does_not_infer_a_live_or_other_grant(mode, pool):
    resolver = policy(mode, minibosses=True, pool=pool, weight=0)
    graph = room_traversal_graph(TARGET, "local_fixed_hammer")
    assert not graph.evaluate(resolver, frozenset(), False, allow_documented_retries=True).reaches(TARGET + ":chest")


def test_fixed_hammer_native_reward_and_omissions() -> None:
    path = Path(__file__).parents[1] / "dev-docs/ordinary-176-burning-acceptance.json"
    row = json.loads(path.read_text(encoding="utf-8"))["fixed_shuffle_hammer"]
    assert row["positive_repeats_identical"] and row["native_room"] == 176
    assert row["fixed_shuffle_seed"] == 105100 and row["grant"] == "Hammer"
    assert row["defeated_frame"] < row["swallow_frame"] < row["guard_disabled_frame"] < min(row["tile_change_frames"])
    assert max(row["tile_change_frames"]) < row["chest_frame"] and row["native_flag"] == 9
    assert row["omission_controls"] == {
        "omit_all_hammer_swings": {"remaining_metal": 6, "chest": False},
        "omit_chest_up": {"remaining_metal": 0, "chest": False},
    }


@pytest.mark.parametrize("gating,keys", [(0, 0), (1, 1)])
def test_giant_rocky_throw_needs_independent_175_and_defeated_batafire(tmp_path, monkeypatch, gating, keys):
    from types import SimpleNamespace

    from ..traversal_rules import witness_access_rule
    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=0, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 173, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    locations = frozenset(decoded["locations"][1])
    assert 3960583 in locations
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (locations, True)
    graph = room_traversal_graph(TARGET, "short_giant_rocky_throw", bool(keys))
    access = "REGION_RAINBOW_ROUTE/ROOM_1_19"
    assert graph.access_region == access
    source, payload = graph.placements
    assert (source.source_key, source.identity) == ("GIANT_ROCKY", "0x088BABC0")
    assert (payload.source_key, payload.identity) == ("BATAFIRE", "0x088BAE50")
    defeat, bank = graph.routes[-2:]
    assert defeat.target == payload.node == bank.source
    assert defeat.required_equipment == {"Throw"}
    assert bank.uses_object == payload.identity and bank.capability == "metal_throw" and bank.water_state == "dry"
    assert bank.opens is None and not any(route.source == bank.target for route in graph.routes)
    permission = "Throw Ability"
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        policy_snapshot = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, policy_snapshot)
        assert resolver.grant("GIANT_ROCKY", lambda _: True).guaranteed == {"Throw"}
        assert world.create_item(permission).advancement is bool(gating)
        if gating:
            with monkeypatch.context() as wrong:
                wrong.setattr(world, "_enemy_copy_ability_policy", policy(0).policy)
                assert not world.create_item(permission).advancement
                wrong.setattr(world, "_enemy_copy_ability_policy", policy(2, pool=["Throw", "Beam"]).policy)
                assert not world.create_item(permission).advancement
        state = SimpleNamespace(has=lambda name, player: name == permission,
                                can_reach_region=lambda region, player: region == format_region_label(access))
        real = witness_access_rule(world, resolver, (graph,), bool(gating), retries=False, advanced=False)
        assert real(state)
        state.can_reach_region = lambda region, player: region == format_region_label("REGION_RAINBOW_ROUTE/ROOM_1_GOAL_2")
        assert not real(state)
        state.can_reach_region = lambda region, player: region == format_region_label(access)
        state.has = lambda *args: False
        assert real(state) is not bool(gating)
        owned = frozenset({permission})
        positions = graph.evaluate(resolver, owned, bool(gating), advanced_logic=False).positions
        assert any(pos.node == bank.target and pos.equipped == "Throw" and pos.consumed == {
            source.identity, payload.identity} and pos.carried_room_transitions == 1 for pos in positions)
        assert not replace(graph, routes=tuple(r for r in graph.routes if r != defeat)).evaluate(
            resolver, owned, bool(gating), advanced_logic=False).reaches(bank.target)
        assert not replace(graph, routes=tuple(r for r in graph.routes if r != bank)).evaluate(
            resolver, owned, bool(gating), advanced_logic=False).reaches(bank.target)
        for wrong_resolver in (policy(0), policy(1, pool=["Hammer"]), policy(2, pool=["Throw"])):
            assert not graph.evaluate(wrong_resolver, owned, bool(gating),
                                      allow_documented_retries=True).reaches(bank.target)
