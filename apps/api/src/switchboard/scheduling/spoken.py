"""How a time is said back to the caller. Built in code, so the words match the booking."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

Language = Literal["en", "hi"]
_HINDI_DAYS = ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार")
_HINDI_MONTHS = (
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
)  # fmt: skip


def spoken_day(day: date, language: Language) -> str:
    if language == "hi":
        return f"{_HINDI_DAYS[day.weekday()]}, {day.day} {_HINDI_MONTHS[day.month - 1]}"
    return f"{day:%A} {day.day} {day:%B}"


def spoken(moment: datetime, zone: ZoneInfo, language: Language) -> str:
    """For example "Saturday 13 March at 9:30 AM", or "शनिवार, 13 मार्च, सुबह 9:30 बजे"."""
    local = moment.astimezone(zone)
    hour = local.hour % 12 or 12
    clock = f"{hour}:{local.minute:02}" if local.minute else str(hour)
    if language == "hi":
        part = (
            "सुबह" if local.hour < 12 else "दोपहर" if local.hour < 16 else "शाम"
            if local.hour < 20 else "रात"
        )  # fmt: skip
        text = f"{spoken_day(local.date(), language)}, {part} {clock} बजे"
    else:
        text = f"{spoken_day(local.date(), language)} at {clock} {local:%p}"
    # In autumn an hour happens twice. Name the zone so the two are not confused.
    twin = any(
        (moment.astimezone(UTC) + timedelta(minutes=by)).astimezone(zone).replace(tzinfo=None)
        == local.replace(tzinfo=None)
        for by in (-60, -30, 30, 60)
    )
    return f"{text} ({local.tzname()})" if twin else text
