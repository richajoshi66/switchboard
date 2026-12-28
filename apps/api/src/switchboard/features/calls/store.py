"""SQL for calls, customers and handoffs."""

import json
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

IDENTITY_ATTEMPTS = 3
# Names are compared without case or extra spaces.
_SAME_NAME = """regexp_replace(lower(trim(name)), '\\s+', ' ', 'g')
  = regexp_replace(lower(trim(:name)), '\\s+', ' ', 'g')"""


async def tenant(conn: AsyncConnection, id_: UUID) -> Row[Any] | None:
    found = await conn.execute(
        text("SELECT id, name, time_zone, languages FROM tenants WHERE id = :id"), {"id": id_}
    )
    return found.one_or_none()


async def services(conn: AsyncConnection, tenant_id: UUID) -> list[Row[Any]]:
    found = await conn.execute(
        text("SELECT id, name, duration_minutes FROM services WHERE tenant_id = :t ORDER BY name"),
        {"t": tenant_id},
    )
    return list(found.all())


async def names(conn: AsyncConnection, tenant_id: UUID) -> dict[UUID, str]:
    """Provider and service names by id."""
    found = await conn.execute(
        text("""
            SELECT id, name FROM providers WHERE tenant_id = :t
            UNION ALL SELECT id, name FROM services WHERE tenant_id = :t
        """),
        {"t": tenant_id},
    )
    return {row.id: row.name for row in found}


async def start_call(conn: AsyncConnection, tenant_id: UUID, language: str, now: datetime) -> UUID:
    id_ = uuid4()
    await conn.execute(
        text("""
            INSERT INTO calls (id, tenant_id, language, started_at)
            VALUES (:id, :t, :language, :now)
        """),
        {"id": id_, "t": tenant_id, "language": language, "now": now},
    )
    return id_


async def call(conn: AsyncConnection, id_: UUID, *, lock: bool = False) -> Row[Any] | None:
    found = await conn.execute(
        text(f"""
            SELECT c.id, c.tenant_id, c.language, c.started_at, c.ended_at, c.outcome,
                   c.identity_attempts, c.verified_customer_id, t.time_zone
            FROM calls c JOIN tenants t ON t.id = c.tenant_id
            WHERE c.id = :id {"FOR UPDATE OF c" if lock else ""}
        """),  # noqa: S608 - two fixed strings
        {"id": id_},
    )
    return found.one_or_none()


async def end_call(conn: AsyncConnection, id_: UUID, outcome: str, now: datetime) -> None:
    await conn.execute(
        text("UPDATE calls SET ended_at = :now, outcome = :outcome WHERE id = :id"),
        {"id": id_, "outcome": outcome, "now": now},
    )


async def matching_customers(
    conn: AsyncConnection, tenant_id: UUID, name: str, born: date
) -> list[UUID]:
    found = await conn.execute(
        text(f"""
            SELECT id FROM customers
            WHERE tenant_id = :t AND date_of_birth = :born AND {_SAME_NAME}
        """),  # noqa: S608 - a fixed string
        {"t": tenant_id, "name": name, "born": born},
    )
    return list(found.scalars())


async def add_customer(
    conn: AsyncConnection, tenant_id: UUID, name: str, born: date, phone: str
) -> UUID:
    id_ = uuid4()
    await conn.execute(
        text("""
            INSERT INTO customers (id, tenant_id, name, phone, date_of_birth)
            VALUES (:id, :t, :name, :phone, :born)
        """),
        {"id": id_, "t": tenant_id, "name": name, "phone": phone, "born": born},
    )
    return id_


async def record_attempt(conn: AsyncConnection, call_id: UUID, customer_id: UUID | None) -> None:
    await conn.execute(
        text("""
            UPDATE calls SET identity_attempts = identity_attempts + 1,
                             verified_customer_id = :customer
            WHERE id = :id
        """),
        {"id": call_id, "customer": customer_id},
    )


async def upcoming(
    conn: AsyncConnection, tenant_id: UUID, customer_id: UUID, now: datetime
) -> list[UUID]:
    found = await conn.execute(
        text("""
            SELECT id FROM appointments
            WHERE tenant_id = :t AND customer_id = :customer AND status = 'confirmed'
              AND lower(during) > :now
            ORDER BY lower(during)
        """),
        {"t": tenant_id, "customer": customer_id, "now": now},
    )
    return list(found.scalars())


async def held_in_call(conn: AsyncConnection, call_id: UUID, appointment_id: UUID) -> bool:
    found = await conn.execute(
        text("SELECT 1 FROM appointments WHERE id = :id AND call_id = :call"),
        {"id": appointment_id, "call": call_id},
    )
    return found.one_or_none() is not None


async def add_event(
    conn: AsyncConnection, tenant_id: UUID, call_id: UUID, kind: str, body: object, now: datetime
) -> None:
    await conn.execute(
        text("""
            INSERT INTO call_events (tenant_id, call_id, kind, body, at)
            VALUES (:t, :call, :kind, CAST(:body AS jsonb), :now)
        """),
        {"t": tenant_id, "call": call_id, "kind": kind, "body": json.dumps(body), "now": now},
    )


async def events(conn: AsyncConnection, call_id: UUID) -> list[Row[Any]]:
    found = await conn.execute(
        text("SELECT kind, body, at FROM call_events WHERE call_id = :call ORDER BY id"),
        {"call": call_id},
    )
    return list(found.all())


async def hand_off(
    conn: AsyncConnection, tenant_id: UUID, call_id: UUID, reason: str, summary: str, now: datetime
) -> None:
    """The first handoff of a call stands."""
    await conn.execute(
        text("""
            INSERT INTO handoffs (id, tenant_id, call_id, reason, summary, at)
            VALUES (:id, :t, :call, :reason, :summary, :now) ON CONFLICT (call_id) DO NOTHING
        """),
        {
            "id": uuid4(),
            "t": tenant_id,
            "call": call_id,
            "reason": reason,
            "summary": summary,
            "now": now,
        },
    )
