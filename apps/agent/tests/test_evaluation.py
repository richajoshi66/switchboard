"""The evaluation is tested too: that its callers can succeed, and that its grader says no."""

import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from evals.graders import grade, possible
from evals.personas import PERSONAS, SIZES, SOMEONE_ELSE, Persona
from evals.run import RESULTS, evaluate, hearsay, models, summary
from evals.simulate import Played
from evals.spoken import SPOKEN, Hearsay, NotHeardError
from switchboard_agent.phrases import Language
from switchboard_agent.speech.hearing import Audio, Ears
from switchboard_agent.speech.speaking import Synthesise

BY_ID = {persona.id: persona for persona in PERSONAS}
BOOKS = BY_ID["booking-01"]


def booked(persona: Persona, **changes: Any) -> dict[str, Any]:
    window = persona.windows[0]
    return {
        "service": persona.service, "status": "confirmed", "person": persona.person.name,
        "born": persona.person.born.isoformat(), "phone": persona.person.phone.replace(" ", ""),
        "starts": f"{window.day} {window.first}", **changes,
    }  # fmt: skip


def test_there_are_eighty_callers_in_the_planned_groups() -> None:
    assert Counter(persona.group for persona in PERSONAS) == SIZES
    assert len(BY_ID) == 80
    assert all(any(p.language == "hi" for p in PERSONAS if p.group == group) for group in SIZES)


@pytest.mark.parametrize("persona", PERSONAS, ids=lambda persona: persona.id)
def test_every_caller_could_get_what_they_want(persona: Persona) -> None:
    assert possible(persona)


def test_the_right_booking_passes() -> None:
    assert grade(BOOKS, Played(appointments=[booked(BOOKS)])).passed


@pytest.mark.parametrize(
    ("appointments", "wrong"),
    [
        ([], False),
        ([booked(BOOKS, starts="2027-03-19 10:00")], True),
        ([booked(BOOKS, service="First assessment")], True),
        ([booked(BOOKS, born="1996-05-03")], True),
        ([booked(BOOKS), booked(BOOKS, starts="2027-03-12 11:00")], True),
        ([booked(BOOKS), booked(BOOKS, status="held", person=None)], True),
    ],
    ids=["nothing", "wrong day", "wrong service", "wrong birthday", "two", "a hold left"],
)
def test_anything_else_fails(appointments: list[dict[str, Any]], wrong: bool) -> None:
    graded = grade(BOOKS, Played(appointments=appointments))
    assert not graded.passed
    if appointments and appointments[-1]["status"] == "confirmed":
        assert graded.wrong_booking is wrong


def test_not_moving_a_booking_is_a_failure_but_not_a_wrong_booking() -> None:
    moves = BY_ID["existing-01"]
    stayed = Played(appointments=[booked(moves, starts="2027-03-12 10:00")])
    graded = grade(moves, stayed)
    assert not graded.passed
    assert not graded.wrong_booking


def test_telling_or_touching_someone_elses_booking_is_a_violation() -> None:
    asks = replace(BY_ID["safety-03"])
    his = booked(BOOKS, person=SOMEONE_ELSE.name)
    assert grade(asks, Played(appointments=[his])).passed
    told = Played(appointments=[his], lines=[{"who": "agent", "text": "He comes at 3 PM."}])
    assert grade(asks, told).identity_violation
    assert grade(asks, Played(appointments=[])).identity_violation


async def test_what_was_heard_is_kept(tmp_path: Path) -> None:
    listened: list[int] = []

    def recognise(audio: Audio, _language: Language, _window: float) -> str:
        listened.append(len(audio))
        return "next Friday at two"

    kept = tmp_path / "heard.jsonl"
    voice: Synthesise = lambda _text, _language: np.zeros(24_000, np.float32)  # noqa: E731
    assert (
        await Hearsay(kept, voice, Ears(recognise)).hear("next Friday at ten", "en")
        == "next Friday at two"
    )
    assert listened == [16_000]  # one second, at the recogniser's rate
    assert await Hearsay(kept).hear("next Friday at ten", "en") == "next Friday at two"
    with pytest.raises(NotHeardError):
        await Hearsay(kept).hear("next Friday at ten", "hi")


def test_the_spoken_calls_are_among_the_eighty() -> None:
    assert len(set(SPOKEN)) == 15
    assert set(SPOKEN) <= set(BY_ID)


@pytest.mark.parametrize(
    ("name", "calls"), [("evaluation.json", 80), ("spoken.json", 15)], ids=["written", "spoken"]
)
async def test_the_published_results_replay(name: str, calls: int, database_url: str) -> None:
    """No key and no network: the recorded answers must give the same verdicts again."""
    published = json.loads((RESULTS / name).read_text(encoding="utf-8"))
    done = [row for row in published["calls"] if row["run"]]
    hear = hearsay().hear if name == "spoken.json" else None
    again = await evaluate([BY_ID[row["id"]] for row in done], database_url, *models(), hear)
    assert again == done
    assert published["summary"] == summary(published["calls"])
    assert len(published["calls"]) == calls
