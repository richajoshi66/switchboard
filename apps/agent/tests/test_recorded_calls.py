"""The real model's recorded answers still lead to the right bookings. No key needed."""

import pytest

from switchboard_agent.model import RecordedModel
from switchboard_agent.settings import AGENT_MODEL
from tests.recorded import CALLS, RECORDINGS, RecordedCall, play
from tests.support import Shop


@pytest.mark.parametrize("call", CALLS, ids=lambda call: call.name)
async def test_a_recorded_call_ends_as_it_should(shop: Shop, call: RecordedCall) -> None:
    model = RecordedModel(AGENT_MODEL, "replay", RECORDINGS)
    outcome, transcript = await play(shop, call, model)

    assert tuple(await shop.bookings()) == call.bookings, "\n".join(transcript)
    assert outcome == call.outcome
