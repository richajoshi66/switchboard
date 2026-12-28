"""Hold, confirm, reschedule, cancel. Each is one transaction with the same shape:

1. claim the idempotency key (or return what it already did);
2. lock the provider's row, so bookings for one provider queue instead of colliding;
3. read the time, now that the waiting is over;
4. check, write, and record it in the audit log.

The lock is for order and clean answers. What makes a double booking impossible is
the ``no_double_booking`` constraint, which holds for any writer, with or without it.
See docs/adr/0002.
"""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from switchboard.core.clock import Clock, DatabaseClock
from switchboard.scheduling import repository
from switchboard.scheduling.errors import (
    HoldExpiredError,
    KeyReusedError,
    NotFoundError,
    NotOfferedError,
    SlotTakenError,
    WrongStateError,
)
from switchboard.scheduling.intervals import Interval
from switchboard.scheduling.models import Appointment, Booking, Channel, Offer, Slot
from switchboard.scheduling.search import days_around, find_slots, offered

HOLD_FOR = timedelta(minutes=5)
LOOK_AHEAD = timedelta(days=14)
EXCLUSION_VIOLATION = "23P01"


def _fingerprint(operation: str, **request: object) -> str:
    canonical = json.dumps([operation, request], sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _instant(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("a start time needs a time zone")
    return moment.astimezone(UTC)


class BookingEngine:
    def __init__(
        self, engine: AsyncEngine, clock: Clock | None = None, hold_for: timedelta = HOLD_FOR
    ) -> None:
        self._engine = engine
        self._clock = clock or DatabaseClock()
        self._hold_for = hold_for

    async def find_slots(
        self,
        tenant_id: UUID,
        service_id: UUID,
        after: datetime,
        before: datetime,
        limit: int = 3,
        provider_id: UUID | None = None,
    ) -> list[Slot]:
        span = Interval(_instant(after), _instant(before))
        async with self._engine.connect() as conn:
            now = await self._clock.now(conn)
            return await find_slots(conn, tenant_id, service_id, span, now, limit, provider_id)

    async def get(self, tenant_id: UUID, appointment_id: UUID) -> Appointment:
        async with self._engine.connect() as conn:
            return await self._existing(conn, tenant_id, appointment_id)

    async def hold(
        self,
        tenant_id: UUID,
        key: str,
        provider_id: UUID,
        service_id: UUID,
        starts_at: datetime,
        created_via: Channel = "voice",
        call_id: UUID | None = None,
    ) -> Booking:
        """Reserve a slot for a few minutes while the caller decides."""
        starts_at = _instant(starts_at)
        id_ = uuid4()

        async def work(conn: AsyncConnection) -> Appointment:
            await repository.lock_providers(conn, tenant_id, [provider_id])
            now = await self._clock.now(conn)
            offer = await self._offer(conn, tenant_id, provider_id, service_id, starts_at, now)
            blocked = offer.shape.blocked(starts_at)
            hold = Appointment(
                id=id_,
                provider_id=provider_id,
                service_id=service_id,
                customer_id=None,
                during=offer.shape.appointment(starts_at),
                status="held",
                hold_expires_at=now + self._hold_for,
            )
            await repository.release_expired_holds(conn, tenant_id, provider_id, blocked, now)
            await repository.insert_hold(conn, tenant_id, hold, blocked, created_via, call_id)
            await repository.record(conn, tenant_id, hold, "held", now)
            return hold

        fingerprint = _fingerprint(
            "hold", provider=provider_id, service=service_id, starts_at=starts_at, via=created_via
        )
        try:
            return await self._once(tenant_id, key, fingerprint, id_, work)
        except IntegrityError as error:
            raise await self._taken(error, tenant_id, service_id, starts_at) from error

    async def confirm(
        self, tenant_id: UUID, key: str, appointment_id: UUID, customer_id: UUID
    ) -> Booking:
        """Turn a hold into an appointment."""

        async def work(conn: AsyncConnection) -> Appointment:
            found, now = await self._locked(conn, tenant_id, appointment_id)
            if not await repository.customer_exists(conn, tenant_id, customer_id):
                raise NotFoundError("no such customer")
            if found.status == "confirmed" and found.customer_id == customer_id:
                return found
            if found.status == "expired" or (
                found.hold_expires_at is not None and found.hold_expires_at <= now
            ):
                raise HoldExpiredError("the hold ran out")
            if found.status != "held":
                raise WrongStateError(f"the appointment is {found.status}")
            confirmed = replace(
                found, status="confirmed", customer_id=customer_id, hold_expires_at=None
            )
            await repository.set_confirmed(conn, tenant_id, appointment_id, customer_id)
            await repository.record(conn, tenant_id, confirmed, "confirmed", now)
            return confirmed

        fingerprint = _fingerprint("confirm", appointment=appointment_id, customer=customer_id)
        return await self._once(tenant_id, key, fingerprint, appointment_id, work)

    async def reschedule(
        self,
        tenant_id: UUID,
        key: str,
        appointment_id: UUID,
        starts_at: datetime,
        provider_id: UUID | None = None,
    ) -> Booking:
        """Move a confirmed appointment. If the new time is taken, the old one stands."""
        starts_at = _instant(starts_at)
        service_id: UUID | None = None

        async def work(conn: AsyncConnection) -> Appointment:
            nonlocal service_id
            also = [provider_id] if provider_id else []
            found, now = await self._locked(conn, tenant_id, appointment_id, also)
            service_id = found.service_id
            if found.status != "confirmed":
                raise WrongStateError(f"the appointment is {found.status}")
            if found.during.start <= now:
                raise WrongStateError("the appointment has already started")
            target = provider_id or found.provider_id
            offer = await self._offer(conn, tenant_id, target, service_id, starts_at, now)
            during, blocked = offer.shape.appointment(starts_at), offer.shape.blocked(starts_at)
            moved = replace(found, provider_id=target, during=during)
            await repository.release_expired_holds(conn, tenant_id, target, blocked, now)
            await repository.move(conn, tenant_id, found.id, target, during, blocked)
            await repository.record(conn, tenant_id, moved, "rescheduled", now)
            return moved

        fingerprint = _fingerprint(
            "reschedule", appointment=appointment_id, provider=provider_id, starts_at=starts_at
        )
        try:
            return await self._once(tenant_id, key, fingerprint, appointment_id, work)
        except IntegrityError as error:
            if service_id is None:
                raise
            raise await self._taken(error, tenant_id, service_id, starts_at) from error

    async def cancel(self, tenant_id: UUID, key: str, appointment_id: UUID) -> Booking:
        """Give the time back. Cancelling twice is the same as cancelling once."""

        async def work(conn: AsyncConnection) -> Appointment:
            found, now = await self._locked(conn, tenant_id, appointment_id)
            if found.status == "cancelled":
                return found
            if found.status not in {"held", "confirmed"}:
                raise WrongStateError(f"the appointment is {found.status}")
            if found.status == "confirmed" and found.during.start <= now:
                raise WrongStateError("the appointment has already started")
            cancelled = replace(found, status="cancelled", hold_expires_at=None)
            await repository.set_cancelled(conn, tenant_id, appointment_id)
            await repository.record(conn, tenant_id, cancelled, "cancelled", now)
            return cancelled

        fingerprint = _fingerprint("cancel", appointment=appointment_id)
        return await self._once(tenant_id, key, fingerprint, appointment_id, work)

    async def _once(
        self,
        tenant_id: UUID,
        key: str,
        fingerprint: str,
        appointment_id: UUID,
        work: Callable[[AsyncConnection], Awaitable[Appointment]],
    ) -> Booking:
        """Do the work at most once per key. A refusal rolls back and frees the key."""
        async with self._engine.begin() as conn:
            if not await repository.tenant_exists(conn, tenant_id):
                raise NotFoundError("no such business")
            first = await repository.claim_key(conn, tenant_id, key, fingerprint, appointment_id)
            if first is None:
                return Booking(await work(conn), replayed=False)
            if first[0] != fingerprint:
                raise KeyReusedError("this idempotency key was used for a different request")
            return Booking(await self._existing(conn, tenant_id, first[1]), replayed=True)

    async def _existing(self, conn: AsyncConnection, tenant_id: UUID, id_: UUID) -> Appointment:
        found = await repository.appointment(conn, tenant_id, id_)
        if found is None:
            raise NotFoundError("no such appointment")
        return found

    async def _locked(
        self, conn: AsyncConnection, tenant_id: UUID, id_: UUID, also: list[UUID] | None = None
    ) -> tuple[Appointment, datetime]:
        """The appointment, read again once its provider is locked, and the time then."""
        seen = await self._existing(conn, tenant_id, id_)
        await repository.lock_providers(conn, tenant_id, {seen.provider_id, *(also or [])})
        found = await self._existing(conn, tenant_id, id_)
        if found.provider_id != seen.provider_id:
            # Moved to another provider while we waited. Locking that one now could
            # break the id order and deadlock, so refuse; the caller can ask again.
            raise WrongStateError("the appointment was just changed by someone else")
        return found, await self._clock.now(conn)

    async def _offer(
        self,
        conn: AsyncConnection,
        tenant_id: UUID,
        provider_id: UUID,
        service_id: UUID,
        starts_at: datetime,
        now: datetime,
    ) -> Offer:
        """Check that the business offers this exact start, booked or not."""
        moment = Interval(starts_at, starts_at + timedelta(microseconds=1))
        offers = await repository.offers(
            conn, tenant_id, service_id, days_around(moment), provider_id
        )
        if not offers:
            raise NotFoundError("no such provider for that service")
        if not offered(offers[0], moment, [], now):
            raise NotOfferedError("that time is not offered")
        return offers[0]

    async def _taken(
        self, error: IntegrityError, tenant_id: UUID, service_id: UUID, starts_at: datetime
    ) -> Exception:
        """Turn the constraint's refusal into an answer with the next free slots."""
        if getattr(error.orig, "sqlstate", None) != EXCLUSION_VIOLATION:
            return error
        return SlotTakenError(
            await self.find_slots(tenant_id, service_id, starts_at, starts_at + LOOK_AHEAD)
        )
