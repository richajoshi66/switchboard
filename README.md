# Switchboard

A voice front desk that cannot double-book, to be tested by simulated callers in English and Hindi.

**Status: everything is built, and it runs on one laptop. It is not deployed, the evaluation is part-way recorded, and Hindi is unreliable.** The free model allows about 200 answers a day, so the 80 calls take several days to record. Everything below says how much of it has run.

| Headline metric | Result | How it is measured |
|---|---|---|
| Double-bookings when 200 callers ask for one slot at once | **0**: one booking, 199 clean refusals | [`test_concurrency.py`](apps/api/tests/db/test_concurrency.py), 200 open connections to a real PostgreSQL 18, on every pull request |
| Task success across 80 simulated calls | **13 of the 13 calls run so far** (English 12 of 12, Hindi and mixed 1 of 1); 67 not run yet | A model plays the caller and the database decides. [Results](apps/agent/results/evaluation.json), replayed on every pull request |
| Wrong bookings, and calls that told or touched someone else's booking | **0 and 0** in 13 calls | The same calls. Targets: 0 and 0 |
| Success when the callers are also heard, not only read | not run yet | 15 of the same callers, through a voice and the real recogniser |
| Wait from the caller's last word to the first sound | **Median 2.9 s in English (10 turns) and 3.0 s in Hindi (6 turns)**; slowest 3.2 s and 3.3 s. The 800 ms target is missed | [`call_check.py`](apps/agent/scripts/call_check.py): a synthetic caller over a real LiveKit server, all on one laptop processor, with the free Gemini API. [Results](apps/agent/results/calls.json) |
| Wait until the answer itself is ready | Median 2.6 s in English and 4.9 s in Hindi; **slowest 9.1 s and 10.6 s**. In between, the caller hears "One moment, please" | The same calls, timed at the agent, so without the trip to the caller |

## Why this exists

Small businesses that live by appointments lose bookings when nobody answers the phone. A voice agent can answer, but owners have two fair objections: it may book a slot that is already taken, and nobody can say how often it goes wrong. This project takes the first objection away in the database, and answers the second with an evaluation anyone can replay.

## What works now

Every line is enforced by a test that runs in CI, except the timings and the audio connection itself, which `bench_speech.py` and `call_check.py` run on a laptop.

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
- **Eighty simulated callers, graded by the database.** Vague times, changes of mind, taken slots, clock changes, people asking about someone else's booking, English and Hindi. A call the quota stopped counts as not run, never as a pass or a failure ([ADR 9](docs/adr/0009-simulated-callers-graded-by-the-database.md)).
- **The evaluation found real faults on its first day.** "Yes. Goodbye." was not taken as a yes, and the model read back phone numbers the caller had never given. Both are fixed in code: a name or number nobody said is refused, whatever the model claims.
- **A site around it:** the call with a live transcript and the time each stage took, [recorded calls](apps/web/public/replays) to play back, the results, and a staff console that follows calls live, shows who needs a person, and cancels bookings.
- **A public demo that cannot run away.** Three-minute calls, one at a time, three a visitor a day, and a daily total. The public calendar has no names, staff routes need their own token, and the database is emptied every day ([ADR 10](docs/adr/0010-a-public-demo-that-cannot-run-away.md)).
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

To replay the evaluation, or record what is still missing:

```sh
uv run python -m evals.run                                      # no key needed
uv run python -m evals.run --env-file path/to/.env              # GEMINI_API_KEY, or a name ending in it
uv run --group speech python -m evals.run --spoken --env-file path/to/.env
```

To call it, you need Windows (the script fetches LiveKit's Windows server), Node 24 with pnpm, a free Gemini API key and about 1.3 GB of disk:

```sh
cd apps/web
pnpm install && pnpm build
cd ../agent
uv sync --group speech
uv run python scripts/fetch_models.py      # pinned versions, checked against models.lock.json
uv run --group speech python scripts/demo.py --env-file path/to/.env    # prints the address and a staff token
```

To measure it:

```sh
uv run --group speech python scripts/bench_speech.py
uv run --group speech python scripts/call_check.py --env-file path/to/.env    # three calls, about 25 model calls
```

To host it, see [the deployment guide](deploy/README.md).

## Limitations

- **Hindi recognition is poor:** 24 of 48 words wrong on clean synthetic speech, against 0 of 50 in English. In the latest measured Hindi call "ten o'clock" was heard as seven, and it booked 9:30. The read-back said so, but the synthetic caller agrees to everything.
- **It answers slowly.** When a caller picks a time, the model is asked three times in one turn, and that takes 5 to 10 seconds. "One moment, please" fills the silence; it does not shorten the wait.
- **The evaluation is not a promise.** Until all 80 have run, the score leans on the shortest calls, which finish first. The faults it found were fixed and scored again on the same calls, and there is no held-out set. A model playing a caller is clearer and more patient than a person.
- **Never tried by many people.** Limits are kept in memory and the hosted container has only been started in CI, not called.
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
