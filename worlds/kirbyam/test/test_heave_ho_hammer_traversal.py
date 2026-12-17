"""Solo Hammer + Advanced Logic Heave-Ho traversal on Moonlight 2-18 (#1131)."""
from __future__ import annotations

from typing import Any

import pytest
from BaseClasses import CollectionState, MultiWorld
from test.general import setup_multiworld

from .. import KirbyAmWorld, phone_traversal as p
from ..data import format_region_label
from ..traversal_data import graph_items
from .support.source_policy import set_rule_test_policy
from .test_traversal import policy
from .test_universal_tracker import reconstruct


def _setup(
    monkeypatch: pytest.MonkeyPatch, *, advanced: int, gating: int, area_keys: int,
    mode: int = 0, pool: list[str] | None = None, statues: int = 0,
) -> tuple[MultiWorld, KirbyAmWorld]:
    resolver = policy(mode, pool=pool, statues=bool(statues))
    set_rule_test_policy(monkeypatch, lambda *a, **kw: resolver.policy)
    mw = setup_multiworld(KirbyAmWorld, seed=1131, options={
        "ability_randomization_mode": mode,
        "ability_randomization_statues": statues,
        "ability_gating": gating,
        "area_keys": area_keys,
        "advanced_logic": advanced,
        "accessibility": "minimal",
    })
    world = mw.worlds[1]
    assert isinstance(world, KirbyAmWorld)
    return mw, world


@pytest.mark.parametrize("advanced", [0, 1])
@pytest.mark.parametrize("gating", [0, 1])
@pytest.mark.parametrize("area_keys", [0, 1])
def test_heave_ho_hammer_requires_advanced_logic_gating_and_route_items(
    monkeypatch: pytest.MonkeyPatch, advanced: int, gating: int, area_keys: int,
) -> None:
    mw, world = _setup(monkeypatch, advanced=advanced, gating=gating, area_keys=area_keys)
    entrance = mw.get_entrance(p.ENTRANCE, 1)
    copy_graph, bonkers_graph = p.heave_ho_hammer_graphs(bool(area_keys))
    required = set(graph_items(copy_graph))
    if gating:
        required.add("Hammer Ability")

    state = CollectionState(mw)
    copy_region = format_region_label(copy_graph.access_region)
    monkeypatch.setattr(state, "can_reach_region", lambda name, player: name == copy_region)
    for item in required:
        state.collect(world.create_item(item), prevent_sweep=True)

    assert not state.has(p.PHONE, 1)
    assert entrance.access_rule(state) is bool(advanced)

    if advanced:
        for missing in sorted(required):
            state.remove(world.create_item(missing))
            assert not entrance.access_rule(state), f"Opening without {missing}"
            state.collect(world.create_item(missing), prevent_sweep=True)

        # Bonkers 210 alternative without Copy Ability Room.
        b_state = CollectionState(mw)
        bonkers_region = format_region_label(bonkers_graph.access_region)
        monkeypatch.setattr(b_state, "can_reach_region", lambda name, player: name == bonkers_region)
        b_items = set(graph_items(bonkers_graph)) | ({"Hammer Ability"} if gating else set())
        for item in b_items:
            b_state.collect(world.create_item(item), prevent_sweep=True)
        assert entrance.access_rule(b_state)


@pytest.mark.parametrize("gating", [0, 1])
def test_bonkers_hammer_fails_closed_when_bonkers_does_not_grant_hammer(
    monkeypatch: pytest.MonkeyPatch, gating: int,
) -> None:
    mw, world = _setup(monkeypatch, advanced=1, gating=gating, area_keys=1, mode=1, pool=["Spark"], statues=1)
    entrance = mw.get_entrance(p.ENTRANCE, 1)
    copy_graph, bonkers_graph = p.heave_ho_hammer_graphs(True)

    b_state = CollectionState(mw)
    bonkers_region = format_region_label(bonkers_graph.access_region)
    monkeypatch.setattr(b_state, "can_reach_region", lambda name, player: name == bonkers_region)
    for item in graph_items(bonkers_graph) | {"Hammer Ability"}:
        b_state.collect(world.create_item(item), prevent_sweep=True)
    assert not entrance.access_rule(b_state)

    # Stock Copy Ability Room remains usable when reached (even with Phone absent).
    c_state = CollectionState(mw)
    copy_region = format_region_label(copy_graph.access_region)
    monkeypatch.setattr(c_state, "can_reach_region", lambda name, player: name == copy_region)
    for item in graph_items(copy_graph) | {"Hammer Ability"}:
        c_state.collect(world.create_item(item), prevent_sweep=True)
    assert entrance.access_rule(c_state)


@pytest.mark.parametrize("advanced", [0, 1])
def test_generated_graph_and_universal_tracker_parity_without_phone(advanced: int) -> None:
    mw = setup_multiworld(KirbyAmWorld, seed=1131, options={
        "ability_randomization_mode": 0,
        "ability_gating": 1,
        "area_keys": 1,
        "advanced_logic": advanced,
        "accessibility": "minimal",
    })
    world: Any = mw.worlds[1]
    slot = world.fill_slot_data()
    rebuilt: MultiWorld = reconstruct(slot)  # type: ignore[no-untyped-call]

    for candidate in (mw, rebuilt):
        state = CollectionState(candidate)
        for item in candidate.itempool:
            if item.name != p.PHONE:
                state.collect(item, prevent_sweep=True)
        for item in candidate.precollected_items[1]:
            state.collect(item, prevent_sweep=True)
        state.sweep_for_advancements()
        edge = candidate.get_entrance(p.ENTRANCE, 1)
        chalk = next(loc for loc in candidate.get_locations(1) if loc.address == 3960513)
        assert edge.access_rule(state) is bool(advanced)
        assert chalk.can_reach(state) is bool(advanced)
