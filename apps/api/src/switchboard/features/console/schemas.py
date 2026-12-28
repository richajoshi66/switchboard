"""What the staff console and the public calendar see."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class Business(BaseModel):
    id: UUID
    name: str
    time_zone: str


class CallRow(BaseModel):
    id: UUID
    language: str
    started_at: datetime
    ended_at: datetime | None
    outcome: str | None
    handoff_reason: str | None
    handoff_summary: str | None


class EventOut(BaseModel):
    id: int
    kind: str
    body: dict[str, Any]
    at: datetime


class CallDetail(CallRow):
    events: list[EventOut]


class Entry(BaseModel):
    id: UUID
    provider: str
    service: str
    status: str
    starts_at: datetime  # with the business's own offset
    ends_at: datetime
    customer: str | None  # never on the public calendar


class Calendar(BaseModel):
    first_day: date
    days: int
    time_zone: str
    providers: list[str]
    entries: list[Entry]


class Spread(BaseModel):
    p50: int
    p95: int


class Metrics(BaseModel):
    calls: int
    outcomes: dict[str, int]
    turns: int  # with a measured wait
    stages: dict[str, Spread]
