"""End-to-end and matrix tests for KirbyAM Room Transition Randomization."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from BaseClasses import CollectionState
from Options import Accessibility
from test.general import gen_steps, setup_multiworld
from worlds.AutoWorld import call_all

from .. import KirbyAmWorld
from ..options import (
    AbilityRandomizationMode,
    Goal,
    RoomTransitionBosses,
    RoomTransitionRandomization,
)
from ..room_randomizer import ALWAYS_FIXED_MECHANISMS, portals_by_id, verify_post_er_graph


def _topology(mw) -> list[tuple[str, str | None]]:
    return sorted(
        (ex.name, ex.connected_region.name if ex.connected_region else None)
        for reg in mw.regions
        for ex in reg.exits
    )


def _option_combo_matrix() -> list[dict[str, object]]:
    """Build 108 distinct option combinations covering every transition & logic flag."""
    combos: list[dict[str, object]] = []
    modes = (
        RoomTransitionRandomization.option_coupled,
        RoomTransitionRandomization.option_uncoupled,
    )
    boss_modes = (
        RoomTransitionBosses.option_keep_with_lobby,
        RoomTransitionBosses.option_shuffle_bosses,
        RoomTransitionBosses.option_mix_one_way,
    )
    ab_modes = (
        AbilityRandomizationMode.option_off,
        AbilityRandomizationMode.option_shuffled,
        AbilityRandomizationMode.option_completely_random,
    )
    for idx in range(108):
        combos.append({
            "experimental_room_transition_randomization": modes[idx % 2],
            "experimental_room_transition_hub_mirrors": bool((idx // 2) % 2),
            "experimental_room_transition_bosses": boss_modes[(idx // 4) % 3],
            "experimental_room_transition_warp_stars": bool((idx // 12) % 2 == 0),
            "experimental_room_transition_cannons": bool((idx // 24) % 2),
            "area_keys": bool((idx // 48) % 2 == 0),
            "random_starting_mirror": bool((idx // 3) % 2),
            "ability_gating": bool((idx // 5) % 2),
            "ability_randomization_mode": ab_modes[(idx // 7) % 3],
            "advanced_logic": bool((idx // 11) % 2),
            "accessibility": (
                Accessibility.option_minimal if (idx % 9 == 8) else Accessibility.option_full
            ),
        })
    return combos


_COMBO_MATRIX = _option_combo_matrix()


@pytest.mark.parametrize("index", range(108))
def test_108_seed_er_graph_and_sphere0_matrix(index: int) -> None:
    opts = _COMBO_MATRIX[index]
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=5000 + index,
        options=opts,
    )
    world = mw.worlds[1]
    assert world.room_transition_plan is not None
    assert verify_post_er_graph(world)

    pby_id = portals_by_id()
    for src_id, dst_id in world.room_transition_plan.portal_assignments.items():
        assert pby_id[src_id].mechanism not in ALWAYS_FIXED_MECHANISMS
        assert dst_id in pby_id


_FULL_FILL_CASES: list[tuple[str, int, dict[str, object]]] = [
    ("coupled_default", 2001, {"experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled}),
    ("uncoupled_default", 2002, {"experimental_room_transition_randomization": RoomTransitionRandomization.option_uncoupled}),
    (
        "coupled_all_portals",
        2003,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "experimental_room_transition_hub_mirrors": True,
            "experimental_room_transition_bosses": RoomTransitionBosses.option_shuffle_bosses,
            "experimental_room_transition_warp_stars": True,
            "experimental_room_transition_cannons": True,
        },
    ),
    (
        "uncoupled_mix_boss_no_keys",
        2004,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_uncoupled,
            "experimental_room_transition_hub_mirrors": True,
            "experimental_room_transition_bosses": RoomTransitionBosses.option_mix_one_way,
            "experimental_room_transition_warp_stars": False,
            "experimental_room_transition_cannons": True,
            "area_keys": False,
            "ability_gating": True,
            "ability_randomization_mode": AbilityRandomizationMode.option_shuffled,
        },
    ),
    (
        "coupled_rsm_ab_random_adv",
        2005,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "random_starting_mirror": True,
            "area_keys": True,
            "ability_gating": True,
            "ability_randomization_mode": AbilityRandomizationMode.option_completely_random,
            "advanced_logic": True,
            "goal": Goal.option_defeat_any_area_boss,
        },
    ),
    (
        "uncoupled_minimal_dark_mind",
        2006,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_uncoupled,
            "accessibility": Accessibility.option_minimal,
            "goal": Goal.option_dark_mind,
        },
    ),
    (
        "coupled_clear_goal_rooms",
        2007,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "goal": Goal.option_clear_goal_rooms,
            "required_goal_rooms": 4,
        },
    ),
    (
        "coupled_area_boss_count",
        2008,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "goal": Goal.option_defeat_area_boss_count,
            "required_area_bosses": 3,
        },
    ),
]


def _generate_filled_multiworld(seed: int, opts: dict[str, object]):
    from Fill import distribute_items_restrictive

    mw = setup_multiworld(KirbyAmWorld, seed=seed, options=opts)
    distribute_items_restrictive(mw)
    call_all(mw, "post_fill")
    return mw


@pytest.mark.parametrize(("label", "seed", "opts"), _FULL_FILL_CASES, ids=[c[0] for c in _FULL_FILL_CASES])
def test_full_generation_and_beatable(label: str, seed: int, opts: dict[str, object]) -> None:
    mw = _generate_filled_multiworld(seed, opts)
    all_state = mw.get_all_state(False)
    assert mw.has_beaten_game(all_state, 1), f"{label} cannot beat game"
    if opts.get("accessibility", Accessibility.option_full) != Accessibility.option_minimal:
        unreachable = [loc.name for loc in mw.get_locations(1) if not loc.can_reach(all_state)]
        assert not unreachable, f"{label} unreachable: {unreachable[:5]}"
    assert mw.can_beat_game(), f"{label} playthrough check failed"


def test_experimental_room_transition_determinism() -> None:
    opts = {
        "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
        "experimental_room_transition_hub_mirrors": True,
        "experimental_room_transition_bosses": RoomTransitionBosses.option_shuffle_bosses,
        "experimental_room_transition_cannons": True,
    }
    mw1 = _generate_filled_multiworld(7777, opts)
    mw2 = _generate_filled_multiworld(7777, opts)

    assert mw1.worlds[1].room_transition_plan == mw2.worlds[1].room_transition_plan
    assert [(loc.name, loc.item.name) for loc in mw1.get_locations(1)] == [
        (loc.name, loc.item.name) for loc in mw2.get_locations(1)
    ]


def test_vanilla_zero_diff_when_experimental_room_transition_off() -> None:
    mw_default = _generate_filled_multiworld(31415, {})
    mw_explicit_off = _generate_filled_multiworld(
        31415,
        {"experimental_room_transition_randomization": RoomTransitionRandomization.option_off},
    )
    assert mw_default.worlds[1].room_transition_plan is None
    assert mw_explicit_off.worlds[1].room_transition_plan is None
    assert _topology(mw_default) == _topology(mw_explicit_off)
    assert [(loc.name, loc.item.name) for loc in mw_default.get_locations(1)] == [
        (loc.name, loc.item.name) for loc in mw_explicit_off.get_locations(1)
    ]


@pytest.mark.parametrize(
    "mode",
    (
        RoomTransitionRandomization.option_coupled,
        RoomTransitionRandomization.option_uncoupled,
    ),
)
def test_universal_tracker_round_trip(mode: int) -> None:
    original = setup_multiworld(
        KirbyAmWorld,
        seed=4242,
        options={
            "experimental_room_transition_randomization": mode,
            "experimental_room_transition_hub_mirrors": True,
            "experimental_room_transition_bosses": RoomTransitionBosses.option_shuffle_bosses,
            "experimental_room_transition_warp_stars": True,
            "experimental_room_transition_cannons": True,
            "area_keys": True,
        },
    )
    slot = json.loads(json.dumps(original.worlds[1].fill_slot_data()))
    assert "room_transitions" in slot["tracker"]

    rebuilt = setup_multiworld(KirbyAmWorld, steps=(), seed=999999)
    rebuilt.re_gen_passthrough = {KirbyAmWorld.game: KirbyAmWorld.interpret_slot_data(slot)}
    rebuilt.generation_is_fake = True
    with patch(
        "worlds.kirbyam.room_randomizer.randomize_room_transitions",
        side_effect=AssertionError("rerolled transitions"),
    ):
        for step in gen_steps:
            call_all(rebuilt, step)

    assert original.worlds[1].room_transition_plan == rebuilt.worlds[1].room_transition_plan
    assert _topology(original) == _topology(rebuilt)

    def _snapshot(mw, received: list[str]) -> tuple[set[int], bool]:
        state = CollectionState(mw)
        for name in received:
            state.collect(mw.worlds[1].create_item(name), True)
        state.sweep_for_advancements(locations=[loc for loc in mw.get_locations() if loc.address is None])
        return (
            {loc.address for loc in mw.get_reachable_locations(state, 1) if loc.address is not None},
            mw.completion_condition[1](state),
        )

    items: list[str] = []
    assert _snapshot(original, items) == _snapshot(rebuilt, items)
    for item in original.itempool:
        if item.advancement:
            items.append(item.name)
            assert _snapshot(original, items) == _snapshot(rebuilt, items)
