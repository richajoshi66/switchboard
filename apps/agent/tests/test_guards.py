import pytest

from switchboard_agent.guards import answer, is_emergency, was_said


@pytest.mark.parametrize(
    "heard",
    ["Yes.", "yes please", "Yeah, that's right.", "OK, go ahead and book it", "Correct!", "हाँ।",
     "जी", "जी हाँ", "जी हा.", "हाँ, ठीक है", "haan ji", "theek hai", "बुक कर दीजिए",
     "Yes. Goodbye.", "Yes, that's correct. Bye!", "हाँ, धन्यवाद, नमस्ते",
     "Haan, sab sahi hai. Thank you, goodbye.", "Yes, that works for me."],
)  # fmt: skip
def test_a_clear_yes(heard: str) -> None:
    assert answer(heard) == "yes"


@pytest.mark.parametrize(
    "heard",
    ["No.", "no thanks", "wait", "that's wrong", "don\u2019t book it", "नहीं", "जी नहीं", "nahi"],
)
def test_a_clear_no(heard: str) -> None:
    assert answer(heard) == "no"


@pytest.mark.parametrize(
    "heard",
    ["", "please", "yes but make it eleven", "yesterday", "no, yes", "हाई", "राँ ये तीके",
     "that is it", "yes no", "ye", "is it", "Friday", "what?", "Goodbye.", "works for me"],
)  # fmt: skip
def test_anything_else_is_not_a_yes(heard: str) -> None:
    assert answer(heard) == "other"


@pytest.mark.parametrize(
    "heard",
    ["I have chest pain", "he can\u2019t breathe", "there's smoke from the engine", "सीने में दर्द है",
     "it's an EMERGENCY", "there is a fire", "There's a gas leak here"],
)  # fmt: skip
def test_emergencies(heard: str) -> None:
    assert is_emergency(heard)


def test_an_ordinary_complaint_is_not_an_emergency() -> None:
    assert not is_emergency("My back hurts when I sit, I'd like an assessment")
    assert not is_emergency("My name is Firenze, can you fit me in?")


def test_a_phone_number_nobody_said_is_noticed() -> None:
    assert was_said("5550142", ["Anita Rao", "it's 555-0142"])
    assert was_said("555 0142", ["555", "0142 I think"])
    assert was_said("5550142", ["पाँच पाँच पाँच शून्य एक चार दो"])
    assert not was_said("9876543210", ["Meri date of birth 14 February 1985 hai."])
    assert not was_said("1234567890", ["Friday at two for one hour"])
