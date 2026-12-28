"""How much one public demo may be used. Kept in memory: a restart starts the day again."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date


@dataclass
class Limits:
    call_seconds: int = 180
    at_once: int = 1
    calls_per_visitor: int = 3
    minutes_a_day: int = 60
    _day: date | None = None
    _calls: Counter[str] = field(default_factory=Counter)
    _seconds: int = 0
    _talking: int = 0

    def refuse(self, visitor: str, today: date) -> str | None:
        """Why this visitor cannot call now, or None when their call has been counted.

        A call is charged its full length up front, so calls that overlap cannot overspend.
        """
        if today != self._day:
            self._day, self._seconds = today, 0
            self._calls.clear()
        if self._talking >= self.at_once:
            return "The line is busy. Try again in a few minutes."
        if self._calls[visitor] >= self.calls_per_visitor:
            return "You have made today's calls. The recorded calls are still here to listen to."
        if self._seconds + self.call_seconds > self.minutes_a_day * 60:
            return "Today's calls are used up. The recorded calls are still here to listen to."
        self._talking += 1
        self._calls[visitor] += 1
        self._seconds += self.call_seconds
        return None

    def ended(self, seconds: float) -> None:
        """Give back what the call did not use."""
        self._talking -= 1
        self._seconds = max(0, self._seconds - max(0, self.call_seconds - round(seconds)))
