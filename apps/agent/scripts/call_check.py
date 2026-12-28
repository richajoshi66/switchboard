"""Phone the front desk with a synthetic caller, over real audio, and time the answers.

    uv run --group speech python scripts/call_check.py --env-file PATH [names...]

The caller is Kokoro's voice in a LiveKit room. It speaks each line, waits for the agent to
answer and fall silent, and speaks the next. A line that starts with "!" is spoken over the
agent instead. The wait is measured at the caller's end: from
the last word to the first sound of the answer. Uses about 7 live model calls per phone call.
Writes ``results/calls.json``, and the calls themselves, with sound, for the web app.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / "api/scripts")]

import av
import dev_db
import httpx2
import numpy as np
from livekit import rtc
from sqlalchemy import text
from switchboard.demo import STUDIO

from scripts.demo import running
from switchboard_agent.limits import Limits
from switchboard_agent.phrases import say_date
from switchboard_agent.speech.hearing import Audio, Language
from switchboard_agent.speech.speaking import SPEECH_RATE

LOUD = 0.01  # root mean square; synthetic silence is exactly zero
DATABASE = "switchboard_call_check"  # made new for each run, so every slot is free
QUIET_FOR = 2.0  # longer than the gap between two clauses
# "Next Tuesday" can mean two days, so the caller is asked, and gives the date.
CALLS: dict[str, tuple[Language, int, list[str]]] = {
    "books-en": ("en", 1, [
        "Hi, I'd like to book a follow-up session for next Tuesday at ten.",
        "{date}, please.", "My name is Anita Rao.", "The third of May, nineteen ninety.",
        "My number is five five five, zero one four two.", "Yes.",
    ]),
    "interrupts-en": ("en", 2, [
        "Can I get a follow-up session next Wednesday at eleven?", "{date}, please.",
        "I'm Anita Rao, born on the third of May nineteen ninety, "
        "phone five five five, zero one four two.",
        "!Yes.", "Yes.",
    ]),
    "books-hi": ("hi", 3, [
        "मुझे अगले गुरुवार सुबह दस बजे फ़ॉलो-अप सेशन बुक करना है।", "{date}।",
        "मेरा नाम अनीता राव है।", "तीन मई उन्नीस सौ नब्बे।", "पाँच पाँच पाँच, शून्य एक चार दो।", "जी हाँ।",
    ]),
}  # fmt: skip


REPLAYS = ROOT.parent / "web/public/replays"
UNLIMITED = Limits(call_seconds=600, calls_per_visitor=1000, minutes_a_day=1000)
TITLES = {
    "books-en": ("A booking in English", "A caller books a follow-up session."),
    "interrupts-en": (
        "A yes that comes too early",
        "The caller says yes over the read-back. It is repeated, and nothing is booked until then.",
    ),
    "books-hi": (
        "A booking in Hindi",
        "Recognition is weak in Hindi. Compare what the caller says with what was heard.",
    ),
}


@dataclass
class Tape:
    """Both sides of a call, each sound at the moment it was heard."""

    began: float = field(default_factory=time.perf_counter)
    pieces: list[tuple[float, Audio]] = field(default_factory=list)

    def add(self, audio: Audio) -> None:
        self.pieces.append((time.perf_counter() - self.began, audio))

    def write(self, path: Path) -> None:
        length = max(at + len(audio) / SPEECH_RATE for at, audio in self.pieces)
        mixed = np.zeros(int((length + 0.5) * SPEECH_RATE), np.float32)
        ends = 0
        for at, audio in self.pieces:
            # Pieces that follow at once are joined, so timer jitter does not crackle.
            start = int(at * SPEECH_RATE)
            start = ends if 0 <= start - ends < SPEECH_RATE // 10 or start < ends else start
            if start + len(audio) > len(mixed):
                mixed = np.pad(mixed, (0, start + len(audio) - len(mixed)))
            mixed[start : start + len(audio)] += audio
            ends = start + len(audio)
        with av.open(str(path), "w", format="ogg") as file:
            stream = file.add_stream("libopus", rate=48_000, layout="mono", bit_rate=24_000)
            samples = (np.clip(mixed, -1, 1) * 32767).astype(np.int16)[None, :]
            frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
            frame.sample_rate = SPEECH_RATE
            for packet in [*stream.encode(frame), *stream.encode(None)]:
                file.mux(packet)


@dataclass
class Listener:
    """What the caller hears, and what their page shows."""

    tape: Tape = field(default_factory=Tape)
    first_at: float = 0.0
    answers: int = 0
    loud_at: float = 0.0
    first_loud: asyncio.Event = field(default_factory=asyncio.Event)
    events: list[dict[str, Any]] = field(default_factory=list)
    gone: asyncio.Event = field(default_factory=asyncio.Event)

    async def listen(self, track: rtc.Track) -> None:
        async for event in rtc.AudioStream(track, sample_rate=SPEECH_RATE, num_channels=1):
            samples = np.frombuffer(event.frame.data, np.int16) / 32768
            if np.sqrt(np.mean(samples**2)) > LOUD:
                self.tape.add(samples.astype(np.float32))
                self.loud_at = time.perf_counter()
                if not self.first_loud.is_set():
                    self.first_at = self.loud_at
                    self.first_loud.set()

    def note(self, event: dict[str, Any]) -> None:
        self.answers += event["kind"] == "timing"
        self.events.append({**event, "at": round(time.perf_counter() - self.tape.began, 1)})

    async def answered(self, answers: int) -> None:
        """So many answers have begun. "One moment, please" is not an answer."""
        await asyncio.wait_for(self.first_loud.wait(), 30)
        async with asyncio.timeout(40):
            while self.answers < answers:  # noqa: ASYNC110
                await asyncio.sleep(0.05)

    async def quiet(self, answers: int) -> None:
        """So many answers have come, and the last has been spoken."""
        await self.answered(answers)
        await asyncio.sleep(1)  # its first sound, which may be a while after "one moment, please"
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
) -> tuple[list[int], Listener]:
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
    room.on("data_received", lambda packet: listener.note(json.loads(packet.data)))
    room.on("participant_disconnected", lambda _: listener.gone.set())
    await room.connect(line["url"], line["token"])
    source = rtc.AudioSource(SPEECH_RATE, 1, queue_size_ms=100)
    track = rtc.LocalAudioTrack.create_audio_track("microphone", source)
    options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
    await room.local_participant.publish_track(track, options)
    waits: list[int] = []
    try:
        for number, (audio, over_the_agent) in enumerate(lines):
            if over_the_agent:
                await listener.answered(number)
                await asyncio.sleep(1)  # into the read-back
            else:
                await listener.quiet(number)
            listener.first_loud.clear()
            listener.tape.add(audio)
            stopped = await speak(source, audio)
            if over_the_agent:
                await asyncio.sleep(1)
                listener.first_loud.clear()  # what was playing until now is the old answer
            await asyncio.wait_for(listener.first_loud.wait(), 40)
            if not over_the_agent:
                waits.append(round((listener.first_at - stopped) * 1000))
        await listener.quiet(len(lines))
    finally:
        await room.disconnect()
        for task in tasks:
            task.cancel()
    return waits, listener


def the_one_after(weekday: int, language: Language) -> str:
    today = datetime.now(ZoneInfo("America/New_York")).date()
    day = today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 8)
    return say_date(day, language).rsplit(" ", 1)[0]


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
    sounds: dict[str, dict[str, int]] = {}
    summary: dict[str, dict[str, int]] = {}
    replays: list[dict[str, Any]] = []
    async with running(args.env_file, DATABASE, UNLIMITED) as stack:
        for name in args.names or CALLS:
            language, weekday, script = CALLS[name]
            date = the_one_after(weekday, language)
            lines = [
                (
                    np.concatenate(
                        list(
                            stack.desk.mouth.say(
                                words.removeprefix("!").format(date=date), language
                            )
                        )
                    ),
                    words[0] == "!",
                )
                for words in script
            ]
            waits, listener = await phone(stack.address, language, lines)
            events = listener.events
            if stack.desk.calls:
                await asyncio.wait(stack.desk.calls)
            async with stack.engine.connect() as conn:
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
            listener.tape.write(REPLAYS / f"{name}.ogg")
            title, note = TITLES[name]
            shown = [{k: v for k, v in e.items() if k != "change"} for e in events]
            replays.append(
                {
                    "name": name,
                    "title": title,
                    "note": note,
                    "audio": f"{name}.ogg",
                    "events": shown,
                }
            )
            print(f"\n== {name}: {row}")
            for event in events:
                print("  ", {k: v for k, v in event.items() if k != "change"}, flush=True)
            print("   waits", waits)
    for language in ("en", "hi"):
        spoken = [row for row in results.values() if row["language"] == language]
        if spoken:
            first_sound = [wait for row in spoken for wait in row["waits_ms"]]
            answer = [stage["total_ms"] for row in spoken for stage in row["stages"]]
            sounds[language], summary[language] = spread(first_sound), spread(answer)
            print(language, sounds[language], summary[language])
    if not args.names:
        path = ROOT / "results/calls.json"
        path.write_text(
            json.dumps(
                {"wait_ms": sounds, "answer_ms": summary, "calls": results},
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            "utf-8",
            newline="\n",
        )
        page = json.dumps(replays, indent=1, ensure_ascii=False)
        (REPLAYS / "replays.json").write_text(page + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    asyncio.run(main())
