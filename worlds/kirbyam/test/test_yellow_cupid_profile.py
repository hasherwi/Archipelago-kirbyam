"""Yellow Paint generalized Cupid & statue witnesses replace the old fallback (#1206)."""
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from BaseClasses import CollectionState
from test.general import setup_multiworld

from .. import KirbyAmWorld
from ..data import data, format_region_label
from ..traversal import Placement, SourcePolicy
from ..traversal_data import graph_items, room_traversal_graph
from .support.source_policy import keep_historical_room16_assignment, set_rule_test_policy
from .test_traversal import policy

TARGET = "bomb_733_yellow"
LOCATION = "MINOR_CHEST_SPRAY_PAINT_02"
OWNER = "REGION_CARROT_CASTLE/ROOM_5_16"
SOURCE_514 = "REGION_CARROT_CASTLE/ROOM_5_14"
SOURCE_513 = "REGION_CARROT_CASTLE/ROOM_5_13__LOGIC__ENTRY_FROM_5_07"
COPY_ROOM = "REGION_COPY_ABILITY_ROOM/MAIN"

PROFILE_SEED14 = {
    "ability_randomization_mode": 1,
    "ability_gating": 0,
    "ability_randomization_statues": 0,
    "area_keys": 0,
    "room_sanity": 1,
    "advanced_logic": 0,
    "minimum_health": 6,
    "maximum_health": 6,
    "enemy_health_multiplier": 100,
}


@pytest.fixture(autouse=True)
def preserve_room16(monkeypatch: pytest.MonkeyPatch) -> None:
    keep_historical_room16_assignment(monkeypatch)


def make_world(**options: Any) -> KirbyAmWorld:
    return cast(KirbyAmWorld, setup_multiworld(KirbyAmWorld, seed=14, options={**PROFILE_SEED14, **options}).worlds[1])


@pytest.mark.parametrize("room_sanity", [0, 1])
@pytest.mark.parametrize("ability_gating", [0, 1])
def test_seed14_cupid_profile_works_with_or_without_gating(room_sanity: int, ability_gating: int) -> None:
    world = make_world(room_sanity=room_sanity, ability_gating=ability_gating)
    target = world.multiworld.get_location(data.locations[LOCATION].label, 1)
    state = CollectionState(world.multiworld)
    setattr(state, "can_reach_region", lambda name, player: name == format_region_label(OWNER))
    for item in ("Cupid Ability", "Progressive Cell Battery", "UFO Ability"):
        state.collect(world.create_item(item), prevent_sweep=True)
    assert not target.access_rule(state)
    setattr(state, "can_reach_region", lambda name, player: name == format_region_label(SOURCE_514))
    assert target.access_rule(state)
    for item in ("Cupid Ability", "Progressive Cell Battery", "UFO Ability"):
        state.remove(world.create_item(item))
    assert target.access_rule(state) is (not ability_gating)
    if ability_gating:
        for item in ("Progressive Cell Battery", "UFO Ability"):
            state.collect(world.create_item(item), prevent_sweep=True)
        assert not target.access_rule(state)
        state.collect(world.create_item("Cupid Ability"), prevent_sweep=True)
        assert target.access_rule(state)
    room_checks = [loc for loc in world.multiworld.get_locations(1)
                   if loc.parent_region is not None and loc.parent_region.name == format_region_label(OWNER)
                   and (getattr(loc, "key", None) or "").startswith("ROOM_")]
    assert len(room_checks) == room_sanity
    assert all(loc.access_rule(state) for loc in room_checks)


@pytest.mark.parametrize("gating", [False, True])
def test_two_finite_sources_and_normal_ladder_are_required(gating: bool) -> None:
    world = make_world()
    source_policy = SourcePolicy(world._enemy_copy_ability_policy)
    graph = room_traversal_graph(TARGET, "room14_cupid_entry")
    owned = frozenset({"Cupid Ability"}) if gating else frozenset()
    target, = graph.required_targets
    assert graph.access_region == SOURCE_514
    assert [p.identity for p in graph.placements] == ["0x088D4FC0", "0x088D4F9C"]
    assert all(not p.renewable and not p.retry_evidence for p in graph.placements)
    result = graph.evaluate(source_policy, owned, gating)
    assert result.reaches(target) and not result.retry_assumptions
    assert all({p.identity for p in graph.placements} <= position.consumed
               for position in result.positions if position.node == "bomb_733_yellow:lower_carry")
    upper, lower = graph.placements
    no_sources: tuple[tuple[Placement, ...], ...] = (
        (), (upper,), (lower,), (upper, replace(lower, identity=upper.identity)),
    )
    for sources in no_sources:
        assert not replace(graph, placements=sources).evaluate(source_policy, owned, gating).reaches(target)
    for source in (upper, lower):
        moved = tuple(replace(p, node=target) if p == source else p for p in graph.placements)
        assert not replace(graph, placements=moved).evaluate(source_policy, owned, gating).reaches(target)
    assert any(r.required_equipment == frozenset({"Normal"}) and r.target == lower.node
               for r in graph.routes)
    assert all(not r.recover_dropped_ability for r in graph.routes)
    assert [r.capability for r in graph.routes if r.capability] == [
        "bomb_733_cupid_upper_from_below", "bomb_733_cupid_lower_from_corridor"]


@pytest.mark.parametrize("mode", [0, 1, 2])
@pytest.mark.parametrize("area_keys", [0, 1])
@pytest.mark.parametrize("gating", [0, 1])
def test_general_cupid_and_statue_witnesses_without_pin_fallback(
    monkeypatch: pytest.MonkeyPatch, mode: int, area_keys: int, gating: int,
) -> None:
    resolver = policy(mode, pool=["Cupid", "Spark"] if mode > 0 else None, statues=(mode == 2))
    set_rule_test_policy(monkeypatch, lambda *a, **kw: resolver.policy)
    mw = setup_multiworld(KirbyAmWorld, seed=14, options={
        "ability_randomization_mode": mode, "ability_gating": gating, "area_keys": area_keys,
        "ability_randomization_statues": int(mode == 2), "accessibility": "minimal",
    })
    world = mw.worlds[1]
    target = mw.get_location(data.locations[LOCATION].label, 1)
    # 1. Room 5-13 Cupie works on Mode 0/1 (when Cupid is guaranteed) but not Mode 2 multi-ability pools.
    g_513 = room_traversal_graph(TARGET, "stock_cupid_5_13", bool(area_keys))
    assert g_513.access_region == SOURCE_513
    cupie_grant = SourcePolicy(resolver.policy, mode == 2).grant("CUPIE", lambda _: True).guaranteed
    cupie_guaranteed = mode == 0 or cupie_grant == {"Cupid"}
    s513 = CollectionState(mw)
    setattr(s513, "can_reach_region", lambda name, player: name == format_region_label(SOURCE_513))
    assert target.access_rule(s513) is (cupie_guaranteed and not gating)
    if gating:
        s513.collect(world.create_item("Cupid Ability"), prevent_sweep=True)
        assert target.access_rule(s513) is cupie_guaranteed

    # 2. Copy Ability Room statues work across modes (with retries in Mode 2) when hub/key items are owned.
    g_copy = room_traversal_graph(TARGET, "copy_room_statues", bool(area_keys))
    items_copy = graph_items(g_copy) | {"Cupid Ability"}
    scopy = CollectionState(mw)
    setattr(scopy, "can_reach_region", lambda name, player: name == format_region_label(COPY_ROOM))
    for item in items_copy:
        scopy.collect(world.create_item(item), prevent_sweep=True)
    assert target.access_rule(scopy)
    for missing in graph_items(g_copy):
        scopy.remove(world.create_item(missing))
        assert not target.access_rule(scopy)
        scopy.collect(world.create_item(missing), prevent_sweep=True)


def test_fail_closed_when_cupid_ufo_and_copy_room_are_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    resolver = policy(1, pool=["Spark"], statues=True)
    set_rule_test_policy(monkeypatch, lambda *a, **kw: resolver.policy)
    mw = setup_multiworld(KirbyAmWorld, seed=14, options={
        "ability_randomization_mode": 1, "ability_gating": 0, "ability_randomization_statues": 1,
        "accessibility": "minimal",
    })
    target = mw.get_location(data.locations[LOCATION].label, 1)
    state = CollectionState(mw)
    setattr(state, "can_reach_region", lambda *args: True)
    for item in mw.itempool:
        if item.name != "Copy Ability Room":
            state.collect(item, prevent_sweep=True)
    assert not target.access_rule(state)


@pytest.mark.parametrize("room_sanity,ability_gating", [(0, 0), (0, 1)])
def test_seed14_room16_off_generates_with_yellow_cupid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, room_sanity: int, ability_gating: int,
) -> None:
    from .support.integration_generation import (
        capture_generated_worlds, generate_archive_from_fixture, load_multidata_from_archive,
    )
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    generated = capture_generated_worlds(monkeypatch)
    options = {**PROFILE_SEED14, "room_sanity": room_sanity, "ability_gating": ability_gating}
    yaml = tmp_path / "profile.yaml"
    yaml.write_text("name: CupidProfile1206\ngame: Kirby & The Amazing Mirror\n"
                    "Kirby & The Amazing Mirror:\n" + "".join(f"  {k}: {v}\n" for k, v in options.items()))
    archive = generate_archive_from_fixture(yaml, tmp_path / "output", seed=14)
    decoded = load_multidata_from_archive(archive)
    assert 3960501 in decoded["locations"][1]
    assert decoded["slot_data"][1]["room_sanity"] == bool(room_sanity)
    original, = generated
    rebuilt = _rebuild_filled_archive(decoded, original)  # type: ignore[no-untyped-call]
    assert _swept_state(rebuilt)[1] == frozenset(decoded["locations"][1])  # type: ignore[no-untyped-call]
