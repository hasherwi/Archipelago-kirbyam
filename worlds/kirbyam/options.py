"""
Option definitions for Kirby & The Amazing Mirror
"""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self, cast

from Options import (
    Choice,
    DeathLink,
    DefaultOnToggle,
    OptionError,
    OptionGroup,
    OptionSet,
    PerGameCommonOptions,
    Range,
    Toggle,
)

from .colors import (
    STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    kirby_color_names_for_docs,
    load_kirby_colors,
)
from .data import LocationCategory, data as kirby_data
from .enemy_health_scaling import (
    ENEMY_HEALTH_MULTIPLIER_DEFAULT,
    ENEMY_HEALTH_MULTIPLIER_MAX,
    ENEMY_HEALTH_MULTIPLIER_MIN,
)
from .enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from .health import HEALTH_MAX, HEALTH_MIN, MAXIMUM_HEALTH_DEFAULT, MINIMUM_HEALTH_DEFAULT


class Goal(Choice):
    """
    Determines what your goal is to consider the game beaten.

    - Dark Mind: Defeat Dark Mind and beat the game.
    - 100% Game Completion: Explore all native completion rooms, open every chest,
      activate every lever and Big Switch, obtain all shards and native unlocks,
      and finish Dark Mind. Vitality ownership and Goal Games are not required.
    - Clear a Number of Goal Rooms: Clear any `required_goal_rooms` distinct
      Goal Games.
    - Defeat Any Area Boss: Defeat any one eligible area boss (and Dark Mind
      when `require_dark_mind` is enabled).
    - Defeat Area Boss: Defeat the area boss selected by `configured_area_boss`
      (and Dark Mind when `require_dark_mind` is enabled).
      Set `configured_area_boss` to `random` to choose one boss at generation.
    - Defeat a Number of Area Bosses: Defeat any `required_area_bosses` distinct
      area bosses (and Dark Mind when `require_dark_mind` is enabled).
    """
    display_name = "Goal"
    default = 0
    option_dark_mind = 0
    option_defeat_any_area_boss = 1
    option_defeat_area_boss = 2
    # Value 3 remains reserved for legacy hidden-area-boss seeds.
    option_defeat_area_boss_count = 4
    option_full_completion = 5
    option_clear_goal_rooms = 6

    @classmethod
    def get_option_name(cls, value: int) -> str:
        if value == cls.option_full_completion:
            return "100% Game Completion"
        if value == cls.option_defeat_area_boss_count:
            return "Defeat a Number of Area Bosses"
        if value == cls.option_clear_goal_rooms:
            return "Clear a Number of Goal Rooms"
        return super().get_option_name(value)


RANDOM_AREA_BOSS_SLOT_KEY = "goal_configured_area_boss_random"


class ConfiguredAreaBoss(Choice):
    """
    Only applies when Goal is set to Defeat Area Boss (`defeat_area_boss`);
    ignored by all other goals.

    Selects which area boss must be defeated. The default target is the
    Master Hand + Crazy Hand pair.
    Set the entire option to `random` to let Archipelago choose one of the eight
    area bosses during option parsing. In a YAML, the shorthand is:

      `configured_area_boss: random`

    If you start from the generated weighted template, replace the entire
    `configured_area_boss` weight mapping with that one line.
    """
    display_name = "Configured Area Boss (Defeat Area Boss only)"
    default = 7
    option_king_golem = 0
    option_moley = 1
    option_kracko = 2
    option_mega_titan = 3
    option_gobbler = 4
    option_wiz = 5
    option_dark_meta_knight = 6
    option_master_hand_crazy_hand_pair = 7

    was_random: bool = False

    @classmethod
    def from_text(cls, text: str) -> Self:
        # Keep Archipelago's ordinary draw and seed behavior. Only remember
        # whether the result came from the literal 'random' option.
        choice = cast(Self, super().from_text(text))
        choice.was_random = text.lower() == "random"
        return choice


class RequireDarkMind(DefaultOnToggle):
    """
    Only applies when Goal is an Area Boss goal (`defeat_any_area_boss`,
    `defeat_area_boss`, or `defeat_area_boss_count`); ignored by all other
    goals (`dark_mind`, `full_completion`, and `clear_goal_rooms`).

    - True (default): Area boss defeats are removed from the AP location check
      pool (they remain required goal objectives), area bosses grant their
      vanilla Mirror Shard rewards instead of randomized AP items, and all 8
      Mirror Shards are removed from the AP item pool regardless of the
      `shards` option. When the last required area boss is defeated, all
      outstanding Mirror Shards are immediately granted so you can enter the
      Dimension Mirror and defeat Dark Mind to complete your goal.
    - False: Area boss defeats remain in the AP location check pool, Mirror
      Shards remain in the item pool according to `shards`, and defeating the
      required area boss(es) completes your goal immediately.
    """
    display_name = "Require Dark Mind (Area Boss goals only)"


class RequiredAreaBosses(Range):
    """
    Only applies when Goal is set to Defeat a Number of Area Bosses
    (`defeat_area_boss_count`); ignored by all other goals.

    Sets the number of distinct area bosses that must be defeated. Repeat defeats
    count once; Master Hand and Crazy Hand together count as one area boss.
    Mirror Shards do not count. New count-goal seeds require an updated KirbyAM client.
    """
    display_name = "Required Area Bosses (Defeat a Number of Area Bosses only)"
    range_start = 1
    range_end = 8
    default = 3


class RequiredGoalRooms(Range):
    """
    Only applies when Goal is set to Clear a Number of Goal Rooms
    (`clear_goal_rooms`); ignored by all other goals (`dark_mind`,
    `full_completion`, and Area Boss goals).

    Sets the number of distinct Goal Games that must be completed (1 to 16).
    Repeat clears of the same Goal Room count once. Goal Game checks remain in
    the AP location check pool.
    """
    display_name = "Required Goal Rooms (Clear a Number of Goal Rooms only)"
    range_start = 1
    range_end = 16
    default = 8


class RandomizeShards(Choice):
    """
    Controls where Mirror Shards can appear for `dark_mind`, `full_completion`,
    `clear_goal_rooms`, and Area Boss goals with `require_dark_mind: false`.

    Ignored when Goal is an Area Boss goal with `require_dark_mind: true`:
    area bosses keep their vanilla Mirror Shard rewards, boss defeats are not
    location checks, and all 8 Mirror Shards are omitted from the item pool.

    - Vanilla: Each area's boss defeat location contains its matching shard.
    - Completely Random: Shards can appear from any location. Default.
    """
    display_name = "Randomize Shards"
    default = 2
    option_vanilla = 0
    option_completely_random = 2


class AbilityRandomizationMode(Choice):
    """
    Controls randomization of enemy-granted copy abilities.
    If Copy Ability statue randomization is enabled, participating world statues inherit this mode.

    - Off: Enemy copy abilities stay at native defaults. Default.
    - Shuffled: Enemy types are remapped deterministically so all enemies of the
        same type grant the same ability.
    - Completely Random: Eligible enemy ability grants are remapped independently
        (deterministic per grant event). Newly generated seeds give the Mustard
        Mountain Room 16 switch a 10-second release delay, allowing Normal Kirby
        to cross without relying on a random ability grant.
    """
    display_name = "Ability Randomization Mode"
    default = 0
    option_off = 0
    option_shuffled = 1
    option_completely_random = 2
    template_excluded_choices = frozenset({"completely_random"})


# The following three options only apply when Ability Randomization Mode is not Off.
# Regular enemy sources (kind: enemy) with a non-zero native copy ability are always included
# regardless of these settings; miniboss and boss-spawn ability sources are controlled by the
# toggles below.

class AbilityRandomizationBossSpawns(Toggle):
    """
    Include boss-spawned ability grants in randomization.
      Only applies when Ability Randomization Mode is not Off.
      On by Default, but ability_randomization_mode is Off by Default.
    """
    display_name = "Ability Randomization: Boss Spawns"
    default = 1


class AbilityRandomizationMinibosses(Toggle):
    """
    Include mini-boss ability grants in randomization.
      Only applies when Ability Randomization Mode is not Off.
      On by Default, but ability_randomization_mode is Off by Default.
    """
    display_name = "Ability Randomization: Minibosses"
    default = 1


class AbilityRandomizationPassiveEnemies(Toggle):
    """
    When enabled, enemies that normally do not grant a copy ability can receive a
    randomized ability.
      Only applies when Ability Randomization Mode is not Off.
      Enemy sources only. Copy Ability statues are not affected by this toggle.

      On by Default, but ability_randomization_mode is Off by Default.
    """
    display_name = "Ability Randomization: Passive Enemies"
    default = 1


class AbilityRandomizationNoAbilityWeight(Range):
    """
    Sets the percentage chance that an included randomized enemy grant resolves to
    no ability instead of a copy ability.

    - 0: Included randomized enemies always grant a copy ability.
    - 55: 55% of included randomized enemies grant no ability, 45% grant a copy ability.
            Default. This matches the in-game percentage when enemies that normally
            grant no ability are included in the randomization pool.
    - 100: Included randomized enemies always grant no ability. With Completely Random,
       this is not supported for the 100% Game Completion goal.

    This only affects enemies already included by the ability randomization mode and
    the boss/miniboss/passive-enemy toggles.
    Copy Ability statues are not affected; randomized Copy Ability statues always grant an ability.

        You can set a custom percentage by adding a custom number as the subkey,
        then supply the "percentage" chance for generation to roll that value.
      For example:
        25: 50
    The above says you want 25% of ability granting enemies to provide no ability
    instead of a copy ability, and 75% to provide a copy ability. Further,
        25: 10
        50: 10
        75: 10
            The above says you want generation to have equal chances of creating
            worlds where 25%, 50%, and 75% of ability granting enemies provide no
            ability instead of a copy ability.
    """
    display_name = "Ability Randomization: No Ability Weight"
    range_start = 0
    range_end = 100
    # 55% is rounded from 827 / 1510 = 54.77% vanilla no-ability regular-enemy placements
    # in the USA ROM across the current randomized-enemy dataset.
    default = 55


class AbilityRandomizationStatues(Toggle):
    """
    Include world Copy Ability statues in copy-ability randomization.
    The Copy Ability Room and Master Sword stand are excluded and retain their native art and grants.

    When this option or Ability Randomization Mode is Off, statues are unchanged.
    Shuffled statues display their assigned ability using its native or custom sprite.
    Completely Random statues all display a question mark.
    Randomized Copy Ability statues always grant an ability and do not use
    `ability_randomization_no_ability_weight` or
    `ability_randomization_passive_enemies`.
    Randomized Copy Ability statues exclude Mini; Minny enemies always give Mini.
    Ability gating still applies: the matching ability item is needed when that ability is locked.

    Off by default.
    """
    display_name = "Ability Randomization: Copy Ability Statues"
    default = 0


class NoExtraLives(Toggle):
    """
    Start with zero lives and clamp all extra-life gains to zero during gameplay.
      Starts after the tutorial. Off by default.

      For an extra challenge, set both Minimum Health and Maximum Health to 1.
    """
    display_name = "No Extra Lives"
    default = 0


class AbilityGating(Toggle):
    """
    Enable gating for abilities. Gated abilities are turned on by receiving an AP item.
    On by default.
    """
    display_name = "Ability Gating"
    default = 1


class RandomStartingAbilities(Range):
    """Start with this many distinct, randomly selected copy-ability unlocks.

    With Ability Gating on, this sets how many unlocks you get at random,
    not which ones. To guarantee a specific starting unlock, use start_inventory.
    To guarantee it at a specific check, use plando_items with from_pool: true
    (requires host-enabled item plando). The random draw skips both.
    Chosen unlocks move out of the item pool. They do not equip Kirby or change
    where the abilities can be acquired in-game. Leave this at 0 with gating off.
    """
    display_name = "Random Starting Abilities"
    range_start = 0
    range_end = len(GATEABLE_ENEMY_COPY_ABILITIES)
    default = 0


class EnableTraps(Toggle):
    """
    Allow negative trap items to appear in the randomized item pool.
    Off by default.
    When disabled, no KirbyAM traps are placed.
    """
    display_name = "Enable Traps"
    default = 0


class TrapFillPercentage(Range):
    """
    Sets what percentage of eligible filler slots become traps when `Enable Traps` is on.

    Eligible filler slots are the locations left after all progression/useful items are placed.
    Trap items are sampled with replacement, so duplicate traps are allowed when the pool is large enough.

    - 0: No filler slots become traps.
    - 25: One quarter of eligible filler slots become traps. Default.
    - 100: Every eligible filler slot becomes a trap.
    """
    display_name = "Trap Fill Percentage"
    range_start = 0
    range_end = 100
    default = 25


class ExcludeTrapTypes(OptionSet):
    """
    Choose trap item names to exclude from your randomized item pool when Enable Traps is on.
    Leave the list empty to keep all otherwise eligible traps. No Extra Lives still removes Life
    Down and Life Wipeout, and minimum health of 1 still removes Health Down. If no trap types
    remain, eligible slots get ordinary filler instead, even with Trap Fill Percentage at 100.
    """
    display_name = "Exclude Trap Types"
    valid_keys = kirby_data.available_trap_item_labels

    def __init__(self, value: Iterable[object], random_str: str | None = None) -> None:
        names: list[str] = []
        for name in value:
            if not isinstance(name, str):
                raise OptionError("Exclude Trap Types expects trap names as strings.")
            names.append(name)
        super().__init__(names, random_str)


class EnemyHealthMultiplier(Range):
    """
    Scale regular-enemy, miniboss, and boss health as a percentage of native HP.

    - 50: Half native HP.
    - 100: Native HP. Default.
    - 200: Double native HP.
    - 500: Five times native HP.

    The value is baked into each generated game patch, so it changes enemy HP
    in the player's ROM rather than only changing logic or client metadata.
    Normal Archipelago Range weighting is supported in player YAML files.
    """
    display_name = "Enemy Health Multiplier"
    range_start = ENEMY_HEALTH_MULTIPLIER_MIN
    range_end = ENEMY_HEALTH_MULTIPLIER_MAX
    default = ENEMY_HEALTH_MULTIPLIER_DEFAULT


class MinimumHealth(Range):
    """
    Kirby's starting HP capacity, also applied when loading a native save offline.
    Each Vitality Counter increases this capacity by 1, up to Maximum Health.
    This is not a damage floor: Kirby can still lose HP and die normally.

    Set both health options together. Maximum Health must be at least this value
    and at most 9 HP higher, using up to nine unique Vitality Counters.
    Defaults to 6 HP. Set both health values to 1 for a fixed one-hit challenge.
    """
    display_name = "Minimum Health"
    range_start = HEALTH_MIN
    range_end = HEALTH_MAX
    default = MINIMUM_HEALTH_DEFAULT


class MaximumHealth(Range):
    """
    Kirby's HP capacity after receiving every Vitality Counter in the item pool.
    The pool contains Maximum Health minus Minimum Health counters (0 to 9),
    with unused counter slots replaced by filler. Equal values disable upgrades.

    Set both health options together. Must be at least Minimum Health and at
    most 9 HP higher. Defaults to 10 HP. For a one-hit start with four upgrades,
    use Minimum Health 1 and Maximum Health 5. New ROMs include these bounds.
    """
    display_name = "Maximum Health"
    range_start = HEALTH_MIN
    range_end = HEALTH_MAX
    default = MAXIMUM_HEALTH_DEFAULT


class StartWithAllMaps(Toggle):
    """
    Start the game with all nine area maps already acquired.
      Off by default. Intended for new players who find exploring unmapped areas daunting.
      All map items are removed from the item pool and replaced with filler.
    """
    display_name = "Start With All Maps"
    default = 0


class RetainAbilityOnHit(Toggle):
    """
    Keep your current Copy Ability when taking non-lethal damage, slipping, or
    being grabbed and thrown instead of dropping an ability star.
      Applies only to human players (CPU Kirbys still lose abilities normally).
      Voluntary drops with Select, single-use abilities (Crash, Cook, Magic),
      Sleep (including Narcolepsy Trap), Droppy's ability steal, death, and native
      room-transition strips (Mini on doors, UFO entering Central Circle) are
      unchanged. Baked into the patched ROM so it works offline.
      Off by default.
    """
    display_name = "Retain Ability on Hit"
    default = 0


def _build_starting_kirby_color_option() -> type[Choice]:
    doc = (
        """
    Choose Kirby's default starting color palette.
      Pink is the in-game default. The resolved color is embedded in the
    generated patch and applied before Kirby's first gameplay palette loads.
    A confirmed, owned treasure-room paint overrides this static choice and
    persists per save file. The treasure menu's default swatch clears that choice.

    Compare Kirby starting colors:
      https://github.com/hasherwi/Archipelago-kirbyam/blob/main/worlds/kirbyam/docs/color-palettes.md

    Supported color names:
      %s

    Custom palettes are appearance choices without new collectible spray paints.
    All original spray-paint appearances, including Chalk, are unchanged.

    Set the entire option to `random` to let Archipelago choose one supported
    color during option parsing. In a YAML, the shorthand is:
      `starting_kirby_color: random`
    If you start from the generated weighted template, replace the entire
    `starting_kirby_color` weight mapping with that one line.

    Set to `random_color_per_room` to choose an initial color at generation,
    then change to a different supported color whenever a connected KirbyAM
    client on BizHawk or mGBA observes Kirby enter a different room. Without a
    connected client, the patched ROM applies only the initial color. This
    mode takes priority over a treasure-room paint choice; it does not erase
    the saved choice.
    """
        % kirby_color_names_for_docs()
    )

    attrs: dict[str, object] = {
        "__module__": __name__,
        "__doc__": doc,
        "display_name": "Starting Kirby Color",
        "default": 0,
        "option_random_color_per_room": STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    }
    for color in load_kirby_colors():
        attrs[f"option_{color.key}"] = color.color_id

    return type("StartingKirbyColor", (Choice,), attrs)


StartingKirbyColor = _build_starting_kirby_color_option()


class AreaKeys(DefaultOnToggle):
    """Require the destination Area Key for travel into Areas 2–9.

    Rainbow Route's area mirrors use its key, which you already have at the start.
    Disable to remove Area Keys and leave native area travel open. Hub Connection,
    lever, ability, and Dimension Mirror requirements remain.
    """
    display_name = "Area Keys"


_OPTIONAL_ROOM_CHECK_COUNT = sum(
    location.category == LocationCategory.ROOM_SANITY and "CoreLandmark" not in location.tags
    for location in kirby_data.locations.values()
)


class RoomSanity(Toggle):
    __doc__ = (
        "Adds room-visit checks (for example, `Rainbow Route - Room 01`). "
        f"Off by default. Turning it on adds {_OPTIONAL_ROOM_CHECK_COUNT} locations "
        "beyond the always-active core hub landmarks."
    )
    display_name = "Room Sanity"
    default = 0


class AdvancedLogic(Toggle):
    """Off by default. When enabled, generation can require these verified routes:
    - Using Crash or Magic to clear an obstacle.
    - Copying an ability from an enemy projectile, including boss and miniboss projectiles.
    - Carrying a needed ability through more than three room transitions, regardless of
      ability randomization mode, where the route has been verified and modeled.
    - Specific exceptions, such as using Missile for the Wheel Race and its lower chest
      when its alternate route is supported by your settings.

    A verified Standard route to the same check is still valid. This option does not add
    or remove copy abilities, assume other Kirbys will use copy attacks, or allow
    unverified routes. Use false if you do not want these techniques required.
    """
    display_name = "Advanced Logic"
    default = 0


class KirbyAmDeathLink(DeathLink):
    __doc__ = DeathLink.__doc__


class RandomStartingMirror(DefaultOnToggle):
    """Place a random usable Central Circle connection in `Tutorial - Big Chest`.

    The original one-way mirror to Rainbow Route Room 01 requires its own Hub Connection item (`Rainbow Route Room 01 - Hub Connection`).
    The tutorial reward can be that item or another equally weighted eligible connection.
    """
    display_name = "Random Starting Mirror"


@dataclass
class KirbyAmOptions(PerGameCommonOptions):
    goal: Goal

    require_dark_mind: RequireDarkMind

    configured_area_boss: ConfiguredAreaBoss

    required_area_bosses: RequiredAreaBosses

    required_goal_rooms: RequiredGoalRooms

    shards: RandomizeShards

    start_with_all_maps: StartWithAllMaps

    retain_ability_on_hit: RetainAbilityOnHit

    area_keys: AreaKeys

    random_starting_mirror: RandomStartingMirror

    starting_kirby_color: StartingKirbyColor  # type: ignore[valid-type]

    no_extra_lives: NoExtraLives

    advanced_logic: AdvancedLogic

    ability_gating: AbilityGating

    random_starting_abilities: RandomStartingAbilities

    enable_traps: EnableTraps

    trap_fill_percentage: TrapFillPercentage

    exclude_trap_types: ExcludeTrapTypes

    enemy_health_multiplier: EnemyHealthMultiplier

    minimum_health: MinimumHealth

    maximum_health: MaximumHealth

    ability_randomization_mode: AbilityRandomizationMode

    ability_randomization_boss_spawns: AbilityRandomizationBossSpawns

    ability_randomization_minibosses: AbilityRandomizationMinibosses

    ability_randomization_passive_enemies: AbilityRandomizationPassiveEnemies

    ability_randomization_no_ability_weight: AbilityRandomizationNoAbilityWeight

    ability_randomization_statues: AbilityRandomizationStatues

    room_sanity: RoomSanity

    death_link: KirbyAmDeathLink


def require_supported_goal(value: object) -> int:
    """Keep invalid or retired modes from reaching rule or slot generation."""
    if type(value) is not int or value not in Goal.options.values():
        raise OptionError(f"KirbyAM: unsupported goal value {value!r}; choose a current goal.")
    return value


def validate_generation_options(options: KirbyAmOptions, player_name: str) -> None:
    """Reject unsupported combinations for new seeds after options are rolled."""
    if (require_supported_goal(options.goal.value) == Goal.option_full_completion
            and options.ability_randomization_mode.value == AbilityRandomizationMode.option_completely_random
            and options.ability_randomization_no_ability_weight.value == 100):
        error = OptionError(
            f"KirbyAM ({player_name}): 100% Game Completion (goal: full_completion) is not supported with "
            "Completely Random (ability_randomization_mode: completely_random) and No Ability Weight 100 "
            "(ability_randomization_no_ability_weight: 100). Generation cannot establish a route to the "
            "required Mustard Mountain Map. Lower No Ability Weight below 100, choose a different "
            "ability randomization mode, or choose a different goal."
        )
        setattr(error, "_kirby_unsupported_options", True)
        raise error


OPTION_GROUPS = [
    OptionGroup("Goal Options", [
        Goal,
        RequireDarkMind,
        ConfiguredAreaBoss,
        RequiredAreaBosses,
        RequiredGoalRooms,
    ]),
    OptionGroup("Make the game easier", [
        StartWithAllMaps,
        RandomStartingAbilities,
        AreaKeys,
        RetainAbilityOnHit,
    ]),
    OptionGroup("Kirby Health", [
        MinimumHealth,
        MaximumHealth,
    ]),
    OptionGroup("Make the game longer", [
        RoomSanity,
    ]),
    OptionGroup("Make the game harder", [
        AdvancedLogic,
        AbilityGating,
        EnableTraps,
        TrapFillPercentage,
        ExcludeTrapTypes,
        NoExtraLives,
        EnemyHealthMultiplier,
        KirbyAmDeathLink,
    ]),
    OptionGroup("Make the game more random", [
        RandomStartingMirror,
        AbilityRandomizationMode,
        AbilityRandomizationStatues,
        AbilityRandomizationPassiveEnemies,
        AbilityRandomizationNoAbilityWeight,
        AbilityRandomizationBossSpawns,
        AbilityRandomizationMinibosses,
    ]),
    OptionGroup("Cosmetics", [
        StartingKirbyColor,
    ]),
]
