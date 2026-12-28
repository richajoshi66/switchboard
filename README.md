# Switchboard

A voice front desk that cannot double-book, to be tested by simulated callers in English and Hindi.

**Status: you can call it from a browser on your own machine, speak, interrupt it, and book. It is slow to answer, and Hindi is unreliable. The 80-call evaluation, the staff console and a public deployment are not built yet.** Everything below describes what exists today.

| Headline metric | Result | How it is measured |
|---|---|---|
| Double-bookings when 200 callers ask for one slot at once | **0**: one booking, 199 clean refusals | [`test_concurrency.py`](apps/api/tests/db/test_concurrency.py), 200 open connections to a real PostgreSQL 18, on every pull request |
| Task success across 80 simulated calls | not run yet | milestone 3 |
| Wait from the caller's last word to the first sound of the answer | **Median 4.4 s in English (10 turns) and 4.9 s in Hindi (6 turns)**; slowest 8.1 s and 7.5 s. The 800 ms target is missed by a wide margin | [`call_check.py`](apps/agent/scripts/call_check.py): a synthetic caller over a real LiveKit server, all on one laptop CPU, with the free Gemini API. [Results](apps/agent/results/calls.json) |

## Why this exists

Small businesses that live by appointments lose bookings when nobody answers the phone. A voice agent can answer, but owners have two fair objections: it may book a slot that is already taken, and nobody can say how often it goes wrong. This project takes the first objection away in the database, and will answer the second with an evaluation.

## What works now

Every line is enforced by a test that runs in CI, except the timings and the audio connection itself, which `bench_speech.py`, `record_calls.py` and `call_check.py` run on a laptop.

- **Double-booking is impossible, not just avoided.** A PostgreSQL exclusion constraint refuses two active appointments for one provider at overlapping times, including the clean-up buffer after each. It holds for any writer. A canary test drops the constraint and shows the double booking landing ([ADR 2](docs/adr/0002-a-constraint-for-safety-a-lock-for-order.md)).
- **Losing a race is a clean answer.** Bookings for one provider queue on a row lock, so 199 of 200 callers are told "taken" with the next free times, instead of a database deadlock.
- **Holds run out by themselves.** A slot is held while the caller decides. An expired hold is released by the next booking that needs the time. There is no background job to fail.
- **Retries are safe.** Every change carries an idempotency key. The same request ten times at once books once, and a late retry cannot undo a newer change ([ADR 3](docs/adr/0003-idempotency-keys-for-every-change.md)).
- **A reschedule is one statement.** It takes the new time and frees the old one, or does neither.
- **Hours survive clock changes.** Slots are tested across spring and autumn changes in New York, Berlin and Lord Howe Island, which moves by 30 minutes. A one-hour visit is always one real hour ([ADR 4](docs/adr/0004-local-rules-real-slots.md)).
- **Random sequences match a model.** 80 generated sequences of up to 30 holds, confirms, moves, cancels, retries and waits run against the real database. After each step the answer and the stored rows must match a separate, simpler model.
- **Tenants are kept apart by foreign keys.** Each one carries the tenant, so a row cannot point into another business.
- **"Next Friday after work" is read by code, not by the model.** English, Hindi and mixed phrases. If any word is not understood it refuses instead of guessing.
- **Callers can touch only their own bookings.** The API ties every request to a phone call, gives three tries at name and date of birth, and answers "no such appointment" for other people's ([ADR 6](docs/adr/0006-the-server-decides-the-model-relays.md)).
- **The model cannot book.** It proposes; code reads the details back, code decides whether the answer was a clear yes, and code makes the change. 40 random conversations with a misbehaving stand-in model never change a booking without one ([ADR 7](docs/adr/0007-the-model-cannot-book.md)).
- **A yes counts only after the details were heard.** Said too early, or over the read-back, it repeats the details instead of booking. The Yes button on the page works only for the details beside it ([ADR 8](docs/adr/0008-a-yes-counts-only-after-the-details.md)).
- **Five recorded calls with the real model replay in CI without a key,** in English, Hindi and mixed speech, and must leave exactly the right bookings. They show the parts fit together; they are not a success rate.
- **Speech runs locally, in English and Hindi**, with Whisper and Kokoro. Encoding only what the caller said, and not 30 seconds of padding, cut hearing a turn from 4.1 s to 0.8 s. A detector catches Whisper repeating itself and listens again ([ADR 5](docs/adr/0005-local-speech-and-what-it-costs.md)).

## Run it locally

Requires [uv](https://docs.astral.sh/uv/) and PostgreSQL 18 binaries. No Docker, and no running PostgreSQL service is touched: the tests start a throwaway cluster in `apps/api/.data` on a free port.

```sh
cd apps/api
uv sync
uv run pytest
uv run python scripts/check_architecture.py
uv run python scripts/race.py        # the race for one slot, with and without the lock
uv run python scripts/dev_db.py stop
```

To run the API, put `SWITCHBOARD_DATABASE_URL` (printed by `dev_db.py start`) and `SWITCHBOARD_SERVICE_TOKEN` in `apps/api/.env`, then:

```sh
uv run alembic upgrade head
uv run python -m switchboard.demo    # two fictional businesses
uv run uvicorn --factory switchboard.main:create_app --port 0
```

To test the conversation, with the recorded model answers:

```sh
cd apps/agent
uv sync
uv run pytest
```

To record them again, about 30 calls to the free Gemini API:

```sh
uv run python scripts/record_calls.py --env-file path/to/.env    # GEMINI_API_KEY, or a name ending in it
```

To call it, you need Windows (the script fetches LiveKit's Windows server), a free Gemini API key and about 1.1 GB of disk:

```sh
cd apps/agent
uv sync --group speech
uv run python scripts/fetch_models.py      # pinned versions, checked against models.lock.json
uv run --group speech python scripts/demo.py --env-file path/to/.env    # then open the printed address
```

To measure it:

```sh
uv run --group speech python scripts/bench_speech.py
uv run --group speech python scripts/call_check.py --env-file path/to/.env    # three calls, about 25 model calls
```

## Limitations

- **Hindi recognition is poor:** 24 of 48 words wrong on clean synthetic speech, against 0 of 50 in English. In the measured Hindi call it booked 9:00 instead of 10:00, with the wrong birth year. The read-back said both, but the synthetic caller agrees to everything.
- **It answers slowly.** The largest part of the wait is the model, often called twice in a turn. Nothing fills the silence yet.
- **A vague yes can pick the wrong day.** Asked "Tuesday the 29th or the 5th?", a caller who just says "yes" gets whichever day the model picks. Only the read-back stands between that and a booking. In both measured English calls it was not the day this project's own rule for "next Tuesday" means.
- One call at a time.
- The words of a call go to Google's Gemini API. The audio does not leave the machine.
- Name and date of birth are weak proof of identity. Real use would need a code sent to the caller's phone.
- A provider's hours on one day cannot cross midnight; use two rules.
- If opening hours change after a booking, the booking stands. Nothing flags it for staff yet.
- The constraint covers overlaps only. "Inside opening hours" is checked by the application, under the lock.
- Bookings for one provider are handled one at a time. That suits a front desk, not a ticket sale.
- Fictional businesses and synthetic data only.

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Decision records](docs/adr/) · [Rules for contributors](AGENTS.md) · [Changelog](CHANGELOG.md) · [Security policy](SECURITY.md)
