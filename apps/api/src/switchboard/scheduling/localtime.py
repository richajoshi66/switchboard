"""From a time on the wall to an instant, on the two days a year when that is hard.

When clocks go forward some wall times never happen; when they go back some happen
twice. ``zoneinfo`` answers both silently, so the policy is spelled out here:

- a time that never happens means the moment the clocks changed;
- a time that happens twice means the first one for something that begins, and the
  last one for something that ends (a shop open 01:00 to 02:30 that night is open
  through the repeated hour).
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo


def to_instant(
    day: date, wall: time, zone: ZoneInfo, *, repeated: Literal["first", "last"] = "first"
) -> datetime:
    """The UTC instant at which clocks in ``zone`` show ``wall`` on ``day``."""
    local = datetime.combine(day, wall, tzinfo=zone)
    earlier_offset = local.replace(fold=0).astimezone(UTC)
    later_offset = local.replace(fold=1).astimezone(UTC)
    if later_offset < earlier_offset:  # only in a gap does fold=1 name the earlier instant
        return _clock_change_between(later_offset, earlier_offset, zone)
    return earlier_offset if repeated == "first" else later_offset


def _clock_change_between(before: datetime, after: datetime, zone: ZoneInfo) -> datetime:
    """The first instant in ``(before, after]`` with the new offset, by bisection."""
    new_offset = after.astimezone(zone).utcoffset()
    while after - before > timedelta(seconds=1):
        middle = before + timedelta(seconds=(after - before) // timedelta(seconds=1) // 2)
        if middle.astimezone(zone).utcoffset() == new_offset:
            after = middle
        else:
            before = middle
    return after
