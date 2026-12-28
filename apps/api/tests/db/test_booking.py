"""Hold, confirm, reschedule, cancel: what each does, refuses and records."""

from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from switchboard.scheduling.booking import HOLD_FOR, BookingEngine
from switchboard.scheduling.errors import (
    HoldExpiredError,
    KeyReusedError,
    NotFoundError,
    NotOfferedError,
    SlotTakenError,
    WrongStateError,
)
from switchboard.scheduling.models import Appointment
from tests.world import CLOCKS_GO_FORWARD, NEW_YORK, FixedClock, World, at, build_world, run


async def book(
    booking: BookingEngine, world: World, start: datetime, provider: int = 0
) -> Appointment:
    key = str(uuid4())
    held = await booking.hold(
        world.tenant, f"h{key}", world.providers[provider], world.service, start
    )
    done = await booking.confirm(world.tenant, f"c{key}", held.appointment.id, world.customer)
    return done.appointment


async def actions(db: AsyncEngine, world: World) -> list[str]:
    rows = await run(
        db, "SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY id", t=world.tenant
    )
    return [row[0] for row in rows]


async def test_a_hold_becomes_an_appointment(
    booking: BookingEngine, world: World, db: AsyncEngine, clock: FixedClock
) -> None:
    held = await booking.hold(world.tenant, "h", world.providers[0], world.service, at(9))
    assert held.appointment.status == "held"
    assert held.appointment.hold_expires_at == clock.moment + HOLD_FOR

    done = await booking.confirm(world.tenant, "c", held.appointment.id, world.customer)
    again = await booking.confirm(world.tenant, "c2", held.appointment.id, world.customer)

    assert done.appointment.status == "confirmed"
    assert done.appointment.during.start == at(9)
    assert again.appointment == done.appointment
    assert await actions(db, world) == ["held", "confirmed"]


async def test_a_taken_slot_is_refused_with_the_next_three(
    booking: BookingEngine, db: AsyncEngine
) -> None:
    world = await build_world(db, providers=1)
    await book(booking, world, at(9))

    with pytest.raises(SlotTakenError) as refused:
        await booking.hold(world.tenant, "h", world.providers[0], world.service, at(9))

    assert [slot.during.start for slot in refused.value.alternatives] == [
        at(9, 45), at(10), at(10, 15),
    ]  # fmt: skip


async def test_an_expired_hold_frees_its_slot_and_cannot_be_confirmed(
    booking: BookingEngine, world: World, clock: FixedClock, db: AsyncEngine
) -> None:
    first = await booking.hold(world.tenant, "a", world.providers[0], world.service, at(9))
    clock.advance(HOLD_FOR)
    with pytest.raises(HoldExpiredError):
        await booking.confirm(world.tenant, "b", first.appointment.id, world.customer)

    second = await booking.hold(world.tenant, "c", world.providers[0], world.service, at(9))

    assert second.appointment.status == "held"
    with pytest.raises(HoldExpiredError):
        await booking.confirm(world.tenant, "d", first.appointment.id, world.customer)
    assert await actions(db, world) == ["held", "expired", "held"]


async def test_searching_ignores_expired_holds_and_skips_live_ones(
    booking: BookingEngine, db: AsyncEngine, clock: FixedClock
) -> None:
    world = await build_world(db, providers=1)
    await booking.hold(world.tenant, "a", world.providers[0], world.service, at(9))

    async def first() -> datetime:
        [slot] = await booking.find_slots(world.tenant, world.service, at(9), at(17), limit=1)
        return slot.during.start

    assert await first() == at(9, 45)
    clock.advance(HOLD_FOR)
    assert await first() == at(9)
    assert await booking.find_slots(world.tenant, uuid4(), at(9), at(17)) == []


async def test_a_reschedule_moves_the_appointment_and_frees_the_old_time(
    booking: BookingEngine, world: World, db: AsyncEngine
) -> None:
    booked = await book(booking, world, at(9))

    # 15 minutes later overlaps its own old time, which must not count against it.
    moved = await booking.reschedule(world.tenant, "r", booked.id, at(9, 15))
    assert (moved.appointment.id, moved.appointment.during.start) == (booked.id, at(9, 15))

    await booking.reschedule(world.tenant, "r2", booked.id, at(9), world.providers[1])
    await book(booking, world, at(9, 15))
    assert (await actions(db, world)).count("rescheduled") == 2


async def test_a_reschedule_to_a_taken_time_changes_nothing(
    booking: BookingEngine, world: World, db: AsyncEngine
) -> None:
    mine = await book(booking, world, at(9))
    await book(booking, world, at(11))

    with pytest.raises(SlotTakenError) as refused:
        await booking.reschedule(world.tenant, "r", mine.id, at(11))

    assert refused.value.alternatives
    [row] = await run(db, "SELECT lower(during) FROM appointments WHERE id = :id", id=mine.id)
    assert row[0] == at(9)
    # The refused key was given back, so the same request can succeed later.
    assert not (await booking.reschedule(world.tenant, "r", mine.id, at(13))).replayed


async def test_cancelling_frees_the_time_and_can_be_repeated(
    booking: BookingEngine, world: World
) -> None:
    booked = await book(booking, world, at(9))

    assert (await booking.cancel(world.tenant, "x", booked.id)).appointment.status == "cancelled"
    assert (await booking.cancel(world.tenant, "y", booked.id)).appointment.status == "cancelled"
    await book(booking, world, at(9))
    with pytest.raises(WrongStateError):
        await booking.confirm(world.tenant, "z", booked.id, world.customer)
    with pytest.raises(WrongStateError):
        await booking.reschedule(world.tenant, "w", booked.id, at(12))


async def test_a_repeated_key_returns_the_first_result_as_it_is_now(
    booking: BookingEngine, world: World
) -> None:
    request = (world.tenant, "same", world.providers[0], world.service, at(9))
    first = await booking.hold(*request)
    await booking.confirm(world.tenant, "c", first.appointment.id, world.customer)

    again = await booking.hold(*request)

    assert again.replayed
    assert (again.appointment.id, again.appointment.status) == (first.appointment.id, "confirmed")
    with pytest.raises(KeyReusedError):
        await booking.hold(world.tenant, "same", world.providers[0], world.service, at(10))


async def test_a_late_retry_does_not_undo_a_newer_change(
    booking: BookingEngine, world: World
) -> None:
    """The reason keys cover every change and not only holds."""
    booked = await book(booking, world, at(9))
    await booking.reschedule(world.tenant, "r1", booked.id, at(11))
    await booking.reschedule(world.tenant, "r2", booked.id, at(13))

    retry = await booking.reschedule(world.tenant, "r1", booked.id, at(11))

    assert retry.replayed
    assert retry.appointment.during.start == at(13)


@pytest.mark.parametrize(
    "start",
    [
        at(8, 45),
        at(16, 45),
        at(9, 5),
        at(9, day=date(2027, 3, 12)),  # an hour before the test clock's now
        at(9, day=date(2026, 12, 1)),
    ],
    ids=["before-opening", "past-closing", "off-the-grid", "in-the-past", "before-the-rule"],
)
async def test_times_the_business_does_not_offer_are_refused(
    booking: BookingEngine, world: World, start: datetime
) -> None:
    with pytest.raises(NotOfferedError):
        await booking.hold(world.tenant, "h", world.providers[0], world.service, start)


async def test_a_closure_is_respected(
    booking: BookingEngine, world: World, db: AsyncEngine
) -> None:
    await run(
        db,
        """INSERT INTO availability_exceptions (id, tenant_id, provider_id, day, kind)
           VALUES (:id, :t, :p, '2027-03-14', 'closed')""",
        id=uuid4(), t=world.tenant, p=world.providers[0],
    )  # fmt: skip
    with pytest.raises(NotOfferedError):
        await booking.hold(
            world.tenant, "h", world.providers[0], world.service, at(9, day=CLOCKS_GO_FORWARD)
        )
    await book(booking, world, at(9, day=CLOCKS_GO_FORWARD), provider=1)


async def test_nine_o_clock_is_bookable_on_the_day_clocks_change(
    booking: BookingEngine, world: World
) -> None:
    booked = await book(booking, world, at(9, day=CLOCKS_GO_FORWARD))

    assert booked.during.start.astimezone(NEW_YORK).hour == 9
    assert booked.during.start - at(9) == timedelta(hours=23)


async def test_an_appointment_that_has_started_cannot_be_moved_or_cancelled(
    booking: BookingEngine, world: World, clock: FixedClock
) -> None:
    booked = await book(booking, world, at(9))
    clock.moment = at(9, 10)

    with pytest.raises(WrongStateError):
        await booking.reschedule(world.tenant, "r", booked.id, at(12))
    with pytest.raises(WrongStateError):
        await booking.cancel(world.tenant, "x", booked.id)


async def test_one_tenant_cannot_reach_into_another(
    booking: BookingEngine, world: World, db: AsyncEngine
) -> None:
    other = await build_world(db, providers=1)
    booked = await book(booking, world, at(9))
    held = await booking.hold(world.tenant, "h", world.providers[1], world.service, at(9))

    with pytest.raises(NotFoundError):
        await booking.cancel(other.tenant, "x", booked.id)
    with pytest.raises(NotFoundError):
        await booking.hold(other.tenant, "x", world.providers[0], world.service, at(12))
    with pytest.raises(NotFoundError):
        await booking.reschedule(world.tenant, "x", booked.id, at(12), other.providers[0])
    with pytest.raises(NotFoundError):
        await booking.confirm(world.tenant, "x", held.appointment.id, other.customer)
    with pytest.raises(NotFoundError):
        await booking.cancel(uuid4(), "x", booked.id)


async def test_a_start_without_a_zone_is_a_programming_error(
    booking: BookingEngine, world: World
) -> None:
    with pytest.raises(ValueError, match="time zone"):
        await booking.hold(
            world.tenant, "h", world.providers[0], world.service, at(9).replace(tzinfo=None)
        )
