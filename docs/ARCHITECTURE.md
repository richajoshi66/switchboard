# Architecture

A booking engine over PostgreSQL, an HTTP API over that, a voice agent that uses the API, and a site. The API ties every request of the agent to one phone call ([ADR 6](adr/0006-the-server-decides-the-model-relays.md)). Neither the agent nor the staff console writes appointments itself.

```mermaid
flowchart LR
    V["Visitor's browser"] <-- "sound" --> L["LiveKit"]
    V -- "site, public calendar" --> D["desk.py<br/>limits"]
    T["Staff's browser"] -- "staff token" --> D
    L <-- "sound" --> A["Agent<br/>Whisper, conversation, Kokoro"]
    D -- "starts a call" --> A
    A -- "text" --> G["Gemini"]
    A -- "service token" --> API["Booking API"]
    D -- "public and staff routes only" --> API
    API --> E["Booking engine"] --> PG[("PostgreSQL")]
```

## Inside the booking engine

```mermaid
flowchart LR
    C["Caller of the engine"] --> B["booking.py<br/>hold, confirm, reschedule, cancel"]
    C --> S["search.py<br/>free slots, read-only"]
    B --> P["availability.py, slots.py, localtime.py<br/>pure: rules to slots"]
    S --> P
    B --> R["repository.py<br/>SQL"]
    S --> R
    R --> PG[("PostgreSQL<br/>no_double_booking")]
```

## The life of an appointment

```mermaid
stateDiagram-v2
    [*] --> held: hold
    held --> confirmed: confirm, before it expires
    held --> expired: someone needs the slot
    held --> cancelled: cancel
    confirmed --> confirmed: reschedule
    confirmed --> cancelled: cancel, before it starts
```

`completed` and `no_show` exist in the schema. Nothing sets them yet.

A hold is dead the moment `hold_expires_at` passes, even while its row still says `held`: searching ignores it and confirming refuses it. The row changes to `expired` only when another booking needs the time, inside that booking's transaction.

Each appointment stores two ranges. `during` is what the customer is told. `blocked` adds the service's buffer, and is what may not overlap.

## One transaction, step by step

1. **Claim the key.** Insert the idempotency key. If it exists, return that appointment as it is now. A twin request waits here until the first one ends.
2. **Lock the providers**, in id order. Others booking the same provider queue here.
3. **Read the time** from the database with `clock_timestamp()`. PostgreSQL's `now()` is when the transaction began, which is stale after a wait.
4. **Check** that the business offers that exact start.
5. **Release** expired holds in the way.
6. **Write.** The constraint has the last word. If it refuses, everything rolls back, the key included, and the caller gets the next three free times.
7. **Record** it in the audit log, in the same transaction.

## One turn of the conversation

```mermaid
flowchart TD
    H["What the caller said"] --> E{"Emergency?"}
    E -- yes --> P["A person takes over"]
    E -- no --> W{"Waiting for a yes?"}
    W -- "clear yes" --> D["Code makes the change<br/>and says it is done"]
    W -- "no, or something else" --> M["The model answers or calls tools"]
    W -- "not waiting" --> M
    M -- "proposes a change" --> R["Code reads the details back"]
    M -- speaks --> A["The caller hears it"]
    R --> A
```

On a call, `phone.py` plays the answers and tells the conversation whether the details were heard to the end. Until then a yes repeats them ([ADR 8](adr/0008-a-yes-counts-only-after-the-details.md)). `room.py` connects that to LiveKit, which carries the audio and decides when the caller has stopped.

The model has no path to "makes the change" that skips the caller ([ADR 7](adr/0007-the-model-cannot-book.md)).

## Where a caller's wait goes

Whisper hears the turn, the model answers (often twice, because a tool call comes first), and Kokoro makes the first clause. Two things shorten the silence:

- The sentences code always says begin the same way, so those openings are made once, at the start. "Let me read that back" plays at once, and covers the making of the rest.
- If the model has not answered after 1.5 seconds, the caller hears "One moment, please". The measurements report the first sound and the answer apart.

## The hard parts

- **Measuring a conversation:** [ADR 9](adr/0009-simulated-callers-graded-by-the-database.md).
- **A public demo that anyone can call:** [ADR 10](adr/0010-a-public-demo-that-cannot-run-away.md).

- **A model that must not be trusted with the last step:** [ADR 7](adr/0007-the-model-cannot-book.md).
- **Overlap under concurrency:** [ADR 2](adr/0002-a-constraint-for-safety-a-lock-for-order.md).
- **Retries that arrive late:** [ADR 3](adr/0003-idempotency-keys-for-every-change.md).
- **Days that are 23 or 25 hours long:** [ADR 4](adr/0004-local-rules-real-slots.md).
