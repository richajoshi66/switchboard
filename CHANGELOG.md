# Changelog

## Unreleased

- The booking engine: schema, slot generation, and hold, confirm, reschedule and cancel.
- The booking API, scoped to phone calls, with an identity check, a strict date-phrase reader for English and Hindi, and two demo businesses.
- Phone calls from the browser over a local LiveKit server, with interruptions, Yes and No buttons, and timings for each stage. `demo.py` starts everything.
- The conversation, in text: the model proposes, code reads back and books. Five calls recorded with the real model and replayed in CI.
- Local speech in English and Hindi: Whisper with short windows and a loop detector, and Kokoro clause by clause.
