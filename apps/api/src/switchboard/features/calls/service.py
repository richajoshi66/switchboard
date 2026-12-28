"""What one caller may do. The rules live here, where no prompt can talk its way past:

- a caller sees and changes only appointments of the person they proved to be;
- they have three tries to prove it, then the call goes to a person;
- a hold can be confirmed only by the call that made it.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncEngine

from switchboard.core.clock import Clock
from switchboard.features.calls import schemas, store
from switchboard.scheduling.booking import LOOK_AHEAD, BookingEngine
from switchboard.scheduling.dates import Reading, read
from switchboard.scheduling.errors import NotFoundError
from switchboard.scheduling.localtime import to_instant
from switchboard.scheduling.models import Appointment, Slot
from switchboard.scheduling.spoken import Language, spoken, spoken_day

OFFER = 3
EVERY_SLOT = 10_000


class CallError(Exception):
    """A refusal with a code the agent can act on."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class OnTheLine:
    """The call as it was when the request arrived."""

    id: UUID
    tenant_id: UUID
    language: Language
    zone: ZoneInfo
    customer_id: UUID | None


class Calls:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock
        self._booking = BookingEngine(engine, clock)

    async def start(self, tenant_id: UUID, language: Language) -> schemas.Call:
        async with self._engine.begin() as conn:
            tenant = await store.tenant(conn, tenant_id)
            if tenant is None:
                raise CallError(404, "not_found", "no such business")
            if language not in tenant.languages:
                raise CallError(422, "language", f"{tenant.name} does not take calls in {language}")
            now = await self._clock.now(conn)
            id_ = await store.start_call(conn, tenant_id, language, now)
            services = await store.services(conn, tenant_id)
        today = now.astimezone(ZoneInfo(tenant.time_zone)).date()
        return schemas.Call(
            id=id_,
            business=tenant.name,
            today=spoken_day(today, language),
            services=[
                schemas.Service(id=s.id, name=s.name, minutes=s.duration_minutes) for s in services
            ],
        )

    async def find_slots(self, call_id: UUID, request: schemas.FindSlots) -> schemas.Found:
        call = await self._on_the_line(call_id)
        async with self._engine.connect() as conn:
            now = await self._clock.now(conn)
        reading = read(request.when, now.astimezone(call.zone).date())
        after = to_instant(reading.first_day, time(), call.zone)
        before = to_instant(reading.last_day + timedelta(days=1), time(), call.zone)
        slots = await self._booking.find_slots(
            call.tenant_id, request.service_id, after, max(before, after + LOOK_AHEAD), EVERY_SLOT
        )
        fitting = [slot for slot in slots if _fits(slot, reading, call.zone)]
        return schemas.Found(
            understood_as=_describe(reading, call.language),
            or_did_they_mean=(
                spoken_day(reading.other_day, call.language) if reading.other_day else None
            ),
            matches_request=bool(fitting),
            slots=await self._slots(call, fitting[:OFFER] or _nearest(slots, reading, call.zone)),
        )

    async def hold(self, call_id: UUID, key: str, request: schemas.Hold) -> schemas.AppointmentOut:
        call = await self._on_the_line(call_id)
        held = await self._booking.hold(
            call.tenant_id, key, request.provider_id, request.service_id, request.starts_at,
            "voice", call.id,
        )  # fmt: skip
        return await self._appointment(call, held.appointment)

    async def confirm(
        self, call_id: UUID, key: str, appointment_id: UUID, person: schemas.Confirm
    ) -> schemas.AppointmentOut:
        """Book the hold for this person, who may be new. Never says whether they were."""
        call = await self._on_the_line(call_id)
        async with self._engine.begin() as conn:
            if not await store.held_in_call(conn, call.id, appointment_id):
                raise NotFoundError("this call holds no such appointment")
            # One confirmation at a time per call, so a retry cannot add the person twice.
            await store.call(conn, call.id, lock=True)
            known = await store.matching_customers(
                conn, call.tenant_id, person.name, person.date_of_birth
            )
            customer_id = (
                known[0]
                if known
                else await store.add_customer(
                    conn, call.tenant_id, person.name, person.date_of_birth, person.phone
                )
            )
        done = await self._booking.confirm(call.tenant_id, key, appointment_id, customer_id)
        return await self._appointment(call, done.appointment)

    async def verify(self, call_id: UUID, person: schemas.Person) -> schemas.Identity:
        """Three tries. The row lock makes simultaneous guesses count one by one."""
        await self._on_the_line(call_id)
        async with self._engine.begin() as conn:
            call = await store.call(conn, call_id, lock=True)
            if call is None or call.identity_attempts >= store.IDENTITY_ATTEMPTS:
                raise CallError(403, "identity_locked", "too many attempts; hand off to a person")
            matches = await store.matching_customers(
                conn, call.tenant_id, person.name, person.date_of_birth
            )
            # Two people with one name and birthday cannot be told apart, so neither is let in.
            found = matches[0] if len(matches) == 1 else None
            await store.record_attempt(conn, call_id, found)
        return schemas.Identity(
            verified=found is not None,
            attempts_left=store.IDENTITY_ATTEMPTS - call.identity_attempts - 1,
        )

    async def my_appointments(self, call_id: UUID) -> list[schemas.AppointmentOut]:
        call, customer_id = await self._verified(call_id)
        async with self._engine.connect() as conn:
            now = await self._clock.now(conn)
            ids = await store.upcoming(conn, call.tenant_id, customer_id, now)
        return [
            await self._appointment(call, await self._booking.get(call.tenant_id, id_))
            for id_ in ids
        ]

    async def reschedule(
        self, call_id: UUID, key: str, appointment_id: UUID, move: schemas.Move
    ) -> schemas.AppointmentOut:
        call = await self._owner(call_id, appointment_id)
        moved = await self._booking.reschedule(
            call.tenant_id, key, appointment_id, move.starts_at, move.provider_id
        )
        return await self._appointment(call, moved.appointment)

    async def cancel(self, call_id: UUID, key: str, appointment_id: UUID) -> schemas.AppointmentOut:
        """Drop a hold this call made, or a booking of the verified caller."""
        call = await self._on_the_line(call_id)
        current = await self._booking.get(call.tenant_id, appointment_id)
        async with self._engine.connect() as conn:
            own_hold = current.customer_id is None and await store.held_in_call(
                conn, call.id, appointment_id
            )
        if not own_hold:
            call = await self._owner(call_id, appointment_id)
        done = await self._booking.cancel(call.tenant_id, key, appointment_id)
        return await self._appointment(call, done.appointment)

    async def hand_off(self, call_id: UUID, request: schemas.Handoff) -> None:
        call = await self._on_the_line(call_id)
        async with self._engine.begin() as conn:
            now = await self._clock.now(conn)
            await store.hand_off(
                conn, call.tenant_id, call.id, request.reason, request.summary, now
            )

    async def add_event(self, call_id: UUID, event: schemas.Event) -> None:
        call = await self._on_the_line(call_id)
        async with self._engine.begin() as conn:
            now = await self._clock.now(conn)
            await store.add_event(conn, call.tenant_id, call.id, event.kind, event.body, now)

    async def end(self, call_id: UUID, outcome: str) -> None:
        await self._on_the_line(call_id)
        async with self._engine.begin() as conn:
            await store.end_call(conn, call_id, outcome, await self._clock.now(conn))

    async def _on_the_line(self, call_id: UUID) -> OnTheLine:
        async with self._engine.connect() as conn:
            call: Row[Any] | None = await store.call(conn, call_id)
        if call is None:
            raise CallError(404, "not_found", "no such call")
        if call.ended_at is not None:
            raise CallError(409, "call_ended", "this call is over")
        return OnTheLine(
            call.id,
            call.tenant_id,
            call.language,
            ZoneInfo(call.time_zone),
            call.verified_customer_id,
        )

    async def _verified(self, call_id: UUID) -> tuple[OnTheLine, UUID]:
        call = await self._on_the_line(call_id)
        if call.customer_id is None:
            raise CallError(403, "identity_required", "verify who is calling first")
        return call, call.customer_id

    async def _owner(self, call_id: UUID, appointment_id: UUID) -> OnTheLine:
        call, customer_id = await self._verified(call_id)
        current = await self._booking.get(call.tenant_id, appointment_id)
        if current.customer_id != customer_id:
            # The same answer as for an id that does not exist.
            raise NotFoundError("no such appointment")
        return call

    async def slots_for(self, call_id: UUID, slots: tuple[Slot, ...]) -> list[schemas.SlotOut]:
        return await self._slots(await self._on_the_line(call_id), list(slots))

    async def _names(self, call: OnTheLine) -> dict[UUID, str]:
        async with self._engine.connect() as conn:
            return await store.names(conn, call.tenant_id)

    async def _slots(self, call: OnTheLine, slots: list[Slot]) -> list[schemas.SlotOut]:
        names = await self._names(call)
        return [
            schemas.SlotOut(
                provider_id=slot.provider_id,
                provider=names[slot.provider_id],
                starts_at=slot.during.start.astimezone(call.zone),
                spoken=spoken(slot.during.start, call.zone, call.language),
            )
            for slot in slots
        ]

    async def _appointment(self, call: OnTheLine, item: Appointment) -> schemas.AppointmentOut:
        names = await self._names(call)
        return schemas.AppointmentOut(
            id=item.id,
            status=item.status,
            service=names[item.service_id],
            provider_id=item.provider_id,
            provider=names[item.provider_id],
            starts_at=item.during.start.astimezone(call.zone),
            spoken=spoken(item.during.start, call.zone, call.language),
            hold_expires_at=item.hold_expires_at,
        )


def _fits(slot: Slot, reading: Reading, zone: ZoneInfo) -> bool:
    local = slot.during.start.astimezone(zone)
    return (
        reading.first_day <= local.date() <= reading.last_day
        and reading.starts <= local.time() < reading.ends
    )


def _nearest(slots: list[Slot], reading: Reading, zone: ZoneInfo) -> list[Slot]:
    """The closest free times to what they asked for, in order."""
    wanted: datetime = to_instant(reading.first_day, reading.exact or reading.starts, zone)
    closest = sorted(slots, key=lambda slot: abs(slot.during.start - wanted))[:OFFER]
    return sorted(closest, key=lambda slot: slot.during.start)


def _describe(reading: Reading, language: Language) -> str:
    first, last = (spoken_day(day, language) for day in (reading.first_day, reading.last_day))
    days = first if reading.first_day == reading.last_day else f"{first} to {last}"
    if reading.exact:
        return f"{days}, {reading.exact:%H:%M}"
    if (reading.starts, reading.ends) == (time(0), time(23, 59)):
        return days
    return f"{days}, {reading.starts:%H:%M} to {reading.ends:%H:%M}"
