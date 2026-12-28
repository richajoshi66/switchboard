"""Opening hours: recurrence rules and exceptions, in local time, to real time windows."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

from switchboard.scheduling.intervals import Interval, merge
from switchboard.scheduling.localtime import to_instant

# Which days, never which hours: opening times live in their own columns.
RRULE_PARTS = frozenset({"FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS", "WKST"})
FREQUENCIES = frozenset({"DAILY", "WEEKLY", "MONTHLY"})


@dataclass(frozen=True)
class Rule:
    """Open from ``opens`` to ``closes`` on each day the RFC 5545 rule names."""

    rrule: str
    first_day: date  # also the anchor for INTERVAL: "every other week" counts from here
    last_day: date | None
    opens: time
    closes: time


@dataclass(frozen=True)
class DayException:
    """One day that differs. A closure without times lasts the whole day."""

    day: date
    kind: Literal["closed", "open"]
    starts: time | None = None
    ends: time | None = None


def check_rrule(text: str) -> None:
    """Refuse anything but a plain rule about days."""
    parts = dict(part.partition("=")[::2] for part in text.split(";"))
    unknown = parts.keys() - RRULE_PARTS
    if unknown or parts.get("FREQ") not in FREQUENCIES:
        raise ValueError(f"unsupported recurrence rule: {text}")


def _days(rule: Rule, first: date, last: date) -> Iterator[date]:
    check_rrule(rule.rrule)
    last = min(last, rule.last_day) if rule.last_day else last
    midnight = time()
    # dateutil works on naive datetimes; here they only carry a calendar date.
    occurrences = rrulestr(rule.rrule, dtstart=datetime.combine(rule.first_day, midnight))
    for occurrence in occurrences.between(
        datetime.combine(first, midnight), datetime.combine(last, midnight), inc=True
    ):
        yield occurrence.date()


def _window(day: date, starts: time, ends: time, zone: ZoneInfo) -> Iterator[Interval]:
    start = to_instant(day, starts, zone, repeated="first")
    end = to_instant(day, ends, zone, repeated="last")
    if start < end:  # empty when the whole window falls in the hour clocks skip
        yield Interval(start, end)


def open_windows(
    rules: Iterable[Rule],
    exceptions: Iterable[DayException],
    zone: ZoneInfo,
    first: date,
    last: date,
) -> list[Interval]:
    """When the provider works between two local dates, before closures are taken out."""
    windows = [
        window
        for rule in rules
        for day in _days(rule, first, last)
        for window in _window(day, rule.opens, rule.closes, zone)
    ]
    for item in exceptions:
        if item.kind == "open" and first <= item.day <= last and item.starts and item.ends:
            windows.extend(_window(item.day, item.starts, item.ends, zone))
    return merge(windows)


def closures(exceptions: Iterable[DayException], zone: ZoneInfo) -> list[Interval]:
    """The spans when the provider is away."""
    spans: list[Interval] = []
    for item in exceptions:
        if item.kind != "closed":
            continue
        if item.starts is not None and item.ends is not None:
            spans.extend(_window(item.day, item.starts, item.ends, zone))
        else:
            midnight = time()
            next_day = item.day + timedelta(days=1)
            spans.append(
                Interval(to_instant(item.day, midnight, zone), to_instant(next_day, midnight, zone))
            )
    return merge(spans)
