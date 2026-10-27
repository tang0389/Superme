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
import stat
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


class OwnedReaderProtocol(asyncio.StreamReaderProtocol):
    def __init__(self, reader):
        super().__init__(reader)
        self.closed = asyncio.get_running_loop().create_future()

    def connection_lost(self, exc):
        try:
            super().connection_lost(exc)
        finally:
            if not self.closed.done():
                self.closed.set_result(None)


class OwnedProcessGroup:
    def __init__(self, paths, directory: Path):
        from uuid import uuid4
        self.paths = paths
        self.directory = directory / ("operation-" + uuid4().hex)
        self.process = None
        self.tasks = []
        self.descriptors = {}
        self.parent_fd = None
        self.directory_fd = None
        self.identities = []
        self.stdout_reader = None
        self.stdout_transport = None
        self.stdout_protocol = None
        self.forbidden_groups = {os.getpid(), os.getpgrp()}
        try:
            self.forbidden_groups.add(os.getpgid(os.getppid()))
        except ProcessLookupError:
            pass
        paths.check(directory, directory=True)
        paths.check(self.directory, directory=True)
        self.parent_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.mkdir(self.directory.name, mode=0o700, dir_fd=self.parent_fd)
            self.directory_fd = os.open(self.directory.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                        dir_fd=self.parent_fd)
            info = os.fstat(self.directory_fd)
            self.identities.extend((info.st_dev, info.st_ino))
            for name in ("stdin.fifo", "stdout.fifo"):
                os.mkfifo(name, mode=0o600, dir_fd=self.directory_fd)
                descriptor = os.open(name, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=self.directory_fd)
                info = os.fstat(descriptor)
                if not stat.S_ISFIFO(info.st_mode) or info.st_nlink != 1:
                    os.close(descriptor)
                    raise ValueError()
                self.identities.extend((info.st_dev, info.st_ino))
                self.descriptors[name] = descriptor
        except BaseException:
            self._close_files()
            raise

    async def start(self, command, args, environment, cwd, errors):
        # The only source of a signal target is this actual OS creation result.
        # Neither FIFO names, upstream output nor writable records select a PID.
        read_fd, write_fd = os.pipe()
        source = os.fdopen(read_fd, "rb", buffering=0)
        try:
            self.stdout_reader = asyncio.StreamReader()
            self.stdout_protocol = OwnedReaderProtocol(self.stdout_reader)
            try:
                self.stdout_transport, _ = await asyncio.get_running_loop().connect_read_pipe(
                    lambda: self.stdout_protocol, source,
                )
            except BaseException:
                source.close()
                raise
            creation = asyncio.create_task(asyncio.create_subprocess_exec(
                command, *args, stdin=asyncio.subprocess.PIPE, stdout=write_fd,
                stderr=errors, env=environment, cwd=cwd, start_new_session=True,
            ))
            try:
                self.process = await asyncio.shield(creation)
            except asyncio.CancelledError:
                while not creation.done():
                    try:
                        await asyncio.shield(creation)
                    except asyncio.CancelledError:
                        pass
                self.process = creation.result()
                raise
        finally:
            os.close(write_fd)
        pumps = [asyncio.create_task(self._from_bridge()), asyncio.create_task(self._to_bridge())]
        self.tasks = [*pumps, asyncio.create_task(self._monitor(pumps))]

    async def _monitor(self, pumps):
        try:
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in pumps:
                task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            # A finished upstream must also remove the FIFO's dummy reader.
            # Otherwise the SDK bridge can keep writing fallback initialization
            # into an O_RDWR FIFO with no consumer until its request times out.
            for name in ("stdin.fifo", "stdout.fifo"):
                self._close_descriptor(name)

    async def disconnect_bridge(self):
        # Break both FIFO directions before awaiting SDK cancellation shields.
        # A bridge blocked writing a large request then gets EPIPE, while a
        # bridge waiting for upstream output gets EOF. No protocol is decoded.
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        for name in ("stdin.fifo", "stdout.fifo"):
            self._close_descriptor(name)

    def command(self) -> tuple[str, list[str]]:
        return sys.executable, [str(Path(__file__).with_name("_stdio_bridge.py")), str(self.paths.root),
                                str(self.directory.relative_to(self.paths.root)), *map(str, self.identities)]

    async def _ready(self, descriptor, writing=False):
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        register = loop.add_writer if writing else loop.add_reader
        remove = loop.remove_writer if writing else loop.remove_reader
        register(descriptor, lambda: None if future.done() else future.set_result(None))
        try:
            await future
        finally:
            remove(descriptor)

    async def _from_bridge(self):
        descriptor = self.descriptors["stdin.fifo"]
        while True:
            try:
                data = os.read(descriptor, 65536)
            except BlockingIOError:
                await self._ready(descriptor)
                continue
            if not data:
                return
            self.process.stdin.write(data)
            await self.process.stdin.drain()

    async def _to_bridge(self):
        descriptor = self.descriptors["stdout.fifo"]
        try:
            while data := await self.stdout_reader.read(65536):
                pending = memoryview(data)
                while pending:
                    try:
                        pending = pending[os.write(descriptor, pending):]
                    except BlockingIOError:
                        await self._ready(descriptor, writing=True)
        finally:
            # A dead upstream must produce EOF at the SDK bridge, including
            # initialization failure. Only this original descriptor is closed.
            self._close_descriptor("stdout.fifo")

    def _close_descriptor(self, name):
        descriptor = self.descriptors.pop(name, None)
        if descriptor is not None:
            os.close(descriptor)

    def _close_files(self):
        failed = False
        for name in list(self.descriptors):
            try:
                self._close_descriptor(name)
            except OSError:
                failed = True
        if self.directory_fd is not None:
            for name in ("stdin.fifo", "stdout.fifo"):
                try:
                    os.unlink(name, dir_fd=self.directory_fd)
                except FileNotFoundError:
                    pass
                except OSError:
                    failed = True
            os.close(self.directory_fd)
            self.directory_fd = None
        if self.parent_fd is not None:
            try:
                os.rmdir(self.directory.name, dir_fd=self.parent_fd)
            except FileNotFoundError:
                pass
            except OSError:
                failed = True
            finally:
                os.close(self.parent_fd)
                self.parent_fd = None
        if failed:
            raise HubError("upstream_cleanup_failed", "MCP process cleanup failed.", 502)

    async def close(self):
        try:
            await self.disconnect_bridge()
            if self.process is None:
                return
            pgid = self.process.pid
            if pgid <= 1 or pgid in self.forbidden_groups:
                raise ValueError()
            self.process.stdin.close()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=0.3)
            except TimeoutError:
                pass
            for signum, grace in ((signal.SIGTERM, 0.3), (signal.SIGKILL, 1.2)):
                try:
                    os.killpg(pgid, signum)
                except ProcessLookupError:
                    return
                except PermissionError:
                    # macOS may report EPERM for a dying/reparented zombie
                    # group. It is not proof of a live helper or of success.
                    pass
                deadline = asyncio.get_running_loop().time() + grace
                while asyncio.get_running_loop().time() < deadline:
                    try:
                        os.killpg(pgid, 0)
                    except ProcessLookupError:
                        return
                    except PermissionError:
                        pass
                    await asyncio.sleep(0.02)
            raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            raise HubError("upstream_cleanup_failed", "MCP process cleanup failed.", 502) from None
        finally:
            await self.disconnect_bridge()
            try:
                if self.process is not None:
                    if self.process.returncode is None:
                        try:
                            self.process.kill()
                        except ProcessLookupError:
                            pass
                    # A paused StreamReader and a set returncode do not prove
                    # that the OS pipes closed. Own and close both transports.
                    writer = self.process.stdin.transport
                    if not writer.is_closing() or writer.get_write_buffer_size():
                        writer.abort()
                    try:
                        await asyncio.wait_for(self.process.stdin.wait_closed(), timeout=0.2)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    try:
                        await asyncio.wait_for(self.process.wait(), timeout=0.2)
                    except TimeoutError:
                        raise HubError("upstream_cleanup_failed", "MCP process cleanup failed.", 502) from None
            finally:
                try:
                    if self.stdout_transport is not None:
                        self.stdout_transport.close()
                        await asyncio.wait_for(asyncio.shield(self.stdout_protocol.closed), timeout=0.2)
                        self.stdout_transport = None
                finally:
                    self._close_files()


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
