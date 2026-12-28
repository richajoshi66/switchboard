"""Measure local speech on this machine and write ``results/speech.json``.

    uv run --group speech python scripts/bench_speech.py

Kokoro says 20 short caller lines; Whisper hears each one through ``Ears`` and again
on the full 30-second window. Synthetic speech is cleaner than a phone call, so read
the word errors as a floor, not as the accuracy real callers will get.
"""

import json
import platform
import re
import statistics
import sys
import time
from pathlib import Path

import numpy as np

from switchboard_agent.speech.hearing import FULL_WINDOW, RATE, Audio, Ears, Language, whisper
from switchboard_agent.speech.speaking import SPEECH_RATE, Mouth, kokoro

ROOT = Path(__file__).resolve().parents[1]
CALLERS: dict[Language, list[str]] = {
    "en": [
        "Yes.", "No, thank you.", "Yes, that works for me.", "The second one.",
        "Next Tuesday after four.", "Can I speak to a person?",
        "I'd like to book an appointment for next Friday afternoon.",
        "My name is Anita Rao.", "Actually, can we make it Thursday instead?",
        "I need to cancel my appointment.",
    ],
    "hi": [
        "हाँ।", "जी नहीं।", "हाँ, यह ठीक है।", "दूसरा वाला।", "अगले मंगलवार को चार बजे के बाद।",
        "मुझे किसी से बात करनी है।", "मुझे अगले शुक्रवार दोपहर को अपॉइंटमेंट चाहिए।",
        "मेरा नाम अनीता राव है।", "क्या हम इसे गुरुवार को कर सकते हैं?",
        "मुझे अपना अपॉइंटमेंट रद्द करना है।",
    ],
}  # fmt: skip
REPLIES: dict[Language, str] = {
    "en": "I have nine on Saturday, or ten thirty. Which one suits you?",
    "hi": "शनिवार को नौ बजे का समय है, या साढ़े दस बजे। आपको कौन सा ठीक रहेगा?",
}


def words(text: str) -> list[str]:
    return re.sub(r"[^\w\s\u0900-\u097f]", "", text.lower()).split()


def word_errors(said: list[str], heard: list[str]) -> int:
    row = list(range(len(heard) + 1))
    for i, word in enumerate(said, 1):
        diagonal, row[0] = row[0], i
        for j, other in enumerate(heard, 1):
            diagonal, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, diagonal + (word != other))
    return row[-1]


def resample(samples: Audio) -> Audio:
    at = np.arange(0, len(samples), SPEECH_RATE / RATE)
    resampled: Audio = np.interp(at, np.arange(len(samples)), samples).astype(np.float32)
    return resampled


def spread(seconds: list[float]) -> dict[str, float]:
    return {"median": round(statistics.median(seconds), 2), "slowest": round(max(seconds), 2)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    synthesise = kokoro(ROOT / ".models/kokoro")
    recognise = whisper(ROOT / ".models/whisper-small")
    ears, mouth = Ears(recognise), Mouth(synthesise)
    synthesise("Warm up.", "en")
    result: dict[str, object] = {"machine": platform.processor(), "date": time.strftime("%Y-%m-%d")}
    for language, lines in CALLERS.items():
        short, full, retried, transcripts = [], [], 0, []
        errors = {"short": 0, "full": 0}
        for line in lines:
            audio = resample(synthesise(line, language))
            began = time.perf_counter()
            heard = ears.hear(audio, language)
            short.append(time.perf_counter() - began)
            began = time.perf_counter()
            on_full = recognise(audio, language, FULL_WINDOW)
            full.append(time.perf_counter() - began)
            retried += heard.retried
            errors["short"] += word_errors(words(line), words(heard.text))
            errors["full"] += word_errors(words(line), words(on_full))
            transcripts.append({"said": line, "heard": heard.text})
        first, whole = [], []
        for _ in range(3):
            began = time.perf_counter()
            for n, _audio in enumerate(mouth.say(REPLIES[language], language)):
                if n == 0:
                    first.append(time.perf_counter() - began)
            whole.append(time.perf_counter() - began)
        result[language] = {
            "hear_seconds": spread(short),
            "hear_seconds_full_window": spread(full),
            "heard_again_after_a_loop": retried,
            "words": sum(len(words(line)) for line in lines),
            "word_errors": errors["short"],
            "word_errors_full_window": errors["full"],
            "speak_seconds_to_first_clause": spread(first),
            "speak_seconds_whole_reply": spread(whole),
            "transcripts": transcripts,
        }
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    (ROOT / "results/speech.json").write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
