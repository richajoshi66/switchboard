"""HTTP routes. Thin: read the request, call the service, shape the answer."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from switchboard.features.calls import schemas
from switchboard.features.calls.service import Calls

router = APIRouter(prefix="/v1/calls", tags=["calls"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


def _calls(request: Request) -> Calls:
    calls: Calls = request.app.state.calls
    return calls


Service = Annotated[Calls, Depends(_calls)]


@router.post("", status_code=201)
async def start(body: schemas.StartCall, calls: Service) -> schemas.Call:
    return await calls.start(body.tenant_id, body.language)


@router.post("/{call_id}/slots")
async def find_slots(call_id: UUID, body: schemas.FindSlots, calls: Service) -> schemas.Found:
    return await calls.find_slots(call_id, body)


@router.post("/{call_id}/appointments", status_code=201)
async def hold(
    call_id: UUID, body: schemas.Hold, key: Key, calls: Service
) -> schemas.AppointmentOut:
    return await calls.hold(call_id, key, body)


@router.post("/{call_id}/appointments/{appointment_id}/confirm")
async def confirm(
    call_id: UUID, appointment_id: UUID, body: schemas.Confirm, key: Key, calls: Service
) -> schemas.AppointmentOut:
    return await calls.confirm(call_id, key, appointment_id, body)


@router.post("/{call_id}/identity")
async def verify(call_id: UUID, body: schemas.Person, calls: Service) -> schemas.Identity:
    return await calls.verify(call_id, body)


@router.get("/{call_id}/appointments")
async def my_appointments(call_id: UUID, calls: Service) -> list[schemas.AppointmentOut]:
    return await calls.my_appointments(call_id)


@router.patch("/{call_id}/appointments/{appointment_id}")
async def reschedule(
    call_id: UUID, appointment_id: UUID, body: schemas.Move, key: Key, calls: Service
) -> schemas.AppointmentOut:
    return await calls.reschedule(call_id, key, appointment_id, body)


@router.delete("/{call_id}/appointments/{appointment_id}")
async def cancel(
    call_id: UUID, appointment_id: UUID, key: Key, calls: Service
) -> schemas.AppointmentOut:
    return await calls.cancel(call_id, key, appointment_id)


@router.post("/{call_id}/handoff", status_code=204, response_class=Response)
async def hand_off(call_id: UUID, body: schemas.Handoff, calls: Service) -> None:
    await calls.hand_off(call_id, body)


@router.post("/{call_id}/events", status_code=204, response_class=Response)
async def add_event(call_id: UUID, body: schemas.Event, calls: Service) -> None:
    await calls.add_event(call_id, body)


@router.post("/{call_id}/end", status_code=204, response_class=Response)
async def end(call_id: UUID, body: schemas.End, calls: Service) -> None:
    await calls.end(call_id, body.outcome)
