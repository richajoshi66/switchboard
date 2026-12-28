"""The real booking API, in process, over a real PostgreSQL. Only the clock and the
language model are stand-ins. The database is the one apps/api's tests use, or
``SWITCHBOARD_TEST_DATABASE_URL``, with a name of its own."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import dev_db
import httpx2
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from switchboard.core.settings import Settings
from switchboard.main import create_app

from tests.support import TOKEN, FixedClock, Shop, open_shop

API = Path(__file__).resolve().parents[2] / "api"


async def _create(url: str, name: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        known = await conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
        )
        if known.one_or_none() is None:
            await conn.execute(text(f"CREATE DATABASE {name}"))
    await engine.dispose()


@pytest.fixture(scope="session")
def database_url() -> str:
    configured = Settings(_env_file=None).test_database_url
    if configured is None:
        dev_db.start()
    base = configured.get_secret_value() if configured else dev_db.url("switchboard_test")
    asyncio.run(_create(base, "switchboard_agent_test"))
    url = make_url(base).set(database="switchboard_agent_test")
    config = Config()
    config.set_main_option("script_location", str(API / "migrations"))
    config.attributes["url"] = url.render_as_string(hide_password=False)
    command.upgrade(config, "head")
    return url.render_as_string(hide_password=False)


@pytest.fixture
async def shop(database_url: str) -> AsyncIterator[Shop]:
    settings = Settings(_env_file=None, database_url=database_url, service_token=TOKEN)
    clock = FixedClock()
    app = create_app(settings, clock)
    transport = httpx2.ASGITransport(app=app)
    engine = create_async_engine(database_url)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=transport,
            base_url="http://api",
            headers={"Authorization": f"Bearer {TOKEN}"},
        ) as http,
    ):
        yield await open_shop(engine, http, clock)
    await engine.dispose()
