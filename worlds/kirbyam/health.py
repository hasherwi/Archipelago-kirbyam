"""Shared generation/client policy for Kirby's configurable HP range."""

from dataclasses import dataclass

from Options import OptionError


MINIMUM_HEALTH_DEFAULT = 6
MAXIMUM_HEALTH_DEFAULT = 10
HEALTH_MIN = 1
HEALTH_MAX = 10
VITALITY_COUNTER_COUNT = HEALTH_MAX - HEALTH_MIN


@dataclass(frozen=True)
class HealthRange:
    """Validated inclusive ``minimum..maximum`` HP range for a seed."""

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
        """Number of Vitality increments between ``minimum`` and ``maximum`` HP."""
        return self.maximum - self.minimum

def resolve_health_range(
    minimum: int = MINIMUM_HEALTH_DEFAULT,
    maximum: int = MAXIMUM_HEALTH_DEFAULT,
) -> HealthRange:
    """Construct and validate a ``HealthRange`` from minimum and maximum HP."""
    return HealthRange(minimum, maximum)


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
