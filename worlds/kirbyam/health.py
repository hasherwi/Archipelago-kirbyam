"""Shared generation/client policy for Kirby's configurable HP range."""

from dataclasses import dataclass
from typing import Self

from Options import OptionError


MINIMUM_HEALTH_DEFAULT = 6
MAXIMUM_HEALTH_DEFAULT = 10
HEALTH_MIN = 1
HEALTH_MAX = 10
VITALITY_COUNTER_COUNT = HEALTH_MAX - HEALTH_MIN


@dataclass(frozen=True)
class HealthRange:
    minimum: int
    maximum: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or not HEALTH_MIN <= value <= HEALTH_MAX
               for value in (self.minimum, self.maximum)):
            raise OptionError("minimum_health and maximum_health must be whole numbers within 1..10")
        if self.maximum < self.minimum:
            raise OptionError("maximum_health must be at least minimum_health")

    @property
    def vitality_count(self) -> int:
        return self.maximum - self.minimum

    @classmethod
    def resolve(cls, minimum: int, maximum: int, one_hit_mode: int) -> Self:
        """Resolve legacy presets first, then validate the selected bounds."""
        if one_hit_mode == 1:
            return cls(1, 1)
        if one_hit_mode == 2:
            return cls(1, 5)
        if one_hit_mode != 0:
            raise OptionError(f"unsupported one_hit_mode: {one_hit_mode}")
        return cls(minimum, maximum)


def resolve_health_range(
    minimum: int = MINIMUM_HEALTH_DEFAULT,
    maximum: int = MAXIMUM_HEALTH_DEFAULT,
    one_hit_mode: int = 0,
) -> HealthRange:
    return HealthRange.resolve(minimum, maximum, one_hit_mode)


def reconcile_health(range_: HealthRange, vitality: int, hp: int, max_hp: int) -> tuple[int, int, int]:
    """Return bounded vitality, HP, and capacity without reviving dead Kirby.

    Native room/respawn and vitality-grant paths use a six-HP base. If raising
    that native capacity, retain the existing damage deficit; repeated calls
    with an already-correct cap cannot heal. Lowering capacity only clamps HP.
    """
    vitality = min(max(vitality, 0), range_.vitality_count)
    desired_max = range_.minimum + vitality
    if hp > 0:
        if 0 < max_hp < desired_max:
            hp += desired_max - max_hp
        hp = min(hp, desired_max)
    return vitality, hp, desired_max
