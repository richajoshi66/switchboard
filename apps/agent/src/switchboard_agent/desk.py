"""The web server: the site, the start of a call, and a narrow way through to the API."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
from aiohttp import web
from livekit import api as livekit_api
from livekit.agents import vad

from switchboard_agent.booking_api import BookingApi
from switchboard_agent.conversation import Conversation
from switchboard_agent.limits import Limits
from switchboard_agent.model import Model
from switchboard_agent.room import take_call
from switchboard_agent.speech.hearing import Ears
from switchboard_agent.speech.speaking import Mouth

log = logging.getLogger(__name__)
PAGES = ("/", "/recorded", "/results", "/staff")
# The browser may reach these parts of the API. Never /v1/calls: that is the agent's.
OPEN_PATHS = ("v1/public/", "v1/staff/")
PASSED_ON = ("Authorization", "Idempotency-Key")


@dataclass
class Desk:
    site: Path  # the built web app
    api_url: str
    service_token: str = field(repr=False)
    model: Model
    ears: Ears
    mouth: Mouth
    voice_detector: vad.VAD
    livekit_url: str
    livekit_key: str
    livekit_secret: str = field(repr=False)
    limits: Limits = field(default_factory=Limits)
    behind_proxy: bool = False  # then the visitor's address is in X-Forwarded-For
    calls: set[asyncio.Task[None]] = field(default_factory=set)

    def app(self) -> web.Application:
        app = web.Application()
        app.cleanup_ctx.append(self._clients)
        app.on_response_prepare.append(self._protect)
        app.add_routes([web.get(page, self._page) for page in PAGES])
        app.add_routes(
            [
                web.get("/health", self._health),
                web.post("/calls", self._ring),
                web.get("/api/{path:.+}", self._pass_on),
                web.delete("/api/{path:.+}", self._pass_on),
                web.static("/", self.site),
            ]
        )
        app.on_shutdown.append(self._close)
        return app

    async def _clients(self, _: web.Application) -> Any:
        agent = {"Authorization": f"Bearer {self.service_token}"}
        async with (
            httpx2.AsyncClient(base_url=self.api_url, headers=agent) as self._agent_http,
            # A client of its own, so the agent's token cannot slip into a visitor's request.
            httpx2.AsyncClient(base_url=self.api_url, timeout=30) as self._visitor_http,
        ):
            yield

    async def _protect(self, request: web.Request, answer: web.StreamResponse) -> None:
        if request.path.endswith(".ogg"):
            answer.content_type = "audio/ogg"  # Windows does not know it, and nosniff is strict
        livekit = self.livekit_url.replace("ws", "http", 1)
        if self.livekit_url.endswith(".livekit.cloud"):  # the client is sent to a nearer server
            livekit += " https://*.livekit.cloud wss://*.livekit.cloud"
        answer.headers["Content-Security-Policy"] = (
            f"default-src 'self'; connect-src 'self' {self.livekit_url} {livekit};"
            " media-src 'self' blob: mediastream:; frame-ancestors 'none'"
        )
        answer.headers["X-Content-Type-Options"] = "nosniff"
        answer.headers["Referrer-Policy"] = "no-referrer"

    async def _page(self, _: web.Request) -> web.FileResponse:
        return web.FileResponse(self.site / "index.html", headers={"Cache-Control": "no-cache"})

    async def _health(self, _: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def _pass_on(self, request: web.Request) -> web.StreamResponse:
        path = request.match_info["path"]
        if not path.startswith(OPEN_PATHS) or ".." in path:
            raise web.HTTPNotFound
        headers = {name: request.headers[name] for name in PASSED_ON if name in request.headers}
        # Streamed, so staff see a live call as it happens.
        async with self._visitor_http.stream(
            request.method, f"/{path}", params=dict(request.query), headers=headers
        ) as answer:
            kind = {"Content-Type": answer.headers.get("Content-Type", "application/json")}
            reply = web.StreamResponse(status=answer.status_code, headers=kind)
            await reply.prepare(request)
            async for part in answer.aiter_bytes():
                await reply.write(part)
            await reply.write_eof()
            return reply

    async def _ring(self, request: web.Request) -> web.Response:
        # JSON only, so another site's page cannot start calls with a plain form.
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType
        wanted = await request.json()
        business, language = wanted.get("business"), wanted.get("language")
        if not isinstance(business, str) or language not in ("en", "hi"):
            raise web.HTTPBadRequest
        refusal = self.limits.refuse(self._visitor(request), datetime.now(UTC).date())
        if refusal is not None:
            return web.json_response({"message": refusal}, status=429)
        name = f"call-{uuid4()}"
        task = asyncio.create_task(self._talk(name, business, language))
        self.calls.add(task)
        task.add_done_callback(self.calls.discard)
        return web.json_response(
            {
                "url": self.livekit_url,
                "token": self._token(name, "caller"),
                "seconds": self.limits.call_seconds,
            }
        )

    def _visitor(self, request: web.Request) -> str:
        if self.behind_proxy:
            # The last address is the one our own proxy saw; earlier ones can be made up.
            return str(request.headers.get("X-Forwarded-For", "")).split(",")[-1].strip()
        return request.remote or ""

    async def _talk(self, name: str, business: str, language: Any) -> None:
        began = time.monotonic()
        try:
            api, intro = await BookingApi.start(self._agent_http, business, language)
            conversation = Conversation(api, self.model, intro, language)
            await take_call(
                self.livekit_url, self._token(name, "front-desk"), api, conversation,
                self.ears, self.mouth, self.voice_detector, language, self.limits.call_seconds,
            )  # fmt: skip
        except Exception:
            log.exception("the call failed")
        finally:
            self.limits.ended(time.monotonic() - began)

    async def _close(self, _: web.Application) -> None:
        for call in self.calls:
            call.cancel()
        if self.calls:
            await asyncio.wait(self.calls, timeout=10)

    def _token(self, room: str, identity: str) -> str:
        """Good for one room, for as long as a call can take."""
        grants = livekit_api.VideoGrants(
            room_join=True, room=room, can_update_own_metadata=identity != "caller"
        )
        token = livekit_api.AccessToken(self.livekit_key, self.livekit_secret)
        life = timedelta(seconds=self.limits.call_seconds + 60)
        return str(token.with_identity(identity).with_grants(grants).with_ttl(life).to_jwt())
