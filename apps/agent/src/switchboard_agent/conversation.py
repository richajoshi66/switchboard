"""One phone call, as text in and text out. Knows nothing about audio.

Each turn goes through code first: silence, emergencies, and the answer to a read-back never
reach the model. The model handles the rest by calling tools. Changes happen in ``_settle``
only, after the exact details were read out and the caller clearly said yes.
"""

import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date
from importlib.resources import files
from typing import Any, Literal
from uuid import uuid4

import httpx2

from switchboard_agent.booking_api import BookingApi, RefusedError
from switchboard_agent.guards import answer, is_emergency, was_said
from switchboard_agent.model import Content, Model, ModelUnavailableError
from switchboard_agent.phrases import Language, phrase, say_date, say_digits
from switchboard_agent.tools import declarations

MODEL_CALLS_PER_TURN = 6
REFUSALS_BEFORE_HANDOFF = 4
PROMPT = files("switchboard_agent").joinpath("prompts/front_desk.md").read_text(encoding="utf-8")
_LANGUAGE_RULES: dict[Language, str] = {
    "en": "Speak English.",
    "hi": "Speak simple Hindi in Devanagari script, with common English words where people "
    "use them. The caller may mix Hindi and English.",
}


@dataclass(frozen=True)
class ToolUse:
    name: str
    given: dict[str, Any]
    result: dict[str, Any]
    ms: int


@dataclass
class Reply:
    text: str
    tools: list[ToolUse] = field(default_factory=list)
    model_ms: int = 0
    over: bool = False  # the call has gone to a person
    details: str = ""  # how ``text`` starts, when that part must be heard before a yes counts


@dataclass(frozen=True)
class Proposal:
    """A change that has been read out and waits for a yes."""

    kind: Literal["book", "move", "cancel"]
    method: str
    path: str
    body: dict[str, Any] | None
    details: dict[str, str]
    key: str = field(default_factory=lambda: str(uuid4()))


class _ToolError(Exception):
    """The model asked for something impossible; it is told why and may try again."""


class Conversation:
    def __init__(
        self, api: BookingApi, model: Model, intro: dict[str, Any], language: Language
    ) -> None:
        self._api, self._model, self._language = api, model, language
        self._services = {service["name"]: service["id"] for service in intro["services"]}
        self._system = PROMPT.format(
            business=intro["business"],
            today=intro["today"],
            services=", ".join(f"{s['name']} ({s['minutes']} minutes)" for s in intro["services"]),
            language_rule=_LANGUAGE_RULES[language],
        )
        self.greeting = phrase("greeting", language, business=intro["business"])
        self._history: list[Content] = []
        self._slots: list[dict[str, Any]] = []
        self._slots_service = ""
        self._appointments: list[dict[str, Any]] = []
        self._held: dict[str, Any] | None = None
        self._proposal: Proposal | None = None
        self._asked_again = False
        self._which_day = ""  # the question, while the caller has not said which date they mean
        # Whoever plays the replies sets this to False while the details of a read-back are
        # still being spoken, or if the caller cut them off. A yes does not count until then.
        self.details_heard = True
        self._refusals = 0
        self.over = False
        self.outcome = "answered"
        self._run: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
            "find_slots": self._find_slots,
            "hold_slot": self._hold_slot,
            "read_back_booking": self._read_back_booking,
            "verify_identity": self._verify_identity,
            "my_appointments": self._my_appointments,
            "read_back_move": self._read_back_move,
            "read_back_cancel": self._read_back_cancel,
            "hand_off": self._hand_off,
        }

    async def turn(self, heard: str) -> Reply:
        """Answer what the caller said. If the booking API is gone, a person takes over."""
        try:
            return await self._turn(heard)
        except httpx2.TransportError as error:
            return await self._to_a_person("other", f"No booking API: {error}", "handoff")

    async def _turn(self, heard: str) -> Reply:
        heard = heard.strip()
        if self.over:
            return Reply(phrase("handoff", self._language), over=True)
        if not heard:
            return Reply(phrase("not_heard", self._language))
        if is_emergency(heard):
            return await self._to_a_person("emergency", heard, "emergency")
        self._history.append({"role": "user", "parts": [{"text": heard}]})
        if self._proposal is not None:
            settled = await self._settle(heard)
            if settled is not None:
                self._history.append({"role": "model", "parts": [{"text": settled.text}]})
                return settled
        if self._which_day and answer(heard) == "yes":  # yes to "this one or that one?"
            self._history.append({"role": "model", "parts": [{"text": self._which_day}]})
            return Reply(self._which_day)
        self._which_day = ""
        return await self._ask_the_model()

    async def _settle(self, heard: str) -> Reply | None:
        """Act on a clear yes. Anything else changes nothing."""
        proposal, said = self._proposal, answer(heard)
        assert proposal is not None  # noqa: S101 - checked by the caller
        if said == "other" and not self._asked_again and len(heard.split()) <= 3:
            self._asked_again = True  # likely a misheard yes or no
            return Reply(phrase("say_yes_or_no", self._language))
        if said == "yes" and not self.details_heard:
            return self._read_back()
        self._proposal, self._asked_again = None, False
        if said != "yes":
            return None  # the model takes it from here
        began = time.perf_counter()
        try:
            done = await self._api.send(proposal.method, proposal.path, proposal.body, proposal.key)
        except RefusedError as refused:
            self._note_for_model(f"The change was refused: {refused}. Nothing was changed.")
            self._offer(refused.alternatives)
            self._held = None
            return None
        self._held = None
        self._refusals = 0
        self.outcome = {"book": "booked", "move": "changed", "cancel": "cancelled"}[proposal.kind]
        use = ToolUse(
            proposal.kind, {}, {"status": done["status"], "say": done["spoken"]}, _ms(began)
        )
        details = {**proposal.details, "when": done["spoken"]}
        return Reply(phrase(f"done_{proposal.kind}", self._language, **details), [use])

    @property
    def waiting_for(self) -> str | None:
        """The id of the change that a yes would make now."""
        return self._proposal.key if self._proposal else None

    def _read_back(self) -> Reply:
        assert self._proposal is not None  # noqa: S101 - checked by the callers
        kind, details = self._proposal.kind, self._proposal.details
        read_back = phrase(f"read_back_{kind}", self._language, **details)
        self.details_heard = True
        return Reply(f"{read_back} {phrase(f'ask_{kind}', self._language)}", details=read_back)

    async def _ask_the_model(self) -> Reply:
        reply = Reply("")
        for _ in range(MODEL_CALLS_PER_TURN):
            began = time.perf_counter()
            try:
                content = await self._model.answer(self._request())
            except ModelUnavailableError as error:
                return await self._to_a_person("other", f"The model failed: {error}", "handoff")
            reply.model_ms += _ms(began)
            self._history.append(content)
            calls = [part["functionCall"] for part in content["parts"] if "functionCall" in part]
            if not calls:
                reply.text = " ".join(
                    part["text"].strip()
                    for part in content["parts"]
                    if part.get("text") and not part.get("thought")
                )
                return reply
            results = [await self._use(call, reply) for call in calls]
            self._history.append({"role": "user", "parts": results})
            if self.over:
                break
            if self._refusals >= REFUSALS_BEFORE_HANDOFF:
                last = reply.tools[-1].result
                handed = await self._to_a_person("repeated_failure", str(last), "handoff")
                reply.text, reply.over = handed.text, True
                return reply
            if self._proposal is not None or self._which_day:
                break
        if self.over:
            reply.text, reply.over = phrase("handoff", self._language), True
        elif self._proposal is not None:
            read_back = self._read_back()
            reply.text, reply.details = read_back.text, read_back.details
        elif self._which_day:
            reply.text = self._which_day
        else:  # it kept calling tools without speaking
            handed = await self._to_a_person("repeated_failure", "The agent got stuck.", "handoff")
            reply.text, reply.over = handed.text, True
        self._history.append({"role": "model", "parts": [{"text": reply.text}]})
        return reply

    def _request(self) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": self._system}]},
            "contents": self._history,
            "tools": [{"functionDeclarations": declarations(list(self._services))}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 1024},
        }

    async def _use(self, call: dict[str, Any], reply: Reply) -> dict[str, Any]:
        name, given = call["name"], call.get("args") or {}
        began = time.perf_counter()
        try:
            if name not in self._run:
                raise _ToolError(f"there is no tool {name}")
            result = await self._run[name](**given)
            self._refusals = 0
        except (_ToolError, RefusedError) as refused:
            self._refusals += 1
            result = {"error": str(refused)}
            if isinstance(refused, RefusedError):
                result["code"] = refused.code
                if refused.alternatives:
                    result["slots"] = self._offer(refused.alternatives)
                if refused.code == "identity_locked":
                    await self._pass_on("identity", "Three failed identity checks.")
        except TypeError:
            self._refusals += 1
            result = {"error": "wrong arguments"}
        reply.tools.append(ToolUse(name, given, result, _ms(began)))
        response: dict[str, Any] = {"name": name, "response": result}
        if "id" in call:
            response["id"] = call["id"]
        return {"functionResponse": response}

    # The tools. Each returns what the model may know.

    async def _find_slots(self, service: str, when: str) -> dict[str, Any]:
        if service not in self._services:
            raise _ToolError(f"services are: {', '.join(self._services)}")
        body = {"service_id": self._services[service], "when": when}
        found = await self._api.send("POST", "/slots", body)
        self._slots_service = service
        if other := found["or_did_they_mean"]:
            self._which_day = phrase(
                "which_day", self._language, one=found["understood_as"], other=other
            )
            self._slots = []
            return {
                "two_days_possible": [found["understood_as"], other],
                "status": "the caller is being asked which date; then call find_slots with it",
            }
        return {
            "understood_as": found["understood_as"],
            "matches_request": found["matches_request"],
            "slots": self._offer(found["slots"]),
        }

    async def _hold_slot(self, slot: int) -> dict[str, Any]:
        chosen = self._pick(self._slots, slot, "slot")
        if self._held is not None:  # they changed their mind: give the old one back
            old, self._held = self._held["id"], None
            with suppress(RefusedError):  # it may have run out already
                await self._api.send("DELETE", f"/appointments/{old}", key=f"release-{old}")
        body = {
            "service_id": self._services[self._slots_service],
            "provider_id": chosen["provider_id"],
            "starts_at": chosen["starts_at"],
        }
        self._held = await self._api.send("POST", "/appointments", body, str(uuid4()))
        return {
            "held": self._held["spoken"],
            "next": "collect full name, date of birth and phone, then call read_back_booking",
        }

    async def _read_back_booking(self, name: str, date_of_birth: str, phone: str) -> dict[str, Any]:
        if self._held is None:
            raise _ToolError("hold a slot first")
        born = _birthday(date_of_birth)
        if len(say_digits(phone)) < 7 or not name.strip():
            raise _ToolError("ask for the full name and the whole phone number")
        if not self._was_said(name):
            raise _ToolError("the caller has not said that name; ask for it")
        if not was_said(phone, self._heard()):
            raise _ToolError("the caller has not said that phone number; ask for it")
        self._proposal = Proposal(
            "book",
            "POST",
            f"/appointments/{self._held['id']}/confirm",
            {"name": name, "date_of_birth": born.isoformat(), "phone": phone},
            {
                "service": self._held["service"],
                "when": self._held["spoken"],
                "name": name,
                "born": say_date(born, self._language),
                "phone": say_digits(phone),
            },
        )
        return {"status": "read back to the caller; waiting for yes or no"}

    async def _verify_identity(self, name: str, date_of_birth: str) -> dict[str, Any]:
        if not self._was_said(name):  # the model once tried a "John Doe" of its own
            raise _ToolError("the caller has not said that name; ask for it")
        body = {"name": name, "date_of_birth": _birthday(date_of_birth).isoformat()}
        result: dict[str, Any] = await self._api.send("POST", "/identity", body)
        if not result["verified"] and result["attempts_left"] == 0:
            await self._pass_on("identity", "Three failed identity checks.")
        return result

    async def _my_appointments(self) -> dict[str, Any]:
        self._appointments = await self._api.send("GET", "/appointments")
        return {
            "appointments": [
                {"appointment": n, "service": item["service"], "say": item["spoken"]}
                for n, item in enumerate(self._appointments, 1)
            ]
        }

    async def _read_back_move(self, appointment: int, slot: int) -> dict[str, Any]:
        mine = self._pick(self._appointments, appointment, "appointment")
        chosen = self._pick(self._slots, slot, "slot")
        if self._slots_service != mine["service"]:
            raise _ToolError(
                f"those slots are for another service; find slots for {mine['service']}"
            )
        self._proposal = Proposal(
            "move",
            "PATCH",
            f"/appointments/{mine['id']}",
            {"starts_at": chosen["starts_at"], "provider_id": chosen["provider_id"]},
            {"service": mine["service"], "old": mine["spoken"], "when": chosen["spoken"]},
        )
        return {"status": "read back to the caller; waiting for yes or no"}

    async def _read_back_cancel(self, appointment: int) -> dict[str, Any]:
        mine = self._pick(self._appointments, appointment, "appointment")
        self._proposal = Proposal(
            "cancel",
            "DELETE",
            f"/appointments/{mine['id']}",
            None,
            {"service": mine["service"], "old": mine["spoken"]},
        )
        return {"status": "read back to the caller; waiting for yes or no"}

    async def _hand_off(self, summary: str) -> dict[str, Any]:
        await self._pass_on("asked", summary)
        return {"status": "handed off"}

    # Helpers.

    def _offer(self, slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self._slots = slots
        return [
            {"slot": n, "say": slot["spoken"], "with": slot["provider"]}
            for n, slot in enumerate(slots, 1)
        ]

    @staticmethod
    def _pick(items: list[dict[str, Any]], number: object, kind: str) -> dict[str, Any]:
        if not isinstance(number, int | float) or not 1 <= number <= len(items):
            raise _ToolError(f"there is no {kind} {number}; look again")
        return items[int(number) - 1]

    def _was_said(self, name: str) -> bool:
        """Any word of it, in the caller's own turns. In Hindi the script may differ."""
        if self._language != "en":
            return True
        said = " ".join(self._heard()).lower()
        return any(word in said for word in name.lower().split())

    def _heard(self) -> list[str]:
        """Everything the caller has said."""
        return [
            part["text"]
            for turn in self._history
            if turn["role"] == "user"
            for part in turn["parts"]
            if "text" in part
        ]

    def _note_for_model(self, note: str) -> None:
        self._history[-1]["parts"].append({"text": f"[System: {note}]"})

    async def _pass_on(self, reason: str, summary: str) -> None:
        self.over, self.outcome = True, "handed_off"
        body = {"reason": reason, "summary": summary[:1000] or reason}
        # The caller goes to a person even if the note does not.
        with suppress(RefusedError, httpx2.TransportError):
            await self._api.send("POST", "/handoff", body)

    async def _to_a_person(self, reason: str, summary: str, words: str) -> Reply:
        await self._pass_on(reason, summary)
        return Reply(phrase(words, self._language), over=True)


def _birthday(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise _ToolError("date_of_birth must be a real date as YYYY-MM-DD; ask again") from error


def _ms(began: float) -> int:
    return round((time.perf_counter() - began) * 1000)
