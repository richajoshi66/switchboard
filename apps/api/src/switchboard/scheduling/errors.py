"""Why a booking request was refused. Each is an answer the agent can say out loud."""

from collections.abc import Sequence

from switchboard.scheduling.models import Slot


class BookingError(Exception):
    """Base class. The transaction was rolled back and nothing changed."""


class NotFoundError(BookingError):
    """No such appointment, customer, or provider offering that service, in this tenant."""


class NotOfferedError(BookingError):
    """The time is outside opening hours, off the slot grid, or in the past."""


class SlotTakenError(BookingError):
    """Someone else has that time. Carries the next free ones."""

    def __init__(self, alternatives: Sequence[Slot]) -> None:
        super().__init__("that time is already taken")
        self.alternatives = tuple(alternatives)


class HoldExpiredError(BookingError):
    """The hold ran out before it was confirmed."""


class WrongStateError(BookingError):
    """The appointment is not in a state that allows this change."""


class KeyReusedError(BookingError):
    """This idempotency key was already used for a different request."""
