"""The booking API as the agent sees it."""

import asyncio
from typing import Any

import httpx2


class RefusedError(Exception):
    """The API said no, with a reason the conversation can use."""

    def __init__(self, code: str, message: str, alternatives: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.code = code
        self.alternatives = alternatives


class BookingApi:
    """One call. Changes are retried with the same key, so a lost reply cannot act twice."""

    def __init__(self, http: httpx2.AsyncClient, call_id: str) -> None:
        self._http = http
        self._base = f"/v1/calls/{call_id}"

    @classmethod
    async def start(
        cls, http: httpx2.AsyncClient, tenant_id: str, language: str
    ) -> tuple["BookingApi", dict[str, Any]]:
        answer = await http.post("/v1/calls", json={"tenant_id": tenant_id, "language": language})
        answer.raise_for_status()
        intro: dict[str, Any] = answer.json()
        return cls(http, intro["id"]), intro

    async def send(self, method: str, path: str, body: object = None, key: str = "") -> Any:
        headers = {"Idempotency-Key": key} if key else {}
        for wait in (0.2, 1.0, None):
            try:
                answer = await self._http.request(
                    method, self._base + path, json=body, headers=headers
                )
            except httpx2.TransportError:
                if wait is None:
                    raise
                await asyncio.sleep(wait)
                continue
            if answer.status_code == 204:
                return None
            if answer.is_success:
                return answer.json()
            try:
                problem = answer.json()
            except ValueError:
                problem = {"code": "unavailable", "message": "the booking system failed"}
            if "code" not in problem:  # FastAPI's own validation error
                problem = {"code": "invalid", "message": "a value has the wrong form"}
            raise RefusedError(problem["code"], problem["message"], problem.get("alternatives", []))
        raise AssertionError("unreachable")
