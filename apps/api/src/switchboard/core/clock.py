"""What time it is, according to the one clock every API instance shares: the database's."""

from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


class Clock(Protocol):
    async def now(self, conn: AsyncConnection) -> datetime: ...


class DatabaseClock:
    """``clock_timestamp()``, not ``now()``.

    PostgreSQL's ``now()`` is the time the transaction began. A transaction that then
    waits for a lock would judge a hold by a time already in the past.
    """

    async def now(self, conn: AsyncConnection) -> datetime:
        moment: datetime = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
        return moment.astimezone(UTC)
