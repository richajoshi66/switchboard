"""A caller's whole visit over HTTP, and everything they are not allowed to do."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from switchboard.core.settings import Settings
from switchboard.demo import GARAGE, STUDIO, seed
from switchboard.main import create_app
from tests.world import FixedClock, World, build_world, run

TOKEN = "a-token-only-the-tests-use"  # noqa: S105
ANITA = {"name": "Anita Rao", "date_of_birth": "1990-05-03"}


def in_db[T](url: str, work: Callable[[AsyncEngine], Awaitable[T]]) -> T:
    async def go() -> T:
        engine = create_async_engine(url)
        try:
            return await work(engine)
        finally:
            await engine.dispose()

    return asyncio.run(go())


@pytest.fixture
def shop(database_url: str) -> World:
    return in_db(database_url, build_world)


@pytest.fixture
def http(database_url: str, clock: FixedClock) -> Iterator[TestClient]:
    settings = Settings(_env_file=None, database_url=database_url, service_token=TOKEN)
    with TestClient(create_app(settings, clock)) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        yield client


class Caller:
    def __init__(self, http: TestClient, shop: World, language: str = "en") -> None:
        self.http, self.shop = http, shop
        started = http.post("/v1/calls", json={"tenant_id": str(shop.tenant), "language": language})
        assert started.status_code == 201, started.text
        self.base = f"/v1/calls/{started.json()['id']}"
        self.intro = started.json()

    def send(self, method: str, path: str, body: object = None, key: str | None = None) -> Any:
        return self.http.request(
            method, self.base + path, json=body, headers={"Idempotency-Key": key or str(uuid4())}
        )

    def find(self, when: str) -> Any:
        return self.send("POST", "/slots", {"service_id": str(self.shop.service), "when": when})

    def hold(self, slot: dict[str, Any]) -> Any:
        return self.send(
            "POST",
            "/appointments",
            {
                "service_id": str(self.shop.service),
                "provider_id": slot["provider_id"],
                "starts_at": slot["starts_at"],
            },
        )

    def book(self, when: str, person: dict[str, str] | None = None) -> dict[str, Any]:
        held = self.hold(self.find(when).json()["slots"][0])
        assert held.status_code == 201, held.text
        done = self.send(
            "POST",
            f"/appointments/{held.json()['id']}/confirm",
            {**(person or ANITA), "phone": "555-0142"},
        )
        assert done.status_code == 200, done.text
        booked: dict[str, Any] = done.json()
        return booked


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


def test_a_caller_books_then_a_later_call_moves_and_cancels(http: TestClient, shop: World) -> None:
    first = Caller(http, shop)
    assert first.intro["today"] == "Friday 12 March"
    booked = first.book("tomorrow at ten")
    assert booked["status"] == "confirmed"
    assert booked["spoken"] == "Saturday 13 March at 10 AM"

    second = Caller(http, shop)
    assert code(second.send("GET", "/appointments")) == (403, "identity_required")
    assert second.send("POST", "/identity", {**ANITA, "name": " anita  RAO "}).json() == {
        "verified": True,
        "attempts_left": 2,
    }
    [mine] = second.send("GET", "/appointments").json()
    assert mine["id"] == booked["id"]
    moved = second.send(
        "PATCH", f"/appointments/{mine['id']}", {"starts_at": "2027-03-13T14:00-05:00"}
    )
    assert moved.json()["spoken"] == "Saturday 13 March at 2 PM"
    assert second.send("DELETE", f"/appointments/{mine['id']}").json()["status"] == "cancelled"
    assert second.send("GET", "/appointments").json() == []


def test_a_search_says_what_it_understood(http: TestClient, shop: World) -> None:
    caller = Caller(http, shop)

    exact = caller.find("next Saturday at 4").json()
    assert exact["understood_as"] == "Saturday 20 March, 16:00"
    assert exact["or_did_they_mean"] == "Saturday 13 March"
    assert [slot["spoken"] for slot in exact["slots"]] == ["Saturday 20 March at 4 PM"]

    late = caller.find("tomorrow evening").json()
    assert not late["matches_request"]
    assert late["slots"][-1]["spoken"] == "Saturday 13 March at 4:30 PM"

    assert code(caller.find("whenever the moon is full")) == (422, "time_not_understood")


def test_times_are_spoken_in_hindi(http: TestClient, shop: World, database_url: str) -> None:
    refused = http.post("/v1/calls", json={"tenant_id": str(shop.tenant), "language": "hi"})
    assert code(refused) == (422, "language")
    in_db(
        database_url,
        lambda db: run(db, "UPDATE tenants SET languages = '{en,hi}' WHERE id = :t", t=shop.tenant),
    )
    found = Caller(http, shop, "hi").find("कल सुबह दस बजे").json()
    assert found["slots"][0]["spoken"] == "शनिवार, 13 मार्च, सुबह 10 बजे"


def test_a_lost_race_comes_back_with_alternatives(http: TestClient, shop: World) -> None:
    one, two = Caller(http, shop), Caller(http, shop)
    slot = one.find("tomorrow at nine").json()["slots"][0]
    assert one.hold(slot).status_code == 201

    lost = two.hold(slot)

    assert code(lost) == (409, "slot_taken")
    assert len(lost.json()["alternatives"]) == 3
    assert lost.json()["alternatives"][0]["spoken"] == "Saturday 13 March at 9 AM"  # someone else


def test_a_hold_belongs_to_its_call(http: TestClient, shop: World) -> None:
    one, two = Caller(http, shop), Caller(http, shop)
    held = one.hold(one.find("tomorrow").json()["slots"][0]).json()
    path = f"/appointments/{held['id']}"

    assert code(two.send("POST", f"{path}/confirm", {**ANITA, "phone": "555-0142"}))[0] == 404
    assert code(two.send("DELETE", path)) == (403, "identity_required")
    assert one.send("DELETE", path).json()["status"] == "cancelled"


def test_three_wrong_guesses_lock_the_call(http: TestClient, shop: World) -> None:
    Caller(http, shop).book("tomorrow")
    caller = Caller(http, shop)
    for left in (2, 1, 0):
        guess = caller.send("POST", "/identity", {**ANITA, "date_of_birth": f"1990-05-1{left}"})
        assert guess.json() == {"verified": False, "attempts_left": left}

    assert code(caller.send("POST", "/identity", ANITA)) == (403, "identity_locked")
    assert code(caller.send("GET", "/appointments")) == (403, "identity_required")


def test_nobody_reaches_someone_elses_appointment(http: TestClient, shop: World) -> None:
    booked = Caller(http, shop).book("tomorrow")
    other = {"name": "Ravi Shah", "date_of_birth": "1985-01-01"}
    Caller(http, shop).book("tomorrow", other)
    ravi = Caller(http, shop)
    assert ravi.send("POST", "/identity", other).json()["verified"]
    path = f"/appointments/{booked['id']}"

    refusals = [
        ravi.send("DELETE", path),
        ravi.send("PATCH", path, {"starts_at": "2027-03-13T14:00-05:00"}),
        ravi.send("DELETE", f"/appointments/{uuid4()}"),
    ]

    # The same words whether it is someone else's or does not exist.
    assert {(r.status_code, r.json()["message"]) for r in refusals} == {
        (404, "no such appointment")
    }


def test_the_same_person_booking_twice_is_one_customer(
    http: TestClient, shop: World, database_url: str
) -> None:
    for _ in range(2):
        Caller(http, shop).book("tomorrow")
    sql = "SELECT count(*) FROM customers WHERE tenant_id = :t AND name = 'Anita Rao'"
    assert in_db(database_url, lambda db: run(db, sql, t=shop.tenant))[0][0] == 1


def test_an_expired_hold_says_so(http: TestClient, shop: World, clock: FixedClock) -> None:
    caller = Caller(http, shop)
    held = caller.hold(caller.find("tomorrow").json()["slots"][0]).json()
    clock.advance(timedelta(minutes=5))

    late = caller.send(
        "POST", f"/appointments/{held['id']}/confirm", {**ANITA, "phone": "555-0142"}
    )

    assert code(late) == (409, "hold_expired")


def test_a_call_is_recorded_and_can_end(http: TestClient, shop: World, database_url: str) -> None:
    caller = Caller(http, shop)
    body = {"text": "नमस्ते"}
    assert caller.send("POST", "/events", {"kind": "caller", "body": body}).status_code == 204
    for reason in ("emergency", "asked"):
        handoff = {"reason": reason, "summary": "Wants a person."}
        assert caller.send("POST", "/handoff", handoff).status_code == 204
    assert caller.send("POST", "/end", {"outcome": "handed_off"}).status_code == 204

    assert code(caller.find("tomorrow")) == (409, "call_ended")
    rows = in_db(
        database_url,
        lambda db: run(
            db,
            """SELECT e.body, h.reason FROM call_events e JOIN handoffs h USING (call_id)
               WHERE e.tenant_id = :t""",
            t=shop.tenant,
        ),
    )
    assert [tuple(row) for row in rows] == [(body, "emergency")]


def test_only_the_agent_may_call(http: TestClient, shop: World) -> None:
    body = {"tenant_id": str(shop.tenant), "language": "en"}
    for value in ("", "Bearer wrong", f"Basic {TOKEN}"):
        answer = http.post("/v1/calls", json=body, headers={"Authorization": value})
        assert code(answer) == (401, "unauthorized")
    assert http.get("/health", headers={"Authorization": ""}).json() == {"status": "ok"}


def test_unknown_things_are_not_found(http: TestClient) -> None:
    body = {"tenant_id": str(uuid4()), "language": "en"}
    assert code(http.post("/v1/calls", json=body)) == (404, "not_found")
    assert code(http.post(f"/v1/calls/{uuid4()}/end", json={"outcome": "booked"}))[0] == 404


def test_it_does_not_start_without_a_token(database_url: str) -> None:
    with pytest.raises(SystemExit, match="SERVICE_TOKEN"):
        create_app(Settings(_env_file=None, database_url=database_url))


def test_the_demo_businesses_open_and_seeding_twice_is_harmless(
    http: TestClient, database_url: str
) -> None:
    async def twice(db: AsyncEngine) -> None:
        await seed(db)
        await seed(db)

    in_db(database_url, twice)
    for tenant, services in ((STUDIO, 2), (GARAGE, 2)):
        body = {"tenant_id": str(tenant), "language": "hi"}
        started = http.post("/v1/calls", json=body).json()
        assert len(started["services"]) == services
        found = http.post(
            f"/v1/calls/{started['id']}/slots",
            json={"service_id": started["services"][0]["id"], "when": "Monday morning"},
        )
        assert len(found.json()["slots"]) == 3
