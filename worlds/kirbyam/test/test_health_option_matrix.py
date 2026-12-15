"""Finite health/pool combinations; no emulator or unrestricted AP option claim."""

import logging

from collections import Counter
from itertools import product
from types import SimpleNamespace

import pytest

from BaseClasses import ItemClassification
from ..health import resolve_health_range
from .test_health_range import VALID_RANGES
from .test_item_pool import _build_world_for_create_items, _vitality_item_codes


@pytest.fixture
def quiet_pool_logs():
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


@pytest.mark.parametrize("minimum,maximum", list(product(range(1, 11), range(1, 11))))
def test_entire_health_input_domain(minimum, maximum):
    valid = minimum <= maximum
    if not valid:
        with pytest.raises(ValueError):
            resolve_health_range(minimum, maximum)
        return
    resolved = resolve_health_range(minimum, maximum)
    assert (resolved.minimum, resolved.maximum) == (minimum, maximum)
    assert resolved.vitality_count == maximum - minimum


_MODIFIERS = tuple(product((0, 2), range(2), range(2), range(2)))
_FAST_RANGES = ((1, 1), (1, 10), (5, 8), (6, 6), (6, 10), (10, 10))
_FAST_TRAPS = ((0, 100), (1, 0), (1, 1), (1, 25), (1, 50), (1, 99), (1, 100))
_ALL_TRAPS = ((0, 100), *((1, value) for value in range(101)))
_FAST_ARCHIVES = tuple((*_FAST_RANGES[scenario % len(_FAST_RANGES)], scenario) for scenario in range(12))


def pytest_generate_tests(metafunc):
    exhaustive = metafunc.config.getoption("--kirby-exhaustive", default=False)
    if "health_pool_profile" in metafunc.fixturenames:
        ranges = VALID_RANGES if exhaustive else _FAST_RANGES
        profiles = [(*bounds, *modifier) for bounds, modifier in product(ranges, _MODIFIERS)]
        metafunc.parametrize("health_pool_profile", profiles, ids=lambda case: "-".join(map(str, case)))
    if "health_archive_profile" in metafunc.fixturenames:
        profiles = [(*bounds, scenario) for bounds, scenario in product(VALID_RANGES, range(12))]
        metafunc.parametrize("health_archive_profile", profiles if exhaustive else _FAST_ARCHIVES,
                             ids=lambda case: "-".join(map(str, case)))


def test_health_pool_percentages_and_modifiers(health_pool_profile, quiet_pool_logs, request):
    minimum, maximum, shards, no_lives, maps, gating = health_pool_profile
    trap_profiles = _ALL_TRAPS if request.config.getoption("--kirby-exhaustive") else _FAST_TRAPS
    for traps, percentage in trap_profiles:
        world, locations = _build_world_for_create_items(
            shards, start_with_all_maps=maps, enable_traps=traps, trap_fill_percentage=percentage,
        )
        world.options.minimum_health = SimpleNamespace(value=minimum)
        world.options.maximum_health = SimpleNamespace(value=maximum)
        world.options.no_extra_lives.value = no_lives
        world.options.ability_gating = SimpleNamespace(value=gating)
        world.create_items()
        pool = world.multiworld.itempool
        context = (*health_pool_profile, traps, percentage)
        assert len(pool) == sum(loc.item is None for loc in locations), context
        vitality = _vitality_item_codes()
        assert Counter(item.code for item in pool if item.code in vitality) == Counter(
            sorted(vitality)[:maximum - minimum]
        ), context
        filler = [item for item in pool if "Filler" in item.tags]
        trap_items = [item for item in pool if item.classification == ItemClassification.trap]
        disposable_count = len(filler) + len(trap_items)
        assert len(trap_items) == (disposable_count * percentage // 100 if traps else 0), context
        filler_names = set(world._active_filler_pool())
        trap_names = set(world._active_trap_pool())
        assert all(item.name in filler_names for item in filler), context
        assert all(item.name in trap_names for item in trap_items), context
        if maximum == 1:
            assert not {"Small Food", "Energy Drink", "Hunk of Meat", "Max Tomato"}.intersection(
                item.name for item in pool
            ), context
        if minimum == 1:
            assert "Health Down Trap" not in trap_names, context
        if no_lives:
            assert "1-Up" not in filler_names, context


def test_trap_rounding_at_every_percentage():
    from ..item_pool_policy import trap_slots
    # 0..399 covers all supported local pool sizes (Room Sanity included).
    for disposable, percentage in product(range(400), range(101)):
        count = trap_slots(disposable, percentage)
        assert 100 * count <= disposable * percentage < 100 * (count + 1)


def test_health_cross_option_archive_generation(monkeypatch, tmp_path, health_archive_profile):
    """Use all scenario classes in PRs; exhaust every health pair on demand."""
    minimum, maximum, scenario = health_archive_profile
    from .support.source_policy import keep_historical_room16_assignment

    keep_historical_room16_assignment(monkeypatch)
    from .support.integration_generation import generate_archive_from_fixture, load_multidata_from_archive

    ability_mode = (scenario // 4) % 3
    no_ability_weight = (0, 50, 100)[scenario % 3]
    randomize_statues = (scenario // 5) % 2
    player = tmp_path / "player.yaml"
    player.write_text(
        "name: Health Matrix\ngame: Kirby & The Amazing Mirror\nKirby & The Amazing Mirror:\n"
        f"  minimum_health: {minimum}\n  maximum_health: {maximum}\n"
        f"  goal: {scenario % 3}\n  configured_area_boss: {scenario % 8}\n"
        f"  shards: {(scenario % 2) * 2}\n  room_sanity: {scenario % 2}\n"
        f"  ability_gating: {(scenario // 2) % 2}\n"
        f"  start_with_all_maps: {(scenario // 3) % 2}\n"
        f"  no_extra_lives: {(scenario // 2) % 2}\n"
        f"  enable_traps: {(scenario // 3) % 2}\n"
        f"  trap_fill_percentage: {(0, 1, 25, 99, 100)[scenario % 5]}\n"
        f"  death_link: {scenario % 2}\n"
        f"  enemy_health_multiplier: {(50, 100, 500)[scenario % 3]}\n"
        f"  ability_randomization_mode: {ability_mode}\n"
        f"  ability_randomization_no_ability_weight: {no_ability_weight}\n"
        f"  ability_randomization_boss_spawns: {scenario % 2}\n"
        f"  ability_randomization_minibosses: {(scenario // 2) % 2}\n"
        f"  ability_randomization_passive_enemies: {(scenario // 4) % 2}\n"
        f"  ability_randomization_statues: {randomize_statues}\n",
        encoding="utf-8",
    )
    if scenario in {5, 7, 9, 11}:
        # These exact RoomSanity samples cannot guarantee a reviewed Foley source.
        # Preserve the rejection and audit, then exercise the same health/pool
        # combination in a separately generated RoomSanity-off positive archive.
        from .. import check_accessibility
        from ..check_accessibility import KirbyAmCheckAccessibilityError
        from ..traversal import SourcePolicy
        from .support.check_accessibility import audit_local_checks

        validated = []
        original_validate = check_accessibility.validate_all_checks

        def capture_validation(multiworld, players):
            validated.append(multiworld)
            original_validate(multiworld, players)

        with monkeypatch.context() as scoped:
            scoped.setattr(check_accessibility, 'validate_all_checks', capture_validation)
            with pytest.raises(KirbyAmCheckAccessibilityError) as caught:
                generate_archive_from_fixture(player, tmp_path / 'rejected', seed=934 + scenario)
        assert len(validated) == 1
        world = validated[0].worlds[1]
        assert (world.options.minimum_health.value, world.options.maximum_health.value) == (minimum, maximum)
        assert world.options.room_sanity.value == 1 and world.options.advanced_logic.value == 0
        assert world.options.ability_randomization_mode.value == ability_mode
        guaranteed = SourcePolicy(world._enemy_copy_ability_policy).grant('FOLEY', lambda _: True).guaranteed
        assert not (len(guaranteed) == 1 and guaranteed <= {'Bomb', 'UFO'})
        audit = audit_local_checks(validated[0], 1)
        assert audit.unfilled == ()
        assert audit.inventory_unreachable == audit.progression_unreachable == ('Mustard Mountain - Room 16',)
        assert str(caught.value).splitlines()[-1] == (
            "Player 1 (Health Matrix): unfilled=[]; unavailable even with all inventory=['Mustard Mountain - Room 16']; "
            "unreachable from placed progression=[]")
        assert not tuple((tmp_path / 'rejected').glob('*.zip'))
        vitality = _vitality_item_codes()
        assert Counter(loc.item.code for loc in validated[0].get_locations(1)
                       if loc.item and loc.item.code in vitality) == Counter(
            sorted(vitality)[:maximum - minimum])
        original_yaml = player.read_text(encoding='utf-8')
        assert original_yaml.count('  room_sanity: 1\n') == 1
        player.write_text(original_yaml.replace('  room_sanity: 1\n', '  room_sanity: 0\n'), encoding='utf-8')
    archive = generate_archive_from_fixture(player, tmp_path / "output", seed=934 + scenario)
    decoded = load_multidata_from_archive(archive)
    slot_data = decoded["slot_data"][1]
    assert (slot_data["minimum_health"], slot_data["maximum_health"]) == (minimum, maximum)
    vitality = _vitality_item_codes()
    assert Counter(item[0] for item in decoded["locations"][1].values() if item[0] in vitality) == Counter(
        sorted(vitality)[:maximum - minimum]
    )
