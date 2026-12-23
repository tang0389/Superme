"""Persistent API connections and credential-injecting pass-through requests."""

from __future__ import annotations

import asyncio
import json
import time
from uuid import uuid4

import httpx2
from sqlalchemy import delete, select, update

from .api_config import validate_document
from .errors import HubError, validation_error
from .mcp_config import origin, secret_confirm_required
from .mcp_manager import MAX_NAME, conflict, gateway_name
from .registry import _id, _now, _version
from .store import api_connections, gateway_names, resources

TEST_TIMEOUT = 30.0
CALL_TIMEOUT = 60.0
MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_STRUCTURED_BYTES = 1024 * 1024
_API_COLUMNS = ("base_url", "auth_type", "auth_header", "credential_id", "headers", "endpoints",
                "tested", "last_test_at", "last_error")
_CONFIG_COLUMNS = ("base_url", "auth_type", "auth_header", "credential_id", "headers")


def denied() -> HubError:
    return HubError("endpoint_unavailable", "Endpoint is not currently available.", 409)


def connection_dto(resource: dict, api: dict) -> dict:
    status = (("ready" if resource["enabled"] else "stopped") if api["tested"]
              else "failed" if api["last_error"] else "unconfigured")
    auth = {"type": api["auth_type"]}
    if api["auth_type"] == "header":
        auth["name"] = api["auth_header"]
    if api["auth_type"] != "none":
        auth["credential_id"] = api["credential_id"]
    return dict(resource, status=status, base_url=api["base_url"], auth=auth, headers=api["headers"],
                endpoints=api["endpoints"], tested=api["tested"], last_test_at=api["last_test_at"],
                last_error=api["last_error"])


def _auth_columns(auth: dict) -> dict:
    return {"auth_type": auth["type"], "auth_header": auth.get("name"), "credential_id": auth.get("credential_id")}


def assign_names(connection_name: str, resource_id: str, old: list[dict], new: list[dict], taken: set[str]) -> list[dict]:
    """Keep the gateway name of every endpoint whose name is unchanged; name newcomers last."""
    previous = {endpoint["name"]: endpoint["gateway_name"] for endpoint in old}
    result = []
    for endpoint in new:
        exposed = previous.get(endpoint["name"])
        if exposed is not None and exposed not in taken:
            taken.add(exposed)
        else:
            exposed = None
        result.append(dict(endpoint, gateway_name=exposed))
    for endpoint in result:
        if endpoint["gateway_name"] is None:
            fresh = gateway_name(connection_name, endpoint["name"])
            exposed = fresh
            counter = 1
            while exposed in taken:
                suffix = "_" + resource_id[:6] + ("" if counter == 1 else str(counter))
                exposed = fresh[:MAX_NAME - len(suffix)] + suffix
                counter += 1
            taken.add(exposed)
            endpoint["gateway_name"] = exposed
    return result


def _cas(connection, resource_id: str, version: int, **changes) -> dict:
    row = connection.execute(update(resources).where(resources.c.id == resource_id, resources.c.version == version)
                             .values(**changes, version=resources.c.version + 1, updated_at=_now())
                             .returning(*resources.c)).mappings().first()
    if row is None:
        raise conflict()
    return dict(row)


def _upstream_error(exc: BaseException) -> HubError:
    if isinstance(exc, HubError):
        return exc
    if isinstance(exc, (TimeoutError, httpx2.TimeoutException)):
        return HubError("upstream_timeout", "API request timed out.", 504)
    return HubError("upstream_failed", "API request failed.", 502)


def _masked(text: str, secret: str | None) -> str:
    """An upstream that echoes the request must not hand the key to an Agent. A key of a few characters is left alone: it would
    match ordinary words."""
    if secret and len(secret) >= 8:
        for form in {secret, json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1]}:
            text = text.replace(form, "[credential]")
    return text


class APIGateway:
    def __init__(self, runtime, credentials, transport=None):
        self.runtime = runtime
        self.credentials = credentials
        self._transport = transport
        self._client: httpx2.AsyncClient | None = None

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def open(self):
        self._client = httpx2.AsyncClient(
            transport=self._transport, trust_env=True, follow_redirects=False,
            timeout=httpx2.Timeout(10.0, read=CALL_TIMEOUT),
            limits=httpx2.Limits(max_connections=16, max_keepalive_connections=8),
        )

    async def close(self):
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    # ----- synchronous persistence (called from worker threads) -----

    def _current(self, connection, resource_id: str) -> tuple[dict, dict]:
        resource = connection.execute(select(resources).where(resources.c.id == resource_id)).mappings().first()
        api = connection.execute(select(api_connections).where(api_connections.c.resource_id == resource_id)).mappings().first()
        if resource is None or api is None:
            raise HubError("not_found", "API connection was not found.", 404)
        return dict(resource), dict(api)

    def get(self, resource_id: str) -> dict:
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            return connection_dto(*self._current(connection, resource_id))

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            ids = connection.execute(select(resources.c.id).join(api_connections)
                                     .order_by(resources.c.created_at, resources.c.id)).scalars()
            return [connection_dto(*self._current(connection, resource_id)) for resource_id in ids]

    def _check_credential(self, connection, auth: dict) -> None:
        if "credential_id" in auth and not self.credentials.exists(connection, auth["credential_id"]):
            raise validation_error()

    def create(self, payload: dict) -> dict:
        document = validate_document(payload, required=True)
        now = _now()
        resource = {"id": str(uuid4()), "type": "api", "name": document["name"], "description": document["description"],
                    "enabled": False, "capabilities": [], "credential_ref": None, "version": 1,
                    "status": "unconfigured", "created_at": now, "updated_at": now}
        with self.store.transaction(write=True) as connection:
            self._check_credential(connection, document["auth"])
            endpoints = assign_names(resource["name"], resource["id"], [], document["endpoints"], gateway_names(connection))
            api = {"resource_id": resource["id"], "base_url": document["base_url"], **_auth_columns(document["auth"]),
                   "headers": document["headers"], "endpoints": endpoints, "tested": False,
                   "last_test_at": None, "last_error": None}
            connection.execute(resources.insert().values(**resource))
            connection.execute(api_connections.insert().values(**api))
            return connection_dto(resource, api)

    def patch(self, resource_id: str, expected_version: int, changes: dict, keep_secrets: bool = False) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        document = validate_document(changes, required=False)
        if type(keep_secrets) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            resource, api = self._current(connection, resource_id)
            if "auth" in document:
                self._check_credential(connection, document["auth"])
            values = {key: document[key] for key in ("name", "description") if key in document}
            updated = dict(api)
            if "base_url" in document:
                updated["base_url"] = document["base_url"]
            if "auth" in document:
                updated.update(_auth_columns(document["auth"]))
            if (not keep_secrets and updated["credential_id"] is not None and updated["credential_id"] == api["credential_id"]
                    and origin(updated["base_url"]) != origin(api["base_url"])):
                raise secret_confirm_required()
            if "headers" in document:
                updated["headers"] = document["headers"]
            if "endpoints" in document:
                updated["endpoints"] = assign_names(values.get("name", resource["name"]), resource_id, api["endpoints"],
                                                    document["endpoints"], gateway_names(connection, resource_id))
            if any(updated[key] != api[key] for key in _CONFIG_COLUMNS):
                values["enabled"] = False
                updated.update(tested=False, last_test_at=None, last_error=None)
            elif not any(endpoint["enabled"] for endpoint in updated["endpoints"]):
                values["enabled"] = False
            row = _cas(connection, resource_id, expected_version, **values)
            connection.execute(update(api_connections).where(api_connections.c.resource_id == resource_id)
                               .values(**{key: updated[key] for key in _API_COLUMNS}))
            return connection_dto(row, updated)

    def set_enabled(self, resource_id: str, expected_version: int, enabled: bool) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if type(enabled) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            resource, api = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            if enabled and (not api["tested"] or not any(endpoint["enabled"] for endpoint in api["endpoints"])):
                raise HubError("api_not_tested", "Test the connection and enable an endpoint before enabling it.", 409)
            row = _cas(connection, resource_id, expected_version, enabled=enabled)
            return connection_dto(row, api)

    def delete(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction(write=True) as connection:
            resource, _ = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            connection.execute(delete(resources).where(resources.c.id == resource_id))

    def _finish_test(self, snapshot: dict, error: HubError | None) -> dict:
        with self.store.transaction(write=True) as connection:
            try:
                _, api = self._current(connection, snapshot["id"])
            except HubError as exc:
                if exc.code == "not_found":
                    raise conflict() from None
                raise
            # A failed endpoint test is recorded; it never revokes a connection
            # whose other endpoints are serving.
            api.update(tested=api["tested"] or error is None, last_test_at=_now(),
                       last_error=None if error is None else {"code": error.code, "message": error.message})
            row = _cas(connection, snapshot["id"], snapshot["version"])
            connection.execute(update(api_connections).where(api_connections.c.resource_id == snapshot["id"])
                               .values(tested=api["tested"], last_test_at=api["last_test_at"], last_error=api["last_error"]))
            return connection_dto(row, api)

    def exposed_endpoints(self) -> list[tuple[dict, dict]]:
        return [(dto, endpoint) for dto in self.list() if dto["enabled"] and dto["tested"]
                for endpoint in dto["endpoints"] if endpoint["enabled"]]

    def _authorized(self, resource_id: str, endpoint_name: str) -> tuple[dict, dict]:
        try:
            dto = self.get(resource_id)
        except HubError:
            raise denied() from None
        if not dto["enabled"] or not dto["tested"]:
            raise denied()
        endpoint = next((item for item in dto["endpoints"] if item["name"] == endpoint_name and item["enabled"]), None)
        if endpoint is None:
            raise denied()
        return dto, endpoint

    # ----- upstream requests (event loop) -----

    async def _secret(self, dto: dict) -> str | None:
        if dto["auth"]["type"] == "none":
            return None
        value = await asyncio.to_thread(self.credentials.secret, dto["auth"]["credential_id"])
        if value is None:
            raise HubError("credential_missing", "Credential secret is not available.", 502)
        return value

    def _build(self, dto: dict, endpoint: dict, arguments, secret: str | None) -> httpx2.Request:
        if not isinstance(arguments, dict) or self._client is None:
            raise validation_error() if self._client is not None else HubError("not_ready", "Backend is not ready.", 503)
        headers = dict(dto["headers"])
        if dto["auth"]["type"] == "bearer":
            headers["Authorization"] = "Bearer " + secret
        elif dto["auth"]["type"] == "header":
            headers[dto["auth"]["name"]] = secret
        url = dto["base_url"].rstrip("/") + endpoint["path"]
        params = content = None
        if endpoint["method"] in {"GET", "DELETE"}:
            params = {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                      for key, value in arguments.items()}
        else:
            content = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
            if len(content) > MAX_REQUEST_BYTES:
                raise HubError("request_too_large", "Request body exceeds the limit.", 413)
            if not any(key.lower() == "content-type" for key in headers):
                headers["Content-Type"] = "application/json"
        try:
            return self._client.build_request(endpoint["method"], url, params=params, content=content, headers=headers)
        except Exception:
            # e.g. a non-ASCII secret or header; never render the offending value.
            raise HubError("request_invalid", "Request could not be built from this configuration.", 502) from None

    async def _send(self, request: httpx2.Request, timeout: float, secret: str | None = None) -> tuple[int, str, object]:
        chunks: list[bytes] = []
        size = 0
        async with asyncio.timeout(timeout):
            response = await self._client.send(request, stream=True)
            try:
                if 300 <= response.status_code < 400:
                    raise HubError("upstream_redirect", "API redirects are not supported.", 502)
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise HubError("upstream_too_large", "API response exceeds the limit.", 502)
                    chunks.append(chunk)
            finally:
                await response.aclose()
        raw = b"".join(chunks)
        try:
            text = raw.decode(response.charset_encoding or "utf-8", errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")
        text = _masked(text, secret)
        body: object = text
        # A parsed body becomes the MCP structured result, which the SDK serializes on the
        # loop (about 170 ms/MiB for small-object graphs); larger JSON is delivered as text.
        if len(raw) <= MAX_STRUCTURED_BYTES and "json" in response.headers.get("content-type", "").lower():
            try:
                body = json.loads(text)
            except ValueError:
                body = text
        return response.status_code, text, body

    async def _invoke(self, dto: dict, endpoint: dict, arguments, timeout: float) -> tuple[int, str, object]:
        started = time.perf_counter()
        status = None
        error_type = None
        try:
            secret = await self._secret(dto)
            request = self._build(dto, endpoint, arguments, secret)
            status, text, body = await self._send(request, timeout, secret)
            return status, text, body
        except HubError as exc:
            error_type = exc.code
            raise
        except (TimeoutError, httpx2.HTTPError) as exc:
            error_type = type(exc).__name__
            raise _upstream_error(exc) from None
        finally:
            fields = {"resource_id": dto["id"], "endpoint": endpoint["gateway_name"],
                      "duration_ms": round((time.perf_counter() - started) * 1000, 3)}
            if status is not None:
                fields["status_code"] = status
            if error_type is not None:
                fields["error_type"] = error_type
            try:
                await asyncio.to_thread(self.runtime.log, "api_call", **fields)
            except Exception:
                pass

    async def test(self, resource_id: str, expected_version: int, endpoint_name: str) -> dict:
        _version(expected_version)
        snapshot = await asyncio.to_thread(self.get, resource_id)
        if snapshot["version"] != expected_version:
            raise conflict()
        endpoint = next((item for item in snapshot["endpoints"] if item["name"] == endpoint_name), None)
        if endpoint is None:
            raise validation_error()
        if endpoint["sample"] is None:
            raise HubError("sample_required", "Endpoint has no sample request to test with.", 422)
        started = time.monotonic()
        try:
            status, _, body = await self._invoke(snapshot, endpoint, endpoint["sample"], TEST_TIMEOUT)
        except HubError as exc:
            if exc.code in {"not_ready", "validation_error"}:
                raise
            error = exc
        else:
            error = None if 200 <= status < 300 else HubError("upstream_status", f"Upstream returned HTTP {status}.", 502)
        if error is None:
            # The UI shows what the endpoint answered, next to its Test button.
            elapsed = round((time.monotonic() - started) * 1000)
            preview = await asyncio.to_thread(lambda: body if isinstance(body, str) else json.dumps(body, ensure_ascii=False))
            try:
                secret = await self._secret(snapshot)
            except HubError:
                secret = None
            if secret:  # an upstream that echoes the request must not show the key in the UI
                preview = preview.replace(secret, "[credential]")
            dto = await asyncio.to_thread(self._finish_test, snapshot, None)
            return dict(dto, test_result={"endpoint": endpoint_name, "status": status, "duration_ms": elapsed,
                                          "body": preview[:4096], "truncated": len(preview) > 4096})
        await asyncio.to_thread(self._finish_test, snapshot, error)
        raise error

    async def invoke(self, resource_id: str, endpoint_name: str, arguments) -> tuple[int, str, object]:
        """Policy is re-read from SQLite on every call; nothing is cached."""
        dto, endpoint = await asyncio.to_thread(self._authorized, resource_id, endpoint_name)
        return await self._invoke(dto, endpoint, arguments, CALL_TIMEOUT)

    async def call(self, resource_id: str, endpoint_name: str, arguments) -> dict:
        status, _, body = await self.invoke(resource_id, endpoint_name, arguments)
        return {"status": status, "body": body}
