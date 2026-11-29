"""Real generation and slot-data rebuild of the reviewed Missile race exception."""

from collections.abc import Iterable
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from BaseClasses import CollectionState, MultiWorld

from .. import check_accessibility
from ..data import data
from ..traversal import SourcePolicy
from ..wheel_traversal import LOCAL_SOURCE_REGION, RACE, RACE_ENTRANCE, missile_graph
from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
from .test_universal_tracker import reconstruct


@pytest.mark.parametrize(("mode", "advanced", "keys", "gating", "missile_allowed"), [
    pytest.param(0, 0, 1, 0, False, id="standard-stock"),
    pytest.param(0, 1, 1, 0, True, id="advanced-reviewed-stock"),
    pytest.param(0, 1, 0, 0, False, id="advanced-without-area-keys"),
    pytest.param(0, 1, 1, 1, False, id="advanced-with-ability-gating"),
    pytest.param(1, 1, 1, 0, False, id="advanced-shuffle"),
    pytest.param(2, 1, 1, 0, False, id="advanced-completely-random"),
])
def test_generated_archive_and_tracker_respect_missile_race_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: int, advanced: int, keys: int, gating: int,
    missile_allowed: bool,
) -> None:
    exact_location = data.locations["MINOR_CHEST_RAINBOW_ROUTE_1_06_UPPER"]
    assert exact_location.location_id == 3960567 and exact_location.source_rom_offset == 0x008B7288
    missile = missile_graph()
    source, = missile.placements
    assert source.source_key == "BANG_BANG" and source.identity == "room:503/template:0x088B8E64"
    # The admitted exception is a distinct, short route; it is not enabled
    # merely because the stock physical carrier fits the Standard carry budget.
    endpoint, = missile.required_targets
    replay = missile.evaluate(SourcePolicy({"mode": 0}), frozenset(), False, advanced_logic=False)
    assert any(p.node == endpoint and p.equipped == "Missile" and p.carried_room_transitions == 2
               for p in replay.positions)

    generated: list[MultiWorld] = []
    validate_all = check_accessibility.validate_all_checks

    def capture(multiworld: MultiWorld, players: Iterable[int]) -> None:
        validate_all(multiworld, players)
        generated.append(multiworld)

    monkeypatch.setattr(check_accessibility, "validate_all_checks", capture)
    player = tmp_path / "Kirby.yaml"
    game = "Kirby & The Amazing Mirror"
    player.write_text(json.dumps({"name": "Kirby", "game": game, game: {
        "ability_randomization_mode": mode,
        "advanced_logic": advanced,
        "area_keys": keys,
        "ability_gating": gating,
        "accessibility": "full",
        "random_starting_mirror": 0,
    }}), encoding="utf-8")
    archive = generate_archive_from_fixture(player, tmp_path / "output", seed=1097)
    payload = load_multidata_from_archive(archive)
    assert exact_location.location_id in payload["locations"][1]
    original, = generated
    assert original.can_beat_game() and original.fulfills_accessibility()
    rebuilt = reconstruct(json.loads(json.dumps(payload["slot_data"][1])))

    assert len({missile.access_region, LOCAL_SOURCE_REGION, RACE["region"]}) == 3
    for multiworld in (original, rebuilt):
        gate = multiworld.get_entrance(RACE_ENTRANCE, 1)
        chest = multiworld.get_location(exact_location.label, 1)
        assert chest.address == exact_location.location_id
        assert gate.connected_region is chest.parent_region

        # Restrict independent reachability to one feeder at a time so the
        # unmodified Wheel or Copy Room OR branches cannot mask the Missile result.
        state = CollectionState(multiworld)
        probe = SimpleNamespace(has=state.has, can_reach_region=lambda name, player: name == missile.access_region)
        assert gate.access_rule(probe) is missile_allowed
        probe.can_reach_region = lambda name, player: name == RACE["region"]
        assert not gate.access_rule(probe), "reaching the gate does not reach the source"
        if mode == 0:
            probe.can_reach_region = lambda name, player: name == LOCAL_SOURCE_REGION
            assert gate.access_rule(probe) is (gating == 0), "stock Wheel is still the Standard option"
            state.collect(multiworld.worlds[1].create_item("Wheel Ability"), prevent_sweep=True)
            assert gate.access_rule(probe), "stock Wheel must work after permission if gating is on"
