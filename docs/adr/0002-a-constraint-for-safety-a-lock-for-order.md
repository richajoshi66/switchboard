# 2. A constraint for safety, a lock for order

Date: 2026-12-28. Status: accepted.

## Context

Two callers can ask for the same slot at the same moment. "Check that it is free, then insert" is wrong: both checks can pass before either insert.

## Options considered

1. **Check in the application, under a lock.** Right until one code path forgets the lock.
2. **SERIALIZABLE isolation.** Correct if every writer uses it, and every transaction must be ready to retry.
3. **An exclusion constraint alone.** Correct for every writer. PostgreSQL inserts the row first and then looks for conflicts, so two overlapping inserts can each find the other unfinished and wait for each other. That is a deadlock, which PostgreSQL breaks by killing one after `deadlock_timeout`, one second by default.
4. **The constraint, plus a lock on the provider's row before writing.**

## Decision

Option 4. The constraint is the guarantee, for any writer. The lock only makes the engine's own bookings queue, so losers get a conflict and not a deadlock.

The lock is `FOR NO KEY UPDATE`. Inserting an appointment takes a `FOR KEY SHARE` lock on its provider for the foreign key, and the stronger `FOR UPDATE` would block that for writers outside the engine. A move between providers locks both in id order. If the appointment changed provider while the request waited, it is refused, because locking a third provider then could break the order.

## Measured

`scripts/race.py` on a laptop (Intel i7-1355U, 24 GB, PostgreSQL 18 on Windows). All callers want one slot. Two runs of each.

| Callers | With the lock | Constraint alone |
|---|---|---|
| 10 | 0.10 s and 0.20 s | **9.13 s with 9 deadlocks**, and 0.12 s |
| 50 | 0.37 s and 0.37 s | 0.33 s and 0.32 s |
| 200 | 5.32 s and 3.01 s | 2.03 s and 1.93 s |

Exactly one caller was booked in every run. The constraint alone is often a little faster, and in one run of the six it took nine seconds and gave nine callers a database error. On a phone call, predictable wins.

## Consequences

- Bookings for one provider are serial. Different providers do not wait for each other.
- Searching takes no lock, so a slot offered to a caller may be gone when they choose it. Holding checks again, and a refusal carries alternatives.
