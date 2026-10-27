"""Persistent MCP policy and independent, bounded, on-demand upstream sessions."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sys
from uuid import uuid4

from fastmcp import Client
import httpx2
from mcp import ClientSession
from mcp.shared.exceptions import MCPError
from mcp_types import REQUEST_TIMEOUT
from sqlalchemy import delete, select, update

from .errors import HubError, validation_error
from .mcp_config import import_document, metadata_fields, text, validate_config
from .mcp_execution import (
    ManagedHttpTransport as StreamableHttpTransport,
    ManagedStdioTransport as StdioTransport,
    OwnedProcessGroup, python_command, schema_job, unsupported_launcher,
)
from .registry import _id, _now, _version
from .store import mcp_servers, resources

TEST_TIMEOUT = 8.0
CALL_TIMEOUT = 10.0
MAX_TOOLS = 256
MAX_WAITING = 32


def conflict() -> HubError:
    return HubError("version_conflict", "Resource version has changed.", 409)


def denied() -> HubError:
    return HubError("tool_unavailable", "Tool is not currently available.", 409)


def server_dto(resource: dict, server: dict) -> dict:
    status = ("failed" if server["last_error"] else "unconfigured" if not server["tested"]
              else "ready" if resource["enabled"] else "stopped")
    return dict(resource, status=status, **{key: server[key] for key in (
        "config", "tested", "last_test_at", "last_error", "tools"
    )})


def gateway_name(resource_id: str, raw_name: str) -> str:
    # Resource identity is stable through rename/restart; the raw-name digest
    # allows arbitrary upstream names without truncation collisions.
    return "m_" + resource_id.replace("-", "") + "_" + hashlib.sha256(raw_name.encode()).hexdigest()[:28]


def tool_identity(tool: dict) -> tuple:
    return tool["name"], tool["description"], tool["input_schema"], tool["output_schema"]


def check_schema(schema: dict) -> None:
    if not isinstance(schema, dict) or len(json.dumps(schema).encode()) > 65536:
        raise ValueError("Invalid tool schema")
    # All schema semantics, including dialect-aware reference locations, run
    # in the terminating worker. Keyword-looking instance data is not a schema.


def discovered_tools(resource_id: str, discovered: list, previous: list[dict]) -> list[dict]:
    if len(discovered) > MAX_TOOLS:
        raise ValueError("Too many tools")
    old = {tool["name"]: tool for tool in previous}
    result = []
    names = set()
    for item in discovered:
        raw = item.model_dump(by_alias=False)
        name = text(raw["name"], 256)
        if name in names:
            raise ValueError("Duplicate tool")
        names.add(name)
        description = raw.get("description")
        if description is not None:
            text(description, 8192, empty=True)
        input_schema = raw["input_schema"]
        output_schema = raw.get("output_schema")
        check_schema(input_schema)
        if output_schema is not None:
            check_schema(output_schema)
        tool = {"name": name, "gateway_name": gateway_name(resource_id, name), "description": description,
                "input_schema": input_schema, "output_schema": output_schema, "selected": False}
        prior = old.get(name)
        if prior is not None and tool_identity(prior) == tool_identity(tool):
            tool["selected"] = prior["selected"]
        result.append(tool)
    return result


async def _ignore_log(*args, **kwargs):
    return None


async def _finish_cleanup(task):
    """Keep owned cleanup alive through repeated native request cancellation."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError()
    return result


async def _reject_redirect(response):
    # MCP SDK explicitly follows same-origin redirects independently of the
    # HTTP client's setting. Reject them before SDK code receives the response.
    if 300 <= response.status_code < 400:
        raise HubError("upstream_redirect", "MCP redirects are not supported.", 502)
    if response.status_code in {401, 403}:
        raise HubError("upstream_auth_required", "MCP authentication is not supported in this stage.", 502)


async def _bound_cleanup_request(request):
    if request.method == "DELETE":
        request.extensions["timeout"] = {key: 1.0 for key in ("connect", "read", "write", "pool")}


def _http_client(**kwargs):
    return httpx2.AsyncClient(
        headers=kwargs.get("headers"), auth=None, trust_env=False,
        follow_redirects=False, timeout=httpx2.Timeout(2.0, read=5.0),
        event_hooks={"response": [_reject_redirect], "request": [_bound_cleanup_request]},
    )


def _upstream_error(exc: BaseException) -> HubError:
    # SDK task-group exceptions form a graph: a group's context can point back
    # to its own leaf. Bound work and visit each object once, without rendering
    # arbitrary upstream text or assuming exception chains form a tree.
    pending = [exc]
    visited: set[int] = set()
    timeout = False
    while pending and len(visited) < 64:
        current = pending.pop(0)
        if id(current) in visited:
            continue
        visited.add(id(current))
        if isinstance(current, HubError) and (current.code.startswith("upstream_") or current.code == "unsupported_launcher"):
            return current
        if isinstance(current, (TimeoutError, httpx2.TimeoutException)) or (isinstance(current, MCPError) and current.code == REQUEST_TIMEOUT):
            timeout = True
        if isinstance(current, httpx2.HTTPStatusError) and current.response.status_code in {401, 403}:
            return HubError("upstream_auth_required", "MCP authentication is not supported in this stage.", 502)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions[:64])
        pending.extend(item for item in (current.__cause__, current.__context__) if item is not None)
    if timeout:
        return HubError("upstream_timeout", "MCP operation timed out.", 504)
    return HubError("upstream_failed", "MCP connection or operation failed.", 502)


class MCPManager:
    def __init__(self, runtime):
        self.runtime = runtime
        self._slots = asyncio.Semaphore(4)
        self._pending = 0
        self._tasks: set[asyncio.Task] = set()
        self._relays: dict[asyncio.Task, OwnedProcessGroup] = {}
        self._aborters = {}
        self._closing = False
        # Upstream logs contain arbitrary server text and URLs. The business
        # logger records only fixed errors; keep dependency diagnostics private.
        for namespace in ("fastmcp.client", "mcp.client", "httpx2", "httpcore2"):
            logger = logging.getLogger(namespace)
            logger.handlers = [logging.NullHandler()]
            logger.propagate = False

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def open(self):
        self._closing = False
        self._slots = asyncio.Semaphore(4)

    def _current(self, connection, resource_id: str) -> tuple[dict, dict]:
        resource = connection.execute(select(resources).where(resources.c.id == resource_id)).mappings().first()
        server = connection.execute(select(mcp_servers).where(mcp_servers.c.resource_id == resource_id)).mappings().first()
        if resource is None or server is None:
            raise HubError("not_found", "MCP server was not found.", 404)
        return dict(resource), dict(server)

    def get(self, resource_id: str) -> dict:
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            return server_dto(*self._current(connection, resource_id))

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            ids = connection.execute(select(resources.c.id).join(mcp_servers).order_by(resources.c.created_at, resources.c.id)).scalars()
            return [server_dto(*self._current(connection, resource_id)) for resource_id in ids]

    def _insert(self, connection, fields, config):
        now = _now()
        resource = dict(fields, id=str(uuid4()), version=1, status="unconfigured", created_at=now, updated_at=now)
        server = {"resource_id": resource["id"], "config": config, "tested": False,
                  "last_test_at": None, "last_error": None, "tools": []}
        connection.execute(resources.insert().values(**resource))
        connection.execute(mcp_servers.insert().values(**server))
        return server_dto(resource, server)

    def create(self, payload: dict) -> dict:
        if not isinstance(payload, dict) or not {"name", "config"} <= payload.keys() or not payload.keys() <= {"name", "description", "config"}:
            raise validation_error()
        fields = metadata_fields(payload["name"], payload.get("description", ""))
        config = validate_config(payload["config"], self.runtime.paths.root)
        with self.store.transaction(write=True) as connection:
            return self._insert(connection, fields, config)

    def import_servers(self, document) -> list[dict]:
        entries = import_document(document, self.runtime.paths.root)
        with self.store.transaction(write=True) as connection:
            return [self._insert(connection, fields, config) for fields, config in entries]

    def _cas(self, connection, resource_id, version, **changes):
        row = connection.execute(update(resources).where(resources.c.id == resource_id, resources.c.version == version)
                                 .values(**changes, version=resources.c.version + 1, updated_at=_now()).returning(*resources.c)).mappings().first()
        if row is None:
            raise conflict()
        return dict(row)

    def patch(self, resource_id: str, expected_version: int, changes: dict) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if not isinstance(changes, dict) or not changes or not changes.keys() <= {"name", "description", "config"}:
            raise validation_error()
        config = validate_config(changes["config"], self.runtime.paths.root) if "config" in changes else None
        with self.store.transaction(write=True) as connection:
            current, server = self._current(connection, resource_id)
            fields = metadata_fields(changes.get("name", current["name"]), changes.get("description", current["description"]))
            values = {key: fields[key] for key in ("name", "description")}
            if config is not None and config != server["config"]:
                values["enabled"] = False
                server.update(config=config, tested=False, last_test_at=None, last_error=None, tools=[])
            row = self._cas(connection, resource_id, expected_version, **values)
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == resource_id).values(**server))
            return server_dto(row, server)

    def select_tools(self, resource_id: str, expected_version: int, selected_tools: list[str]) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if not isinstance(selected_tools, list) or any(not isinstance(name, str) or "\x00" in name for name in selected_tools) or len(set(selected_tools)) != len(selected_tools):
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            resource, server = self._current(connection, resource_id)
            names = {tool["name"] for tool in server["tools"]}
            if not set(selected_tools) <= names:
                raise validation_error()
            tools = [dict(tool, selected=tool["name"] in selected_tools) for tool in server["tools"]]
            row = self._cas(connection, resource_id, expected_version, enabled=resource["enabled"] and bool(selected_tools))
            server["tools"] = tools
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == resource_id).values(tools=tools))
            return server_dto(row, server)

    def set_enabled(self, resource_id: str, expected_version: int, enabled: bool) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if type(enabled) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            resource, server = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            if enabled and (not server["tested"] or not any(tool["selected"] for tool in server["tools"])):
                raise HubError("mcp_not_tested", "Test the server and select tools before enabling it.", 409)
            row = self._cas(connection, resource_id, expected_version, enabled=enabled)
            return server_dto(row, server)

    def delete(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction(write=True) as connection:
            resource, _ = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            connection.execute(delete(resources).where(resources.c.id == resource_id))

    def _environment(self, resource_id: str) -> dict[str, str]:
        base = self.runtime.paths.data / "mcp" / resource_id
        paths = {"TMPDIR": base / "tmp", "TMP": base / "tmp", "TEMP": base / "tmp",
                 "XDG_CACHE_HOME": base / "cache", "XDG_CONFIG_HOME": base / "config",
                 "XDG_DATA_HOME": base / "data", "XDG_STATE_HOME": base / "state",
                 "UV_CACHE_DIR": base / "uv-cache"}
        for path in paths.values():
            self.runtime.paths.check(path, directory=True)
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        paths["PYTHONPYCACHEPREFIX"] = self._shared_pycache()
        return {key: str(path) for key, path in paths.items()} | {
            "PATH": os.defpath, "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1",
            "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring", "UV_OFFLINE": "true",
            "UV_PYTHON_DOWNLOADS": "never", "SUBERGAR_WORKSPACE_ROOT": str(self.runtime.paths.root),
        }

    def _shared_pycache(self) -> Path:
        paths = self.runtime.paths
        selected = paths.root / ".cache" / "pycache" / "subergar"
        prefix = sys.pycache_prefix
        if isinstance(prefix, str):
            candidate = Path(prefix)
            # Reject an outside prefix before resolving or creating anything
            # there. A managed interpreter's existing cache is already warm.
            if candidate.is_absolute() and candidate.is_relative_to(paths.root):
                try:
                    paths.check(candidate, directory=True)
                except HubError:
                    pass
                else:
                    selected = candidate
        paths.check(selected, directory=True)
        try:
            selected.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            raise HubError("unsafe_path", "Managed path is not safe.", 400) from None
        paths.check(selected, directory=True)
        return selected

    @asynccontextmanager
    async def _session(self, server: dict, output_schema=None):
        config = validate_config(server["config"], self.runtime.paths.root)
        errlog = None
        stderr_path = None
        owned_group = None
        operation = asyncio.current_task()
        manager = self

        class BoundedSession(ClientSession):
            async def validate_tool_result(self, name, result):
                # Replace the SDK's synchronous jsonschema validation through
                # its public session-class extension point. Validate against
                # the tested schema that was admitted for this operation.
                if output_schema is None:
                    return
                if result.structured_content is None and "structured_content" not in result.model_fields_set:
                    raise HubError("upstream_invalid_output", "MCP tool output does not match its schema.", 502)
                try:
                    await manager._validate_schema_value(server["id"], output_schema, result.structured_content)
                except HubError as exc:
                    if exc.code == "schema_timeout":
                        raise HubError("upstream_timeout", "MCP operation timed out.", 504) from None
                    raise HubError("upstream_invalid_output", "MCP tool output does not match its schema.", 502) from None

        transport = None
        client = None
        try:
            if config["transport"] == "stdio":
                command = config["command"]
                if unsupported_launcher(command, config["args"]):
                    raise HubError("unsupported_launcher", "Use an installed MCP command or a project script.", 502)
                if python_command(command):
                    command = sys.executable
                else:
                    command = shutil.which(command)
                    if command is None:
                        raise HubError("upstream_command_missing", "MCP executable is not installed.", 502)
                env = self._environment(server["id"])
                stderr_path = Path(env["TMPDIR"]) / (str(uuid4()) + ".stderr")
                fd = self.runtime.paths.open_file(stderr_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                errlog = os.fdopen(fd, "w")
                stderr_path.unlink()
                owned_group = OwnedProcessGroup(self.runtime.paths, Path(env["TMPDIR"]))
                self._relays[operation] = owned_group
                async def abort():
                    try:
                        await owned_group.disconnect_bridge()
                    finally:
                        if transport is not None:
                            await transport.close()
                self._aborters[operation] = abort
                await owned_group.start(command, config["args"], env, config["cwd"], errlog)
                command, args = owned_group.command()
                transport = StdioTransport(command=command, args=args, cwd=config["cwd"],
                                           env=env, keep_alive=False, log_file=errlog, session_class=BoundedSession)
            else:
                transport = StreamableHttpTransport(url=config["url"], auth=None, httpx_client_factory=_http_client,
                                                   session_class=BoundedSession)
            client = Client(transport, name="subergar-upstream", timeout=5, init_timeout=6,
                            auth=None, cache=False, log_handler=_ignore_log, progress_handler=_ignore_log)
            async with client:
                try:
                    yield client
                finally:
                    if owned_group is not None:
                        await _finish_cleanup(asyncio.create_task(owned_group.disconnect_bridge()))
        finally:
            # A native cancellation may leave Client's shielded stopper running.
            # Complete that cleanup before releasing capacity or closing files.
            async def cleanup():
                try:
                    if client is not None:
                        await client.close()
                finally:
                    try:
                        if transport is not None:
                            await transport.close()
                    finally:
                        if owned_group is not None:
                            await owned_group.close()
            cleanup_task = asyncio.create_task(cleanup())
            try:
                await _finish_cleanup(cleanup_task)
            finally:
                if self._relays.get(operation) is owned_group:
                    self._relays.pop(operation, None)
                    self._aborters.pop(operation, None)
                if errlog is not None:
                    errlog.close()
                if stderr_path is not None:
                    stderr_path.unlink(missing_ok=True)

    async def _validate_schema_value(self, resource_id: str, schema: dict, value):
        await schema_job(self.runtime.paths, self._environment(resource_id),
                         {"operation": "validate", "schema": schema, "value": value})

    async def _run(self, snapshot, function, timeout):
        if self._closing:
            raise HubError("not_ready", "Backend is not ready.", 503)
        if self._pending >= MAX_WAITING + 4:
            raise HubError("upstream_busy", "MCP operation queue is full.", 503)
        self._pending += 1
        async def execute():
            async with self._slots:
                try:
                    current = self.get(snapshot["id"])
                except HubError as exc:
                    if exc.code == "not_found":
                        raise conflict() from None
                    raise
                if current["version"] != snapshot["version"]:
                    raise conflict()
                return await function(current)
        task = asyncio.create_task(execute())
        self._tasks.add(task)
        try:
            try:
                return await asyncio.wait_for(asyncio.shield(task), timeout)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()
                try:
                    abort = self._aborters.get(task)
                    if abort is not None:
                        await _finish_cleanup(asyncio.create_task(abort()))
                finally:
                    await _finish_cleanup(asyncio.gather(task, return_exceptions=True))
                raise
        finally:
            self._pending -= 1
            self._tasks.discard(task)

    def _finish_test(self, snapshot: dict, tools: list[dict] | None, error: HubError | None) -> dict:
        with self.store.transaction(write=True) as connection:
            try:
                _, server = self._current(connection, snapshot["id"])
            except HubError as exc:
                if exc.code == "not_found":
                    raise conflict() from None
                raise
            server.update(tested=error is None, last_test_at=_now(),
                          last_error=None if error is None else {"code": error.code, "message": error.message})
            if tools is not None:
                server["tools"] = tools
            enabled = snapshot["enabled"] and error is None and any(tool["selected"] for tool in server["tools"])
            row = self._cas(connection, snapshot["id"], snapshot["version"], enabled=enabled)
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == snapshot["id"]).values(**server))
            return server_dto(row, server)

    async def test(self, resource_id: str, expected_version: int) -> dict:
        _version(expected_version)
        snapshot = self.get(resource_id)
        if snapshot["version"] != expected_version:
            raise conflict()
        async def discover(current):
            async with self._session(current) as client:
                found = await client.list_tools()
                tools = discovered_tools(current["id"], found, current["tools"])
                schemas = [tool[key] for tool in tools for key in ("input_schema", "output_schema")
                           if tool[key] is not None]
                try:
                    await schema_job(self.runtime.paths, self._environment(current["id"]),
                                     {"operation": "check", "schemas": schemas})
                except HubError as exc:
                    if exc.code == "schema_timeout":
                        raise HubError("upstream_timeout", "MCP operation timed out.", 504) from None
                    raise HubError("upstream_invalid_schema", "MCP tools have an invalid schema.", 502) from None
                return tools
        try:
            tools = await self._run(snapshot, discover, TEST_TIMEOUT)
        except HubError as exc:
            if exc.code in {"version_conflict", "not_found", "not_ready", "upstream_busy"}:
                raise
            error = _upstream_error(exc)
        except Exception as exc:
            error = _upstream_error(exc)
        else:
            return self._finish_test(snapshot, tools, None)
        self._finish_test(snapshot, None, error)
        raise error from None

    def exposed_tools(self) -> list[tuple[dict, dict]]:
        return [(server, tool) for server in self.list() if server["enabled"] and server["tested"]
                for tool in server["tools"] if tool["selected"]]

    def _authorized(self, resource_id, raw_name, identity):
        try:
            server = self.get(resource_id)
        except HubError:
            raise denied() from None
        if not server["enabled"] or not server["tested"]:
            raise denied()
        tool = next((tool for tool in server["tools"] if tool["name"] == raw_name and tool["selected"]), None)
        if tool is None or tool_identity(tool) != identity:
            raise denied()
        return server, tool

    async def call(self, resource_id: str, raw_name: str, identity: tuple, arguments: dict):
        snapshot, tool = self._authorized(resource_id, raw_name, identity)
        def recheck():
            latest, _ = self._authorized(resource_id, raw_name, identity)
            if latest["version"] != snapshot["version"]:
                raise conflict()
        async def invoke(current):
            try:
                await self._validate_schema_value(resource_id, tool["input_schema"], arguments)
            except HubError as exc:
                if exc.code == "schema_timeout":
                    raise HubError("upstream_timeout", "MCP operation timed out.", 504) from None
                raise HubError("invalid_tool_arguments", "Tool arguments do not match the input schema.", 422) from None
            recheck()
            async with self._session(current, output_schema=tool["output_schema"]) as client:
                # Connecting/initializing may await for seconds. Revocation or
                # configuration changes during that wait must stop tools/call.
                recheck()
                return await client.call_tool_mcp(raw_name, arguments, timeout=5)
        try:
            return await self._run(snapshot, invoke, CALL_TIMEOUT)
        except HubError:
            raise
        except Exception as exc:
            raise _upstream_error(exc) from None

    async def close(self):
        self._closing = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        aborters = [self._aborters[task] for task in tasks if task in self._aborters]
        if aborters:
            await asyncio.gather(*(abort() for abort in aborters), return_exceptions=True)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
