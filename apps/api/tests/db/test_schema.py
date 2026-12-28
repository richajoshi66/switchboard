"""What the database refuses by itself, whatever the application does."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from switchboard.core.clock import DatabaseClock
from switchboard.scheduling.booking import BookingEngine
from tests.world import OVERLAPS, World, at, build_world, run

INSERT = """
    INSERT INTO appointments (id, tenant_id, provider_id, service_id, customer_id, during,
                              blocked, status, hold_expires_at, created_via)
    VALUES (gen_random_uuid(), :tenant, :provider, :service, :customer,
            CAST(CAST(:during AS text) AS tstzrange),
            CAST(CAST(:blocked AS text) AS tstzrange), :status, :expires, 'staff')
"""
NINE = "[2027-03-13 09:00-05, 2027-03-13 09:30-05)"
NINE_BLOCKED = "[2027-03-13 09:00-05, 2027-03-13 09:45-05)"
QUARTER_TO = "[2027-03-13 09:30-05, 2027-03-13 10:00-05)"
AFTER_BUFFER = "[2027-03-13 09:45-05, 2027-03-13 10:15-05)"


async def insert(
    conn: AsyncConnection,
    world: World,
    during: str = NINE,
    blocked: str | None = None,
    **changes: object,
) -> None:
    row: dict[str, object] = {
        "tenant": world.tenant,
        "provider": world.providers[0],
        "service": world.service,
        "customer": world.customer,
        "during": during,
        "blocked": blocked or during,
        "status": "confirmed",
        "expires": None,
        **changes,
    }
    await conn.execute(text(INSERT), row)


async def test_overlapping_appointments_are_refused(db: AsyncEngine, world: World) -> None:
    async with db.begin() as conn:
        await insert(conn, world, blocked=NINE_BLOCKED)
        await insert(conn, world, AFTER_BUFFER)
        await insert(conn, world, provider=world.providers[1])
    with pytest.raises(IntegrityError, match="no_double_booking"):
        async with db.begin() as conn:
            await insert(conn, world, QUARTER_TO)  # clear of the visit, inside its buffer


async def test_cancelled_appointments_do_not_block(db: AsyncEngine, world: World) -> None:
    async with db.begin() as conn:
        await insert(conn, world, status="cancelled")
        await insert(conn, world)


async def test_canary_without_the_constraint_the_double_booking_lands(
    db: AsyncEngine, world: World
) -> None:
    """If this fails, something else is refusing overlaps and the tests above prove little."""
    async with db.connect() as conn, conn.begin() as transaction:
        await conn.execute(text("ALTER TABLE appointments DROP CONSTRAINT no_double_booking"))
        await insert(conn, world)
        await insert(conn, world)
        overlaps = await conn.execute(text(OVERLAPS), {"tenant": world.tenant})
        assert len(overlaps.all()) == 1
        await transaction.rollback()


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"status": "held"}, "a_hold_has_an_expiry"),
        ({"expires": datetime(2027, 1, 1, tzinfo=UTC)}, "a_hold_has_an_expiry"),
        ({"customer": None}, "a_booking_has_a_customer"),
        ({"during": NINE.replace(")", "]")}, "spans_are_half_open"),
        ({"during": "empty"}, "spans_are_half_open"),
        ({"blocked": QUARTER_TO}, "spans_are_half_open"),
        ({"status": "maybe"}, "status_check"),
    ],
)
async def test_malformed_appointments_are_refused(
    db: AsyncEngine, world: World, changes: dict[str, object], constraint: str
) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        async with db.begin() as conn:
            await insert(conn, world, **changes)  # type: ignore[arg-type]


async def test_a_row_cannot_point_into_another_tenant(db: AsyncEngine, world: World) -> None:
    other = await build_world(db, providers=1)
    for changes in ({"provider": other.providers[0]}, {"customer": other.customer}):
        with pytest.raises(IntegrityError, match="foreign key"):
            async with db.begin() as conn:
                await insert(conn, world, **changes)  # type: ignore[arg-type]


async def test_the_audit_log_is_append_only(
    db: AsyncEngine, world: World, booking: BookingEngine
) -> None:
    await booking.hold(world.tenant, "k", world.providers[0], world.service, at(9))
    for sql in ("UPDATE audit_log SET action = 'held'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="append-only"):
            await run(db, f"{sql} WHERE tenant_id = :t", t=world.tenant)


async def test_the_clock_keeps_moving_inside_a_transaction(db: AsyncEngine) -> None:
    async with db.begin() as conn:
        first = await DatabaseClock().now(conn)
        await asyncio.sleep(0.01)
        assert await DatabaseClock().now(conn) > first
        assert first.tzinfo is UTC


async def test_migrations_go_down_and_up_again(
    database_url: str, config_for: Callable[[str], Config]
) -> None:
    """In a database of its own, so it cannot disturb the others."""
    name = f"migrations_{uuid4().hex[:12]}"
    admin = create_async_engine(database_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"CREATE DATABASE {name}"))
    try:
        url = make_url(database_url).set(database=name)
        config = config_for(url.render_as_string(hide_password=False))
        for step in ("up", "down", "up"):
            move = command.upgrade if step == "up" else command.downgrade
            await asyncio.to_thread(move, config, "head" if step == "up" else "base")
        engine = create_async_engine(url)
        tables = "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
        assert (await run(engine, tables))[0][0] == 14  # thirteen of ours and Alembic's own
        await engine.dispose()
    finally:
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        await admin.dispose()
