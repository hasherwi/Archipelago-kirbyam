"""Tests for KirbyAM ROM token generation behavior."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any, cast

import pytest
import worlds.kirbyam.rom as rom_module

from worlds.Files import APTokenTypes

from ..ability_randomization import build_enemy_copy_ability_policy
from ..options import AbilityRandomizationMode
from ..enemy_ability_data import ABILITY_NAME_TO_ID
from ..enemy_ability_runtime_patch import build_statue_runtime_allowed_mask
from ..rom import (
    STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET,
    ENEMY_HEALTH_MULTIPLIER_FILE,
    ABILITY_GATE_MASK_INITIAL_ROM_OFFSET,
    ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET,
    write_tokens,
)


class _DummyPatch:
    def __init__(self) -> None:
        self.token_writes: list[tuple[int, int, bytes]] = []
        self.files: dict[str, bytes] = {}

    def write_token(self, token_type: int, address: int, payload: bytes) -> None:
        self.token_writes.append((token_type, address, payload))

    def get_token_binary(self) -> bytes:
        return b"dummy-token-binary"

    def write_file(self, name: str, data: bytes) -> None:
        self.files[name] = data


def _make_world(
    mode: int,
    *,
    randomize_statues: bool = False,
    ability_gating: bool = True,
    starting_color_id: int = 0,
    enemy_health_multiplier: int = 100,
) -> SimpleNamespace:
    world = SimpleNamespace(
        auth=b"0123456789ABCDEF",
        options=SimpleNamespace(
            ability_randomization_mode=SimpleNamespace(value=mode),
            ability_randomization_statues=SimpleNamespace(value=randomize_statues),
            ability_gating=SimpleNamespace(value=int(ability_gating)),
            minimum_health=SimpleNamespace(value=6),
            maximum_health=SimpleNamespace(value=10),
            room_sanity=SimpleNamespace(value=0),
            enemy_health_multiplier=SimpleNamespace(value=enemy_health_multiplier),
        ),
    )
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(20260324), mode, include_boss_spawns=True, include_minibosses=True,
    )
    world._get_resolved_starting_kirby_color = lambda: (
        starting_color_id,
        "Test Color",
    )
    from ..health import resolve_health_range
    world._starting_kirby_color_randomize_on_room_transition_enabled = lambda: False
    world._health_range = lambda: resolve_health_range()
    return world


@pytest.mark.parametrize("per_room", [False, True])
@pytest.mark.parametrize("color_id", range(65))
def test_write_tokens_bakes_resolved_starting_color(per_room: bool, color_id: int) -> None:
    world = _make_world(
        AbilityRandomizationMode.option_off,
        starting_color_id=color_id,
    )
    world._starting_kirby_color_randomize_on_room_transition_enabled = lambda: per_room
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    assert (
        APTokenTypes.WRITE,
        STARTING_KIRBY_COLOR_INITIAL_ROM_OFFSET,
        (0xC0100000 | color_id | (int(per_room) << 8)).to_bytes(4, "little"),
    ) in patch.token_writes


def test_write_tokens_embeds_enemy_health_multiplier_metadata() -> None:
    world = _make_world(
        AbilityRandomizationMode.option_off,
        enemy_health_multiplier=250,
    )
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    assert patch.files[ENEMY_HEALTH_MULTIPLIER_FILE] == (250).to_bytes(2, "little")


def test_write_tokens_rejects_out_of_range_enemy_health_multiplier() -> None:
    world = _make_world(AbilityRandomizationMode.option_off, enemy_health_multiplier=501)
    patch = _DummyPatch()

    with pytest.raises(ValueError, match="enemy health multiplier must be within 50..500"):
        write_tokens(cast(Any, world), cast(Any, patch))


def test_write_tokens_rejects_invalid_resolved_starting_color() -> None:
    world = _make_world(
        AbilityRandomizationMode.option_off,
        starting_color_id=65,
    )
    patch = _DummyPatch()

    with pytest.raises(ValueError, match="Unsupported Kirby color ID"):
        write_tokens(cast(Any, world), cast(Any, patch))


def test_write_tokens_rejects_missing_policy_for_non_vanilla_mode() -> None:
    world = _make_world(AbilityRandomizationMode.option_shuffled)
    patch = _DummyPatch()

    del world._enemy_copy_ability_policy
    with pytest.raises(ValueError, match="Phone route requires resolved source policy"):
        write_tokens(cast(Any, world), cast(Any, patch))


def test_write_tokens_emits_runtime_enemy_writes_for_non_vanilla_mode() -> None:
    world = _make_world(AbilityRandomizationMode.option_shuffled)
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(20260324),
        AbilityRandomizationMode.option_shuffled,
        include_boss_spawns=True,
        include_minibosses=True,
    )

    patch = _DummyPatch()
    write_tokens(cast(Any, world), cast(Any, patch))

    # Auth token write + many single-byte ability remap writes.
    single_byte_writes = [
        w for w in patch.token_writes
        if w[0] == APTokenTypes.WRITE and len(w[2]) == 1
    ]
    assert single_byte_writes
    assert "token_data.bin" in patch.files


def test_write_tokens_allows_non_vanilla_mode_with_no_runtime_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _make_world(AbilityRandomizationMode.option_shuffled)
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(20260324),
        AbilityRandomizationMode.option_shuffled,
        include_boss_spawns=True,
        include_minibosses=True,
    )
    monkeypatch.setattr(
        rom_module,
        "build_enemy_copy_runtime_patch_writes",
        lambda policy, include_statues=False: {},
    )

    patch = _DummyPatch()
    write_tokens(cast(Any, world), cast(Any, patch))

    single_byte_writes = [
        w for w in patch.token_writes
        if w[0] == APTokenTypes.WRITE and len(w[2]) == 1
    ]
    assert not single_byte_writes
    assert "token_data.bin" in patch.files


@pytest.mark.parametrize(
    ("mode", "randomize_statues"),
    [
        (AbilityRandomizationMode.option_off, False),
        (AbilityRandomizationMode.option_off, True),
        (AbilityRandomizationMode.option_shuffled, False),
        (AbilityRandomizationMode.option_completely_random, False),
    ],
)
def test_write_tokens_emits_explicit_disabled_statue_mask(
    mode: int,
    randomize_statues: bool,
) -> None:
    world = _make_world(mode, randomize_statues=randomize_statues)
    if mode != AbilityRandomizationMode.option_off:
        world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
            random.Random(20260729),
            mode,
            include_boss_spawns=True,
            include_minibosses=True,
        )
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    config_writes = [
        write
        for write in patch.token_writes
        if write[1] == ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET
    ]
    assert config_writes == [
        (
            APTokenTypes.WRITE,
            ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET,
            (0).to_bytes(4, "little"),
        )
    ]


def test_write_tokens_emits_exact_statue_runtime_pool_mask() -> None:
    world = _make_world(
        AbilityRandomizationMode.option_completely_random,
        randomize_statues=True,
    )
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(20260729),
        AbilityRandomizationMode.option_completely_random,
        include_boss_spawns=False,
        include_minibosses=False,
        include_passive_enemies=True,
        no_ability_weight=100,
        whitelist=("Beam", "Mini", "Sword"),
    )
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    expected_mask = (
        (1 << ABILITY_NAME_TO_ID["Beam"])
        | (1 << ABILITY_NAME_TO_ID["Sword"])
    )
    assert build_statue_runtime_allowed_mask(
        world._enemy_copy_ability_policy,
        include_statues=True,
    ) == expected_mask
    assert (
        APTokenTypes.WRITE,
        ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET,
        expected_mask.to_bytes(4, "little"),
    ) in patch.token_writes


def test_write_tokens_statue_mask_is_written_once() -> None:
    world = _make_world(
        AbilityRandomizationMode.option_shuffled,
        randomize_statues=True,
    )
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(8),
        AbilityRandomizationMode.option_shuffled,
        include_boss_spawns=True,
        include_minibosses=True,
    )
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    assert sum(
        address == ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET
        for _, address, _ in patch.token_writes
    ) == 1


@pytest.mark.parametrize("ability_gating", [False, True])
def test_write_tokens_emits_seed_initial_gate_mask(ability_gating: bool) -> None:
    world = _make_world(
        AbilityRandomizationMode.option_off,
        ability_gating=ability_gating,
    )
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    expected_mask = 0
    if ability_gating:
        from ..enemy_ability_data import GATEABLE_ENEMY_COPY_ABILITIES

        expected_mask = sum(
            1 << ABILITY_NAME_TO_ID[name]
            for name in GATEABLE_ENEMY_COPY_ABILITIES
        )
    assert (
        APTokenTypes.WRITE,
        ABILITY_GATE_MASK_INITIAL_ROM_OFFSET,
        expected_mask.to_bytes(4, "little"),
    ) in patch.token_writes


def test_write_tokens_runtime_config_words_are_each_written_once() -> None:
    world = _make_world(
        AbilityRandomizationMode.option_completely_random,
        randomize_statues=True,
        ability_gating=True,
    )
    world._enemy_copy_ability_policy = build_enemy_copy_ability_policy(
        random.Random(99),
        AbilityRandomizationMode.option_completely_random,
        include_boss_spawns=True,
        include_minibosses=True,
    )
    patch = _DummyPatch()

    write_tokens(cast(Any, world), cast(Any, patch))

    for config_address in (
        ABILITY_GATE_MASK_INITIAL_ROM_OFFSET,
        ABILITY_RANDOMIZATION_STATUE_ALLOWED_MASK_ROM_OFFSET,
    ):
        assert sum(
            address == config_address
            for _, address, _ in patch.token_writes
        ) == 1


def test_area_boss_goal_config_writes_only_when_require_dark_mind_is_active() -> None:
    from ..area_boss_goal import AREA_BOSS_GOAL_CONFIG_OFF, AREA_BOSS_GOAL_CONFIG_ROM_OFFSET
    from ..options import Goal

    world = _make_world(AbilityRandomizationMode.option_off)
    world.options.required_area_bosses = SimpleNamespace(value=3)
    world._resolved_configured_area_boss_goal_key = "BOSS_DEFEAT_5"
    for goal_val, require_dm, expected in (
        (Goal.option_dark_mind, True, AREA_BOSS_GOAL_CONFIG_OFF),
        (Goal.option_full_completion, True, AREA_BOSS_GOAL_CONFIG_OFF),
        (Goal.option_clear_goal_rooms, True, AREA_BOSS_GOAL_CONFIG_OFF),
        (Goal.option_defeat_any_area_boss, False, AREA_BOSS_GOAL_CONFIG_OFF),
        (Goal.option_defeat_area_boss, False, AREA_BOSS_GOAL_CONFIG_OFF),
        (Goal.option_defeat_area_boss_count, False, AREA_BOSS_GOAL_CONFIG_OFF),
        (Goal.option_defeat_any_area_boss, True, b"AB\x01\x00"),
        (Goal.option_defeat_area_boss, True, b"AB\x02\x04"),
        (Goal.option_defeat_area_boss_count, True, b"AB\x03\x03"),
    ):
        world.options.goal = SimpleNamespace(value=goal_val)
        world.options.require_dark_mind = SimpleNamespace(value=require_dm)
        patch = _DummyPatch()
        write_tokens(cast(Any, world), cast(Any, patch))
        tokens = [
            (kind, content) for kind, address, content in patch.token_writes
            if address == AREA_BOSS_GOAL_CONFIG_ROM_OFFSET
        ]
        assert tokens == [(APTokenTypes.WRITE, expected)]
