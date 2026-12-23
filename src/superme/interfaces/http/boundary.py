"""Loopback HTTP policy, request correlation, and input-free diagnostics."""

from __future__ import annotations

from collections.abc import Callable
import hmac
from pathlib import Path
import re
import time
from typing import Any
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send


_AUTHORITY = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", re.I)
_ORIGIN = re.compile(r"(https?)://(localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", re.I)
_METHODS = frozenset({"GET", "HEAD", "POST", "PATCH", "DELETE", "PUT", "OPTIONS"})
_CORS_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_CORS_HEADERS = frozenset({"content-type", "authorization"})
_POLLED = frozenset({"/health", "/api/v1/clients"})  # the window reads both every 2 s: logged only when they fail


def error_response(code: str, message: str, request_id: str, status_code: int):
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request_id}},
        status_code=status_code,
    )


def _authority(value: str, scheme: str) -> tuple[str, int] | None:
    match = _AUTHORITY.fullmatch(value)
    if match is None:
        return None
    port = int(match[2]) if match[2] is not None else (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        return None
    return match[1].lower(), port


def _allowed_origin(origin: str, host: tuple[str, int], scheme: str) -> bool:
    match = _ORIGIN.fullmatch(origin)
    if match is None:
        return False
    origin_scheme = match[1].lower()
    authority = _authority(origin[len(match[1]) + 3 :], origin_scheme)
    return authority is not None and (
        (origin_scheme == scheme and authority == host)
        or (origin_scheme == "http" and authority in {("127.0.0.1", 5173), ("localhost", 5173)})
    )


def _bearer(values: list[bytes]) -> str | None:
    """The token of exactly one `Authorization: Bearer <token>` header."""
    if len(values) != 1:
        return None
    try:
        scheme, _, candidate = values[0].decode("ascii").strip().partition(" ")
    except UnicodeDecodeError:
        return None
    return candidate.strip() if scheme.lower() == "bearer" else None


def diagnostic_fields(exc: BaseException) -> dict[str, Any]:
    """Keep code locations, excluding exception text, source, and local values."""
    stack = []
    traceback = exc.__traceback__
    while traceback is not None:
        code = traceback.tb_frame.f_code
        stack.append(
            {"file": Path(code.co_filename).name, "function": code.co_name, "line": traceback.tb_lineno}
        )
        traceback = traceback.tb_next
    return {"error_type": type(exc).__name__, "stack": stack[-12:]}


async def safe_log(runtime: Any, event: str, **fields: Any) -> None:
    # A failed diagnostic sink cannot change a management operation's result.
    try:
        await run_in_threadpool(runtime.log, event, **fields)
    except Exception:
        pass


class ManagementBoundaryMiddleware:
    def __init__(self, app: ASGIApp, runtime_getter: Callable[[], Any], require_token: bool = True):
        self.app = app
        self.runtime_getter = runtime_getter
        self.require_token = require_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started_at = time.perf_counter()
        status_code = 500
        response_started = False
        response_completed = False
        cors_origin: str | None = None
        method = scope.get("method", "")
        safe_method = method if method in _METHODS else "OTHER"

        async def correlated_send(message: Message) -> None:
            nonlocal status_code, response_started, response_completed
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_started = True
                headers = [
                    (key, value) for key, value in message.get("headers", [])
                    if key.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                if cors_origin is not None:
                    headers.extend(
                        [
                            (b"access-control-allow-origin", cors_origin.encode("ascii")),
                            (b"access-control-expose-headers", b"X-Request-ID"),
                            (b"vary", b"Origin"),
                        ]
                    )
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                response_completed = True
            await send(message)

        try:
            headers: dict[bytes, list[bytes]] = {}
            for key, value in scope.get("headers", []):
                headers.setdefault(key.lower(), []).append(value)

            host_values = headers.get(b"host", [])
            host = None
            if len(host_values) == 1:
                try:
                    host = _authority(host_values[0].decode("ascii"), scope.get("scheme", "http"))
                except UnicodeDecodeError:
                    pass
            if host is None:
                await error_response("invalid_host", "Host is not permitted.", request_id, 400)(
                    scope, receive, correlated_send
                )
                return

            origin_values = headers.get(b"origin", [])
            if origin_values:
                origin = ""
                if len(origin_values) == 1:
                    try:
                        origin = origin_values[0].decode("ascii")
                    except UnicodeDecodeError:
                        pass
                if not _allowed_origin(origin, host, scope.get("scheme", "http")):
                    await error_response("invalid_origin", "Origin is not permitted.", request_id, 403)(
                        scope, receive, correlated_send
                    )
                    return
                cors_origin = origin

            if method == "OPTIONS" and cors_origin is not None and b"access-control-request-method" in headers:
                requested_methods = headers[b"access-control-request-method"]
                requested_headers = headers.get(b"access-control-request-headers", [])
                allowed = len(requested_methods) == 1 and len(requested_headers) <= 1
                try:
                    requested_method = requested_methods[0].decode("ascii")
                    names = (
                        {part.strip().lower() for part in requested_headers[0].decode("ascii").split(",")}
                        if requested_headers else set()
                    )
                    allowed = allowed and requested_method in _CORS_METHODS and names <= _CORS_HEADERS
                except UnicodeDecodeError:
                    allowed = False
                if not allowed:
                    await error_response("cors_forbidden", "Cross-origin request is not permitted.", request_id, 403)(
                        scope, receive, correlated_send
                    )
                    return
                await Response(
                    status_code=204,
                    headers={
                        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE",
                        "Access-Control-Allow-Headers": "Content-Type, Authorization",
                    },
                )(scope, receive, correlated_send)
                return

            path = scope.get("path", "")
            management = path.startswith("/api/")
            if self.require_token and (management or path in {"/mcp", "/mcp/"}):
                # /api approves clients, uses stored secrets and runs code, so the tokens in the clients' configurations
                # open /mcp only, and the UI's token opens /api only.
                runtime = self.runtime_getter()
                expected = getattr(runtime, "admin_token" if management else "client_tokens", None)
                if expected is None:
                    await error_response("not_ready", "Backend is not ready.", request_id, 503)(
                        scope, receive, correlated_send
                    )
                    return
                token = _bearer(headers.get(b"authorization", []))
                token_id = None if management or token is None else expected.find(token)
                scope["state"]["token_id"] = token_id  # which client's configuration this is (interfaces/mcp.py)
                if token is None or not (hmac.compare_digest(token.encode(), expected.encode()) if management else token_id):
                    response = error_response("unauthorized", "Access token is required.", request_id, 401)
                    response.headers["WWW-Authenticate"] = "Bearer"
                    await response(scope, receive, correlated_send)
                    return

            if path in {"/mcp", "/mcp/"} and not self.runtime_getter().started:
                await error_response("not_ready", "Backend is not ready.", request_id, 503)(
                    scope, receive, correlated_send
                )
                return

            await self.app(scope, receive, correlated_send)
        except Exception as exc:
            await safe_log(
                self.runtime_getter(), "http_error", request_id=request_id,
                method=safe_method, route=self._route(scope), **diagnostic_fields(exc),
            )
            if not response_started:
                await error_response("internal_error", "Internal server error.", request_id, 500)(
                    scope, receive, correlated_send
                )
            elif not response_completed:
                await correlated_send({"type": "http.response.body", "body": b""})
        finally:
            if not (method == "GET" and status_code == 200 and self._route(scope) in _POLLED):
                await safe_log(
                    self.runtime_getter(), "http_request", request_id=request_id,
                    method=safe_method, route=self._route(scope), status_code=status_code,
                    duration_ms=round((time.perf_counter() - started_at) * 1000, 3),
                )

    @staticmethod
    def _route(scope: Scope) -> str:
        return getattr(scope.get("route"), "path", "unknown")
