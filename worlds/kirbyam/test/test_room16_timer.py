"""The live-random Normal route requires the exact published ROM patch contract."""
from copy import deepcopy

import pytest
from BaseClasses import CollectionState
from ..conditional_routes import Room16TimerContract as timer
from ..data import data, format_entrance_label, format_region_label
from ..rom import KirbyAmPatchExtension, write_tokens
from ..traversal import SourcePolicy
from ..traversal_data import has_graph_access
from ..traversal_rules import static_room16_witness
from .test_traversal import policy
from .test_mini_traversal import make_world
from .test_rom_tokens import _DummyPatch, _make_world
from .test_universal_tracker import reconstruct


def test_no_ability_grant_is_changed_and_historical_slots_remain_closed():
    raw = policy(2, pool=['Beam', 'Bomb'], weight=55).policy
    patched = timer.configure_policy(raw)
    assert patched == {**raw, timer.POLICY_KEY: 0}
    legacy = timer.configure_legacy_timer_policy(raw)
    assert legacy == {**raw, timer.POLICY_KEY: timer.TIMER_FRAMES}
    for source in ('FOLEY', 'HOT_HEAD', 'WADDLE_DEE'):
        assert SourcePolicy(raw).grant(source, lambda _: True) == SourcePolicy(patched).grant(source, lambda _: True)
    assert not static_room16_witness(SourcePolicy(raw))
    assert static_room16_witness(SourcePolicy(patched))
    assert static_room16_witness(SourcePolicy(legacy))
    for mode in (0, 1):
        original = policy(mode).policy
        assert timer.configure_policy(original) is original
        assert timer.configure_legacy_timer_policy(original) is original
        assert timer.timer_bytes(original) == bytes(2)
    assert not timer.graph().placements
    assert not any(r.opens for r in timer.graph().routes)


@pytest.mark.parametrize('mode,value', [
    (0, 600), (1, 600), (0, 0), (1, 0), (2, True), (2, False), (2, 599), (2, '600'), (2, '0'),
])
def test_invalid_patch_contract_never_grants_route(mode, value):
    raw = {**policy(mode).policy, timer.POLICY_KEY: value}
    assert not timer.enabled(SourcePolicy(raw))
    with pytest.raises(ValueError, match='contract'):
        timer.timer_bytes(raw)


@pytest.mark.parametrize('mode', [0, 1, 2])
def test_exact_rom_timer_token_and_base_guard(mode):
    world = _make_world(mode)
    world._enemy_copy_ability_policy = timer.configure_policy(world._enemy_copy_ability_policy)
    patch = _DummyPatch()
    write_tokens(world, patch)
    values = [payload for _, address, payload in patch.token_writes if address == timer.ROM_OFFSET]
    assert values == [bytes(2)]
    if mode == 2:
        legacy_world = _make_world(mode)
        legacy_world._enemy_copy_ability_policy = timer.configure_legacy_timer_policy(
            legacy_world._enemy_copy_ability_policy)
        legacy_patch = _DummyPatch()
        write_tokens(legacy_world, legacy_patch)
        legacy_values = [payload for _, address, payload in legacy_patch.token_writes if address == timer.ROM_OFFSET]
        assert legacy_values == [timer.TIMER_FRAMES.to_bytes(2, 'little')]
    rom = bytearray(timer.ROM_OFFSET + 2)
    assert KirbyAmPatchExtension.validate_room16_timer_base(None, bytes(rom)) == bytes(rom)
    rom[-1] = 1
    with pytest.raises(ValueError, match='native switch timer'):
        KirbyAmPatchExtension.validate_room16_timer_base(None, bytes(rom))


@pytest.mark.parametrize('rooms', [0, 1])
def test_tracker_restores_patch_without_inventing_it_for_old_slots(rooms):
    world = make_world(2, True, room_sanity=rooms, goal='full_completion')
    world.create_items()
    slot = world.fill_slot_data()
    rebuilt = reconstruct(slot)
    assert rebuilt.worlds[1]._enemy_copy_ability_policy == world._enemy_copy_ability_policy
    assert rebuilt.get_all_state().can_reach_region(format_region_label('REGION_MUSTARD_MOUNTAIN/ROOM_4_16'), 1)
    state = CollectionState(rebuilt)
    assert not has_graph_access(rebuilt.worlds[1], state, timer.graph())
    old = deepcopy(slot)
    del old['enemy_copy_ability_policy'][timer.POLICY_KEY]
    historical = reconstruct(old)
    assert timer.POLICY_KEY not in historical.worlds[1]._enemy_copy_ability_policy
    assert not historical.get_all_state().can_reach_region(format_region_label('REGION_MUSTARD_MOUNTAIN/ROOM_4_16'), 1)



@pytest.mark.parametrize("gating,keys,rooms", [(0, 0, 0), (1, 1, 0), (0, 0, 1)])
def test_seed176_bomb_statue_and_foley_hammer_match_generator_and_tracker(tmp_path, monkeypatch, gating, keys, rooms):
    from .test_cutter_progression import _generate
    from .test_metal_room216 import assert_short_foley_hammer_matches_generator_and_tracker
    from .test_peg_traversal import assert_fixed_foley_hammer_routes
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from ..conditional_routes import graph, mode_scoped_graphs
    from ..traversal_data import graph_items, room_traversal_targets
    from ..traversal_rules import graph_succeeds, target_applies

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=0,
                   ability_randomization_statues=1, room_sanity=rooms, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    original, decoded, _ = _generate(monkeypatch, tmp_path, 176, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    worlds = (original, tracker)
    expected = frozenset(decoded["locations"][1])
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (expected, True)
    witness = graph("mustard_room_4_16_stock_statue_bomb", area_keys=bool(keys))
    assert [(p.identity, p.source_key) for p in witness.placements] == [("0x088B6908", "STATUE:353903")]
    row = next(r for r in room_traversal_targets("switch") if r["id"] == timer.TARGET)
    owner = "REGION_MUSTARD_MOUNTAIN/ROOM_4_15"
    destination = "REGION_MUSTARD_MOUNTAIN/ROOM_4_16"
    items = graph_items(witness)
    north = "Rainbow Route North - Hub Connection"
    key = "Mustard Mountain - Area Key"
    assert items == ({north, key} if keys else {north})
    for multiworld in worlds:
        world = multiworld.worlds[1]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert resolver.grant("STATUE:353903", lambda _: True).guaranteed == {"Bomb"}
        assert resolver.grant("FOLEY", lambda _: True).guaranteed == {"Hammer"}
        assert not target_applies(row, resolver)
        assert timer.timer_bytes(raw) == bytes(2)
        assert witness in mode_scoped_graphs(row, resolver, area_keys=bool(keys))
        assert static_room16_witness(resolver)
        state = multiworld.get_all_state()
        entrance = multiworld.get_entrance(format_entrance_label(owner, destination), 1)
        assert entrance.can_reach(state)
        owned = items | {"Bomb Ability"}
        assert graph_succeeds(witness, resolver, owned, bool(gating), retries=False, advanced=False)
        for missing in items:
            assert not graph_succeeds(witness, resolver, owned - {missing}, bool(gating), retries=False)
        assert graph_succeeds(witness, resolver, items, bool(gating), retries=False) is not bool(gating)
        assert not graph_succeeds(witness, SourcePolicy(raw, False), owned, False, retries=False)
        live = policy(2, statues=True, pool=["Bomb"], weight=100)
        assert live.grant("STATUE:353903", lambda _: True).randomized
        assert not mode_scoped_graphs(row, live)
        assert not graph_succeeds(witness, live, owned, False, retries=True)
        assert not mode_scoped_graphs(row, policy(0))
        assert not graph_succeeds(witness, policy(1, pool=["Hammer"]), owned, False, retries=False)
        starting_state = CollectionState(multiworld)
        assert not entrance.access_rule(starting_state)
        with monkeypatch.context() as closed:
            closed.setattr(entrance, "access_rule", lambda _: False)
            independent = multiworld.get_all_state()
            assert has_graph_access(world, independent, witness) and independent.has(north, 1)
            assert not entrance.can_reach(independent)
        if rooms:
            assert multiworld.get_location("Mustard Mountain - Room 16", 1).can_reach(state)

    # Both RoomSanity-off profiles are the canonical Foley-Hammer seed; the
    # additional RoomSanity-on case independently checks the visit location.
    if not rooms:
        assert_fixed_foley_hammer_routes(worlds, expected, monkeypatch, gating, keys)
        assert_short_foley_hammer_matches_generator_and_tracker(worlds, gating, keys)


@pytest.mark.parametrize("seed,gating,keys,rooms,weight,hp,east", [
    (171, 0, 0, 0, 0, 6, False), (171, 1, 1, 0, 0, 6, False), (171, 0, 0, 1, 0, 6, False),
    (218, 0, 0, 1, 100, 6, False), (171, 0, 0, 1, 0, 1, False),
    (193, 0, 0, 1, 100, 6, True), (193, 1, 1, 1, 100, 6, True),
])
def test_stock_ufo_statue_generation_and_tracker(tmp_path, monkeypatch, seed, gating, keys, rooms, weight, hp, east):
    from dataclasses import replace
    from types import SimpleNamespace

    from .test_cutter_progression import _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state
    from .. import conditional_routes
    from ..conditional_routes import graph, mode_scoped_graphs
    from ..logic_aware_shuffle import KirbyAmRoom16SourceError
    from ..traversal_data import graph_items, room_traversal_targets
    from ..traversal_rules import graph_succeeds, witness_access_rule

    options = dict(random_starting_mirror=0, advanced_logic=0, area_keys=keys, ability_gating=gating,
                   ability_randomization_mode=1, ability_randomization_no_ability_weight=weight,
                   ability_randomization_statues=1, room_sanity=rooms, accessibility="minimal",
                   start_inventory={"Cabbage Cavern West - Hub Connection": 1})
    if east:
        options.update(goal="defeat_any_area_boss", ability_randomization_passive_enemies=0,
                       ability_randomization_minibosses=1)
        options.pop("start_inventory")
    if hp == 1:
        # Generator option test only. The native no-hit replay had 6 HP.
        options.update(minimum_health=1, maximum_health=1)
    original, decoded, _ = _generate(monkeypatch, tmp_path, seed, [options])
    tracker = _rebuild_filled_archive(decoded, original)
    patch = _DummyPatch()
    write_tokens(original.worlds[1], patch)
    assert [data for _, address, data in patch.token_writes if address == timer.ROM_OFFSET] == [bytes(2)]
    expected = (frozenset(decoded["locations"][1]), True)
    contract = "mustard_room_4_16_stock_statue_ufo"
    witness = graph(contract, int(east), area_keys=bool(keys))
    other = graph(contract, int(not east), area_keys=bool(keys))
    template, slot = ("0x088B6908", "STATUE:353903") if east else ("0x088B6830", "STATUE:3538FC")
    source, = witness.placements
    assert (source.identity, source.source_key) == (template, slot)
    assert witness.required_guaranteed_source == (slot, "UFO") and witness.requires_fixed_grant
    assert sum(edge.room_transition and edge.required_equipment == {"UFO"} for edge in witness.routes) == 3
    terminal, = witness.required_targets
    landing, = (node.key for node in witness.nodes if node.room == 325)
    switch, = (edge for edge in witness.routes if edge.capability)
    assert (switch.capability, switch.target, switch.water_state) == ("switch_533_ufo_top_charge", terminal, "dry")
    assert all(edge.opens is None and edge.movement is None for edge in witness.routes)
    items = graph_items(witness)
    north = "Rainbow Route North - Hub Connection"
    key = "Mustard Mountain - Area Key"
    owned = items | {"UFO Ability"}
    assert items == ({north, key} if keys else {north})

    row = next(r for r in room_traversal_targets("switch") if r["id"] == timer.TARGET)
    owner = "REGION_MUSTARD_MOUNTAIN/ROOM_4_15"
    destination = "REGION_MUSTARD_MOUNTAIN/ROOM_4_16"
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert timer.timer_bytes(raw) == bytes(2)
        assert resolver.grant(slot, lambda _: True).guaranteed == {"UFO"}
        if weight == 100:
            assert not resolver.grant("FOLEY", lambda _: True).guaranteed
            assert resolver.grant("STATUE:353903", lambda _: True).guaranteed != {"Bomb"}
            assert not graph_succeeds(other, resolver, owned, bool(gating), retries=False)
        assert witness in mode_scoped_graphs(row, resolver, area_keys=bool(keys))
        actual, checks, goal = _swept_state(multiworld)
        assert (checks, goal) == expected
        state = multiworld.get_all_state()
        entrance = multiworld.get_entrance(format_entrance_label(owner, destination), 1)
        assert entrance.can_reach(state)
        if rooms:
            assert multiworld.get_location("Mustard Mountain - Room 16", 1).can_reach(actual)
        rule = witness_access_rule(world, resolver, (witness,), bool(gating), retries=False, advanced=False)
        assert rule(SimpleNamespace(has=lambda item, _: item in owned,
                                    can_reach_region=lambda region, _: region == format_region_label(witness.access_region)))
        assert not rule(SimpleNamespace(has=lambda item, _: item in owned,
                                        can_reach_region=lambda region, _: region in {
                                            format_region_label(owner), format_region_label(destination)}))
        trace = witness.evaluate(resolver, owned, bool(gating), advanced_logic=False)
        assert any(p.node == terminal and p.carried_room_transitions == 2 for p in trace.positions)
        assert trace.reaches(landing)
        for missing in owned:
            assert graph_succeeds(witness, resolver, owned - {missing}, bool(gating), retries=False) == (
                missing == "UFO Ability" and not gating
            )
        for edge in witness.routes:
            reduced = replace(witness, routes=tuple(route for route in witness.routes if route != edge))
            assert not reduced.evaluate(resolver, owned, bool(gating), advanced_logic=False).reaches(landing)
            if edge.source != terminal:
                assert not graph_succeeds(reduced, resolver, owned, bool(gating), retries=False)
        assert not graph_succeeds(replace(witness, placements=()), resolver, owned, False, retries=False)
        with monkeypatch.context() as locked:
            locked.setattr(entrance, "access_rule", lambda _: False)
            independent = multiworld.get_all_state()
            assert has_graph_access(world, independent, witness)
            assert not entrance.can_reach(independent)
    if weight == 100:
        # Only this stock branch lets the exact otherwise unsupported
        # required-visit profile pass its ordinary source preflight.
        omitted = tmp_path / "without_qualifying_statue_ufo"
        omitted.mkdir()
        with monkeypatch.context() as locked:
            locked.setattr(conditional_routes, "mode_scoped_graphs", lambda *a, **k: tuple(
                candidate for candidate in mode_scoped_graphs(*a, **k)
                if candidate.required_guaranteed_source != witness.required_guaranteed_source
            ))
            with pytest.raises(KirbyAmRoom16SourceError, match="100% no-ability weight"):
                _generate(locked, omitted, seed, [options])
        assert not list(omitted.rglob("*.zip"))


def test_all_normal_enemy_shuffle_requires_real_fixed_west_statue_for_stock_ufo():
    from ..conditional_routes import graph
    from ..traversal_data import graph_items

    witness = graph("mustard_room_4_16_stock_statue_ufo")
    assert witness.requires_fixed_grant
    owned = graph_items(witness) | {"UFO Ability"}
    eligible = policy(1, statues=True, pool=["UFO"], weight=100)
    assert not eligible.grant("FOLEY", lambda _: True).guaranteed
    assert eligible.grant("STATUE:3538FC", lambda _: True).guaranteed == {"UFO"}
    assert static_room16_witness(eligible) and witness.evaluate(eligible, owned, True).reaches(
        next(iter(witness.required_targets)))
    for other in (policy(1, statues=False, pool=["UFO"], weight=100),
                  policy(1, statues=True, pool=["Sword"], weight=100),
                  policy(2, statues=True, pool=["UFO"], weight=100)):
        assert not static_room16_witness(other)
    assert timer.timer_bytes(eligible.policy) == bytes(2)


@pytest.mark.parametrize("gating,keys,weight,rooms,access,goal", [
    (0, 0, 100, 1, "minimal", "defeat_any_area_boss"),
    (1, 1, 100, 1, "full", "defeat_any_area_boss"),
    (1, 1, 44, 1, "minimal", "full_completion"),
    (0, 0, 0, 0, "full", "full_completion"),
])
def test_qualified_mode2_stock_fire_archive(tmp_path, monkeypatch, gating, keys, weight, rooms, access, goal):
    import json

    from ..conditional_routes import graph, mode_scoped_graphs
    from ..traversal_data import graph_items, room_traversal_targets
    from .test_cutter_progression import _gate_words, _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    hub, key, fire = "Mustard Mountain - Hub Connection", "Mustard Mountain - Area Key", "Fire Ability"
    startup = {hub: 1}
    if keys:
        startup[key] = 1
    if gating:
        startup[fire] = 1
    options = dict(ability_randomization_mode=2, ability_randomization_statues=0, advanced_logic=0,
                   ability_randomization_no_ability_weight=weight, area_keys=keys, ability_gating=gating,
                   start_inventory=startup, random_starting_mirror=0,
                   room_sanity=rooms, goal=goal, accessibility=access)
    original, decoded, archive = _generate(monkeypatch, tmp_path, 252, [options])
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert type(raw[timer.POLICY_KEY]) is int and raw[timer.POLICY_KEY] == 0
    assert _gate_words(archive, timer.ROM_OFFSET, 2) == {1: 0}
    eligible = SourcePolicy(raw, False)
    retimed = SourcePolicy({**raw, timer.POLICY_KEY: 600}, False)
    assert eligible.writes == retimed.writes
    assert eligible.source_config == retimed.source_config and eligible.statue_mask == retimed.statue_mask
    assert static_room16_witness(eligible)
    witness = graph(timer.STOCK_FIRE, area_keys=bool(keys))
    assert witness.access_region == "REGION_MUSTARD_MOUNTAIN/ROOM_4_04"
    assert graph_items(witness) == ({hub, key} if keys else {hub})
    assert witness.required_guaranteed_source == ("STATUE:3538FF", "Fire") and witness.requires_fixed_grant
    assert [(source.identity, source.source_key) for source in witness.placements] == [
        ("room:390/template:0x088C56B0", "STATUE:3538FF"),
    ]
    target, = witness.required_targets
    landing = witness.routes[-1].target
    assert landing not in witness.required_targets
    assert not any(route.source == landing for route in witness.routes)

    owned = graph_items(witness) | {fire}
    standard = witness.evaluate(eligible, owned, bool(gating), advanced_logic=False)
    advanced = witness.evaluate(eligible, owned, bool(gating), advanced_logic=True)
    assert any(p.node == target and p.carried_room_transitions == 2 for p in standard.positions)
    assert any(p.node == landing and p.equipped == "Normal" and p.carried_room_transitions == 0
               for p in standard.positions)
    assert advanced.reaches(target) and advanced.reaches(landing)
    for needed in startup:
        assert not witness.evaluate(eligible, owned - {needed}, bool(gating)).reaches(target)
    live = SourcePolicy(raw, True)
    assert live.grant("STATUE:3538FF", lambda _: True).randomized
    assert not witness.evaluate(live, owned, bool(gating), allow_documented_retries=True).reaches(target)
    assert not witness.evaluate(policy(1, statues=True, pool=["UFO"]), owned, bool(gating)).reaches(target)
    row = next(r for r in room_traversal_targets("switch") if r["id"] == timer.TARGET)
    old = SourcePolicy({k: v for k, v in raw.items() if k != timer.POLICY_KEY}, False)
    assert witness not in mode_scoped_graphs(row, old, area_keys=bool(keys))
    assert witness not in mode_scoped_graphs(row, retimed, area_keys=bool(keys))

    exact = frozenset(decoded["locations"][1])
    for multiworld in (original, _rebuild_filled_archive(decoded, original)):
        state, checked, won = _swept_state(multiworld)
        assert (checked, won) == (exact, True)
        world = multiworld.worlds[1]
        assert json.dumps(world._enemy_copy_ability_policy, sort_keys=True) == json.dumps(raw, sort_keys=True)
        entrance = multiworld.get_entrance(
            format_entrance_label("REGION_MUSTARD_MOUNTAIN/ROOM_4_15", "REGION_MUSTARD_MOUNTAIN/ROOM_4_16"), 1)
        assert entrance.can_reach(state) and has_graph_access(world, state, witness)
        assert not entrance.access_rule(CollectionState(multiworld))
        with monkeypatch.context() as cut:
            cut.setattr(entrance, "access_rule", lambda _: False)
            independent, _, _ = _swept_state(multiworld)
            assert has_graph_access(world, independent, witness) and not entrance.can_reach(independent)
        if rooms:
            assert multiworld.get_location("Mustard Mountain - Room 16", 1).can_reach(state)

    if weight == 100 and gating:
        from .. import conditional_routes
        from ..logic_aware_shuffle import KirbyAmRoom16SourceError

        omitted = tmp_path / "without_stock_fire"
        omitted.mkdir()
        with monkeypatch.context() as cut:
            cut.setattr(conditional_routes, "mode_scoped_graphs", lambda *a, **k: tuple(
                g for g in mode_scoped_graphs(*a, **k)
                if g.required_guaranteed_source != witness.required_guaranteed_source
            ))
            with pytest.raises(KirbyAmRoom16SourceError):
                _generate(cut, omitted, 252, [options])
        assert not list(omitted.rglob("*.zip"))


@pytest.mark.parametrize(
    "case",
    ["ready", "missing_hub", "from_pool_only", "missing_key",
     "missing_fire", "statues_live", "plando", "foreign_plando",
     "scaled_enemy_hp", "wrong_mode", "legacy"],
)
def test_stock_fire_selector_defaults_to_unmodified_fallback(case):
    from types import SimpleNamespace

    hub, key, fire = "Mustard Mountain - Hub Connection", "Mustard Mountain - Area Key", "Fire Ability"
    start = {hub: 1, key: 1, fire: 1}
    if case == "missing_hub":
        start[hub] = 0
    if case == "from_pool_only":
        del start[hub]
    if case == "missing_key":
        del start[key]
    if case == "missing_fire":
        del start[fire]
    world = SimpleNamespace(
        options=SimpleNamespace(
            ability_randomization_statues=SimpleNamespace(value=int(case == "statues_live")),
            enemy_health_multiplier=SimpleNamespace(value=253 if case == "scaled_enemy_hp" else 100),
            plando_items=SimpleNamespace(value=[object()] if case == "plando" else []),
            start_inventory=SimpleNamespace(value=start),
            start_inventory_from_pool=SimpleNamespace(value={hub: 1}),
            random_starting_abilities=SimpleNamespace(value=24),
        ),
        _area_keys_enabled=lambda: True,
        _ability_gating_enabled=lambda: True,
    )
    foreign = SimpleNamespace(options=SimpleNamespace(
        plando_items=SimpleNamespace(value=[object()] if case == "foreign_plando" else []),
    ))
    world.multiworld = SimpleNamespace(worlds={1: world, 2: foreign})
    raw = policy(1 if case == "wrong_mode" else 2).policy
    if case != "legacy":
        raw = timer.configure_legacy_timer_policy(raw)
    assert timer.select_stock_fire(world, raw) == (
        {**raw, timer.POLICY_KEY: 0} if case in ("ready", "scaled_enemy_hp") else raw)


@pytest.mark.parametrize("statues,goal,room_sanity,accessibility,gating,area_keys,weight", [
    (0, "dark_mind", 1, "full", 1, 1, 0),
    (0, "full_completion", 0, "minimal", 0, 0, 0),
    (1, "dark_mind", 1, "full", 1, 1, 100),
    (1, "full_completion", 1, "minimal", 1, 0, 55),
    (1, "full_completion", 0, "full", 0, 1, 0),
])
def test_mode2_native_timing_generation_and_tracker_matrix(
    tmp_path, monkeypatch, statues, goal, room_sanity, accessibility, gating, area_keys, weight,
):
    from .test_cutter_progression import _gate_words, _generate
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    options = dict(
        random_starting_mirror=0,
        advanced_logic=0,
        ability_randomization_mode=2,
        ability_randomization_statues=statues,
        ability_randomization_no_ability_weight=weight,
        ability_gating=gating,
        area_keys=area_keys,
        room_sanity=room_sanity,
        goal=goal,
        accessibility=accessibility,
    )
    original, decoded, archive = _generate(monkeypatch, tmp_path, 4160 + statues, [options])
    raw = decoded["slot_data"][1]["enemy_copy_ability_policy"]
    assert type(raw[timer.POLICY_KEY]) is int and raw[timer.POLICY_KEY] == 0
    assert timer.timer_bytes(raw) == bytes(2)
    assert _gate_words(archive, timer.ROM_OFFSET, 2) == {1: 0}
    expected = frozenset(decoded["locations"][1])
    room16_region = format_region_label("REGION_MUSTARD_MOUNTAIN/ROOM_4_16")
    room16_location = data.locations["ROOM_SANITY_4_16"].label
    for multiworld in (original, _rebuild_filled_archive(decoded, original)):
        state, checked, won = _swept_state(multiworld)
        assert (checked, won) == (expected, True)
        assert state.can_reach_region(room16_region, 1)
        if room_sanity:
            assert multiworld.get_location(room16_location, 1).can_reach(state)


def test_mode2_two_player_multiworld_native_room16_parity(tmp_path, monkeypatch):
    import json
    from .test_cutter_progression import _gate_words, _generate

    p1 = dict(
        random_starting_mirror=0, advanced_logic=0,
        ability_randomization_mode=2, ability_randomization_statues=1,
        ability_randomization_no_ability_weight=55, ability_gating=1,
        area_keys=1, room_sanity=1, goal="full_completion", accessibility="full",
    )
    p2 = dict(
        random_starting_mirror=0, advanced_logic=0,
        ability_randomization_mode=2, ability_randomization_statues=0,
        ability_randomization_no_ability_weight=0, ability_gating=1,
        area_keys=0, room_sanity=1, goal="dark_mind", accessibility="minimal",
    )
    original, decoded, archive = _generate(monkeypatch, tmp_path, 4162, [p1, p2])
    tokens = _gate_words(archive, timer.ROM_OFFSET, 2)
    orig_state = original.get_all_state()
    room16_region = format_region_label("REGION_MUSTARD_MOUNTAIN/ROOM_4_16")
    room16_location = data.locations["ROOM_SANITY_4_16"].label
    for player in (1, 2):
        slot = json.loads(json.dumps(decoded["slot_data"][player]))
        raw = slot["enemy_copy_ability_policy"]
        assert type(raw[timer.POLICY_KEY]) is int and raw[timer.POLICY_KEY] == 0
        assert timer.timer_bytes(raw) == bytes(2)
        assert tokens[player] == 0
        assert orig_state.can_reach_region(room16_region, player)
        assert original.get_location(room16_location, player).can_reach(orig_state)
        tracker = reconstruct(slot)
        assert tracker.worlds[1]._enemy_copy_ability_policy == original.worlds[player]._enemy_copy_ability_policy
        tracker_state = tracker.get_all_state()
        assert tracker_state.can_reach_region(room16_region, 1)
        assert tracker.get_location(room16_location, 1).can_reach(tracker_state)


def test_mode2_live_statue_narrowed_pool_fails_closed():
    from ..check_accessibility import _room16_source_rejection_evidence
    from types import SimpleNamespace

    narrow = timer.configure_policy(policy(2, statues=True, pool=["Sword"], weight=0).policy)
    assert narrow[timer.POLICY_KEY] == 0
    assert not static_room16_witness(SourcePolicy(narrow, True))
    mw = SimpleNamespace(
        players=1, seed=4169,
        worlds={1: SimpleNamespace(
            options=SimpleNamespace(
                room_sanity=SimpleNamespace(value=1),
                accessibility=SimpleNamespace(value=0),
                advanced_logic=SimpleNamespace(value=0),
                ability_randomization_mode=SimpleNamespace(value=2),
            ),
            _enemy_copy_ability_policy=narrow,
        )},
    )
    assert _room16_source_rejection_evidence(
        mw, 1, [], [data.locations["ROOM_SANITY_4_16"].label], [],
    ) is not None
