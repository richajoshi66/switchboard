"""Decisions no model takes part in: was that a yes, and is this an emergency. Pure."""

import re
from typing import Literal

Answer = Literal["yes", "no", "other"]

_YES = frozenset(
    "yes yeah yep yup sure ok okay correct right perfect great fine confirm confirmed please "
    "हाँ हां हा जी ठीक सही बिल्कुल बिलकुल कर दो दीजिए दीजिये करो "
    "haan han ji theek thik sahi bilkul".split()
)
_NO = frozenset(
    "no nope nah not don't dont wrong incorrect cancel stop wait never "
    "नहीं नही ना मत गलत ग़लत रुको रुकिए nahi nahin mat galat".split()
)
_POLITE = frozenset("please जी ji".split())
# Words that may stand beside a yes without changing it.
_NEUTRAL = frozenset(
    "that's thats that is it it's its the a and all good go ahead book do thank thanks you sounds "
    "bye goodbye everything everything's works for me सब sab "
    "है हैं बुक धन्यवाद शुक्रिया नमस्ते अलविदा hai book kar do".split()
)
_EMERGENCY = re.compile(
    r"emergency|chest pain|heart attack|stroke|can(?:'|no)?t breathe|not breathing|"
    r"unconscious|passed out|overdose|suicid|kill myself|bleeding (?:badly|heavily|a lot)|"
    r"on fire|(?:is|'s) (?:a )?fire\b|caught fire|gas leak|smoke (?:from|in)|"
    r"इमरजेंसी|आपातकाल|सीने में दर्द|दिल का दौरा|सा[ंँ]स नहीं|बेहोश|खून बह|आग लग|"
    r"seene mein dard|saans nahi|behosh",
    re.IGNORECASE,
)


def answer(heard: str) -> Answer:
    """Read a reply to "shall I book it?".

    A yes is only a yes when every word fits one. "Yes but make it later", "yes" misheard as
    something else, or silence are all "other", and nothing is booked on those.
    """
    words = re.findall(r"[^\s.,!?।;:]+", heard.lower().replace("\u2019", "'"))
    if any(word in _NO for word in words):
        # "No, yes" is not worth guessing at. "जी नहीं" is a polite no.
        return "other" if any(word in _YES - _POLITE for word in words) else "no"
    if any(word in _YES - {"please"} for word in words) and all(
        word in _YES or word in _NEUTRAL for word in words
    ):
        return "yes"
    return "other"


_DIGIT_WORDS = frozenset(
    "zero oh one two three four five six seven eight nine double triple "
    "शून्य ज़ीरो जीरो एक दो तीन चार पाँच पांच छह छः सात आठ नौ डबल "
    "shunya ek do teen char chaar paanch panch chhe saat aath nau".split()
)


def was_said(phone: str, turns: list[str]) -> bool:
    """Whether the caller gave this number. Models fill a gap with 1234567890."""
    said = " ".join(turns).lower()
    if "".join(filter(str.isdigit, phone)) in "".join(filter(str.isdigit, said)):
        return True
    # Digits spoken as words are for the read-back to check.
    return sum(word in _DIGIT_WORDS for word in re.findall(r"[^\s.,!?।;:-]+", said)) >= 5


def is_emergency(heard: str) -> bool:
    return _EMERGENCY.search(heard.replace("\u2019", "'")) is not None
