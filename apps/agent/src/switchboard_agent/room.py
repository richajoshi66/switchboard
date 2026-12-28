"""The LiveKit side of a call: audio in, audio out, and messages to the caller's page.

LiveKit decides when the caller has stopped and when they interrupt. What to say is up to
``PhoneCall``, so LiveKit gets no language model, and each turn ends in ``StopResponse``.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

import numpy as np
from livekit import rtc
from livekit.agents import Agent, AgentSession, StopResponse, llm, stt, vad
from livekit.agents.voice.room_io import AudioInputOptions, RoomOptions

from switchboard_agent.booking_api import BookingApi
from switchboard_agent.conversation import Conversation
from switchboard_agent.phone import PhoneCall
from switchboard_agent.phrases import Language
from switchboard_agent.speech.hearing import RATE, Audio, Ears
from switchboard_agent.speech.speaking import SPEECH_RATE, Mouth

log = logging.getLogger(__name__)
TOPIC = "switchboard"
JOIN_WITHIN = 30.0
QUIET_FOR = 20.0
GOODBYE = 15.0


class _Hearing(stt.STT):
    def __init__(self, ears: Ears, language: Language) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self._ears, self._language = ears, language
        self.ms = 0

    async def _recognize_impl(self, buffer: Any, **_: Any) -> stt.SpeechEvent:
        frame = rtc.combine_audio_frames(buffer)
        if frame.sample_rate != RATE:
            raise RuntimeError(f"expected {RATE} Hz, got {frame.sample_rate}")
        audio: Audio = np.frombuffer(frame.data, np.int16).astype(np.float32) / np.float32(32768)
        began = time.perf_counter()
        heard = await asyncio.to_thread(self._ears.hear, audio, self._language)
        self.ms = round((time.perf_counter() - began) * 1000)
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(language=self._language, text=heard.text)],
        )


class _RoomLine:
    def __init__(self, room: rtc.Room, session: Any) -> None:
        self._room, self._session = room, session
        self.over = asyncio.Event()

    async def play(self, text: str, audio: AsyncIterator[Audio], *, interruptible: bool) -> bool:
        async def frames() -> AsyncIterator[rtc.AudioFrame]:
            async for clause in audio:
                samples = (np.clip(clause, -1, 1) * 32767).astype(np.int16)
                yield rtc.AudioFrame(samples.tobytes(), SPEECH_RATE, 1, len(samples))

        speech = self._session.say(
            text, audio=frames(), allow_interruptions=interruptible, add_to_chat_ctx=False
        )
        await speech.wait_for_playout()
        return not speech.interrupted

    async def stop(self) -> None:
        await self._session.interrupt(force=True)

    async def show(self, event: dict[str, Any]) -> None:
        with suppress(Exception):  # the page is a convenience; the call goes on without it
            await self._room.local_participant.publish_data(
                json.dumps(event, ensure_ascii=False), topic=TOPIC
            )

    async def hang_up(self) -> None:
        self.over.set()


class _FrontDesk(Agent):
    def __init__(self, call: PhoneCall, hearing: _Hearing) -> None:
        super().__init__(instructions="")
        self._call, self._hearing = call, hearing

    async def on_user_turn_completed(
        self,
        turn_ctx: llm.ChatContext,  # noqa: ARG002
        new_message: llm.ChatMessage,
    ) -> None:
        stopped_at = new_message.metrics.get("stopped_speaking_at")
        await self._call.heard(new_message.text_content or "", stopped_at, self._hearing.ms)
        raise StopResponse


async def take_call(
    url: str,
    token: str,
    api: BookingApi,
    conversation: Conversation,
    ears: Ears,
    mouth: Mouth,
    voice_detector: vad.VAD,
    language: Language,
    seconds: float,
) -> None:
    """Join the room, talk until someone hangs up or time is up, and close the call."""
    room = rtc.Room()
    hearing = _Hearing(ears, language)
    session: Any = AgentSession(
        stt=hearing,
        vad=voice_detector,
        # Everything here runs on this machine. LiveKit's "adaptive" interruptions and its
        # turn detector would call LiveKit Cloud.
        turn_handling={
            "turn_detection": "vad",
            "endpointing": {"mode": "fixed", "min_delay": 0.3, "max_delay": 3.0},
            "interruption": {"mode": "vad", "min_duration": 0.5},
            "preemptive_generation": {"enabled": False},
        },
        user_away_timeout=QUIET_FOR,
    )
    line = _RoomLine(room, session)
    call = PhoneCall(api, conversation, mouth, line, language)
    pending: set[asyncio.Task[None]] = set()

    def start(work: Any) -> None:
        task = asyncio.create_task(work)
        pending.add(task)
        task.add_done_callback(pending.discard)

    def on_data(packet: rtc.DataPacket) -> None:
        with suppress(ValueError, KeyError, TypeError):
            message = json.loads(packet.data)
            if packet.topic == TOPIC and message["press"] in ("yes", "no"):
                start(call.pressed(message["press"], str(message["change"])))

    joined = asyncio.Event()
    room.on("participant_connected", lambda _: joined.set())
    room.on("participant_disconnected", lambda _: line.over.set())
    room.on("disconnected", lambda _: line.over.set())
    room.on("data_received", on_data)
    session.on("close", lambda _: line.over.set())
    session.on(
        "user_state_changed",
        lambda event: start(call.silent()) if event.new_state == "away" else None,
    )
    try:
        await room.connect(url, token)
        if room.remote_participants:
            joined.set()
        await asyncio.wait_for(joined.wait(), JOIN_WITHIN)
        await session.start(
            _FrontDesk(call, hearing),
            room=room,
            room_options=RoomOptions(
                audio_input=AudioInputOptions(sample_rate=RATE), text_input=False, text_output=False
            ),
            record=False,
        )
        await call.greet()
        try:
            await asyncio.wait_for(line.over.wait(), seconds)
        except TimeoutError:
            await call.times_up()
            with suppress(TimeoutError):
                await asyncio.wait_for(line.over.wait(), GOODBYE)
    except TimeoutError:
        log.info("nobody joined")
    finally:
        await call.ended()
        await session.aclose()
        await room.disconnect()
