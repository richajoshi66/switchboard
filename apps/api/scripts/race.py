"""Measure the race for one slot, with the provider lock and without it.

From ``apps/api``, with the project-local cluster::

    uv run python scripts/race.py [callers]

Every caller has its own open connection and asks for the same slot at the same
moment. The figures quoted in docs/adr/0002 come from this script; they describe one
laptop, and no test depends on them.
"""

import asyncio
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import dev_db
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from switchboard.scheduling import repository
from switchboard.scheduling.booking import BookingEngine
from switchboard.scheduling.errors import SlotTakenError
from tests.world import FixedClock, at, build_world


async def _no_lock(*_: object) -> None:
    return None


async def race(db: AsyncEngine, callers: int, *, locked: bool) -> str:
    world = await build_world(db)
    booking = BookingEngine(db, FixedClock())
    took: list[float] = []

    async def call(n: int) -> str:
        began = time.perf_counter()
        try:
            await booking.hold(world.tenant, f"{n}", world.providers[0], world.service, at(9))
        except SlotTakenError:
            return "refused with alternatives"
        except Exception as error:
            return str(getattr(getattr(error, "orig", None), "sqlstate", None) or type(error))
        finally:
            took.append(time.perf_counter() - began)
        return "booked"

    lock = repository.lock_providers if locked else _no_lock
    began = time.perf_counter()
    with patch.object(repository, "lock_providers", lock):
        result = Counter(await asyncio.gather(*(call(n) for n in range(callers))))
    total = time.perf_counter() - began
    return (
        f"{'locked' if locked else 'no lock':8} {total:6.2f} s in all, "
        f"median caller {statistics.median(took):.2f} s, slowest {max(took):.2f} s, {dict(result)}"
    )


async def main(callers: int) -> None:
    db = create_async_engine(dev_db.url("switchboard_test_gw0"), pool_size=callers, max_overflow=0)
    connections = await asyncio.gather(*(db.connect() for _ in range(callers)))
    await asyncio.gather(*(connection.close() for connection in connections))
    await race(db, callers, locked=True)  # warm-up, not reported
    for locked in (True, False, True, False):
        print(await race(db, callers, locked=locked), flush=True)
    await db.dispose()


if __name__ == "__main__":
    dev_db.start()
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 200))
