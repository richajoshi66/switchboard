"""Finding free slots. Read-only and lock-free: an answer may be stale a moment later,
which is why holding a slot checks again."""

from datetime import date, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from switchboard.scheduling import repository
from switchboard.scheduling.availability import closures, open_windows
from switchboard.scheduling.intervals import Interval
from switchboard.scheduling.models import Offer, Slot
from switchboard.scheduling.slots import generate


def days_around(span: Interval) -> tuple[date, date]:
    """Local dates that could touch the span in any time zone."""
    return span.start.date() - timedelta(days=1), span.end.date() + timedelta(days=1)


def offered(
    offer: Offer, span: Interval, busy: list[Interval], not_before: datetime
) -> list[Interval]:
    """One provider's slots that start within the span."""
    first, last = days_around(span)
    windows = open_windows(offer.rules, offer.exceptions, offer.zone, first, last)
    closed = closures(offer.exceptions, offer.zone)
    slots = generate(windows, closed, busy, offer.shape, max(not_before, span.start))
    return [slot for slot in slots if slot.start < span.end]


async def find_slots(
    conn: AsyncConnection,
    tenant_id: UUID,
    service_id: UUID,
    span: Interval,
    now: datetime,
    limit: int = 3,
    provider_id: UUID | None = None,
) -> list[Slot]:
    """The earliest free slots, one per start time (the first provider by name)."""
    offers = await repository.offers(conn, tenant_id, service_id, days_around(span), provider_id)
    if not offers:
        return []
    # An appointment starting inside the span can end, with its buffer, after it.
    longest = max(offer.shape.duration + offer.shape.buffer for offer in offers)
    taken = await repository.busy(
        conn, [o.provider_id for o in offers], Interval(span.start, span.end + longest), now
    )
    by_start: dict[datetime, Slot] = {}
    for offer in offers:
        for during in offered(offer, span, taken.get(offer.provider_id, []), now):
            by_start.setdefault(during.start, Slot(offer.provider_id, during))
    return [by_start[start] for start in sorted(by_start)[:limit]]
