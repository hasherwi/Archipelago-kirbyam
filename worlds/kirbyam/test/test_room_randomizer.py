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
    assert "room_transitions" in slot
    assert "room_transitions" not in slot["tracker"]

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


def test_hub_region_by_room_and_static_edge_specs() -> None:
    from ..dynamic_traversal import _HUB_REGION_BY_ROOM, _static_exit_item_table

    assert _HUB_REGION_BY_ROOM[193] == "REGION_CARROT_CASTLE/ROOM_5_HUB"
    assert _HUB_REGION_BY_ROOM[390] == "REGION_MUSTARD_MOUNTAIN/ROOM_4_HUB"
    assert _HUB_REGION_BY_ROOM[590] == "REGION_RAINBOW_ROUTE/ROOM_1_HUB_4"

    table = _static_exit_item_table()
    # Lever walls must require their AP lever item (and combined physical constraints)
    mm_lever_edge = (
        "REGION_MOONLIGHT_MANSION/ROOM_2_11",
        "REGION_MOONLIGHT_MANSION/ROOM_2_11_AFTER_LEVER",
    )
    assert table[mm_lever_edge] is not None
    assert "Moonlight Mansion Room 11 - Lever Wall" in table[mm_lever_edge].items
    assert table[mm_lever_edge].movement == "ladder"
    assert table[mm_lever_edge].required_equipment is not None
    assert "Normal" not in table[mm_lever_edge].required_equipment

    oo_lever_edge = (
        "REGION_OLIVE_OCEAN/ROOM_6_13",
        "REGION_MOONLIGHT_MANSION/ROOM_2_12_RIGHT",
    )
    assert table[oo_lever_edge] is not None
    assert "Olive Ocean Room 13 - Lever Wall" in table[oo_lever_edge].items

    # Swimming/block/climb gates must retain their physical constraints
    swim_edges = [spec for spec in table.values() if spec is not None and spec.water_state == "swimming"]
    assert swim_edges
    assert all(spec.required_equipment is not None and "Mini" not in spec.required_equipment for spec in swim_edges)
    climb_edges = [spec for spec in table.values() if spec is not None and spec.movement == "ladder"]
    assert climb_edges


def test_coupled_hub_mirrors_isolated_and_boss_bijection_8_to_8() -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=8888,
        options={
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "experimental_room_transition_hub_mirrors": True,
            "experimental_room_transition_bosses": RoomTransitionBosses.option_shuffle_bosses,
        },
    )
    plan = mw.worlds[1].room_transition_plan
    assert plan is not None
    pby_id = portals_by_id()

    for src_id, dst_id in plan.portal_assignments.items():
        if pby_id[src_id].mechanism == "hub_mirror":
            assert pby_id[dst_id].mechanism == "hub_mirror"
        elif pby_id[src_id].mechanism == "two_way_mirror":
            assert pby_id[dst_id].mechanism == "two_way_mirror"

    boss_portals = [pid for pid, p in pby_id.items() if p.mechanism == "boss_door"]
    assert len(boss_portals) == 9
    assert plan.portal_assignments["P_300_324"] == plan.portal_assignments["P_300_324_2"]
    boss_dests = {pby_id[plan.portal_assignments[pid]].vanilla_dest_native_room for pid in boss_portals}
    assert len(boss_dests) == 8


def test_tracker_validation_rejects_tampered_plans_and_disabled_payload() -> None:
    import copy
    from ..tracker import validate_tracker_data

    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=4321,
        options={
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "experimental_room_transition_bosses": RoomTransitionBosses.option_shuffle_bosses,
        },
    )
    base_slot = json.loads(json.dumps(mw.worlds[1].fill_slot_data()))
    validate_tracker_data(base_slot)

    # Wrong schema
    bad = copy.deepcopy(base_slot)
    bad["room_transitions"]["schema"] = 2
    with pytest.raises(ValueError, match="schema"):
        validate_tracker_data(bad)

    # Option mismatch
    bad = copy.deepcopy(base_slot)
    bad["room_transitions"]["cannons"] = True
    with pytest.raises(ValueError, match="cannons"):
        validate_tracker_data(bad)

    # Ineligible/fixed portal in assignments
    bad = copy.deepcopy(base_slot)
    some_src = next(iter(bad["room_transitions"]["portal_assignments"]))
    bad["room_transitions"]["portal_assignments"][some_src] = "P_801_970"
    with pytest.raises(ValueError, match="target portal"):
        validate_tracker_data(bad)

    # Missing required portal
    bad = copy.deepcopy(base_slot)
    del bad["room_transitions"]["portal_assignments"][some_src]
    with pytest.raises(ValueError, match="set mismatch"):
        validate_tracker_data(bad)

    # Plan present when ER is off
    off_mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=4321,
        options={"experimental_room_transition_randomization": RoomTransitionRandomization.option_off},
    )
    off_slot = json.loads(json.dumps(off_mw.worlds[1].fill_slot_data()))
    off_slot["room_transitions"] = base_slot["room_transitions"]
    with pytest.raises(ValueError, match="Unexpected"):
        validate_tracker_data(off_slot)


def test_post_er_area_key_timing_spoiler_and_shuffled_room16() -> None:
    import io

    # 1. stage_create_items must not run _ensure_starting_area_key prematurely under ER
    mw_pre = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules"),
        seed=9090,
        options={
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "area_keys": True,
        },
    )
    pre_keys = [i.name for i in mw_pre.precollected_items[1] if i.name.endswith("Area Key")]
    assert pre_keys == ["Rainbow Route - Area Key"]

    # 2. Full ER + shuffled ability rando + room_sanity + spoiler check + non-duplicated central return
    mw = _generate_filled_multiworld(
        9091,
        {
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "ability_randomization_mode": AbilityRandomizationMode.option_shuffled,
            "room_sanity": True,
            "area_keys": True,
        },
    )
    world = mw.worlds[1]
    assert world.room_transition_plan is not None
    assert world._dynamic_traversal_bundle is not None
    assert any(
        not p.renewable
        for gs in world._dynamic_traversal_bundle.graphs_by_target.values()
        for g in gs
        for p in g.placements
    )

    buf = io.StringIO()
    world.write_spoiler(buf)
    text = buf.getvalue()
    assert "[P_" in text and "@[" in text

    # Central return rule installed on CENTRAL_RETURN_EVENT location
    from ..master_source import CENTRAL_RETURN_EVENT
    central_event = mw.get_location(CENTRAL_RETURN_EVENT, 1)
    assert central_event.access_rule is not None


def test_dynamic_area_keys_carry_limit_phone_fallback_and_single_central_return() -> None:
    from ..dynamic_traversal import DynamicTraversalBundle
    from ..rules import set_post_er_rules
    from ..traversal import SourcePolicy
    from ..wheel_traversal import RACE

    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=5000,
        options={
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "experimental_room_transition_hub_mirrors": True,
            "area_keys": True,
        },
    )
    world = mw.worlds[1]
    bundle: DynamicTraversalBundle = world._dynamic_traversal_bundle
    policy = SourcePolicy.for_world(world, world._enemy_copy_ability_policy)

    # Forced route key edge carries Cabbage Cavern key when crossed, while intra-area mirrors do not
    assert isinstance(bundle.unchanged_room_edges, frozenset)
    graphs, carry_limited = bundle.effective_graphs_and_carry_limit(
        RACE["id"], policy, gating=False, retries=True,
    )
    assert graphs
    assert isinstance(carry_limited, bool)

    # Intra-area cross-room transitions (same area_id) must NOT require Area Keys in Area Keys mode
    from ..area_keys import area_key_entrance_area_ids_for_world
    keyed = area_key_entrance_area_ids_for_world(world)
    for reg in mw.get_regions(1):
        for ex in reg.exits:
            if ex.connected_region is None:
                continue
            src_key = world._region_key_by_name.get(reg.name, reg.name)
            dst_key = world._region_key_by_name.get(ex.connected_region.name, ex.connected_region.name)
            if "/ROOM_" in dst_key and src_key.split("/")[0] == dst_key.split("/")[0]:
                # Intra-area unless explicitly in FORCED_ROUTE_KEYS
                from ..area_keys import FORCED_ROUTE_KEYS
                from ..data import format_entrance_key
                forced_names = {format_entrance_key(e) for e in FORCED_ROUTE_KEYS}
                if ex.name not in forced_names:
                    assert ex.name not in keyed

    # set_post_er_rules must not call install_central_return_rule again
    with patch("worlds.kirbyam.rules.install_central_return_rule", side_effect=AssertionError("called twice")):
        set_post_er_rules(world)

    # Phone cooperation route broken by ER disables vanilla WEST_HUB+MOONLIGHT_KEY+1_42 shortcut
    from ..phone_traversal import ENTRANCE, SOURCE_REGION, _VANILLA_COOP_ROOM_EDGES
    phone_exit = mw.get_entrance(ENTRANCE, 1)
    assert not (_VANILLA_COOP_ROOM_EDGES <= bundle.unchanged_room_edges)
    src_1_42 = mw.get_region(SOURCE_REGION, 1)
    assert phone_exit not in mw.indirect_connections.get(src_1_42, set())


@pytest.mark.parametrize(
    "er_mode",
    (
        RoomTransitionRandomization.option_coupled,
        RoomTransitionRandomization.option_uncoupled,
    ),
)
def test_frozen_825_dynamic_ice_carry_under_mode2_standard_minibosses(er_mode: int) -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=100001,
        options={
            "experimental_room_transition_randomization": er_mode,
            "experimental_room_transition_bosses": RoomTransitionBosses.option_shuffle_bosses,
            "goal": Goal.option_full_completion,
            "area_keys": True,
            "room_sanity": True,
            "ability_randomization_mode": AbilityRandomizationMode.option_completely_random,
            "ability_randomization_minibosses": True,
            "ability_randomization_no_ability_weight": 99,
            "ability_randomization_statues": True,
            "advanced_logic": False,
            "accessibility": Accessibility.option_full,
        },
    )
    world = mw.worlds[1]
    assert verify_post_er_graph(world)
    bundle = world._dynamic_traversal_bundle
    assert bundle is not None
    frozen_graphs = bundle.graphs_by_target["frozen_825_sound_effects"]
    assert any(
        g.access_region == "REGION_COPY_ABILITY_ROOM/MAIN"
        and any(p.source_key == "STATUE:353905" for p in g.placements)
        and any(p.source_key == "WADDLE_DEE" and p.identity == "0x088CD318" for p in g.placements)
        and any(r.capability == "frozen_enemy_hit" and r.uses_object == "0x088CD318" for r in g.routes)
        for g in frozen_graphs
    )


def test_multi_spec_allowed_abilities_merged_in_dynamic_bundle() -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=2025,
        options={
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
            "advanced_logic": False,
        },
    )
    bundle = mw.worlds[1]._dynamic_traversal_bundle
    assert bundle is not None
    metal_216 = bundle.graphs_by_target["metal_216_chest"]
    merged_metal_abilities: set[str] = set()
    for g in metal_216:
        for r in g.routes:
            if r.capability == "metal":
                merged_metal_abilities.update(r.allowed_abilities or ())
    assert {"Burning", "Hammer", "Smash", "UFO", "Missile"} <= merged_metal_abilities

    fuse_126 = bundle.graphs_by_target["fuse_126"]
    for g in fuse_126:
        for r in g.routes:
            if r.capability == "fuse" and r.allowed_abilities is not None:
                assert "Crash" not in r.allowed_abilities


def test_reanchored_local_normal_graphs_have_no_dead_cross_room_edges() -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=3030,
        options={
            "experimental_room_transition_randomization": RoomTransitionRandomization.option_uncoupled,
            "experimental_room_transition_hub_mirrors": True,
        },
    )
    bundle = mw.worlds[1]._dynamic_traversal_bundle
    assert bundle is not None
    for tid in (
        "normal_208_to_209_bottom",
        "normal_210_to_209_upper",
        "normal_534_mustard_entry",
        "normal_534_room15_entry",
    ):
        gs = bundle.graphs_by_target[tid]
        assert gs
        for g in gs:
            nroom = {n.key: n.room for n in g.nodes}
            for r in g.routes:
                assert not r.room_transition
                assert nroom[r.source] == nroom[r.target]


def test_select_source_assignment_fast_fail_and_accurate_error_under_naw100() -> None:
    from random import Random
    from ..ability_randomization import build_enemy_copy_ability_policy
    from ..dynamic_traversal import DynamicTraversalBundle
    from ..logic_aware_shuffle import KirbyAmRoom16SourceError, select_source_assignment
    from ..traversal import SourcePolicy

    initial = build_enemy_copy_ability_policy(
        Random(42), 1, False, False, include_passive_enemies=False, no_ability_weight=100
    )
    calls = 0

    def _factory() -> dict[str, object]:
        nonlocal calls
        calls += 1
        return dict(initial)

    class _FakeBundle(DynamicTraversalBundle):
        pass

    bundle = _FakeBundle(graphs_by_target={}, advanced=False, area_keys=False)
    bundle.graphs_by_target["switch_533_room16"] = ()
    # Empty non-Room16 target must not raise KirbyAmRoom16SourceError even when require_room16=True
    from ..peg_traversal import PEG_ROUTES
    from ..wheel_traversal import RACE

    bundle.graphs_by_target[RACE["id"]] = ()
    for row in PEG_ROUTES:
        bundle.graphs_by_target[row["id"]] = ()

    with patch.object(bundle, "room16_witness_valid", return_value=True):
        # First check with Room 16 present (dummy non-empty tuple) and empty RACE
        from ..traversal import Node, Placement, Position, Route, TraversalGraph
        dummy_statue = TraversalGraph(
            nodes=(Node("a", 390), Node("b", 533)),
            routes=(Route("a", "b", capability="switch_533_bomb_placement"),),
            placements=(Placement(node="a", source_key="STATUE:353902", renewable=True),),
            starts=(Position("a"),),
            required_targets=frozenset({"b"}),
        )
        bundle.graphs_by_target["switch_533_room16"] = (dummy_statue,)
        with pytest.raises(ValueError) as exc_info:
            select_source_assignment(
                initial,
                _factory,
                include_statues=False,
                max_attempts=64,
                require_all_witnesses=True,
                require_room16=True,
                dynamic_witnesses=bundle,
            )
        assert not isinstance(exc_info.value, KirbyAmRoom16SourceError)
        assert calls == 0

    # When only enemy-backed (non-statue) graphs fail under naw=100, search must stop in <=1 factory call
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=5050,
        options={"experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled},
    )
    real_bundle = mw.worlds[1]._dynamic_traversal_bundle
    assert real_bundle is not None
    calls = 0
    # Force an enemy-only non-statue policy failure on a target by stripping statue graphs from one target
    from dataclasses import replace as dc_replace
    no_statue_bundle = dc_replace(
        real_bundle,
        graphs_by_target={
            k: (
                tuple(g for g in v if not any(p.source_key.startswith("STATUE:") for p in g.placements))
                if k == RACE["id"]
                else v
            )
            for k, v in real_bundle.graphs_by_target.items()
        },
    )
    with pytest.raises(ValueError) as exc_info:
        select_source_assignment(
            initial,
            _factory,
            include_statues=False,
            max_attempts=64,
            require_all_witnesses=True,
            require_room16=False,
            dynamic_witnesses=no_statue_bundle,
        )
    assert calls == 0
    assert not isinstance(exc_info.value, KirbyAmRoom16SourceError)
    _ = SourcePolicy(initial, False)


@pytest.mark.parametrize(
    "er_mode",
    (
        RoomTransitionRandomization.option_coupled,
        RoomTransitionRandomization.option_uncoupled,
    ),
)
def test_p490_801_consistent_upper_platforms_arrival(er_mode: int) -> None:
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules", "connect_entrances"),
        seed=6060,
        options={
            "experimental_room_transition_randomization": er_mode,
            "experimental_room_transition_hub_mirrors": True,
        },
    )
    world = mw.worlds[1]
    plan = world.room_transition_plan
    assert plan is not None
    pby_id = portals_by_id()
    pair_map = dict(plan.entrance_pairs)
    for src_id, arr_id in plan.portal_assignments.items():
        if arr_id == "P_490_801":
            src_portal = pby_id[src_id]
            for src_reg in src_portal.source_regions:
                from ..room_randomizer import portal_entrance_name
                ename = portal_entrance_name(src_reg, src_portal.vanilla_dest_region, src_id)
                assert pair_map[ename] == "Rainbow Route - Central Circle (Upper Platforms)"


def test_witness_access_rule_memoizes_and_ignores_ability_items_when_ungated(monkeypatch) -> None:
    from types import SimpleNamespace
    from ..traversal import Node, Placement, Position, Route, SourcePolicy, TraversalGraph
    from ..traversal_rules import witness_access_rule

    graph = TraversalGraph(
        nodes=(Node("a", 101), Node("b", 101), Node("c", 101)),
        routes=(
            Route("a", "b", items=frozenset({"Rainbow Route - Area Key"})),
            Route("b", "c", capability="fuse"),
        ),
        placements=(Placement(node="a", source_key="HOT_HEAD"),),
        starts=(Position("a"),),
        required_targets=frozenset({"c"}),
        access_region="REGION_RAINBOW_ROUTE/ROOM_1_01",
    )

    eval_calls: list[frozenset[str]] = []
    orig_eval = TraversalGraph.evaluate

    def spy_eval(self, policy, owned, gating, **kwargs):
        eval_calls.append(owned)
        return orig_eval(self, policy, owned, gating, **kwargs)

    monkeypatch.setattr(TraversalGraph, "evaluate", spy_eval)

    items: set[str] = set()
    world = SimpleNamespace(player=1)
    state = SimpleNamespace(
        has=lambda name, _p: name in items,
        can_reach_region=lambda _reg, _p: True,
    )
    rule = witness_access_rule(
        world, SourcePolicy({"mode": 0}), (graph,), False, retries=False, advanced=False,
    )

    assert not rule(state)
    assert eval_calls == [frozenset()]

    # Adding unrelated copy-ability permission items must hit the memo when gating=False.
    items.update({"Fire Ability", "Beam Ability", "Laser Ability"})
    assert not rule(state)
    assert len(eval_calls) == 1

    # Adding the route's own item must miss the memo and re-evaluate.
    items.add("Rainbow Route - Area Key")
    assert rule(state)
    assert eval_calls == [frozenset(), frozenset({"Rainbow Route - Area Key"})]
    assert rule(state)
    assert len(eval_calls) == 2


def test_area_keys_sphere0_seeding_and_precheck_respect_area_keys() -> None:
    from ..room_randomizer import _sphere0_reachable_with_area_keys, quick_pre_check_er_graph
    from ..starting_mirror import STARTING_MIRROR_ITEM

    opts = {
        "experimental_room_transition_randomization": RoomTransitionRandomization.option_coupled,
        "experimental_room_transition_hub_mirrors": False,
        "experimental_room_transition_bosses": RoomTransitionBosses.option_keep_with_lobby,
        "experimental_room_transition_warp_stars": True,
        "experimental_room_transition_cannons": True,
        "goal": 2,
        "area_keys": True,
        "random_starting_mirror": False,
        "room_sanity": False,
        "ability_gating": False,
        "ability_randomization_mode": AbilityRandomizationMode.option_completely_random,
        "ability_randomization_statues": False,
    }
    mw = setup_multiworld(
        KirbyAmWorld,
        steps=("generate_early", "create_regions", "create_items", "set_rules"),
        seed=220008,
        options=opts,
    )
    world = mw.worlds[1]
    for item_name in (
        "Candy Constellation - Area Key",
        "Rainbow Route Room 01 - Hub Connection",
        "Peppermint Palace East - Hub Connection",
        "Mustard Mountain - Hub Connection",
        "Bomb Ability",
        "Sleep Ability",
        "Copy Ability Room",
    ):
        mw.push_precollected(world.create_item(item_name))

    call_all(mw, "connect_entrances")
    assert verify_post_er_graph(world)
    assert quick_pre_check_er_graph(world)
    _, _, sphere0_open, _ = _sphere0_reachable_with_area_keys(world, STARTING_MIRROR_ITEM)
    assert 3 <= sphere0_open < 40


def test_dynamic_traversal_exempts_hub_to_hub_transitions_from_carry_limit() -> None:
    """Hub-to-hub hops (e.g. 970 -> 801 -> 190) must cost 0 Standard carry transitions."""
    from ..dynamic_traversal import (
        DynamicTraversalBundle,
        OriginSource,
        TerminalActionSpec,
        _StaticEdgeSpec,
        _carry_transition_count,
        _synthesize_carry_graphs,
    )
    from ..traversal import (
        Node,
        Placement,
        Position,
        Route,
        STANDARD_CARRY_LIMIT,
        SourcePolicy,
        TraversalGraph,
        _STATUE_DEFAULTS,
    )

    hammer_statue_key = next(key for key, (_, ability) in _STATUE_DEFAULTS.items() if ability == "Hammer")
    graph = TraversalGraph(
        nodes=(
            Node("dyn_0", 970),
            Node("dyn_1", 801),
            Node("dyn_2", 190),
            Node("dyn_3", 101),
            Node("dyn_4", 102),
            Node("dyn_5", 103),
            Node("dyn_done", 103),
        ),
        routes=(
            Route("dyn_0", "dyn_1", None, room_transition=True),
            Route("dyn_1", "dyn_2", None, room_transition=True),
            Route("dyn_2", "dyn_3", None, room_transition=True),
            Route("dyn_3", "dyn_4", None, room_transition=True),
            Route("dyn_4", "dyn_5", None, room_transition=True),
            Route("dyn_5", "dyn_done", "peg", room_transition=False),
        ),
        placements=(
            Placement(node="dyn_0", source_key=hammer_statue_key, renewable=True),
        ),
        starts=(Position("dyn_0"),),
        required_targets=frozenset({"dyn_done"}),
    )
    assert _carry_transition_count(graph) == STANDARD_CARRY_LIMIT

    bundle = DynamicTraversalBundle(
        graphs_by_target={"peg_hub_exempt_test": (graph,)},
        advanced=False,
        area_keys=False,
    )
    policy = SourcePolicy({"mode": 0}, False)
    effective, enforce_limit = bundle.effective_graphs_and_carry_limit(
        "peg_hub_exempt_test", policy, gating=False, retries=False,
    )
    assert effective == (graph,)
    assert enforce_limit is True
    assert "peg_hub_exempt_test" not in bundle.carry_limit_fallback_targets

    rev_adj = {
        "R_103": [("R_102", _StaticEdgeSpec(frozenset()), True)],
        "R_102": [("R_101", _StaticEdgeSpec(frozenset()), True)],
        "R_101": [("R_190", _StaticEdgeSpec(frozenset()), True)],
        "R_190": [("R_801", _StaticEdgeSpec(frozenset()), True)],
        "R_801": [("R_970", _StaticEdgeSpec(frozenset()), True)],
    }
    nat_map = {"R_970": 970, "R_801": 801, "R_190": 190, "R_101": 101, "R_102": 102, "R_103": 103}
    origins = {
        "R_970": [
            OriginSource(
                region="R_970",
                native_room=970,
                source_key=hammer_statue_key,
                requirements=frozenset(),
                source_choices=(),
                renewable=True,
                requires_all_hub_switches=False,
            )
        ]
    }
    synthesized = _synthesize_carry_graphs(
        target_region="R_103",
        target_room=103,
        specs=[TerminalActionSpec("peg", "dry", None, None, frozenset(), False)],
        rev_adj=rev_adj,
        origins_by_region=origins,
        nat_map=nat_map,
        carry_limit=STANDARD_CARRY_LIMIT,
    )
    assert len(synthesized) == 1
    assert _carry_transition_count(synthesized[0]) == STANDARD_CARRY_LIMIT
