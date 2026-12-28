"""What the booking engine takes and returns."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from switchboard.scheduling.availability import DayException, Rule
from switchboard.scheduling.intervals import Interval
from switchboard.scheduling.slots import Shape

Status = Literal["held", "confirmed", "cancelled", "expired", "completed", "no_show"]
Channel = Literal["voice", "staff", "api"]
Action = Literal["held", "confirmed", "rescheduled", "cancelled", "expired"]


@dataclass(frozen=True)
class Slot:
    provider_id: UUID
    during: Interval


@dataclass(frozen=True)
class Appointment:
    id: UUID
    provider_id: UUID
    service_id: UUID
    customer_id: UUID | None
    during: Interval
    status: Status
    hold_expires_at: datetime | None


@dataclass(frozen=True)
class Booking:
    """The appointment as it is now, and whether this request had already been done."""

    appointment: Appointment
    replayed: bool


@dataclass(frozen=True)
class Offer:
    """One provider doing one service: everything needed to compute its slots."""

    provider_id: UUID
    zone: ZoneInfo
    shape: Shape
    rules: tuple[Rule, ...]
    exceptions: tuple[DayException, ...]
