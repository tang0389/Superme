"""Application factory and the single runtime lifecycle."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from subergar.core.errors import HubError
from subergar.core.runtime import HubRuntime
from subergar.interfaces.http.boundary import ManagementBoundaryMiddleware, error_response
from subergar.interfaces.http.routes import router


def create_app(data_dir: Path) -> FastAPI:
    """Construct the runtime without taking its instance lock or starting stores."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = app.state.runtime
        try:
            await run_in_threadpool(runtime.start)
            yield
        finally:
            await run_in_threadpool(runtime.close)

    app = FastAPI(
        title="Subergar", lifespan=lifespan, docs_url=None, redoc_url=None,
        openapi_url=None, redirect_slashes=False,
    )
    app.state.runtime = HubRuntime(data_dir)
    app.include_router(router)
    app.add_middleware(ManagementBoundaryMiddleware, runtime_getter=lambda: app.state.runtime)

    @app.exception_handler(HubError)
    async def hub_error(request: Request, exc: HubError):
        return error_response(exc.code, exc.message, request.state.request_id, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI's default details can contain submitted values and body text.
        return error_response("validation_error", "Request validation failed.", request.state.request_id, 422)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code, message = {
            404: ("not_found", "Resource not found."),
            405: ("method_not_allowed", "Method is not allowed."),
        }.get(exc.status_code, ("request_error", "Request could not be processed."))
        return error_response(code, message, request.state.request_id, exc.status_code)

    return app
