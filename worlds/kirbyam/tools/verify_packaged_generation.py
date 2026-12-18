"""Generate real archives from an installed Kirby APWorld across finite option cases.

Run with the selected AP runtime as cwd and its Python interpreter. The runtime
must load only the candidate Kirby APWorld (no loose Kirby world). --output keeps
summaries and unexpected failures; verified cases are removed after checking
their archive or their exact expected rejection. No ROM or emulator is used.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import io
import itertools
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Any, Callable, Iterator
import zipfile


_ROOM16_ZERO_ABILITY = "room16_shuffled_no_ability"


def matrix_cases() -> Iterator[tuple[int, dict[str, Any]]]:
    """Exhaust the six graph-affecting factors; cycle independent boundary profiles."""
    health = [(lo, hi) for lo in range(1, 11) for hi in range(lo, 11)]
    graph = itertools.product(range(3), range(8), range(2), (0, 2), range(2), range(2))
    for index, (goal, boss, rooms, shards, gating, maps) in enumerate(graph):
        lo, hi = health[index % len(health)]
        yield index, {
            'goal': goal, 'configured_area_boss': boss, 'room_sanity': rooms,
            'shards': shards, 'ability_gating': gating, 'start_with_all_maps': maps,
            'minimum_health': lo, 'maximum_health': hi,
            'starting_kirby_color': ([
                *range(65), 'random', 'random_color_per_room',
                'random_color_per_hit', 'random_color_per_death',
            ])[index % 69],
            'no_extra_lives': (index // 2) % 2, 'enable_traps': index % 2,
            'trap_fill_percentage': (0, 1, 25, 99, 100)[index % 5],
            'enemy_health_multiplier': (50, 100, 500)[index % 3],
            'death_link': (index // 3) % 2, 'ability_randomization_mode': (index // 4) % 3,
            'ability_randomization_no_ability_weight': (0, 55, 100)[index % 3],
            'ability_randomization_boss_spawns': index % 2,
            'ability_randomization_minibosses': (index // 2) % 2,
            'ability_randomization_passive_enemies': (index // 4) % 2,
            'ability_randomization_statues': (index // 5) % 2,
            'progression_balancing': (0, 50, 99)[index % 3],
        }


def current_feature_cases() -> list[tuple[int, dict[str, Any]]]:
    """Small package smoke set covering the current goals and option edges."""
    baseline = next(matrix_cases())[1]
    cases: tuple[dict[str, Any], ...] = (
        dict(goal=4, required_area_bosses=3, area_keys=0, advanced_logic=1,
             minimum_health=1, maximum_health=1, starting_kirby_color=64),
        dict(goal=5, area_keys=1, room_sanity=1, minimum_health=6, maximum_health=10),
        dict(goal=6, area_keys=1, ability_gating=1, random_starting_abilities=2,
             enable_traps=1, exclude_trap_types=["Bomb Trap"], trap_fill_percentage=100,
             starting_kirby_color="random_color_per_room"),
    )
    return [(index, {**baseline, **options}) for index, options in enumerate(cases, start=1000)]


def player_profiles(options: dict[str, Any], players: int) -> Iterator[dict[str, Any]]:
    """Yield the actual per-player options, including heterogeneous slots."""
    yield dict(options)
    if players == 2:
        yield dict(options, room_sanity=1 - int(options['room_sanity']), minimum_health=1,
                   maximum_health=10)


def expected_rejection(profiles: Any) -> str | None:
    """The matrix's non-completion, standard-logic Room16 has no local carrier."""
    if any(profile['room_sanity'] and profile['ability_randomization_mode'] == 1
           and profile['ability_randomization_no_ability_weight'] == 100
           for profile in profiles):
        return _ROOM16_ZERO_ABILITY
    return None


def verify_generation(
    generate: Callable[[], Any], rejection_type: type[BaseException], expected: str | None
) -> bool:
    """Only accept the exact documented source-planning rejection."""
    try:
        generate()
    except rejection_type as error:
        if expected is None or getattr(error, '_kirby_source_planning', None) != (
            expected, {'full_completion': False}
        ):
            raise
        return False
    if expected is not None:
        raise AssertionError(f'Generation succeeded but expected {expected}')
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apworld', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seeds', type=int, nargs='+', default=[935, 202610120972, 0])
    parser.add_argument('--limit', type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--copy-room-precollection', action='store_true')
    mode.add_argument('--current-features', action='store_true')
    args = parser.parse_args()
    # Resolve the AP runtime, not the directory containing this verification tool.
    sys.path.insert(0, str(Path.cwd()))
    importlib.import_module('unittest')  # Enable AP_TEST_WORLDS in test runtimes.
    os.environ.setdefault('AP_TEST_WORLDS', 'kirbyam')
    sys.modules['pyximport'] = None  # type: ignore[assignment]
    yaml: Any = importlib.import_module('yaml')
    import Generate
    import Main
    import Utils
    import worlds.kirbyam as world_module
    from worlds.kirbyam.data import LocationCategory, data
    from worlds.kirbyam.logic_aware_shuffle import KirbyAmRoom16SourceError
    from MultiServer import Context

    package = args.apworld.resolve()
    assert str(package) in world_module.__file__, world_module.__file__
    assert '.apworld/' in world_module.__file__.replace('\\', '/')
    with zipfile.ZipFile(package) as z:
        base_patches = {
            f"base_patch_{name[len('kirbyam/rom_profiles/'):-len('.json')]}.bsdiff4":
            z.read(f"kirbyam/data/base_patch_{name[len('kirbyam/rom_profiles/'):-len('.json')]}.bsdiff4")
            for name in z.namelist()
            if name.startswith('kirbyam/rom_profiles/') and name.endswith('.json')
        }
    assert {
        'base_patch_us.bsdiff4',
        'base_patch_eu.bsdiff4',
        'base_patch_us-vc.bsdiff4',
        'base_patch_eu-vc.bsdiff4',
        'base_patch_jp-rev1.bsdiff4',
    } <= base_patches.keys(), base_patches.keys()
    room_ids = {loc.location_id for loc in data.locations.values()
                if loc.category == LocationCategory.ROOM_SANITY}
    assert len(room_ids) == 263
    args.output.mkdir(parents=True, exist_ok=True)
    cases = list(matrix_cases())[:args.limit]
    if args.copy_room_precollection:
        baseline = next(matrix_cases())[1]
        cases = [(index, {**baseline, 'room_sanity': index,
                          'start_inventory': {'Copy Ability Room': 1}})
                 for index in range(2)]
    if args.current_features:
        cases = current_feature_cases()
    passed = slots = 0
    rejections = []
    coverage: dict[str, set[str]] = {}
    started = time.monotonic()
    logging.disable(logging.CRITICAL)
    for index, options in cases:
        for key, value in options.items():
            coverage.setdefault(key, set()).add(str(value))
        for seed_index, seed in enumerate(args.seeds):
            players = 1 + (index + seed_index) % 2
            case_root = Path(tempfile.mkdtemp(prefix=f'case-{index}-{seed}-', dir=args.output))
            player_dir = case_root / 'players'
            player_dir.mkdir()
            profiles = list(player_profiles(options, players))
            for player, selected in enumerate(profiles, start=1):
                (player_dir / f'{player}.yaml').write_text(yaml.safe_dump({
                    'name': f'Probe{player}', 'game': 'Kirby & The Amazing Mirror',
                    'Kirby & The Amazing Mirror': selected,
                }), encoding='utf-8')
            try:
                settings = Generate.mystery_argparse([
                    '--seed', str(seed), '--player_files_path', str(player_dir),
                    '--outputpath', str(case_root / 'output'), '--spoiler', '0',
                ])
                settings.weights_file_path = settings.meta_file_path = None
                settings.race = False
                rejection = expected_rejection(profiles)
                if not verify_generation(lambda: Main.main(*Generate.main(settings)), KirbyAmRoom16SourceError,
                                         rejection):
                    rejections.append({'case': index, 'seed': seed, 'players': players, 'reason': rejection})
                    shutil.rmtree(case_root)
                    continue
                archives = list((case_root / 'output').glob('*.zip'))
                assert len(archives) == 1
                with zipfile.ZipFile(archives[0]) as archive:
                    md = [n for n in archive.namelist() if n.endswith('.archipelago')]
                    patches = [n for n in archive.namelist() if n.endswith('.apkirbyam')]
                    assert len(md) == 1 and len(patches) == players
                    decoded = Context.decompress(archive.read(md[0]))
                    for player in range(1, players + 1):
                        assert tuple(decoded['minimum_versions']['clients'][player]) == (0, 6, 8)
                        actual = set(decoded['locations'][player]) & room_ids
                        slot = decoded['slot_data'][player]
                        expected_health = profiles[player - 1]
                        assert (slot['minimum_health'], slot['maximum_health']) == (
                            expected_health['minimum_health'], expected_health['maximum_health'])
                        assert slot['copy_ability_room_protocol_version'] == 2
                        expected_start = args.copy_room_precollection
                        assert slot['starting_copy_ability_room_access'] is expected_start
                        assert decoded['precollected_items'][player].count(3860500) == int(expected_start)
                        assert 'shared_save_protocol_version' not in slot
                        assert sum(entry[0] == 3860500 and entry[1] == player
                                   for locations in decoded['locations'].values()
                                   for entry in locations.values()) == 1
                        enabled = decoded['slot_data'][player]['room_sanity']
                        core_ids = {loc.location_id for loc in data.locations.values()
                                    if 'CoreLandmark' in loc.tags}
                        assert actual == (room_ids if enabled else core_ids)
                    for name in patches:
                        with zipfile.ZipFile(io.BytesIO(archive.read(name))) as patch:
                            for member_name, expected_patch in base_patches.items():
                                assert patch.read(member_name) == expected_patch
            except Exception:
                print(f'FAIL case={index} seed={seed} players={players}; retained {case_root}', flush=True)
                raise
            else:
                shutil.rmtree(case_root)
                passed += 1
                slots += players
            if passed % 48 == 0:
                print(f'PASS archives={passed} slots={slots}', flush=True)
    result = {'runtime': Utils.__version__, 'artifact_sha256': hashlib.sha256(package.read_bytes()).hexdigest(),
              'cases': len(cases), 'seeds': args.seeds, 'archives': passed, 'slots': slots,
              'expected_rejections': rejections,
              'seconds': round(time.monotonic()-started, 2),
              'option_values': {k: sorted(v) for k, v in coverage.items()},
              'scope': 'Cartesian graph factors; cycling other boundaries, not all option tuples or seeds'}
    (args.output / 'summary.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
