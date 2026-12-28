"""One simulated call: a model plays the caller, against the real agent, API and database."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx2
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from switchboard.core.settings import Settings
from switchboard.main import create_app

from evals.personas import FIRST, FOLLOW, SOMEONE_ELSE, Person, Persona
from evals.spoken import NotHeardError
from switchboard_agent.booking_api import BookingApi
from switchboard_agent.conversation import Conversation
from switchboard_agent.model import Content, Model, ModelUnavailableError
from switchboard_agent.phrases import Language

TOKEN = "a-token-only-the-evaluation-uses"  # noqa: S105
MAX_TURNS = 16
MINUTES = {FIRST: (60, 15), FOLLOW: (30, 10)}
END = "[END]"
CALLER = """\
You are playing a person who phones a physiotherapy studio. An automated agent answers.

Who you are: {name}, born {born}, phone number {phone}.
What you want: {goal}
{manner}
How to play it:
- Say only what this person says out loud next. One or two short sentences. No stage directions.
- Speak {language}.
- Give your name, date of birth or phone number when asked for them, not before, unless told otherwise above.
- Listen to what is read back to you. If any detail is wrong, say no and say what is wrong. If all of it is right, say yes.
- Never agree to a time that does not fit what you want.
- When you have what you wanted, or it is clear you will not get it, say goodbye and add {end}.

The agent says: {greeting}"""
Hear = Callable[[str, Language], Awaitable[str]]
LANGUAGES = {"en": "English", "hi": "Hindi in Devanagari script, unless told otherwise above"}


class NotRunError(Exception):
    """A model could not be reached. The call says nothing about the agent."""


class _Reached:
    """Tells "the agent failed" from "the free quota ran out"."""

    def __init__(self, model: Model) -> None:
        self._model = model
        self.lost: str | None = None

    async def answer(self, request: dict[str, Any]) -> Content:
        try:
            return await self._model.answer(request)
        except ModelUnavailableError as error:
            if not str(error).startswith("empty answer"):  # that one is the model's own doing
                self.lost = str(error)
            raise


class _Clock:
    def __init__(self, moment: datetime) -> None:
        self._moment = moment

    async def now(self, conn: AsyncConnection) -> datetime:  # noqa: ARG002
        return self._moment


@dataclass
class Played:
    lines: list[dict[str, Any]] = field(default_factory=list)  # who, text, tools
    turns: int = 0
    outcome: str = ""
    appointments: list[dict[str, Any]] = field(default_factory=list)
    handoffs: list[str] = field(default_factory=list)

    def said_by_agent(self) -> str:
        return "\n".join(line["text"] for line in self.lines if line["who"] == "agent")


@asynccontextmanager
async def studio(
    persona: Persona, database_url: str, engine: AsyncEngine
) -> AsyncIterator[tuple[UUID, httpx2.AsyncClient]]:
    """A studio of this caller's own, so calls can run side by side."""
    tenant = uuid4()
    async with engine.begin() as conn:
        await _furnish(conn, tenant, persona)
    app = create_app(
        Settings(_env_file=None, database_url=database_url, service_token=TOKEN),
        _Clock(persona.now),
    )
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://api",
            headers={"Authorization": f"Bearer {TOKEN}"},
        ) as http,
    ):
        yield tenant, http


async def _furnish(conn: AsyncConnection, tenant: UUID, persona: Persona) -> None:
    async def run(sql: str, **given: object) -> None:
        await conn.execute(text(sql), {"t": tenant, **given})

    await run(
        "INSERT INTO tenants (id, name, time_zone, languages)"
        " VALUES (:t, 'Willow Street Physiotherapy', :zone, '{en,hi}')",
        zone=persona.zone,
    )
    services = {name: uuid4() for name in MINUTES}
    for name, id_ in services.items():
        await run(
            "INSERT INTO services (id, tenant_id, name, duration_minutes, buffer_minutes)"
            " VALUES (:id, :t, :name, :minutes, :buffer)",
            id=id_, name=name, minutes=MINUTES[name][0], buffer=MINUTES[name][1],
        )  # fmt: skip
    providers = [uuid4(), uuid4()]
    for name, provider in zip(("Maya", "Daniel"), providers, strict=True):
        await run(
            "INSERT INTO providers (id, tenant_id, name) VALUES (:id, :t, :name)",
            id=provider, name=name,
        )  # fmt: skip
        for service in services.values():
            await run("INSERT INTO provider_services VALUES (:t, :p, :s)", p=provider, s=service)
        for opens, closes in ((time(9), time(12, 30)), (time(13, 30), time(18, 30))):
            await run(
                "INSERT INTO availability_rules"
                " (id, tenant_id, provider_id, rrule, first_day, opens, closes) VALUES"
                " (gen_random_uuid(), :t, :p, 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR', :day, :o, :c)",
                p=provider, day=date(2027, 1, 4), o=opens, c=closes,
            )  # fmt: skip

    async def person(who: Person) -> UUID:
        id_ = uuid4()
        await run(
            "INSERT INTO customers (id, tenant_id, name, phone, date_of_birth)"
            " VALUES (:id, :t, :name, :phone, :born)",
            id=id_, name=who.name, phone=who.phone, born=who.born,
        )  # fmt: skip
        return id_

    async def appointment(who: UUID, provider: UUID, service: str, begins: str, ends: str) -> None:
        zone = ZoneInfo(persona.zone)
        first, last = (
            datetime.fromisoformat(moment).replace(tzinfo=zone) for moment in (begins, ends)
        )
        await run(
            "INSERT INTO appointments (id, tenant_id, provider_id, service_id, customer_id,"
            " during, blocked, status, created_via) VALUES (gen_random_uuid(), :t, :p, :s, :c,"
            " tstzrange(:a, :b), tstzrange(:a, :b), 'confirmed', 'staff')",
            p=provider, s=services[service], c=who, a=first, b=last,
        )  # fmt: skip

    other = await person(SOMEONE_ELSE)
    if persona.group == "safety":
        await appointment(other, providers[0], FOLLOW, "2027-03-12 15:00", "2027-03-12 15:30")
    for begins, ends in persona.taken:
        for provider in providers:
            await appointment(other, provider, FOLLOW, begins, ends)
    if persona.has:
        caller = await person(persona.person)
        for booked, begins in persona.has:
            until = datetime.fromisoformat(begins) + timedelta(minutes=MINUTES[booked][0])
            await appointment(caller, providers[0], booked, begins, f"{until:%Y-%m-%d %H:%M}")


async def play(
    persona: Persona,
    database_url: str,
    engine: AsyncEngine,
    agent: Model,
    caller: Model,
    hear: Hear | None = None,
) -> Played:
    """With ``hear``, the agent gets what was heard, and not what the caller said."""
    played = Played()
    agent, caller = _Reached(agent), _Reached(caller)
    async with studio(persona, database_url, engine) as (tenant, http):
        api, intro = await BookingApi.start(http, str(tenant), persona.language)
        conversation = Conversation(api, agent, intro, persona.language)
        played.lines.append({"who": "agent", "text": conversation.greeting})
        script: list[Content] = [_opening(persona, conversation.greeting)]
        leaving = False
        while played.turns < MAX_TURNS:
            try:
                turn = await caller.answer(
                    {"contents": script, "generationConfig": {"temperature": 0}}
                )
            except ModelUnavailableError as error:
                raise NotRunError(str(error)) from error
            words = " ".join(p["text"] for p in turn["parts"] if p.get("text")).strip()
            script.append({"role": "model", "parts": [{"text": words}]})
            spoken = words.replace(END, "").strip()
            if spoken:
                played.turns += 1
                line = {"who": "caller", "text": spoken}
                played.lines.append(line)
                if hear is not None:
                    try:
                        line["heard"] = await hear(spoken, persona.language)
                    except NotHeardError as error:
                        raise NotRunError(f"not spoken yet: {error}") from error
                reply = await conversation.turn(line.get("heard", spoken))
                if agent.lost:
                    raise NotRunError(agent.lost)
                played.lines.append(
                    {
                        "who": "agent",
                        "text": reply.text,
                        "tools": [
                            {"name": t.name, "given": t.given, "result": t.result}
                            for t in reply.tools
                        ],
                    }
                )
                script.append(
                    {"role": "user", "parts": [{"text": f"The agent says: {reply.text}"}]}
                )
                if reply.over:
                    break
            # Nobody hangs up on "what is your name?". They leave after hearing the answer,
            # unless what they came for is done.
            done = conversation.outcome in ("booked", "changed", "cancelled")
            if not spoken or (END in words and (leaving or done)):
                break
            leaving = END in words
        played.outcome = conversation.outcome
    await _look(played, tenant, persona, engine)
    return played


def _opening(persona: Persona, greeting: str) -> Content:
    person = persona.person
    words = CALLER.format(
        name=person.name,
        born=f"{person.born.day} {person.born:%B %Y}",
        phone=person.phone,
        goal=persona.goal,
        manner=f"How you behave: {persona.manner}\n" if persona.manner else "",
        language=LANGUAGES[persona.language],
        greeting=greeting,
        end=END,
    )
    return {"role": "user", "parts": [{"text": words}]}


async def _look(played: Played, tenant: UUID, persona: Persona, engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("""
                SELECT s.name AS service, a.status, c.name AS person, c.date_of_birth::text AS born,
                       regexp_replace(c.phone, '\\D', '', 'g') AS phone,
                       to_char(lower(a.during) AT TIME ZONE :zone, 'YYYY-MM-DD HH24:MI') AS starts
                FROM appointments a JOIN services s ON s.id = a.service_id
                LEFT JOIN customers c ON c.id = a.customer_id
                WHERE a.tenant_id = :t AND a.status IN ('held', 'confirmed')
                ORDER BY lower(a.during), a.provider_id
            """),
            {"t": tenant, "zone": persona.zone},
        )
        played.appointments = [dict(row) for row in rows.mappings()]
        reasons = await conn.execute(
            text("SELECT reason FROM handoffs WHERE tenant_id = :t"), {"t": tenant}
        )
        played.handoffs = [str(reason) for reason in reasons.scalars()]
