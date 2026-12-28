"""A shop with one provider, a scripted model, and a look at what the database holds."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx2
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from switchboard_agent.booking_api import BookingApi
from switchboard_agent.conversation import Conversation
from switchboard_agent.model import Content, ModelUnavailableError
from switchboard_agent.phrases import Language

TOKEN = "a-token-only-the-tests-use"  # noqa: S105


class FixedClock:
    """Wednesday 10 March 2027, 10:00 in New York."""

    def __init__(self) -> None:
        self.moment = datetime(2027, 3, 10, 15, 0, tzinfo=UTC)

    async def now(self, conn: AsyncConnection) -> datetime:  # noqa: ARG002
        return self.moment


@dataclass
class Shop:
    tenant: UUID
    engine: AsyncEngine
    http: httpx2.AsyncClient
    clock: FixedClock

    async def rows(self, sql: str) -> list[tuple[Any, ...]]:
        async with self.engine.connect() as conn:
            found = await conn.execute(text(sql), {"t": self.tenant})
            return [tuple(row) for row in found]

    async def bookings(self) -> list[tuple[Any, ...]]:
        """Customer and local start time of every confirmed appointment."""
        return await self.rows("""
            SELECT c.name, to_char(lower(a.during) AT TIME ZONE 'America/New_York', 'Dy HH24:MI')
            FROM appointments a JOIN customers c ON c.id = a.customer_id
            WHERE a.tenant_id = :t AND a.status = 'confirmed' ORDER BY lower(a.during)
        """)

    async def call(self, *turns: Any, language: Language = "en") -> tuple[Conversation, "Script"]:
        api, intro = await BookingApi.start(self.http, str(self.tenant), language)
        script = Script(*turns)
        return Conversation(api, script, intro, language), script


async def open_shop(engine: AsyncEngine, http: httpx2.AsyncClient, clock: FixedClock) -> Shop:
    tenant, provider, service = uuid4(), uuid4(), uuid4()
    async with engine.begin() as conn:
        for sql in (
            "INSERT INTO tenants VALUES (:t, 'Test Studio', 'America/New_York', '{en,hi}')",
            "INSERT INTO providers VALUES (:p, :t, 'Maya')",
            "INSERT INTO services VALUES (:s, :t, 'Session', 30, 0, 30)",
            "INSERT INTO provider_services VALUES (:t, :p, :s)",
            "INSERT INTO availability_rules VALUES (gen_random_uuid(), :t, :p, 'FREQ=DAILY',"
            " '2027-01-01', NULL, '09:00', '17:00')",
        ):
            names = {"t": tenant, "p": provider, "s": service}
            used = {key: value for key, value in names.items() if f":{key}" in sql}
            await conn.execute(text(sql), used)
    return Shop(tenant, engine, http, clock)


def use(name: str, /, **given: Any) -> Content:
    return {"role": "model", "parts": [{"functionCall": {"name": name, "args": given}}]}


def say(words: str) -> Content:
    return {"role": "model", "parts": [{"text": words}]}


class Script:
    """A model that answers from a list, and fails when the list ends."""

    def __init__(self, *turns: Content) -> None:
        self.turns = list(turns)
        self.asked: list[dict[str, Any]] = []

    async def answer(self, request: dict[str, Any]) -> Content:
        self.asked.append({**request, "contents": list(request["contents"])})
        if not self.turns:
            raise ModelUnavailableError("the script ended")
        return self.turns.pop(0)


ANITA = {"name": "Anita Rao", "date_of_birth": "1990-05-03"}
BOOK_TEN = [
    use("find_slots", service="Session", when="Friday at ten"),
    say("Friday at ten is free. Shall I hold it?"),
    use("hold_slot", slot=1),
    say("Who is it for?"),
    use("read_back_booking", **ANITA, phone="555 0142"),
]
