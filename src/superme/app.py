"""Application factory and the single runtime lifecycle."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastmcp import FastMCP
import keyring as keyring_backends
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from superme.core import backup
from superme.core.api_gateway import APIGateway
from superme.core.clients import ClientRegistry
from superme.core.credentials import CredentialStore
from superme.core.errors import HubError
from superme.core.runtime import HubRuntime
from superme.core.mcp_manager import MCPManager
from superme.core.graph import Graph
from superme.core.wiki import Wiki
from superme.core.library import Library
from superme.core.memory import MemoryStore
from superme.core.memory_retrieval import MemoryRetrieval
from superme.core.skills import SkillManager
from superme.core.tools import ToolManager
from superme.interfaces.http.boundary import ManagementBoundaryMiddleware, error_response
from superme.interfaces.http.routes import router
from superme.interfaces.http.ui import BackendPrefix, install_ui
from superme.interfaces.mcp import INSTRUCTIONS, ClientMiddleware, ClientSessions, GatewayProvider


def create_app(data_dir: Path, *, keyring=None, transport=None, ui_dir: Path | None = None,
               require_token: bool = True, enable_new_clients: bool = False) -> FastAPI:
    """Construct the runtime without taking its instance lock or starting stores.

    keyring: a keyring backend instance; the default follows PYTHON_KEYRING_BACKEND.
    transport: an httpx2 transport for API requests; the default is the real network.
    ui_dir: a built Web UI to serve at `/`; None keeps every unknown path a JSON 404.
    require_token: `/api/*` needs `Authorization: Bearer <data_dir>/config/admin-token`, `/mcp` a token issued with an export;
        False is for embedding and tests only (`python -m superme` never passes it).
    enable_new_clients: a client seen for the first time waits for the user's approval; True lets it in at once for
        tests that are not about approval (`python -m superme` never passes it).
    """

    runtime = HubRuntime(data_dir)
    credentials = CredentialStore(runtime, keyring if keyring is not None else keyring_backends.get_keyring())
    manager = MCPManager(runtime, credentials)
    gateway = APIGateway(runtime, credentials, transport)
    memory = MemoryStore(runtime)
    retrieval = MemoryRetrieval(runtime, memory, gateway)
    library = Library(runtime)
    library.graph = Graph(runtime, library)  # the Library knowledge graph
    library.wiki = Wiki(runtime, library)  # the Library wiki
    clients = ClientRegistry(runtime, enable_new=enable_new_clients)
    clients.on_stopped = manager.end_agent
    skills = SkillManager(runtime)
    tools = ToolManager(runtime, credentials)
    provider = GatewayProvider(manager, gateway, retrieval, library, skills, tools)
    mcp = FastMCP("Superme", instructions=INSTRUCTIONS, providers=[provider],
                  middleware=[ClientMiddleware(clients, provider.tool_map)], mask_error_details=True,
                  strict_input_validation=False, dereference_schemas=False, tasks=False)
    # Stateful sessions keep the client's clientInfo across requests (needed for per-client
    # attribution and the enable switch); the SDK reaps idle sessions after 30 minutes.
    mcp_http = mcp.http_app(path="/mcp", transport="streamable-http", stateless_http=False, session_idle_timeout=1800)

    async def daily_backups() -> None:
        """Checked at start and then hourly; a failed copy only logs and the next hour retries."""
        while True:
            try:
                await run_in_threadpool(backup.daily, runtime.paths)
            except Exception as exc:
                with suppress(HubError):  # an unwritable log must not end the hourly retries
                    await run_in_threadpool(runtime.log, "auto_backup_failed", error_type=type(exc).__name__)
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = app.state.runtime
        backups = None
        try:
            await run_in_threadpool(runtime.start)
            backups = asyncio.create_task(daily_backups())
            try:  # papers left unused by older versions; never fails the start
                await run_in_threadpool(library.graph.tidy)
            except Exception as exc:
                with suppress(HubError):
                    await run_in_threadpool(runtime.log, "graph_tidy_failed", error_type=type(exc).__name__)
            await run_in_threadpool(skills.refresh_clients)  # rebuilt at every start; never fails the start
            manager.open()
            tools.open()
            gateway.open()
            await retrieval.open()
            async with mcp_http.lifespan(app):
                yield
        finally:
            if backups is not None:
                backups.cancel()
            await retrieval.close()
            await gateway.close()
            await manager.close()
            await run_in_threadpool(runtime.close)

    app = FastAPI(
        title="Superme", lifespan=lifespan, docs_url=None, redoc_url=None,
        openapi_url=None, redirect_slashes=False,
    )
    app.state.runtime = runtime
    app.state.mcp_manager = manager
    app.state.api_gateway = gateway
    app.state.credentials = credentials
    app.state.skills = skills
    app.state.tools = tools
    app.state.memory = memory
    app.state.retrieval = retrieval
    app.state.library = library
    app.state.clients = clients
    app.state.mcp = mcp
    app.state.stop_server = None  # `python -m superme` injects the graceful-exit callback
    app.include_router(router)
    # Preserve the FastMCP ASGI middleware and the exact /mcp path, while
    # letting FastAPI retain its uniform errors for other unknown routes.
    app.add_route("/mcp", ClientSessions(mcp_http, clients.presence, manager.end_agent), methods=["GET", "POST", "DELETE", "OPTIONS"])
    if ui_dir is not None:
        install_ui(app, ui_dir)
    app.add_middleware(ManagementBoundaryMiddleware, runtime_getter=lambda: app.state.runtime,
                       require_token=require_token)
    app.add_middleware(BackendPrefix)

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
