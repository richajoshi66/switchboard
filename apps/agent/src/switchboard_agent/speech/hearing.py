"""Speech to text with Whisper, without paying for silence.

Whisper is built for 30-second windows, and faster-whisper pads every utterance to
that length. A caller's turn lasts a few seconds, so most of the work is encoding
silence. This encodes the turn plus a little silence, never less than
``SHORT_WINDOW``, and hears it again on the full window if the result looped.
See docs/adr/0005.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from switchboard_agent.speech.text import looks_looped

Language = Literal["en", "hi"]
Audio = NDArray[np.float32]
# Audio, language and window length in seconds, to text.
Recognise = Callable[[Audio, Language, float], str]

RATE = 16_000
SHORT_WINDOW = 7.0
FULL_WINDOW = 30.0
TRAILING_SILENCE = 1.0


@dataclass(frozen=True)
class Heard:
    text: str
    retried: bool


class Ears:
    def __init__(self, recognise: Recognise) -> None:
        self._recognise = recognise

    def hear(self, audio: Audio, language: Language) -> Heard:
        """Transcribe one turn of 16 kHz mono audio."""
        seconds = len(audio) / RATE
        window = min(max(seconds + TRAILING_SILENCE, SHORT_WINDOW), FULL_WINDOW)
        text = self._recognise(audio, language, window)
        if not looks_looped(text, seconds):
            return Heard(text, retried=False)
        text = self._recognise(audio, language, FULL_WINDOW)
        # Still looping: say nothing was heard, so the agent asks again.
        return Heard("" if looks_looped(text, seconds) else text, retried=True)


def whisper(folder: Path, threads: int = 4) -> Recognise:  # pragma: no cover - needs the model
    """The real recogniser. Imported late: the libraries are an optional group."""
    import ctranslate2
    from faster_whisper import WhisperModel
    from faster_whisper.tokenizer import Tokenizer

    model: Any = WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=threads)
    tokenizers: dict[Language, Any] = {
        language: Tokenizer(model.hf_tokenizer, True, task="transcribe", language=language)
        for language in ("en", "hi")
    }

    def recognise(audio: Audio, language: Language, window: float) -> str:
        tokenizer = tokenizers[language]
        frames = round(window * 50) * 2  # 100 a second, and the encoder wants an even number
        padded = np.pad(audio, (0, max(0, frames * 160 - len(audio))))
        features = model.feature_extractor(padded)[None, :, :frames]
        encoded = model.model.encode(
            ctranslate2.StorageView.from_array(np.ascontiguousarray(features, np.float32)),
            to_cpu=True,
        )
        prompt = [*tokenizer.sot_sequence, tokenizer.no_timestamps]
        [result] = model.model.generate(encoded, [prompt], beam_size=1, max_length=200)
        return str(tokenizer.decode(result.sequences_ids[0])).strip()

    return recognise
