# 7. The model cannot book

Date: 2026-12-28. Status: accepted.

## Context

ADR 6 keeps a call inside its own bookings. It does not stop a wrong booking for the right person: a name misheard, a slot misunderstood, or a model that announces "you're booked" when nothing happened. The caller has to agree to the exact details, and something has to check that they did.

## Options considered

1. **Tell the model to read the details back and wait for a yes.** The model then judges its own work, and can skip the step.
2. **Give the model a confirm tool that checks a flag.** The model still decides what counts as a yes.
3. **Give the model no tool that changes a booking.**

## Decision

Option 3. The model can find slots, hold one, and *propose* a booking, a move or a cancellation.

- **Code reads it back.** A proposal ends the model's turn. The details are spoken from a fixed sentence, filled from the database and the tool call, not from the model's words.
- **Code hears the answer.** `guards.answer()` returns yes, no or other from short word lists in English, Hindi and romanised Hindi. "Yes, but make it eleven" is not a yes. A short unclear answer is asked again once. Anything else drops the proposal and returns to the model.
- **Code makes the change**, with an idempotency key fixed when the proposal was made, and says it is done only after the API has said so.
- **Emergencies never reach the model.** A word list hands the call to a person at once. So do three refusals in a row, a model that fails, and a booking API that is down.
- **The model sees "slot 2", never an id**, so it cannot invent one that exists.

## Evidence

- 40 generated conversations in which a stand-in model calls random tools with random arguments: nothing is booked, moved or cancelled without a clear yes to the matching read-back.
- Five calls with fixed caller lines, written before `gemini-3.5-flash-lite` saw them, in English, Hindi and mixed speech. All five left the right bookings, in both of two runs. The second is committed and replayed in CI. Five calls show that the parts fit together. They are not a success rate; milestone 3 measures that.
- One answer from the model took 0.94 s at the median and 5.65 s at worst (30 answers, free tier). Turns that use a tool usually need two.

## Consequences

- The final yes costs no model call, so the last step of a booking is the fastest.
- The read-back is worded the same way every time. That is the price of it being exact.
- A yes phrased in a way the lists do not know is asked again. `test_guards.py` is where new phrases go.
- A misheard name can still be confirmed by a caller who is not listening.
- Recordings are matched on the whole request. Changing the prompt or a tool description means recording again, about 30 calls.
