"""Opt-in test-only phase observations; never inspect MCP arguments or payloads."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
import functools
import hashlib
import json
import os
from pathlib import Path
import subprocess
import stat
import threading
import time

PROJECT = Path('/Users/me/Desktop/workspace/Subergar')
_operation = ContextVar('p2a_diagnostic_operation', default=0)
SAFE_CODES = frozenset({
    'upstream_timeout', 'upstream_failed', 'schema_timeout', 'unsupported_launcher',
    'upstream_invalid_schema', 'upstream_invalid_output', 'upstream_command_missing',
    'upstream_auth_required', 'version_conflict', 'not_found', 'not_ready',
    'upstream_busy', 'invalid_schema_value', 'unsafe_path', 'validation_error',
})


class DiagnosticWriteError(OSError):
    """Diagnostic evidence could not be created without overwriting a target."""


def diagnostic_directory(directory):
    directory = Path(directory)
    if (not directory.is_absolute() or '..' in directory.parts
            or '\x00' in str(directory) or not directory.is_relative_to(PROJECT)):
        raise DiagnosticWriteError('Diagnostic directory must stay inside the real project')
    return directory


@contextmanager
def directory_descriptor(directory):
    """Pin every directory component without resolving or following links."""
    directory = diagnostic_directory(directory)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(directory.anchor, flags)
    try:
        for component in directory.parts[1:]:
            child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def write_trace(directory, data):
    try:
        with directory_descriptor(directory) as parent:
            descriptor = os.open('phase-trace.json',
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600, dir_fd=parent)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise DiagnosticWriteError('Diagnostic output must be an independent regular file')
                with os.fdopen(descriptor, 'wb', closefd=False) as stream:
                    stream.write(data)
                    stream.flush()
                if os.fstat(descriptor).st_nlink != 1:
                    raise DiagnosticWriteError('Diagnostic output acquired another link')
            finally:
                os.close(descriptor)
    except OSError as error:
        # Do not clean up, retry elsewhere, truncate an existing file, or turn
        # the write error into success. Its cause and any active test exception
        # remain available in the exception chain.
        raise DiagnosticWriteError('Diagnostic output could not be created exclusively without links') from error


class Recorder:
    def __init__(self, directory, case, preparation=None):
        self.directory = diagnostic_directory(directory)
        self.case_hash = hashlib.sha256(case.encode()).hexdigest()[:16]
        self.preparation = preparation
        self.events = []
        self.ready = {}
        self.heartbeats = []
        self._loops = {}
        self._groups = {}
        self._next_operation = 0
        self._lock = threading.Lock()
        self._restorers = []
        self._patcher = None
        self._closed = False
        self._trace_written = False
        self._patches_restored = False

    def emit(self, phase, **fields):
        with self._lock:
            if not self._closed:
                self.events.append({'phase': phase, 'monotonic_ns': time.monotonic_ns(),
                                    'operation': _operation.get(), **fields})

    def outcome(self, error):
        if error is None:
            return {'outcome': 'ok'}
        from subergar.core.errors import HubError
        result = {'outcome': 'cancelled' if isinstance(error, asyncio.CancelledError) else 'exception',
                  'exception_type': type(error).__name__}
        if isinstance(error, HubError):
            result['error_code'] = error.code if error.code in SAFE_CODES else 'other_hub_error'
            result['status_code'] = error.status_code
        return result

    def group(self, owner):
        with self._lock:
            return self._groups.setdefault(id(owner), len(self._groups) + 1)

    def patch(self, owner, name, replacement):
        original = getattr(owner, name)
        if self._patcher is None:
            setattr(owner, name, replacement)
            self._restorers.append((owner, name, original))
        else:
            # Share pytest's restoration stack with test-owned patches. A later
            # forbidden-Popen patch must not restore a stale diagnostic wrapper.
            self._patcher.setattr(owner, name, replacement)

    def async_phase(self, owner, name, phase, upstream_only=False, operation=False, group=False):
        original = getattr(owner, name)
        recorder = self

        @functools.wraps(original)
        async def wrapped(instance, *args, **kwargs):
            if upstream_only and instance.name != 'subergar-upstream':
                return await original(instance, *args, **kwargs)
            token = None
            if operation:
                with recorder._lock:
                    recorder._next_operation += 1
                    number = recorder._next_operation
                token = _operation.set(number)
            fields = {'group': recorder.group(instance)} if group else {}
            recorder.emit(phase + '.begin', **fields)
            started = time.monotonic_ns()
            error = None
            try:
                value = await original(instance, *args, **kwargs)
                if phase == 'owned.start' and instance.process is not None:
                    recorder.pid(instance.process.pid, fields)
                return value
            except BaseException as caught:
                error = caught
                raise
            finally:
                recorder.emit(phase + '.end', duration_ns=time.monotonic_ns() - started,
                              **fields, **recorder.outcome(error))
                if token is not None:
                    _operation.reset(token)
        self.patch(owner, name, wrapped)

    def pid(self, pid, fields=None):
        # A Popen return value or OwnedProcessGroup.process is an actual process
        # created by this test. No process-table/name scans or signals occur.
        details = {'pid': pid, **(fields or {})}
        try:
            details['pgid'] = os.getpgid(pid)
        except (ProcessLookupError, PermissionError):
            details['pgid_observed'] = False
        self.emit('owned.pid', **details)

    def install(self, patcher=None):
        self._patcher = patcher
        from subergar.core import mcp_execution, mcp_manager
        manager = mcp_manager.MCPManager
        owned = mcp_execution.OwnedProcessGroup
        client = mcp_manager.Client
        self.async_phase(manager, 'test', 'test', operation=True)
        self.async_phase(manager, 'call', 'call', operation=True)
        self.async_phase(client, '__aenter__', 'initialize', upstream_only=True)
        self.async_phase(client, 'list_tools', 'list_tools', upstream_only=True)
        for name in ('start', 'disconnect_bridge', 'close'):
            self.async_phase(owned, name, 'owned.' + name, group=True)
        recorder = self

        original_run = manager._run
        @functools.wraps(original_run)
        async def queued(instance, snapshot, function, timeout):
            recorder.emit('queue.enter')
            async def admitted(current):
                recorder.emit('queue.acquired')
                return await function(current)
            return await original_run(instance, snapshot, admitted, timeout)
        self.patch(manager, '_run', queued)

        original_finish = manager._finish_test
        @functools.wraps(original_finish)
        def persisted(instance, *args, **kwargs):
            recorder.emit('persist.begin')
            started = time.monotonic_ns()
            error = None
            try:
                return original_finish(instance, *args, **kwargs)
            except BaseException as caught:
                error = caught
                raise
            finally:
                recorder.emit('persist.end', duration_ns=time.monotonic_ns() - started,
                              **recorder.outcome(error))
        self.patch(manager, '_finish_test', persisted)

        original_schema = mcp_manager.schema_job
        @functools.wraps(original_schema)
        async def schema(*args, **kwargs):
            # Deliberately do not inspect payload/schema/value/environment.
            recorder.emit('schema.begin')
            started = time.monotonic_ns()
            error = None
            try:
                return await original_schema(*args, **kwargs)
            except BaseException as caught:
                error = caught
                raise
            finally:
                recorder.emit('schema.end', duration_ns=time.monotonic_ns() - started,
                              **recorder.outcome(error))
        self.patch(mcp_manager, 'schema_job', schema)

        original_ready = owned._ready
        @functools.wraps(original_ready)
        async def readiness(instance, descriptor, writing=False):
            group = recorder.group(instance)
            key = (group, writing)
            started = time.monotonic_ns()
            with recorder._lock:
                datum = recorder.ready.setdefault(key, {'group': group,
                    'direction': 'write' if writing else 'read', 'count': 0,
                    'max_wait_ns': 0, 'last_begin_ns': 0, 'last_end_ns': 0,
                    'last_outcome': None, 'operation': _operation.get()})
                datum['count'] += 1
                datum['last_begin_ns'] = started
            error = None
            try:
                return await original_ready(instance, descriptor, writing=writing)
            except BaseException as caught:
                error = caught
                raise
            finally:
                finished = time.monotonic_ns()
                with recorder._lock:
                    datum['max_wait_ns'] = max(datum['max_wait_ns'], finished - started)
                    datum['last_end_ns'] = finished
                    datum['last_outcome'] = recorder.outcome(error)
        self.patch(owned, '_ready', readiness)

        original_popen = subprocess.Popen
        class ObservedPopen(original_popen):
            def __init__(self, *args, **kwargs):
                # Constructor inputs are forwarded without inspection/logging.
                self._diagnostic_operation = _operation.get()
                self._diagnostic_exit_recorded = False
                self._diagnostic_created = False
                super().__init__(*args, **kwargs)
                self._diagnostic_created = True
                recorder.pid(self.pid)

            def _diagnostic_exit(self, code):
                if self._diagnostic_created and code is not None and not self._diagnostic_exit_recorded:
                    self._diagnostic_exit_recorded = True
                    recorder.emit('owned.exit', pid=self.pid, returncode=code,
                                  operation=self._diagnostic_operation)

            def poll(self):
                code = super().poll()
                self._diagnostic_exit(code)
                return code

            def wait(self, *args, **kwargs):
                code = super().wait(*args, **kwargs)
                self._diagnostic_exit(code)
                return code
        self.patch(subprocess, 'Popen', ObservedPopen)

    def attach_app(self, app):
        original = app.router.lifespan_context
        recorder = self
        @asynccontextmanager
        async def lifetime(application):
            loop = asyncio.get_running_loop()
            state = recorder._loops.get(loop)
            if state is None:
                stats = {'samples': 0, 'max_drift_ns': 0, 'gaps_over_500ms': []}
                async def heartbeat():
                    try:
                        while True:
                            scheduled = time.monotonic_ns()
                            await asyncio.sleep(.1)
                            finished = time.monotonic_ns()
                            drift = max(0, finished - scheduled - 100_000_000)
                            stats['samples'] += 1
                            stats['max_drift_ns'] = max(stats['max_drift_ns'], drift)
                            if drift > 500_000_000 and len(stats['gaps_over_500ms']) < 20:
                                stats['gaps_over_500ms'].append({'monotonic_ns': finished, 'drift_ns': drift})
                    finally:
                        stats['finished'] = True
                state = {'references': 0, 'task': asyncio.create_task(heartbeat())}
                recorder._loops[loop] = state
                recorder.heartbeats.append(stats)
            state['references'] += 1
            recorder.emit('lifespan.begin')
            try:
                async with original(application) as value:
                    yield value
            finally:
                recorder.emit('lifespan.end')
                state['references'] -= 1
                if not state['references']:
                    state['task'].cancel()
                    with suppress(asyncio.CancelledError):
                        await state['task']
                    recorder._loops.pop(loop, None)
        app.router.lifespan_context = lifetime

    def close(self):
        # Called after the real application lifetime. No per-read/write disk IO
        # or extra await/task/timeout is inserted into a business method.
        with self._lock:
            if self._trace_written:
                return
            self._closed = True
            if not self._patches_restored:
                for owner, name, original in reversed(self._restorers):
                    setattr(owner, name, original)
                self._patches_restored = True
            document = {'case_hash': self.case_hash, 'preparation': self.preparation,
                        'events': self.events, 'readiness': list(self.ready.values()),
                        'loop_heartbeat': self.heartbeats,
                        'observer': 'one 100ms heartbeat task per live app event loop; in-memory phase wrappers'}
            write_trace(self.directory, json.dumps(document, sort_keys=True).encode('utf-8'))
            self._trace_written = True


def probe_recorder(root):
    """Outer project-owned probes opt in via this one public harness flag."""
    if os.environ.get('SUBERGAR_P2A_DIAGNOSTICS') != '1':
        return None
    recorder = Recorder(root, 'isolated-probe:' + Path(root).name)
    recorder.install()
    return recorder
