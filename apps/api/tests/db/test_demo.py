"""Emptying the public demo: everything goes, and only in the demo's own database."""

import asyncio
from collections.abc import Callable
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from switchboard.demo import STUDIO, seed, start_over


async def test_starting_over_leaves_the_seed_and_no_transcripts(
    database_url: str, config_for: Callable[[str], Config]
) -> None:
    name = f"demo_{uuid4().hex[:12]}"
    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"CREATE DATABASE {name}"))
    try:
        url = make_url(database_url).set(database=name)
        config = config_for(url.render_as_string(hide_password=False))
        await asyncio.to_thread(command.upgrade, config, "head")
        engine = create_async_engine(url)
        await seed(engine)
        async with engine.begin() as conn:
            call = (
                "INSERT INTO calls (id, tenant_id, language, started_at)"
                " VALUES (:id, :t, 'en', now())"
            )
            await conn.execute(text(call), {"id": uuid4(), "t": STUDIO})
        await start_over(engine)
        async with engine.connect() as conn:
            for table, rows in (("calls", 0), ("tenants", 2), ("services", 4)):
                counted = await conn.execute(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
                assert counted.scalar_one() == rows
        await engine.dispose()
    finally:
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        await admin.dispose()


@pytest.mark.usefixtures("world")
async def test_a_database_with_other_businesses_is_left_alone(db: AsyncEngine) -> None:
    async def count() -> int:
        async with db.connect() as conn:
            return int((await conn.execute(text("SELECT count(*) FROM tenants"))).scalar_one())

    before = await count()
    with pytest.raises(SystemExit, match="not a demo database"):
        await start_over(db)
    assert await count() == before
