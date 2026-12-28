# 5. Local speech, and what it costs

Date: 2026-12-28. Status: accepted for development. The public demo is open.

## Context

The agent must hear and speak English and Hindi. The budget is free tiers and models that run on a laptop CPU. The target is under 800 ms from the end of the caller's speech to the first audio, at the median.

## Options considered

1. **A hosted streaming service.** It transcribes while the caller talks, so little is left to do when they stop. It needs an account and spends a credit.
2. **Whisper `small` and Piper.** Of Piper's three Hindi voices, two are licensed for non-commercial use and the third's licence could not be opened.
3. **Whisper `small` (MIT) and Kokoro-82M (Apache-2.0).** Both cover both languages.

## Decision

Option 3 for development, behind two small interfaces (`Recognise` and `Synthesise`) so a hosted service can replace either.

- **Whisper does not pay for silence.** It is built for 30-second windows, and faster-whisper pads each turn to that length. `Ears` encodes the turn plus one second, and at least seven. In trials on 20 lines, windows under seven seconds made Whisper repeat itself.
- **Loops are caught.** If a transcript has more words than anyone can say in that time, or a phrase that comes straight back, the turn is heard again on the full window. If it still loops, the agent is told nothing was heard.
- **The first clause is spoken while the rest is made.**
- **Kokoro gets four threads.** With the default, every core, the same clause took between 1.0 s and 2.4 s.

## Measured

`scripts/bench_speech.py` on a laptop (Intel i7-1355U, other programs running), written to [`results/speech.json`](../../apps/agent/results/speech.json). Kokoro speaks 10 caller lines per language and Whisper hears them.

| | English | Hindi |
|---|---|---|
| Hearing a turn, median (slowest) | 0.81 s (0.84 s) | 1.18 s (6.90 s, after a loop) |
| The same on the full window, median | 4.10 s | 4.75 s |
| First clause ready, median | 1.58 s | 1.80 s |
| Words wrong | 0 of 50 | **24 of 48** |
| Words wrong on the full window | 0 of 50 | 22 of 48 |

**The 800 ms target is missed on this machine.** Hearing and the first clause take 2.4 s in English and 3.0 s in Hindi, before the model has thought and before the silence that shows the caller has finished.

**Hindi recognition is not good enough to book with.** A plain "हाँ" (yes) came back as "हाई". The full window does little better, so the short one is not the cause. Some errors are spellings of the right word, and some may come from the synthetic voice; the count does not separate them.

## Consequences

- A misheard "yes" must never confirm a booking. The read-back gate has to ask again unless the answer is clear.
- Synthetic lines are cleaner than a phone call. These word errors are a floor.
- CI has no models. It tests the window, the loop detector and the clauses with fakes, not the recognition.
- Kokoro's Python package depends on phonemizer and espeak-ng, which are GPL-3.0. They sit in an optional dependency group, and nothing in this repository copies them.
