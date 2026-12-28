"""Everything for a phone call on one laptop, with one command.

    uv run --group speech python scripts/demo.py --env-file PATH    # then open the printed address

Starts the project's own PostgreSQL, the booking API, a LiveKit server and the call page.
They listen on 127.0.0.1, on ports the operating system picks, except for one UDP port for
the audio: WebRTC clients do not use the loopback address, so that one is on this machine's
network address. It needs a token made for the call. Speech is not sent anywhere else; the
words do go to Gemini. The key is read as GEMINI_API_KEY, or a name ending in it.
"""

import argparse
import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT.parent / "api"
sys.path[:0] = [str(API / "scripts")]

import dev_db
from aiohttp import web
from alembic import command
from alembic.config import Config
from livekit.plugins import silero
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from switchboard.demo import seed

from switchboard_agent.desk import Desk
from switchboard_agent.limits import Limits
from switchboard_agent.model import RecordedModel, gemini
from switchboard_agent.serve import booking_api, speech
from switchboard_agent.settings import AGENT_MODEL, require

MODELS = ROOT / ".models"
SITE = ROOT.parent / "web/dist"


def _free_ports(count: int) -> list[int]:
    probes = [socket.socket() for _ in range(count)]
    try:
        for probe in probes:
            probe.bind(("127.0.0.1", 0))
        return [probe.getsockname()[1] for probe in probes]
    finally:
        for probe in probes:
            probe.close()


def _own_address() -> str:
    """This laptop's address on its network. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # reserved for documentation, never a real host
        return str(probe.getsockname()[0])


def _database(name: str) -> str:
    url = dev_db.url(name)
    config = Config()
    config.set_main_option("script_location", str(API / "migrations"))
    config.attributes["url"] = url
    command.upgrade(config, "head")
    return url


@asynccontextmanager
async def _livekit(key: str, secret: str) -> AsyncIterator[str]:
    port, udp = _free_ports(2)
    address = _own_address()
    config = {
        "port": port,
        "bind_addresses": ["127.0.0.1"],
        "keys": {key: secret},
        "rtc": {
            "tcp_port": 0,  # off: its fallback for blocked UDP listens on every interface
            "udp_port": udp,
            "node_ip": address,
            "use_external_ip": False,
            "ips": {"includes": [f"{address}/32"]},
        },
        "logging": {"level": "warn"},
    }
    server = subprocess.Popen(  # noqa: S603, ASYNC220 - our own pinned binary, started once
        [str(MODELS / "livekit/livekit-server.exe")],
        env={**os.environ, "LIVEKIT_CONFIG": json.dumps(config)},  # not in the command line
    )
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise SystemExit("the LiveKit server did not start")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                await asyncio.sleep(0.1)
            else:
                writer.close()
                break
        yield f"ws://127.0.0.1:{port}"
    finally:
        server.terminate()
        server.wait(10)


@dataclass
class Running:
    address: str
    staff_token: str
    desk: Desk
    engine: AsyncEngine


@asynccontextmanager
async def running(
    env_file: Path | None, database: str = "switchboard", limits: Limits | None = None
) -> AsyncIterator[Running]:
    """The whole stack."""
    if not (SITE / "index.html").exists():
        raise SystemExit("build the site first: pnpm install && pnpm build, in apps/web")
    send = gemini(require("GEMINI_API_KEY", env_file))
    await asyncio.to_thread(dev_db.start)
    url = await asyncio.to_thread(_database, database)
    engine = create_async_engine(url)
    await seed(engine)
    service_token, staff_token, key, secret = (secrets.token_urlsafe(32) for _ in range(4))
    ears, mouth = await asyncio.to_thread(speech, MODELS)
    async with (
        booking_api(url, service_token, staff_token) as api_url,
        _livekit(key, secret) as livekit,
    ):
        desk = Desk(
            site=SITE,
            api_url=api_url,
            service_token=service_token,
            model=RecordedModel(AGENT_MODEL, "live", send=send),
            ears=ears,
            mouth=mouth,
            voice_detector=silero.VAD.load(),
            livekit_url=livekit,
            livekit_key=key,
            livekit_secret=secret,
            limits=limits or Limits(calls_per_visitor=100),
        )
        runner = web.AppRunner(desk.app())
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        address = f"http://127.0.0.1:{runner.addresses[0][1]}"
        try:
            yield Running(address, staff_token, desk, engine)
        finally:
            await runner.cleanup()
            await engine.dispose()


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path)
    async with running(parser.parse_args().env_file) as stack:
        print(f"\nCall the front desk at {stack.address}")
        print(f"Staff console: {stack.address}/staff   token for this run: {stack.staff_token}")
        print("Ctrl+C to stop\n", flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("stopped")
