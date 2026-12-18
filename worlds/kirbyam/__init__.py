"""
Archipelago World definition for Kirby & The Amazing Mirror
"""
import base64
import os
import pkgutil
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, ClassVar, TextIO

import settings
from Options import Accessibility, OptionError
from BaseClasses import CollectionState, Item, ItemClassification, Location, LocationProgressType, MultiWorld, Tutorial
from worlds.AutoWorld import WebWorld, World
from worlds.LauncherComponents import Component, Type, components, launch as launch_component

from .client import KirbyAmClient  # noqa: F401  # Required to register BizHawk client
from .ability_randomization import (
    build_enemy_copy_ability_policy,
)
from .area_boss_goal import area_boss_dark_mind_mode
from .area_keys import (
    EARLY_REACHABLE_CHECK_THRESHOLD,
    FALLBACK_STARTING_AREA_KEY_LABEL,
    RAINBOW_ROUTE_AREA_KEY_LABEL,
    area_key_bitfield_from_items,
)
from .colors import (
    COLOR_CATALOG_VERSION,
    DYNAMIC_STARTING_KIRBY_COLOR_OPTIONS,
    STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION,
    STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION,
    STARTING_KIRBY_COLOR_USER_PROVIDED_CUSTOM_OPTION,
    reserved_kirby_color_keys,
    resolve_kirby_color,
)
from .player_palettes import (
    PlayerPalette,
    classify_kirby_color_source,
    resolve_user_provided_color_input,
)
from .data import (
    LocationCategory,
    data as kirby_data,
)
from .enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES
from .mini_traversal import validate_mini_sources
from .logic_aware_shuffle import static_source_assignment, select_source_assignment
from .enemy_ability_runtime_patch import build_enemy_copy_spoiler_rows
from .generation_logging import (
    log_option_validation_rejections,
    log_source_planning_failures,
    generation_stage,
    log_generation_complete,
    log_generation_error,
    log_generation_start,
    log_items_created,
    log_regions_created,
    log_rolled_options,
    logger,
)
from .goal_reporting_data import CONFIGURED_AREA_BOSS_KEY, configured_area_boss_target
from .groups import ITEM_GROUPS, LOCATION_GROUPS, resolve_item_group
from .health import HealthRange, MAXIMUM_HEALTH_DEFAULT, MINIMUM_HEALTH_DEFAULT, resolve_health_range
from .item_pool_policy import ITEM_POOL_POLICY, trap_slots
from .items import (
    ABILITY_UNLOCK_ITEM_ID_BY_NAME,
    ABILITY_UNLOCK_ITEM_LABEL_BY_NAME,
    KirbyAmItem,
    capture_pool_plando,
    capture_pool_plando_baseline,
    create_item_label_to_code_map,
    get_item_classification,
    pool_plando_requests,
    pool_start_counts,
    raw_pool_plando_requests,
    verify_pool_plando,
)
from .locations import KirbyAmLocation, create_location_label_to_id_map
from .options import (
    Goal,
    OPTION_GROUPS,
    RANDOM_AREA_BOSS_SLOT_KEY,
    AbilityRandomizationMode,
    KirbyAmOptions,
    RandomizeShards,
    TrapFillPercentage,
    validate_generation_options,
)
from .battery_capacity import (
    BATTERY_CAPACITY_ITEM_COUNT,
    BATTERY_CAPACITY_MAX,
    PROGRESSIVE_CELL_BATTERY_ITEM_ID,
)
from .presets import OPTIONS_PRESETS
from .rom import KirbyAmProcedurePatch, write_tokens
from .rom_profile import all_rom_profiles, base_patch_member_name, base_patch_resource_path

if TYPE_CHECKING:
    from NetUtils import MultiData

    from .items import PoolPlandoBaseline, PoolPlandoCounts


def launch_mgba_client(*args: str) -> None:
    """Launch the standalone mGBA connector client without claiming .apkirbyam files."""
    from .mgba_launcher import main
    launch_component(main, name="KirbyAMmGBAClient", args=args)


def launch_retroarch_client(*args: str) -> None:
    """Launch the opt-in RetroArch (mGBA core) client without claiming .apkirbyam files."""
    from .retroarch_launcher import main
    launch_component(main, name="KirbyAMRetroArchClient", args=args)


# Opt-in components: do not take over .apkirbyam's existing BizHawk association.
components.append(Component("KirbyAM mGBA Client", func=launch_mgba_client,
                            component_type=Type.CLIENT,
                            description="Connect KirbyAM through standalone mGBA."))
components.append(Component("KirbyAM RetroArch Client", func=launch_retroarch_client,
                            component_type=Type.CLIENT,
                            description="Connect KirbyAM through RetroArch (mGBA core)."))


class KirbyAmWebWorld(WebWorld):
    """
    Webhost info for Kirby & The Amazing Mirror
    """
    theme = "ocean"

    setup_en = Tutorial(
        "Multiworld Setup Guide",
        "A guide to playing Kirby & The Amazing Mirror with Archipelago.",
        "English",
        "setup_en.md",
        "setup/en",
        ["Harrison Sherwin, BlameMateo"],
    )

    tutorials = [setup_en]
    option_groups = OPTION_GROUPS
    options_presets = OPTIONS_PRESETS


class KirbyAmSettings(settings.Group):
    """Per-user host settings section (``kirby_am_settings``) for KirbyAM."""

    class KirbyAmRomFile(settings.UserFilePath):
        """File name of your USA, European, or Japanese Rev 1 Kirby & The Amazing Mirror ROM"""
        description = "Kirby & The Amazing Mirror ROM File"
        copy_to = "Kirby & The Amazing Mirror.gba"

        # Validate the ROM hash against all supported regional base ROMs
        md5s = list(KirbyAmProcedurePatch.hashes)
        if not md5s:
            raise RuntimeError("KirbyAmProcedurePatch.hashes is missing")

    rom_file: KirbyAmRomFile = KirbyAmRomFile(KirbyAmRomFile.copy_to)


class KirbyAmWorld(World):
    """
    Kirby & The Amazing Mirror is a classic Kirby adventure that emphasizes exploration and nonlinear progression.
    Guide Kirby through a vast, interconnected world within the Mirror Land,
    copy enemy abilities, uncover hidden paths, defeat powerful bosses,
    and restore peace by reuniting the shattered Dimension Mirror.
    """
    game = "Kirby & The Amazing Mirror"
    web = KirbyAmWebWorld()
    topology_present = True
    ut_can_gen_without_yaml = True
    explicit_indirect_conditions = True

    # IMPORTANT: must match the name your settings system expects for this world.
    settings_key = "kirby_am_settings"
    settings: ClassVar[KirbyAmSettings]

    options_dataclass = KirbyAmOptions
    options: KirbyAmOptions

    item_name_to_id = create_item_label_to_code_map()
    location_name_to_id = create_location_label_to_id_map()

    item_name_groups = ITEM_GROUPS
    location_name_groups = LOCATION_GROUPS

    required_client_version = (0, 6, 8)

    # Per-seed auth token used for BizHawk/mGBA client connections and native save auth.
    auth: bytes

    # Track generation timing
    _generation_start_time: float
    _enemy_copy_ability_policy: dict[str, Any]
    _candy912_linked_west_fuse: bool = False
    room_transition_plan: Any = None
    _restored_room_transition_plan: Any = None
    _deferred_ability_policy_params: tuple[Any, ...] | None = None
    _dynamic_traversal_bundle: Any = None
    _resolved_starting_kirby_color_id: int
    _resolved_starting_kirby_color_name: str
    _resolved_starting_kirby_color_key: str
    _resolved_starting_kirby_color_source: str
    _resolved_player_palettes: tuple[PlayerPalette, ...] = ()
    _resolved_configured_area_boss_goal_key: str | None
    _requested_fill_accessibility: Accessibility | None = None
    _pool_plando_counts: "PoolPlandoCounts | None" = None
    _deferred_tutorial_candidates: frozenset[str] = frozenset()
    _pool_plando_baseline: "PoolPlandoBaseline | None" = None
    _validated_random_starting_ability_candidates: list[str] | None = None

    # Keep the historical public test-facing views derived from the policy.
    ACTIVE_FILLER_POOL: ClassVar[tuple[str, ...]] = ITEM_POOL_POLICY.filler_labels
    ACTIVE_FILLER_WEIGHTS: ClassVar[dict[str, int]] = dict(ITEM_POOL_POLICY.filler_weights_by_label)
    _SHARD_ITEM_LABEL_ORDER: ClassVar[tuple[str, ...]] = ITEM_POOL_POLICY.shard_labels
    # Activate the verified exact-source minor chest rollout. The older
    # collection-name placeholder rows remain dormant until they have unique
    # physical chest mappings.
    ENABLE_MINOR_CHESTS: ClassVar[bool] = True

    # Generation stages lifecycle:
    # generate_early -> create_regions (precollect promotion) -> create_items ->
    # stage_create_items (early set_rules, fallback Area Key, tutorial check) ->
    # stage_generate_basic (plando snapshot/deferral) -> stage_pre_fill ->
    # fill_hook/post_fill -> stage_pre_output (validate_all_checks).
    @classmethod
    def stage_assert_generate(cls, multiworld: MultiWorld) -> None:
        """Validate static region and group catalog invariants before generation."""
        from .sanity_check import validate_group_maps, validate_regions
        assert validate_regions()
        assert validate_group_maps()

    @classmethod
    def stage_pre_fill(cls, multiworld: MultiWorld) -> None:
        """Verify pre-link plando, reserve deferred tutorial items, and place early Stone if needed."""
        from .enemy_ability_runtime_patch import (
            ROOM16_FOLEY_SWAP, SHUFFLE_POOL_EXCHANGE, SHUFFLE_SOURCE_SWAPS, SHUFFLE_STATUE_RESERVATIONS,
        )

        worlds = [world for world in multiworld.get_game_worlds(cls.game) if isinstance(world, cls)]
        baseline = worlds[0]._pool_plando_baseline if worlds else None
        if baseline is not None:
            verify_pool_plando(multiworld, {
                world.player: counts for world in worlds if (counts := world._pool_plando_counts)
            }, cls.game, baseline)
        for world in worlds:
            if candidates := world._deferred_tutorial_candidates:
                world._reserve_tutorial_reward(set(), eligible=candidates)
        stone = "Stone Ability"
        stone_by_owner = {item.player: item for item in multiworld.itempool if item.name == stone and item.advancement}
        for player in multiworld.player_ids:
            candidate_world = multiworld.worlds[player]
            if (not isinstance(candidate_world, cls) or player not in stone_by_owner
                    or candidate_world.options.accessibility != Accessibility.option_minimal
                    or not candidate_world._ability_gating_enabled()
                    or not {ROOM16_FOLEY_SWAP, SHUFFLE_POOL_EXCHANGE,
                            SHUFFLE_SOURCE_SWAPS, SHUFFLE_STATUE_RESERVATIONS}.intersection(
                        getattr(candidate_world, "_enemy_copy_ability_policy", {}))):
                continue
            if any(item.name == stone for item in multiworld.precollected_items[player]) or any(
                location.item is not None and location.item.player == player and location.item.name == stone
                for location in multiworld.get_filled_locations()
            ):
                continue  # The player already owns or deliberately placed this permission.
            early = multiworld.early_items[player]
            if early.get(stone, 0) or multiworld.local_early_items[player].get(stone, 0):
                continue
            # Prove the repaired profile has a check that needs this Stone
            # permission. Sweep each state separately so an event behind Stone
            # cannot be carried into the counterfactual without it.
            full = multiworld.get_all_state(perform_sweep=False)
            without_stone = full.copy()
            without_stone.remove(stone_by_owner[player])
            full.sweep_for_advancements()
            without_stone.sweep_for_advancements()
            if not any(loc.address is not None and loc.can_reach(full) and not loc.can_reach(without_stone)
                       for loc in multiworld.get_locations(player)):
                continue
            # Minimal may put progression behind itself once the chosen boss
            # is beatable. Use AP's ordinary early fill for this permission;
            # don't change accessibility, locality, or locked/planned items.
            early[stone] = 1

    def fill_hook(self, progitempool: list[Item], usefulitempool: list[Item],
                  filleritempool: list[Item], fill_locations: list[Location]) -> None:
        """Temporarily upgrade minimal accessibility to full when optional checks remain."""
        # Beating Dark Mind or a short goal can leave optional progression
        # behind itself. Kirby requires all checks even on Minimal, so enforce
        # reachability during fill, not just in the post-generation audit.
        options = self.options
        if options.accessibility != Accessibility.option_minimal:
            return
        goal_allows_unchecked_locations = options.goal.value != Goal.option_full_completion
        standard_shuffle = (not options.advanced_logic.value
                            and options.ability_randomization_mode == AbilityRandomizationMode.option_shuffled)
        if goal_allows_unchecked_locations or standard_shuffle:
            self._requested_fill_accessibility = self.options.accessibility
            self.options.accessibility = Accessibility(Accessibility.option_full)

    def post_fill(self) -> None:
        """Restore original player accessibility after fill_hook upgrade."""
        if self._requested_fill_accessibility is not None:
            self.options.accessibility = self._requested_fill_accessibility
            self._requested_fill_accessibility = None

    @classmethod
    def stage_pre_output(cls, multiworld: MultiWorld) -> None:
        """Validate after fill and balancing that no enabled physical check is stranded."""
        # Main calls this after all worlds finalize placements and after
        # progression balancing, including skip-output generation.
        from .check_accessibility import validate_all_checks
        player_ids = tuple(
            player for player in multiworld.player_ids if isinstance(multiworld.worlds[player], cls)
        )
        validate_all_checks(multiworld, player_ids)

    def _no_extra_lives_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "no_extra_lives", None)
        value = getattr(option, "value", option)
        return bool(value)

    def _health_range(self) -> HealthRange:
        options = getattr(self, "options", None)
        minimum = getattr(options, "minimum_health", MINIMUM_HEALTH_DEFAULT)
        maximum = getattr(options, "maximum_health", MAXIMUM_HEALTH_DEFAULT)
        return resolve_health_range(
            getattr(minimum, "value", minimum),
            getattr(maximum, "value", maximum),
        )

    def _traps_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "enable_traps", None)
        value = getattr(option, "value", option)
        return bool(value)

    def _area_keys_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "area_keys", None)
        value = getattr(option, "value", option)
        return True if value is None else bool(value)

    def _combine_area_keys_and_hub_connections_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "combine_area_keys_and_hub_connections", None)
        value = getattr(option, "value", option)
        return self._area_keys_enabled() and bool(value)

    def _room_transition_randomization_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "experimental_room_transition_randomization", None)
        value = getattr(option, "value", option)
        return bool(value)

    def _hub_mirrors_shuffled(self) -> bool:
        if not self._room_transition_randomization_enabled():
            return False
        option = getattr(getattr(self, "options", None), "experimental_room_transition_hub_mirrors", None)
        value = getattr(option, "value", option)
        return bool(value)

    def _require_dark_mind_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "require_dark_mind", None)
        value = getattr(option, "value", option)
        return True if value is None else bool(value)

    def _area_boss_dark_mind_mode(self) -> bool:
        option = getattr(getattr(self, "options", None), "goal", None)
        value = getattr(option, "value", option)
        return area_boss_dark_mind_mode(value, self._require_dark_mind_enabled())

    def _ability_gating_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "ability_gating", None)
        value = getattr(option, "value", option)
        if value is None:
            return True
        return bool(value)

    def _gate_master_ability_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "gate_master_ability", None)
        value = getattr(option, "value", option)
        return bool(value) if value is not None else False

    def _active_gateable_abilities(self) -> tuple[str, ...]:
        if (seed := getattr(self, "_seed_gateable_abilities", None)) is not None:
            return tuple(seed)
        abilities: list[str] = list(GATEABLE_ENEMY_COPY_ABILITIES) if self._ability_gating_enabled() else []
        if self._gate_master_ability_enabled():
            abilities.append("Master")
        return tuple(abilities)

    def _any_ability_gating_enabled(self) -> bool:
        return bool(self._active_gateable_abilities())

    def _trap_fill_percentage(self) -> int:
        option = getattr(getattr(self, "options", None), "trap_fill_percentage", None)
        value = getattr(option, "value", option)
        if value is None:
            percentage = TrapFillPercentage.default
            return max(TrapFillPercentage.range_start, min(TrapFillPercentage.range_end, percentage))
        try:
            percentage = int(value)
        except (TypeError, ValueError):
            percentage = TrapFillPercentage.default
        return max(TrapFillPercentage.range_start, min(TrapFillPercentage.range_end, percentage))

    def _start_with_all_maps_enabled(self) -> bool:
        option = getattr(getattr(self, "options", None), "start_with_all_maps", None)
        value = getattr(option, "value", option)
        return bool(value)

    def _starting_kirby_color_option_value(self) -> int | None:
        option = getattr(getattr(self, "options", None), "starting_kirby_color", None)
        option_value = getattr(option, "value", option)
        if option_value is None:
            return None
        try:
            return int(option_value)
        except (TypeError, ValueError):
            return None

    def _starting_kirby_color_randomize_on_room_transition_enabled(self) -> bool:
        return self._starting_kirby_color_option_value() == STARTING_KIRBY_COLOR_RANDOM_PER_ROOM_OPTION

    def _starting_kirby_color_randomize_on_hit_enabled(self) -> bool:
        return self._starting_kirby_color_option_value() == STARTING_KIRBY_COLOR_RANDOM_PER_HIT_OPTION

    def _starting_kirby_color_randomize_on_death_enabled(self) -> bool:
        return self._starting_kirby_color_option_value() == STARTING_KIRBY_COLOR_RANDOM_PER_DEATH_OPTION

    def _dynamic_kirby_color_enabled(self) -> bool:
        """Return whether any client-driven dynamic Kirby color mode is active."""
        value = self._starting_kirby_color_option_value()
        return value in DYNAMIC_STARTING_KIRBY_COLOR_OPTIONS

    def _resolve_player_palettes(self) -> tuple[PlayerPalette, ...]:
        """Validate and cache player-provided custom palettes when ``user_provided_custom`` is selected."""
        if getattr(self, "_player_palettes_resolved", False):
            return tuple(getattr(self, "_resolved_player_palettes", ()) or ())

        if self._starting_kirby_color_option_value() != STARTING_KIRBY_COLOR_USER_PROVIDED_CUSTOM_OPTION:
            self._resolved_player_palettes = ()
            self._player_palettes_resolved = True
            return ()

        player_name = getattr(self, "player_name", "Player")
        color_opt = getattr(getattr(self, "options", None), "user_provided_color", None)
        raw_text = getattr(color_opt, "value", color_opt)
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise OptionError(
                f"KirbyAM ({player_name}): starting_kirby_color is set to 'user_provided_custom', "
                "so user_provided_color must supply at least one hex color (for example: "
                "user_provided_color: \"#38B6FF, #FF4FA3\")."
            )

        try:
            selection = resolve_user_provided_color_input(
                raw_text,
                reserved_keys=reserved_kirby_color_keys(),
            )
        except ValueError as exc:
            raise OptionError(f"KirbyAM ({player_name}): {exc}") from exc

        if selection is None:
            raise OptionError(
                f"KirbyAM ({player_name}): user_provided_color cannot be empty when "
                "starting_kirby_color is set to 'user_provided_custom'."
            )

        self._resolved_player_palettes = selection.palettes
        self._player_palettes_resolved = True
        self._resolved_starting_kirby_color_id = selection.selected.color_id
        self._resolved_starting_kirby_color_name = selection.selected.display_name
        self._resolved_starting_kirby_color_key = selection.selected.key
        self._resolved_starting_kirby_color_source = "player"
        return self._resolved_player_palettes

    def _get_resolved_starting_kirby_color_metadata(self) -> tuple[int, str, str, str]:
        """Return resolved ``(color_id, display_name, key, source)`` for the starting color."""
        self._resolve_player_palettes()
        resolved_id = getattr(self, "_resolved_starting_kirby_color_id", None)
        resolved_name = getattr(self, "_resolved_starting_kirby_color_name", None)
        resolved_key = getattr(self, "_resolved_starting_kirby_color_key", None)
        resolved_source = getattr(self, "_resolved_starting_kirby_color_source", None)
        if (
            isinstance(resolved_id, int)
            and isinstance(resolved_name, str) and resolved_name
            and isinstance(resolved_key, str) and resolved_key
            and isinstance(resolved_source, str) and resolved_source
        ):
            return resolved_id, resolved_name, resolved_key, resolved_source

        option_value = self._starting_kirby_color_option_value()
        choice_value = option_value if option_value is not None else 0

        rng = self.random if choice_value in DYNAMIC_STARTING_KIRBY_COLOR_OPTIONS else None
        color = resolve_kirby_color(choice_value, rng)
        source = classify_kirby_color_source(color.color_id)
        self._resolved_starting_kirby_color_id = color.color_id
        self._resolved_starting_kirby_color_name = color.display_name
        self._resolved_starting_kirby_color_key = color.key
        self._resolved_starting_kirby_color_source = source
        return (
            self._resolved_starting_kirby_color_id,
            self._resolved_starting_kirby_color_name,
            self._resolved_starting_kirby_color_key,
            self._resolved_starting_kirby_color_source,
        )

    def _get_resolved_starting_kirby_color(self) -> tuple[int, str]:
        """Return the concrete color selected by Archipelago option parsing.

        `StartingKirbyColor` is a `Choice` option: built-in `random` resolves
        to a concrete built-in/dynamic color before world generation, while
        `user_provided_custom` resolves `user_provided_color` during `generate_early`.
        """
        resolved_id = getattr(self, "_resolved_starting_kirby_color_id", None)
        resolved_name = getattr(self, "_resolved_starting_kirby_color_name", None)
        if isinstance(resolved_id, int) and isinstance(resolved_name, str) and resolved_name:
            return resolved_id, resolved_name
        color_id, color_name, _, _ = self._get_resolved_starting_kirby_color_metadata()
        return color_id, color_name

    def _get_resolved_configured_area_boss_goal_key(self) -> str:
        """Return the native defeat key for the already-rolled AP boss choice."""
        resolved_key = getattr(self, "_resolved_configured_area_boss_goal_key", None)
        if resolved_key is not None:
            return str(resolved_key)
        value = self.options.configured_area_boss.value
        target = configured_area_boss_target(value)
        if target is None:
            raise OptionError(f"KirbyAM ({self.player_name}): unsupported configured area boss value {value!r}.")
        self._resolved_configured_area_boss_goal_key = target.location_key
        return target.location_key

    def _active_filler_pool(self) -> tuple[str, ...]:
        return self._active_filler_weighted_pool()[0]

    def _active_filler_weighted_pool(self) -> tuple[tuple[str, ...], tuple[int, ...]]:
        groups = getattr(getattr(self, "multiworld", None), "groups", None)
        group = groups.get(self.player) if groups else None
        recipients: list[KirbyAmWorld] = [self]
        if group is not None:
            # AP draws linked replacements from the group world, whose options
            # are defaults. A shared item must be eligible for every recipient.
            recipients = []
            for player in group["players"]:
                member = self.multiworld.worlds[player]
                assert isinstance(member, KirbyAmWorld)
                recipients.append(member)
        return ITEM_POOL_POLICY.filler_for(
            maximum_health_is_one=any(world._health_range().maximum == 1 for world in recipients),
            no_extra_lives=any(world._no_extra_lives_enabled() for world in recipients),
        )

    # Filler item name
    def get_filler_item_name(self) -> str:
        """Draw a random filler item label weighted by active pool options."""
        filler_labels, filler_weights = self._active_filler_weighted_pool()
        return self.random.choices(filler_labels, weights=filler_weights, k=1)[0]

    def get_trap_item_name(self) -> str:
        """Draw a uniform random eligible trap item label, raising if all traps are excluded."""
        trap_labels = self._active_trap_pool()
        if not trap_labels:
            raise ValueError(
                "KirbyAM trap pool is empty after player and automatic exclusions"
            )
        return self.random.choice(trap_labels)

    def _active_trap_pool(self) -> tuple[str, ...]:
        option = getattr(getattr(self, "options", None), "exclude_trap_types", None)
        return ITEM_POOL_POLICY.traps_for(
            minimum_health_is_one=self._health_range().minimum == 1,
            no_extra_lives=self._no_extra_lives_enabled(),
            player_excluded_labels=set(getattr(option, "value", ())),
        )

    @staticmethod
    def interpret_slot_data(slot_data: dict[str, Any]) -> dict[str, Any]:
        """Validate ``slot_data`` for Universal Tracker ``re_gen_passthrough``."""
        # UT regenerates with this payload before constructing regions and rules.
        from .tracker import validate_tracker_data
        validate_tracker_data(slot_data)
        return slot_data

    def _resolve_random_starting_ability_candidates(self) -> list[str]:
        count = self.options.random_starting_abilities.value
        if not count:
            return []
        if not self._any_ability_gating_enabled():
            raise OptionError(
                f"KirbyAM ({self.player_name}): random_starting_abilities requires "
                "ability_gating or gate_master_ability."
            )
        reserved = {name for name, quantity in self.options.start_inventory.value.items() if quantity > 0}
        from_pool = getattr(getattr(self.options, "start_inventory_from_pool", None), "value", {})
        reserved.update(name for name, quantity in from_pool.items() if quantity > 0)
        reserved.update(raw_pool_plando_requests(self.options.plando_items.value))
        candidates = [
            ABILITY_UNLOCK_ITEM_LABEL_BY_NAME[name]
            for name in self._active_gateable_abilities()
            if ABILITY_UNLOCK_ITEM_LABEL_BY_NAME[name] not in reserved
        ]
        if count > len(candidates):
            raise OptionError(
                f"KirbyAM ({self.player_name}): random_starting_abilities requests {count}, "
                f"but only {len(candidates)} distinct unlocks remain after explicit starting inventory "
                "(including pooled starts) and pool-backed plando."
            )
        return candidates

    def _grant_random_starting_abilities(self) -> None:
        count = self.options.random_starting_abilities.value
        self._random_starting_ability_items: tuple[str, ...] = ()
        if not count:
            return  # Preserve the generation RNG stream when the option is disabled.
        candidates = self._validated_random_starting_ability_candidates
        if candidates is None:
            candidates = self._resolve_random_starting_ability_candidates()
        self._random_starting_ability_items = tuple(self.random.sample(candidates, count))
        for name in self._random_starting_ability_items:
            self.push_precollected(self.create_item(name))

    # Pre-generation adjustments
    def generate_early(self) -> None:
        """Restore Universal Tracker passthrough or validate options and build ability policies."""
        from .phone_traversal import validate_phone_profile
        passthrough = getattr(self.multiworld, "re_gen_passthrough", {})
        if self.game in passthrough:
            from .tracker import restore_tracker_data
            restore_tracker_data(self, passthrough[self.game])
            validate_phone_profile(self, require_policy=True)
            self._generation_start_time = time.time()
            return
        log_rolled_options(self)
        # Validate player settings before producing regions, items or a patch.
        with log_option_validation_rejections(self):
            validate_generation_options(self.options, self.player_name)
            validate_phone_profile(self)
            self._health_range()
            self._resolve_player_palettes()
            self._validated_random_starting_ability_candidates = self._resolve_random_starting_ability_candidates()
        # Track generation start
        self._generation_start_time = time.time()
        log_generation_start(
            self.player,
            self.player_name,
            self.options.as_dict(
                "goal", "require_dark_mind", "configured_area_boss",
                "required_area_bosses", "required_goal_rooms", "shards",
                "death_link", "damage_link", "energy_link", "knockback_link",
            ),
        )

        with generation_stage("generate_early", self.player, self.player_name), log_source_planning_failures(self):
            logger.info(f"[P{self.player}] Shards mode: {self.options.shards.current_key}")
            starting_color_option = self.options.starting_kirby_color
            chosen_color_key = getattr(starting_color_option, "current_key", "unknown")
            (
                resolved_color_id,
                resolved_color_name,
                resolved_color_key,
                resolved_color_source,
            ) = self._get_resolved_starting_kirby_color_metadata()
            configured_area_boss_key = self._get_resolved_configured_area_boss_goal_key()
            logger.info(
                "[P%s] Starting Kirby color option: %s -> %s (key=%s, id=%s, source=%s)",
                self.player,
                chosen_color_key,
                resolved_color_name,
                resolved_color_key,
                resolved_color_id,
                resolved_color_source,
            )
            logger.info(
                "[P%s] Configured area boss option: %s -> %s",
                self.player,
                getattr(self.options.configured_area_boss, "current_key", "unknown"),
                configured_area_boss_key,
            )

            mode = int(self.options.ability_randomization_mode.value)
            randomize_boss_spawned = bool(self.options.ability_randomization_boss_spawns.value)
            randomize_miniboss = bool(self.options.ability_randomization_minibosses.value)
            randomize_non_ability = bool(self.options.ability_randomization_passive_enemies.value)
            randomize_statues = bool(self.options.ability_randomization_statues.value)
            no_ability_weight = int(self.options.ability_randomization_no_ability_weight.value)
            self._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
                self.random,
                mode,
                randomize_boss_spawned,
                randomize_miniboss,
                include_passive_enemies=randomize_non_ability,
                no_ability_weight=no_ability_weight,
            )
            from .conditional_routes import Room16TimerContract
            self._enemy_copy_ability_policy = Room16TimerContract.configure_policy(self._enemy_copy_ability_policy)
            self._enemy_copy_ability_policy = Room16TimerContract.select_stock_fire(
                self, self._enemy_copy_ability_policy)
            if self._room_transition_randomization_enabled():
                # Defer source assignment and conditional route validation until
                # connect_entrances() builds the randomized transition graph.
                self._deferred_ability_policy_params = (
                    mode,
                    randomize_boss_spawned,
                    randomize_miniboss,
                    randomize_non_ability,
                    no_ability_weight,
                    randomize_statues,
                )
            else:
                # Standard Shuffled repairs the initial assignment without drawing a
                # new seed. Other modes and Advanced retain their existing policy.
                self._enemy_copy_ability_policy = select_source_assignment(
                    self._enemy_copy_ability_policy,
                    lambda: build_enemy_copy_ability_policy(
                        self.random, mode, randomize_boss_spawned, randomize_miniboss,
                        include_passive_enemies=randomize_non_ability,
                        no_ability_weight=no_ability_weight,
                    ), randomize_statues, require_all_witnesses=True,
                    # Room16 adds a rare joint source constraint. Keep the existing
                    # deterministic policy stream, with a bounded larger search.
                    max_attempts=16384 if mode == 1 and (
                        self.options.room_sanity.value or self.options.goal.value == Goal.option_full_completion
                    ) else 8192,
                    advanced=self.options.advanced_logic.value == 1,
                    require_room16=bool(self.options.room_sanity.value),
                    room16_for_completion=self.options.goal.value == Goal.option_full_completion,
                    allow_room16_shuffle_repair=True,
                    logic_aware_shuffle=(mode == AbilityRandomizationMode.option_shuffled
                                         and not self.options.advanced_logic.value),
                    area_keys=self._area_keys_enabled(),
                )
                from .conditional_routes import CANDY_FUSE
                self._candy912_linked_west_fuse = CANDY_FUSE.needs_linked_fuse(
                    self._enemy_copy_ability_policy, minor_chests=self.ENABLE_MINOR_CHESTS,
                )
                validate_phone_profile(self)
                validate_mini_sources(self._enemy_copy_ability_policy, randomize_statues)
            if not static_source_assignment(self._enemy_copy_ability_policy):
                logger.warning(
                    "[P%s] Live-random traversal uses only reviewed repeatable sources with positive ability support; "
                    "eventual eligible draws are conditional, not bounded guarantees.", self.player,
                )
            allowed_abilities = tuple(
                self._enemy_copy_ability_policy.get("allowed_abilities", ())
            )
            if mode == AbilityRandomizationMode.option_off:
                logger.info(
                    "[P%s] Enemy copy-ability randomization: off "
                    "(%s whitelist entries, statues=%s, no_ability_weight=%s)",
                    self.player,
                    len(allowed_abilities),
                    randomize_statues,
                    no_ability_weight,
                )
            elif mode == AbilityRandomizationMode.option_shuffled:
                logger.info(
                    "[P%s] Enemy copy-ability randomization: shuffled "
                    "(%s whitelist entries, passive_enemies=%s, statues=%s, no_ability_weight=%s)",
                    self.player,
                    len(allowed_abilities),
                    randomize_non_ability,
                    randomize_statues,
                    no_ability_weight,
                )
                if not self._room_transition_randomization_enabled():
                    self._log_shuffled_ability_spoiler_rows(randomize_statues)
            else:
                logger.info(
                    "[P%s] Enemy copy-ability randomization: completely_random "
                    "(%s whitelist entries, passive_enemies=%s, statues=%s, no_ability_weight=%s)",
                    self.player,
                    len(allowed_abilities),
                    randomize_non_ability,
                    randomize_statues,
                    no_ability_weight,
                )
                logger.debug(
                    "[P%s] Enemy copy-ability policy: %s",
                    self.player,
                    self._enemy_copy_ability_policy,
                )

            if randomize_statues and mode != AbilityRandomizationMode.option_off:
                logger.info(
                    "[P%s] Statue copy-ability randomization enabled "
                    "(inherits mode=%s; always grants ability; ignores "
                    "passive/no-ability enemy settings; excludes Mini)",
                    self.player,
                    self.options.ability_randomization_mode.current_key,
                )
            elif randomize_statues:
                logger.info(
                    "[P%s] Statue copy-ability toggle enabled, but Ability "
                    "Randomization Mode is off so statue randomization is "
                    "inactive.",
                    self.player,
                )

            if self._area_keys_enabled():
                explicit_starting = getattr(getattr(self.options, "start_inventory", None), "value", {})
                # Strip from start_inventory_from_pool so AP doesn't try to pull
                # an already-excluded guaranteed start item from itempool.
                from_pool = getattr(getattr(self.options, "start_inventory_from_pool", None), "value", {})
                from_pool.pop(RAINBOW_ROUTE_AREA_KEY_LABEL, None)
                if explicit_starting.get(RAINBOW_ROUTE_AREA_KEY_LABEL, 0) <= 0:
                    self.push_precollected(self.create_item(RAINBOW_ROUTE_AREA_KEY_LABEL))
                if self._combine_area_keys_and_hub_connections_enabled():
                    from .area_keys import COMBINED_HUB_CONNECTION_TO_AREA_KEY_LABEL
                    for absorbed_label in COMBINED_HUB_CONNECTION_TO_AREA_KEY_LABEL:
                        from_pool.pop(absorbed_label, None)
                    logger.info(
                        "[P%s] Combine Area Keys and Hub Connections enabled: Areas 2-9 Area Keys also unlock "
                        "their Hub Connections (Rainbow Route Hub Connections remain separate)",
                        self.player,
                    )
            elif getattr(getattr(self.options, "combine_area_keys_and_hub_connections", None), "value", False):
                logger.info(
                    "[P%s] Combine Area Keys and Hub Connections option enabled, but Area Keys is off so combined mode is inactive.",
                    self.player,
                )

            if self._start_with_all_maps_enabled():
                explicit_starting = getattr(getattr(self.options, "start_inventory", None), "value", {})
                from_pool = getattr(getattr(self.options, "start_inventory_from_pool", None), "value", {})
                map_items = [
                    item for item in kirby_data.items.values()
                    if "Maps" in item.tags
                ]
                precollected_maps = 0
                for map_item in map_items:
                    # Maps are already omitted from itempool; remove any from_pool entry too.
                    from_pool.pop(map_item.label, None)
                    if explicit_starting.get(map_item.label, 0) <= 0:
                        self.push_precollected(self.create_item(map_item.label))
                        precollected_maps += 1
                logger.info(
                    "[P%s] start_with_all_maps: precollected %s map item(s)",
                    self.player,
                    precollected_maps,
                )

            self._grant_random_starting_abilities()

    # Create world regions
    def create_regions(self) -> None:
        """Instantiate regions/locations/exits and promote precollected ability unlocks."""
        with generation_stage("create_regions", self.player, self.player_name):
            from .regions import create_regions as create_regions_impl

            regions_by_name = create_regions_impl(self)

            # Append any regions not already registered on multiworld.regions.
            existing = {(r.name, r.player) for r in self.multiworld.regions}
            for r in regions_by_name.values():
                if (r.name, r.player) not in existing:
                    self.multiworld.regions.append(r)

            # Main creates start_inventory before regions. A permission whose
            # catalog predicate depends on an instantiated target may only
            # become progression now; collect it once on that transition.
            from .traversal_rules import permission_is_progression

            for item in self.multiworld.precollected_items[self.player]:
                if (not item.advancement and item.code is not None
                        and permission_is_progression(self, item.code)):
                    item.classification = ItemClassification.progression
                    self.multiworld.state.collect(item, prevent_sweep=True)

            # Log region creation
            fillable_locations = len([
                loc for loc in self.multiworld.get_locations(self.player)
                if isinstance(loc, KirbyAmLocation) and loc.address is not None
            ])
            log_regions_created(self.player, len(regions_by_name), fillable_locations)

    def _place_tutorial_hub_connection(self, locations_by_key: dict[str, KirbyAmLocation]) -> int | None:
        from .starting_mirror import (
            TUTORIAL_WORLD_MAP_KEY,
            random_starting_mirror_enabled,
            starting_mirror_candidates,
        )
        if not random_starting_mirror_enabled(self):
            return None

        location = locations_by_key.get(TUTORIAL_WORLD_MAP_KEY)
        if location is None:
            raise ValueError("Random Starting Mirror requires the Tutorial - Big Chest location.")

        candidates = starting_mirror_candidates(
            self._area_keys_enabled(),
            hub_mirrors_shuffled=self._hub_mirrors_shuffled(),
        )
        restored = getattr(self, "_starting_mirror_tutorial_item", None)
        if restored is None:
            # The tutorial reward is locked before AP installs locality rules.
            eligible = [name for name in candidates if name not in self.options.non_local_items.value]
            if not eligible:
                raise OptionError(
                    f"[P{self.player}] Random Starting Mirror needs a local Central Circle Hub Connection. "
                    "Remove at least one eligible connection from non_local_items."
                )
            if candidates.keys() & raw_pool_plando_requests(self.options.plando_items.value):
                # Keep this location out of AP's plando targets without taking
                # any of its possible rewards out of the real owner's pool.
                # AP will parse its plando blocks before the reservation stage.
                # Match the reward's classification so AP cannot exclude the lock.
                placeholder = self.create_event("Reserved tutorial Hub Connection")
                self._starting_mirror_placeholder: KirbyAmItem | None = placeholder
                location.place_locked_item(placeholder)
                location.progress_type = LocationProgressType.DEFAULT
                return None
            configured_from_pool = pool_start_counts(self)
            draw = [name for name in eligible if not configured_from_pool.get(name, 0)]
            if not draw:
                raise OptionError(
                    "Random Starting Mirror needs a local Central Circle Hub Connection "
                    "outside start_inventory_from_pool."
                )
            restored = self.random.choice(draw)
            self._starting_mirror_tutorial_item = restored
        if restored not in candidates:
            raise ValueError("Invalid Random Starting Mirror tutorial Hub Connection.")
        item = self.create_item(restored)
        location.place_locked_item(item)
        location.progress_type = LocationProgressType.DEFAULT
        return self.item_name_to_id[restored]

    def _reserve_tutorial_reward(self, planned: set[str], *, eligible: frozenset[str] | None = None) -> None:
        placeholder = getattr(self, "_starting_mirror_placeholder", None)
        if placeholder is None:
            return
        from .starting_mirror import starting_mirror_candidates

        chest = placeholder.location
        assert chest is not None and chest.item is placeholder
        from_pool = pool_start_counts(self)
        owned = {
            item.name: (index, item)
            for index, item in enumerate(self.multiworld.itempool)
            if item.player == self.player and item.name not in planned and not from_pool.get(item.name)
        }
        draw = [
            owned[name] for name in starting_mirror_candidates(
                self._area_keys_enabled(),
                hub_mirrors_shuffled=self._hub_mirrors_shuffled(),
            )
            if name in owned and (eligible is None or name in eligible) and chest.item_rule(owned[name][1])
        ]
        if not draw:
            raise OptionError(
                f"[P{self.player}] Random Starting Mirror has no eligible Central Circle Hub Connection "
                "left for the tutorial chest. Leave at least one eligible connection local and outside "
                "pool-backed plando and starting inventory."
            )

        index, item = self.random.choice(draw)
        self.multiworld.itempool.pop(index)
        placeholder.location = None
        chest.item = None
        chest.place_locked_item(item)
        self._starting_mirror_placeholder = None
        self._starting_mirror_tutorial_item = item.name
        self._verify_tutorial_hub_connection(after_plando=eligible is not None)

    def _verify_tutorial_hub_connection(self, *, after_plando: bool = False) -> None:
        from .starting_mirror import (
            TUTORIAL_WORLD_MAP_NAME, random_starting_mirror_enabled, starting_mirror_candidates,
        )
        if not random_starting_mirror_enabled(self):
            return
        if getattr(self, "_starting_mirror_placeholder", None) is not None:
            return
        chest = self.multiworld.get_location(TUTORIAL_WORLD_MAP_NAME, self.player)
        item = chest.item
        state = CollectionState(self.multiworld)
        if item is None or not chest.can_reach(state):
            raise ValueError("Random Starting Mirror tutorial reward is not reachable.")
        edge = self.multiworld.get_entrance(
            starting_mirror_candidates(
                self._area_keys_enabled(),
                hub_mirrors_shuffled=self._hub_mirrors_shuffled(),
            )[item.name],
            self.player,
        )
        state.collect(item, True, chest)
        if not edge.can_reach(state):
            raise ValueError(f"Random Starting Mirror tutorial reward {item.name!r} does not open its entrance.")
        if not any(
            loc is not chest and loc.address is not None and (after_plando or loc.item is None)
            and loc.can_reach(state) for loc in self.multiworld.get_locations(self.player)
        ):
            raise ValueError(
                f"Random Starting Mirror tutorial reward {item.name!r} leaves no reachable randomized check."
            )

    def create_items(self) -> None:  # noqa: C901
        """Lock fixed placements and populate ``multiworld.itempool`` with progression, trap, and filler items."""
        with generation_stage("create_items", self.player, self.player_name):
            # Create items for all fillable locations (address != None).
            fill_locations: list[KirbyAmLocation] = [
                loc for loc in self.multiworld.get_locations(self.player)
                if isinstance(loc, KirbyAmLocation) and loc.address is not None
            ]

            # Keep the existing fill order while counting each physical family only once.
            by_category: dict[LocationCategory, list[KirbyAmLocation]] = {
                category: [] for category in (
                    LocationCategory.BOSS_DEFEAT, LocationCategory.MAP_CHEST,
                    LocationCategory.VITALITY_CHEST, LocationCategory.SOUND_PLAYER_CHEST,
                    LocationCategory.HUB_SWITCH, LocationCategory.LEVER, LocationCategory.MINOR_CHEST,
                    LocationCategory.ROOM_SANITY, LocationCategory.AREA_VISIT, LocationCategory.GOAL_GAME,
                    LocationCategory.GROUND_ITEM, LocationCategory.MINIBOSS_DEFEAT,
                )
            }
            location_by_key: dict[str, KirbyAmLocation] = {}
            for loc in fill_locations:
                if loc.key is None:
                    continue
                location_by_key[loc.key] = loc
                meta = kirby_data.locations.get(loc.key)
                if meta is not None and meta.category in by_category:
                    by_category[meta.category].append(loc)

            physical_locations = [
                loc for category_locations in by_category.values()
                for loc in sorted(category_locations, key=lambda loc: loc.key or "")
            ]
            tutorial_hub_code = self._place_tutorial_hub_connection(location_by_key)
            locked_shard_count = 0
            randomized_item_codes: list[int] = []
            if physical_locations:
                boss_locations = by_category[LocationCategory.BOSS_DEFEAT]
                shard_item_codes = ITEM_POOL_POLICY.shard_codes
                area_boss_dark_mind = self._area_boss_dark_mind_mode()

                if area_boss_dark_mind:
                    if boss_locations:
                        raise ValueError(
                            f"KirbyAM expected 0 fillable boss-defeat locations in Area Boss + Require Dark Mind mode,"
                            f" found {len(boss_locations)}"
                        )
                else:
                    expected_boss_defeat_count = sum(
                        1 for m in kirby_data.locations.values()
                        if m.category == LocationCategory.BOSS_DEFEAT
                    )
                    if len(boss_locations) != expected_boss_defeat_count:
                        raise ValueError(
                            f"KirbyAM expected {expected_boss_defeat_count} boss-defeat locations,"
                            f" found {len(boss_locations)}"
                        )

                    # In vanilla shard mode, each area's boss defeat location awards
                    # that area's matching shard (fixed AP placement).
                    if self.options.shards.value == RandomizeShards.option_vanilla:
                        boss_by_key = {loc.key: loc for loc in boss_locations}
                        for boss_key, shard_code in ITEM_POOL_POLICY.vanilla_boss_shards:
                            boss_loc = boss_by_key.get(boss_key)
                            if boss_loc is None:
                                raise ValueError(f"KirbyAM boss-defeat location missing from region graph: {boss_key}")
                            boss_loc.place_locked_item(self.create_item_by_code(shard_code))
                            boss_loc.progress_type = LocationProgressType.DEFAULT
                            locked_shard_count += 1

                        logger.info(
                            "[P%s] Locked %s shard items onto boss-defeat locations (mode=%s)",
                            self.player,
                            locked_shard_count,
                            self.options.shards.current_key,
                        )

                open_physical_locations = [loc for loc in physical_locations if loc.item is None]
                # An unresolved tutorial lock removes a location but does not
                # remove its eventual reward from AP's pool until the reservation stage.
                needed_pool_size = len(open_physical_locations) + int(
                    getattr(self, "_starting_mirror_placeholder", None) is not None
                )

                # Generate collection items only for active, source-backed checks.
                # Two known sources still need compartment attribution; their
                # native rewards and historical dormant location IDs are retained.
                active_collection_item_codes = {
                    kirby_data.locations[loc.key].default_item
                    for loc in by_category[LocationCategory.MINOR_CHEST] if loc.key is not None
                }
                # Weighted-slot eligibility is independent of AP classification.
                weighted_item_codes = ITEM_POOL_POLICY.weighted_item_codes
                non_filler_item_codes = [
                    item.item_id
                    for item in kirby_data.items.values()
                    if item.item_id not in weighted_item_codes
                    and (
                        not item.tags.intersection({"SprayPaint", "MusicSheet"})
                        or item.item_id in active_collection_item_codes
                    )
                ]
                from .starting_mirror import random_starting_mirror_enabled

                excluded_mirror = (
                    frozenset() if random_starting_mirror_enabled(self)
                    else ITEM_POOL_POLICY.pool_exclusions["random_starting_mirror_off"]
                )
                non_filler_item_codes = [
                    code for code in non_filler_item_codes
                    if code != tutorial_hub_code and code not in excluded_mirror
                ]
                vitality_item_codes = getattr(self, "_vitality_item_codes", None)
                if vitality_item_codes is None:
                    vitality_item_codes = {
                        item.item_id
                        for item in kirby_data.items.values()
                        if "Vitality" in item.tags
                    }
                    self._vitality_item_codes = vitality_item_codes
                map_item_codes = ITEM_POOL_POLICY.pool_exclusions["start_with_all_maps"]
                if area_boss_dark_mind or self.options.shards.value == RandomizeShards.option_vanilla:
                    shard_code_set = set(shard_item_codes)
                    non_filler_item_codes = [
                        code for code in non_filler_item_codes if code not in shard_code_set
                    ]

                health_range = self._health_range()
                from .vitality import VITALITY_ITEM_IDS
                active_vitality_codes = set(VITALITY_ITEM_IDS[:health_range.vitality_count])
                non_filler_item_codes = [
                    code for code in non_filler_item_codes
                    if code not in vitality_item_codes or code in active_vitality_codes
                ]
                logger.info(
                    "[P%s] Health range: %s..%s HP; %s unique Vitality Counter item(s)",
                    self.player,
                    health_range.minimum,
                    health_range.maximum,
                    health_range.vitality_count,
                )

                if self._start_with_all_maps_enabled():
                    excluded_map_count = sum(
                        1 for code in non_filler_item_codes if code in map_item_codes
                    )
                    non_filler_item_codes = [
                        code for code in non_filler_item_codes if code not in map_item_codes
                    ]
                    logger.info(
                        "[P%s] start_with_all_maps: removed %s map item(s) from non-filler pool",
                        self.player,
                        excluded_map_count,
                    )

                non_filler_item_codes = [
                    code for code in non_filler_item_codes if code not in ITEM_POOL_POLICY.pool_exclusions["always"]
                ]
                active_ability_unlock_codes = {
                    ABILITY_UNLOCK_ITEM_ID_BY_NAME[name] for name in self._active_gateable_abilities()
                }
                excluded_ability_count = sum(
                    1
                    for code in non_filler_item_codes
                    if "Abilities" in kirby_data.items[code].tags and code not in active_ability_unlock_codes
                )
                non_filler_item_codes = [
                    code
                    for code in non_filler_item_codes
                    if "Abilities" not in kirby_data.items[code].tags or code in active_ability_unlock_codes
                ]
                if not self._ability_gating_enabled():
                    logger.info(
                        "[P%s] ability_gating: removed %s ability unlock item(s) from non-filler pool",
                        self.player,
                        excluded_ability_count,
                    )
                if not self._area_keys_enabled():
                    excluded_key_codes = ITEM_POOL_POLICY.pool_exclusions["area_keys_off"]
                    non_filler_item_codes = [code for code in non_filler_item_codes if code not in excluded_key_codes]
                elif self._combine_area_keys_and_hub_connections_enabled():
                    from .area_keys import COMBINED_HUB_CONNECTION_EXCLUDED_ITEM_IDS
                    non_filler_item_codes = [
                        code for code in non_filler_item_codes
                        if code not in COMBINED_HUB_CONNECTION_EXCLUDED_ITEM_IDS
                    ]

                non_filler_item_codes = [
                    code for code in non_filler_item_codes if code != PROGRESSIVE_CELL_BATTERY_ITEM_ID
                ]
                non_filler_item_codes.extend(
                    [PROGRESSIVE_CELL_BATTERY_ITEM_ID] * BATTERY_CAPACITY_ITEM_COUNT
                )

                random_start_codes = {
                    self.item_name_to_id[name] for name in getattr(self, "_random_starting_ability_items", ())
                }
                if random_start_codes:
                    non_filler_item_codes = [code for code in non_filler_item_codes if code not in random_start_codes]

                if len(non_filler_item_codes) > needed_pool_size:
                    raise ValueError(
                        "KirbyAM item pool mismatch: non-filler item count %d exceeds open physical locations %d"
                        % (len(non_filler_item_codes), needed_pool_size)
                    )

                eligible_filler_slots = needed_pool_size - len(non_filler_item_codes)
                active_trap_labels = self._active_trap_pool()
                trap_count = 0
                if self._traps_enabled() and active_trap_labels and eligible_filler_slots > 0:
                    trap_count = trap_slots(eligible_filler_slots, self._trap_fill_percentage())
                filler_needed = eligible_filler_slots - trap_count
                active_filler_labels, active_filler_weights = self._active_filler_weighted_pool()
                randomized_item_codes.extend(non_filler_item_codes)
                randomized_item_codes.extend(
                    self.item_name_to_id[self.random.choice(active_trap_labels)]
                    for _ in range(trap_count)
                )
                randomized_item_codes.extend(
                    self.item_name_to_id[self.get_filler_item_name()]
                    for _ in range(filler_needed)
                )
                self.random.shuffle(randomized_item_codes)

                non_filler_pool_codes = [
                    code
                    for code in randomized_item_codes
                    if code not in weighted_item_codes
                ]
                if sorted(non_filler_pool_codes) != sorted(non_filler_item_codes):
                    raise ValueError(
                        "KirbyAM item pool invariant failed: randomized non-filler item set does not match expected set"
                    )

                if len(randomized_item_codes) != needed_pool_size:
                    raise ValueError(
                        "KirbyAM item pool mismatch: open physical locations=%s randomized item count=%s"
                        % (needed_pool_size, len(randomized_item_codes))
                    )

                vitality_code_counts = Counter(
                    code for code in randomized_item_codes if code in vitality_item_codes
                )
                expected_vitality_counts = Counter({code: 1 for code in active_vitality_codes})
                if vitality_code_counts != expected_vitality_counts:
                    raise ValueError(
                        "KirbyAM vitality pool invariant failed: active counters must appear exactly once. "
                        f"expected={dict(expected_vitality_counts)} actual={dict(vitality_code_counts)}"
                    )
                logger.info(
                    "[P%s] Vitality counter pool multiplicity: %s",
                    self.player,
                    dict(sorted(vitality_code_counts.items())),
                )
                logger.info(
                    "[P%s] Trap pool summary: enabled=%s percentage=%s "
                    "eligible_filler_slots=%s selected_traps=%s filler_remaining=%s",
                    self.player,
                    self._traps_enabled(),
                    self._trap_fill_percentage(),
                    eligible_filler_slots,
                    trap_count,
                    filler_needed,
                )
                if self._traps_enabled() and self._no_extra_lives_enabled():
                    logger.info(
                        "[P%s] no_extra_lives: removed life-based traps from the active trap pool",
                        self.player,
                    )
                logger.info(
                    "[P%s] Filler weights (active pool): %s",
                    self.player,
                    {
                        label: weight
                        for label, weight in zip(active_filler_labels, active_filler_weights)
                    },
                )
                logger.info(
                    "[P%s] Trap labels (active pool): %s",
                    self.player,
                    active_trap_labels,
                )

                if self._start_with_all_maps_enabled():
                    map_code_counts = Counter(
                        code for code in randomized_item_codes if code in map_item_codes
                    )
                    if map_code_counts:
                        raise ValueError(
                            "KirbyAM map pool invariant failed in start_with_all_maps mode: "
                            f"expected zero map items in pool, got counts={dict(map_code_counts)}"
                        )
                    logger.info(
                        "[P%s] start_with_all_maps: confirmed no map items in randomized pool",
                        self.player,
                    )

            if physical_locations and not randomized_item_codes:
                raise ValueError(
                    "KirbyAM item pool build failed: no randomized items were produced. "
                    "This likely indicates a problem with boss/major/vitality/"
                    "sound-player/hub-switch/minor-chest locations, "
                    "room-sanity/area-visit locations, or region/location data."
                )

            itempool: list[KirbyAmItem] = [
                self.create_item_by_code(code) for code in randomized_item_codes
            ]

            # Add to AP pool
            self.multiworld.itempool += itempool

            useful_count = sum(1 for item in itempool if item.useful)
            filler_count = sum(1 for item in itempool if item.filler)
            progression_count = sum(1 for item in itempool if item.advancement)
            trap_count = sum(1 for item in itempool if item.trap)
            shard_group = resolve_item_group(
                self.item_name_groups,
                "Shards",
                default=self._SHARD_ITEM_LABEL_ORDER,
            )
            pool_shard_count = sum(1 for item in itempool if item.name in shard_group)
            logger.info(
                "[P%s] Item pool classification summary: useful=%s filler=%s progression=%s trap=%s",
                self.player,
                useful_count,
                filler_count,
                progression_count,
                trap_count,
            )

            # Log item creation (randomized pool + fixed shard placements)
            log_items_created(
                self.player,
                len(itempool),
                locked_shard_count + pool_shard_count,
                len(itempool) - pool_shard_count,
            )

    def _log_shuffled_ability_spoiler_rows(self, randomize_statues: bool) -> None:
        spoiler_rows = build_enemy_copy_spoiler_rows(
            self._enemy_copy_ability_policy,
            include_statues=randomize_statues,
        )
        if spoiler_rows:
            spoiler_header = "Enemy copy-ability shuffled assignments"
            if randomize_statues:
                spoiler_header = (
                    "Enemy and world statue copy-ability shuffled assignments (Copy Ability Room excluded)"
                )
            logger.info("[P%s] %s (kind | source -> ability):", self.player, spoiler_header)
            for source_kind, source_key, ability_name in spoiler_rows:
                logger.info(
                    "[P%s]   %s | %s -> %s",
                    self.player,
                    source_kind,
                    source_key,
                    ability_name,
                )

    @classmethod
    def stage_create_items(cls, multiworld: MultiWorld) -> None:
        """Install rules early, grant fallback Area Key if needed, and verify starting mirror."""
        # All Kirby regions and locked events now exist. Finalize the starting
        # key before AP snapshots the item pool or applies item-link handling.
        worlds = list(multiworld.get_game_worlds(cls.game))
        for world in worlds:
            world.set_rules()
        for world in worlds:
            if not world._room_transition_randomization_enabled():
                world._ensure_starting_area_key()
                world._verify_tutorial_hub_connection()

    # Rules are applied in stage_create_items so starting reachability checks work;
    # the normal set_rules stage stays idempotent and will not stack predicates.
    def set_rules(self) -> None:
        """Install region, key, boss, goal, and traversal rules idempotently."""
        if getattr(self, "_rules_applied", False):
            return
        from .rules import set_rules as set_rules_impl
        set_rules_impl(self)
        self._rules_applied = True

    def connect_entrances(self) -> None:
        if not self._room_transition_randomization_enabled():
            return

        from collections import defaultdict
        from random import Random
        from entrance_rando import EntranceRandomizationError
        from .conditional_routes import CANDY_FUSE, Room16TimerContract
        from .dynamic_traversal import build_dynamic_traversal
        from .mini_traversal import validate_mini_sources
        from .phone_traversal import validate_phone_profile
        from .regions import attach_phone_returns, detach_phone_returns
        from .room_randomizer import (
            apply_room_transition_plan,
            quick_pre_check_er_graph,
            randomize_room_transitions,
            verify_post_er_graph,
        )
        from .rules import set_post_er_rules

        regions: dict[str, Any] = self._regions_by_name

        # Universal Tracker passthrough replays saved pairings deterministically
        if self._restored_room_transition_plan is not None:
            plan = self._restored_room_transition_plan
            apply_room_transition_plan(regions, plan)
            attach_phone_returns(self, regions)
            build_dynamic_traversal(self, regions)
            set_post_er_rules(self)
            self.room_transition_plan = plan
            return

        # Snapshot pre-ER graph + rule state for atomic retries
        saved_connections = [
            (ex, ex.connected_region, ex.randomization_type, ex.randomization_group)
            for reg in regions.values()
            for ex in reg.exits
        ]
        saved_exit_rules = {ex: ex.access_rule for reg in regions.values() for ex in reg.exits}
        saved_loc_rules = {loc: loc.access_rule for reg in regions.values() for loc in reg.locations}
        saved_indirect = {r: set(es) for r, es in self.multiworld.indirect_connections.items()}
        saved_policy = dict(self._enemy_copy_ability_policy)
        saved_phone_sig = getattr(self, "_phone_route_signature", None)
        saved_candy_fuse = self._candy912_linked_west_fuse

        def rollback() -> None:
            detach_phone_returns(self, regions)
            for reg in regions.values():
                reg.entrances = [e for e in reg.entrances if e.parent_region is not None]
                reg.entrances.clear()
            for ex, orig_dest, orig_etype, orig_group in saved_connections:
                ex.connected_region = orig_dest
                ex.randomization_type = orig_etype
                ex.randomization_group = orig_group
                if orig_dest is not None:
                    orig_dest.entrances.append(ex)
            for ex, rule in saved_exit_rules.items():
                ex.access_rule = rule
            for loc, rule in saved_loc_rules.items():
                loc.access_rule = rule
            self.multiworld.indirect_connections = defaultdict(
                set, {r: set(es) for r, es in saved_indirect.items()}
            )
            self._enemy_copy_ability_policy = dict(saved_policy)
            if saved_phone_sig is None:
                self.__dict__.pop("_phone_route_signature", None)
            else:
                self._phone_route_signature = saved_phone_sig
            self._candy912_linked_west_fuse = saved_candy_fuse
            self._dynamic_traversal_bundle = None

        max_attempts = 64
        last_error: Exception | None = None
        for _attempt in range(max_attempts):
            attempt_seed = self.random.getrandbits(64)
            original_random = self.random
            try:
                self.random = Random(attempt_seed)
                plan = randomize_room_transitions(self, regions)
                attach_phone_returns(self, regions)
                if not quick_pre_check_er_graph(self):
                    rollback()
                    continue
                bundle = build_dynamic_traversal(self, regions)

                params = self._deferred_ability_policy_params
                assert params is not None
                (
                    mode, randomize_boss_spawned, randomize_miniboss,
                    randomize_non_ability, no_ability_weight, randomize_statues,
                ) = params
                policy_rng = Random(attempt_seed ^ 0xA5A55A5A)

                def _build_er_policy_candidate() -> dict[str, Any]:
                    cand = build_enemy_copy_ability_policy(
                        policy_rng, mode, randomize_boss_spawned, randomize_miniboss,
                        include_passive_enemies=randomize_non_ability,
                        no_ability_weight=no_ability_weight,
                    )
                    cand = Room16TimerContract.configure_policy(cand)
                    return Room16TimerContract.select_stock_fire(self, cand)

                initial_candidate = dict(saved_policy)
                self._enemy_copy_ability_policy = select_source_assignment(
                    initial_candidate,
                    _build_er_policy_candidate,
                    randomize_statues,
                    require_all_witnesses=True,
                    max_attempts=64,
                    advanced=self.options.advanced_logic.value == 1,
                    require_room16=bool(self.options.room_sanity.value),
                    room16_for_completion=self.options.goal.value == Goal.option_full_completion,
                    allow_room16_shuffle_repair=True,
                    logic_aware_shuffle=False,
                    area_keys=self._area_keys_enabled(),
                    dynamic_witnesses=bundle,
                )
                self._candy912_linked_west_fuse = CANDY_FUSE.needs_linked_fuse(
                    self._enemy_copy_ability_policy, minor_chests=self.ENABLE_MINOR_CHESTS,
                )
                validate_phone_profile(self)
                validate_mini_sources(self._enemy_copy_ability_policy, randomize_statues)
                set_post_er_rules(self)

                if not verify_post_er_graph(self):
                    rollback()
                    continue
                self._verify_tutorial_hub_connection()
                self._ensure_starting_area_key()
                if mode == AbilityRandomizationMode.option_shuffled:
                    self._log_shuffled_ability_spoiler_rows(randomize_statues)
                self.room_transition_plan = plan
                return
            except (EntranceRandomizationError, ValueError) as exc:
                last_error = exc
                rollback()
                if getattr(exc, "_kirby_unsupported_options", False):
                    raise
            finally:
                self.random = original_random

        raise EntranceRandomizationError(
            f"[P{self.player}] Failed to generate reachable room transition layout "
            f"after {max_attempts} attempts"
            + (f": {last_error}" if last_error is not None else "")
        )

    # Helper methods for generation and output
    def generate_basic(self) -> None:
        """Generate the per-seed 16-byte client/save authentication token."""
        # Create auth for client connection after building the item pool.
        self.auth = self.random.randbytes(16)

    @classmethod
    def stage_generate_basic(cls, multiworld: MultiWorld) -> None:
        """Snapshot pre-Item-Link plando state and defer or lock tutorial mirror rewards."""
        from .starting_mirror import deferred_tutorial_candidates

        worlds = [world for world in multiworld.get_game_worlds(cls.game) if isinstance(world, cls)]
        for world in worlds:
            blocks = multiworld.plando_item_blocks.get(world.player, ())
            planned = pool_plando_requests(blocks)
            if getattr(world, "_starting_mirror_placeholder", None) is not None:
                world._deferred_tutorial_candidates = deferred_tutorial_candidates(world, planned)
                if not world._deferred_tutorial_candidates:
                    world._reserve_tutorial_reward(planned)
            if planned:
                world._pool_plando_counts = capture_pool_plando(world, planned)
        if any(world._pool_plando_counts for world in worlds):
            worlds[0]._pool_plando_baseline = capture_pool_plando_baseline(multiworld, cls.game)

    def _count_early_reachable_checks(self, state: CollectionState) -> int:
        player_locations = self.multiworld.get_locations(self.player)
        state.sweep_for_advancements(locations=player_locations)
        count = sum(
            1 for location in player_locations
            if location.address is not None and location.can_reach(state)
        )
        if getattr(self, "_starting_mirror_placeholder", None) is None:
            return count

        from .starting_mirror import TUTORIAL_WORLD_MAP_NAME, starting_mirror_candidates

        tutorial_location = self.get_location(TUTORIAL_WORLD_MAP_NAME)
        if not tutorial_location.can_reach(state):
            return count

        candidates = starting_mirror_candidates(True)
        eligible = [name for name in candidates if name not in self.options.non_local_items.value]
        configured_from_pool = pool_start_counts(self)
        draw_candidates = [name for name in eligible if not configured_from_pool.get(name, 0)] or eligible
        if not draw_candidates:
            return count

        candidate_counts: list[int] = []
        for candidate in draw_candidates:
            candidate_state = state.copy()
            candidate_state.collect(self.create_item(candidate), prevent_sweep=True)
            candidate_state.sweep_for_advancements(locations=player_locations)
            candidate_counts.append(sum(
                1 for location in player_locations
                if location.address is not None and location.can_reach(candidate_state)
            ))
        return min(candidate_counts)

    def _ensure_starting_area_key(self) -> None:
        if not self._area_keys_enabled():
            return

        # Rules and user-provided starting inventory are available. Measure the
        # real AP graph before finalizing the item pool, not a second JSON graph.
        state = CollectionState(self.multiworld)
        # Addressless locked events (area visits, switches, and other native
        # progression state) are part of the same graph used by fill.  Sweep
        # them before counting checks so the fallback decision cannot drift
        # from Archipelago's actual CollectionState semantics.
        early_reachable_check_count = self._count_early_reachable_checks(state)
        self._early_reachable_check_count = early_reachable_check_count

        if early_reachable_check_count >= EARLY_REACHABLE_CHECK_THRESHOLD:
            logger.info(
                "[P%s] Early reachable checks: %s (threshold=%s); no fallback Area Key needed",
                self.player,
                early_reachable_check_count,
                EARLY_REACHABLE_CHECK_THRESHOLD,
            )
            return

        player_precollected_items = self.multiworld.precollected_items[self.player]
        if any(item.name == FALLBACK_STARTING_AREA_KEY_LABEL for item in player_precollected_items):
            logger.info(
                "[P%s] Early reachable checks: %s (threshold=%s); %s is already precollected",
                self.player,
                early_reachable_check_count,
                EARLY_REACHABLE_CHECK_THRESHOLD,
                FALLBACK_STARTING_AREA_KEY_LABEL,
            )
            return

        fallback_pool_index = next(
            (
                index
                for index, item in enumerate(self.multiworld.itempool)
                if item.player == self.player and item.name == FALLBACK_STARTING_AREA_KEY_LABEL
            ),
            None,
        )
        if fallback_pool_index is None:
            raise ValueError(
                f"[P{self.player}] Cannot precollect fallback Area Key "
                f"{FALLBACK_STARTING_AREA_KEY_LABEL!r}: no owned copy exists in the item pool"
            )

        fallback_item = self.multiworld.itempool.pop(fallback_pool_index)
        self.multiworld.itempool.append(self.create_filler())
        self.push_precollected(fallback_item)
        logger.info(
            "[P%s] Early reachable checks: %s (threshold=%s); precollected %s and replaced its pool slot with filler",
            self.player,
            early_reachable_check_count,
            EARLY_REACHABLE_CHECK_THRESHOLD,
            FALLBACK_STARTING_AREA_KEY_LABEL,
        )

    def generate_output(self, output_directory: str) -> None:
        """Bundle regional base patches and per-seed tokens into ``.apkirbyam``."""
        try:
            # Create procedure patch bundling every supported regional base patch
            patch = KirbyAmProcedurePatch(player=self.player, player_name=self.player_name)
            for profile in all_rom_profiles():
                resource_path = base_patch_resource_path(profile.region)
                patch_data = pkgutil.get_data(__name__, resource_path)
                if patch_data is None:
                    raise FileNotFoundError(
                        f"Missing resource '{resource_path}' in the kirbyam package/apworld. "
                        "Ensure it is included when packaging."
                    )
                patch.write_file(base_patch_member_name(profile.region), patch_data)
            write_tokens(self, patch, filled_locations=self.multiworld.get_locations(self.player))

            # Write the patch file
            out_file_name = self.multiworld.get_out_file_name_base(self.player)
            patch.write(os.path.join(output_directory, f"{out_file_name}{patch.patch_file_ending}"))

            if hasattr(self, "_generation_start_time"):
                elapsed = time.time() - self._generation_start_time
                log_generation_complete(self.player, self.player_name, elapsed)
        except Exception as exc:
            log_generation_error(self.player, self.player_name, str(exc))
            raise

    def modify_multidata(self, multidata: "MultiData") -> None:
        """Register the base64-encoded seed auth token under ``connect_names``."""
        # Register auth token using the same (team, slot) tuple shape as player names.
        key = base64.b64encode(self.auth).decode("ascii")
        connect_names = multidata["connect_names"]
        connect_names[key] = connect_names[self.player_name]

    def write_spoiler(self, spoiler_handle: TextIO) -> None:
        """Write room transition and enemy/statue copy-ability shuffle mappings to the spoiler log."""
        if self.room_transition_plan is not None:
            from .data import format_region_label
            from .room_randomizer import portals_by_id
            pby_id = portals_by_id()
            spoiler_handle.write(f"\n\n{self.player_name}'s Room Transitions ({self.room_transition_plan.mode}):\n\n")
            for src_pid, arrival_pid in sorted(self.room_transition_plan.portal_assignments.items()):
                src_p = pby_id[src_pid]
                arr_p = pby_id[arrival_pid]
                arr_spawn = arr_p.safe_landing_tiles or arr_p.vanilla_spawn_tiles
                spoiler_handle.write(
                    f"  {src_p.human_label} -> {format_region_label(arr_p.vanilla_dest_region)} "
                    f"[{arrival_pid} @{list(arr_spawn)}]\n"
                )
        mode = int(self.options.ability_randomization_mode.value)
        if mode != AbilityRandomizationMode.option_shuffled:
            return

        policy = getattr(self, "_enemy_copy_ability_policy", None)
        if not isinstance(policy, dict):
            return

        randomize_statues = bool(self.options.ability_randomization_statues.value)
        spoiler_rows = build_enemy_copy_spoiler_rows(policy, include_statues=randomize_statues)
        if not spoiler_rows:
            return

        spoiler_title = "Enemy Copy Ability Shuffle"
        if randomize_statues:
            spoiler_title = "Enemy and World Statue Copy Ability Shuffle (Copy Ability Room excluded)"
        spoiler_handle.write(f"\n\n{self.player_name}'s {spoiler_title}:\n\n")
        for source_kind, source_key, ability_name in spoiler_rows:
            spoiler_handle.write(f"{source_kind:12s} | {source_key:28s} -> {ability_name}\n")

    # Helper method to fill slot data
    def fill_slot_data(self) -> dict[str, Any]:
        """Build and self-validate ``slot_data`` consumed by the live client and UT."""
        from .phone_traversal import validate_phone_profile
        validate_phone_profile(self, require_policy=True)
        from .tracker import (
            SEED_PROTOCOL_VERSIONS, SLOT_OPTION_NAMES, export_tracker_data, validate_seed_enemy_source_policy,
            validate_seed_start_contract,
        )
        slot_data = self.options.as_dict(
            *SLOT_OPTION_NAMES,
            toggles_as_bools=True,
        )
        if self.options.goal.value == Goal.option_full_completion:
            slot_data["full_completion_version"] = 1
        slot_data["world_version"] = self.world_version.as_simple_string()
        slot_data.update(SEED_PROTOCOL_VERSIONS)
        (
            resolved_color_id,
            resolved_color_name,
            resolved_color_key,
            resolved_color_source,
        ) = self._get_resolved_starting_kirby_color_metadata()
        player_palettes = self._resolve_player_palettes()
        slot_data["kirby_color_catalog_version"] = COLOR_CATALOG_VERSION
        slot_data["starting_kirby_color"] = resolved_color_id
        slot_data["starting_kirby_color_name"] = resolved_color_name
        slot_data["starting_kirby_color_key"] = resolved_color_key
        slot_data["starting_kirby_color_source"] = resolved_color_source
        slot_data["player_kirby_palette_count"] = len(player_palettes)
        if player_palettes:
            slot_data["player_kirby_palettes"] = [
                {
                    "id": palette.color_id,
                    "key": palette.key,
                    "name": palette.display_name,
                }
                for palette in player_palettes
            ]
        slot_data["starting_kirby_color_randomize_on_room_transition"] = (
            self._starting_kirby_color_randomize_on_room_transition_enabled()
        )
        slot_data["starting_kirby_color_randomize_on_hit"] = (
            self._starting_kirby_color_randomize_on_hit_enabled()
        )
        slot_data["starting_kirby_color_randomize_on_death"] = (
            self._starting_kirby_color_randomize_on_death_enabled()
        )
        slot_data[CONFIGURED_AREA_BOSS_KEY] = self._get_resolved_configured_area_boss_goal_key()
        if (self.options.goal.value == Goal.option_defeat_area_boss
                and getattr(self.options.configured_area_boss, "was_random", False) is True):
            slot_data[RANDOM_AREA_BOSS_SLOT_KEY] = True
        multiworld = getattr(self, "multiworld", None)
        precollected_items: tuple[Item, ...] | list[Item] = ()
        if multiworld is not None:
            precollected_by_player = getattr(multiworld, "precollected_items", {})
            precollected_items = precollected_by_player.get(getattr(self, "player", 1), ())
        from .copy_room_protocol import COPY_ROOM_ITEM_LABEL
        from .phone_protocol import PHONE_ITEM_LABEL

        slot_data["starting_copy_ability_room_access"] = any(
            item.name == COPY_ROOM_ITEM_LABEL for item in precollected_items
        )
        starting_battery_count = min(
            BATTERY_CAPACITY_MAX,
            sum(1 for item in precollected_items if item.name == PHONE_ITEM_LABEL),
        )
        slot_data["starting_phone_access"] = starting_battery_count >= 1
        slot_data["starting_battery_capacity"] = starting_battery_count
        slot_data["area_keys"] = self._area_keys_enabled()
        slot_data["starting_area_key_bitfield"] = (
            area_key_bitfield_from_items(precollected_items) if slot_data["area_keys"] else 0
        )
        slot_data["core_landmark_location_ids"] = sorted(
            location.location_id
            for location in kirby_data.locations.values()
            if "CoreLandmark" in location.tags
        )
        ability_gating_enabled = self._ability_gating_enabled()
        gate_master_enabled = self._gate_master_ability_enabled()
        slot_data["ability_gating"] = ability_gating_enabled
        slot_data["gate_master_ability"] = gate_master_enabled
        policy = getattr(self, "_enemy_copy_ability_policy", None)
        assert policy is not None, (
            "Enemy copy ability policy must be initialized before fill_slot_data is called."
        )
        allowed_abilities = tuple(policy.get("allowed_abilities", ()))
        slot_data["enemy_copy_ability_whitelist"] = list(allowed_abilities)
        slot_data["enemy_copy_ability_policy"] = dict(policy)
        if self._candy912_linked_west_fuse:
            from .conditional_routes import CANDY_FUSE
            slot_data[CANDY_FUSE.SLOT_KEY] = True

        from .rules import get_stake_breaking_abilities, get_stake_gated_transition_entrance_names

        slot_data["stake_breaking_abilities"] = list(get_stake_breaking_abilities())
        slot_data["stake_gated_transitions"] = list(get_stake_gated_transition_entrance_names())

        slot_data["ability_gateable_abilities"] = list(self._active_gateable_abilities())
        # Ownership is represented even when gates are disabled; it never equips.
        slot_data["ability_unlock_items"] = dict(sorted(ABILITY_UNLOCK_ITEM_LABEL_BY_NAME.items()))

        # Tracker surface integration (Issue #114)
        # Expose all locations and rooms for tracker display; omit retired
        # GOAL_HIDDEN_AREA_BOSS reservation and unmapped minor chests.
        slot_data["locations"] = {
            loc_key: {
                "label": loc_data.label,
                "location_id": loc_data.location_id,
                "category": loc_data.category.name,
                "tags": sorted(loc_data.tags),
            }
            for loc_key, loc_data in kirby_data.locations.items()
            if loc_key != "GOAL_HIDDEN_AREA_BOSS"
            and (
                loc_data.category != LocationCategory.MINOR_CHEST
                or loc_data.source_rom_offset is not None
            )
        }

        # Keep physical rooms (including those not enabled in Room Sanity),
        # not the logical compartments and check sinks used by generation.
        slot_data["rooms"] = {
            name: room.slot_data() for name, room in kirby_data.authored_rooms.items()
        }

        # Unique items for tracker display (items tagged as "Unique").
        # Emit in stable deduplicated order for tracker/cache determinism.
        slot_data["unique_items"] = sorted(
            {
                item_data.label
                for item_data in kirby_data.items.values()
                if "Unique" in item_data.tags
            }
        )

        if self.room_transition_plan is not None:
            slot_data["room_transitions"] = self.room_transition_plan.to_dict()

        tracker = export_tracker_data(self, precollected_items)
        slot_data["tracker"] = tracker
        validate_seed_enemy_source_policy(slot_data)
        validate_seed_start_contract(slot_data, tracker)

        return slot_data

    # Helper methods to create items and events
    def create_item(self, name: str) -> KirbyAmItem:
        """Create a ``KirbyAmItem`` for catalog label *name*."""
        return self.create_item_by_code(self.item_name_to_id[name])

    def create_filler(self) -> KirbyAmItem:
        """Create a pool-refill filler item marked ``random_pool_refill=True``."""
        # Stock AP calls this for pool refills, not for explicitly planned items.
        item = super().create_filler()
        assert isinstance(item, KirbyAmItem)
        item.random_pool_refill = True
        return item

    # Helper method to create item by item code
    def create_item_by_code(self, item_code: int) -> KirbyAmItem:
        """Create a ``KirbyAmItem`` for *item_code*, promoting progression unlocks."""
        from .traversal_rules import permission_is_progression

        classification = get_item_classification(item_code)
        if permission_is_progression(self, item_code):
            classification = ItemClassification.progression
        return KirbyAmItem(
            self.item_id_to_name[item_code],
            classification,
            item_code,
            self.player,
        )

    # Helper method to create event item
    def create_event(self, name: str) -> KirbyAmItem:
        """Create an addressless progression event ``KirbyAmItem``."""
        return KirbyAmItem(
            name,
            ItemClassification.progression,
            None,
            self.player,
        )
