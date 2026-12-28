"""Slots on the days clocks change, in three zones that do it differently."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from switchboard.scheduling.availability import (
    DayException,
    Rule,
    check_rrule,
    closures,
    open_windows,
)
from switchboard.scheduling.intervals import Interval, merge
from switchboard.scheduling.localtime import to_instant
from switchboard.scheduling.slots import Shape, generate

NEW_YORK = ZoneInfo("America/New_York")
BERLIN = ZoneInfo("Europe/Berlin")
LORD_HOWE = ZoneInfo("Australia/Lord_Howe")  # moves its clocks by only 30 minutes
KOLKATA = ZoneInfo("Asia/Kolkata")
HOUR = timedelta(hours=1)
HOURLY = Shape(duration=HOUR, buffer=timedelta(0), step=HOUR)


def utc(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def rule(opens: time, closes: time, rrule: str = "FREQ=DAILY") -> Rule:
    return Rule(rrule, date(2027, 1, 1), None, opens, closes)


@pytest.mark.parametrize(
    ("zone", "day", "opens", "closes", "real_hours"),
    [
        (NEW_YORK, date(2027, 3, 14), 1, 5, 3.0),
        (NEW_YORK, date(2027, 11, 7), 0, 4, 5.0),
        (BERLIN, date(2027, 3, 28), 1, 5, 3.0),
        (BERLIN, date(2027, 10, 31), 1, 5, 5.0),
        (LORD_HOWE, date(2027, 10, 3), 1, 5, 3.5),
        (LORD_HOWE, date(2027, 4, 4), 0, 4, 4.5),
        (KOLKATA, date(2027, 3, 14), 1, 5, 4.0),
    ],
)
def test_a_window_across_a_clock_change_has_its_real_length(
    zone: ZoneInfo, day: date, opens: int, closes: int, real_hours: float
) -> None:
    [window] = open_windows([rule(time(opens), time(closes))], [], zone, day, day)
    slots = list(generate([window], [], [], HOURLY, window.start))

    assert window.end - window.start == timedelta(hours=real_hours)
    assert len(slots) == int(real_hours)
    assert all(slot.end - slot.start == HOUR for slot in slots)


@pytest.mark.parametrize(
    ("zone", "before", "after", "utc_before", "utc_after"),
    [
        (NEW_YORK, date(2027, 3, 13), date(2027, 3, 14), 14, 13),
        (NEW_YORK, date(2027, 11, 6), date(2027, 11, 7), 13, 14),
        (BERLIN, date(2027, 3, 27), date(2027, 3, 28), 8, 7),
        (BERLIN, date(2027, 10, 30), date(2027, 10, 31), 7, 8),
    ],
)
def test_nine_in_the_morning_stays_nine_in_the_morning(
    zone: ZoneInfo, before: date, after: date, utc_before: int, utc_after: int
) -> None:
    windows = open_windows([rule(time(9), time(17))], [], zone, before, after)

    assert [w.start for w in windows] == [utc(before, utc_before), utc(after, utc_after)]


def test_a_time_that_never_happens_means_the_moment_clocks_changed() -> None:
    day = date(2027, 3, 14)

    assert to_instant(day, time(2, 30), NEW_YORK) == utc(day, 7)
    assert to_instant(day, time(2, 0), NEW_YORK) == utc(day, 7)
    assert to_instant(day, time(3, 0), NEW_YORK) == utc(day, 7)
    assert to_instant(date(2027, 10, 3), time(2, 10), LORD_HOWE) == utc(date(2027, 10, 2), 15, 30)


def test_a_window_inside_the_skipped_hour_has_no_slots() -> None:
    day = date(2027, 3, 14)

    assert open_windows([rule(time(2), time(2, 45))], [], NEW_YORK, day, day) == []


def test_a_time_that_happens_twice_opens_at_the_first_and_closes_at_the_last() -> None:
    day = date(2027, 11, 7)

    assert to_instant(day, time(1, 30), NEW_YORK, repeated="first") == utc(day, 5, 30)
    assert to_instant(day, time(1, 30), NEW_YORK, repeated="last") == utc(day, 6, 30)


@given(
    st.sampled_from([NEW_YORK, BERLIN, LORD_HOWE, KOLKATA]),
    st.datetimes(datetime(2026, 1, 1), datetime(2029, 1, 1)),  # noqa: DTZ001
)
def test_any_wall_time_that_exists_survives_the_round_trip(zone: ZoneInfo, wall: datetime) -> None:
    wall = wall.replace(microsecond=0)
    instant = to_instant(wall.date(), wall.time(), zone)
    shown = instant.astimezone(zone).replace(tzinfo=None, fold=0)

    # Either the clock shows what was asked for, or that time was skipped and the
    # answer is the first instant after the change.
    if shown != wall:
        just_before = (instant - timedelta(seconds=1)).astimezone(zone)
        assert just_before.replace(tzinfo=None) < wall < shown
        assert just_before.utcoffset() != instant.astimezone(zone).utcoffset()


def test_rules_that_repeat_every_other_week_count_from_their_first_day() -> None:
    fortnightly = Rule(
        "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU", date(2027, 1, 5), date(2027, 2, 10), time(9), time(12)
    )
    windows = open_windows([fortnightly], [], KOLKATA, date(2027, 1, 1), date(2027, 3, 1))

    assert [w.start.astimezone(KOLKATA).date() for w in windows] == [
        date(2027, 1, 5),
        date(2027, 1, 19),
        date(2027, 2, 2),
    ]


@pytest.mark.parametrize("text", ["FREQ=HOURLY", "FREQ=DAILY;BYHOUR=9", "BYDAY=MO", "nonsense"])
def test_a_rule_about_anything_but_days_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        check_rrule(text)


def test_exceptions_add_hours_and_take_them_away() -> None:
    day = date(2027, 6, 1)
    exceptions = [
        DayException(day, "open", time(18), time(20)),
        DayException(day, "closed", time(10), time(11)),
        DayException(day + timedelta(days=1), "closed"),
    ]
    windows = open_windows(
        [rule(time(9), time(12))], exceptions, KOLKATA, day, day + timedelta(days=1)
    )
    closed = closures(exceptions, KOLKATA)
    slots = generate(windows, closed, [], HOURLY, utc(day, 0))

    assert [(s.start.astimezone(KOLKATA).day, s.start.astimezone(KOLKATA).hour) for s in slots] == [
        (1, 9), (1, 11), (1, 18), (1, 19),
    ]  # fmt: skip


def test_a_whole_day_closure_lasts_as_long_as_that_day() -> None:
    [short] = closures([DayException(date(2027, 3, 14), "closed")], NEW_YORK)
    [long] = closures([DayException(date(2027, 11, 7), "closed")], NEW_YORK)

    assert short.end - short.start == timedelta(hours=23)
    assert long.end - long.start == timedelta(hours=25)


def test_buffers_keep_bookings_apart_but_may_run_past_closing() -> None:
    day = date(2027, 6, 1)
    shape = Shape(timedelta(minutes=30), timedelta(minutes=15), timedelta(minutes=15))
    window = Interval(utc(day, 9), utc(day, 11))
    booked = Interval(utc(day, 9, 45), utc(day, 10, 30))  # 09:45 to 10:15, plus its buffer
    slots = generate([window], [], [booked], shape, utc(day, 0))

    assert [slot.start for slot in slots] == [utc(day, 9), utc(day, 10, 30)]


def test_intervals_that_touch_do_not_overlap_and_merge() -> None:
    day = date(2027, 6, 1)
    first, second = Interval(utc(day, 9), utc(day, 10)), Interval(utc(day, 10), utc(day, 11))

    assert not first.overlaps(second)
    assert merge([second, first]) == [Interval(utc(day, 9), utc(day, 11))]


def test_an_interval_must_be_utc_and_not_empty() -> None:
    day = date(2027, 6, 1)
    with pytest.raises(ValueError, match="UTC"):
        Interval(utc(day, 9).astimezone(BERLIN), utc(day, 10))
    with pytest.raises(ValueError, match="after"):
        Interval(utc(day, 9), utc(day, 9))
