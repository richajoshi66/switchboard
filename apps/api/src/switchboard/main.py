"""The booking API. Run it with ``uv run uvicorn --factory switchboard.main:create_app``."""

import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import create_async_engine

from switchboard.core.clock import Clock, DatabaseClock
from switchboard.core.settings import Settings
from switchboard.features.calls import router
from switchboard.features.calls.schemas import Problem, SlotOut
from switchboard.features.calls.service import CallError, Calls
from switchboard.features.console.router import public, staff
from switchboard.features.console.service import Console
from switchboard.scheduling.dates import NotUnderstoodError
from switchboard.scheduling.errors import (
    BookingError,
    HoldExpiredError,
    KeyReusedError,
    NotFoundError,
    NotOfferedError,
    SlotTakenError,
    WrongStateError,
)

_REFUSALS: dict[type[BookingError], tuple[int, str]] = {
    NotFoundError: (404, "not_found"),
    NotOfferedError: (422, "not_offered"),
    SlotTakenError: (409, "slot_taken"),
    HoldExpiredError: (409, "hold_expired"),
    WrongStateError: (409, "wrong_state"),
    KeyReusedError: (422, "key_reused"),
}


def _problem(
    status: int, code: str, message: str, slots: list[SlotOut] | None = None
) -> JSONResponse:
    body = Problem(code=code, message=message, alternatives=slots or [])
    return JSONResponse(body.model_dump(mode="json"), status)


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or Settings()
    if settings.database_url is None or settings.service_token is None:
        raise SystemExit("set SWITCHBOARD_DATABASE_URL and SWITCHBOARD_SERVICE_TOKEN")
    engine = create_async_engine(settings.database_url.get_secret_value())
    service_token = settings.service_token.get_secret_value()
    staff_token = settings.staff_token.get_secret_value() if settings.staff_token else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    bearer = HTTPBearer(auto_error=False)

    def only_with(token: str | None) -> Callable[..., None]:
        def check(
            given: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        ) -> None:
            if (
                token is None
                or given is None
                or not secrets.compare_digest(given.credentials.encode(), token.encode())
            ):
                raise CallError(401, "unauthorized", "a valid token is required")

        return check

    app = FastAPI(title="Switchboard", lifespan=lifespan)
    clock = clock or DatabaseClock()
    app.state.calls = Calls(engine, clock)
    app.state.console = Console(engine, clock)
    app.include_router(router, dependencies=[Depends(only_with(service_token))])
    app.include_router(staff, dependencies=[Depends(only_with(staff_token))])
    app.include_router(public)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.exception_handler(CallError)
    async def refused(_: Request, error: CallError) -> JSONResponse:
        return _problem(error.status, error.code, str(error))

    @app.exception_handler(NotUnderstoodError)
    async def not_understood(_: Request, error: NotUnderstoodError) -> JSONResponse:
        return _problem(422, "time_not_understood", str(error))

    @app.exception_handler(BookingError)
    async def not_booked(request: Request, error: BookingError) -> JSONResponse:
        status, code = _REFUSALS[type(error)]
        slots: list[SlotOut] = []
        if isinstance(error, SlotTakenError):
            calls: Calls = request.app.state.calls
            slots = await calls.slots_for(request.path_params["call_id"], error.alternatives)
        return _problem(status, code, str(error), slots)

    return app
