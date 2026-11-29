"""The live-random Normal route requires the exact published ROM patch contract."""
from copy import deepcopy

import pytest
from BaseClasses import CollectionState
from ..conditional_routes import Room16TimerContract as timer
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
    assert patched == {**raw, timer.POLICY_KEY: timer.TIMER_FRAMES}
    for source in ('FOLEY', 'HOT_HEAD', 'WADDLE_DEE'):
        assert SourcePolicy(raw).grant(source, lambda _: True) == SourcePolicy(patched).grant(source, lambda _: True)
    assert not static_room16_witness(SourcePolicy(raw))
    assert static_room16_witness(SourcePolicy(patched))
    for mode in (0, 1):
        original = policy(mode).policy
        assert timer.configure_policy(original) is original
        assert timer.timer_bytes(original) == bytes(2)
    assert not timer.graph().placements
    assert not any(r.opens for r in timer.graph().routes)


@pytest.mark.parametrize('mode,value', [(0, 600), (1, 600), (2, True), (2, 599), (2, '600')])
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
    assert values == [(600 if mode == 2 else 0).to_bytes(2, 'little')]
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
    assert rebuilt.get_all_state().can_reach_region('REGION_MUSTARD_MOUNTAIN/ROOM_4_16', 1)
    state = CollectionState(rebuilt)
    assert not has_graph_access(rebuilt.worlds[1], state, timer.graph())
    old = deepcopy(slot)
    del old['enemy_copy_ability_policy'][timer.POLICY_KEY]
    historical = reconstruct(old)
    assert timer.POLICY_KEY not in historical.worlds[1]._enemy_copy_ability_policy
    assert not historical.get_all_state().can_reach_region('REGION_MUSTARD_MOUNTAIN/ROOM_4_16', 1)



@pytest.mark.parametrize("gating,keys,rooms", [(0, 0, 0), (1, 1, 0), (0, 0, 1)])
def test_stock_bomb_statue_generation_and_tracker(tmp_path, monkeypatch, gating, keys, rooms):
    from .test_cutter_progression import _generate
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
    assert _swept_state(original)[1:] == _swept_state(tracker)[1:] == (frozenset(decoded["locations"][1]), True)
    witness = graph("mustard_room_4_16_stock_statue_bomb", area_keys=bool(keys))
    assert [(p.identity, p.source_key) for p in witness.placements] == [("0x088B6908", "STATUE:353903")]
    row = next(r for r in room_traversal_targets("switch") if r["id"] == timer.TARGET)
    owner = "REGION_MUSTARD_MOUNTAIN/ROOM_4_15"
    destination = "REGION_MUSTARD_MOUNTAIN/ROOM_4_16"
    items = graph_items(witness)
    north = "Rainbow Route North - Hub Connection"
    key = "Mustard Mountain - Area Key"
    assert items == ({north, key} if keys else {north})
    for multiworld in (original, tracker):
        world = multiworld.worlds[1]
        raw = world._enemy_copy_ability_policy
        resolver = SourcePolicy.for_world(world, raw)
        assert resolver.grant("STATUE:353903", lambda _: True).guaranteed == {"Bomb"}
        assert resolver.grant("FOLEY", lambda _: True).guaranteed == {"Hammer"}
        assert not target_applies(row, resolver)
        assert timer.timer_bytes(raw) == bytes(2)
        assert mode_scoped_graphs(row, resolver, area_keys=bool(keys)) == (witness,)
        assert static_room16_witness(resolver)
        state = multiworld.get_all_state()
        entrance = multiworld.get_entrance(f"{owner} -> {destination}", 1)
        assert entrance.can_reach(state)
        owned = items | {"Bomb Ability"}
        assert graph_succeeds(witness, resolver, owned, bool(gating), retries=False, advanced=False)
        for missing in items:
            assert not graph_succeeds(witness, resolver, owned - {missing}, bool(gating), retries=False)
        assert not graph_succeeds(witness, resolver, items, True, retries=False)
        assert not graph_succeeds(witness, SourcePolicy(raw, False), owned, False, retries=False)
        live = policy(2, statues=True, pool=["Bomb"], weight=100)
        assert live.grant("STATUE:353903", lambda _: True).randomized
        assert not mode_scoped_graphs(row, live)
        assert not graph_succeeds(witness, live, owned, False, retries=True)
        assert not mode_scoped_graphs(row, policy(0))
        assert not graph_succeeds(witness, policy(1, pool=["Hammer"]), owned, False, retries=False)
        starting_state = CollectionState(multiworld)
        assert not entrance.access_rule(starting_state)
        entrance.access_rule = lambda _: False
        independent = multiworld.get_all_state()
        assert has_graph_access(world, independent, witness) and independent.has(north, 1)
        assert not entrance.can_reach(independent)
        if rooms:
            assert multiworld.get_location("Room 4-16", 1).can_reach(state)
