# 3. Idempotency keys for every change

Date: 2026-12-28. Status: accepted.

## Context

A voice agent's tool calls get retried: a timeout, a dropped connection, a model that repeats itself. A retry must not act twice.

## Options considered

1. **A key column on `appointments`.** The first design. It covers holds only.
2. **Rely on changes being naturally repeatable.** Cancelling twice is harmless. Rescheduling is not: move to 11:00, reply lost; move to 13:00; then the first request is retried and moves the appointment back.
3. **A table of request keys**, covering every change.

## Decision

Option 3. `booking_requests` has one row per change that succeeded: tenant, key, a hash of the request, and the appointment. The key is claimed first, in the same transaction as the change.

- **Twins at the same moment.** The second insert waits for the first transaction. If that commits, it finds the row and returns the appointment. If that rolls back, it goes ahead.
- **A refusal is not remembered.** It rolls back with its key, so asking again later can succeed.
- **A key reused for a different request is an error**, caught by the hash.
- **A replay returns the appointment as it is now**, not a copy of the first answer. The agent should speak from the current truth.

## Consequences

- The table grows by a row per change. It needs a retention rule before real use.
- The foreign key to `appointments` is checked at commit, because the key is claimed before the appointment exists.
