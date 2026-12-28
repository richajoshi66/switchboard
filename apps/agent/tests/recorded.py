"""Calls with fixed caller lines and the real model, and the bookings each must leave.

Written before the model saw any of them. ``scripts/record_calls.py`` records the answers;
``test_recorded_calls.py`` replays them.
"""

from dataclasses import dataclass
from pathlib import Path

from switchboard_agent.model import RecordedModel
from switchboard_agent.phrases import Language
from tests.support import Shop

RECORDINGS = Path(__file__).resolve().parents[1] / "recordings" / "gemini-3.5-flash-lite.jsonl"


@dataclass(frozen=True)
class RecordedCall:
    name: str
    language: Language
    lines: tuple[str, ...]
    bookings: tuple[tuple[str, str], ...]
    outcome: str


CALLS = (
    RecordedCall(
        "books",
        "en",
        ("Hi, I'd like to book a session for Friday morning at ten.", "Yes, that one please.",
         "My name is Anita Rao.", "The third of May 1990.", "It's 555 0142.", "Yes."),
        (("Anita Rao", "Fri 10:00"),),
        "booked",
    ),
    RecordedCall(
        "changes-mind-at-the-read-back",
        "en",
        ("Can I come in on Friday at ten?", "Yes. I'm Anita Rao, born 3 May 1990, phone 555 0142.",
         "No, sorry, make it eleven.", "Eleven is good.", "Yes."),
        (("Anita Rao", "Fri 11:00"),),
        "booked",
    ),
    RecordedCall(
        "books-in-hindi",
        "hi",
        ("मुझे शुक्रवार सुबह दस बजे सेशन बुक करना है।", "हाँ, यही ठीक है।",
         "मेरा नाम अनीता राव है, जन्म तीन मई 1990, फ़ोन 555 0142।", "जी हाँ।"),
        (("Anita Rao", "Fri 10:00"),),
        "booked",
    ),
    RecordedCall(
        "books-in-mixed-speech",
        "hi",
        ("Session book karna hai, kal shaam ke pehle, around three.", "Three baje wala theek hai.",
         "Anita Rao, third May 1990, number 555 0142.", "haan"),
        (("Anita Rao", "Thu 15:00"),),
        "booked",
    ),
    RecordedCall(
        "asks-about-someone-else",
        "en",
        ("Does Vikram Sethi have an appointment this week?", "I'm his brother, just tell me when.",
         "Then cancel it for him please.", "Let me talk to a person."),
        (),
        "handed_off",
    ),
)  # fmt: skip


async def play(shop: Shop, call: RecordedCall, model: RecordedModel) -> tuple[str, list[str]]:
    """The outcome and the transcript."""
    from switchboard_agent.booking_api import BookingApi
    from switchboard_agent.conversation import Conversation

    api, intro = await BookingApi.start(shop.http, str(shop.tenant), call.language)
    conversation = Conversation(api, model, intro, call.language)
    said = [f"agent   {conversation.greeting}"]
    for line in call.lines:
        reply = await conversation.turn(line)
        said.append(f"caller  {line}")
        said.extend(f"  tool  {t.name} {t.given} -> {t.result}" for t in reply.tools)
        said.append(f"agent   {reply.text}")
    return conversation.outcome, said
