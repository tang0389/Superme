"""Owned process groups and terminating CPU boundaries; no MCP wire code."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import signal
import sys

from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from fastmcp.client.transports.base import TransportOptions

from .errors import HubError

SCHEMA_TIMEOUT = 1.5
MAX_SCHEMA_JOB_BYTES = 40 * 1024 * 1024
INSTALLER_COMMANDS = frozenset({"npx", "npm", "pnpm", "pnpx", "yarn", "bunx", "uv", "uvx", "pip", "pip3"})
INSTALLER_MODULES = frozenset({"pip", "pip3", "uv", "uvx", "ensurepip"})


def python_command(command: str) -> bool:
    return command == sys.executable or re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", Path(command).name.lower()) is not None


def unsupported_launcher(command: str, args: list[str]) -> bool:
    if Path(command).name.lower() in INSTALLER_COMMANDS:
        return True
    if not python_command(command):
        return False
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in {"-c", "--"} or not arg.startswith("-"):
            break
        if arg in {"-W", "-X", "--check-hash-based-pycs"}:
            index += 2
            continue
        if arg.startswith(("-W", "-X", "--")):
            index += 1
            continue
        # Python accepts both '-m pip' and '-mpip', including '-Im pip'.
        options = arg[1:]
        if "m" in options:
            before, module = options.split("m", 1)
            if not all(flag in "bBdEiIOPqRsSuvVx" for flag in before):
                break
            if not module:
                module = args[index + 1] if index + 1 < len(args) else ""
            return module.split(".", 1)[0] in INSTALLER_MODULES
        index += 1
    return False


class _SessionTransport:
    def __init__(self, *args, session_class, **kwargs):
        self.session_class = session_class
        super().__init__(*args, **kwargs)

    @asynccontextmanager
    async def connect_session(self, *, transport_options=None, **kwargs):
        options = replace(transport_options or TransportOptions(), session_class=self.session_class,
                          forward_incoming_headers=False)
        async with super().connect_session(transport_options=options, **kwargs) as session:
            yield session


class ManagedStdioTransport(_SessionTransport, StdioTransport):
    pass


class ManagedHttpTransport(_SessionTransport, StreamableHttpTransport):
    pass


class OwnedProcessGroup:
    def __init__(self, paths, directory: Path):
        from uuid import uuid4
        self.paths = paths
        self.nonce = uuid4().hex
        self.marker = directory / (self.nonce + ".group")
        self.forbidden_groups = {os.getpid(), os.getpgrp()}
        try:
            self.forbidden_groups.add(os.getpgid(os.getppid()))
        except ProcessLookupError:
            pass
        paths.check(self.marker)

    def command(self, command: str, args: list[str]) -> tuple[str, list[str]]:
        return sys.executable, [str(Path(__file__).with_name("_exec_upstream.py")),
                                str(self.marker), self.nonce, command, *args]

    async def close(self):
        try:
            self.paths.check(self.marker)
            if not self.marker.exists():
                return
            with self.marker.open("r") as stream:
                raw = stream.read(1025)
            if len(raw) > 1024:
                raise ValueError()
            record = json.loads(raw)
            pid, pgid = record["pid"], record["pgid"]
            if (record["nonce"] != self.nonce or type(pid) is not int or type(pgid) is not int
                    or pid != pgid or pgid <= 1 or pgid in self.forbidden_groups):
                raise ValueError()
            # The SDK spawned this session leader, and our exec-only helper
            # recorded it before allowing any upstream code to execute. The
            # group identity remains valid when its direct leader has exited.
            for signum in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(pgid, signum)
                except ProcessLookupError:
                    return
                deadline = asyncio.get_running_loop().time() + 0.5
                while asyncio.get_running_loop().time() < deadline:
                    try:
                        os.killpg(pgid, 0)
                    except ProcessLookupError:
                        return
                    await asyncio.sleep(0.02)
            raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            raise HubError("upstream_cleanup_failed", "MCP process cleanup failed.", 502) from None
        finally:
            self.marker.unlink(missing_ok=True)


async def schema_job(paths, environment: dict[str, str], payload: dict) -> None:
    from uuid import uuid4
    try:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise HubError("invalid_schema_value", "Schema validation failed.", 422) from None
    if len(encoded) > MAX_SCHEMA_JOB_BYTES:
        raise HubError("invalid_schema_value", "Schema validation failed.", 422)
    stderr = Path(environment["TMPDIR"]) / (uuid4().hex + ".schema-stderr")
    descriptor = paths.open_file(stderr, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    stderr.unlink()
    process = None
    with os.fdopen(descriptor, "w") as errors:
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, str(Path(__file__).with_name("_schema_worker.py")),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=errors, env=environment, cwd=paths.root, start_new_session=True,
            )
            try:
                output, _ = await asyncio.wait_for(process.communicate(encoded), SCHEMA_TIMEOUT)
            except TimeoutError:
                raise HubError("schema_timeout", "Schema validation timed out.", 504) from None
            if process.returncode in {-signal.SIGKILL, -signal.SIGXCPU}:
                raise HubError("schema_timeout", "Schema validation timed out.", 504)
            if process.returncode != 0 or output != b"valid":
                raise HubError("invalid_schema_value", "Schema validation failed.", 422)
        finally:
            if process is not None:
                async def reap():
                    if process.returncode is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    await process.wait()
                cleanup = asyncio.create_task(reap())
                cancelled = False
                while not cleanup.done():
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        cancelled = True
                cleanup.result()
                if cancelled:
                    raise asyncio.CancelledError()
