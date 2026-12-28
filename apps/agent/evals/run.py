"""Play the simulated calls and write ``results/evaluation.json``.

    uv run python -m evals.run --env-file PATH [--budget 150] [names...]    # record what is missing
    uv run python -m evals.run                                             # replay, no key

``--spoken`` plays the 15 calls whose callers are also heard. Recording those needs the speech
models (``--group speech``); replaying does not.

Every model answer is recorded once. The free tier allows about 200 agent answers a day and
80 calls need about 500, so a full recording takes several days: run it again each day. Calls
that could not be finished are listed as not run, and never counted as failures or successes.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / "api/scripts")]

from sqlalchemy.ext.asyncio import create_async_engine

from evals.graders import grade
from evals.personas import PERSONAS, SIZES, Persona
from evals.simulate import Hear, NotRunError, play
from evals.spoken import SPOKEN, Hearsay
from switchboard_agent.model import (
    Budget,
    Model,
    ModelUnavailableError,
    RecordedModel,
    Send,
    gemini,
)
from switchboard_agent.settings import AGENT_MODEL, require
from switchboard_agent.speech.speaking import Voices

CALLER_MODEL = "gemma-4-26b-a4b-it"
RECORDINGS = ROOT / "recordings"
RESULTS = ROOT / "results"
CALLER_VOICES: Voices = {"en": ("am_michael", "en-us"), "hi": ("hm_omega", "hi")}
AT_ONCE = 3
WAITS = (10, 20, 40, 60)


def patient(send: Send) -> Send:
    """Gemma is often overloaded for a minute. Nobody is waiting on the line here."""

    async def sent(model: str, request: dict[str, Any]) -> dict[str, Any]:
        for wait in WAITS:
            try:
                return await send(model, request)
            except ModelUnavailableError as error:
                busy = (
                    ("5", "ReadTimeout", "429") if model == CALLER_MODEL else ("5", "ReadTimeout")
                )
                if not str(error).startswith(busy):
                    raise
                await asyncio.sleep(wait)
        return await send(model, request)

    return sent


def without_thoughts(send: Send) -> Send:
    """Gemma thinks aloud. Nothing uses it, so it is not recorded."""

    async def sent(model: str, request: dict[str, Any]) -> dict[str, Any]:
        body = await send(model, request)
        for candidate in body.get("candidates", []):
            content = candidate.get("content", {})
            content["parts"] = [p for p in content.get("parts", []) if not p.get("thought")]
        return body

    return sent


def models(send: Send | None = None, budget: int = 0) -> tuple[Model, Model]:
    """The agent's model and the caller's."""
    mode: Any = "record" if send else "replay"
    agent = RecordedModel(
        AGENT_MODEL, mode, RECORDINGS / "evaluation-agent.jsonl", send, Budget(budget)
    )
    caller = RecordedModel(
        CALLER_MODEL, mode, RECORDINGS / "evaluation-caller.jsonl",
        without_thoughts(send) if send else None, Budget(100_000, interval=2.5),
    )  # fmt: skip
    return agent, caller


async def evaluate(
    personas: Sequence[Persona],
    database_url: str,
    agent: Model,
    caller: Model,
    hear: Hear | None = None,
) -> list[dict[str, Any]]:
    engine = create_async_engine(database_url)
    room = asyncio.Semaphore(AT_ONCE)

    async def one(persona: Persona) -> dict[str, Any]:
        row: dict[str, Any] = {
            "id": persona.id, "group": persona.group, "language": persona.language,
            "goal": persona.goal,
        }  # fmt: skip
        async with room:
            try:
                played = await play(persona, database_url, engine, agent, caller, hear)
            except NotRunError as error:
                return {**row, "run": False, "why": str(error)[:120]}
        graded = grade(persona, played)
        return {
            **row, "run": True, "passed": graded.passed, "reasons": graded.reasons,
            "wrong_booking": graded.wrong_booking,
            "identity_violation": graded.identity_violation,
            "turns": played.turns, "outcome": played.outcome,
            "appointments": played.appointments, "lines": played.lines,
        }  # fmt: skip

    # One of each group in turn, so an unfinished recording still says something about all.
    in_turn = sorted(personas, key=lambda persona: (persona.id[-2:], persona.group))
    try:
        rows = await asyncio.gather(*(one(persona) for persona in in_turn))
        order = {persona.id: n for n, persona in enumerate(personas)}
        return sorted(rows, key=lambda row: order[row["id"]])
    finally:
        await engine.dispose()


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def count(some: list[dict[str, Any]]) -> dict[str, int]:
        done = [row for row in some if row["run"]]
        return {"calls": len(some), "run": len(done), "passed": sum(r["passed"] for r in done)}

    done = [row for row in rows if row["run"]]
    turns = sorted(row["turns"] for row in done if row["passed"])
    return {
        **count(rows),
        "wrong_bookings": sum(row["wrong_booking"] for row in done),
        "identity_violations": sum(row["identity_violation"] for row in done),
        "median_turns_when_passed": turns[len(turns) // 2] if turns else None,
        "by_group": {group: count([r for r in rows if r["group"] == group]) for group in SIZES},
        "by_language": {
            language: count([r for r in rows if r["language"] == language])
            for language in ("en", "hi")
        },
    }


def hearsay(models: Path | None = None) -> Hearsay:
    """What was heard before and, given the speech models, what is new."""
    recordings = RECORDINGS / "evaluation-heard.jsonl"
    if models is None:
        return Hearsay(recordings)
    from switchboard_agent.speech.hearing import Ears, whisper
    from switchboard_agent.speech.speaking import kokoro

    voice = kokoro(models / "kokoro", voices=CALLER_VOICES)
    return Hearsay(recordings, voice, Ears(whisper(models / "whisper-small")))


async def main() -> None:
    from tests.conftest import database_url  # the tests' own database

    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--budget", type=int, default=150)
    parser.add_argument("--spoken", action="store_true", help="the 15 calls that are also heard")
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    send = patient(gemini(require("GEMINI_API_KEY", args.env_file))) if args.env_file else None
    chosen = [p for p in PERSONAS if not args.names or p.id in args.names]
    url = await asyncio.to_thread(database_url.__wrapped__)  # type: ignore[attr-defined]
    hear = None
    if args.spoken:
        chosen = [p for p in chosen if p.id in SPOKEN]
        hear = hearsay(ROOT / ".models" if send else None).hear
    rows = await evaluate(chosen, url, *models(send, args.budget), hear)
    for row in rows:
        verdict = "not run" if not row["run"] else "pass" if row["passed"] else "FAIL"
        print(f"{row['id']:14} {verdict:8} {row.get('why') or '; '.join(row.get('reasons', []))}")
        if args.names and row["run"]:
            for line in row["lines"]:
                print(f"    {line['who']:7}{line['text']}")
                if "heard" in line:
                    print(f"    heard  {line['heard']}")
                for tool in line.get("tools", []):
                    print(f"           [{tool['name']} {tool['given']}]")
    total = summary(rows)
    print(json.dumps(total))
    if not args.names:
        report = json.dumps({"summary": total, "calls": rows}, indent=1, ensure_ascii=False)
        name = "spoken.json" if args.spoken else "evaluation.json"
        (RESULTS / name).write_text(report + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    asyncio.run(main())
