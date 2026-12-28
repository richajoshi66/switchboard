# 10. A public demo that cannot run away

Date: 2026-12-28. Status: accepted.

## Context

Anyone with the link can call. Speech takes most of a small machine, the model has a daily quota, and callers may say real names. The calendar is worth showing to everyone, and the transcripts are not.

## Options considered

1. **Accounts.** They stop abuse, and most visitors.
2. **Limits in front of an open door**, with recorded calls for when it is shut.

For the staff console: the agent's own token, or a separate one. For old data: delete rows by age, or empty the whole database.

## Decision

- **Limits, checked before a call starts:** three minutes a call, one call at once, three calls a visitor a day, 60 minutes a day in all. The numbers are settings. A refused visitor is told why and pointed to the recorded calls.
- **Two tokens.** The agent's opens calls and never reaches a browser. The staff token opens transcripts and cancellations. Without one set, those routes refuse everyone.
- **The public calendar has no names**, only times and services.
- The desk passes on only `/v1/public/` and `/v1/staff/`, and only two headers. The agent's routes cannot be reached from outside.
- **The database is emptied every 24 hours**, bookings and transcripts together. It refuses if it finds a business that is not one of the two fictional ones, so pointing it at the wrong database does no harm.
- **One container** runs the site, the desk and the booking API, because free hosts run one.

## Consequences

- Limits are kept in memory. A restart forgets them, and two copies of the container would each have their own.
- The visitor is the last address in `X-Forwarded-For`. That is right behind exactly one proxy.
- If the container is stopped, nothing empties the database. The [deployment guide](../../deploy/README.md) says what to do.
