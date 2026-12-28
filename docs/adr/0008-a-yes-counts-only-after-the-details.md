# 8. A yes counts only after the details were heard

Date: 2026-12-28. Status: accepted.

## Context

ADR 7 makes a clear yes the only way to change a booking. In text, the yes always follows the read-back. On a phone, people talk at any moment. A "yes" can arrive while the model is still thinking, before the details were spoken, or over the first words of them. Neither one agrees to the details.

The call also needs a transport, and all speech has to stay on this laptop.

## Options considered

For the yes:

1. **Make read-backs uninterruptible.** Safe, but a caller who hears a wrong name must sit through the rest.
2. **Accept any yes once the read-back has started.** Natural, and wrong in exactly the cases above.
3. **Track whether the details played to the end.**

For LiveKit:

1. **Its standard pipeline**, with our model as its language model. It may cancel an answer that is under way when the caller speaks, and ours may be making a booking.
2. **LiveKit for audio only.** It decides when the caller has stopped and when they interrupt. Each turn goes to our own code.

## Decision

Option 3, on LiveKit for audio only.

- The read-back plays as two pieces: the details, then the question. A yes counts once the details have played to the end. Talking over the question is fine.
- If the details were cut off, a yes repeats them, and the repeat cannot be interrupted. Anything other than a yes goes to the model as usual.
- Turns are handled one at a time, and one that has started always finishes, even if the line drops.
- The Yes and No buttons on the page sit beside the written details and carry the id of that change. A button for an older change does nothing.
- `phone.py` holds these rules and knows nothing about LiveKit, so CI tests them. `room.py` is the thin LiveKit part.
- LiveKit's "adaptive" interruptions and its turn detector are off, because they would use LiveKit Cloud. Silero, running locally, detects speech.

## Consequences

- The buttons are the way out when Hindi recognition fails on a single word.
- CI does not run `room.py`, `desk.py` or the page. `scripts/call_check.py` does, with a synthetic caller over a real LiveKit server.
- One call at a time. The speech models take most of a laptop's processor.
- The media port listens on the laptop's network address, because WebRTC clients do not use loopback. Joining needs a token made for that call. Everything else listens on 127.0.0.1.
