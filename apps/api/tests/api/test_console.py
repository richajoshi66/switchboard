"""What staff see, what everyone sees, and that neither token opens the other's door."""

import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from switchboard.core.settings import Settings
from switchboard.main import create_app
from tests.api.test_calls import ANITA, TOKEN, Caller, code, in_db
from tests.world import FixedClock, World, build_world

STAFF = {"Authorization": "Bearer a-token-only-staff-would-have"}


@pytest.fixture
def shop(database_url: str) -> World:
    return in_db(database_url, build_world)


@pytest.fixture
def http(database_url: str, clock: FixedClock) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        service_token=TOKEN,
        staff_token=STAFF["Authorization"].removeprefix("Bearer "),
    )
    with TestClient(create_app(settings, clock)) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        yield client


def see(http: TestClient, shop: World, path: str, who: str = "staff") -> Any:
    answer = http.get(f"/v1/{who}/businesses/{shop.tenant}{path}", headers=STAFF)
    assert answer.status_code == 200, answer.text
    return answer.json()


def log(caller: Caller, kind: str, **body: object) -> None:
    assert caller.send("POST", "/events", {"kind": kind, "body": body}).status_code == 204


def test_staff_read_a_call_and_its_handoff(http: TestClient, shop: World) -> None:
    quiet, busy = Caller(http, shop), Caller(http, shop)
    log(busy, "caller", text="hello")
    log(busy, "agent", text="hi")
    handed = busy.send("POST", "/handoff", {"reason": "asked", "summary": "Wants a person."})
    assert handed.status_code == 204
    busy.send("POST", "/end", {"outcome": "handed_off"})

    rows = {row["id"]: row for row in see(http, shop, "/calls")}
    assert rows[quiet.intro["id"]]["outcome"] is None
    row = rows[busy.intro["id"]]
    assert (row["language"], row["outcome"], row["handoff_reason"]) == ("en", "handed_off", "asked")
    detail = see(http, shop, f"/calls/{busy.intro['id']}")
    assert [(e["kind"], e["body"]["text"]) for e in detail["events"]] == [
        ("caller", "hello"),
        ("agent", "hi"),
    ]


def test_a_live_call_is_streamed_from_where_the_viewer_left_off(
    http: TestClient, shop: World
) -> None:
    caller = Caller(http, shop)
    for words in ("one", "two", "three"):
        log(caller, "caller", text=words)
    first = see(http, shop, f"/calls/{caller.intro['id']}")["events"][0]["id"]
    caller.send("POST", "/end", {"outcome": "answered"})
    path = f"/v1/staff/businesses/{shop.tenant}/calls/{caller.intro['id']}/stream?after={first}"
    with http.stream("GET", path, headers=STAFF) as answer:
        assert answer.headers["content-type"].startswith("text/event-stream")
        lines = [line for line in answer.iter_lines() if line]
    said = [json.loads(line[6:])["body"]["text"] for line in lines if line.startswith("data: {")]
    assert said == ["two", "three"]
    assert lines[-2:] == ["event: end", "data: answered"]


def test_the_public_calendar_has_no_names(http: TestClient, shop: World, clock: FixedClock) -> None:
    caller = Caller(http, shop)
    caller.book("tomorrow at ten")
    caller.hold(caller.find("tomorrow at two").json()["slots"][0])

    entries = see(http, shop, "/calendar")["entries"]
    assert [(e["starts_at"], e["status"], e["customer"]) for e in entries] == [
        ("2027-03-13T10:00:00-05:00", "confirmed", ANITA["name"]),
        ("2027-03-13T14:00:00-05:00", "held", None),
    ]
    public = http.get(f"/v1/public/businesses/{shop.tenant}/calendar", headers={})
    assert len(public.json()["entries"]) == 2
    assert "Anita" not in public.text

    clock.advance(timedelta(hours=1))  # the hold has run out, though its row still says held
    assert [e["status"] for e in see(http, shop, "/calendar")["entries"]] == ["confirmed"]
    assert see(http, shop, "/calendar?first_day=2027-03-14&days=1")["entries"] == []


def test_staff_cancel_a_booking(http: TestClient, shop: World) -> None:
    booked = Caller(http, shop).book("tomorrow at ten")
    path = f"/v1/staff/businesses/{shop.tenant}/appointments/{booked['id']}"
    for _ in range(2):  # a retry is harmless
        answer = http.delete(path, headers={**STAFF, "Idempotency-Key": "once"})
        assert answer.status_code == 204, answer.text
    assert see(http, shop, "/calendar")["entries"] == []


def test_the_waits_are_summed_up_by_stage(http: TestClient, shop: World) -> None:
    caller = Caller(http, shop)
    for ms in range(100, 2100, 100):
        log(caller, "timing", hearing_ms=5, model_ms=ms, speaking_ms=7, total_ms=ms + 12)
    log(caller, "timing", hearing_ms=5, model_ms=9999, speaking_ms=7)  # no whole wait: left out
    metrics = see(http, shop, "/metrics")
    assert metrics["turns"] == 20
    assert metrics["stages"]["model_ms"] == {"p50": 1000, "p95": 1900}
    assert metrics["outcomes"] == {"in progress": 1}


def test_another_business_sees_nothing_of_it(http: TestClient, shop: World) -> None:
    caller = Caller(http, shop)
    booked = caller.book("tomorrow at ten")
    other = f"/v1/staff/businesses/{uuid4()}"
    assert code(http.get(f"{other}/calls/{caller.intro['id']}", headers=STAFF))[0] == 404
    assert code(http.get(f"{other}/calendar", headers=STAFF))[0] == 404
    assert http.get(f"{other}/calls", headers=STAFF).json() == []
    path = f"{other}/appointments/{booked['id']}"
    answer = http.delete(path, headers={**STAFF, "Idempotency-Key": "x"})
    assert code(answer)[0] == 404


def test_each_token_opens_only_its_own_door(
    http: TestClient, shop: World, database_url: str
) -> None:
    calls = f"/v1/staff/businesses/{shop.tenant}/calls"
    assert code(http.get(calls)) == (401, "unauthorized")  # the agent's token
    start = {"tenant_id": str(shop.tenant), "language": "en"}
    assert code(http.post("/v1/calls", json=start, headers=STAFF)) == (401, "unauthorized")

    settings = Settings(_env_file=None, database_url=database_url, service_token=TOKEN)
    with TestClient(create_app(settings)) as no_staff_token:
        assert code(no_staff_token.get(calls, headers=STAFF)) == (401, "unauthorized")
        assert no_staff_token.get("/v1/public/businesses").status_code == 200
