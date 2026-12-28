"""One phone call out loud: a ``Conversation`` with a voice, a clock and a log.

Knows nothing about LiveKit; ``room.py`` provides the line. The rule that matters here: a
caller can talk at any moment, so "yes" may arrive before the details were spoken, or after
the caller cut them off. Only details that played to the end can be agreed to. Cut-off
details are repeated, and the repeat cannot be interrupted.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any, Literal, Protocol

import httpx2

from switchboard_agent.booking_api import BookingApi, RefusedError
from switchboard_agent.conversation import Conversation, Reply
from switchboard_agent.phrases import Language, phrase
from switchboard_agent.speech.hearing import Audio
from switchboard_agent.speech.speaking import Mouth

log = logging.getLogger(__name__)
PATIENCE = 1.5  # seconds of silence before "one moment, please"
Kind = Literal["caller", "agent", "tool", "timing"]


class Line(Protocol):
    async def play(self, text: str, audio: AsyncIterator[Audio], *, interruptible: bool) -> bool:
        """Play it all. False if the caller cut it off."""
        ...

    async def stop(self) -> None:
        """Stop whatever is playing, interruptible or not."""
        ...

    async def show(self, event: dict[str, Any]) -> None:
        """Tell the caller's page what happened."""
        ...

    async def hang_up(self) -> None: ...


class PhoneCall:
    def __init__(
        self,
        api: BookingApi,
        conversation: Conversation,
        mouth: Mouth,
        line: Line,
        language: Language,
    ) -> None:
        self._api, self._conversation, self._mouth = api, conversation, mouth
        self._line, self._language = line, language
        self._one_at_a_time = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._log: asyncio.Queue[tuple[Kind, dict[str, Any]]] = asyncio.Queue()
        self._writer = asyncio.create_task(self._write_log())
        self._spoken_to = False
        self._silences = 0

    async def greet(self) -> None:
        await self._answer(Reply(self._conversation.greeting))

    async def heard(self, words: str, stopped_at: float | None = None, hearing_ms: int = 0) -> None:
        """The caller said something. ``stopped_at`` is when they stopped, in Unix time."""
        # Shielded: if the line drops now, a change that has started still finishes.
        await asyncio.shield(self._start(self._turn(words, stopped_at, hearing_ms)))

    async def pressed(self, words: Literal["yes", "no"], change: str) -> None:
        """A button on the page, next to the written details of one change."""
        await asyncio.shield(self._start(self._turn(words, time.time(), 0, change)))

    async def silent(self) -> None:
        """Nobody has spoken for a while. Ask once, then hang up."""
        self._silences += 1
        if self._silences == 1:
            await self._answer(Reply(phrase("not_heard", self._language)))
        else:
            await self._answer(Reply(phrase("no_answer", self._language), over=True))

    async def times_up(self) -> None:
        """Say so and hang up. A turn in progress finishes first."""
        async with self._one_at_a_time:
            await self._line.stop()
            await self._answer(Reply(phrase("times_up", self._language), over=True))

    async def ended(self) -> None:
        """The line is down. Let a turn in progress finish, then close the call."""
        async with self._one_at_a_time:
            for task in self._tasks:
                if task is not asyncio.current_task():
                    task.cancel()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._log.join(), 5)
            self._writer.cancel()
            outcome = self._conversation.outcome
            if outcome == "answered" and not self._spoken_to:
                outcome = "abandoned"
            with suppress(RefusedError, httpx2.TransportError):
                await self._api.send("POST", "/end", {"outcome": outcome})

    async def _turn(
        self, words: str, stopped_at: float | None, hearing_ms: int, change: str | None = None
    ) -> None:
        async with self._one_at_a_time:
            waiting_for = self._conversation.waiting_for
            if change is not None:
                if change != waiting_for:
                    return  # an old button: those details are no longer on offer
                await self._line.stop()
                self._conversation.details_heard = True  # they are on the caller's screen
            if words.strip():
                self._spoken_to, self._silences = True, 0
                await self._record("caller", {"text": words})
            began = time.perf_counter()
            thinking = self._start(self._conversation.turn(words))
            await asyncio.wait([thinking], timeout=PATIENCE)
            if not thinking.done():
                await self._answer(Reply(phrase("one_moment", self._language)))
            reply = await thinking
            stages = {
                "hearing_ms": hearing_ms,
                "model_ms": reply.model_ms,
                "thinking_ms": round((time.perf_counter() - began) * 1000),
            }
            for tool in reply.tools:
                body = {"name": tool.name, "given": tool.given, "result": tool.result}
                await self._record("tool", {**body, "ms": tool.ms})
            repeat = waiting_for is not None and waiting_for == self._conversation.waiting_for
            await self._answer(reply, stages, stopped_at, repeat=repeat)

    async def _answer(
        self,
        reply: Reply,
        stages: dict[str, int] | None = None,
        stopped_at: float | None = None,
        *,
        repeat: bool = False,
    ) -> None:
        """Start speaking, and return: the caller may speak at any time."""
        change = self._conversation.waiting_for if reply.details else None
        if change is not None:
            self._conversation.details_heard = False
        await self._record("agent", {"text": reply.text}, change=change)
        parts = [reply.details, reply.text.removeprefix(reply.details).strip()]
        voices = self._voices([part for part in parts if part], stages, stopped_at)
        self._start(self._speak(reply, voices, change, interruptible=not (repeat and change)))

    async def _speak(
        self,
        reply: Reply,
        voices: list[tuple[str, AsyncIterator[Audio]]],
        change: str | None,
        *,
        interruptible: bool,
    ) -> None:
        for number, (text, audio) in enumerate(voices):
            in_full = await self._line.play(
                text, audio, interruptible=interruptible or (change is not None and number > 0)
            )
            if not in_full:
                break
            if change is not None and number == 0 and change == self._conversation.waiting_for:
                self._conversation.details_heard = True
        if reply.over:
            await self._line.hang_up()

    def _voices(
        self, parts: list[str], stages: dict[str, int] | None, stopped_at: float | None
    ) -> list[tuple[str, AsyncIterator[Audio]]]:
        """Audio for each part. One worker makes it clause by clause, ahead of the playing."""
        queues: list[asyncio.Queue[Audio | None]] = [asyncio.Queue() for _ in parts]
        began = time.perf_counter()

        async def work() -> None:
            first = True
            try:
                for text, queue in zip(parts, queues, strict=True):
                    clauses = self._mouth.say(text, self._language)
                    while (audio := await asyncio.to_thread(next, clauses, None)) is not None:
                        queue.put_nowait(audio)
                        if first and stages is not None:
                            stages["speaking_ms"] = round((time.perf_counter() - began) * 1000)
                            if stopped_at is not None:
                                stages["total_ms"] = round((time.time() - stopped_at) * 1000)
                            await self._record("timing", dict(stages))
                        first = False
                    queue.put_nowait(None)
            finally:
                for queue in queues:
                    queue.put_nowait(None)

        worker = self._start(work())

        async def drain(queue: asyncio.Queue[Audio | None]) -> AsyncIterator[Audio]:
            try:
                while (audio := await queue.get()) is not None:
                    yield audio
            except (asyncio.CancelledError, GeneratorExit):
                worker.cancel()  # cut off: do not make the rest
                raise

        return [(text, drain(queue)) for text, queue in zip(parts, queues, strict=True)]

    async def _record(self, kind: Kind, body: dict[str, Any], change: str | None = None) -> None:
        self._log.put_nowait((kind, body))
        await self._line.show({"kind": kind, **body, **({"change": change} if change else {})})

    async def _write_log(self) -> None:
        while True:
            kind, body = await self._log.get()
            try:
                await self._api.send("POST", "/events", {"kind": kind, "body": body})
            except (RefusedError, httpx2.TransportError) as error:
                log.warning("event not logged: %s", error)  # the call matters more than its log
            finally:
                self._log.task_done()

    def _start(self, work: Any) -> asyncio.Task[Any]:
        task: asyncio.Task[Any] = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            log.error("the call hit an error", exc_info=error)
