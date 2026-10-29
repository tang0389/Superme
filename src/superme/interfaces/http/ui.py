"""Serve the built Web UI from one directory so the window and the browser share the backend origin."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

RESERVED = ("/api/", "/mcp", "/health", "/ready")
NOT_BUILT = "Web UI is not built. Run: python3 scripts/frontend.py build"


class BackendPrefix:
    """Serve `/backend/<path>` as `/<path>`: the built UI and the Vite dev proxy both use that prefix."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/backend/"):
            scope = {**scope, "path": scope["path"][8:]}
            raw = scope.get("raw_path")
            if isinstance(raw, bytes) and raw.startswith(b"/backend/"):
                scope["raw_path"] = raw[8:]
        await self.app(scope, receive, send)


def install_ui(app: FastAPI, ui_dir: Path) -> None:
    root = ui_dir.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def ui(path: str, request: Request):
        if request.url.path.startswith(RESERVED):
            raise HTTPException(404)
        if not index.is_file():
            return PlainTextResponse(NOT_BUILT, status_code=503)
        candidate = (root / path).resolve() if path else index
        if candidate != index and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        # BrowserRouter deep links and anything missing render the app shell.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
