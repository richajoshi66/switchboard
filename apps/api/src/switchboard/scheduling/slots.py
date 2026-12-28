"""Bookable slots: opening windows, minus closures and what is already booked."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from switchboard.scheduling.intervals import Interval


@dataclass(frozen=True)
class Shape:
    """How long a service takes, the clean-up after it, and how often one may start."""

    duration: timedelta
    buffer: timedelta
    step: timedelta

    def appointment(self, start: datetime) -> Interval:
        return Interval(start, start + self.duration)

    def blocked(self, start: datetime) -> Interval:
        """What no other appointment may touch: the appointment and its buffer."""
        return Interval(start, start + self.duration + self.buffer)


def generate(
    windows: Sequence[Interval],
    closed: Sequence[Interval],
    busy: Sequence[Interval],
    shape: Shape,
    not_before: datetime,
) -> Iterator[Interval]:
    """Every slot that fits, in order.

    Steps count real minutes from the start of each window, so an hour stays an hour
    across a clock change. A closure or a booking removes slots without shifting the
    others. The buffer may run past closing time and into a closure, but never into
    another booking (``busy`` holds blocked spans, which include their own buffers).
    """
    for window in windows:
        start = window.start
        while start + shape.duration <= window.end:
            slot, blocked = shape.appointment(start), shape.blocked(start)
            if (
                start >= not_before
                and not any(slot.overlaps(span) for span in closed)
                and not any(blocked.overlaps(span) for span in busy)
            ):
                yield slot
            start += shape.step
