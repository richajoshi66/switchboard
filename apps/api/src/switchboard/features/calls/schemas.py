"""What crosses the wire."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Language = Literal["en", "hi"]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartCall(Request):
    tenant_id: UUID
    language: Language


class Service(BaseModel):
    id: UUID
    name: str
    minutes: int


class Call(BaseModel):
    id: UUID
    business: str
    today: str
    services: list[Service]


class FindSlots(Request):
    service_id: UUID
    when: Text  # the caller's own words: "next Friday after work"


class SlotOut(BaseModel):
    provider_id: UUID
    provider: str
    starts_at: datetime
    spoken: str


class Found(BaseModel):
    understood_as: str
    # They said "next Friday" and a nearer Friday exists.
    or_did_they_mean: str | None
    # False when nothing fits and these are the nearest times instead.
    matches_request: bool
    slots: list[SlotOut]


class Hold(Request):
    service_id: UUID
    provider_id: UUID
    starts_at: AwareDatetime


class Person(Request):
    name: Text
    date_of_birth: date


class Confirm(Person):
    phone: Annotated[str, StringConstraints(pattern=r"^\+?[0-9 -]{4,20}$")]


class Move(Request):
    starts_at: AwareDatetime
    provider_id: UUID | None = None


class AppointmentOut(BaseModel):
    id: UUID
    status: str
    service: str
    provider_id: UUID
    provider: str
    starts_at: datetime
    spoken: str
    hold_expires_at: datetime | None


class Identity(BaseModel):
    verified: bool
    attempts_left: int


class Handoff(Request):
    reason: Literal["asked", "emergency", "identity", "repeated_failure", "other"]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=1000)]


class Event(Request):
    kind: Literal["caller", "agent", "tool", "timing"]
    body: dict[str, Any]


class End(Request):
    outcome: Literal["booked", "changed", "cancelled", "handed_off", "answered", "abandoned"]


class Problem(BaseModel):
    code: str
    message: str
    alternatives: list[SlotOut] = []
