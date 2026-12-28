"""Play ``tests/recorded.py`` with the real model and record its answers.

    uv run python scripts/record_calls.py --env-file PATH [--budget 60] [names...]

Only requests not recorded yet are sent, so an interrupted run costs nothing to resume.
The key is read as GEMINI_API_KEY, or a name ending in it, and is never printed.
"""

import argparse
import asyncio
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "../api/scripts")]

from switchboard_agent.model import Budget, RecordedModel, gemini
from switchboard_agent.settings import AGENT_MODEL, require
from tests.conftest import database_url, shop
from tests.recorded import CALLS, RECORDINGS, play


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--budget", type=int, default=60)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    send = gemini(require("GEMINI_API_KEY", args.env_file))
    budget = Budget(args.budget)
    model = RecordedModel(AGENT_MODEL, "record", RECORDINGS, send, budget)
    url = await asyncio.to_thread(database_url.__wrapped__)  # type: ignore[attr-defined]
    for call in CALLS:
        if args.names and call.name not in args.names:
            continue
        async for place in shop.__wrapped__(url):  # type: ignore[attr-defined]
            outcome, transcript = await play(place, call, model)
            booked = tuple(await place.bookings())
            good = booked == call.bookings and outcome == call.outcome
            print(f"\n== {call.name}: {'as expected' if good else 'WRONG'} ({outcome}, {booked})")
            print("\n".join(transcript), flush=True)
    print(f"\n{budget.used} live calls")
    entries = [json.loads(line) for line in RECORDINGS.read_text(encoding="utf-8").splitlines()]
    took = sorted(entry["ms"] for entry in entries)
    print(
        f"one answer: median {statistics.median(took):.0f} ms, slowest {took[-1]} ms, n={len(took)}"
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    asyncio.run(main())
