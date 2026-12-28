"""Routes for staff, and the calendar without names for everyone else."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse

from switchboard.features.console import schemas
from switchboard.features.console.service import Console


def _console(request: Request) -> Console:
    console: Console = request.app.state.console
    return console


Service = Annotated[Console, Depends(_console)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]
Days = Annotated[int, Query(ge=1, le=31)]

public = APIRouter(prefix="/v1/public", tags=["public"])
staff = APIRouter(prefix="/v1/staff", tags=["staff"])


@public.get("/businesses")
async def businesses(console: Service) -> list[schemas.Business]:
    return await console.businesses()


@public.get("/businesses/{tenant_id}/calendar")
async def public_calendar(
    tenant_id: UUID, console: Service, first_day: date | None = None, days: Days = 7
) -> schemas.Calendar:
    return await console.calendar(tenant_id, first_day, days, names=False)


@staff.get("/businesses/{tenant_id}/calendar")
async def calendar(
    tenant_id: UUID, console: Service, first_day: date | None = None, days: Days = 7
) -> schemas.Calendar:
    return await console.calendar(tenant_id, first_day, days, names=True)


@staff.get("/businesses/{tenant_id}/calls")
async def calls(
    tenant_id: UUID, console: Service, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[schemas.CallRow]:
    return await console.calls(tenant_id, limit)


@staff.get("/businesses/{tenant_id}/calls/{call_id}")
async def call(tenant_id: UUID, call_id: UUID, console: Service) -> schemas.CallDetail:
    return await console.call(tenant_id, call_id)


@staff.get("/businesses/{tenant_id}/calls/{call_id}/stream")
async def stream(
    tenant_id: UUID, call_id: UUID, console: Service, after: int = 0
) -> StreamingResponse:
    await console.call(tenant_id, call_id, after)  # a 404 now, not half way through a stream
    return StreamingResponse(
        console.follow(tenant_id, call_id, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@staff.get("/businesses/{tenant_id}/metrics")
async def metrics(tenant_id: UUID, console: Service) -> schemas.Metrics:
    return await console.metrics(tenant_id)


@staff.delete(
    "/businesses/{tenant_id}/appointments/{appointment_id}",
    status_code=204,
    response_class=Response,
)
async def cancel(tenant_id: UUID, appointment_id: UUID, key: Key, console: Service) -> None:
    await console.cancel(tenant_id, key, appointment_id)
