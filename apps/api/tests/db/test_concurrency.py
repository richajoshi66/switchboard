"""Many callers at once, each on its own database connection."""

import asyncio
import random
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Sequence
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from switchboard.core.clock import DatabaseClock
from switchboard.scheduling.booking import HOLD_FOR, BookingEngine
from switchboard.scheduling.errors import BookingError
from switchboard.scheduling.intervals import Interval
from switchboard.scheduling.models import Booking
from switchboard.scheduling.search import find_slots
from tests.db.test_schema import insert
from tests.world import NOW, OVERLAPS, FixedClock, World, at, build_world, run

CALLERS = 200


DEADLOCK_DETECTED = "40P01"

pytestmark = [
    pytest.mark.asyncio(loop_scope="module"),  # one crowd for the file
    pytest.mark.xdist_group("crowd"),  # and never two crowds at once: 200 connections each
]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def crowd(database_url: str) -> AsyncIterator[AsyncEngine]:
    """An engine with an open connection per caller, each warmed by a search, so that
    callers race on the booking and not on the driver's first-use set-up."""
    engine = create_async_engine(database_url, pool_size=CALLERS, max_overflow=0)
    world = await build_world(engine)
    everyone_connected = asyncio.Barrier(CALLERS)

    async def join() -> None:
        async with engine.connect() as conn:
            await everyone_connected.wait()
            span = Interval(NOW, NOW + timedelta(days=1))
            await find_slots(conn, world.tenant, world.service, span, NOW)

    await asyncio.gather(*(join() for _ in range(CALLERS)))
    yield engine
    await engine.dispose()


async def outcomes(attempts: Sequence[Awaitable[Booking]]) -> Counter[str]:
    """What happened to each attempt. Anything but a booking or a clean refusal raises."""
    results = await asyncio.gather(*attempts, return_exceptions=True)
    names: Counter[str] = Counter()
    for result in results:
        if isinstance(result, BaseException) and not isinstance(result, BookingError):
            raise result
        names["ok" if isinstance(result, Booking) else type(result).__name__] += 1
    return names


async def test_200_callers_one_slot_one_winner(
    crowd: AsyncEngine, world: World, clock: FixedClock
) -> None:
    engine = BookingEngine(crowd, clock)
    result = await outcomes(
        [
            engine.hold(world.tenant, f"caller-{n}", world.providers[0], world.service, at(9))
            for n in range(CALLERS)
        ]
    )

    assert result == {"ok": 1, "SlotTakenError": CALLERS - 1}
    [row] = await run(
        crowd, "SELECT count(*) FROM appointments WHERE tenant_id = :t", t=world.tenant
    )
    assert row[0] == 1


async def test_the_constraint_alone_lets_one_writer_win(crowd: AsyncEngine, world: World) -> None:
    """Writers that ignore the lock, as a buggy tool would. Losers may get a deadlock
    error instead of a clean conflict, which is why the engine locks first."""

    async def write() -> str:
        try:
            async with crowd.begin() as conn:
                await insert(conn, world)
        except IntegrityError:
            return "conflict"
        except DBAPIError as error:
            return str(getattr(error.orig, "sqlstate", None))
        return "ok"

    result = Counter(await asyncio.gather(*(write() for _ in range(20))))

    assert result["ok"] == 1
    assert result.keys() <= {"ok", "conflict", DEADLOCK_DETECTED}
    assert await run(crowd, OVERLAPS, tenant=world.tenant) == []


async def test_the_same_request_ten_times_at_once_books_once(
    crowd: AsyncEngine, world: World, clock: FixedClock
) -> None:
    engine = BookingEngine(crowd, clock)
    results = await asyncio.gather(
        *(
            engine.hold(world.tenant, "same", world.providers[0], world.service, at(9))
            for _ in range(10)
        )
    )

    assert len({result.appointment.id for result in results}) == 1
    assert sum(not result.replayed for result in results) == 1


async def test_swapping_providers_in_opposite_directions_does_not_deadlock(
    crowd: AsyncEngine, world: World, clock: FixedClock
) -> None:
    engine = BookingEngine(crowd, clock)
    one, two = world.providers[:2]
    ids = []
    for n, provider in enumerate([one, two] * 4):
        start = at(9 + n // 2 * 2)
        held = await engine.hold(world.tenant, f"h{n}", provider, world.service, start)
        await engine.confirm(world.tenant, f"c{n}", held.appointment.id, world.customer)
        ids.append((held.appointment.id, two if provider == one else one, start))

    result = await outcomes(
        [
            engine.reschedule(world.tenant, f"r{n}", id_, start + timedelta(hours=1), target)
            for n, (id_, target, start) in enumerate(ids)
        ]
    )

    assert result == {"ok": 8}


async def test_a_mixed_rush_stays_consistent(
    crowd: AsyncEngine, world: World, clock: FixedClock
) -> None:
    """Random holds, confirms, moves and cancels, all at once, on a crowded morning."""
    engine = BookingEngine(crowd, clock)
    dice = random.Random(7)  # noqa: S311
    held = [
        await engine.hold(world.tenant, f"seed-{n}", provider, world.service, at(9 + hour))
        for n, (provider, hour) in enumerate((p, h) for p in world.providers for h in range(4))
    ]
    clock.advance(HOLD_FOR - timedelta(seconds=1))
    for booking in held[::2]:
        id_ = booking.appointment.id
        await engine.confirm(world.tenant, f"seed-c-{id_}", id_, world.customer)
    clock.advance(timedelta(seconds=1))  # the other half have just run out

    def attempt(n: int) -> Awaitable[Booking]:
        start = at(9 + dice.randrange(4), dice.choice([0, 15, 30, 45]))
        id_ = dice.choice(held).appointment.id
        provider = dice.choice(world.providers)
        kind = dice.choice(["hold", "hold", "confirm", "move", "cancel"])
        if kind == "hold":
            return engine.hold(world.tenant, f"{n}", provider, world.service, start)
        if kind == "confirm":
            return engine.confirm(world.tenant, f"{n}", id_, world.customer)
        if kind == "move":
            return engine.reschedule(world.tenant, f"{n}", id_, start, provider)
        return engine.cancel(world.tenant, f"{n}", id_)

    result = await outcomes([attempt(n) for n in range(CALLERS)])

    assert result["ok"] > 0
    assert await run(crowd, OVERLAPS, tenant=world.tenant) == []


async def test_a_hold_that_ran_out_while_waiting_for_the_lock_is_not_confirmed(
    crowd: AsyncEngine, world: World
) -> None:
    """The time is read after the wait, on the database's own clock."""
    start = (await run(crowd, "SELECT date_trunc('day', now()) + interval '30 days'"))[0][0]
    engine = BookingEngine(crowd, DatabaseClock(), hold_for=timedelta(seconds=0.5))
    slots = await engine.find_slots(world.tenant, world.service, start, start + timedelta(days=2))
    held = await engine.hold(
        world.tenant, "h", slots[0].provider_id, world.service, slots[0].during.start
    )
    async with crowd.begin() as conn:
        await conn.execute(
            text("SELECT 1 FROM providers WHERE id = :id FOR NO KEY UPDATE"),
            {"id": slots[0].provider_id},
        )
        waiting = asyncio.create_task(
            outcomes([engine.confirm(world.tenant, "c", held.appointment.id, world.customer)])
        )
        await asyncio.sleep(0.8)
    assert await waiting == {"HoldExpiredError": 1}
