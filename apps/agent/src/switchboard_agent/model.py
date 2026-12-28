"""Gemini, with every call recorded once and replayed after.

Modes: ``live`` asks and keeps nothing; ``record`` answers from the recordings and asks only
what is new, within a budget; ``replay`` never touches the network.
"""

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx2

from switchboard_agent.settings import GEMINI

Mode = Literal["live", "record", "replay"]
Content = dict[str, Any]
Send = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
SERVER_ERROR_WAITS = (2.0, 8.0)


class ModelUnavailableError(Exception):
    """No answer: quota spent, the API down, or nothing recorded for this request."""


class Model(Protocol):
    async def answer(self, request: dict[str, Any]) -> Content: ...


def digest(model: str, request: dict[str, Any]) -> str:
    canonical = json.dumps([model, request], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


def gemini(key: str) -> Send:
    client = httpx2.AsyncClient(timeout=30, headers={"x-goog-api-key": key})

    async def send(model: str, request: dict[str, Any]) -> dict[str, Any]:
        for wait in (*SERVER_ERROR_WAITS, None):
            try:
                answer = await client.post(f"{GEMINI}/{model}:generateContent", json=request)
            except httpx2.TransportError as error:
                if wait is None:
                    raise ModelUnavailableError(type(error).__name__) from error
            else:
                if answer.status_code == 200:
                    body: dict[str, Any] = answer.json()
                    return body
                if answer.status_code < 500 or wait is None:
                    message = answer.json().get("error", {}).get("message", "")
                    raise ModelUnavailableError(f"{answer.status_code}: {message[:300]}")
            await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    return send


@dataclass
class Budget:
    calls: int
    interval: float = 4.5  # seconds between calls, for the free tier's per-minute limit
    used: int = 0
    last: float = 0.0

    async def spend(self) -> None:
        if self.used >= self.calls:
            raise ModelUnavailableError(f"the budget of {self.calls} live calls is spent")
        self.used += 1
        wait = self.last + self.interval - time.monotonic()
        if self.last and wait > 0:
            await asyncio.sleep(wait)
        self.last = time.monotonic()


class RecordedModel:
    def __init__(
        self,
        name: str,
        mode: Mode,
        recordings: Path | None = None,
        send: Send | None = None,
        budget: Budget | None = None,
    ) -> None:
        self.name, self._mode, self._send, self._budget = name, mode, send, budget
        self._path = recordings
        self._known: dict[str, dict[str, Any]] = {}
        if mode != "live" and recordings is not None and recordings.exists():
            for line in recordings.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                self._known[entry["digest"]] = entry["response"]

    async def answer(self, request: dict[str, Any]) -> Content:
        """The model's turn exactly as sent: Gemini 3 signs its tool calls and refuses a
        conversation that comes back without the signatures."""
        id_ = digest(self.name, request)
        body = self._known.get(id_)
        if body is None:
            if self._mode == "replay" or self._send is None:
                raise ModelUnavailableError(f"nothing recorded for {id_}")
            if self._budget is not None:
                await self._budget.spend()
            began = time.perf_counter()  # after the budget's pause, which no caller waits for
            body = await self._send(self.name, request)
            if self._mode == "record" and self._path is not None:
                self._keep(id_, body, round((time.perf_counter() - began) * 1000))
        candidates = body.get("candidates") or [{}]
        content: Content = candidates[0].get("content") or {}
        if not content.get("parts"):
            raise ModelUnavailableError(f"empty answer ({candidates[0].get('finishReason')})")
        return content

    def _keep(self, id_: str, body: dict[str, Any], took: int) -> None:
        kept: dict[str, Any] = {
            name: value for name, value in body.items() if name in {"candidates", "usageMetadata"}
        }
        self._known[id_] = kept
        assert self._path is not None  # noqa: S101 - checked by the caller
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8", newline="\n") as file:
            entry = {"digest": id_, "ms": took, "response": kept}
            file.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
