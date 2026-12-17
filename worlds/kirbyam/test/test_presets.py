"""Tests for KirbyAM option preset wiring, template generation, validation, and YAML import."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from Options import generate_yaml_templates
from test.webhost.test_option_presets import TestOptionPresets
from Utils import get_file_safe_name, parse_yaml
from worlds.AutoWorld import AutoWorldRegister

from .. import KirbyAmWebWorld, KirbyAmWorld
from ..options import KirbyAmOptions
from ..presets import OPTIONS_PRESETS
from ..tools.import_preset_yamls import (
    GAME_NAME,
    convert_yaml_to_preset,
    derive_preset_name,
    load_preset_from_yaml_file,
    parse_preset_spec,
    render_presets_module,
    validate_presets,
)
from ..tools.import_preset_yamls import (
    main as import_presets_main,
)
from .support.integration_generation import generate_from_player_yamls


def _sample_presets() -> dict[str, dict[str, Any]]:
    return {
        "Quick Adventure": {
            "progression_balancing": "normal",
            "accessibility": "full",
            "goal": "defeat_area_boss_count",
            "required_area_bosses": 3,
            "start_with_all_maps": True,
            "area_keys": True,
            "retain_ability_on_hit": True,
            "random_starting_abilities": 2,
            "ability_randomization_mode": "off",
            "starting_kirby_color": "random",
            "start_inventory": {"Copy Ability Room": 1},
        },
        "Chaos Boss Hunt": {
            "progression_balancing": 25,
            "accessibility": "minimal",
            "goal": "defeat_area_boss",
            "configured_area_boss": "random",
            "require_dark_mind": False,
            "ability_randomization_mode": "shuffled",
            "ability_randomization_statues": True,
            "ability_randomization_no_ability_weight": 55,
            "enable_traps": True,
            "trap_fill_percentage": 50,
            "exclude_trap_types": ["Bomb Trap", "Narcolepsy Trap"],
            "minimum_health": 4,
            "maximum_health": 8,
            "no_extra_lives": True,
            "death_link": False,
        },
    }


def _assert_preset_yaml_matches(yaml_path: Path, preset_name: str, preset_options: dict[str, Any]) -> None:
    content = yaml_path.read_text(encoding="utf-8-sig")
    parsed = parse_yaml(content)
    assert parsed["game"] == KirbyAmWorld.game
    assert parsed["description"] == f"{preset_name} Preset for {KirbyAmWorld.game}"
    assert parsed["requires"]["game"][KirbyAmWorld.game] == KirbyAmWorld.world_version.as_simple_string()

    game_block = parsed[KirbyAmWorld.game]
    type_hints = KirbyAmOptions.type_hints
    for option_name, expected_val in preset_options.items():
        option_cls = type_hints[option_name]
        rendered = game_block[option_name]
        if expected_val == "random":
            assert rendered == {"random": 50, **{k: 0 for k in rendered if k != "random"}}
        elif isinstance(expected_val, list):
            assert sorted(rendered) == sorted(expected_val)
        elif isinstance(expected_val, dict):
            assert rendered == expected_val
        elif isinstance(expected_val, bool):
            expected_key = "true" if expected_val else "false"
            assert rendered[expected_key] == 50
            assert all(w == 0 for k, w in rendered.items() if k != expected_key)
        elif hasattr(option_cls, "options") and option_cls.options:
            assert rendered[expected_val] == 50
            assert all(w == 0 for k, w in rendered.items() if k != expected_val)
        else:
            assert rendered[expected_val] == 50
            assert all(w == 0 for k, w in rendered.items() if k != expected_val)


def test_kirbyam_webworld_wires_options_presets() -> None:
    assert KirbyAmWebWorld.options_presets is OPTIONS_PRESETS
    assert KirbyAmWorld.web.options_presets is OPTIONS_PRESETS
    assert list(OPTIONS_PRESETS) == ["Beginner", "Standard", "Challenge"]
    assert "starting_kirby_color" not in OPTIONS_PRESETS["Standard"]


def test_configured_presets_are_valid_and_generate_templates_and_seeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert validate_presets(KirbyAmWebWorld.options_presets) == []

    monkeypatch.setattr(AutoWorldRegister, "world_types", {KirbyAmWorld.game: KirbyAmWorld})
    template_dir = tmp_path / "templates"
    generate_yaml_templates(template_dir)

    default_yaml = template_dir / f"{get_file_safe_name(KirbyAmWorld.game)}.yaml"
    assert default_yaml.is_file()

    presets_dir = template_dir / "Presets"
    expected_files = {
        presets_dir / f"{get_file_safe_name(f'{KirbyAmWorld.game} - {name}')}.yaml": (name, opts)
        for name, opts in KirbyAmWebWorld.options_presets.items()
    }
    actual_files = set(presets_dir.glob("*.yaml"))
    assert actual_files == set(expected_files)

    for idx, (yaml_path, (preset_name, preset_opts)) in enumerate(expected_files.items()):
        _assert_preset_yaml_matches(yaml_path, preset_name, preset_opts)
        case_dir = tmp_path / f"gen_{idx}"
        case_dir.mkdir()
        mw = generate_from_player_yamls(case_dir, 12345, yaml_path.read_text(encoding="utf-8-sig"))
        assert len(mw.player_ids) == 1


def test_preset_pipeline_end_to_end_with_sample_presets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sample_presets = _sample_presets()
    assert validate_presets(sample_presets) == []

    monkeypatch.setattr(KirbyAmWebWorld, "options_presets", sample_presets)
    monkeypatch.setattr(KirbyAmWorld.web, "options_presets", sample_presets)
    monkeypatch.setattr(AutoWorldRegister, "world_types", {KirbyAmWorld.game: KirbyAmWorld})
    monkeypatch.setattr(AutoWorldRegister, "testable_worlds", {KirbyAmWorld.game: KirbyAmWorld})

    upstream_suite = TestOptionPresets()
    upstream_suite.test_option_presets_have_valid_options()
    upstream_suite.test_option_preset_values_are_explicitly_defined()

    template_dir = tmp_path / "templates"
    generate_yaml_templates(template_dir)

    default_yaml = template_dir / f"{get_file_safe_name(KirbyAmWorld.game)}.yaml"
    default_game_block = parse_yaml(default_yaml.read_text(encoding="utf-8-sig"))[KirbyAmWorld.game]
    assert "completely_random" not in default_game_block["ability_randomization_mode"]

    presets_dir = template_dir / "Presets"
    for idx, (preset_name, preset_opts) in enumerate(sample_presets.items()):
        preset_yaml = presets_dir / f"{get_file_safe_name(f'{KirbyAmWorld.game} - {preset_name}')}.yaml"
        assert preset_yaml.is_file()
        _assert_preset_yaml_matches(preset_yaml, preset_name, preset_opts)

        yaml_text = preset_yaml.read_text(encoding="utf-8-sig")
        if preset_name == "Chaos Boss Hunt":
            parsed = parse_yaml(yaml_text)[KirbyAmWorld.game]
            assert parsed["ability_randomization_mode"]["shuffled"] == 50
            assert parsed["configured_area_boss"]["random"] == 50
            assert all(w == 0 for k, w in parsed["configured_area_boss"].items() if k != "random")

        case_dir = tmp_path / f"sample_gen_{idx}"
        case_dir.mkdir()
        mw = generate_from_player_yamls(case_dir, 12345, yaml_text)
        world = mw.worlds[1]
        for option_name, expected_val in preset_opts.items():
            if expected_val == "random":
                continue
            actual_opt = getattr(world.options, option_name)
            if isinstance(expected_val, list):
                assert sorted(actual_opt.value) == sorted(expected_val)
            elif isinstance(expected_val, dict):
                assert dict(actual_opt.value) == expected_val
            elif isinstance(expected_val, bool):
                assert bool(actual_opt.value) is expected_val
            elif isinstance(expected_val, str):
                if hasattr(actual_opt, "special_range_names"):
                    assert actual_opt.value == actual_opt.special_range_names[expected_val]
                else:
                    assert actual_opt.current_key == expected_val
            else:
                assert actual_opt.value == expected_val


@pytest.mark.parametrize(
    ("presets", "expected_fragment"),
    [
        ({"": {}}, "non-empty string"),
        ({"  Leading Space": {}}, "outer whitespace"),
        ({"Starter": {}, "starter": {}}, "collides case-insensitively"),
        ({"Bad": {"nonexistent_option": True}}, "unknown option"),
        ({"Bad": {"minimum_health": "random-low"}}, "special random value"),
        ({"Bad": {"maximum_health": "random-high"}}, "special random value"),
        ({"Bad": {"enemy_health_multiplier": "random-range-50-200"}}, "special random value"),
        ({"Bad": {"item_links": []}}, "unsupported for presets"),
        ({"Bad": {"plando_items": []}}, "not visible in any supported UI"),
        ({"Bad": {"exclude_trap_types": {"Bomb Trap"}}}, "sorted list rather than a set"),
        ({"Bad": {"goal": "invalid_goal_choice"}}, "failed validation"),
        ({"Bad": {"required_area_bosses": 99}}, "failed validation"),
        ({"Bad": {"minimum_health": 8, "maximum_health": 4}}, "invalid health bounds"),
        (
            {
                "Bad": {
                    "goal": "full_completion",
                    "ability_randomization_mode": "completely_random",
                    "ability_randomization_no_ability_weight": 100,
                }
            },
            "Mustard Mountain Map",
        ),
    ],
)
def test_validate_presets_rejects_invalid_definitions(
    presets: dict[str, dict[str, Any]], expected_fragment: str
) -> None:
    errors = validate_presets(presets)
    assert errors
    assert any(expected_fragment in error for error in errors), errors


def test_import_tool_weighted_template_round_trip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(AutoWorldRegister, "world_types", {KirbyAmWorld.game: KirbyAmWorld})
    template_dir = tmp_path / "templates"
    generate_yaml_templates(template_dir)
    default_yaml = template_dir / f"{get_file_safe_name(KirbyAmWorld.game)}.yaml"

    parsed = parse_yaml(default_yaml.read_text(encoding="utf-8-sig"))
    game_block = parsed[GAME_NAME]
    game_block["goal"] = {"dark_mind": 0, "defeat_area_boss": 50}
    game_block["configured_area_boss"] = "random"
    game_block["start_with_all_maps"] = {"false": 0, "true": 50}
    game_block["exclude_trap_types"] = ["Narcolepsy Trap", "Bomb Trap"]
    game_block["start_inventory"] = {"Copy Ability Room": 1}

    edited_path = tmp_path / "Kirby & The Amazing Mirror - Boss Rush.yaml"
    edited_path.write_text(yaml.safe_dump(parsed, sort_keys=False), encoding="utf-8-sig")

    name, diff_only = load_preset_from_yaml_file(edited_path)
    assert name == "Boss Rush"
    assert diff_only == {
        "goal": "defeat_area_boss",
        "configured_area_boss": "random",
        "start_with_all_maps": True,
        "start_inventory": {"Copy Ability Room": 1},
        "exclude_trap_types": ["Bomb Trap", "Narcolepsy Trap"],
    }

    _, with_defaults = load_preset_from_yaml_file(edited_path, include_defaults=True)
    assert with_defaults["progression_balancing"] == "normal"
    assert with_defaults["accessibility"] == "full"
    assert with_defaults["minimum_health"] == 6
    assert "item_links" not in with_defaults
    assert "plando_items" not in with_defaults
    assert "local_items" not in with_defaults


def test_import_tool_scalar_yaml_and_name_helpers(tmp_path: Path) -> None:
    assert derive_preset_name(Path("Kirby & The Amazing Mirror - Casual Run.yaml")) == "Casual Run"
    assert derive_preset_name(Path("kirby & the amazing mirror - Race Mode.yaml")) == "Race Mode"
    assert derive_preset_name(Path("custom_preset.yaml")) == "custom_preset"
    assert parse_preset_spec("My Preset=some/file.yaml") == ("My Preset", Path("some/file.yaml"))

    scalar_yaml = tmp_path / "scalar.yaml"
    scalar_yaml.write_text(
        yaml.safe_dump(
            {
                "name": "Player1",
                "game": GAME_NAME,
                GAME_NAME: {
                    "progression_balancing": 25,
                    "goal": "clear_goal_rooms",
                    "required_goal_rooms": 12,
                    "ability_randomization_mode": "completely_random",
                    "starting_kirby_color": "random",
                    "area_keys": False,
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    name, preset = load_preset_from_yaml_file(scalar_yaml, preset_name="Short Clear")
    assert name == "Short Clear"
    assert preset == {
        "progression_balancing": 25,
        "goal": "clear_goal_rooms",
        "required_goal_rooms": 12,
        "area_keys": False,
        "starting_kirby_color": "random",
        "ability_randomization_mode": "completely_random",
    }


def test_render_presets_module_and_cli_write_and_validate(tmp_path: Path) -> None:
    empty_code = render_presets_module({})
    empty_ns: dict[str, Any] = {}
    exec(compile(empty_code, "<empty_presets>", "exec"), empty_ns)
    assert empty_ns["OPTIONS_PRESETS"] == {}

    sample = _sample_presets()
    populated_code = render_presets_module(sample)
    populated_ns: dict[str, Any] = {}
    exec(compile(populated_code, "<sample_presets>", "exec"), populated_ns)
    assert populated_ns["OPTIONS_PRESETS"] == sample

    yaml_a = tmp_path / "Kirby & The Amazing Mirror - Starter.yaml"
    yaml_a.write_text(
        yaml.safe_dump(
            {
                "name": "Player1",
                "game": GAME_NAME,
                GAME_NAME: {"start_with_all_maps": True, "goal": "defeat_any_area_boss"},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    out_py = tmp_path / "generated_presets.py"
    rc = import_presets_main([str(yaml_a), "--write", "--output", str(out_py)])
    assert rc == 0

    written_ns: dict[str, Any] = {}
    exec(compile(out_py.read_text(encoding="utf-8"), str(out_py), "exec"), written_ns)
    assert written_ns["OPTIONS_PRESETS"] == {
        "Starter": {"goal": "defeat_any_area_boss", "start_with_all_maps": True},
    }
    assert import_presets_main(["--validate-only"]) == 0


@pytest.mark.parametrize(
    ("yaml_doc", "expected_fragment"),
    [
        ({"game": "Other Game", GAME_NAME: {}}, "Expected game"),
        (
            {"game": GAME_NAME, GAME_NAME: {"goal": {"dark_mind": 25, "full_completion": 25}}},
            "exactly one positive-weight.*found 2",
        ),
        (
            {"game": GAME_NAME, GAME_NAME: {"goal": {"dark_mind": 0, "full_completion": 0}}},
            "exactly one positive-weight.*found 0",
        ),
        ({"game": GAME_NAME, GAME_NAME: {"minimum_health": "random-low"}}, "random-*"),
        ({"game": GAME_NAME, GAME_NAME: {"item_links": [{"name": "Shared"}]}}, "cannot have a non-empty value"),
        ({"game": GAME_NAME, GAME_NAME: {"unknown_option": 1}}, "Unknown KirbyAM option"),
    ],
)
def test_convert_yaml_to_preset_rejects_invalid_inputs(
    yaml_doc: dict[str, Any], expected_fragment: str
) -> None:
    with pytest.raises(ValueError, match=expected_fragment):
        convert_yaml_to_preset(yaml_doc)
