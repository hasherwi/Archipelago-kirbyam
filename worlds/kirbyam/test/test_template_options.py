from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from Options import Visibility
from Utils import parse_yaml


def test_kirbyam_template_surface_options_visibility() -> None:
    import worlds.AutoWorld
    from Options import generate_yaml_templates
    from worlds.AutoWorld import AutoWorldRegister
    from worlds.kirbyam import KirbyAmWorld

    old_world_types = AutoWorldRegister.world_types
    try:
        AutoWorldRegister.world_types = {KirbyAmWorld.game: KirbyAmWorld}

        with TemporaryDirectory("archipelago_kirbyam_template") as temp_dir:
            generate_yaml_templates(temp_dir)

            generated_file = Path(temp_dir) / "Kirby & The Amazing Mirror.yaml"
            assert generated_file.exists()

            with generated_file.open(encoding="utf-8") as f:
                content = f.read()
                data = parse_yaml(content)

            requires_game_version = data["requires"]["game"][KirbyAmWorld.game]
            game_block = data["Kirby & The Amazing Mirror"]
            goal_weights = game_block["goal"]
            configured_boss_weights = game_block["configured_area_boss"]
            shard_weights = game_block["shards"]
            ability_weights = game_block["ability_randomization_mode"]
            health_weights = game_block["enemy_health_multiplier"]
            assert "starting_kirby_color" in game_block, (
                "'starting_kirby_color' option is missing from the generated template"
            )
            color_weights = game_block["starting_kirby_color"]

            assert "dark_mind" in goal_weights
            assert "defeat_area_boss" in goal_weights
            assert "defeat_area_boss_count" in goal_weights
            assert "clear_goal_rooms" in goal_weights
            assert "capture_the_flag" not in goal_weights
            assert "required_area_bosses" in game_block
            assert "require_dark_mind" in game_block
            assert "required_goal_rooms" in game_block
            assert "defeat_configured_area_boss" not in goal_weights
            assert "defeat_random_hidden_area_boss" not in goal_weights
            assert "100" not in goal_weights
            assert "debug" not in goal_weights

            assert "master_hand_crazy_hand_pair" in configured_boss_weights
            assert "king_golem" in configured_boss_weights
            # `random` is framework syntax, not a concrete Choice member. It
            # should be discoverable in the generated comments without being
            # emitted as a misleading weighted sub-option.
            assert "random" not in configured_boss_weights

            assert "vanilla" in shard_weights
            assert "completely_random" in shard_weights
            assert "shuffle" not in shard_weights

            assert "off" in ability_weights
            assert "shuffled" in ability_weights
            assert "completely_random" not in ability_weights
            assert "one_hit_mode" not in game_block
            assert "no_extra_lives" in game_block
            assert game_block["area_keys"]["true"] == 50
            assert "ability_randomization_no_ability_weight" in game_block
            assert "ability_randomization_statues" in game_block
            assert "starting_kirby_color" in game_block
            assert "configured_area_boss" in game_block
            assert "enemy_health_multiplier" in game_block
            assert game_block["minimum_health"][6] == 50
            assert game_block["maximum_health"][10] == 50
            assert "random-range-1-10" in game_block["minimum_health"]
            assert "random-range-1-10" in game_block["maximum_health"]
            assert health_weights[100] == 50
            assert health_weights["random"] == 0
            assert "random-range-50-500" in health_weights
            assert "pink" in color_weights
            assert "random" not in color_weights
            assert "random_color" not in color_weights
            assert "random_color_per_room" in color_weights
            assert "random_color_per_hit" in color_weights
            assert "random_color_per_death" in color_weights
            assert "random_kirby_color_on_hit" not in game_block
            assert "random_kirby_color_on_death" not in game_block
            assert "user_provided_custom" in color_weights
            assert color_weights["user_provided_custom"] == 0
            assert "user_provided_color" in game_block
            assert "starting_kirby_color: user_provided_custom" in content
            assert 'user_provided_color: "#38B6FF, #FF4FA3"' in content
            assert "custom_kirby_palette" not in game_block

            assert "100% Save File" not in content
            assert "DEBUG: Testing-only goal" not in content
            assert "KirbyAM DeathLink uses native Kirby HP semantics" not in content
            assert "Supported color names" in content
            assert "configured_area_boss: random" in content
            assert "starting_kirby_color: random" in content
            assert "replace the entire" in content
            assert "weight mapping" in content
            assert "Pink is the in-game default." in content
            assert "after the first room transition" not in content
            assert requires_game_version == KirbyAmWorld.world_version.as_simple_string()

            assert "# Goal Options #" in content
            assert "# Make the game longer #" in content
            assert "# Make the game shorter #" not in content
            assert "# Make the game last longer #" not in content
            assert content.index("# Game Options #") < content.index("# Goal Options #")
            assert content.index("# Goal Options #") < content.index("# Make the game easier #")

            goal_section = content.split("# Goal Options #", 1)[1].split("# Make the game easier #", 1)[0]
            assert "goal:" in goal_section
            assert "configured_area_boss:" in goal_section
            assert "required_area_bosses:" in goal_section
            assert "require_dark_mind:" in goal_section
            assert "skip_to_dark_mind_eye:" in goal_section
            assert "required_goal_rooms:" in goal_section
            assert "shards:" not in goal_section
            assert "Only applies when Goal is set to Defeat Area Boss" in goal_section
            assert "Only applies when Goal is set to Defeat a Number of Area Bosses" in goal_section
            assert "Only applies when Goal is an Area Boss goal" in goal_section
            assert "Only applies when Goal is set to Clear a Number of Goal Rooms" in goal_section
            assert "Ignored when Goal is an Area Boss goal with `require_dark_mind: true`" in content

            longer_section = content.split("# Make the game longer #", 1)[1].split("# Make the game harder #", 1)[0]
            assert "room_sanity:" in longer_section
            assert "item_sanity:" in longer_section
            assert "miniboss_checks:" in longer_section

            harder_section = (
                content.split("# Make the game harder #", 1)[1].split("# Make the game more random #", 1)[0]
            )
            assert "death_link:" not in harder_section

            assert "# Make the game more interactive #" in content
            interactive_section = content.split("# Make the game more interactive #", 1)[1].split("# Cosmetics #", 1)[0]
            for opt_key, opt_name in (
                ("death_link", "death_link:"),
                ("damage_link", "damage_link:"),
                ("energy_link", "energy_link:"),
                ("knockback_link", "knockback_link:"),
            ):
                assert opt_name in interactive_section
                assert game_block[opt_key]["false"] == 50
                assert game_block[opt_key]["true"] == 0

            assert "local_items" in game_block
            assert "non_local_items" in game_block
            assert "start_inventory" in game_block
            assert "start_hints" in game_block
            assert "start_location_hints" in game_block
            assert "exclude_locations" in game_block
            assert "priority_locations" in game_block
            assert "item_links" in game_block
            assert "plando_items" in game_block

            for opt_name in (
                "experimental_room_transition_randomization",
                "experimental_room_transition_hub_mirrors",
                "experimental_room_transition_bosses",
                "experimental_room_transition_warp_stars",
                "experimental_room_transition_cannons",
            ):
                assert opt_name in game_block
            for old_name in (
                "room_transition_randomization",
                "room_transition_hub_mirrors",
                "room_transition_bosses",
                "room_transition_warp_stars",
                "room_transition_cannons",
            ):
                assert old_name not in game_block
    finally:
        worlds.AutoWorld.AutoWorldRegister.world_types = old_world_types


@pytest.mark.parametrize("visibility", [Visibility.template, Visibility.simple_ui, Visibility.complex_ui])
def test_goal_options_and_longer_option_groups(visibility: Visibility) -> None:
    from Options import get_option_groups
    from worlds.kirbyam import KirbyAmWorld
    from worlds.kirbyam.options import (
        ConfiguredAreaBoss,
        DamageLink,
        EnergyLink,
        Goal,
        ItemSanity,
        KirbyAmDeathLink,
        KnockbackLink,
        MinibossChecks,
        OPTION_GROUPS,
        RequireDarkMind,
        RequiredAreaBosses,
        RequiredGoalRooms,
        RoomSanity,
        SkipToDarkMindEye,
    )

    assert OPTION_GROUPS[0].name == "Goal Options"
    assert OPTION_GROUPS[0].options == [
        Goal,
        RequireDarkMind,
        SkipToDarkMindEye,
        ConfiguredAreaBoss,
        RequiredAreaBosses,
        RequiredGoalRooms,
    ]
    assert all(group.name not in {"Make the game shorter", "Make the game last longer"} for group in OPTION_GROUPS)
    assert ConfiguredAreaBoss.display_name == "Configured Area Boss (Defeat Area Boss only)"
    assert RequiredAreaBosses.display_name == "Required Area Bosses (Defeat a Number of Area Bosses only)"
    assert RequireDarkMind.display_name == "Require Dark Mind (Area Boss goals only)"
    assert SkipToDarkMindEye.display_name == "Skip to Dark Mind Eye Phase"
    assert RequiredGoalRooms.display_name == "Required Goal Rooms (Clear a Number of Goal Rooms only)"

    groups = get_option_groups(KirbyAmWorld, visibility)
    assert "Make the game shorter" not in groups
    assert "Make the game last longer" not in groups
    assert list(groups)[:2] == ["Game Options", "Goal Options"]
    assert list(groups["Goal Options"].items()) == [
        ("goal", Goal),
        ("require_dark_mind", RequireDarkMind),
        ("skip_to_dark_mind_eye", SkipToDarkMindEye),
        ("configured_area_boss", ConfiguredAreaBoss),
        ("required_area_bosses", RequiredAreaBosses),
        ("required_goal_rooms", RequiredGoalRooms),
    ]
    assert "shards" in groups["Game Options"]
    assert "death_link" not in groups["Make the game harder"]
    assert list(groups["Make the game more interactive"].items()) == [
        ("death_link", KirbyAmDeathLink),
        ("damage_link", DamageLink),
        ("energy_link", EnergyLink),
        ("knockback_link", KnockbackLink),
    ]
    assert list(groups["Make the game longer"].items()) == [
        ("room_sanity", RoomSanity),
        ("item_sanity", ItemSanity),
        ("miniboss_checks", MinibossChecks),
    ]
    assert [(k, v.__name__) for k, v in groups["Cosmetics"].items()] == [
        ("starting_kirby_color", "StartingKirbyColor"),
        ("user_provided_color", "UserProvidedColor"),
    ]
