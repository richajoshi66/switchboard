"""Read-only SQL for the console. Changes go through the booking engine."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

STAGES = ("hearing_ms", "model_ms", "speaking_ms", "total_ms")
_CALL = """
    SELECT c.id, c.language, c.started_at, c.ended_at, c.outcome,
           h.reason AS handoff_reason, h.summary AS handoff_summary
    FROM calls c LEFT JOIN handoffs h ON h.call_id = c.id
"""


async def businesses(conn: AsyncConnection) -> list[Row[Any]]:
    return list(await conn.execute(text("SELECT id, name, time_zone FROM tenants ORDER BY name")))


async def zone(conn: AsyncConnection, tenant_id: UUID) -> str | None:
    found = await conn.execute(
        text("SELECT time_zone FROM tenants WHERE id = :t"), {"t": tenant_id}
    )
    return found.scalar_one_or_none()


async def calls(conn: AsyncConnection, tenant_id: UUID, limit: int) -> list[Row[Any]]:
    found = await conn.execute(
        text(f"{_CALL} WHERE c.tenant_id = :t ORDER BY c.started_at DESC, c.id LIMIT :limit"),
        {"t": tenant_id, "limit": limit},
    )
    return list(found)


async def call(conn: AsyncConnection, tenant_id: UUID, call_id: UUID) -> Row[Any] | None:
    found = await conn.execute(
        text(f"{_CALL} WHERE c.tenant_id = :t AND c.id = :id"), {"t": tenant_id, "id": call_id}
    )
    return found.one_or_none()


async def events(
    conn: AsyncConnection, tenant_id: UUID, call_id: UUID, after: int
) -> list[Row[Any]]:
    found = await conn.execute(
        text("""
            SELECT id, kind, body, at FROM call_events
            WHERE tenant_id = :t AND call_id = :call AND id > :after ORDER BY id
        """),
        {"t": tenant_id, "call": call_id, "after": after},
    )
    return list(found)


async def providers(conn: AsyncConnection, tenant_id: UUID) -> list[str]:
    found = await conn.execute(
        text("SELECT name FROM providers WHERE tenant_id = :t ORDER BY name"), {"t": tenant_id}
    )
    return list(found.scalars())


async def entries(
    conn: AsyncConnection, tenant_id: UUID, starts: datetime, ends: datetime, now: datetime
) -> list[Row[Any]]:
    """Active appointments. A hold that has run out is already free, whatever its row says."""
    found = await conn.execute(
        text("""
            SELECT a.id, p.name AS provider, s.name AS service, a.status, c.name AS customer,
                   lower(a.during) AS starts_at, upper(a.during) AS ends_at
            FROM appointments a
            JOIN providers p ON p.id = a.provider_id
            JOIN services s ON s.id = a.service_id
            LEFT JOIN customers c ON c.id = a.customer_id
            WHERE a.tenant_id = :t AND a.during && tstzrange(:starts, :ends)
              AND (a.status = 'confirmed' OR (a.status = 'held' AND a.hold_expires_at > :now))
            ORDER BY lower(a.during), p.name
        """),
        {"t": tenant_id, "starts": starts, "ends": ends, "now": now},
    )
    return list(found)


async def outcomes(conn: AsyncConnection, tenant_id: UUID) -> dict[str, int]:
    found = await conn.execute(
        text("""
            SELECT coalesce(outcome, 'in progress') AS outcome, count(*) AS calls
            FROM calls WHERE tenant_id = :t GROUP BY 1 ORDER BY 1
        """),
        {"t": tenant_id},
    )
    return {row.outcome: row.calls for row in found}


async def waits(conn: AsyncConnection, tenant_id: UUID) -> Row[Any]:
    """The spread of each stage, over turns whose whole wait was measured."""
    columns = ", ".join(
        f"percentile_disc(array[0.5, 0.95]) WITHIN GROUP (ORDER BY (body->>'{stage}')::int)"
        f" AS {stage}"
        for stage in STAGES
    )
    found = await conn.execute(
        text(f"""
            SELECT count(*) AS turns, {columns} FROM call_events
            WHERE tenant_id = :t AND kind = 'timing' AND body ? 'total_ms'
        """),  # noqa: S608 - fixed names
        {"t": tenant_id},
    )
    return found.one()
