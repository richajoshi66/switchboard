# Changelog

## Unreleased

- The booking engine: schema, slot generation, and hold, confirm, reschedule and cancel.
- The booking API, scoped to phone calls, with an identity check, a strict date-phrase reader for English and Hindi, and two demo businesses.
- Phone calls from the browser over a local LiveKit server, with interruptions, Yes and No buttons, and timings for each stage. `demo.py` starts everything.
- The conversation, in text: the model proposes, code reads back and books.
- Local speech in English and Hindi: Whisper with short windows and a loop detector, and Kokoro clause by clause.
- An evaluation: 80 simulated callers graded by the database, 15 of them also out loud. Recorded, and replayed in CI.
- The site: the call page, recorded calls with sound, the results, and a staff console with live transcripts, handoffs and cancellations.
- Limits on calls, and a container for hosting. Not deployed.
- Shorter silences: prepared openings, and "One moment, please" when the model is slow.
- Fixed, found by the evaluation: "Yes. Goodbye." was not taken as a yes; "this Friday March 12th" was refused; the model could use a name or a phone number the caller had not said.
