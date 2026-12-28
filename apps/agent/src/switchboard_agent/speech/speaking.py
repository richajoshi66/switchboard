"""Text to speech with Kokoro, clause by clause, so the caller hears the first sooner."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from switchboard_agent.speech.hearing import Audio, Language
from switchboard_agent.speech.text import clauses

# Text and language, to mono audio at SPEECH_RATE.
Synthesise = Callable[[str, Language], Audio]
SPEECH_RATE = 24_000
VOICES: dict[Language, tuple[str, str]] = {"en": ("af_heart", "en-us"), "hi": ("hf_alpha", "hi")}


class Mouth:
    def __init__(self, synthesise: Synthesise) -> None:
        self._synthesise = synthesise

    def say(self, reply: str, language: Language) -> Iterator[Audio]:
        """Audio for each clause as it is ready. Stop iterating to stop the work."""
        for clause in clauses(reply):
            yield self._synthesise(clause, language)


def kokoro(folder: Path, threads: int = 4) -> Synthesise:  # pragma: no cover - needs the model
    """The real voice. Imported late: the libraries are an optional group."""
    import onnxruntime
    from kokoro_onnx import Kokoro

    # By default ONNX Runtime uses every core and lets idle threads spin. On a laptop
    # chip with two kinds of core that made the same clause take 1.0 s or 2.4 s.
    options: Any = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = onnxruntime.InferenceSession(
        str(folder / "kokoro-v1.0.int8.onnx"), options, providers=["CPUExecutionProvider"]
    )
    model: Any = Kokoro.from_session(session, str(folder / "voices-v1.0.bin"))

    def synthesise(text: str, language: Language) -> Audio:
        voice, code = VOICES[language]
        samples, rate = model.create(text, voice=voice, lang=code)
        if rate != SPEECH_RATE:
            raise RuntimeError(f"expected {SPEECH_RATE} Hz, got {rate}")
        return np.asarray(samples, dtype=np.float32)

    return synthesise
