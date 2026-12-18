"""A beatable minimal seed and an all-inventory state do not prove all checks."""

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from BaseClasses import CollectionState, Item, ItemClassification, Location, MultiWorld, Region
from Options import Accessibility, PerGameCommonOptions
from test.general import TestWorld

from .support.check_accessibility import audit_local_checks


def fixture_world(players: int = 1) -> MultiWorld:
    multiworld = MultiWorld(players)
    multiworld.player_name = {player: f"Player {player}" for player in multiworld.player_ids}
    for player in multiworld.player_ids:
        world = TestWorld(multiworld, player)
        # Other loaded worlds' CollectionState mixins inspect every world's game.
        multiworld.game[player] = world.game
        world.options = cast(PerGameCommonOptions, SimpleNamespace(accessibility=Accessibility.from_any("minimal")))
        multiworld.worlds[player] = world
        multiworld.regions.append(Region("Menu", player, multiworld))
        multiworld.completion_condition[player] = lambda state: True
    multiworld.state = CollectionState(multiworld)
    return multiworld


def test_fixture_world_has_game_identity_for_global_logic_mixins() -> None:
    multiworld = fixture_world(2)
    assert {player: world.game for player, world in multiworld.worlds.items()} == multiworld.game


def add_check(multiworld: MultiWorld, name: str, player: int = 1) -> Location:
    region = multiworld.get_region("Menu", player)
    location = Location(player, name, 100 + len(multiworld.get_locations()), region)
    region.locations.append(location)
    return location


def place(multiworld: MultiWorld, location: Location, name: str, player: int = 1,
          classification: ItemClassification = ItemClassification.progression) -> Item:
    item = Item(name, classification, 1, player)
    multiworld.itempool.append(item)
    multiworld.push_item(location, item, collect=False)
    return item


def test_self_locked_permission_is_not_hidden_by_all_inventory_or_minimal_goal() -> None:
    multiworld = fixture_world()
    locked = add_check(multiworld, "Locked check")
    locked.access_rule = lambda state: state.has("Permission", 1)
    place(multiworld, locked, "Permission")
    place(multiworld, add_check(multiworld, "Reachable advancement"), "Unrelated progress")
    audit = audit_local_checks(multiworld, 1)
    assert multiworld.can_beat_game()
    assert multiworld.fulfills_accessibility()
    assert audit.inventory_unreachable == ()
    assert audit.progression_unreachable == ("Locked check",)
    assert audit.unfilled == ()
    assert multiworld.worlds[1].options.accessibility.current_key == "minimal"


@pytest.mark.parametrize("remote_reachable", [False, True])
def test_foreign_deliveries_require_an_independently_reachable_location(remote_reachable: bool) -> None:
    multiworld = fixture_world(2)
    target = add_check(multiworld, "Local target")
    target.access_rule = lambda state: state.has("Permission", 1)
    place(multiworld, target, "Filler", classification=ItemClassification.filler)
    remote = add_check(multiworld, "Foreign source", 2)
    remote.access_rule = lambda state: remote_reachable
    place(multiworld, remote, "Permission")
    unrelated = add_check(multiworld, "Unrelated unreachable", 2)
    unrelated.access_rule = lambda state: False
    place(multiworld, unrelated, "Filler", 2, ItemClassification.filler)
    audit = audit_local_checks(multiworld, 1)
    assert audit.inventory_unreachable == ()
    assert audit.progression_unreachable == (() if remote_reachable else ("Local target",))
    assert audit.unfilled == ()


def test_unreachable_without_any_assignment_is_a_separate_failure() -> None:
    multiworld = fixture_world()
    impossible = add_check(multiworld, "No source witness")
    impossible.access_rule = lambda state: False
    place(multiworld, impossible, "Filler", classification=ItemClassification.filler)
    audit = audit_local_checks(multiworld, 1)
    assert audit.inventory_unreachable == audit.progression_unreachable == ("No source witness",)


def test_useful_permission_is_not_promoted_by_the_audit() -> None:
    multiworld = fixture_world()
    source = add_check(multiworld, "Source")
    place(multiworld, source, "Misclassified permission", classification=ItemClassification.useful)
    target = add_check(multiworld, "Target")
    target.access_rule = lambda state: state.has("Misclassified permission", 1)
    place(multiworld, target, "Filler", classification=ItemClassification.filler)
    audit = audit_local_checks(multiworld, 1)
    assert audit.inventory_unreachable == audit.progression_unreachable == ("Target",)


def test_precollected_permission_works_without_modifying_global_state() -> None:
    multiworld = fixture_world()
    target = add_check(multiworld, "Target")
    target.access_rule = lambda state: state.has("Permission", 1)
    place(multiworld, target, "Filler", classification=ItemClassification.filler)
    multiworld.push_precollected(Item("Permission", ItemClassification.progression, 1, 1))
    before = multiworld.state.copy()
    first = audit_local_checks(multiworld, 1)
    assert first == audit_local_checks(multiworld, 1)
    assert first.inventory_unreachable == first.progression_unreachable == first.unfilled == ()
    assert multiworld.state.prog_items == before.prog_items
    assert multiworld.state.locations_checked == before.locations_checked


def test_unfilled_check_never_counts_as_valid_completed_generation() -> None:
    multiworld = fixture_world()
    add_check(multiworld, "Unfilled")
    audit = audit_local_checks(multiworld, 1)
    assert audit.inventory_unreachable == audit.progression_unreachable == ()
    assert audit.unfilled == ("Unfilled",)


@pytest.mark.parametrize("break_cycle", [False, True])
def test_cross_player_cycle_and_valid_remote_unlock_chain(break_cycle: bool) -> None:
    multiworld = fixture_world(2)
    first = add_check(multiworld, "Player one locked", 1)
    first.access_rule = lambda state: state.has("First permission", 1)
    place(multiworld, first, "Second permission", 2)
    second = add_check(multiworld, "Player two locked", 2)
    second.access_rule = lambda state: state.has("Second permission", 2)
    place(multiworld, second, "First permission", 1)
    if break_cycle:
        place(multiworld, add_check(multiworld, "Independent remote unlock", 2), "First permission", 1)
    for player, target in ((1, first), (2, second)):
        audit = audit_local_checks(multiworld, player)
        assert audit.inventory_unreachable == ()
        assert audit.progression_unreachable == (() if break_cycle else (target.name,))


def test_excluded_physical_check_is_still_a_check_but_addressless_event_is_not() -> None:
    from BaseClasses import LocationProgressType

    multiworld = fixture_world()
    excluded = add_check(multiworld, "Excluded physical check")
    excluded.progress_type = LocationProgressType.EXCLUDED
    excluded.access_rule = lambda state: False
    place(multiworld, excluded, "Filler", classification=ItemClassification.filler)
    event = Location(1, "Unreachable event", None, multiworld.get_region("Menu", 1))
    event.access_rule = lambda state: False
    multiworld.get_region("Menu", 1).locations.append(event)
    audit = audit_local_checks(multiworld, 1)
    assert audit.inventory_unreachable == audit.progression_unreachable == (excluded.name,)
    assert audit.unfilled == ()


def test_production_validator_catches_cycle_without_state_mutation() -> None:
    from ..check_accessibility import KirbyAmCheckAccessibilityError, validate_all_checks

    multiworld = fixture_world(2)
    for player, other in ((1, 2), (2, 1)):
        target = add_check(multiworld, f"Locked {player}", player)

        def rule(state: CollectionState, player: int = player) -> bool:
            return state.has("Permission", player)
        target.access_rule = rule
        place(multiworld, target, "Permission", other)
    before = multiworld.state.copy()
    with pytest.raises(KirbyAmCheckAccessibilityError, match="unreachable from placed progression") as error:
        validate_all_checks(multiworld, multiworld.player_ids)
    assert "Locked 1" in str(error.value) and "Locked 2" in str(error.value)
    assert "unavailable even with all inventory=[]" in str(error.value)
    assert multiworld.state.prog_items == before.prog_items
    assert multiworld.state.locations_checked == before.locations_checked
    assert all(world.options.accessibility.current_key == "minimal" for world in multiworld.worlds.values())


def test_production_validator_ignores_non_target_player_checks() -> None:
    from ..check_accessibility import validate_all_checks

    multiworld = fixture_world(2)
    target = add_check(multiworld, "Target")
    target.access_rule = lambda state: state.has("Permission", 1)
    place(multiworld, target, "Filler", classification=ItemClassification.filler)
    place(multiworld, add_check(multiworld, "Remote source", 2), "Permission", 1)
    unrelated = add_check(multiworld, "Remote closed check", 2)
    unrelated.access_rule = lambda state: False
    place(multiworld, unrelated, "Filler", 2, ItemClassification.filler)
    validate_all_checks(multiworld, (1,))


def test_successful_production_audit_never_constructs_all_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    from ..check_accessibility import validate_all_checks

    multiworld = fixture_world()
    place(multiworld, add_check(multiworld, "Open check"), "Filler", classification=ItemClassification.filler)
    monkeypatch.setattr(multiworld, "get_all_state", lambda: pytest.fail("Success needs only the actual fill sweep"))
    validate_all_checks(multiworld, (1,))


@pytest.mark.parametrize("case", ["50", "232", "303"])
def test_minimal_fill_avoids_reproduced_progression_cycles(caplog, monkeypatch, tmp_path, case) -> None:
    """Replay the Cabbage hub cycle and the direct Wheel and Mustard self-locks."""
    import settings
    import Utils
    import yaml

    from .. import KirbyAmWorld, check_accessibility
    from ..generation_logging import GENERATION_DIAGNOSTIC
    from .support.gsheet_playtest_history import omit_expanded_central_master_routes
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
    from .support.phone_activation_history import use_legacy_single_phone_pool_count
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    omit_expanded_central_master_routes(monkeypatch)
    use_legacy_single_phone_pool_count(monkeypatch)

    fixtures = Path(__file__).with_name("data") / "minimal_fill_replays.yaml"
    replay = yaml.safe_load(fixtures.read_text(encoding="utf-8"))[case]
    monkeypatch.setattr(settings, "skip_autosave", True)
    monkeypatch.setattr(settings, "no_gui", True)
    monkeypatch.setattr(Utils, "init_logging", lambda *args, **kwargs: None)
    filename = f"{case}-0.yaml"
    player_yaml = tmp_path / filename
    player_yaml.write_text(yaml.safe_dump(replay["player_yaml"], sort_keys=False), encoding="utf-8")

    real_validate = check_accessibility.validate_all_checks
    exact_placements = replay["locked_placements"]
    expected_dependencies = {}
    legacy = True
    generated = None

    def inspect(multiworld, players):
        nonlocal generated
        assert multiworld.worlds[1].options.accessibility == Accessibility.option_minimal
        assert not {item.code for item in multiworld.precollected_items[1]} & set(exact_placements.values())
        audit = audit_local_checks(multiworld, 1)
        assert audit.inventory_unreachable == audit.unfilled == ()
        addressed = {location.address: location for location in multiworld.get_locations(1) if location.address}
        if legacy:
            assert len(audit.progression_unreachable) == replay["stranded_checks"]
            for location, item in exact_placements.items():
                assert addressed[location].name in audit.progression_unreachable
                assert addressed[location].item.code == item
                expected_dependencies[addressed[location].item.name] = addressed[location].name
        else:
            assert audit.progression_unreachable == ()
            generated = multiworld
        real_validate(multiworld, players)

    monkeypatch.setattr(check_accessibility, "validate_all_checks", inspect)
    baseline = tmp_path / "baseline"
    with monkeypatch.context() as previous:
        # These Off/Advanced Shuffle profiles did not request full fill before the fix.
        previous.setattr(KirbyAmWorld, "fill_hook", lambda self, *args: None)
        with (caplog.at_level(logging.INFO, logger="Kirby & The Amazing Mirror"),
              pytest.raises(check_accessibility.KirbyAmCheckAccessibilityError, match="all-check validation failed")):
            generate_archive_from_fixture(player_yaml, baseline, replay["seed"], player_filename=filename)
    assert not list(baseline.glob("*.zip"))
    reports = [json.loads(record.message[len(GENERATION_DIAGNOSTIC):]) for record in caplog.records
               if record.message.startswith(GENERATION_DIAGNOSTIC)]
    failure, = [report for report in reports if report["kind"] == "check_accessibility_failure"]
    probe = failure["placed_progression_probe"]
    assert 1 <= probe["tested"] <= min(32, probe["candidate_count"])
    assert len(probe["immediate_unlocks"]) <= 5
    for item, check in expected_dependencies.items():
        row, = [row for row in probe["immediate_unlocks"] if row["item"] == item]
        assert row["opens_own_placement"] == [check]
        assert row["placement_checks"] == [check]
        assert row["owner"] == 1
        assert row["immediate_check_count"] == {"50": 353, "232": 1, "303": 14}[case]

    legacy = False
    archive = generate_archive_from_fixture(player_yaml, tmp_path / "fixed", replay["seed"], player_filename=filename)
    decoded = load_multidata_from_archive(archive)
    placed = {item for item, owner, _ in decoded["locations"][1].values() if owner == 1}
    assert set(exact_placements.values()) <= placed
    assert generated is not None
    tracker = _rebuild_filled_archive(decoded, generated)
    assert _swept_state(tracker)[1:] == _swept_state(generated)[1:] == (frozenset(decoded["locations"][1]), True)

@pytest.mark.parametrize(("case", "self_locked"), [
    ("242", ("Mustard Mountain - Goal Game 1", "Rainbow Route East - Hub Connection")),
    ("394", ("Candy Constellation Chest Room 1 - Big Chest", "Stone Ability")),
    ("490", None),
])
def test_dark_mind_minimal_fills_optional_branches(tmp_path, monkeypatch, case, self_locked):
    import settings
    import Utils
    import yaml

    from .. import KirbyAmWorld, check_accessibility
    from ..options import Goal
    from .support.gsheet_playtest_history import omit_expanded_central_master_routes
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive
    from .support.phone_activation_history import use_legacy_single_phone_pool_count
    from .test_standard_carry_seed_replay import _rebuild_filled_archive, _swept_state

    omit_expanded_central_master_routes(monkeypatch)
    use_legacy_single_phone_pool_count(monkeypatch)

    fixtures = Path(__file__).with_name("data") / "minimal_fill_replays.yaml"
    replay = yaml.safe_load(fixtures.read_text(encoding="utf-8"))[case]
    filename = f"{case}-0.yaml"
    source = tmp_path / filename
    source.write_text(yaml.safe_dump(replay["player_yaml"], sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(settings, "skip_autosave", True)
    monkeypatch.setattr(settings, "no_gui", True)
    monkeypatch.setattr(Utils, "init_logging", lambda *args, **kwargs: None)
    before = True
    generated = None
    prior_start = None
    real_validate = check_accessibility.validate_all_checks

    def inspect(multiworld, players):
        nonlocal generated, prior_start
        world = multiworld.worlds[1]
        assert world.options.goal.value == Goal.option_dark_mind
        assert world.options.accessibility == Accessibility.option_minimal
        precollected = sorted(item.code for item in multiworld.precollected_items[1])
        audit = audit_local_checks(multiworld, 1)
        assert audit.inventory_unreachable == audit.unfilled == ()
        if before:
            prior_start = precollected
            assert len(audit.progression_unreachable) == replay["stranded_checks"]
            if self_locked:
                check_name, item_name = self_locked
                state, _, _ = _swept_state(multiworld)
                check = multiworld.get_location(check_name, 1)
                assert check.item.name == item_name and not check.can_reach(state)
                state.collect(check.item, prevent_sweep=True)
                assert check.can_reach(state)
        else:
            assert precollected == prior_start
            assert not audit.progression_unreachable
            generated = multiworld
        real_validate(multiworld, players)

    monkeypatch.setattr(check_accessibility, "validate_all_checks", inspect)
    rejected = tmp_path / "rejected"
    with monkeypatch.context() as previous:
        previous.setattr(KirbyAmWorld, "fill_hook", lambda self, *args: None)
        with pytest.raises(check_accessibility.KirbyAmCheckAccessibilityError):
            generate_archive_from_fixture(source, rejected, replay["seed"], player_filename=filename)
    assert not list(rejected.glob("*.zip"))

    before = False
    archive = generate_archive_from_fixture(source, tmp_path / "fixed", replay["seed"], player_filename=filename)
    decoded = load_multidata_from_archive(archive)
    assert generated is not None
    tracker = _rebuild_filled_archive(decoded, generated)
    assert _swept_state(tracker)[1:] == _swept_state(generated)[1:] == (frozenset(decoded["locations"][1]), True)
