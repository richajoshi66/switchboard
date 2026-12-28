"""The hosted demo: ``python -m switchboard_agent.serve``.

The booking API, the desk and the site in one process, because the smallest free hosts run one
container. Everything comes from the environment, and a missing variable stops it at once. The
database is a throwaway: it is emptied at the start and every 24 hours.
"""

import asyncio
import logging
import secrets
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from aiohttp import web
from livekit.plugins import silero
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import create_async_engine
from switchboard.core.settings import Settings
from switchboard.demo import start_over
from switchboard.main import create_app

from switchboard_agent.desk import Desk
from switchboard_agent.limits import Limits
from switchboard_agent.model import RecordedModel, gemini
from switchboard_agent.phrases import openings
from switchboard_agent.settings import AGENT_MODEL, lookup, require
from switchboard_agent.speech.hearing import Ears, whisper
from switchboard_agent.speech.speaking import VOICES, Mouth, kokoro

DAY = 24 * 60 * 60


def speech(models: Path) -> tuple[Ears, Mouth]:
    mouth = Mouth(kokoro(models / "kokoro"))
    for language in VOICES:
        mouth.learn(openings(language), language)
    return Ears(whisper(models / "whisper-small")), mouth


@asynccontextmanager
async def booking_api(
    database_url: str, service_token: str, staff_token: str
) -> AsyncIterator[str]:
    """The API on a free port of this machine only. Gives its address."""
    settings = Settings(
        _env_file=None,
        database_url=SecretStr(database_url),
        service_token=SecretStr(service_token),
        staff_token=SecretStr(staff_token),
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        config = uvicorn.Config(create_app(settings), log_level="warning")
        server = uvicorn.Server(config)
        serving = asyncio.create_task(server.serve([listener]))
        while not server.started:
            if serving.done():
                raise SystemExit("the API did not start")
            await asyncio.sleep(0.05)
        try:
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            await serving


async def main() -> None:
    database_url = require("SWITCHBOARD_DATABASE_URL")
    service_token = secrets.token_urlsafe(32)
    limits = Limits(
        call_seconds=int(lookup("DEMO_MAX_CALL_SECONDS") or 180),
        at_once=int(lookup("DEMO_CALLS_AT_ONCE") or 1),
        calls_per_visitor=int(lookup("DEMO_CALLS_PER_VISITOR") or 3),
        minutes_a_day=int(lookup("DEMO_DAILY_MINUTES") or 60),
    )
    model = RecordedModel(AGENT_MODEL, "live", send=gemini(require("GEMINI_API_KEY")))
    engine = create_async_engine(database_url)
    await start_over(engine)
    ears, mouth = await asyncio.to_thread(speech, Path(require("SWITCHBOARD_MODELS")))
    staff_token = require("SWITCHBOARD_STAFF_TOKEN")
    async with booking_api(database_url, service_token, staff_token) as api_url:
        desk = Desk(
            site=Path(require("SWITCHBOARD_SITE")),
            api_url=api_url,
            service_token=service_token,
            model=model,
            ears=ears,
            mouth=mouth,
            voice_detector=silero.VAD.load(),
            livekit_url=require("LIVEKIT_URL"),
            livekit_key=require("LIVEKIT_API_KEY"),
            livekit_secret=require("LIVEKIT_API_SECRET"),
            limits=limits,
            behind_proxy=True,
        )
        runner = web.AppRunner(desk.app())
        await runner.setup()
        await web.TCPSite(runner, port=int(lookup("PORT") or 8080)).start()
        logging.getLogger(__name__).info("open")
        while True:
            await asyncio.sleep(DAY)
            if desk.calls:
                await asyncio.wait(desk.calls)
            await start_over(engine)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
