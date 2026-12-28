"""The SQL. The only module that writes ``appointments`` (rule ``appointments-one-writer``)."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from switchboard.scheduling.availability import DayException, Rule
from switchboard.scheduling.intervals import Interval
from switchboard.scheduling.models import Action, Appointment, Channel, Offer
from switchboard.scheduling.slots import Shape

_COLUMNS = """id, provider_id, service_id, customer_id, status, hold_expires_at,
  lower(during) AS starts_at, upper(during) AS ends_at"""


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC)


def _appointment(row: Row[Any]) -> Appointment:
    return Appointment(
        id=row.id,
        provider_id=row.provider_id,
        service_id=row.service_id,
        customer_id=row.customer_id,
        during=Interval(_utc(row.starts_at), _utc(row.ends_at)),
        status=row.status,
        hold_expires_at=_utc(row.hold_expires_at) if row.hold_expires_at else None,
    )


async def claim_key(
    conn: AsyncConnection, tenant_id: UUID, key: str, fingerprint: str, appointment_id: UUID
) -> tuple[str, UUID] | None:
    """Claim an idempotency key, or return what it was first used for.

    A second request with the same key waits here until the first one ends: if that
    committed, this finds its row; if it rolled back, this one claims the key.
    """
    claimed = await conn.execute(
        text("""
            INSERT INTO booking_requests (tenant_id, idempotency_key, fingerprint, appointment_id)
            VALUES (:tenant_id, :key, :fingerprint, :appointment_id)
            ON CONFLICT DO NOTHING
        """),
        {
            "tenant_id": tenant_id,
            "key": key,
            "fingerprint": fingerprint,
            "appointment_id": appointment_id,
        },
    )
    if claimed.rowcount:
        return None
    first = await conn.execute(
        text("""
            SELECT fingerprint, appointment_id FROM booking_requests
            WHERE tenant_id = :tenant_id AND idempotency_key = :key
        """),
        {"tenant_id": tenant_id, "key": key},
    )
    row = first.one()
    return row.fingerprint, row.appointment_id


async def lock_providers(
    conn: AsyncConnection, tenant_id: UUID, provider_ids: Iterable[UUID]
) -> None:
    """Queue behind any other booking for these providers. Always in id order.

    NO KEY UPDATE, because inserting an appointment takes a KEY SHARE lock on its
    provider for the foreign key, and that must not wait for us.
    """
    await conn.execute(
        text("""
            SELECT id FROM providers
            WHERE tenant_id = :tenant_id AND id = ANY(CAST(:ids AS uuid[]))
            ORDER BY id FOR NO KEY UPDATE
        """),
        {"tenant_id": tenant_id, "ids": list(provider_ids)},
    )


async def appointment(conn: AsyncConnection, tenant_id: UUID, id_: UUID) -> Appointment | None:
    found = await conn.execute(
        text(f"SELECT {_COLUMNS} FROM appointments WHERE tenant_id = :tenant_id AND id = :id"),  # noqa: S608
        {"tenant_id": tenant_id, "id": id_},
    )
    row = found.one_or_none()
    return _appointment(row) if row else None


async def tenant_exists(conn: AsyncConnection, tenant_id: UUID) -> bool:
    found = await conn.execute(text("SELECT 1 FROM tenants WHERE id = :id"), {"id": tenant_id})
    return found.one_or_none() is not None


async def customer_exists(conn: AsyncConnection, tenant_id: UUID, id_: UUID) -> bool:
    found = await conn.execute(
        text("SELECT 1 FROM customers WHERE tenant_id = :tenant_id AND id = :id"),
        {"tenant_id": tenant_id, "id": id_},
    )
    return found.one_or_none() is not None


async def offers(
    conn: AsyncConnection,
    tenant_id: UUID,
    service_id: UUID,
    days: tuple[date, date],
    provider_id: UUID | None = None,
) -> list[Offer]:
    """Providers of a service with their hours between two local dates, by name."""
    who = await conn.execute(
        text("""
            SELECT p.id, t.time_zone, s.duration_minutes, s.buffer_minutes, s.step_minutes
            FROM provider_services ps
            JOIN providers p ON (p.tenant_id, p.id) = (ps.tenant_id, ps.provider_id)
            JOIN services s ON (s.tenant_id, s.id) = (ps.tenant_id, ps.service_id)
            JOIN tenants t ON t.id = ps.tenant_id
            WHERE ps.tenant_id = :tenant_id AND ps.service_id = :service_id
              AND (CAST(:provider_id AS uuid) IS NULL OR p.id = :provider_id)
            ORDER BY p.name, p.id
        """),
        {"tenant_id": tenant_id, "service_id": service_id, "provider_id": provider_id},
    )
    providers = who.all()
    scope = {
        "tenant_id": tenant_id,
        "ids": [row.id for row in providers],
        "first": days[0],
        "last": days[1],
    }
    rules: defaultdict[UUID, list[Rule]] = defaultdict(list)
    for row in await conn.execute(
        text("""
            SELECT provider_id, rrule, first_day, last_day, opens, closes FROM availability_rules
            WHERE tenant_id = :tenant_id AND provider_id = ANY(CAST(:ids AS uuid[]))
              AND first_day <= :last AND (last_day IS NULL OR last_day >= :first)
        """),
        scope,
    ):
        rules[row.provider_id].append(
            Rule(row.rrule, row.first_day, row.last_day, row.opens, row.closes)
        )
    exceptions: defaultdict[UUID, list[DayException]] = defaultdict(list)
    for row in await conn.execute(
        text("""
            SELECT provider_id, day, kind, starts, ends FROM availability_exceptions
            WHERE tenant_id = :tenant_id AND provider_id = ANY(CAST(:ids AS uuid[]))
              AND day BETWEEN :first AND :last
        """),
        scope,
    ):
        exceptions[row.provider_id].append(DayException(row.day, row.kind, row.starts, row.ends))
    return [
        Offer(
            provider_id=row.id,
            zone=ZoneInfo(row.time_zone),
            shape=Shape(
                duration=timedelta(minutes=row.duration_minutes),
                buffer=timedelta(minutes=row.buffer_minutes),
                step=timedelta(minutes=row.step_minutes),
            ),
            rules=tuple(rules[row.id]),
            exceptions=tuple(exceptions[row.id]),
        )
        for row in providers
    ]


async def busy(
    conn: AsyncConnection, provider_ids: Iterable[UUID], span: Interval, now: datetime
) -> dict[UUID, list[Interval]]:
    """Blocked spans of confirmed bookings and of holds that have not run out."""
    taken: defaultdict[UUID, list[Interval]] = defaultdict(list)
    for row in await conn.execute(
        text("""
            SELECT provider_id, lower(blocked) AS starts_at, upper(blocked) AS ends_at
            FROM appointments
            WHERE provider_id = ANY(CAST(:ids AS uuid[]))
              AND blocked && tstzrange(:starts_at, :ends_at)
              AND status IN ('held', 'confirmed')
              AND (status = 'confirmed' OR hold_expires_at > :now)
        """),
        {"ids": list(provider_ids), "starts_at": span.start, "ends_at": span.end, "now": now},
    ):
        taken[row.provider_id].append(Interval(_utc(row.starts_at), _utc(row.ends_at)))
    return taken


async def release_expired_holds(
    conn: AsyncConnection, tenant_id: UUID, provider_id: UUID, span: Interval, now: datetime
) -> None:
    """Free the holds in the way that ran out. No background job does this."""
    await conn.execute(
        text("""
            WITH released AS (
              UPDATE appointments SET status = 'expired', hold_expires_at = NULL
              WHERE tenant_id = :tenant_id AND provider_id = :provider_id
                AND status = 'held' AND hold_expires_at <= :now
                AND blocked && tstzrange(:starts_at, :ends_at)
              RETURNING tenant_id, id, provider_id, during
            )
            INSERT INTO audit_log (tenant_id, appointment_id, action, provider_id, during, at)
            SELECT tenant_id, id, 'expired', provider_id, during, :now FROM released
        """),
        {
            "tenant_id": tenant_id,
            "provider_id": provider_id,
            "starts_at": span.start,
            "ends_at": span.end,
            "now": now,
        },
    )


async def insert_hold(
    conn: AsyncConnection,
    tenant_id: UUID,
    hold: Appointment,
    blocked: Interval,
    created_via: Channel,
    call_id: UUID | None = None,
) -> None:
    await conn.execute(
        text("""
            INSERT INTO appointments (id, tenant_id, provider_id, service_id, during, blocked,
                                      status, hold_expires_at, created_via, call_id)
            VALUES (:id, :tenant_id, :provider_id, :service_id,
                    tstzrange(:starts_at, :ends_at), tstzrange(:starts_at, :blocked_until),
                    'held', :hold_expires_at, :created_via, :call_id)
        """),
        {
            "id": hold.id,
            "tenant_id": tenant_id,
            "provider_id": hold.provider_id,
            "service_id": hold.service_id,
            "starts_at": hold.during.start,
            "ends_at": hold.during.end,
            "blocked_until": blocked.end,
            "hold_expires_at": hold.hold_expires_at,
            "created_via": created_via,
            "call_id": call_id,
        },
    )


async def set_confirmed(
    conn: AsyncConnection, tenant_id: UUID, id_: UUID, customer_id: UUID
) -> None:
    await conn.execute(
        text("""
            UPDATE appointments
            SET status = 'confirmed', hold_expires_at = NULL, customer_id = :customer_id
            WHERE tenant_id = :tenant_id AND id = :id
        """),
        {"tenant_id": tenant_id, "id": id_, "customer_id": customer_id},
    )


async def set_cancelled(conn: AsyncConnection, tenant_id: UUID, id_: UUID) -> None:
    await conn.execute(
        text("""
            UPDATE appointments SET status = 'cancelled', hold_expires_at = NULL
            WHERE tenant_id = :tenant_id AND id = :id
        """),
        {"tenant_id": tenant_id, "id": id_},
    )


async def move(
    conn: AsyncConnection,
    tenant_id: UUID,
    id_: UUID,
    provider_id: UUID,
    during: Interval,
    blocked: Interval,
) -> None:
    """One statement: it takes the new time and frees the old one, or does neither."""
    await conn.execute(
        text("""
            UPDATE appointments
            SET provider_id = :provider_id,
                during = tstzrange(:starts_at, :ends_at),
                blocked = tstzrange(:starts_at, :blocked_until)
            WHERE tenant_id = :tenant_id AND id = :id
        """),
        {
            "tenant_id": tenant_id,
            "id": id_,
            "provider_id": provider_id,
            "starts_at": during.start,
            "ends_at": during.end,
            "blocked_until": blocked.end,
        },
    )


async def record(
    conn: AsyncConnection, tenant_id: UUID, done: Appointment, action: Action, now: datetime
) -> None:
    await conn.execute(
        text("""
            INSERT INTO audit_log (tenant_id, appointment_id, action, provider_id, during, at)
            VALUES (:tenant_id, :id, :action, :provider_id,
                    tstzrange(:starts_at, :ends_at), :now)
        """),
        {
            "tenant_id": tenant_id,
            "id": done.id,
            "action": action,
            "provider_id": done.provider_id,
            "starts_at": done.during.start,
            "ends_at": done.during.end,
            "now": now,
        },
    )
