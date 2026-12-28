"""The test database.

``SWITCHBOARD_TEST_DATABASE_URL`` when set (CI), otherwise the project-local cluster,
started on demand. Without either the database tests fail; they are never skipped.
The schema is built with the real migrations. Tests isolate themselves by creating
their own tenant, so nothing needs truncating and the append-only log stays honest.
Each pytest-xdist worker has its own database, because one test drops a constraint.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import dev_db
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from switchboard.core.settings import Settings
from switchboard.scheduling.booking import BookingEngine
from tests.world import FixedClock, World, build_world

API_ROOT = Path(__file__).resolve().parents[1]


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(API_ROOT / "migrations"))
    config.attributes["url"] = url
    return config


def pytest_configure(config: pytest.Config) -> None:
    """Start the local cluster once, before the workers exist."""
    if not hasattr(config, "workerinput") and Settings(_env_file=None).test_database_url is None:
        dev_db.start()


async def _create_if_missing(url: URL, name: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        found = await conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
        )
        if found.one_or_none() is None:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
    await engine.dispose()


@pytest.fixture(scope="session")
def database_url(worker_id: str) -> str:
    configured = Settings(_env_file=None).test_database_url
    base = make_url(configured.get_secret_value() if configured else dev_db.url("switchboard_test"))
    mine = base.set(database=f"{base.database}_{worker_id}")
    asyncio.run(_create_if_missing(base, str(mine.database)))
    url = mine.render_as_string(hide_password=False)
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def world(db: AsyncEngine) -> World:
    return await build_world(db)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
def booking(db: AsyncEngine, clock: FixedClock) -> BookingEngine:
    return BookingEngine(db, clock)


@pytest.fixture
def config_for() -> Callable[[str], Config]:
    return alembic_config
