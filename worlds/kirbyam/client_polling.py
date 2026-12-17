"""WRAM bitfield check decoding, resend deduplication, and event ring cursor math."""

from __future__ import annotations

from collections.abc import Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from typing import Literal

PollLogState = tuple[str, tuple[int, ...], tuple[int, ...]]


@dataclass(frozen=True)
class PolledLocationDelta:
    """Computed diff between RAM-observed location checks and server acknowledgements."""

    missing: tuple[int, ...]
    acknowledged: tuple[int, ...]
    next_log: PollLogState | None
    log_event: Literal["resend", "dedupe"] | None


def decode_bitfield_locations(
    bits: int,
    location_ids_by_bit: Mapping[int, Sequence[int]],
    *,
    bits_to_poll: Sequence[int] | None = None,
    active_location_ids: AbstractSet[int] | None = None,
) -> set[int]:
    """Decode set bits from a uint32 RAM bitfield into matching location IDs."""
    bit_order = sorted(location_ids_by_bit.keys()) if bits_to_poll is None else bits_to_poll
    mapped: set[int] = set()
    for bit in bit_order:
        if not ((bits >> bit) & 1):
            continue
        for location_id in location_ids_by_bit.get(bit, ()):
            if active_location_ids is None or location_id in active_location_ids:
                mapped.add(location_id)
    return mapped


def reconcile_polled_locations(
    mapped: AbstractSet[int],
    acknowledged: AbstractSet[int],
    last_log: PollLogState | None,
) -> PolledLocationDelta:
    """Compute unsent checks and deduplicated resend/suppression log state."""
    missing = tuple(sorted(mapped - acknowledged))
    acked = tuple(sorted(mapped & acknowledged))
    if missing:
        candidate: PollLogState = ("resend", missing, acked)
        log_event: Literal["resend", "dedupe"] | None = "resend" if candidate != last_log else None
        return PolledLocationDelta(missing, acked, candidate, log_event)
    if mapped:
        candidate = ("dedupe", (), acked)
        log_event = "dedupe" if candidate != last_log else None
        return PolledLocationDelta((), acked, candidate, log_event)
    return PolledLocationDelta((), (), None, None)


@dataclass(frozen=True)
class EventRingWindow:
    """Monotonic sequence window to read from a fixed-capacity emulator event ring."""

    start: int
    end: int
    dropped: int
    rebaselined: bool
    regressed: bool

    @property
    def sequences(self) -> range:
        """Half-open ``range(start, end)`` of unread ring sequence numbers."""
        return range(self.start, self.end)


def _replay_span(current_counter: int, capacity: int, inclusive_start: bool) -> tuple[int, int]:
    if inclusive_start:
        if current_counter <= 0:
            return (0, 0)
        return (max(1, current_counter - capacity + 1), current_counter + 1)
    window = min(current_counter, capacity)
    return (current_counter - window, current_counter)


def compute_event_ring_window(
    previous_counter: int | None,
    current_counter: int,
    capacity: int,
    *,
    replay_on_baseline: bool,
    replay_on_regression: bool,
    inclusive_start: bool = False,
) -> EventRingWindow:
    """Compute the ring-buffer sequence window and overflow count for an updated counter."""
    if previous_counter is None:
        if replay_on_baseline:
            start, end = _replay_span(current_counter, capacity, inclusive_start)
            return EventRingWindow(start, end, 0, True, False)
        return EventRingWindow(current_counter, current_counter, 0, True, False)
    if current_counter < previous_counter:
        if replay_on_regression:
            start, end = _replay_span(current_counter, capacity, inclusive_start)
            return EventRingWindow(start, end, 0, False, True)
        return EventRingWindow(current_counter, current_counter, 0, False, True)
    if current_counter == previous_counter:
        return EventRingWindow(current_counter, current_counter, 0, False, False)
    delta = current_counter - previous_counter
    dropped = max(0, delta - capacity)
    window = min(delta, capacity)
    if inclusive_start:
        return EventRingWindow(current_counter - window + 1, current_counter + 1, dropped, False, False)
    return EventRingWindow(current_counter - window, current_counter, dropped, False, False)
