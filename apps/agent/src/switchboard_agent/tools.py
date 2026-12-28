"""The tools the model may use. None of them books, moves or cancels anything.

The model sees slot numbers and appointment numbers, never ids, so it cannot invent one.
"""

from collections.abc import Sequence
from typing import Any


def _tool(name: str, description: str, /, **properties: str) -> dict[str, Any]:
    schema: dict[str, Any] = {"name": name, "description": description}
    if properties:
        schema["parameters"] = {
            "type": "OBJECT",
            "properties": {
                key: {
                    "type": "INTEGER" if key in {"slot", "appointment"} else "STRING",
                    "description": text,
                }
                for key, text in properties.items()
            },
            "required": list(properties),
        }
    return schema


_NAME = "Full name as the caller said it, in Latin letters"
_BORN = "Date of birth as YYYY-MM-DD"
_APPOINTMENT = "The appointment's number from my_appointments"
_SLOT = "The slot's number from the last find_slots"


def declarations(services: Sequence[str]) -> list[dict[str, Any]]:
    tools = [
        _tool(
            "find_slots",
            "Find free times. Replaces the slots found before.",
            service="The service",
            when="The caller's own words for the time, in English, e.g. 'next Friday after work'",
        ),
        _tool("hold_slot", "Reserve a slot for a few minutes for a new booking.", slot=_SLOT),
        _tool(
            "read_back_booking",
            "Have the system read the held booking back and ask for a yes. Ends your turn.",
            name=_NAME, date_of_birth=_BORN, phone="Phone number, digits only",
        ),
        _tool(
            "verify_identity", "Check who is calling, before moving or cancelling.",
            name=_NAME, date_of_birth=_BORN,
        ),
        _tool("my_appointments", "List the verified caller's coming appointments."),
        _tool(
            "read_back_move",
            "Have the system read back moving an appointment to a slot. Ends your turn.",
            appointment=_APPOINTMENT, slot=_SLOT,
        ),
        _tool(
            "read_back_cancel",
            "Have the system read back cancelling an appointment. Ends your turn.",
            appointment=_APPOINTMENT,
        ),
        _tool("hand_off", "Pass the call to a person.", summary="What the caller needs, briefly"),
    ]  # fmt: skip
    tools[0]["parameters"]["properties"]["service"]["enum"] = list(services)
    return tools
