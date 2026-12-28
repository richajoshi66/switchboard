from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from switchboard.scheduling.dates import DAYS, END_OF_DAY, NotUnderstoodError, read
from switchboard.scheduling.spoken import spoken

WEDNESDAY = date(2027, 3, 10)


def d(day: int, month: int = 3, year: int = 2027) -> date:
    return date(year, month, day)


@pytest.mark.parametrize(
    ("phrase", "first", "last"),
    [
        ("today", d(10), d(10)),
        ("tomorrow", d(11), d(11)),
        ("the day after tomorrow", d(12), d(12)),
        ("Friday", d(12), d(12)),
        ("on Wednesday", d(17), d(17)),
        ("this Wednesday", d(10), d(10)),
        ("this Friday March 12th", d(12), d(12)),
        ("next Friday the 19th of March", d(19), d(19)),
        ("next Friday", d(19), d(19)),
        ("the Friday after next", d(26), d(26)),
        ("Tuesday next week", d(16), d(16)),
        ("next week on Tuesday", d(16), d(16)),
        ("sometime next week", d(15), d(21)),
        ("this weekend", d(13), d(14)),
        ("in two weeks", d(24), d(24)),
        ("the 14th", d(14), d(14)),
        ("the 5th", d(5, 4), d(5, 4)),
        ("the 31st of May", d(31, 5), d(31, 5)),
        ("March 3rd", d(3, 3, 2028), d(3, 3, 2028)),
        ("Friday the 12th of March", d(12), d(12)),
        ("2027-04-01", d(1, 4), d(1, 4)),
        ("as soon as possible", d(10), d(23)),
        ("कल", d(11), d(11)),
        ("परसों", d(12), d(12)),
        ("अगले शुक्रवार को", d(19), d(19)),
        ("next शुक्रवार", d(19), d(19)),
        ("parso", d(12), d(12)),
        ("14 मार्च को", d(14), d(14)),
    ],
)
def test_days(phrase: str, first: date, last: date) -> None:
    reading = read(phrase, WEDNESDAY)
    assert (reading.first_day, reading.last_day) == (first, last)
    assert (reading.starts, reading.ends) == (time(0), END_OF_DAY)


@pytest.mark.parametrize(
    ("phrase", "starts", "ends", "exact"),
    [
        ("tomorrow morning", time(0), time(12), None),
        ("tomorrow after work", time(17), END_OF_DAY, None),
        ("tomorrow after four", time(16), END_OF_DAY, None),
        ("tomorrow before 11", time(0), time(11), None),
        ("tomorrow between two and four", time(14), time(16), None),
        ("tomorrow from 9 to 11", time(9), time(11), None),
        ("tomorrow around 3", time(14), time(16), None),
        ("tomorrow at 4", time(16), time(16, 1), time(16)),
        ("tomorrow at 10.30", time(10, 30), time(10, 31), time(10, 30)),
        ("tomorrow at half past nine", time(9, 30), time(9, 31), time(9, 30)),
        ("tomorrow at quarter to one", time(12, 45), time(12, 46), time(12, 45)),
        ("tomorrow at 7 a.m.", time(7), time(7, 1), time(7)),
        ("tomorrow 6 in the morning", time(6), time(6, 1), time(6)),
        ("tomorrow at noon", time(12), time(12, 1), time(12)),
        ("tomorrow at 16:15", time(16, 15), time(16, 16), time(16, 15)),
        ("कल शाम", time(17), END_OF_DAY, None),
        ("कल चार बजे के बाद", time(16), END_OF_DAY, None),
        ("कल 11 बजे से पहले", time(0), time(11), None),
        ("कल सुबह साढ़े दस बजे", time(10, 30), time(10, 31), time(10, 30)),
        ("कल पौने दस बजे", time(9, 45), time(9, 46), time(9, 45)),
        ("कल दो से चार बजे तक", time(14), time(16), None),
        ("kal subah das baje", time(10), time(10, 1), time(10)),
        ("tomorrow शाम को", time(17), END_OF_DAY, None),
    ],
)
def test_times(phrase: str, starts: time, ends: time, exact: time | None) -> None:
    reading = read(phrase, WEDNESDAY)
    assert reading.first_day == reading.last_day == d(11)
    assert (reading.starts, reading.ends, reading.exact) == (starts, ends, exact)


@pytest.mark.parametrize(
    "phrase",
    [
        "", "next blursday", "tomorrow unless it rains", "the 32nd", "30 February", "at 25",
        "Monday the 12th of March", "between 4 and 2 tomorrow", "not Friday", "Friday or Saturday",
        "yesterday", "tomorrow 15 in the morning",
    ],
)  # fmt: skip
def test_anything_else_is_refused_not_guessed(phrase: str) -> None:
    with pytest.raises(NotUnderstoodError):
        read(phrase, WEDNESDAY)


def test_next_friday_mentions_the_nearer_one() -> None:
    assert read("next Friday", WEDNESDAY).other_day == d(12)
    assert read("next Tuesday", WEDNESDAY).other_day is None
    assert read("Friday", WEDNESDAY).other_day is None


@given(st.dates(date(2026, 1, 1), date(2030, 1, 1)), st.sampled_from(DAYS))
def test_a_named_weekday_is_that_weekday_and_never_past(today: date, name: str) -> None:
    for form, low, high in (("{}", 1, 7), ("this {}", 0, 6), ("next {}", 1, 13)):
        found = read(form.format(name), today).first_day
        assert DAYS[found.weekday()] == name
        assert low <= (found - today).days <= high


def test_times_are_spoken_in_both_languages() -> None:
    zone = ZoneInfo("America/New_York")
    moment = datetime(2027, 3, 13, 14, 30, tzinfo=UTC)
    assert spoken(moment, zone, "en") == "Saturday 13 March at 9:30 AM"
    assert spoken(moment, zone, "hi") == "शनिवार, 13 मार्च, सुबह 9:30 बजे"
    assert spoken(moment + timedelta(hours=8, minutes=-30), zone, "hi").endswith("शाम 5 बजे")


def test_the_hour_that_happens_twice_is_told_apart() -> None:
    zone = ZoneInfo("America/New_York")
    first = datetime(2027, 11, 7, 5, 30, tzinfo=UTC)
    assert spoken(first, zone, "en") == "Sunday 7 November at 1:30 AM (EDT)"
    assert spoken(first + timedelta(hours=1), zone, "en") == "Sunday 7 November at 1:30 AM (EST)"
