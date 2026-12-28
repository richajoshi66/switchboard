"""From "next Friday after work" to days and hours, in English, Hindi or a mix.

The language model passes on what the caller said. This decides what it means, the same
way every time. It is strict: if any word is left over, it refuses, and the agent asks
again. Guessing would book the wrong day with confidence.

Choices worth knowing, all read back to the caller before anything is booked:

- "Friday" is the next one after today. "This Friday" may be today.
- "Next Friday" is the Friday of next week. When a nearer one exists it is reported in
  ``other_day``, because many people mean that one.
- An hour without am or pm is taken from working hours: 8 to 11 is morning, 12 is noon,
  1 to 7 is afternoon or evening.
"""

import re
from dataclasses import dataclass
from datetime import date, time, timedelta

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)  # fmt: skip
END_OF_DAY = time(23, 59)
PARTS = {
    "morning": (time(0), time(12)),
    "afternoon": (time(12), time(17)),
    "evening": (time(17), END_OF_DAY),
    "lunchtime": (time(12), time(14)),
}
NUMBERS = {
    word: str(n)
    for n, word in enumerate(
        ("one", "two", "three", "four", "five", "six",
         "seven", "eight", "nine", "ten", "eleven", "twelve"),
        start=1,
    )
}  # fmt: skip
_HINDI_NUMBERS = {
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "छे": 6,
    "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12,
    "ek": 1, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "saat": 7, "aath": 8, "nau": 9,
    "das": 10, "gyarah": 11, "barah": 12,
}  # fmt: skip
_HINDI = {
    "आज": "today", "कल": "tomorrow", "परसों": "day after tomorrow",
    "aaj": "today", "kal": "tomorrow", "parso": "day after tomorrow",
    "सोमवार": "monday", "मंगलवार": "tuesday", "बुधवार": "wednesday", "गुरुवार": "thursday",
    "शुक्रवार": "friday", "शनिवार": "saturday", "रविवार": "sunday", "इतवार": "sunday",
    "somvar": "monday", "mangalvar": "tuesday", "budhvar": "wednesday", "guruvar": "thursday",
    "shukravar": "friday", "shanivar": "saturday", "ravivar": "sunday",
    "अगले": "next", "अगली": "next", "अगला": "next", "इस": "this", "agle": "next", "agli": "next",
    "हफ्ते": "week", "हफ़्ते": "week", "सप्ताह": "week", "hafte": "week",
    "सुबह": "morning", "दोपहर": "afternoon", "शाम": "evening", "रात": "evening",
    "subah": "morning", "dopahar": "afternoon", "shaam": "evening", "sham": "evening",
    "जनवरी": "january", "फरवरी": "february", "मार्च": "march", "अप्रैल": "april", "मई": "may",
    "जून": "june", "जुलाई": "july", "अगस्त": "august", "सितंबर": "september", "अक्टूबर": "october",
    "नवंबर": "november", "दिसंबर": "december",
    "बजे": "oclock", "baje": "oclock", "को": "", "ko": "", "में": "", "mein": "", "का": "", "के": "ke",
}  # fmt: skip
FILLER = frozenset(
    {
        "a", "an", "at", "on", "in", "the", "of", "for", "to", "please", "sometime", "some",
        "time", "any", "day", "anytime", "maybe", "about", "ke", "or", "so", "would", "like",
        "slot", "appointment",
    }
)  # fmt: skip
_T = r"(\d{1,2})(?:[: ]([0-5]\d))?\s*(am|pm|oclock)?(?!\d)"
_DAY = "|".join(DAYS)
_MONTH = "|".join(MONTHS)


class NotUnderstoodError(ValueError):
    """The phrase says something this parser does not know."""


@dataclass(frozen=True)
class Reading:
    """What the phrase was taken to mean, in the business's local time."""

    first_day: date
    last_day: date
    starts: time
    ends: time
    exact: time | None = None  # they named one time, not a range
    other_day: date | None = None  # a nearer day some people would mean


def _normalise(phrase: str) -> str:
    text = phrase.lower().translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    text = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", text).replace("o'clock", "oclock")
    text = re.sub(r"(?<=\d)\.(?=\d\d\b)", ":", text)  # Whisper writes 10.30
    text = re.sub(r"(?<=\d)(am|pm)\b", r" \1", text)
    # Every sign but digits, letters, vowel marks, ':' and '-' becomes a space.
    text = re.sub(r"[^\w\u0900-\u0963:-]", " ", text).replace("।", " ")
    # Hindi fractions come before the hour: साढ़े दस is half past ten.
    hours = "|".join(sorted([*map(re.escape, _HINDI_NUMBERS), r"\d{1,2}"], key=len, reverse=True))

    def hour(word: str) -> int:
        return _HINDI_NUMBERS.get(word) or int(word)

    for words, minutes in (("साढ़े|साढ़े|sadhe|saadhe", 30), ("सवा|sava|sawa", 15), ("पौने|paune", -15)):
        text = re.sub(
            rf"(?:{words})\s+({hours})(?!\w)",
            lambda m, by=minutes: "{}:{:02}".format(*divmod(hour(m[1]) * 60 + by, 60)),  # type: ignore[misc]
            text,
        )
    text = re.sub(r"डेढ़|डेढ़|dedh", "1:30", text)
    text = re.sub(r"ढाई|dhai", "2:30", text)
    translated: list[str] = []
    for word in text.split():
        number = _HINDI_NUMBERS.get(word)
        translated.append(str(number) if number else NUMBERS.get(word, _HINDI.get(word, word)))
    text = " ".join(filter(None, translated))
    # Hindi puts "after" and "before" behind the time.
    text = re.sub(rf"{_T} (?:ke )?(?:बाद|baad)", r"after \1:\2 \3", text)
    text = re.sub(rf"{_T} (?:से|se) (?:पहले|pehle)", r"before \1:\2 \3", text)
    text = re.sub(rf"{_T} (?:से|se) {_T}(?: (?:तक|tak))?", r"between \1:\2 \3 and \4:\5 \6", text)
    text = re.sub(r":(?= )", "", text)
    text = re.sub(r"half past (\d{1,2})", r"\1:30", text)
    text = re.sub(r"quarter past (\d{1,2})", r"\1:15", text)
    text = re.sub(r"quarter to (\d{1,2})", lambda m: f"{(int(m[1]) - 2) % 12 + 1}:45", text)
    text = re.sub(r"\b(?:noon|midday)\b", "12 pm", text)
    text = re.sub(r"\btonight\b", "today evening", text)
    return re.sub(r"\bafter (?:work|office)\b", "evening", re.sub(r"\s+", " ", text)).strip()


class _Phrase:
    def __init__(self, text: str) -> None:
        self.text = text

    def take(self, pattern: str) -> re.Match[str] | None:
        found = re.search(rf"(?<!\S)(?:{pattern})(?!\S)", self.text)
        if found:
            self.text = f"{self.text[: found.start()]} {self.text[found.end() :]}"
            self.text = " ".join(self.text.split())
        return found

    def leftover(self) -> list[str]:
        return [word for word in self.text.split() if word not in FILLER]


def _date(day: int, month: int, year: int | None, today: date) -> date:
    try:
        found = date(year or today.year, month, day)
        return found if year or found >= today else date(today.year + 1, month, day)
    except ValueError as error:
        raise NotUnderstoodError(f"there is no day {day} in month {month}") from error


def _find_day(phrase: _Phrase, today: date) -> tuple[date, date, date | None]:
    """First day, last day, and a nearer day the caller may have meant."""
    monday = today - timedelta(days=today.weekday())
    week = timedelta(days=7)

    def only(day: date) -> tuple[date, date, None]:
        return day, day, None

    if phrase.take("day after tomorrow"):
        return only(today + timedelta(days=2))
    if phrase.take("tomorrow"):
        return only(today + timedelta(days=1))
    if phrase.take("today"):
        return only(today)
    if m := phrase.take(r"(\d{4})-(\d{2})-(\d{2})"):
        return only(_date(int(m[3]), int(m[2]), int(m[1]), today))
    weekday = phrase.take(rf"({_DAY}) (?=(?:the )?\d{{1,2}}(?:st|nd|rd|th)? (?:of )?(?:{_MONTH}))")
    for pattern, day, month in (
        (rf"(?:the )?(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({_MONTH})(?: (\d{{4}}))?", 1, 2),
        (rf"({_MONTH}) (?:the )?(\d{{1,2}})(?:st|nd|rd|th)?(?: (\d{{4}}))?", 2, 1),
    ):
        if m := phrase.take(pattern):
            found = _date(int(m[day]), MONTHS.index(m[month]) + 1, int(m[3] or 0) or None, today)
            named = weekday or phrase.take(rf"({_DAY})")
            if named and DAYS[found.weekday()] != named[1]:
                raise NotUnderstoodError(f"{found:%d %B %Y} is not a {named[1]}")
            return only(found)
    if m := phrase.take(r"the (\d{1,2})(?:st|nd|rd|th)"):
        first = today.replace(day=1)
        for _ in range(3):
            if int(m[1]) >= (today.day if first.month == today.month else 1):
                try:
                    return only(first.replace(day=int(m[1])))
                except ValueError:
                    pass  # this month is too short; try the next
            first = (first + timedelta(days=32)).replace(day=1)
        raise NotUnderstoodError(f"no month has a day {m[1]}")
    if m := phrase.take(r"in (\d{1,2}|a) (day|week)s?"):
        count = 1 if m[1] == "a" else int(m[1])
        return only(today + (week if m[2] == "week" else timedelta(days=1)) * count)
    if m := phrase.take(rf"({_DAY}) after next"):
        return only(monday + 2 * week + timedelta(days=DAYS.index(m[1])))
    if m := phrase.take(rf"next week (?:on )?({_DAY})|({_DAY}) (?:of )?next week"):
        return only(monday + week + timedelta(days=DAYS.index(m[1] or m[2])))
    if m := phrase.take(rf"next ({_DAY})"):
        friday = monday + week + timedelta(days=DAYS.index(m[1]))  # or whichever day it is
        return friday, friday, friday - week if friday - week > today else None
    if m := phrase.take(rf"(this|coming)? ?({_DAY})"):
        ahead = (DAYS.index(m[2]) - today.weekday()) % 7
        return only(today + timedelta(days=ahead if ahead or m[1] == "this" else 7))
    if m := phrase.take("(this|next)? ?weekend"):
        saturday = monday + timedelta(days=5) + (week if m[1] == "next" else timedelta(0))
        return max(saturday, today), saturday + timedelta(days=1), None
    if phrase.take("next week"):
        return monday + week, monday + week + timedelta(days=6), None
    if phrase.take("this week"):
        return today, monday + timedelta(days=6), None
    phrase.take("(?:as )?soon(?:est)?(?: as possible)?|earliest|first available|next available")
    return today, today + timedelta(days=13), None


def _clock(hour: str, minute: str | None, half: str | None, part: str | None) -> time:
    h, m = int(hour), int(minute or 0)
    if part == "morning" and h > 12:
        raise NotUnderstoodError(f"{h} is not in the morning")
    if half in {"am", "pm"} or (part and h <= 12):
        late = half == "pm" or (half != "am" and part != "morning")
        if not 1 <= h <= 12:
            raise NotUnderstoodError(f"{h} {half or part} is not a time")
        h = h % 12 + (12 if late else 0)
    elif 1 <= h <= 7:
        h += 12
    if h > 23:
        raise NotUnderstoodError(f"{h} is not an hour")
    return time(h, m)


def _shift(moment: time, minutes: int) -> time:
    total = min(max(moment.hour * 60 + moment.minute + minutes, 0), 23 * 60 + 59)
    return time(*divmod(total, 60))


def _find_time(phrase: _Phrase) -> tuple[time, time, time | None]:
    found = phrase.take("|".join(PARTS))
    part = found[0] if found else None
    if m := phrase.take(rf"(?:between|from) {_T} (?:and|to|until|till) {_T}"):
        starts, ends = _clock(m[1], m[2], m[3] or m[6], part), _clock(m[4], m[5], m[6], part)
        if starts >= ends:
            raise NotUnderstoodError("the times are in the wrong order")
        return starts, ends, None
    if m := phrase.take(rf"(?:after|from) {_T}"):
        return _clock(m[1], m[2], m[3], part), END_OF_DAY, None
    if m := phrase.take(rf"(?:before|by|until) {_T}"):
        return time(0), _clock(m[1], m[2], m[3], part), None
    if m := phrase.take(rf"(?:around|about) {_T}"):
        middle = _clock(m[1], m[2], m[3], part)
        return _shift(middle, -60), _shift(middle, 60), None
    if m := phrase.take(rf"(?:at )?{_T}"):
        exact = _clock(m[1], m[2], m[3], part)
        return exact, _shift(exact, 1), exact
    starts, ends = PARTS[part] if part else (time(0), END_OF_DAY)
    return starts, ends, None


def read(phrase: str, today: date) -> Reading:
    """What the phrase means to someone standing in the business today."""
    rest = _Phrase(_normalise(phrase))
    if not rest.text:
        raise NotUnderstoodError("no time was given")
    first, last, other = _find_day(rest, today)
    starts, ends, exact = _find_time(rest)
    if left := rest.leftover():
        raise NotUnderstoodError(f"not understood: {' '.join(left)}")
    return Reading(first, last, starts, ends, exact, other)
