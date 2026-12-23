"""Persistent MCP policy and bounded, on-demand upstream sessions."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import hashlib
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
from .mcp_config import _secret_items, credential_ids, import_document, metadata_fields, origin, secret_confirm_required, stored_names, text, validate_config
from .mcp_oauth import (EXCHANGE_SECONDS, AuthorizationCodeResult, KeyringStorage, Provider, SignIns, oauth_key, provided_client,
                        safe_error)
from .mcp_sessions import SessionPool
from .paths import search_path
from .registry import _id, _now, _version
from .store import gateway_names, mcp_servers, resources

TEST_TIMEOUT = 30.0
CALL_TIMEOUT = 60.0
MAX_TOOLS = 256
MAX_WAITING = 32
MAX_SCHEMA_BYTES = 65536
INSTALLER_COMMANDS = frozenset({"npx", "npm", "pnpm", "pnpx", "yarn", "bunx", "uv", "uvx", "pip", "pip3"})


def _is_installer(command: str) -> bool:
    return Path(command).name.lower() in INSTALLER_COMMANDS


def refuse_installer(config: dict) -> None:
    """Said when a server is saved, not only when it is tested. Servers saved earlier stay as they are and fail their test."""
    if config["transport"] == "stdio" and _is_installer(config["command"]):
        raise HubError("installer_not_supported", "Superme does not download MCP servers when it starts them. Install this one first (npm "
                       "install -g or uv tool install), then enter the installed command.", 422)


def conflict() -> HubError:
    return HubError("version_conflict", "Resource version has changed.", 409)


def denied() -> HubError:
    return HubError("tool_unavailable", "Tool is not currently available.", 409)


def server_dto(resource: dict, server: dict, oauth: dict | None = None) -> dict:
    status = ("failed" if server["last_error"] else "unconfigured" if not server["tested"]
              else "ready" if resource["enabled"] else "stopped")
    return dict(resource, status=status, icon=server.get("icon"), oauth=oauth, **{key: server[key] for key in (
        "config", "tested", "last_test_at", "last_error", "tools"
    )})


def _oauth_identity(config: dict) -> tuple:
    """What a sign-in is bound to: the server URL and the client the user gave."""
    auth = config.get("auth") or {}
    return config.get("url"), bool(auth), auth.get("client_id"), json.dumps(auth.get("client_secret"), sort_keys=True)


def carries_secrets(config: dict, previous: dict) -> bool:
    """Whether a saved secret would start going to another host than the one it was entered for."""
    if config["transport"] != "streamable-http" or previous.get("url") and origin(config["url"]) == origin(previous["url"]):
        return False
    before = previous.get("headers") or {}
    return (any(isinstance(item, dict) and "secret" not in item and ("stored" in item or item == before.get(name))
                for name, item in (config.get("headers") or {}).items())
            or (config.get("auth") or {}).get("client_secret") == {"stored": True})


def server_icon(info) -> str | None:
    """The server's own logo from its MCP serverInfo.icons (an https URL or a small data:image URI), if it has one."""
    icons = list(getattr(info, "icons", None) or [])[:16]
    for icon in sorted(icons, key=lambda item: getattr(item, "theme", None) == "dark"):
        src = getattr(icon, "src", None)
        if isinstance(src, str) and len(src) <= 65536 and re.match(r"https://|data:image/(png|jpeg|webp|gif|svg\+xml)[;,]", src):
            return src
    return None


def _slug(value: str, limit: int) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()[:limit].strip("_")


MAX_NAME = 50


def gateway_name(server_name: str, raw_name: str) -> str:
    """server_tool, at most 50 characters so a client prefix like mcp__superme__ stays within OpenAI's 64 (user
    2026-11-03). The tool part keeps the original name whole when it fits, so names other tools' descriptions
    and results mention still match; it takes whatever length the server part leaves."""
    server = _slug(server_name, 24) or "mcp"
    return server + "_" + (_slug(raw_name, MAX_NAME - 1 - len(server)) or "tool")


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
    name_tools(server, found, taken)
    for tool in found:
        prior = old.get(tool["name"])
        if prior is not None and tool_identity(prior) == tool_identity(tool):
            tool["selected"] = prior["selected"]
    return found


def name_tools(server: dict, found: list[dict], taken: set[str]) -> None:
    """A gateway name for every tool, none of them in `taken`."""
    old, taken = {tool["name"]: tool for tool in server["tools"]}, set(taken)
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
                exposed = fresh[:MAX_NAME - len(suffix)] + suffix
                counter += 1
            taken.add(exposed)
        tool["gateway_name"] = exposed


async def _ignore_log(*args, **kwargs):
    return None


async def _reject_redirect(response):
    # The MCP SDK follows same-origin redirects regardless of the HTTP client
    # setting. Reject them before SDK code receives the response.
    if 300 <= response.status_code < 400:
        raise HubError("upstream_redirect", "MCP redirects are not supported.", 502)
    if response.status_code in {401, 403}:
        raise HubError("upstream_auth_required", "The MCP server rejected the request as unauthorized; check its key or headers.", 502)


async def _reject_redirect_only(response):
    # With OAuth the auth flow answers 401 and 403 itself; hooks run before it sees the response.
    if 300 <= response.status_code < 400:
        raise HubError("upstream_redirect", "MCP redirects are not supported.", 502)


def _http_client(**kwargs):
    auth = kwargs.get("auth")
    return httpx2.AsyncClient(
        headers=kwargs.get("headers"), auth=auth, trust_env=False, follow_redirects=False,
        timeout=httpx2.Timeout(5.0, read=CALL_TIMEOUT),
        event_hooks={"response": [_reject_redirect if auth is None else _reject_redirect_only]},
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
        if isinstance(current, HubError) and (current.code.startswith(("upstream_", "oauth_")) or current.code == "unsupported_launcher"):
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
    """Env / header secrets kept in the keyring under `<prefix>:<resource id>:<NAME>`; shared with Tools."""

    SECRET_PREFIX = "mcp"
    credentials = None

    def _check_credentials(self, connection, config: dict) -> None:
        if any(self.credentials is None or not self.credentials.exists(connection, item) for item in credential_ids(config)):
            raise validation_error()

    def _keep_secrets(self, resource_id: str, config: dict, previous: dict) -> tuple[dict, bool]:
        """Writes secrets typed into the form to the keyring; returns the config to store and whether a value changed."""
        kept, written = stored_names(previous), False

        def keep(name, item):
            nonlocal written
            if item == {"stored": True} and name not in kept:
                raise validation_error()
            if isinstance(item, dict) and "secret" in item:
                if self.credentials is None:
                    raise HubError("credential_store_unavailable", "Credential store did not keep the secret.", 500)
                self.credentials.write_secret(f"{self.SECRET_PREFIX}:{resource_id}:{name}", item["secret"])
                written = True
                return {"stored": True}
            return item

        field = "env" if "env" in config else "headers" if "headers" in config else None
        if field is not None:
            config = {**config, field: {name: keep(name, item) for name, item in config[field].items()}}
        if isinstance((config.get("auth") or {}).get("client_secret"), dict):  
            config = {**config, "auth": {**config["auth"], "client_secret": keep("oauth:client_secret", config["auth"]["client_secret"])}}
        return config, written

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
        self.credentials = credentials  # env / headers may name a stored credential
        self._slots = asyncio.Semaphore(4)
        self._pending = 0
        self._tasks: set[asyncio.Task] = set()
        self._closing = False
        self.oauth = SignIns()  # pending sign-ins, the providers sessions share, what the keyring holds per server
        self._providers: dict[str, tuple] = {}
        self._oauth_state: dict[str, dict] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self.sessions = SessionPool()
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
        with suppress(RuntimeError):
            self._loop = asyncio.get_running_loop()

    def _close_sessions(self, **which) -> None:
        """Agents' sessions with a changed server, or a gone client's, close once their running calls are done (any thread)."""
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(lambda: self.sessions.drop(**which))

    def end_agent(self, session: str) -> None:
        self._close_sessions(agent=session)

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

    def _insert(self, connection, fields, config, restored=None):
        self._check_credentials(connection, config)
        now = _now()
        resource = dict(fields, id=str(uuid4()), version=1, status="unconfigured", created_at=now, updated_at=now)
        typed = [name for name, item in _secret_items(config).items() if isinstance(item, dict) and "secret" in item]
        try:
            config, _ = self._keep_secrets(resource["id"], config, {})
            server = {"resource_id": resource["id"], "config": config, "tested": False,
                      "last_test_at": None, "last_error": None, "tools": [], "restored": restored}
            connection.execute(resources.insert().values(**resource))
            connection.execute(mcp_servers.insert().values(**server))
        except Exception:
            self._forget_secrets(resource["id"], typed)
            raise
        return server_dto(resource, server)

    def create(self, payload: dict, restored: dict | None = None) -> dict:
        """restored: the switch and the selected tool names of a server that comes from a backup (see _finish_test)."""
        if not isinstance(payload, dict) or not {"name", "config"} <= payload.keys() or not payload.keys() <= {"name", "description", "config"}:
            raise validation_error()
        fields = metadata_fields(payload["name"], payload.get("description", ""))
        config = validate_config(payload["config"], self.runtime.paths.root)
        refuse_installer(config)
        with self.store.transaction(write=True) as connection:
            return self._insert(connection, fields, config, restored)

    def import_servers(self, document) -> dict:
        """{"items", "skipped"}: a server that an installer would download is left out and reported, the others are added."""
        entries, skipped = [], []
        for fields, config in import_document(document, self.runtime.paths.root):
            try:
                refuse_installer(config)
                entries.append((fields, config))
            except HubError as exc:
                skipped.append({"name": fields["name"], "code": exc.code, "message": exc.message})
        with self.store.transaction(write=True) as connection:
            return {"items": [self._insert(connection, fields, config) for fields, config in entries], "skipped": skipped}

    def _cas(self, connection, resource_id, version, **changes):
        row = connection.execute(update(resources).where(resources.c.id == resource_id, resources.c.version == version)
                                 .values(**changes, version=resources.c.version + 1, updated_at=_now()).returning(*resources.c)).mappings().first()
        if row is None:
            raise conflict()
        return dict(row)

    def patch(self, resource_id: str, expected_version: int, changes: dict, keep_secrets: bool = False) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if (not isinstance(changes, dict) or not changes or not changes.keys() <= {"name", "description", "config"}
                or type(keep_secrets) is not bool):
            raise validation_error()
        config = validate_config(changes["config"], self.runtime.paths.root) if "config" in changes else None
        if config is not None:
            refuse_installer(config)
        with self.store.transaction(write=True) as connection:
            current, server = self._current(connection, resource_id)
            if current["version"] != expected_version:
                raise conflict()  # before any secret is written
            previous = server["config"]
            fields = metadata_fields(changes.get("name", current["name"]), changes.get("description", current["description"]))
            values = {key: fields[key] for key in ("name", "description")}
            written = False
            retyped = isinstance(((config or {}).get("auth") or {}).get("client_secret"), dict) and "secret" in config["auth"]["client_secret"]
            if config is not None:
                self._check_credentials(connection, config)
                if not keep_secrets and carries_secrets(config, previous):
                    raise secret_confirm_required()
                config, written = self._keep_secrets(resource_id, config, previous)
            if config is not None and (config != previous or written):
                # The switch and the tool selection stay; the server is not
                # served again until a test of the new configuration succeeds.
                server.update(config=config, tested=False, last_test_at=None, last_error=None)
            row = self._cas(connection, resource_id, expected_version, **values)
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == resource_id).values(**server))
        self._close_sessions(server_id=resource_id)
        self._forget_secrets(resource_id, stored_names(previous) - stored_names(server["config"]))
        if config is not None and (retyped or _oauth_identity(previous) != _oauth_identity(server["config"])):
            self._forget_oauth(resource_id)  # another server or client signs in again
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
        self._close_sessions(server_id=resource_id)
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
        self._close_sessions(server_id=resource_id)
        return server_dto(row, server)

    def delete(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction(write=True) as connection:
            resource, server = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            connection.execute(delete(resources).where(resources.c.id == resource_id))
        self._close_sessions(server_id=resource_id)
        self._forget_secrets(resource_id, stored_names(server["config"]))
        if server["config"].get("auth"):
            self._forget_oauth(resource_id)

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
            # The first discovery of a newly added server selects every tool and
            # switches it on; every later test keeps the selection and the switch as they are, a failed one
            # too: tested=false keeps its tools off the gateway until a good test serves them again.
            # A server restored from a backup gets the switch and the selection it had there instead; tools it did not have
            # then stay off, and a backup that did not record them (before 0.35) leaves the server off.
            first = tools is not None and not server["tools"]
            before = (server["restored"] if first else None) or {"enabled": True, "tools": None}
            if tools is not None:
                taken = gateway_names(connection, snapshot["id"])
                if any(tool["gateway_name"] in taken for tool in tools):  # another resource took a name while this test ran
                    name_tools(dict(server, id=snapshot["id"], name=snapshot["name"]), tools, taken)
                server["tools"] = [dict(tool, selected=before["tools"] is None or tool["name"] in before["tools"]) for tool in tools] if first else tools
                server["icon"], server["restored"] = icon, None
            enabled = (snapshot["enabled"] or first and before["enabled"]) and any(tool["selected"] for tool in server["tools"])
            row = self._cas(connection, snapshot["id"], snapshot["version"], enabled=enabled)
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == snapshot["id"]).values(**server))
        self._close_sessions(server_id=snapshot["id"])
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
        # Without a process-wide prefix (the packaged app), bytecode stays in the data directory.
        pycache = Path(sys.pycache_prefix) if sys.pycache_prefix else self.runtime.paths.data / "mcp" / "pycache"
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
            "UV_OFFLINE": "true", "UV_PYTHON_DOWNLOADS": "never", "PATH": search_path(),
        }

    async def _extras(self, server: dict, config: dict) -> tuple[dict, object]:
        """(environment or headers with their secrets, sign-in provider) a session of this server opens with now."""
        if config["transport"] == "stdio":
            return await self._resolve(server["id"], config.get("env", {})), None
        return (await self._resolve(server["id"], config.get("headers", {})),
                await self._oauth_provider(server["id"], config) if config.get("auth") else None)

    @asynccontextmanager
    async def _session(self, server: dict, extras: tuple | None = None):
        config = validate_config(server["config"], self.runtime.paths.root)
        if config["transport"] == "stdio":
            command = config["command"]
            if _is_installer(command):
                raise HubError("unsupported_launcher", "Use an installed MCP command or a project script.", 502)
            values, _ = extras or await self._extras(server, config)
            env = self._environment(server["id"]) | values
            if re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", command.lower()):
                command = sys.executable  # the bare name is Superme's own Python; a path, such as a venv's, is used as written
            else:
                command = shutil.which(command, path=env["PATH"])
                if command is None:
                    raise HubError("upstream_command_missing", "MCP executable is not installed.", 502)
                if "PATH" not in values:  # what is installed beside the command, such as the node its script starts with
                    env["PATH"] += os.pathsep + str(Path(command).parent)
            with open(os.devnull, "w") as errlog:
                transport = StdioTransport(command=command, args=config["args"], cwd=config["cwd"],
                                           env=env, keep_alive=False, log_file=errlog)
                async with Client(transport, name="superme-upstream", timeout=CALL_TIMEOUT, init_timeout=TEST_TIMEOUT,
                                  auth=None, cache=False, log_handler=_ignore_log, progress_handler=_ignore_log) as client:
                    yield client
        else:
            headers, auth = extras or await self._extras(server, config)
            transport = StreamableHttpTransport(url=config["url"], headers=headers, auth=auth, httpx_client_factory=_http_client)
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
                if icon is None:  # no icon of its own; try its publisher's logo or its site's favicon
                    icon = await asyncio.to_thread(icons.mcp_icon, snapshot["config"], website if isinstance(website, str) else None)
                return await asyncio.to_thread(self._finish_test, snapshot, tools, None, icon)
            # An empty listing fails the test and keeps the stored tools and selections, so the
            # next good test is not mistaken for a first discovery (which selects every tool).
            error = HubError("upstream_no_tools", "The MCP server listed no tools.", 502)
        await asyncio.to_thread(self._finish_test, snapshot, None, error)
        raise error from None

    async def call(self, resource_id: str, raw_name: str, identity: tuple, arguments: dict, agent: str | None = None):
        """agent: the id of the agent's own MCP session, which keeps its session with the server between calls; without one
        the call gets a session of its own."""
        snapshot, _ = await asyncio.to_thread(self._authorized, resource_id, raw_name, identity)

        async def recheck():
            latest, _ = await asyncio.to_thread(self._authorized, resource_id, raw_name, identity)
            if latest["version"] != snapshot["version"]:
                raise conflict()

        async def send(client):
            # Connecting may take seconds; revocation during the handshake
            # must stop tools/call before it is sent.
            await recheck()
            return await client.call_tool_mcp(raw_name, arguments, timeout=CALL_TIMEOUT)

        async def invoke(current):
            if agent is None:
                async with self._session(current) as client:
                    return await send(client)
            # Read again for every call: a replaced secret does not change the server's version, but needs a new session.
            extras = await self._extras(current, validate_config(current["config"], self.runtime.paths.root))
            stamp = current["version"], hashlib.sha256(json.dumps(extras[0], sort_keys=True).encode()).digest(), id(extras[1])
            return await self.sessions.call(agent, current["id"], stamp, lambda: self._session(current, extras), send)

        try:
            return await self._run(snapshot, invoke, CALL_TIMEOUT)
        except HubError:
            raise
        except Exception as exc:
            raise _upstream_error(exc) from None

    # ----- OAuth sign-in -----

    def with_oauth(self, dto: dict) -> dict:
        """The DTO's `oauth` view; reads the keyring once per server and process (worker thread)."""
        auth = (dto.get("config") or {}).get("auth")
        if not auth:
            return dto
        state = self._oauth_state.get(dto["id"])
        if state is None:
            stored = KeyringStorage(self.credentials, dto["id"], None, None).read()
            state = self._oauth_state[dto["id"]] = {"signed_in": isinstance(stored.get("tokens"), dict),
                                                     "registered": isinstance(stored.get("client"), dict)}
        client = "provided" if auth.get("client_id") else "registered" if state["registered"] else None
        return {**dto, "oauth": {"signed_in": state["signed_in"], "pending": dto["id"] in self.oauth.pending, "client": client}}

    def _forget_oauth(self, resource_id: str) -> None:
        """Tokens and registration go (sign out, delete, a changed server or client); called from worker threads."""
        if self.credentials is not None:
            self.credentials.forget_secret(oauth_key(resource_id))
        self._oauth_state[resource_id] = {"signed_in": False, "registered": False}
        self._providers.pop(resource_id, None)
        self._close_sessions(server_id=resource_id)
        if self._loop is not None and resource_id in self.oauth.pending:
            self._loop.call_soon_threadsafe(self.oauth.cancel, resource_id)

    def _signed_out(self, resource_id: str) -> None:
        self._oauth_state[resource_id] = {**self._oauth_state.get(resource_id, {"registered": True}), "signed_in": False}

    async def _client_secret(self, resource_id: str, config: dict) -> str | None:
        item = (config.get("auth") or {}).get("client_secret")
        return (await self._resolve(resource_id, {"oauth:client_secret": item}))["oauth:client_secret"] if isinstance(item, dict) else None

    async def _oauth_provider(self, resource_id: str, config: dict):
        """One provider per server and configuration, so parallel sessions share its lock and a single refresh."""
        key = _oauth_identity(config)
        cached = self._providers.get(resource_id)
        if cached is not None and cached[0] == key:
            return cached[1]
        provided = provided_client(config, await self._client_secret(resource_id, config), "http://127.0.0.1/oauth/callback")
        cached = self._providers.get(resource_id)  # another first call may have built it while the secret was read
        if cached is not None and cached[0] == key:
            return cached[1]
        provider = Provider(config["url"], KeyringStorage(self.credentials, resource_id, None, provided),
                            on_signed_out=lambda: self._signed_out(resource_id),
                            on_refresh=lambda status: asyncio.to_thread(self._log_oauth, resource_id, "refresh", status))
        self._providers[resource_id] = (key, provider)
        return provider

    def _log_oauth(self, resource_id: str, step: str, status: str) -> None:
        self.runtime.log("mcp_oauth", resource_id=resource_id, step=step, status=status)

    async def _oauth_server(self, resource_id: str, expected_version: int | None) -> dict:
        server = await asyncio.to_thread(self.get, resource_id)
        if expected_version is not None and server["version"] != expected_version:
            raise conflict()
        if server["config"].get("transport") != "streamable-http" or not server["config"].get("auth"):
            raise HubError("mcp_not_oauth", "This MCP server does not sign in with OAuth.", 409)
        return server

    async def oauth_start(self, resource_id: str, expected_version: int, redirect_uri: str) -> dict:
        _version(expected_version)
        server = await self._oauth_server(_id(resource_id), expected_version)
        self._loop = asyncio.get_running_loop()
        config = server["config"]
        provided = provided_client(config, await self._client_secret(server["id"], config), redirect_uri)
        storage = KeyringStorage(self.credentials, server["id"], redirect_uri, provided, fresh=True)
        try:
            url = await self.oauth.start(server["id"], lambda redirect, callback: Provider(
                config["url"], storage, redirect_handler=redirect, callback_handler=callback),
                lambda **kwargs: _http_client(**kwargs), config["url"], await self._resolve(server["id"], config.get("headers", {})))
        except HubError as exc:
            await asyncio.to_thread(self._log_oauth, server["id"], "start", exc.code)
            raise
        await asyncio.to_thread(self._log_oauth, server["id"], "start", "pending")
        return {"authorization_url": url}

    def oauth_cancel(self, resource_id: str) -> None:
        self.oauth.cancel(_id(resource_id))

    async def oauth_sign_out(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        server = await self._oauth_server(_id(resource_id), expected_version)
        self.oauth.cancel(server["id"])
        await asyncio.to_thread(self._forget_oauth, server["id"])
        await asyncio.to_thread(self._log_oauth, server["id"], "sign_out", "signed_out")

    def _record_error(self, resource_id: str, code: str, message: str) -> None:
        with self.store.transaction(write=True) as connection:
            connection.execute(update(mcp_servers).where(mcp_servers.c.resource_id == resource_id)
                               .values(last_error={"code": code, "message": message}))
        self._log_oauth(resource_id, "callback", code)

    async def oauth_callback(self, query: dict) -> tuple[int, str]:
        """The browser coming back: (status, plain text). An unknown or used state changes nothing."""
        state = query.get("state") or ""
        entry = self.oauth.by_state(state) if state else None
        resource_id = next((key for key, item in self.oauth.pending.items() if item is entry), None)
        if entry is None or resource_id is None or entry.get("used"):
            return 400, "This sign-in link has expired. Start again in Superme."
        entry["used"] = True
        if query.get("error"):
            message = f"Sign-in failed: {safe_error(query['error'])}"
            if not entry["code"].done():
                entry["code"].set_exception(HubError("oauth_denied", message, 400))
            await asyncio.to_thread(self._record_error, resource_id, "oauth_denied", message)
            return 400, message
        if not entry["code"].done():
            entry["code"].set_result(AuthorizationCodeResult(code=query.get("code") or "", state=state, iss=query.get("iss")))
        try:
            async with asyncio.timeout(EXCHANGE_SECONDS):
                await asyncio.shield(entry["task"])
        except asyncio.CancelledError:
            if not entry["task"].cancelled():
                raise
            return 400, "This sign-in link has expired. Start again in Superme."  # cancelled, signed out or deleted meanwhile
        except Exception:
            entry["task"].cancel()
            await asyncio.to_thread(self._record_error, resource_id, "oauth_token_failed", "Sign-in failed. Try again in Superme.")
            return 502, "Sign-in failed. Try again in Superme."
        try:
            server = await asyncio.to_thread(self.get, resource_id)
        except HubError:  # deleted meanwhile: what the sign-in stored goes too
            await asyncio.to_thread(self._forget_oauth, resource_id)
            return 400, "This sign-in link has expired. Start again in Superme."
        self._oauth_state[resource_id] = {"signed_in": True, "registered": True}
        self._providers.pop(resource_id, None)
        await asyncio.to_thread(self._log_oauth, resource_id, "callback", "signed_in")
        test = asyncio.create_task(self.test(resource_id, server["version"]))  # the result lands in tested / tools / last_error
        self._tasks.add(test)
        test.add_done_callback(lambda task: (self._tasks.discard(task), task.cancelled() or task.exception()))
        name = "".join(character for character in server["name"] if character.isprintable())
        return 200, f"Signed in to {name}. You can close this tab."

    async def close(self):
        self._closing = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.sessions.close()
