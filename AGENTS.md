# Working in this repository

Rules for anyone changing this code, human or AI assistant. Every rule names the check that enforces it. A rule without a check is only a wish: add the check first, then the rule.

How the system works is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The decisions that rejected a reasonable alternative are in [docs/adr/](docs/adr/).

## Layout

```text
apps/api/
├── src/switchboard/
│   ├── core/              # settings.py: the only reader of the environment;
│   │                      # clock.py: the only reader of the time
│   ├── main.py demo.py    # the API; two fictional businesses
│   ├── features/calls/    # routes, rules and SQL for one phone call
│   ├── features/console/  # the public calendar, and what staff see and do
│   └── scheduling/
│       ├── intervals.py localtime.py availability.py slots.py dates.py spoken.py   # pure
│       ├── search.py      # finding free slots, read-only
│       ├── booking.py     # the four transactions
│       ├── repository.py  # the SQL, and the only writer of appointments
│       └── models.py errors.py
├── migrations/            # Alembic, plain SQL
├── scripts/               # check_architecture.py, dev_db.py, race.py
└── tests/                 # unit/, db/ (real PostgreSQL), guardrails/ (canaries)
apps/agent/
├── src/switchboard_agent/
│   ├── conversation.py    # one call: turns, tools, read-back, the change itself
│   ├── guards.py phrases.py                # pure: what counts as yes; what code says
│   ├── tools.py prompts/  # what the model is told
│   ├── model.py booking_api.py settings.py # Gemini with recordings; the booking API
│   ├── phone.py           # the call out loud: interruptions, timings, the log
│   ├── room.py desk.py limits.py           # LiveKit, the web server, who may call
│   ├── serve.py           # the hosted demo: everything in one process
│   └── speech/            # hearing.py, speaking.py, text.py (pure)
├── evals/                 # 80 simulated callers, graded by the database
├── scripts/               # fetch_models.py, bench_speech.py,
│                          # demo.py (the whole stack), call_check.py (a synthetic caller)
├── recordings/            # the model's committed answers
├── results/               # committed measurements
└── models.lock.json       # the SHA-256 of every downloaded file
apps/web/                  # React: call, recorded calls, results, staff console
deploy/                    # the container and its smoke test
```

## Rules

| # | Rule | Enforced by |
|---|---|---|
| 1 | Two active appointments for one provider never overlap, buffers included, whoever writes them | the `no_double_booking` constraint; `test_schema.py`, with a canary that drops it |
| 2 | Only `scheduling/repository.py` contains SQL that writes `appointments` | `appointments-one-writer` in `check_architecture.py`, with canaries |
| 3 | Every change locks its providers first, in id order, and reads the time after the wait | `test_concurrency.py`: opposite swaps do not deadlock; a hold that ran out during the wait is not confirmed |
| 4 | Every change carries an idempotency key and happens at most once per key | `test_booking.py`, `test_concurrency.py` |
| 5 | A refused change leaves nothing behind, and its key can be used again | `test_booking.py` |
| 6 | Only `core/clock.py` asks what time it is | `clock-is-injected`, with canaries |
| 7 | The modules that compute time and slots import no database, settings or transaction code | `pure-time`, with canaries |
| 8 | Only `core/settings.py` reads the environment | `env-only-in-settings`, with canaries |
| 9 | Imports are absolute and static | `no-relative-imports`, `no-dynamic-imports`, with canaries |
| 10 | Every architecture rule has a canary that keeps failing | `test_architecture_rules.py` |
| 11 | No naive datetimes | ruff `DTZ`; `Interval` refuses anything but UTC |
| 12 | A row cannot refer to another tenant's row | composite foreign keys; `test_schema.py` |
| 13 | The audit log is append-only | a trigger; `test_schema.py` |
| 14 | Migrations go down as well as up | `test_schema.py` |
| 15 | Database tests fail without a database; they are never skipped | `tests/conftest.py` |
| 16 | Code is lint-clean, formatted and passes mypy strict; coverage stays at or above 90% | `pr.yml`, `pyproject.toml` |
| 17 | No secrets in the repository, no dependency with a known vulnerability | gitleaks in pre-commit and CI; `pip-audit` in CI |
| 18 | A transcript that loops never reaches the conversation | `apps/agent/tests/test_speech.py` |
| 19 | Downloaded models match a committed checksum | `fetch_models.py` deletes the file and fails |
| 20 | A caller sees and changes only appointments of the person they verified as; three tries a call | `tests/api/test_calls.py` |
| 21 | A time phrase with any word left over is refused, never guessed | `test_dates.py` |
| 22 | Every API route but `/health` needs the service token | `tests/api/test_calls.py` |
| 23 | No booking is made, moved or cancelled without a clear yes to a read-back spoken by code | `apps/agent/tests/test_conversation.py`, with a random stand-in model |
| 24 | An emergency goes to a person without asking the model | `apps/agent/tests/test_conversation.py` |
| 25 | CI never calls the model; a request with no recording fails | `test_evaluation.py`, `test_model.py` |
| 26 | A yes counts only after the details played to the end, or from the button beside them | `apps/agent/tests/test_phone.py` |
| 27 | The published evaluation replays to the same verdicts, and a call the quota stopped is "not run" | `apps/agent/tests/test_evaluation.py` |
| 28 | The public calendar shows no names; staff routes need the staff token and refuse the agent's | `apps/api/tests/api/test_console.py` |
| 29 | A call is refused when the line is busy, the visitor has had three, or the day's minutes are gone | `apps/agent/tests/test_limits.py` |
| 30 | Emptying the demo refuses a database with any business that is not fictional | `apps/api/tests/db/test_demo.py` |
| 31 | Pages pass an automated accessibility check (axe, without colour contrast) | `apps/web/test/pages.test.tsx` |
| 32 | A phone number, or in English a name, that the caller has not said is refused | `test_guards.py`, `test_conversation.py` |

## Practice

- Work on a branch, open a pull request, and merge when CI is green.
- Before pushing, scan the commits for secrets: `uvx pre-commit run gitleaks-history --hook-stage manual`. The plain `gitleaks` hook sees staged changes only.
- The README claims only what CI enforces or a committed evaluation reproduces. Anything else is marked "not run yet".
- When you add a behaviour that protects a booking, break it on purpose once and see a test fail.
