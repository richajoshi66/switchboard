"""What staff may see and do, for one business at a time."""

import asyncio
from collections.abc import AsyncIterator
from datetime import date, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncEngine

from switchboard.core.clock import Clock
from switchboard.features.console import schemas, store
from switchboard.scheduling.booking import BookingEngine
from switchboard.scheduling.errors import NotFoundError
from switchboard.scheduling.localtime import to_instant

LOOK_EVERY = 0.5  # seconds between looks at a live call


class Console:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine, self._clock = engine, clock
        self._booking = BookingEngine(engine, clock)

    async def businesses(self) -> list[schemas.Business]:
        async with self._engine.connect() as conn:
            rows = await store.businesses(conn)
        return [schemas.Business(id=r.id, name=r.name, time_zone=r.time_zone) for r in rows]

    async def calls(self, tenant_id: UUID, limit: int) -> list[schemas.CallRow]:
        async with self._engine.connect() as conn:
            rows = await store.calls(conn, tenant_id, limit)
        return [schemas.CallRow.model_validate(row, from_attributes=True) for row in rows]

    async def call(self, tenant_id: UUID, call_id: UUID, after: int = 0) -> schemas.CallDetail:
        async with self._engine.connect() as conn:
            row = await store.call(conn, tenant_id, call_id)
            if row is None:
                raise NotFoundError("no such call")
            events = await store.events(conn, tenant_id, call_id, after)
        return schemas.CallDetail(
            **schemas.CallRow.model_validate(row, from_attributes=True).model_dump(),
            events=[schemas.EventOut.model_validate(e, from_attributes=True) for e in events],
        )

    async def follow(self, tenant_id: UUID, call_id: UUID, after: int) -> AsyncIterator[str]:
        """Server-sent events until the call ends.

        It asks the database twice a second. LISTEN/NOTIFY would be quicker, but holds a
        connection per viewer and does not pass through a pooler.
        """
        while True:
            seen = await self.call(tenant_id, call_id, after)
            for event in seen.events:
                after = event.id
                yield f"id: {event.id}\ndata: {event.model_dump_json()}\n\n"
            if seen.ended_at is not None:
                yield f"event: end\ndata: {seen.outcome}\n\n"
                return
            if not seen.events:
                yield ": still here\n\n"  # lets the server notice a viewer who left
            await asyncio.sleep(LOOK_EVERY)

    async def calendar(
        self, tenant_id: UUID, first_day: date | None, days: int, *, names: bool
    ) -> schemas.Calendar:
        async with self._engine.connect() as conn:
            zone_name = await store.zone(conn, tenant_id)
            if zone_name is None:
                raise NotFoundError("no such business")
            zone, now = ZoneInfo(zone_name), await self._clock.now(conn)
            first = first_day or now.astimezone(zone).date()
            rows = await store.entries(
                conn,
                tenant_id,
                to_instant(first, time(), zone),
                to_instant(first + timedelta(days=days), time(), zone),
                now,
            )
            providers = await store.providers(conn, tenant_id)
        return schemas.Calendar(
            first_day=first,
            days=days,
            time_zone=zone_name,
            providers=providers,
            entries=[
                schemas.Entry(
                    id=row.id,
                    provider=row.provider,
                    service=row.service,
                    status=row.status,
                    starts_at=row.starts_at.astimezone(zone),
                    ends_at=row.ends_at.astimezone(zone),
                    customer=row.customer if names else None,
                )
                for row in rows
            ],
        )

    async def cancel(self, tenant_id: UUID, key: str, appointment_id: UUID) -> None:
        await self._booking.cancel(tenant_id, key, appointment_id)

    async def metrics(self, tenant_id: UUID) -> schemas.Metrics:
        async with self._engine.connect() as conn:
            outcomes = await store.outcomes(conn, tenant_id)
            waits = await store.waits(conn, tenant_id)
        return schemas.Metrics(
            calls=sum(outcomes.values()),
            outcomes=outcomes,
            turns=waits.turns,
            stages={
                stage: schemas.Spread(p50=spread[0], p95=spread[1])
                for stage in store.STAGES
                if (spread := getattr(waits, stage)) is not None
            },
        )
