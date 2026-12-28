"""The call out loud, with a line that the tests can interrupt."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import numpy as np
import pytest

from switchboard_agent.booking_api import BookingApi
from switchboard_agent.conversation import Conversation
from switchboard_agent.phone import PhoneCall
from switchboard_agent.speech.hearing import Audio
from switchboard_agent.speech.speaking import Mouth
from tests.support import Script, Shop, say, use


class FakeLine:
    def __init__(self) -> None:
        self.played: list[tuple[str, bool]] = []
        self.shown: list[dict[str, Any]] = []
        self.cut_off: set[int] = set()  # which plays the caller talks over
        self.gate = asyncio.Event()
        self.gate.set()
        self.down = False
        self.stops = 0

    async def play(self, text: str, audio: AsyncIterator[Audio], *, interruptible: bool) -> bool:
        number = len(self.played)
        self.played.append((text, interruptible))
        async for _ in audio:
            pass
        await self.gate.wait()
        return number not in self.cut_off or not interruptible

    async def stop(self) -> None:
        self.stops += 1

    async def show(self, event: dict[str, Any]) -> None:
        self.shown.append(event)

    async def hang_up(self) -> None:
        self.down = True


_calls: list[PhoneCall] = []


@pytest.fixture(autouse=True)
async def hang_up(shop: Shop) -> AsyncIterator[None]:  # noqa: ARG001 - closes before the API does
    yield
    while _calls:
        await _calls.pop().ended()


async def settle() -> None:
    """Long enough for speech that takes no time to finish."""
    await asyncio.sleep(0.15)


async def ring(shop: Shop, *turns: Any) -> tuple[PhoneCall, FakeLine]:
    api, intro = await BookingApi.start(shop.http, str(shop.tenant), "en")
    line = FakeLine()
    mouth = Mouth(lambda _text, _language: np.zeros(240, np.float32))
    call = PhoneCall(api, Conversation(api, Script(*turns), intro, "en"), mouth, line, "en")
    _calls.append(call)
    return call, line


async def ring_to_read_back(shop: Shop, *more: Any) -> tuple[PhoneCall, FakeLine]:
    return await ring(
        shop,
        use("find_slots", service="Session", when="Friday at ten"),
        use("hold_slot", slot=1),
        use("read_back_booking", name="Anita Rao", date_of_birth="1990-05-03", phone="5550142"),
        *more,
    )


async def test_a_yes_after_the_details_books(shop: Shop) -> None:
    call, line = await ring_to_read_back(shop)
    await call.heard("Friday at ten, Anita Rao, 3 May 1990, 555 0142")
    await settle()
    assert [text.split(".")[0] for text, _ in line.played] == [
        "Let me read that back", "Shall I book it? Please say yes or no",
    ]  # fmt: skip
    await call.heard("yes")
    assert await shop.bookings() == [("Anita Rao", "Fri 10:00")]


async def test_a_yes_over_the_details_repeats_them_and_does_not_book(shop: Shop) -> None:
    call, line = await ring_to_read_back(shop)
    line.cut_off = {0}
    await call.heard("Friday at ten, Anita Rao, 555 0142")
    await settle()
    assert len(line.played) == 1  # the question is not asked about details nobody heard

    await call.heard("yes")
    await settle()
    assert await shop.bookings() == []
    repeat, question = line.played[1:]
    assert repeat[0].startswith("Let me read that back")
    assert not repeat[1]  # this time it cannot be cut off
    assert question[1]

    await call.heard("yes")
    assert await shop.bookings() == [("Anita Rao", "Fri 10:00")]


async def test_a_yes_said_while_the_agent_was_thinking_does_not_book(shop: Shop) -> None:
    call, line = await ring_to_read_back(shop)
    line.gate.clear()  # the details are still being spoken
    await asyncio.gather(call.heard("Friday at ten, Anita Rao, 555 0142"), call.heard("yes"))
    assert await shop.bookings() == []


async def test_a_button_agrees_to_the_details_beside_it_only(shop: Shop) -> None:
    call, line = await ring_to_read_back(shop)
    line.gate.clear()
    await call.heard("Friday at ten, Anita Rao, 555 0142")
    change = next(event["change"] for event in line.shown if "change" in event)

    await call.pressed("yes", "an-older-change")
    assert await shop.bookings() == []
    assert line.stops == 0
    await call.pressed("yes", change)
    assert await shop.bookings() == [("Anita Rao", "Fri 10:00")]
    await call.pressed("yes", change)
    assert len(await shop.bookings()) == 1
    assert line.stops == 1  # the details stop being read out


async def test_the_line_dropping_mid_turn_still_finishes_the_booking(shop: Shop) -> None:
    call, _ = await ring_to_read_back(shop)
    await call.heard("Friday at ten, Anita Rao, 555 0142")
    await settle()
    turn = asyncio.create_task(call.heard("yes"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    turn.cancel()
    await call.ended()
    assert await shop.bookings() == [("Anita Rao", "Fri 10:00")]
    assert await shop.rows("SELECT outcome FROM calls WHERE tenant_id = :t") == [("booked",)]


async def test_a_slow_answer_is_announced_and_agrees_to_nothing(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    call, line = await ring_to_read_back(shop)
    monkeypatch.setattr("switchboard_agent.phone.PATIENCE", 0)
    line.cut_off = {1}  # the details; "one moment" before them plays to the end
    await call.heard("Friday at ten, Anita Rao, 555 0142")
    await settle()
    assert [text.split(".")[0] for text, _ in line.played] == [
        "One moment, please", "Let me read that back",
    ]  # fmt: skip
    await call.heard("yes")
    assert await shop.bookings() == []


async def test_the_call_is_logged_with_its_timings(shop: Shop) -> None:
    call, _ = await ring(shop, use("find_slots", service="Session", when="Friday"), say("Ten?"))
    await call.greet()
    await call.heard("Friday", stopped_at=1.0, hearing_ms=7)
    await settle()
    await call.ended()
    events = await shop.rows("SELECT kind, body FROM call_events WHERE tenant_id = :t ORDER BY id")
    assert [kind for kind, _ in events] == ["agent", "caller", "tool", "agent", "timing"]
    timing = events[-1][1]
    assert timing["hearing_ms"] == 7
    assert set(timing) == {"hearing_ms", "model_ms", "thinking_ms", "speaking_ms", "total_ms"}


async def test_a_handoff_hangs_up_after_speaking(shop: Shop) -> None:
    call, line = await ring(shop)
    await call.heard("there is a fire")
    await settle()
    assert line.down
    assert "emergency services" in line.played[-1][0]


async def test_silence_is_asked_about_once(shop: Shop) -> None:
    call, line = await ring(shop)
    await call.silent()
    await settle()
    assert not line.down
    await call.silent()
    await settle()
    assert line.down
    await call.ended()
    assert await shop.rows("SELECT outcome FROM calls WHERE tenant_id = :t") == [("abandoned",)]


async def test_a_call_that_takes_too_long_is_ended_politely(shop: Shop) -> None:
    call, line = await ring(shop)
    await call.times_up()
    await settle()
    assert line.down
    assert "as long as a demo call can take" in line.played[-1][0]
