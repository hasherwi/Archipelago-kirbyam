"""
Option definitions for Kirby & The Amazing Mirror
"""
# NOTE FOR MAINTAINERS: Archipelago renders every Option subclass ``__doc__``
# verbatim into generated YAML templates and WebHost UI, and tests assert exact
# substrings on those strings. Put developer notes in ``#`` comments instead.
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Self, cast

import Options as _ap_options
from Options import (
    Choice,
    DeathLink,
    DefaultOnToggle,
    FreeText,
    OptionError,
    OptionGroup,
    OptionSet,
    PerGameCommonOptions,
    Range,
    Toggle,
    Visibility,
)

from .colors import (
    STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    STARTING_KIRBY_COLOR_USER_PROVIDED_CUSTOM_OPTION,
    kirby_color_names_for_docs,
    load_kirby_colors,
    reserved_kirby_color_keys,
)
from .player_palettes import validate_user_provided_color_text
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
    - 100% Game Completion: Explore all vanilla completion rooms, open every chest,
      activate every lever and Big Switch, obtain all shards and collection room items,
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
        """Return display names for multi-word goal modes."""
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
        """Parse option text and record whether literal ``random`` was requested."""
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


class SkipToDarkMindEye(Toggle):
    """
    When enabled, boarding Central Circle's Dimension Mirror Warp Star skips
    the Dark Meta Knight rematch and the Dark Mind multi-phase gauntlet, taking
    you directly to the Dark Mind Eye Phase fight and shooter finale.

    Default off. Entering the final shooter section backfills native room-visit
    flags for the eight skipped finale rooms so 100% completion remains
    attainable without unlocking victory early.
    """
    display_name = "Skip to Dark Mind Eye Phase"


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
    (`clear_goal_rooms`).

    Sets the number of unique Goal Games that must be completed (1 to 16).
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
    Controls randomization of enemy copy abilities.
    If Copy Ability statue randomization is enabled, participating world statues inherit this mode.

    - Off: Enemy copy abilities are vanilla.
    - Shuffled: Enemy copy abilities are randomized so all enemies of the
        same type grant the same ability.
    - Completely Random: Eligible enemies copy abilities are completely randomized each time you swallow an enemy.
    """
    display_name = "Ability Randomization Mode"
    default = 0
    option_off = 0
    option_shuffled = 1
    option_completely_random = 2
    # Hidden from YAML weight tables while still directly selectable by name.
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
    """
    display_name = "Ability Randomization: No Ability Weight"
    range_start = 0
    range_end = 100
    # 55% is rounded from 827 / 1510 = 54.77% vanilla no-ability regular-enemy placements
    # in the USA ROM across the current randomized-enemy dataset.
    default = 55


class AbilityRandomizationStatues(Toggle):
    """
    Include Copy Ability statues in copy-ability randomization.
    The Copy Ability Room and Master Sword stand are excluded from randomization.

    When this option or Ability Randomization Mode is Off, statues are unchanged.
    Shuffled statues display their assigned ability.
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
    Kirby's lives are capped at 0.
      Starts after the tutorial. Off by default.
    """
    display_name = "No Extra Lives"
    default = 0


class AbilityGating(Toggle):
    """
    Enables copy abilities to be unlocked via Archipelago items.
    On by default.
    """
    display_name = "Ability Gating"
    default = 1


class GateMasterAbility(Toggle):
    """
    Adds `Master Ability` to the Archipelago item pool so the Master Sword stand in
    Rainbow Route requires unlocking `Master Ability` before Kirby can pick up or wield
    Master outside the Dark Mind boss sequence.

    Off by default (preserves existing behavior).
    Can be combined with Ability Gating either on or off: it never equips Master on
    receipt, never adds Master to enemy-copy or statue-randomization pools, and always
    preserves Dark Mind's native Master Sword grant so every seed remains completable.
    """
    display_name = "Gate Master Ability"
    default = 0


class RandomStartingAbilities(Range):
    """Start with the designated number of random copy abilities unlocked.
    """
    display_name = "Random Starting Abilities"
    range_start = 0
    range_end = len(GATEABLE_ENEMY_COPY_ABILITIES)
    default = 0


class EnableTraps(Toggle):
    """
    Allow trap items to appear in the item pool.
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

    Traps which can be excluded are: Bomb Trap, Random Teleport Trap, Hub Teleport Trap,
    Life Wipeout Trap, Health Down Trap, Life Down Trap, Battery Drain Trap, Sleep Trap,
    Amnesia Trap.

    Formatting to exclude traps ["Bomb Trap", "Sleep Trap"]
    """
    display_name = "Exclude Trap Types"
    # Keep trap labels above in sync with data/items.json trap definitions.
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
    Scale regular-enemy, miniboss, and boss health as a percentage of their vanilla HP.

    - 50: Half vanilla HP.
    - 100: Vanilla HP. Default.
    - 200: Double vanilla HP.
    - 500: Five times vanilla HP.
    """
    display_name = "Enemy Health Multiplier"
    range_start = ENEMY_HEALTH_MULTIPLIER_MIN
    range_end = ENEMY_HEALTH_MULTIPLIER_MAX
    default = ENEMY_HEALTH_MULTIPLIER_DEFAULT


class MinimumHealth(Range):
    """
    Kirby's starting HP capacity.
    Each Vitality Counter increases this capacity by 1, up to Maximum Health.

    Minimum value is 1, maximum value is 10, and default is 6.
    """
    display_name = "Minimum Health"
    range_start = HEALTH_MIN
    range_end = HEALTH_MAX
    default = MINIMUM_HEALTH_DEFAULT


class MaximumHealth(Range):
    """
    Kirby's HP capacity after receiving every Vitality Counter in the item pool.
    The pool contains Maximum Health minus Minimum Health counters (0 to 9).
    Equal values disable upgrades.

    Minimum value is 1, maximum value is 10, and default is 10.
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
      Off by default.
    """
    display_name = "Retain Ability on Hit"
    default = 0


class AbilityDecayMode(Choice):
    """
    Optionally expire Kirby's active Copy Ability after a countdown.

    - off: Copy Abilities never expire on their own (vanilla behavior, default).
    - timer: Active Copy Abilities decay back to Normal after the configured
      gameplay timer expires (paused during menus and cutscenes).
    - transitions: Active Copy Abilities decay back to Normal after crossing
      the configured number of room transitions.
    """
    display_name = "Ability Decay Mode"
    option_off = 0
    option_timer = 1
    option_transitions = 2
    default = 0


class AbilityDecayTimer(Range):
    """
    Countdown in seconds before an active Copy Ability decays when
    `ability_decay_mode` is set to `timer`.
    Minimum is 10s, maximum is 300s, and default is 60s.
    """
    display_name = "Ability Decay Timer (Seconds)"
    range_start = 10
    range_end = 300
    default = 60


class AbilityDecayTransitions(Range):
    """
    Number of room transitions before an active Copy Ability decays when
    `ability_decay_mode` is set to `transitions`.
    Minimum is 1, maximum is 20, and default is 5.
    """
    display_name = "Ability Decay Transitions"
    range_start = 1
    range_end = 20
    default = 5


class _StartingKirbyColorBase(Choice):
    """Base Choice behavior ensuring ``starting_kirby_color: random`` never rolls ``user_provided_custom``."""

    @classmethod
    def from_text(cls, text: str) -> Self:
        lowered = text.lower()
        if lowered == "random":
            candidates = [
                opt_id
                for opt_id in cls.name_lookup
                if opt_id != STARTING_KIRBY_COLOR_USER_PROVIDED_CUSTOM_OPTION
            ]
            return cls(_ap_options.random.choice(candidates))
        return cast(Self, super().from_text(lowered))


def _build_starting_kirby_color_option() -> type[Choice]:
    doc = (
        """
    Choose Kirby's default starting color palette.
      Pink is the in-game default.

    Compare Kirby starting colors:
      https://github.com/hasherwi/Archipelago-kirbyam/blob/main/worlds/kirbyam/docs/color-palettes.md

    Supported color names:
      %s

    Custom palettes are appearance choices without new collectible spray paints.
    All original spray-paint appearances, including Chalk, are unchanged.

    Set the entire option to `random` to let Archipelago choose one supported
    color during option parsing (never picks `user_provided_custom`). In a YAML,
    the shorthand is:
      `starting_kirby_color: random`
    If you start from the generated weighted template, replace the entire
    `starting_kirby_color` weight mapping with that one line.

    Set to `random_color_per_room` to randomize Kirby's color every time you enter a new room.
    Set to `random_color_per_hit` to randomize Kirby's color whenever Kirby takes non-lethal damage while connected.
    Set to `random_color_per_death` to randomize Kirby's color whenever Kirby respawns after dying while connected.

    Set to `user_provided_custom` and fill in `user_provided_color` to use your
    own custom hex color(s).
    """
        % kirby_color_names_for_docs()
    )

    attrs: dict[str, object] = {
        "__module__": __name__,
        "__doc__": doc,
        "display_name": "Starting Kirby Color",
        "default": 0,
        "option_random_color_per_room": STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
        "option_random_color_per_hit": STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION,
        "option_random_color_per_death": STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION,
        "option_user_provided_custom": STARTING_KIRBY_COLOR_USER_PROVIDED_CUSTOM_OPTION,
    }
    for color in load_kirby_colors():
        attrs[f"option_{color.key}"] = color.color_id

    return type("StartingKirbyColor", (_StartingKirbyColorBase,), attrs)


StartingKirbyColor = _build_starting_kirby_color_option()


class UserProvidedColor(FreeText):
    """
    Supply your own custom Kirby color(s) when `starting_kirby_color` is set to
    `user_provided_custom` (ignored otherwise).

    YAML Example (Body and Feet):
      starting_kirby_color: user_provided_custom
      user_provided_color: "#38B6FF, #FF4FA3"

    Formats accepted:
      - 1 hex color (`"#38B6FF"`): Main body color; darker/lighter shading and
        matching feet are generated automatically.
      - 2 hex colors (`"#38B6FF, #FF4FA3"`): Main body color, then feet/cheek color.
      - 3 hex colors (`"#38B6FF, #FF4FA3, #102040"`): Body, feet, and outline color.
      - Note: In YAML, quote values starting with `#` (or omit `#`: `38B6FF, FF4FA3`).
      - Advanced: 15 or 16 comma-separated `#RRGGBB` colors, or a Schema v1 `{...}`
        JSON object (see `worlds/kirbyam/docs/custom-color-palettes.md`).
    """
    display_name = "User Provided Color"
    default = ""
    visibility = Visibility.all

    @classmethod
    def from_any(cls, data: Any) -> Self:
        if data is None:
            return cls("")
        if isinstance(data, list) and all(isinstance(item, str) for item in data):
            return cls.from_text(", ".join(item.strip() for item in data))
        return cls.from_text(str(data))

    @classmethod
    def validate_text(cls, text: str) -> None:
        if not text.strip():
            return
        try:
            validate_user_provided_color_text(text, reserved_keys=reserved_kirby_color_keys())
        except ValueError as exc:
            raise OptionError(str(exc)) from exc


class AreaKeys(DefaultOnToggle):
    """Require the destination Area Key for travel into Areas 2–9.

    Rainbow Route's area mirrors use its key, which you already have at the start.
    Disable to remove Area Keys and leave native area travel open. Hub Connection,
    lever, ability, and Dimension Mirror requirements remain.
    """
    display_name = "Area Keys"


class CombineAreaKeysAndHubConnections(Toggle):
    """Combine each area's Area Key with its own Central Circle Hub Connection shortcuts.

    When enabled alongside Area Keys, each Area 2–9 Area Key unlocks both travel
    into that area and its matching Hub Connection warp mirror(s) (including areas
    with multiple shortcuts like Cabbage Cavern and Peppermint Palace, or chained
    shortcuts reached from another area like Mustard Mountain, Carrot Castle,
    Olive Ocean, and Radish Ruins).

    Rainbow Route's four Hub Connections (and the Starting Mirror Hub Connection)
    remain separate items because you start with Rainbow Route - Area Key. Native
    Big Switch checks remain separate locations that still require pressing their
    in-game switches. Inactive when Area Keys is disabled.
    """
    display_name = "Combine Area Keys and Hub Connections"
    default = 0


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


class ItemSanity(Toggle):
    """Randomizes all 371 static ground and floating items (Food, Energy Drink,
    Hunk of Meat, Max Tomato, Battery, 1-Up, Invincibility Candy) into Archipelago
    locations. Shadow Kirby's dynamic drops remain vanilla. Off by default.
    """
    display_name = "Item Sanity"
    default = 0


class MinibossChecks(Toggle):
    """Adds an Archipelago check for defeating each of the 34 eligible Adventure
    mini-boss encounters (including the 12 in Goal Rooms). Defeat is tracked per
    encounter room rather than globally by mini-boss species. Off by default.
    """
    display_name = "Mini-Boss Checks"
    default = 0


class AdvancedLogic(Toggle):
    """Off by default. When enabled, generation can require these verified routes:
    - Using Crash or Magic to clear an obstacle.
    - Copying an ability from an enemy projectile, including boss and miniboss projectiles.
    - Carrying a needed ability through more than three room transitions (not counting
      hub-to-hub transitions), regardless of ability randomization mode, where the route
      has been verified and modeled.
    - Specific exceptions, such as using Missile for the Wheel Race and its lower chest
      when its alternate route is supported by your settings.

    A verified Standard route to the same check is still valid. This option does not add
    or remove copy abilities, assume other Kirbys will use copy attacks, or allow
    unverified routes. Use false if you do not want these techniques required.
    """
    display_name = "Advanced Logic"
    default = 0


class KirbyAmDeathLink(DeathLink):
    # Copy Archipelago's canonical DeathLink docstring verbatim (tested by template tests).
    __doc__ = DeathLink.__doc__


class DamageLink(Toggle):
    """Enable Damage Link using Archipelago's SharedDamage protocol.

    Taking damage broadcasts damage points to linked slots, and incoming SharedDamage
    packets reduce Kirby's HP (clamped at 1 HP so incoming Damage Link never directly
    kills Kirby or chains into DeathLink). Can also be toggled at runtime with `/damagelink`.
    """
    display_name = "Damage Link"
    default = 0


class EnergyLink(Toggle):
    """Enable Energy Link wired to Kirby's cell phone battery.

    Shares energy with your team's `EnergyLink{team}` pool (500 MJ per battery charge,
    25% deposit tax). Automatically deposits excess battery charges above your active
    Progressive Cell Battery capacity, automatically recharges an empty battery once at
    least one Progressive Cell Battery is owned, and supports `/battery` and `/energylink`
    client commands.
    """
    display_name = "Energy Link"
    default = 0


class KnockbackLink(Toggle):
    """Enable Knockback Link using Archipelago's KnockbackLink protocol.

    Taking knockback broadcasts a directional impulse to linked slots, and incoming
    KnockbackLink packets apply a safe directional knockback to Kirby without dealing
    damage or dropping Copy Abilities. Can also be toggled at runtime with `/knockbacklink`.
    """
    display_name = "Knockback Link"
    default = 0


class RandomStartingMirror(DefaultOnToggle):
    """Place a random usable Central Circle connection in `Tutorial - Big Chest`.

    The original one-way mirror to Rainbow Route Room 01 requires its own Hub Connection item
    (`Rainbow Route Room 01 - Hub Connection`).
    The tutorial reward can be that item or another equally weighted eligible connection.
    """
    display_name = "Random Starting Mirror"


class RoomTransitionRandomization(Choice):
    """[Experimental] Randomize where room transitions lead once you leave the Central Circle.

    See issue #1224 for removing the ``experimental_`` YAML prefix in v2.0.0.

    - off: Vanilla room transitions.
    - coupled: Two-way mirrors remain paired so stepping back through returns where you entered;
      one-way mirrors, warp stars, boss doors, and cannons remain one-way.
    - uncoupled: Two-way mirrors are randomized independently as separate transitions in and out,
      in addition to one-way transitions.
    """
    display_name = "Experimental: Room Transition Randomization"
    option_off = 0
    option_coupled = 1
    option_uncoupled = 2
    default = 0


class RoomTransitionHubMirrors(Toggle):
    """[Experimental] Include Central Circle <-> Hub and Hub <-> Hub mirrors in the shuffle pool.

    Only applies when Experimental Room Transition Randomization is enabled.
    In coupled mode, Hub Mirrors shuffle within their own dedicated hub-mirror pool rather
    than mixing with ungated field mirrors, and each physical mirror still unlocks via its
    Hub Connection item. When off (default), hub warp mirrors stay fixed while exits from
    Hub rooms into each area still randomize when Room Transition Randomization is enabled.
    """
    display_name = "Experimental: Shuffle Hub Mirrors"


class RoomTransitionBosses(Choice):
    """[Experimental] Control how Boss Arena doors are handled by Room Transition Randomization.

    Only applies when Experimental Room Transition Randomization is enabled.

    - keep_with_lobby: Boss doors remain fixed to their boss lobbies (default).
    - shuffle_bosses: Boss doors shuffle only among the 8 boss arenas.
    - mix_one_way: Boss doors enter the general one-way transition pool.
    """
    display_name = "Experimental: Shuffle Boss Doors"
    option_keep_with_lobby = 0
    option_shuffle_bosses = 1
    option_mix_one_way = 2
    default = 0


class RoomTransitionWarpStars(DefaultOnToggle):
    """[Experimental] Include one-way Warp Stars in Room Transition Randomization.

    Only applies when Experimental Room Transition Randomization is enabled.
    """
    display_name = "Experimental: Shuffle Warp Stars"


class RoomTransitionCannons(Toggle):
    """[Experimental] Include Fuse Cannons in Room Transition Randomization.

    Only applies when Experimental Room Transition Randomization is enabled.
    """
    display_name = "Experimental: Shuffle Fuse Cannons"


@dataclass
class KirbyAmOptions(PerGameCommonOptions):
    """Player configuration schema for Kirby & The Amazing Mirror."""

    goal: Goal

    require_dark_mind: RequireDarkMind

    skip_to_dark_mind_eye: SkipToDarkMindEye

    configured_area_boss: ConfiguredAreaBoss

    required_area_bosses: RequiredAreaBosses

    required_goal_rooms: RequiredGoalRooms

    shards: RandomizeShards

    start_with_all_maps: StartWithAllMaps

    retain_ability_on_hit: RetainAbilityOnHit

    area_keys: AreaKeys

    combine_area_keys_and_hub_connections: CombineAreaKeysAndHubConnections

    random_starting_mirror: RandomStartingMirror

    starting_kirby_color: StartingKirbyColor  # type: ignore[valid-type]

    user_provided_color: UserProvidedColor

    no_extra_lives: NoExtraLives

    ability_decay_mode: AbilityDecayMode

    ability_decay_timer: AbilityDecayTimer

    ability_decay_transitions: AbilityDecayTransitions
    advanced_logic: AdvancedLogic

    ability_gating: AbilityGating

    gate_master_ability: GateMasterAbility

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
    item_sanity: ItemSanity
    miniboss_checks: MinibossChecks

    experimental_room_transition_randomization: RoomTransitionRandomization

    experimental_room_transition_hub_mirrors: RoomTransitionHubMirrors

    experimental_room_transition_bosses: RoomTransitionBosses

    experimental_room_transition_warp_stars: RoomTransitionWarpStars

    experimental_room_transition_cannons: RoomTransitionCannons

    death_link: KirbyAmDeathLink

    damage_link: DamageLink

    energy_link: EnergyLink

    knockback_link: KnockbackLink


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
        # Signals generation_logging.log_option_validation_rejections to emit TERMINAL_REJECTION.
        setattr(error, "_kirby_unsupported_options", True)
        raise error


OPTION_GROUPS = [
    OptionGroup("Goal Options", [
        Goal,
        RequireDarkMind,
        SkipToDarkMindEye,
        ConfiguredAreaBoss,
        RequiredAreaBosses,
        RequiredGoalRooms,
    ]),
    OptionGroup("Make the game easier", [
        StartWithAllMaps,
        RandomStartingAbilities,
        AreaKeys,
        CombineAreaKeysAndHubConnections,
        RetainAbilityOnHit,
    ]),
    OptionGroup("Kirby Health", [
        MinimumHealth,
        MaximumHealth,
    ]),
    OptionGroup("Make the game longer", [
        RoomSanity,
        ItemSanity,
        MinibossChecks,
    ]),
    OptionGroup("Make the game harder", [
        AdvancedLogic,
        AbilityGating,
        GateMasterAbility,
        EnableTraps,
        TrapFillPercentage,
        ExcludeTrapTypes,
        NoExtraLives,
        AbilityDecayMode,
        AbilityDecayTimer,
        AbilityDecayTransitions,
        EnemyHealthMultiplier,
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
    OptionGroup("Experimental: Room Transition Randomization", [
        RoomTransitionRandomization,
        RoomTransitionHubMirrors,
        RoomTransitionBosses,
        RoomTransitionWarpStars,
        RoomTransitionCannons,
    ]),
    OptionGroup("Make the game more interactive", [
        KirbyAmDeathLink,
        DamageLink,
        EnergyLink,
        KnockbackLink,
    ]),
    OptionGroup("Cosmetics", [
        StartingKirbyColor,
        UserProvidedColor,
    ]),
]
