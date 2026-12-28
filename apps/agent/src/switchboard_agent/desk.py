"""The web server behind the call page: one page, one button, one call at a time."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
from aiohttp import web
from livekit import api as livekit_api
from livekit.agents import vad

from switchboard_agent.booking_api import BookingApi
from switchboard_agent.conversation import Conversation
from switchboard_agent.model import Model
from switchboard_agent.room import take_call
from switchboard_agent.speech.hearing import Ears
from switchboard_agent.speech.speaking import Mouth

log = logging.getLogger(__name__)
PAGE = files("switchboard_agent").joinpath("page.html").read_text(encoding="utf-8")


@dataclass
class Desk:
    businesses: dict[str, str]  # id to name
    http: httpx2.AsyncClient  # to the booking API
    model: Model
    ears: Ears
    mouth: Mouth
    voice_detector: vad.VAD
    livekit_url: str
    livekit_key: str
    livekit_secret: str = field(repr=False)
    livekit_script: Path
    call: asyncio.Task[None] | None = None

    def app(self) -> web.Application:
        app = web.Application()
        app.add_routes(
            [
                web.get("/", self._page),
                web.get("/livekit-client.js", self._script),
                web.get("/businesses", self._businesses),
                web.post("/calls", self._ring),
            ]
        )
        app.on_shutdown.append(self._close)
        return app

    async def _page(self, _: web.Request) -> web.Response:
        return web.Response(text=PAGE, content_type="text/html")

    async def _script(self, _: web.Request) -> web.FileResponse:
        return web.FileResponse(self.livekit_script)

    async def _businesses(self, _: web.Request) -> web.Response:
        return web.json_response([{"id": i, "name": name} for i, name in self.businesses.items()])

    async def _ring(self, request: web.Request) -> web.Response:
        # JSON only, so another site's page cannot start calls with a plain form.
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType
        wanted = await request.json()
        business, language = wanted.get("business"), wanted.get("language")
        if business not in self.businesses or language not in ("en", "hi"):
            raise web.HTTPBadRequest
        if self.call is not None and not self.call.done():
            return web.json_response({"error": "The line is busy. Try again soon."}, status=409)
        # Claimed before the first await below, so two callers cannot both get through.
        name = f"call-{uuid4()}"
        self.call = asyncio.create_task(self._talk(name, business, language))
        return web.json_response({"url": self.livekit_url, "token": self._token(name, "caller")})

    async def _talk(self, name: str, business: str, language: Any) -> None:
        try:
            api, intro = await BookingApi.start(self.http, business, language)
            conversation = Conversation(api, self.model, intro, language)
            await take_call(
                self.livekit_url, self._token(name, "front-desk"), api, conversation,
                self.ears, self.mouth, self.voice_detector, language,
            )  # fmt: skip
        except Exception:
            log.exception("the call failed")

    async def _close(self, _: web.Application) -> None:
        if self.call is not None and not self.call.done():
            self.call.cancel()
            await asyncio.wait({self.call}, timeout=10)

    def _token(self, room: str, identity: str) -> str:
        """Good for one room, for as long as a call can take."""
        grants = livekit_api.VideoGrants(
            room_join=True, room=room, can_update_own_metadata=identity != "caller"
        )
        token = livekit_api.AccessToken(self.livekit_key, self.livekit_secret)
        token = token.with_identity(identity).with_grants(grants).with_ttl(timedelta(minutes=15))
        return str(token.to_jwt())
