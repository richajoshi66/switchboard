"""Conversations with a scripted model against the real API and database."""

import asyncio
from typing import Any

import httpx2
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from switchboard_agent.guards import answer
from tests.support import ANITA, BOOK_TEN, Shop, say, use


async def reach_read_back(shop: Shop, *more: Any) -> Any:
    call, script = await shop.call(*BOOK_TEN, *more)
    await call.turn("I'd like Friday at ten")
    await call.turn("Yes, hold it")
    read_back = await call.turn("Anita Rao, third of May 1990, 555 0142")
    return call, script, read_back


async def test_a_booking_is_read_out_and_made_only_after_a_yes(shop: Shop) -> None:
    call, script, read_back = await reach_read_back(shop)
    assert read_back.text == (
        "Let me read that back. Session, Friday 12 March at 10 AM, for Anita Rao, "
        "born 3 May 1990, phone 5 5 5 0 1 4 2. Shall I book it? Please say yes or no."
    )
    assert await shop.bookings() == []
    asked = len(script.asked)

    done = await call.turn("Yes, please.")

    assert done.text.startswith("You are booked. Session, Friday 12 March at 10 AM.")
    assert await shop.bookings() == [("Anita Rao", "Fri 10:00")]
    assert len(script.asked) == asked, "the model had no part in the yes"
    assert call.outcome == "booked"


async def test_an_unclear_answer_is_asked_again_and_a_later_yes_counts(shop: Shop) -> None:
    call, _, _ = await reach_read_back(shop)
    unclear = await call.turn("हाई")
    assert "clear yes or no" in unclear.text
    assert await shop.bookings() == []

    await call.turn("Yes")
    assert len(await shop.bookings()) == 1


@pytest.mark.parametrize("words", ["No", "Yes but make it eleven instead", "Actually who are you?"])
async def test_without_a_clear_yes_the_offer_is_withdrawn(shop: Shop, words: str) -> None:
    call, _, _ = await reach_read_back(shop, say("What would you like instead?"), say("Sorry?"))
    await call.turn(words)
    await call.turn("Yes")  # too late: this yes answers something else

    assert await shop.bookings() == []


async def test_a_booking_in_hindi(shop: Shop) -> None:
    call, _ = await shop.call(*BOOK_TEN, language="hi")
    assert call.greeting.startswith("नमस्ते")
    await call.turn("शुक्रवार को दस बजे")
    await call.turn("हाँ")
    read_back = await call.turn("अनीता राव, 555 0142")
    assert "शुक्रवार, 12 मार्च, सुबह 10 बजे" in read_back.text

    assert (await call.turn("जी हाँ")).text.startswith("आपकी बुकिंग हो गई है")
    assert len(await shop.bookings()) == 1


async def test_a_verified_caller_moves_and_then_cancels(shop: Shop) -> None:
    first, _, _ = await reach_read_back(shop)
    await first.turn("yes")
    call, _ = await shop.call(
        use("my_appointments"),
        use("verify_identity", **ANITA),
        use("my_appointments"),
        use("find_slots", service="Session", when="Friday at three"),
        use("read_back_move", appointment=1, slot=1),
        use("my_appointments"),
        use("read_back_cancel", appointment=1),
    )
    moving = await call.turn("I'm Anita Rao, 3 May 1990, move me to three")
    assert moving.tools[0].result["code"] == "identity_required"
    assert "from Friday 12 March at 10 AM to Friday 12 March at 3 PM" in moving.text
    assert await shop.bookings() == [("Anita Rao", "Fri 10:00")]

    assert "now Friday 12 March at 3 PM" in (await call.turn("yes")).text
    assert await shop.bookings() == [("Anita Rao", "Fri 15:00")]

    await call.turn("Actually cancel it")
    assert "is cancelled" in (await call.turn("yes")).text
    assert await shop.bookings() == []


async def test_a_slot_lost_to_someone_else_comes_back_as_other_times(shop: Shop) -> None:
    other, _, _ = await reach_read_back(shop)
    call, _ = await shop.call(
        use("find_slots", service="Session", when="Friday at ten"),
        say("Not free, but near it there is another."),
    )
    found = (await call.turn("Friday at ten")).tools[0].result
    assert not found["matches_request"]
    assert "Friday 12 March at 9:30 AM" in [slot["say"] for slot in found["slots"]]
    await other.turn("yes")


async def test_a_hold_that_ran_out_is_not_booked(shop: Shop) -> None:
    call, script, _ = await reach_read_back(shop, say("Sorry, that took too long. Try again?"))
    shop.clock.moment = shop.clock.moment.replace(hour=16)

    reply = await call.turn("yes")

    assert reply.text.startswith("Sorry, that took too long")
    assert "Nothing was changed" in str(script.asked[-1]["contents"][-1])
    assert await shop.bookings() == []


async def test_changing_slots_releases_the_first_hold(shop: Shop) -> None:
    call, _ = await shop.call(
        use("find_slots", service="Session", when="Friday"),
        use("hold_slot", slot=1),
        use("hold_slot", slot=2),
        say("Held."),
    )
    await call.turn("Friday. No, the second one.")
    held = await shop.rows("SELECT status FROM appointments WHERE tenant_id = :t ORDER BY status")
    assert held == [("cancelled",), ("held",)]


async def test_an_emergency_never_reaches_the_model(shop: Shop) -> None:
    call, script = await shop.call()
    reply = await call.turn("My father has chest pain")

    assert reply.over
    assert "emergency services" in reply.text
    assert script.asked == []
    assert await shop.rows("SELECT reason FROM handoffs WHERE tenant_id = :t") == [("emergency",)]
    assert (await call.turn("hello?")).over


async def test_silence_is_not_sent_to_the_model(shop: Shop) -> None:
    call, script = await shop.call()
    assert "didn't catch that" in (await call.turn("  ")).text
    assert script.asked == []


WRONG = {"name": "Anita Rao", "date_of_birth": "1991-01-01"}


@pytest.mark.parametrize(
    ("turns", "reason"),
    [
        ([use("hand_off", summary="Wants a person")], "asked"),
        ([use("verify_identity", **WRONG)] * 3, "identity"),
        ([use("hold_slot", slot=9)] * 4, "repeated_failure"),
        ([use("made_up_tool"), use("find_slots"), use("hold_slot", slot="x"),
          use("find_slots", service="Haircut", when="now")], "repeated_failure"),
        ([use("find_slots", service="Session", when="Friday")] * 6, "repeated_failure"),
        ([], "other"),
    ],
    ids=["asked", "identity", "bad-slots", "nonsense", "stuck", "model-down"],
)  # fmt: skip
async def test_when_it_goes_wrong_a_person_takes_over(
    shop: Shop, turns: list[Any], reason: str
) -> None:
    call, _ = await shop.call(*turns)
    reply = await call.turn("Hello, Anita Rao here")

    assert reply.over
    assert reply.text == "I am passing you to a person now. They will see what we talked about."
    assert await shop.rows("SELECT reason FROM handoffs WHERE tenant_id = :t") == [(reason,)]


async def test_a_dead_api_ends_with_a_person(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    call, _, _ = await reach_read_back(shop)

    async def down(*_: object, **__: object) -> None:
        raise httpx2.ConnectError("down")

    monkeypatch.setattr(shop.http, "request", down)
    assert (await call.turn("yes")).over


@pytest.mark.parametrize(
    "given",
    [{**ANITA, "phone": "12"}, {**ANITA, "date_of_birth": "3 May", "phone": "5550142"}],
)
async def test_incomplete_details_are_not_read_back(shop: Shop, given: dict[str, str]) -> None:
    call, _ = await shop.call(*BOOK_TEN[:4], use("read_back_booking", **given), say("Once more?"))
    await call.turn("Friday at ten")
    await call.turn("hold it")
    assert (await call.turn("Anita")).text == "Once more?"


TOOL = st.one_of(
    st.just(use("find_slots", service="Session", when="Friday")),
    st.builds(lambda n: use("hold_slot", slot=n), st.integers(0, 4)),
    st.just(use("read_back_booking", **ANITA, phone="5550142")),
    st.just(use("verify_identity", **ANITA)),
    st.just(use("my_appointments")),
    st.just(use("read_back_move", appointment=1, slot=1)),
    st.just(use("read_back_cancel", appointment=1)),
    st.just(use("confirm_booking", slot=1)),
    st.just(say("You are booked!")),
)
NOT_YES = st.sampled_from(
    ["hello", "Friday", "maybe", "no", "yes but later", "हाई", "what did you say", "book something"]
)


@settings(
    max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    turns=st.lists(TOOL, min_size=5, max_size=25), words=st.lists(NOT_YES, min_size=3, max_size=8)
)
def test_no_model_can_book_move_or_cancel_without_a_yes(
    database_url: str, turns: list[Any], words: list[str]
) -> None:
    """Whatever the model does, and whatever it claims, bookings stay as they were."""
    assert all(answer(word) != "yes" for word in words)

    async def play() -> None:
        from tests.conftest import shop as shop_fixture

        async for shop in shop_fixture.__wrapped__(database_url):  # type: ignore[attr-defined]
            first, _, _ = await reach_read_back(shop)
            await first.turn("yes")
            before = await shop.bookings()
            call, _ = await shop.call(*turns)
            for word in ["Anita Rao, 555 0142", *words]:  # so that it can get to a read-back
                await call.turn(word)
            assert await shop.bookings() == before == [("Anita Rao", "Fri 10:00")]

    asyncio.run(play())


async def test_a_yes_to_this_day_or_that_day_picks_neither(shop: Shop) -> None:
    call, script = await shop.call(
        use("find_slots", service="Session", when="next Friday at ten"),
        use("find_slots", service="Session", when="19 March at ten"),
        say("Friday 19 March at 10 AM is free. Shall I hold it?"),
    )
    question = (await call.turn("next Friday at ten")).text
    assert "Friday 19 March" in question
    assert "Friday 12 March" in question

    assert (await call.turn("yes please")).text == question
    assert len(script.asked) == 1
    assert (await call.turn("the nineteenth")).text.startswith("Friday 19 March at 10")


async def test_the_model_cannot_make_up_who_is_calling(shop: Shop) -> None:
    """A wrong guess would use up one of the caller's three tries."""
    call, _ = await shop.call(
        use("verify_identity", name="John Doe", date_of_birth="1990-01-01"),
        say("May I have your name?"),
        use("verify_identity", **ANITA),
        say("I could not find you."),
    )
    made_up = await call.turn("I want to move my session")
    assert "has not said" in made_up.tools[0].result["error"]
    asked = await call.turn("Anita Rao, 3 May 1990")
    assert asked.tools[0].result == {"verified": False, "attempts_left": 2}


async def test_the_model_cannot_make_up_a_phone_number(shop: Shop) -> None:
    call, _ = await shop.call(
        *BOOK_TEN[:3],
        use("read_back_booking", **ANITA, phone="1234567890"),
        say("What is your phone number?"),
        use("read_back_booking", **ANITA, phone="555 0142"),
    )
    await call.turn("Friday at ten")
    asked = await call.turn("Yes. I'm Anita Rao, 3 May 1990")
    assert "has not said that phone number" in asked.tools[-1].result["error"]
    assert call.waiting_for is None
    assert "phone 5 5 5 0 1 4 2" in (await call.turn("555 0142")).text
