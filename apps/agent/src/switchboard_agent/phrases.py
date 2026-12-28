"""The sentences that must be exact. Code says these, not the model."""

import re
from datetime import date
from typing import Literal

Language = Literal["en", "hi"]
_HINDI_MONTHS = (
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
)  # fmt: skip

_TEXT: dict[str, dict[Language, str]] = {
    "greeting": {
        "en": "Hello, this is the automated front desk at {business}. How can I help?",
        "hi": "नमस्ते, यह {business} का ऑटोमेटेड फ्रंट डेस्क है। मैं आपकी क्या मदद कर सकती हूँ?",
    },
    "read_back_book": {
        "en": "Let me read that back. {service}, {when}, for {name}, born {born}, phone {phone}.",
        "hi": "मैं दोहराती हूँ। {service}, {when}, नाम {name}, जन्म {born}, फ़ोन {phone}।",
    },
    "ask_book": {
        "en": "Shall I book it? Please say yes or no.",
        "hi": "क्या मैं बुक कर दूँ? कृपया हाँ या नहीं कहिए।",
    },
    "read_back_move": {
        "en": "I would move your {service} from {old} to {when}.",
        "hi": "मैं आपका {service} {old} से बदलकर {when} कर दूँगी।",
    },
    "ask_move": {
        "en": "Shall I do that? Please say yes or no.",
        "hi": "क्या मैं कर दूँ? कृपया हाँ या नहीं कहिए।",
    },
    "read_back_cancel": {
        "en": "I would cancel your {service} on {old}.",
        "hi": "मैं आपका {service}, {old} वाला, रद्द कर दूँगी।",
    },
    "ask_cancel": {
        "en": "Shall I do that? Please say yes or no.",
        "hi": "क्या मैं कर दूँ? कृपया हाँ या नहीं कहिए।",
    },
    "done_book": {
        "en": "You are booked. {service}, {when}. Is there anything else?",
        "hi": "आपकी बुकिंग हो गई है। {service}, {when}। और कुछ?",
    },
    "done_move": {
        "en": "Done. Your {service} is now {when}. Is there anything else?",
        "hi": "हो गया। आपका {service} अब {when} है। और कुछ?",
    },
    "done_cancel": {
        "en": "Done. Your {service} on {old} is cancelled. Is there anything else?",
        "hi": "हो गया। आपका {service}, {old} वाला, रद्द हो गया है। और कुछ?",
    },
    "which_day": {
        "en": "There are two days you could mean: {one}, or {other}. Which date would you like?",
        "hi": "आप दो दिनों में से कोई एक कह रहे होंगे: {one}, या {other}। कौन सी तारीख़ चाहिए?",
    },
    "say_yes_or_no": {
        "en": "Sorry, I need a clear yes or no before I change anything. Shall I go ahead?",
        "hi": "माफ़ कीजिए, आगे बढ़ने से पहले मुझे साफ़ जवाब चाहिए। क्या मैं कर दूँ, हाँ या नहीं?",
    },
    "not_heard": {
        "en": "Sorry, I didn't catch that. Could you say it again?",
        "hi": "माफ़ कीजिए, मैं सुन नहीं पाई। क्या आप फिर से कहेंगे?",
    },
    "one_moment": {
        "en": "One moment, please.",
        "hi": "एक क्षण रुकिए।",
    },
    "times_up": {
        "en": "I am sorry, this is as long as a demo call can take. Goodbye.",
        "hi": "माफ़ कीजिए, डेमो कॉल का समय पूरा हो गया है। नमस्ते।",
    },
    "no_answer": {
        "en": "I can't hear you, so I will hang up now. Please call again any time.",
        "hi": "मुझे आपकी आवाज़ नहीं आ रही, इसलिए मैं फ़ोन रख रही हूँ। कृपया फिर से कॉल कीजिए।",
    },
    "emergency": {
        "en": "If anyone is in danger, please hang up and call the emergency services now. "
        "I am passing you to a person.",
        "hi": "अगर कोई ख़तरे में है, तो अभी फ़ोन रखकर आपातकालीन सेवा को कॉल कीजिए। "
        "मैं आपको किसी व्यक्ति से जोड़ रही हूँ।",
    },
    "handoff": {
        "en": "I am passing you to a person now. They will see what we talked about.",
        "hi": "मैं आपको अभी किसी व्यक्ति से जोड़ रही हूँ। उन्हें हमारी बातचीत दिखेगी।",
    },
}  # fmt: skip


def phrase(name: str, language: Language, /, **details: str) -> str:
    return _TEXT[name][language].format(**details)


def openings(language: Language) -> set[str]:
    """How the sentences above begin, up to the first detail: the same words in every call."""
    fixed = (texts[language].split("{")[0] for texts in _TEXT.values())
    return {found[0] for text in fixed if (found := re.match(r".*[.?:।]", text)) is not None}


def say_date(day: date, language: Language) -> str:
    month = _HINDI_MONTHS[day.month - 1] if language == "hi" else f"{day:%B}"
    return f"{day.day} {month} {day.year}"


def say_digits(phone: str) -> str:
    """One digit at a time, so a wrong one can be heard."""
    return " ".join(char for char in phone if char.isdigit())
