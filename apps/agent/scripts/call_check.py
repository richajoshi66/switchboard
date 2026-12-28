"""Phone the front desk with a synthetic caller, over real audio, and time the answers.

    uv run --group speech python scripts/call_check.py --env-file PATH [names...]

The caller is Kokoro's voice in a LiveKit room. It speaks each line, waits for the agent to
answer and fall silent, and speaks the next. A line that starts with "!" is spoken over the
agent instead. The wait is measured at the caller's end: from
the last word to the first sound of the answer. Uses about 7 live model calls per phone call.
Writes ``results/calls.json``.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / "api/scripts")]

import dev_db
import httpx2
import numpy as np
from livekit import rtc
from sqlalchemy import text
from switchboard.demo import STUDIO

from scripts.demo import running
from switchboard_agent.speech.hearing import Audio, Language
from switchboard_agent.speech.speaking import SPEECH_RATE

LOUD = 0.01  # root mean square; synthetic silence is exactly zero
DATABASE = "switchboard_call_check"  # made new for each run, so every slot is free
QUIET_FOR = 2.0  # longer than the gap between two clauses
CALLS: dict[str, tuple[Language, list[str]]] = {
    "books-en": ("en", [
        "Hi, I'd like to book a follow-up session for next Tuesday at ten.",
        "Yes, that one please.", "My name is Anita Rao.", "The third of May, nineteen ninety.",
        "My number is five five five, zero one four two.", "Yes.",
    ]),
    "interrupts-en": ("en", [
        "Can I get a follow-up session next Wednesday at eleven?", "Yes please.",
        "I'm Anita Rao, born on the third of May nineteen ninety, "
        "phone five five five, zero one four two.",
        "!Yes.", "Yes.",
    ]),
    "books-hi": ("hi", [
        "मुझे अगले गुरुवार सुबह दस बजे फ़ॉलो-अप सेशन बुक करना है।", "हाँ, यही ठीक है।",
        "मेरा नाम अनीता राव है।", "तीन मई उन्नीस सौ नब्बे।", "पाँच पाँच पाँच, शून्य एक चार दो।", "जी हाँ।",
    ]),
}  # fmt: skip


@dataclass
class Listener:
    """What the caller hears, and what their page shows."""

    first_at: float = 0.0
    loud_at: float = 0.0
    first_loud: asyncio.Event = field(default_factory=asyncio.Event)
    events: list[dict[str, Any]] = field(default_factory=list)
    gone: asyncio.Event = field(default_factory=asyncio.Event)

    async def listen(self, track: rtc.Track) -> None:
        async for event in rtc.AudioStream(track, sample_rate=SPEECH_RATE, num_channels=1):
            samples = np.frombuffer(event.frame.data, np.int16) / 32768
            if np.sqrt(np.mean(samples**2)) > LOUD:
                self.loud_at = time.perf_counter()
                if not self.first_loud.is_set():
                    self.first_at = self.loud_at
                    self.first_loud.set()

    async def quiet(self) -> None:
        await asyncio.wait_for(self.first_loud.wait(), 30)
        while time.perf_counter() - self.loud_at < QUIET_FOR and not self.gone.is_set():  # noqa: ASYNC110
            await asyncio.sleep(0.05)


async def speak(source: rtc.AudioSource, audio: Audio) -> float:
    """Play in real time, then silence as a microphone would. When the last word ended."""
    loud = np.flatnonzero(np.abs(audio) > LOUD)
    audio = audio[: loud[-1] + 1]
    step = SPEECH_RATE // 50
    padded = np.pad(audio, (0, -len(audio) % step))
    for start in range(0, len(padded), step):
        samples = (np.clip(padded[start : start + step], -1, 1) * 32767).astype(np.int16)
        await source.capture_frame(rtc.AudioFrame(samples.tobytes(), SPEECH_RATE, 1, step))
    await source.wait_for_playout()
    return time.perf_counter()


async def phone(
    address: str, language: Language, lines: list[tuple[Audio, bool]]
) -> tuple[list[int], list[dict[str, Any]]]:
    async with httpx2.AsyncClient() as http:
        body = {"business": str(STUDIO), "language": language}
        answer = await http.post(f"{address}/calls", json=body)
        answer.raise_for_status()
        line = answer.json()
    room, listener = rtc.Room(), Listener()
    tasks: set[asyncio.Task[None]] = set()
    room.on(
        "track_subscribed",
        lambda track, *_: tasks.add(asyncio.create_task(listener.listen(track))),
    )
    room.on("data_received", lambda packet: listener.events.append(json.loads(packet.data)))
    room.on("participant_disconnected", lambda _: listener.gone.set())
    await room.connect(line["url"], line["token"])
    source = rtc.AudioSource(SPEECH_RATE, 1, queue_size_ms=100)
    track = rtc.LocalAudioTrack.create_audio_track("microphone", source)
    options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
    await room.local_participant.publish_track(track, options)
    waits: list[int] = []
    try:
        for audio, over_the_agent in lines:
            if over_the_agent:
                await asyncio.sleep(1)  # the answer to the last line has just begun
            else:
                await listener.quiet()
            listener.first_loud.clear()
            stopped = await speak(source, audio)
            if over_the_agent:
                await asyncio.sleep(1)
                listener.first_loud.clear()  # what was playing until now is the old answer
            await asyncio.wait_for(listener.first_loud.wait(), 40)
            if not over_the_agent:
                waits.append(round((listener.first_at - stopped) * 1000))
        await listener.quiet()
    finally:
        await room.disconnect()
        for task in tasks:
            task.cancel()
    return waits, listener.events


def spread(values: list[int]) -> dict[str, int]:
    ordered = sorted(values)
    return {
        "p50": round(statistics.median(ordered)),
        "p95": ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))],
        "slowest": ordered[-1],
        "turns": len(ordered),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    await asyncio.to_thread(dev_db.start)
    for sql in (f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)", f"CREATE DATABASE {DATABASE}"):
        await asyncio.to_thread(dev_db._psql, sql)
    results: dict[str, Any] = {}
    summary: dict[str, dict[str, int]] = {}
    async with running(args.env_file, DATABASE) as (address, desk, engine):
        for name in args.names or CALLS:
            language, script = CALLS[name]
            lines = [
                (
                    np.concatenate(list(desk.mouth.say(words.removeprefix("!"), language))),
                    words[0] == "!",
                )
                for words in script
            ]
            waits, events = await phone(address, language, lines)
            if desk.call is not None:
                await desk.call
            async with engine.connect() as conn:
                found = await conn.execute(
                    text(
                        "SELECT c.outcome, a.status, cu.name, a.during::text FROM calls c "
                        "LEFT JOIN appointments a ON a.call_id = c.id "
                        "LEFT JOIN customers cu ON cu.id = a.customer_id "
                        "ORDER BY c.started_at DESC, a.created_at DESC LIMIT 1"
                    )
                )
                row = [str(value) for value in found.one()]
            stages = [event for event in events if event["kind"] == "timing"]
            results[name] = {
                "language": language,
                "ended": row,
                "waits_ms": waits,
                "stages": stages,
            }
            print(f"\n== {name}: {row}")
            for event in events:
                print("  ", {k: v for k, v in event.items() if k != "change"}, flush=True)
            print("   waits", waits)
    for language in ("en", "hi"):
        waits = [w for r in results.values() if r["language"] == language for w in r["waits_ms"]]
        if waits:
            summary[language] = spread(waits)
            print(language, summary[language])
    if not args.names:
        path = ROOT / "results/calls.json"
        path.write_text(
            json.dumps({"wait_ms": summary, "calls": results}, indent=2, ensure_ascii=False) + "\n",
            "utf-8",
            newline="\n",
        )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    asyncio.run(main())
