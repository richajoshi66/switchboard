# 4. Rules in local time, slots in real time

Date: 2026-12-28. Status: accepted.

## Context

"Open at nine" is a statement about the clock on the wall. "One hour" is a statement about elapsed time. On two days a year in many places these disagree: a day has 23 or 25 hours, some wall times never happen and some happen twice.

## Options considered

1. **Store opening hours in UTC.** Nine o'clock drifts by an hour every spring.
2. **Generate slots in local time and convert each one.** On the short day it offers times that do not exist; on the long day it skips an hour that does.
3. **Convert only the ends of each opening window, then step through it in real time.**

## Decision

Option 3. Rules hold local times and an RFC 5545 recurrence for the days. Each window's ends become UTC instants, and slots step from its start in elapsed minutes.

`zoneinfo` answers silently for awkward times, so the policy is explicit:

- A time that never happens means the moment the clocks changed.
- A time that happens twice means the first one when opening and the last one when closing.

Recurrence rules may name days only. Hours inside a rule are refused, since `opens` and `closes` are the one place for them.

## Consequences

- In autumn there can be two different slots that both read "1:30". The agent will have to say which.
- Closures and bookings remove slots without shifting the rest, so times stay on a predictable grid.
- `tzdata` is a dependency, because Windows ships no zone database Python can read.
