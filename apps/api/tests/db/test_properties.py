"""Random sequences of operations against the real database, checked by a model.

The model is a plain dictionary with its own, simpler idea of the rules. After every
step the engine must have answered what the model predicts, and the stored rows must
match it: no overlap, everything inside opening hours, no hold outliving its time.
"""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test
from sqlalchemy.ext.asyncio import create_async_engine

from switchboard.scheduling.booking import HOLD_FOR, BookingEngine
from switchboard.scheduling.errors import BookingError
from switchboard.scheduling.models import Booking
from tests.world import (
    CLOCKS_GO_FORWARD,
    NEW_YORK,
    OVERLAPS,
    SATURDAY,
    FixedClock,
    at,
    build_world,
    run,
)

VISIT = timedelta(minutes=30)
BLOCKED = timedelta(minutes=45)
PROVIDERS = st.integers(0, 2)
# A crowded stretch of two mornings, one of them the day clocks change, plus times
# that are outside opening hours or off the grid.
STARTS = st.builds(
    lambda day, hour, minute: at(hour, minute, day),
    st.sampled_from([SATURDAY, CLOCKS_GO_FORWARD]),
    st.sampled_from([8, 9, 9, 10, 10, 16]),
    st.sampled_from([0, 15, 30, 45, 45, 50]),
)


@dataclass
class Known:
    provider: int
    start: datetime
    status: str
    expires: datetime | None


def in_hours(start: datetime) -> bool:
    local = start.astimezone(NEW_YORK)
    minutes = local.hour * 60 + local.minute
    return minutes % 15 == 0 and 9 * 60 <= minutes <= 17 * 60 - 30


class BookingMachine(RuleBasedStateMachine):
    url: str

    def __init__(self) -> None:
        super().__init__()
        self.loop = asyncio.Runner()
        self.db = create_async_engine(self.url, pool_size=1)
        self.world = self.loop.run(build_world(self.db))
        self.clock = FixedClock()
        self.engine = BookingEngine(self.db, self.clock)
        self.known: dict[UUID, Known] = {}
        self.last_hold: tuple[str, int, datetime, UUID] | None = None

    def teardown(self) -> None:
        self.loop.run(self.db.dispose())
        self.loop.close()

    def attempt(self, call: Awaitable[Booking]) -> Booking | str:
        async def awaited() -> Booking:
            return await call

        try:
            return self.loop.run(awaited())
        except BookingError as refused:
            return type(refused).__name__

    def pick(self, index: int) -> tuple[UUID, Known] | None:
        ids = list(self.known)
        return (ids[index % len(ids)], self.known[ids[index % len(ids)]]) if ids else None

    def live(self, item: Known) -> bool:
        return item.status == "confirmed" or (
            item.status == "held" and item.expires is not None and item.expires > self.clock.moment
        )

    def refusal(self, provider: int, start: datetime, ignoring: Known | None = None) -> str | None:
        if not in_hours(start) or start < self.clock.moment:
            return "NotOfferedError"
        for other in self.known.values():
            if (
                other is not ignoring
                and other.provider == provider
                and self.live(other)
                and abs(other.start - start) < BLOCKED
            ):
                return "SlotTakenError"
        return None

    @rule(provider=PROVIDERS, start=STARTS)
    def hold(self, provider: int, start: datetime) -> None:
        expected = self.refusal(provider, start)
        key = str(uuid4())
        got = self.attempt(
            self.engine.hold(
                self.world.tenant, key, self.world.providers[provider], self.world.service, start
            )
        )
        if expected is not None:
            assert got == expected
            return
        assert isinstance(got, Booking)
        self.known[got.appointment.id] = Known(
            provider, start, "held", self.clock.moment + HOLD_FOR
        )
        self.last_hold = (key, provider, start, got.appointment.id)

    @rule()
    def replay_the_last_hold(self) -> None:
        if self.last_hold is None:
            return
        key, provider, start, id_ = self.last_hold
        got = self.attempt(
            self.engine.hold(
                self.world.tenant, key, self.world.providers[provider], self.world.service, start
            )
        )
        assert isinstance(got, Booking)
        assert got.replayed
        assert got.appointment.id == id_

    @rule(index=st.integers(0, 50))
    def confirm(self, index: int) -> None:
        if (picked := self.pick(index)) is None:
            return
        id_, item = picked
        got = self.attempt(
            self.engine.confirm(self.world.tenant, str(uuid4()), id_, self.world.customer)
        )
        if self.live(item):
            assert isinstance(got, Booking)
            item.status, item.expires = "confirmed", None
        else:
            assert got == ("WrongStateError" if item.status == "cancelled" else "HoldExpiredError")

    @rule(index=st.integers(0, 50), provider=PROVIDERS, start=STARTS)
    def reschedule(self, index: int, provider: int, start: datetime) -> None:
        if (picked := self.pick(index)) is None:
            return
        id_, item = picked
        if item.status != "confirmed" or item.start <= self.clock.moment:
            expected: str | None = "WrongStateError"
        else:
            expected = self.refusal(provider, start, ignoring=item)
        target = self.world.providers[provider]
        got = self.attempt(
            self.engine.reschedule(self.world.tenant, str(uuid4()), id_, start, target)
        )
        if expected is not None:
            assert got == expected
        else:
            assert isinstance(got, Booking)
            item.provider, item.start = provider, start

    @rule(index=st.integers(0, 50))
    def cancel(self, index: int) -> None:
        if (picked := self.pick(index)) is None:
            return
        id_, item = picked
        started = item.status == "confirmed" and item.start <= self.clock.moment
        got = self.attempt(self.engine.cancel(self.world.tenant, str(uuid4()), id_))
        # A hold that ran out reads "held" until something needs its slot, so
        # cancelling it can go either way. Both leave the time free.
        if started:
            assert got == "WrongStateError"
        elif self.live(item) or item.status == "cancelled":
            assert isinstance(got, Booking)
            item.status, item.expires = "cancelled", None
        elif isinstance(got, Booking):
            item.status, item.expires = "cancelled", None
        else:
            assert got == "WrongStateError"

    @rule(minutes=st.sampled_from([1, 4, 5, 60, 18 * 60]))
    def wait(self, minutes: int) -> None:
        self.clock.advance(timedelta(minutes=minutes))

    @invariant()
    def the_database_agrees(self) -> None:
        async def check() -> None:
            assert await run(self.db, OVERLAPS, tenant=self.world.tenant) == []
            rows = await run(
                self.db,
                """
                SELECT id, provider_id, lower(during) AS starts_at, upper(during) AS ends_at,
                       upper(blocked) AS blocked_until
                FROM appointments WHERE tenant_id = :t
                  AND (status = 'confirmed' OR (status = 'held' AND hold_expires_at > :now))
                """,
                t=self.world.tenant,
                now=self.clock.moment,
            )
            live = {id_: item for id_, item in self.known.items() if self.live(item)}
            assert {row.id for row in rows} == live.keys()
            for row in rows:
                item = live[row.id]
                assert row.provider_id == self.world.providers[item.provider]
                assert row.starts_at == item.start
                assert in_hours(row.starts_at)
                assert row.ends_at - row.starts_at == VISIT
                assert row.blocked_until - row.starts_at == BLOCKED

        self.loop.run(check())


@pytest.mark.parametrize("part", range(2))
def test_random_sequences_match_the_model(database_url: str, part: int) -> None:
    machine = type(f"BookingMachine{part}", (BookingMachine,), {"url": database_url})
    run_state_machine_as_test(
        machine,
        settings=settings(
            max_examples=40,
            stateful_step_count=30,
            deadline=None,
            suppress_health_check=list(HealthCheck),
        ),
    )


def test_the_model_knows_the_opening_hours() -> None:
    assert in_hours(at(9))
    assert in_hours(at(16, 30))
    assert not in_hours(at(16, 45))
    assert in_hours(at(9, day=date(2027, 3, 14)))
