"""A small fictional business for the database tests, and a clock they control."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

NEW_YORK = ZoneInfo("America/New_York")
SATURDAY = date(2027, 3, 13)
CLOCKS_GO_FORWARD = date(2027, 3, 14)  # in New York, at 02:00
NOW = datetime(2027, 3, 12, 15, 0, tzinfo=UTC)


def at(hour: int, minute: int = 0, day: date = SATURDAY) -> datetime:
    """A New York wall time."""
    return datetime.combine(day, time(hour, minute), tzinfo=NEW_YORK)


class FixedClock:
    def __init__(self, moment: datetime = NOW) -> None:
        self.moment = moment

    async def now(self, conn: AsyncConnection) -> datetime:  # noqa: ARG002
        return self.moment

    def advance(self, by: timedelta) -> None:
        self.moment += by


@dataclass(frozen=True)
class World:
    """Providers work 09:00 to 17:00 every day; the service takes 30 minutes plus 15."""

    tenant: UUID
    providers: tuple[UUID, ...]
    service: UUID
    customer: UUID


async def run(engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with engine.begin() as conn:
        result = await conn.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


async def build_world(engine: AsyncEngine, providers: int = 3) -> World:
    made = World(uuid4(), tuple(sorted(uuid4() for _ in range(providers))), uuid4(), uuid4())
    async with engine.begin() as conn:
        tenant = {"t": made.tenant}
        await conn.execute(
            text("INSERT INTO tenants (id, name, time_zone) VALUES (:t, 'Test', :zone)"),
            {**tenant, "zone": NEW_YORK.key},
        )
        await conn.execute(
            text("""
                INSERT INTO services (id, tenant_id, name, duration_minutes, buffer_minutes)
                VALUES (:s, :t, 'Session', 30, 15)
            """),
            {**tenant, "s": made.service},
        )
        await conn.execute(
            text("""
                INSERT INTO customers (id, tenant_id, name, phone)
                VALUES (:c, :t, 'Test Caller', '555-0100')
            """),
            {**tenant, "c": made.customer},
        )
        for number, provider in enumerate(made.providers):
            row = {**tenant, "p": provider, "s": made.service}
            await conn.execute(
                text("INSERT INTO providers (id, tenant_id, name) VALUES (:p, :t, :name)"),
                {"p": provider, **tenant, "name": f"Provider {number}"},
            )
            await conn.execute(text("INSERT INTO provider_services VALUES (:t, :p, :s)"), row)
            await conn.execute(
                text("""
                    INSERT INTO availability_rules
                      (id, tenant_id, provider_id, rrule, first_day, opens, closes)
                    VALUES (:id, :t, :p, 'FREQ=DAILY', '2027-01-01', '09:00', '17:00')
                """),
                {"id": uuid4(), "p": provider, **tenant},
            )
    return made


OVERLAPS = """
    SELECT a.id, b.id FROM appointments a JOIN appointments b
      ON a.provider_id = b.provider_id AND a.id < b.id AND a.blocked && b.blocked
    WHERE a.tenant_id = :tenant
      AND a.status IN ('held', 'confirmed') AND b.status IN ('held', 'confirmed')
"""
