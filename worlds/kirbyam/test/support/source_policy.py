"""Inject a policy for isolated rule/lifecycle tests, not generation acceptance."""
from typing import Any, Callable

import pytest

from ... import KirbyAmWorld
from ...data import data
from ...traversal_rules import _permission_predicate, _progression_permissions


def keep_historical_room16_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay pre-#1124 policies while leaving traversal, fill, and the final audit intact."""
    import worlds.kirbyam as kirby

    from ...conditional_routes import Room16TimerContract

    # Historical fixtures predate the explicit native-room timer patch.
    monkeypatch.setattr(Room16TimerContract, "configure_policy", lambda raw: raw)
    validate = kirby.select_source_assignment  # type: ignore[attr-defined]

    def validate_historical(*args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs.update(require_room16=False, room16_for_completion=False, logic_aware_shuffle=False)
        return validate(*args, **kwargs)

    monkeypatch.setattr(kirby, "select_source_assignment", validate_historical)


def set_rule_test_policy(monkeypatch: pytest.MonkeyPatch, provider: Callable[..., dict[str, Any]]) -> None:
    """Keep real early feasibility; install the synthetic fixture afterward.

    A fixed/narrow historical policy may not satisfy the combined full catalog.
    Feeding it into the retry builder would repeat that same rejected policy
    thousands of times. These tests exercise installed rules and classification,
    while full-generation tests continue using the real builder and safeguards.
    """
    original = KirbyAmWorld.generate_early

    def generate_early(world: KirbyAmWorld) -> None:
        # Room16 preflight must not select or reject the unrelated setup policy:
        # the fixture immediately substitutes its own policy for installed rules.
        with monkeypatch.context() as scoped:
            keep_historical_room16_assignment(scoped)
            original(world)
        world._enemy_copy_ability_policy = provider()
        # Historical policy fixtures have no native Candy 9-12 seed-intent field.
        world._candy912_linked_west_fuse = False

    monkeypatch.setattr(KirbyAmWorld, 'generate_early', generate_early)


def _route_is_progression(world: Any, ability: str, route: str, *, require_binding: bool = False) -> bool:
    if not world._ability_gating_enabled():
        return False
    routes, by_code = _progression_permissions()
    if require_binding and not any(
        route in names and data.items[code].label == f"{ability} Ability" for code, names in by_code.items()
    ):
        return False
    return _permission_predicate(world, ability, routes[route], routes)


# Route-scoped assertions deliberately do not count alternative routes.
def goal2_ice_is_progression(world: Any) -> bool:
    return _route_is_progression(world, "Ice", "olive_goal_2_ice")


def candy912_source_is_progression(world: Any, ability: str) -> bool:
    return _route_is_progression(world, ability, "candy_9_12_local_source", require_binding=True)


def cabbage_source_is_progression(world: Any, ability: str) -> bool:
    return _route_is_progression(world, ability, "cabbage_chocolate_carry")


def cabbage_missile_is_progression(world: Any) -> bool:
    return cabbage_source_is_progression(world, "Missile")


def cabbage_parasol_is_progression(world: Any) -> bool:
    return cabbage_source_is_progression(world, "Parasol")


def cabbage_element_is_progression(world: Any, ability: str) -> bool:
    return ability in {"Spark", "Ice"} and cabbage_source_is_progression(world, ability)


def mustard_crash_is_progression(world: Any) -> bool:
    return _route_is_progression(world, "Crash", "mustard_advanced_crash")


def carrot_fighter_is_progression(world: Any) -> bool:
    return _route_is_progression(world, "Fighter", "carrot_5_13_local_source")


def mustard_magic_is_progression(world: Any) -> bool:
    return _route_is_progression(world, "Magic", "mustard_4_16_local_source")


def mustard_ice_is_progression(world: Any) -> bool:
    return _route_is_progression(world, "Ice", "mustard_4_16_local_source")
