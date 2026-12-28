import numpy as np
import pytest

from switchboard_agent.phrases import openings
from switchboard_agent.speech.hearing import FULL_WINDOW, RATE, Audio, Ears, Language
from switchboard_agent.speech.speaking import Mouth
from switchboard_agent.speech.text import clauses, looks_looped


@pytest.mark.parametrize(
    ("transcript", "seconds"),
    [
        ("yes " * 40, 1.0),
        ("2. " * 25, 1.0),
        ("I'd like Friday afternoon. I'd like Friday afternoon.", 3.0),
        ("अगली मंगलवार को 4 बजे अगली मंगलवार को 4 बजे", 2.5),
        ("no no no no no no", 2.0),
    ],
)
def test_a_looped_transcript_is_spotted(transcript: str, seconds: float) -> None:
    assert looks_looped(transcript, seconds)


@pytest.mark.parametrize(
    ("transcript", "seconds"),
    [
        ("", 1.0),
        ("Yes.", 0.4),
        ("No, no, no, not Tuesday.", 1.5),
        ("My name is Anita Rao and my number is five five five zero one four two.", 5.0),
        ("शनिवार को नौ बजे या साढ़े दस बजे का समय खाली है क्या?", 4.5),
    ],
)
def test_ordinary_speech_is_not(transcript: str, seconds: float) -> None:
    assert not looks_looped(transcript, seconds)


class Script:
    """A recogniser that answers from a list and remembers the windows it was given."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.windows: list[float] = []

    def __call__(self, audio: Audio, language: Language, window: float) -> str:  # noqa: ARG002
        self.windows.append(window)
        return self.answers.pop(0)


def silence(seconds: float) -> Audio:
    return np.zeros(round(seconds * RATE), dtype=np.float32)


@pytest.mark.parametrize(("seconds", "window"), [(1, 7), (9, 10), (45, 30)])
def test_the_window_follows_the_turn(seconds: float, window: float) -> None:
    script = Script("Yes.")

    assert Ears(script).hear(silence(seconds), "en").text == "Yes."
    assert script.windows == [window]


def test_a_loop_is_heard_again_on_the_full_window() -> None:
    script = Script("yes " * 40, "Yes.")
    heard = Ears(script).hear(silence(1), "en")

    assert (heard.text, heard.retried) == ("Yes.", True)
    assert script.windows[-1] == FULL_WINDOW


def test_a_loop_that_stays_is_reported_as_nothing_heard() -> None:
    assert Ears(Script("yes " * 40, "yes " * 40)).hear(silence(1), "en").text == ""


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("Sure, one moment.", ["Sure, one moment."]),
        (
            "I have nine on Saturday, or ten thirty. Which suits you?",
            ["I have nine on Saturday,", "or ten thirty.", "Which suits you?"],
        ),
        ("शनिवार को नौ बजे है। ठीक रहेगा?", ["शनिवार को नौ बजे है।", "ठीक रहेगा?"]),
        ("That is booked. Bye!", ["That is booked. Bye!"]),
        ("It costs 1,200 today", ["It costs 1,200 today"]),
        ("  ", []),
    ],
)
def test_a_reply_is_cut_into_clauses(reply: str, expected: list[str]) -> None:
    assert clauses(reply) == expected


def test_stopping_the_mouth_stops_the_work() -> None:
    made: list[str] = []

    def synthesise(text: str, language: Language) -> Audio:  # noqa: ARG001
        made.append(text)
        return silence(1)

    speech = Mouth(synthesise).say("You are booked for Friday. See you at nine then.", "en")
    next(speech)

    assert made == ["You are booked for Friday."]


def test_words_said_in_every_call_are_made_once() -> None:
    made: list[str] = []

    def synthesise(text: str, _language: Language) -> Audio:
        made.append(text)
        return np.full(1, len(made), np.float32)

    mouth = Mouth(synthesise)
    mouth.learn(openings("en"), "en")
    assert "Let me read that back." in made
    assert not any("{" in text for text in made)
    learned = len(made)
    spoken = list(mouth.say("Let me read that back. Session, Friday at ten.", "en"))
    assert made[learned:] == ["Session, Friday at ten."]
    assert spoken[0][0] == made.index("Let me read that back.") + 1
    list(mouth.say("Let me read that back.", "hi"))
    assert made[-1] == "Let me read that back."  # an English voice does not answer in Hindi
