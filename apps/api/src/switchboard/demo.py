"""Two fictional businesses, to show the engine is not tied to one trade.

    uv run python -m switchboard.demo

Safe to run again: rows that exist are left alone.
"""

import asyncio
from datetime import date, time
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from switchboard.core.settings import Settings

FIRST_DAY = date(2026, 1, 5)
WEEKDAYS = "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
SATURDAY = "FREQ=WEEKLY;BYDAY=SA"


def id_of(name: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"https://switchboard.example/{name}")


STUDIO, GARAGE = id_of("studio"), id_of("garage")
TENANTS = (
    (STUDIO, "Willow Street Physiotherapy", "America/New_York"),
    (GARAGE, "Banyan Road Garage", "Asia/Kolkata"),
)
# tenant, name, minutes, buffer after it
SERVICES = (
    (STUDIO, "First assessment", 60, 15),
    (STUDIO, "Follow-up session", 30, 10),
    (GARAGE, "Annual service", 120, 0),
    (GARAGE, "Oil change", 45, 15),
)
PROVIDERS = ((STUDIO, "Maya"), (STUDIO, "Daniel"), (GARAGE, "Bay one"), (GARAGE, "Bay two"))
# tenant, days, opens, closes
HOURS = (
    (STUDIO, WEEKDAYS, time(9), time(12, 30)),
    (STUDIO, WEEKDAYS, time(13, 30), time(18, 30)),
    (GARAGE, WEEKDAYS, time(9), time(19)),
    (GARAGE, SATURDAY, time(10), time(16)),
)
CUSTOMERS = (
    (STUDIO, "Asha Mehta", "555-0110", date(1988, 4, 12)),
    (GARAGE, "Vikram Sethi", "555-0120", date(1979, 11, 3)),
)


async def seed(engine: AsyncEngine) -> None:
    async def add(table: str, **row: object) -> None:
        columns, values = ", ".join(row), ", ".join(f":{name}" for name in row)
        await conn.execute(
            text(f"INSERT INTO {table} ({columns}) VALUES ({values}) ON CONFLICT DO NOTHING"),  # noqa: S608
            row,
        )

    async with engine.begin() as conn:
        for id_, name, zone in TENANTS:
            await add("tenants", id=id_, name=name, time_zone=zone, languages=["en", "hi"])
        for tenant, name, minutes, buffer in SERVICES:
            await add(
                "services", id=id_of(name), tenant_id=tenant, name=name,
                duration_minutes=minutes, buffer_minutes=buffer,
            )  # fmt: skip
        for tenant, name in PROVIDERS:
            await add("providers", id=id_of(name), tenant_id=tenant, name=name)
            for owner, service, _, _ in SERVICES:
                if owner == tenant:
                    await add(
                        "provider_services", tenant_id=tenant, provider_id=id_of(name),
                        service_id=id_of(service),
                    )  # fmt: skip
            for n, (owner, days, opens, closes) in enumerate(HOURS):
                if owner == tenant:
                    await add(
                        "availability_rules", id=id_of(f"{name}/{n}"), tenant_id=tenant,
                        provider_id=id_of(name), rrule=days, first_day=FIRST_DAY,
                        opens=opens, closes=closes,
                    )  # fmt: skip
        for tenant, name, phone, born in CUSTOMERS:
            await add(
                "customers", id=id_of(name), tenant_id=tenant, name=name, phone=phone,
                date_of_birth=born,
            )  # fmt: skip


async def start_over(engine: AsyncEngine) -> None:
    """Empty the database, transcripts included, and seed it. For the public demo's database
    only: it refuses when any business is not one of the fictional ones."""
    async with engine.begin() as conn:
        found = await conn.execute(text("SELECT id FROM tenants"))
        if strangers := set(found.scalars()) - {STUDIO, GARAGE}:
            raise SystemExit(f"this is not a demo database: {len(strangers)} other businesses")
        await conn.execute(text("TRUNCATE tenants CASCADE"))
    await seed(engine)


async def main() -> None:  # pragma: no cover - wiring
    url = Settings().database_url
    if url is None:
        raise SystemExit("SWITCHBOARD_DATABASE_URL is not set")
    engine = create_async_engine(url.get_secret_value())
    await seed(engine)
    await engine.dispose()
    print(f"studio {STUDIO}\ngarage {GARAGE}")


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main())
