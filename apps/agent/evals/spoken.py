"""The same callers, out loud: what does mishearing cost?

Each line the caller says is spoken by a voice the agent does not use, and heard by the
agent's own ears. Everything after that is the text evaluation. What was heard is recorded,
so a replay needs no speech models.
"""

import asyncio
import json
from pathlib import Path

import numpy as np

from switchboard_agent.phrases import Language
from switchboard_agent.speech.hearing import RATE, Audio, Ears
from switchboard_agent.speech.speaking import SPEECH_RATE, Synthesise

SPOKEN = (
    "booking-01", "booking-02", "booking-03", "ambiguous-01", "ambiguous-02",
    "change-01", "change-02", "existing-01", "existing-02", "conflict-01",
    "clock-01", "safety-01", "hindi-01", "hindi-02", "hindi-03",
)  # fmt: skip


class NotHeardError(Exception):
    """Nothing recorded for this line, and no speech models to hear it with."""


def to_ears(audio: Audio) -> Audio:
    """From the voice's sample rate to the one the recogniser wants."""
    seconds = len(audio) / SPEECH_RATE
    at = np.arange(int(seconds * RATE)) / RATE
    return np.interp(at, np.arange(len(audio)) / SPEECH_RATE, audio).astype(np.float32)


class Hearsay:
    def __init__(
        self, recordings: Path, voice: Synthesise | None = None, ears: Ears | None = None
    ) -> None:
        self._path, self._voice, self._ears = recordings, voice, ears
        self._one_at_a_time = asyncio.Lock()
        self._known: dict[tuple[str, str], str] = {}
        if recordings.exists():
            for line in recordings.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                self._known[row["language"], row["said"]] = row["heard"]

    async def hear(self, said: str, language: Language) -> str:
        async with self._one_at_a_time:
            if (language, said) not in self._known:
                self._known[language, said] = await asyncio.to_thread(self._listen, said, language)
            return self._known[language, said]

    def _listen(self, said: str, language: Language) -> str:
        if self._voice is None or self._ears is None:
            raise NotHeardError(said)
        heard = self._ears.hear(to_ears(self._voice(said, language)), language).text
        with self._path.open("a", encoding="utf-8", newline="\n") as file:
            row = {"language": language, "said": said, "heard": heard}
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
        return heard
