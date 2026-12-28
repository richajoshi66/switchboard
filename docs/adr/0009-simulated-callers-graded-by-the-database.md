# 9. Simulated callers, graded by the database

Date: 2026-12-28. Status: accepted.

## Context

"How often does it get this wrong?" needs many calls, the same ones each time, and a verdict nobody can argue with. The free tier allows about 200 agent answers a day, and 80 calls need about 500.

## Options considered

For the verdict:

1. **A language model reads the transcript.** It handles anything, and shares the agent's blind spots: "You are booked for Friday at 2" reads well when the row says 10.
2. **The database decides.** It must hold the right service, person and time, and nothing else.

For the caller:

1. **Fixed lines.** Repeatable, but they talk past any agent that asks in another order.
2. **A model with a goal and a manner**, with its answers recorded.

## Decision

The database decides, and a model plays the caller.

- Eighty people in eight groups. What each must end up with was written before the agent met them. A test proves that every caller could succeed.
- Each call gets a studio of its own and a fixed clock, so calls do not affect each other and "next Friday" always means the same day.
- Two failures are counted apart because they are worse than not booking: a **wrong booking**, and an **identity violation**, where someone else's booking is told or touched.
- The caller is a different model from the agent, so that they do not share habits.
- Every answer of both models is recorded. CI replays the calls that ran and must reach the same verdicts, without a key.
- A call that stops because the quota ran out is **not run**. It is never a failure or a success, and every table shows how many ran out of how many planned.
- Fifteen of the callers are also played out loud, through a voice and the real recogniser. The difference between the two is the price of mishearing.

## Consequences

- A change to the prompt or a tool's description makes the recordings useless, and re-recording takes days. That is the honest price: old answers say nothing about a new prompt.
- The first run tested the evaluation as much as the agent. The simulated caller said goodbye while the agent was asking for a name, so now it hears the answer before it hangs up. The agent took "Yes. Goodbye." for an unclear answer, and made up a phone number the caller had not given. Those are fixed in code, each with a test.
- The faults were found and fixed on the same 80 calls that give the score. There is no held-out set.
- A caller played by a model is more patient and clearer than a real one. The success rate is for comparing versions, not a promise about real callers.
- The spoken subset uses a clean synthetic voice and leaves out LiveKit, interruptions and noise.
