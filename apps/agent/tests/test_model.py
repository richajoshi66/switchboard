import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

import switchboard_agent.model
from switchboard_agent.model import Budget, ModelUnavailableError, RecordedModel, gemini
from switchboard_agent.settings import lookup, require

TURN = {"role": "model", "parts": [{"text": "Hello", "thoughtSignature": "abc"}]}
BODY = {"candidates": [{"content": TURN}], "usageMetadata": {"totalTokenCount": 5}, "other": 1}


async def test_an_answer_is_paid_for_once_and_then_replayed(tmp_path: Path) -> None:
    asked: list[str] = []

    async def send(name: str, request: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
        asked.append(name)
        return BODY

    path = tmp_path / "r.jsonl"
    recording = RecordedModel("m", "record", path, send, Budget(1))
    assert await recording.answer({"q": 1}) == TURN
    assert await recording.answer({"q": 1}) == TURN
    assert await RecordedModel("m", "replay", path).answer({"q": 1}) == TURN
    assert asked == ["m"]
    entry = json.loads(path.read_text(encoding="utf-8"))
    assert "other" not in entry["response"]
    assert entry["ms"] < 1000

    with pytest.raises(ModelUnavailableError, match="budget"):
        await recording.answer({"q": 2})
    with pytest.raises(ModelUnavailableError, match="nothing recorded"):
        await RecordedModel("m", "replay", path).answer({"q": 2})


async def test_an_empty_answer_is_a_failure() -> None:
    async def send(*_: object) -> dict[str, Any]:
        return {"candidates": [{"finishReason": "SAFETY"}]}

    with pytest.raises(ModelUnavailableError, match="SAFETY"):
        await RecordedModel("m", "live", send=send).answer({})


@pytest.mark.parametrize(
    ("statuses", "works"), [([200], True), ([503, 200], True), ([503] * 3, False), ([429], False)]
)
async def test_server_errors_are_retried_and_quota_is_not(
    monkeypatch: pytest.MonkeyPatch, statuses: list[int], works: bool
) -> None:
    left = list(statuses)

    def respond(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["x-goog-api-key"] == "test"
        return httpx2.Response(left.pop(0), json=BODY)

    client = httpx2.AsyncClient
    monkeypatch.setattr(
        httpx2, "AsyncClient",
        lambda **given: client(transport=httpx2.MockTransport(respond), **given),
    )  # fmt: skip
    monkeypatch.setattr(switchboard_agent.model, "SERVER_ERROR_WAITS", (0.0, 0.0))
    if works:
        assert await gemini("test")("m", {}) == BODY
    else:
        with pytest.raises(ModelUnavailableError, match=str(statuses[-1])):
            await gemini("test")("m", {})
    assert left == []


def test_a_key_is_found_by_name_or_by_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    file = tmp_path / "env"
    file.write_text("# note\nOTHER=1\nAPP_GEMINI_API_KEY='abc'\nEMPTY=\n", encoding="utf-8")
    assert lookup("GEMINI_API_KEY", file) == "abc"
    assert lookup("EMPTY", file) is None
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    assert require("GEMINI_API_KEY", file) == "from-env"
    with pytest.raises(SystemExit, match="MISSING"):
        require("MISSING")
