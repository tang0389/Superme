"""P10 Tools: one user-written Python function per Tool, run in a fresh process for every test and call."""

from __future__ import annotations

import ast
import asyncio
from contextlib import suppress
import json
import keyword
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import time
from uuid import uuid4

from sqlalchemy import delete, select, update

from .errors import HubError, validation_error
from .mcp_config import _extras, metadata_fields, stored_names, text
from .mcp_manager import SecretFields, _slug, check_schema, conflict, denied
from .registry import _id, _now, _version
from .store import gateway_names, resources, tools

TEST_TIMEOUT = 30.0
CALL_TIMEOUT = 60.0
MAX_DOC = 2000
MAX_ERROR = 4096
BASE_ENV = ("HOME", "LOGNAME", "PATH", "SHELL", "TERM", "USER")  # what the MCP SDK passes to stdio servers
EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin")  # missing from the PATH of a backend the window starts
MESSAGES = {
    "tool_file_missing": ("The Python file was not found.", 422),
    "tool_function_missing": ("The file has no function with this name.", 422),
    "tool_unsupported_signature": ("The function takes *args or positional-only parameters; use named parameters.", 422),
    "tool_import_failed": ("Importing the file failed", 422),
    "tool_interpreter_unavailable": ("The interpreter could not run the tool; check the interpreter (Python 3.9 or newer) and "
                                     "the working directory.", 502),
    "tool_timeout": ("The tool did not finish in time.", 504),
}

# Runs in the Tool's own interpreter (standard library only, Python 3.9+). The result goes to a private copy of
# stdout; print output, the function's own child processes and stderr go to stderr, which Superme discards.
BOOTSTRAP = r'''
import os, sys
sys.path[:] = [entry for entry in sys.path if entry not in ("", ".")]  # -c puts the working directory first
import enum, inspect, json, types, typing
out = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)
sys.stdout = sys.stderr
mode, path, name = sys.argv[1:4]
def emit(value):
    clean = json.loads(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8", "replace").decode("utf-8"))
    out.write("\n" + json.dumps(clean) + "\n")  # lone surrogates become "?"; ASCII, so U+2028 etc. cannot split the line
    out.flush()
    os._exit(0)
def fail(code, error=None):
    if mode == "call":
        try:
            detail = str(error)
        except BaseException:
            detail = ""
        emit({"error": (type(error).__name__ + ": " + detail)[:4096] if error is not None else code})
    emit({"code": code, "type": type(error).__name__ if error is not None else None})
if sys.version_info < (3, 9):
    fail("tool_interpreter_unavailable")
payload = json.loads(sys.stdin.read() or "{}")
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
try:
    import importlib.util
    sys.path.insert(0, os.path.dirname(path))
    spec = importlib.util.spec_from_file_location("superme_tool", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
except BaseException as error:
    fail("tool_import_failed", error)
func = getattr(module, name, None)
if not callable(func) or isinstance(func, type):
    fail("tool_function_missing")
P = inspect.Parameter
SIMPLE = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object",
          list: "array", tuple: "array", set: "array", frozenset: "array"}
def split(t):
    args = typing.get_args(t)
    if typing.get_origin(t) in (typing.Union, getattr(types, "UnionType", None)) and type(None) in args:
        rest = tuple(a for a in args if a is not type(None))
        return (rest[0] if len(rest) == 1 else typing.Union[rest]), True
    return t, False
def kind(t):
    origin, args = typing.get_origin(t), typing.get_args(t)
    if origin is typing.Literal:
        return {"enum": list(args)}
    if isinstance(t, type) and issubclass(t, enum.Enum):
        return {"enum": [member.value for member in t]}
    if t in SIMPLE:
        return {"type": SIMPLE[t]}
    if origin in (list, tuple, set, frozenset):
        item = args[0] if args and (origin is not tuple or len(args) == 2 and args[1] is Ellipsis) else None
        items = kind(item) if item is not None else {}
        return {"type": "array", "items": items} if items else {"type": "array"}
    return {"type": "object"} if origin is dict else {}
def describe():
    try:
        hints = typing.get_type_hints(func)
    except Exception:  # one unresolvable annotation: resolve the others one by one
        hints = {}
        for key, value in getattr(func, "__annotations__", {}).items():
            try:
                hints[key] = eval(value, getattr(func, "__globals__", {})) if isinstance(value, str) else value
            except Exception:
                pass
    props, required, nullable, enums, extra = {}, [], [], {}, False
    for p in inspect.signature(func).parameters.values():
        if p.kind is P.VAR_KEYWORD:
            extra = True
            continue
        if p.kind in (P.VAR_POSITIONAL, P.POSITIONAL_ONLY):
            fail("tool_unsupported_signature")
        t, optional = split(hints.get(p.name, P.empty))
        try:
            schema = kind(t)
        except Exception:
            schema = {}
        if isinstance(t, type) and issubclass(t, enum.Enum):
            enums[p.name] = t
        if p.default is not P.empty:
            default = p.default.value if isinstance(p.default, enum.Enum) else p.default
            try:
                json.dumps(default)
                schema["default"] = default
            except Exception:
                pass
        elif optional:
            nullable.append(p.name)
        else:
            required.append(p.name)
        props[p.name] = schema
    schema = {"type": "object", "properties": props, "additionalProperties": extra}
    if required:
        schema["required"] = required
    return schema, nullable, enums
if mode == "describe":
    try:
        schema = describe()[0]
    except Exception:
        fail("tool_unsupported_signature")
    emit({"schema": schema, "doc": inspect.getdoc(func) or "",
          "python": {"path": sys.executable, "version": "%d.%d.%d" % sys.version_info[:3]}})
try:
    _, nullable, enums = describe()
    arguments = dict(payload.get("arguments") or {})
    for key in nullable:
        arguments.setdefault(key, None)
    for key, cls in enums.items():
        if key in arguments and arguments[key] is not None:
            arguments[key] = cls(arguments[key])
    result = func(**arguments)
    if inspect.isawaitable(result):
        import asyncio
        async def wait():
            return await result
        result = asyncio.run(wait())
    text = "" if result is None else result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
except BaseException as error:
    fail("tool_error", error)
data = text.encode("utf-8", "replace")
if len(data) > 102400:
    text = data[:102400].decode("utf-8", "ignore") + "\n[Output truncated: 102400 of %d bytes shown.]" % len(data)
emit({"text": text})
'''


def tool_error(code: str, detail: str | None = None) -> HubError:
    message, status = MESSAGES[code]
    if code == "tool_import_failed":  # the file is imported on every test and call, so its top-level code runs each time
        message += (f" ({detail})." if detail and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", detail) else ".") + (
            ' Code outside functions runs on every test and call; keep script code under if __name__ == "__main__":.')
    return HubError(code, message, status)


def validate_config(value) -> dict:
    """file (absolute .py that exists), function, optional interpreter and cwd (absolute), env as for MCP."""
    if not isinstance(value, dict) or not {"file", "function"} <= value.keys() <= {"file", "function", "interpreter", "cwd", "env"}:
        raise validation_error()
    file = text(value["file"], 4096)
    function = text(value["function"], 128)
    if not Path(file).is_absolute() or Path(file).suffix != ".py" or not Path(file).is_file():
        raise validation_error()
    if not function.isidentifier() or keyword.iskeyword(function):
        raise validation_error()
    config = {"file": file, "function": function}
    for key in ("interpreter", "cwd"):
        if value.get(key):
            config[key] = text(value[key], 4096)
            if not Path(config[key]).is_absolute() or key == "cwd" and not Path(config[key]).is_dir():
                raise validation_error()
    env = _extras(value["env"], header=False) if "env" in value else {}
    return config | ({"env": env} if env else {})


def list_functions(file) -> list[dict]:
    """The file's public top-level functions, read without running it (user 2026-11-05: pick the function from a list).
    A file that does not parse lists nothing; the form then takes a typed name."""
    path = Path(text(file, 4096))
    if not path.is_absolute() or path.suffix != ".py" or not path.is_file():
        raise validation_error()
    try:
        tree = ast.parse(path.read_bytes()) if path.stat().st_size <= 2 * 1024 * 1024 else None
    except (SyntaxError, ValueError, OSError):
        tree = None
    return [{"name": node.name, "doc": (ast.get_docstring(node) or "").strip().split("\n\n")[0][:300]}
            for node in (tree.body if tree else []) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not node.name.startswith("_")][:200]


def tool_dto(resource: dict, row: dict) -> dict:
    status = ("failed" if row["last_error"] else "unconfigured" if not row["tested"]
              else "ready" if resource["enabled"] else "stopped")
    found = row["tool"]
    view = None if found is None else {
        "gateway_name": found["gateway_name"], "input_schema": found["input_schema"], "interpreter": found["interpreter"],
        "description": resource["description"] or found["doc"][:MAX_DOC] or f"Runs {row['config']['function']}() from {Path(row['config']['file']).name}"}
    return dict(resource, status=status, config=row["config"], tested=row["tested"], last_test_at=row["last_test_at"],
                last_error=row["last_error"], tool=view)


class ToolManager(SecretFields):
    SECRET_PREFIX = "tool"

    def __init__(self, runtime, credentials=None):
        self.runtime = runtime
        self.credentials = credentials
        self._slots = asyncio.Semaphore(4)

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def open(self):
        self._slots = asyncio.Semaphore(4)

    # ----- synchronous persistence (worker threads) -----

    def _current(self, connection, resource_id: str) -> tuple[dict, dict]:
        resource = connection.execute(select(resources).where(resources.c.id == resource_id)).mappings().first()
        row = connection.execute(select(tools).where(tools.c.resource_id == resource_id)).mappings().first()
        if resource is None or row is None:
            raise HubError("not_found", "Tool was not found.", 404)
        return dict(resource), dict(row)

    def get(self, resource_id: str) -> dict:
        resource_id = _id(resource_id)
        with self.store.transaction() as connection:
            return tool_dto(*self._current(connection, resource_id))

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            ids = connection.execute(select(resources.c.id).join(tools).order_by(resources.c.created_at, resources.c.id)).scalars()
            return [tool_dto(*self._current(connection, resource_id)) for resource_id in ids]

    def _cas(self, connection, resource_id, version, **changes) -> dict:
        row = connection.execute(update(resources).where(resources.c.id == resource_id, resources.c.version == version)
                                 .values(**changes, version=resources.c.version + 1, updated_at=_now()).returning(*resources.c)).mappings().first()
        if row is None:
            raise conflict()
        return dict(row)

    def create(self, payload: dict) -> dict:
        if not isinstance(payload, dict) or not {"name", "config"} <= payload.keys() <= {"name", "description", "config"}:
            raise validation_error()
        fields = dict(metadata_fields(payload["name"], payload.get("description", "")), type="tool")
        config = validate_config(payload["config"])
        now = _now()
        resource = dict(fields, id=str(uuid4()), version=1, status="unconfigured", created_at=now, updated_at=now)
        typed = [name for name, item in config.get("env", {}).items() if isinstance(item, dict) and "secret" in item]
        try:
            with self.store.transaction(write=True) as connection:
                self._check_credentials(connection, config)
                config, _ = self._keep_secrets(resource["id"], config, {})
                row = {"resource_id": resource["id"], "config": config, "tested": False, "last_test_at": None, "last_error": None, "tool": None}
                connection.execute(resources.insert().values(**resource))
                connection.execute(tools.insert().values(**row))
        except Exception:
            self._forget_secrets(resource["id"], typed)
            raise
        return tool_dto(resource, row)

    def patch(self, resource_id: str, expected_version: int, changes: dict) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if not isinstance(changes, dict) or not changes or not changes.keys() <= {"name", "description", "config"}:
            raise validation_error()
        config = validate_config(changes["config"]) if "config" in changes else None
        with self.store.transaction(write=True) as connection:
            current, row = self._current(connection, resource_id)
            if current["version"] != expected_version:
                raise conflict()  # before any secret is written
            previous = row["config"]
            fields = metadata_fields(changes.get("name", current["name"]), changes.get("description", current["description"]))
            if config is not None:
                self._check_credentials(connection, config)
                config, written = self._keep_secrets(resource_id, config, previous)
                if config != previous or written:  # the switch and the last schema stay until a new test
                    row.update(config=config, tested=False, last_test_at=None, last_error=None)
            resource = self._cas(connection, resource_id, expected_version, name=fields["name"], description=fields["description"])
            connection.execute(update(tools).where(tools.c.resource_id == resource_id).values(**row))
        self._forget_secrets(resource_id, stored_names(previous) - stored_names(row["config"]))
        return tool_dto(resource, row)

    def set_enabled(self, resource_id: str, expected_version: int, enabled: bool) -> dict:
        _version(expected_version)
        resource_id = _id(resource_id)
        if type(enabled) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            resource, row = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            if enabled and not row["tested"]:
                raise HubError("tool_not_tested", "Test the tool before enabling it.", 409)
            return tool_dto(self._cas(connection, resource_id, expected_version, enabled=enabled), row)

    def delete(self, resource_id: str, expected_version: int) -> None:
        _version(expected_version)
        resource_id = _id(resource_id)
        with self.store.transaction(write=True) as connection:
            resource, row = self._current(connection, resource_id)
            if resource["version"] != expected_version:
                raise conflict()
            connection.execute(delete(resources).where(resources.c.id == resource_id))
        self._forget_secrets(resource_id, stored_names(row["config"]))
        shutil.rmtree(self.runtime.paths.data / "tools" / resource_id, ignore_errors=True)  # its temp and cache folders

    def _finish_test(self, snapshot: dict, found: dict | None, error: HubError | None) -> dict:
        with self.store.transaction(write=True) as connection:
            try:
                resource, row = self._current(connection, snapshot["id"])
            except HubError as exc:
                raise conflict() if exc.code == "not_found" else exc from None
            first = found is not None and row["tool"] is None
            if found is not None:
                name = (row["tool"] or {}).get("gateway_name")
                if name is None:  # assigned on the first good test, then kept through renames and later tests
                    taken = gateway_names(connection, snapshot["id"])
                    name = fresh = _slug(resource["name"], 50) or "tool"
                    counter = 1
                    while name in taken:
                        suffix = "_" + snapshot["id"][:6] + ("" if counter == 1 else str(counter))
                        name, counter = fresh[:50 - len(suffix)] + suffix, counter + 1
                row["tool"] = dict(found, gateway_name=name)
            row.update(tested=error is None, last_test_at=_now(),
                       last_error=None if error is None else {"code": error.code, "message": error.message})
            # Like MCP (P9): the first good test switches the Tool on; every later test, a failed one too, keeps the switch.
            updated = self._cas(connection, snapshot["id"], snapshot["version"], enabled=snapshot["enabled"] or first)
            connection.execute(update(tools).where(tools.c.resource_id == snapshot["id"]).values(**row))
            return tool_dto(updated, row)

    def exposed(self) -> list[dict]:
        return [item for item in self.list() if item["enabled"] and item["tested"] and item["tool"] is not None]

    def _prepare(self, current: dict) -> tuple[str, str, dict]:
        config = current["config"]
        if not Path(config["file"]).is_file():
            raise tool_error("tool_file_missing")
        base = self.runtime.paths.data / "tools" / current["id"]
        paths = {"TMPDIR": base / "tmp", "XDG_CACHE_HOME": base / "cache"}
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = {key: os.environ[key] for key in BASE_ENV if key in os.environ}
        parts = env.get("PATH", os.defpath).split(os.pathsep)
        env["PATH"] = os.pathsep.join(parts + [item for item in EXTRA_PATH if item not in parts])
        # No .pyc is written anywhere (none beside the user's file); existing ones, such as a .venv's, are still read.
        env |= {key: str(path) for key, path in paths.items()} | {"PYTHONDONTWRITEBYTECODE": "1"}
        interpreter = config.get("interpreter") or getattr(sys, "_base_executable", None) or sys.executable
        return interpreter, config.get("cwd") or str(Path(config["file"]).parent), env

    # ----- processes (event loop) -----

    async def _execute(self, current: dict, mode: str, arguments: dict | None = None) -> dict:
        """One process for one test or call; on return, error or cancellation its whole process group is killed."""
        interpreter, cwd, env = await asyncio.to_thread(self._prepare, current)
        env |= await self._resolve(current["id"], current["config"].get("env", {}))
        try:
            # The interpreter path is used as given: resolving a .venv/bin/python link would leave the environment.
            process = await asyncio.create_subprocess_exec(
                interpreter, "-c", BOOTSTRAP, mode, current["config"]["file"], current["config"]["function"],
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                cwd=cwd, env=env, start_new_session=True)
        except OSError:
            raise tool_error("tool_interpreter_unavailable") from None
        # Read while the function runs (a large result fills the pipe), but stop waiting once the function's own
        # process has exited: a child it forked without exec keeps the result pipe open, and killing the group
        # below closes it (user 2026-11-06).
        # (Process.wait() itself waits for the pipes to close, so the exit is read from returncode.)
        output = bytearray()

        async def drain():
            while chunk := await process.stdout.read(65536):
                output.extend(chunk)

        async def exited():
            while process.returncode is None:
                await asyncio.sleep(0.05)
        reader = asyncio.create_task(drain())
        try:
            process.stdin.write(json.dumps({"arguments": arguments or {}}, ensure_ascii=False).encode())
            with suppress(BrokenPipeError, ConnectionResetError):
                await process.stdin.drain()
            process.stdin.close()
            await exited()
        finally:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            await exited()
            await asyncio.wait({reader}, timeout=2)  # the rest of the pipe; bounded in case something still holds it
            reader.cancel()
        lines = bytes(output).decode("utf-8", "replace").strip().splitlines()
        try:
            envelope = json.loads(lines[-1]) if lines else None
        except ValueError:
            envelope = None
        return envelope if isinstance(envelope, dict) else {"code": "tool_interpreter_unavailable"}

    async def test(self, resource_id: str, expected_version: int) -> dict:
        _version(expected_version)
        snapshot = await asyncio.to_thread(self.get, resource_id)
        if snapshot["version"] != expected_version:
            raise conflict()
        found, error = None, None
        try:
            async with asyncio.timeout(TEST_TIMEOUT):  # no call slot: waiting behind calls must not fail a test
                envelope = await self._execute(snapshot, "describe")
            if "code" in envelope:
                error = tool_error(envelope["code"] if envelope["code"] in MESSAGES else "tool_interpreter_unavailable", envelope.get("type"))
            else:
                schema, python = envelope.get("schema"), envelope.get("python")
                await asyncio.to_thread(check_schema, schema)
                found = {"input_schema": schema, "doc": str(envelope.get("doc") or "")[:MAX_DOC],
                         "interpreter": {"path": str(python["path"])[:4096], "version": str(python["version"])[:32]}}
        except HubError as exc:
            error = exc
        except TimeoutError:
            error = tool_error("tool_timeout")
        except Exception:
            error = tool_error("tool_interpreter_unavailable")
        result = await asyncio.to_thread(self._finish_test, snapshot, found, error)
        if error is not None:
            raise error
        return result

    async def call(self, resource_id: str, version: int, arguments: dict) -> str:
        started, fields = time.perf_counter(), {"status": "error"}
        try:
            async with asyncio.timeout(CALL_TIMEOUT):  # waiting for a slot counts towards the 60 seconds
                async with self._slots:
                    try:
                        current = await asyncio.to_thread(self.get, resource_id)
                    except HubError:
                        raise denied() from None
                    if not current["enabled"] or not current["tested"] or current["version"] != version:
                        raise denied()
                    fields["endpoint"] = current["tool"]["gateway_name"]
                    envelope = await self._execute(current, "call", arguments)
            if "text" in envelope:
                fields["status"] = "ok"
                return str(envelope["text"])
            message = envelope.get("error") if isinstance(envelope.get("error"), str) else "tool_interpreter_unavailable"
            message = MESSAGES[message][0] if message in MESSAGES else message  # a bare code from the bootstrap
            raise HubError("tool_error", message.encode()[:MAX_ERROR].decode("utf-8", "ignore"), 500)  # ≤ 4 KiB
        except TimeoutError:
            fields["status"] = "timeout"
            raise HubError("tool_timeout", f"The tool did not finish within {CALL_TIMEOUT:g} seconds.", 504) from None
        except HubError as exc:
            fields["error_type"] = exc.code
            raise
        finally:
            fields["duration_ms"] = round((time.perf_counter() - started) * 1000, 3)
            with suppress(Exception):
                await asyncio.to_thread(self.runtime.log, "tool_call", **fields)
