# 6. The server decides, the model relays

Date: 2026-12-28. Status: accepted.

## Context

A language model will run the conversation. It can be talked into things, and it is unreliable at dates. Recognition is unreliable too, above all in Hindi (ADR 5). Whatever must be true cannot depend on a prompt.

## Options considered

1. **Tell the model the rules.** Works until it does not.
2. **Check in the agent process.** Better, but anything holding the API's token could skip it.
3. **Check in the API, per call.**

## Decision

Option 3. Every request names a phone call, and the server keeps what that call has earned.

- **Identity.** Listing, moving or cancelling a booking needs a verified name and date of birth. A call gets three tries, counted under a row lock so simultaneous guesses cannot share one. Two people with the same name and birthday cannot be told apart, so neither is let in.
- **Someone else's appointment** gives the same answer as one that does not exist.
- **A hold** can be confirmed only by the call that made it.
- **Dates.** The model passes the caller's words. `dates.py` reads English, Hindi and mixed phrases, and refuses if any word is left over: "not Friday" is an error, not Friday. "Next Friday" means next week's, and the nearer one is reported so the agent can ask.
- **Times are spoken by code.** Each slot carries the exact sentence to say, in the caller's language. When an autumn hour happens twice, the sentence names the zone.

## Consequences

- The strict parser refuses phrases a person would understand. The agent asks again; `test_dates.py` is where new phrases go.
- Name and date of birth are weak proof. Real use needs something the caller has, such as a code sent to their phone.
- Booking does not verify anyone. Giving a known name and birthday adds a booking under that person, but reveals nothing about them.
- The blueprint's `/v1/tenants/.../availability` and `/v1/holds` became routes under `/v1/calls/{id}`.
