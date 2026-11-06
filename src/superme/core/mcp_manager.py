"""Persistent MCP policy and bounded, on-demand upstream sessions."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
from uuid import uuid4

from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
import httpx2
from jsonschema.validators import validator_for
from mcp.shared.exceptions import MCPError
from mcp_types import REQUEST_TIMEOUT
from sqlalchemy import delete, select, update

from .errors import HubError, validation_error
from . import icons
from .mcp_config import credential_ids, import_document, metadata_fields, stored_names, text, validate_config
from .registry import _id, _now, _version
from .store import gateway_names, mcp_servers, resources

TEST_TIMEOUT = 30.0
CALL_TIMEOUT = 60.0
MAX_TOOLS = 256
MAX_WAITING = 32
MAX_SCHEMA_BYTES = 65536
INSTALLER_COMMANDS = frozenset({"npx", "npm", "pnpm", "pnpx", "yarn", "bunx", "uv", "uvx", "pip", "pip3"})


def conflict() -> HubError:
    return HubError("version_conflict", "Resource version has changed.", 409)


def denied() -> HubError:
    return HubError("tool_unavailable", "Tool is not currently available.", 409)


def server_dto(resource: dict, server: dict) -> dict:
    status = ("failed" if server["last_error"] else "unconfigured" if not server["tested"]
              else "ready" if resource["enabled"] else "stopped")
    return dict(resource, status=status, icon=server.get("icon"), **{key: server[key] for key in (
        "config", "tested", "last_test_at", "last_error", "tools"
    )})


def server_icon(info) -> str | None:
    """P9: the server's own logo from its MCP serverInfo.icons (an https URL or a small data:image URI), if it has one."""
    icons = list(getattr(info, "icons", None) or [])[:16]
    for icon in sorted(icons, key=lambda item: getattr(item, "theme", None) == "dark"):
        src = getattr(icon, "src", None)
        if isinstance(src, str) and len(src) <= 65536 and re.match(r"https://|data:image/(png|jpeg|webp|gif|svg\+xml)[;,]", src):
            return src
    return None


def _slug(value: str, limit: int) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()[:limit].strip("_")


def gateway_name(server_name: str, raw_name: str) -> str:
    """server_tool, at most 50 characters so a client prefix like mcp__superme__ stays within OpenAI's 64 (user
    2026-11-03). The tool part keeps the original name whole when it fits, so names other tools' descriptions
    and results mention still match; it takes whatever length the server part leaves."""
    server = _slug(server_name, 24) or "mcp"
    return server + "_" + (_slug(raw_name, 49 - len(server)) or "tool")


def tool_identity(tool: dict) -> tuple:
    return tool["name"], tool["description"], tool["input_schema"], tool["output_schema"]


def check_schema(schema) -> None:
    if not isinstance(schema, dict) or len(json.dumps(schema).encode()) > MAX_SCHEMA_BYTES:
        raise ValueError("Invalid tool schema")
    validator_for(schema).check_schema(schema)


def discovered_tools(server: dict, discovered: list, taken: set[str]) -> list[dict]:
    """Normalize discovered tools, keeping stable names and prior selections."""
    if len(discovered) > MAX_TOOLS:
        raise ValueError("Too many tools")
    old = {tool["name"]: tool for tool in server["tools"]}
    found = []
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
        found.append({"name": name, "description": description, "input_schema": input_schema,
                      "output_schema": output_schema, "selected": False})
    # Reserve the names tools already have before assigning any newcomer, so a
    # re-test never moves an existing (possibly selected) tool's gateway name.
    reserved = {}
    for tool in found:
        prior = old.get(tool["name"])
        if prior is not None and prior["gateway_name"] not in taken:
            reserved[tool["name"]] = prior["gateway_name"]
            taken.add(prior["gateway_name"])
    for tool in found:
        exposed = reserved.get(tool["name"])
        if exposed is None:
            fresh = gateway_name(server["name"], tool["name"])
            exposed = fresh
            counter = 1
            while exposed in taken:
                suffix = "_" + server["id"][:6] + ("" if counter == 1 else str(counter))
                exposed = fresh[:64 - len(suffix)] + suffix
                counter += 1
            taken.add(exposed)
        tool["gateway_name"] = exposed
        prior = old.get(tool["name"])
        if prior is not None and tool_identity(prior) == tool_identity(tool):
            tool["selected"] = prior["selected"]
    return found


async def _ignore_log(*args, **kwargs):
    return None


async def _reject_redirect(response):
    # The MCP SDK follows same-origin redirects regardless of the HTTP client
    # setting. Reject them before SDK code receives the response.
    if 300 <= response.status_code < 400:
        raise HubError("upstream_redirect", "MCP redirects are not supported.", 502)
    if response.status_code in {401, 403}:
        raise HubError("upstream_auth_required", "The MCP server rejected the request as unauthorized; check its key or headers.", 502)


def _http_client(**kwargs):
    return httpx2.AsyncClient(
        headers=kwargs.get("headers"), auth=None, trust_env=False, follow_redirects=False,
        timeout=httpx2.Timeout(5.0, read=CALL_TIMEOUT), event_hooks={"response": [_reject_redirect]},
    )


def _upstream_error(exc: BaseException) -> HubError:
    # SDK task-group exceptions form a graph; visit each node once and never
    # render upstream text.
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
            return HubError("upstream_auth_required", "The MCP server rejected the request as unauthorized; check its key or headers.", 502)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions[:64])
        pending.extend(item for item in (current.__cause__, current.__context__) if item is not None)
    if timeout:
        return HubError("upstream_timeout", "MCP operation timed out.", 504)
    return HubError("upstream_failed", "MCP connection or operation failed.", 502)


class SecretFields:
    """P9 env / header secrets kept in the keyring under `<prefix>:<resource id>:<NAME>`; shared with P10 Tools."""

    SECRET_PREFIX = "mcp"
    credentials = None

    def _check_credentials(self, connection, config: dict) -> None:
        if any(self.credentials is None or not self.credentials.exists(connection, item) for item in credential_ids(config)):
            raise validation_error()

    def _keep_secrets(self, resource_id: str, config: dict, previous: dict) -> tuple[dict, bool]:
        """Writes secrets typed into the form to the keyring; returns the config to store and whether a value changed."""
        field = "env" if "env" in config else "headers" if "headers" in config else None
        if field is None:
            return config, False
        extras, kept, written = dict(config[field]), stored_names(previous), False
        for name, item in extras.items():
            if item == {"stored": True} and name not in kept:
                raise validation_error()
            if isinstance(item, dict) and "secret" in item:
                if self.credentials is None:
                    raise HubError("credential_store_unavailable", "Credential store did not keep the secret.", 500)
                self.credentials.write_secret(f"{self.SECRET_PREFIX}:{resource_id}:{name}", item["secret"])
                extras[name], written = {"stored": True}, True
        return {**config, field: extras}, written

    def _forget_secrets(self, resource_id: str, names) -> None:
        for name in names if self.credentials else ():
            self.credentials.forget_secret(f"{self.SECRET_PREFIX}:{resource_id}:{name}")

    async def _resolve(self, resource_id: str, extras: dict) -> dict[str, str]:
        """Plain values as written; secrets from the keyring, only for this connection."""
        result = {}
        for name, item in extras.items():
            if isinstance(item, dict):
                key = item.get("credential") or f"{self.SECRET_PREFIX}:{resource_id}:{name}"
                value = await asyncio.to_thread(self.credentials.secret, key) if self.credentials else None
                if value is None:
                    raise HubError("credential_missing", "Credential secret is not available.", 502)
                item = item.get("prefix", "") + value
            result[name] = item
        return result


class MCPManager(SecretFields):
    def __init__(self, runtime, credentials=None):
        self.runtime = runtime
        self.credentials = credentials  # P9: env / headers may name a stored credential
        self._slots = asyncio.Semaphore(4)
        self._pending = 0
        self._tasks: set[asyncio.Task] = set()
        self._closing = False
        # Dependency loggers may render upstream text and URLs; keep them out
        # of the process output. The business logger records fixed codes only.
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

    # ----- synchronous persistence (called from worker threads) -----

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
        self._check_credentials(connection, config)
        now = _now()
        resource = dict(fields, id=str(uuid4()), version=1, status="unconfigured", created_at=now, updated_at=now)
        typed = [name for name, item in (config.get("env") or config.get("headers") or {}).items() if isinstance(item, dict) and "secret" in item]
        try:
            config, _ = self._keep_secrets(resource["id"], config, {})
            server = {"resource_id": resource["id"], "config": config, "tested": False,
                      "last_test_at": None, "last_error": None, "tools": []}
            connection.execute(resources.insert().values(**resource))
            connection.execute(mcp_servers.insert().values(**server))
        except Exception:
            self._forget_secrets(resource["id"], typed)
            raise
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
            if current["version"] != expected_version:
                raise conflict()  # before any secret is written
            previous = server["config"]
            fields = metadata_fields(changes.get("name", current["name"]), changes.get("description", current["description"]))
            values = {key: fields[key] for key in ("name", "description")}
            written = False
            if config is not None:
                self._check_credentials(connection, config)
                config, written = self._keep_secrets(resource_id, config, previous)
            if config is not None and (config != previous or written):
                # P9 (user 2026-11-03): the switch and the tool selection stay; the server is not
                # served again until a test of the new configuration succeeds.
                server.update(config=config, tested=False, last_test_at=None, last_error=None)
            row = self._cas(connection, resource_id, expected_version, **values)
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == resource_id).values(**server))
        self._forget_secrets(resource_id, stored_names(previous) - stored_names(server["config"]))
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
            resource, server = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            connection.execute(delete(resources).where(resources.c.id == resource_id))
        self._forget_secrets(resource_id, stored_names(server["config"]))

    def _finish_test(self, snapshot: dict, tools: list[dict] | None, error: HubError | None, icon: str | None = None) -> dict:
        with self.store.transaction(write=True) as connection:
            try:
                _, server = self._current(connection, snapshot["id"])
            except HubError as exc:
                if exc.code == "not_found":
                    raise conflict() from None
                raise
            server.update(tested=error is None, last_test_at=_now(),
                          last_error=None if error is None else {"code": error.code, "message": error.message})
            # P9 (user 2026-11-03): the first discovery of a newly added server selects every tool and
            # switches it on; every later test keeps the selection and the switch as they are, a failed one
            # too: tested=false keeps its tools off the gateway until a good test serves them again.
            first = tools is not None and not server["tools"]
            if tools is not None:
                server["tools"] = [dict(tool, selected=True) for tool in tools] if first else tools
                server["icon"] = icon
            enabled = (snapshot["enabled"] or first) and any(tool["selected"] for tool in server["tools"])
            row = self._cas(connection, snapshot["id"], snapshot["version"], enabled=enabled)
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == snapshot["id"]).values(**server))
            return server_dto(row, server)

    def _taken_names(self, resource_id: str) -> set[str]:
        with self.store.transaction() as connection:
            return gateway_names(connection, resource_id)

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

    # ----- upstream sessions (event loop) -----

    def _environment(self, resource_id: str) -> dict[str, str]:
        base = self.runtime.paths.data / "mcp" / resource_id
        pycache = Path(sys.pycache_prefix) if sys.pycache_prefix else self.runtime.paths.root / ".cache" / "pycache"
        paths = {"TMPDIR": base / "tmp", "TMP": base / "tmp", "TEMP": base / "tmp",
                 "XDG_CACHE_HOME": base / "cache", "XDG_CONFIG_HOME": base / "config",
                 "XDG_DATA_HOME": base / "data", "XDG_STATE_HOME": base / "state",
                 "PYTHONPYCACHEPREFIX": pycache}
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        # The SDK adds only its safe default inheritance list (HOME, PATH, ...)
        # to this mapping; provider keys and proxies are not inherited.
        return {key: str(path) for key, path in paths.items()} | {
            "PYTHONNOUSERSITE": "1", "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
            "UV_OFFLINE": "true", "UV_PYTHON_DOWNLOADS": "never",
        }

    @asynccontextmanager
    async def _session(self, server: dict):
        config = validate_config(server["config"], self.runtime.paths.root)
        if config["transport"] == "stdio":
            command = config["command"]
            if Path(command).name.lower() in INSTALLER_COMMANDS:
                raise HubError("unsupported_launcher", "Use an installed MCP command or a project script.", 502)
            if command == sys.executable or re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", Path(command).name.lower()):
                command = sys.executable
            else:
                command = shutil.which(command)
                if command is None:
                    raise HubError("upstream_command_missing", "MCP executable is not installed.", 502)
            with open(os.devnull, "w") as errlog:
                env = self._environment(server["id"]) | await self._resolve(server["id"], config.get("env", {}))
                transport = StdioTransport(command=command, args=config["args"], cwd=config["cwd"],
                                           env=env, keep_alive=False, log_file=errlog)
                async with Client(transport, name="superme-upstream", timeout=CALL_TIMEOUT, init_timeout=TEST_TIMEOUT,
                                  auth=None, cache=False, log_handler=_ignore_log, progress_handler=_ignore_log) as client:
                    yield client
        else:
            transport = StreamableHttpTransport(url=config["url"], headers=await self._resolve(server["id"], config.get("headers", {})),
                                                auth=None, httpx_client_factory=_http_client)
            async with Client(transport, name="superme-upstream", timeout=CALL_TIMEOUT, init_timeout=TEST_TIMEOUT,
                              auth=None, cache=False, log_handler=_ignore_log, progress_handler=_ignore_log) as client:
                yield client

    async def _run(self, snapshot, function, timeout):
        if self._closing:
            raise HubError("not_ready", "Backend is not ready.", 503)
        if self._pending >= MAX_WAITING + 4:
            raise HubError("upstream_busy", "MCP operation queue is full.", 503)
        self._pending += 1

        async def execute():
            async with self._slots:
                try:
                    current = await asyncio.to_thread(self.get, snapshot["id"])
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
                await asyncio.gather(task, return_exceptions=True)
                raise
        finally:
            self._pending -= 1
            self._tasks.discard(task)

    async def test(self, resource_id: str, expected_version: int) -> dict:
        _version(expected_version)
        snapshot = await asyncio.to_thread(self.get, resource_id)
        if snapshot["version"] != expected_version:
            raise conflict()

        async def discover(current):
            async with self._session(current) as client:
                found = await client.list_tools()
                icon = server_icon(client.server_info)
                website = getattr(client.server_info, "website_url", None)
            taken = await asyncio.to_thread(self._taken_names, current["id"])
            try:
                # jsonschema metaschema checks cost ~1 ms/KiB; keep them off the loop.
                return await asyncio.to_thread(discovered_tools, current, found, taken), icon, website
            except Exception:
                raise HubError("upstream_invalid_schema", "MCP tools have an invalid schema.", 502) from None

        try:
            tools, icon, website = await self._run(snapshot, discover, TEST_TIMEOUT)
        except HubError as exc:
            if exc.code in {"version_conflict", "not_found", "not_ready", "upstream_busy"}:
                raise
            error = _upstream_error(exc)
        except Exception as exc:
            error = _upstream_error(exc)
        else:
            if tools:
                if icon is None:  # P9: no icon of its own; try its publisher's logo or its site's favicon
                    icon = await asyncio.to_thread(icons.mcp_icon, snapshot["config"], website if isinstance(website, str) else None)
                return await asyncio.to_thread(self._finish_test, snapshot, tools, None, icon)
            # P9 review: an empty listing fails the test and keeps the stored tools and selections, so the
            # next good test is not mistaken for a first discovery (which selects every tool).
            error = HubError("upstream_no_tools", "The MCP server listed no tools.", 502)
        await asyncio.to_thread(self._finish_test, snapshot, None, error)
        raise error from None

    async def call(self, resource_id: str, raw_name: str, identity: tuple, arguments: dict):
        snapshot, _ = await asyncio.to_thread(self._authorized, resource_id, raw_name, identity)

        async def recheck():
            latest, _ = await asyncio.to_thread(self._authorized, resource_id, raw_name, identity)
            if latest["version"] != snapshot["version"]:
                raise conflict()

        async def invoke(current):
            async with self._session(current) as client:
                # Connecting may take seconds; revocation during the handshake
                # must stop tools/call before it is sent.
                await recheck()
                return await client.call_tool_mcp(raw_name, arguments, timeout=CALL_TIMEOUT)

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
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
