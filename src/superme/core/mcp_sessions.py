"""Upstream MCP sessions kept open between calls: one per agent session and server, so a server that keeps state (a browser,
a REPL) still has it at the agent's next call. Used on the event loop only."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import time

from mcp.shared.exceptions import MCPError
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS, METHOD_NOT_FOUND

from .errors import HubError

IDLE_SECONDS = 600.0  # an unused session closes after this
MAX_SESSIONS = 16
CLOSE_SECONDS = 10.0
ANSWERS = (METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR)  # the server's own errors; the session goes on


class SessionExpired(Exception):
    """The server no longer knows the session, so it did not run the call."""


def _alive(client) -> bool:
    """A stdio server that exited is seen before anything is sent; the transport knows, its public API does not say."""
    dead = getattr(client.transport, "_is_session_dead", None)
    return client.is_connected() and not (dead is not None and dead())


class _Session:
    """One open client, entered and left by a task of its own, as its cancel scopes require."""

    def __init__(self, key: tuple[str, str], stamp, connect):
        self.key, self.stamp = key, stamp  # stamp: what the session was opened with; another one opens a new session
        self.client = None
        self.active, self.used = 0, time.monotonic()
        self.ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self.ready.add_done_callback(lambda future: future.cancelled() or future.exception())  # nobody may be waiting any more
        self._stop = asyncio.Event()
        self.task = asyncio.create_task(self._own(connect))

    async def _own(self, connect) -> None:
        try:
            async with connect() as client:
                self.client = client
                if not self.ready.done():
                    self.ready.set_result(None)
                while not self._stop.is_set():
                    left = IDLE_SECONDS if self.active else self.used + IDLE_SECONDS - time.monotonic()
                    if left <= 0:
                        self._stop.set()  # closed from here on: the pool gives it no call while the server goes
                        break
                    with suppress(TimeoutError):
                        await asyncio.wait_for(self._stop.wait(), left)
        except BaseException as exc:
            if not self.ready.done():
                self.ready.set_exception(HubError("upstream_failed", "MCP connection or operation failed.", 502)
                                         if isinstance(exc, asyncio.CancelledError) else exc)
            if isinstance(exc, asyncio.CancelledError):
                raise
        finally:
            self._stop.set()

    @property
    def open(self) -> bool:
        return not self._stop.is_set() and (self.client is None or _alive(self.client))

    def close(self) -> None:
        self._stop.set()
        if not self.ready.done():
            self.task.cancel()


class SessionPool:
    def __init__(self):
        self._sessions: dict[tuple[str, str], _Session] = {}
        self._closing: set[_Session] = set()  # out of the pool, until their last call is done and the server has gone

    def _retire(self, session: _Session) -> None:
        """No new call gets this session; the ones already running may finish."""
        if self._sessions.get(session.key) is session:
            del self._sessions[session.key]
        if session not in self._closing and not session.task.done():
            self._closing.add(session)
            session.task.add_done_callback(lambda _: self._closing.discard(session))
        if not session.active:
            session.close()

    def _session(self, key, stamp, connect) -> _Session:
        for session in [item for item in self._sessions.values() if not item.open]:
            self._retire(session)
        found = self._sessions.get(key)
        if found is not None and found.stamp == stamp:
            return found
        if found is not None:
            self._retire(found)
        if len(self._sessions) >= MAX_SESSIONS:
            idle = [item for item in self._sessions.values() if not item.active]
            if not idle:
                raise HubError("upstream_busy", "Too many MCP sessions are in use.", 503)
            self._retire(min(idle, key=lambda item: item.used))
        self._sessions[key] = session = _Session(key, stamp, connect)
        return session

    async def call(self, agent: str, server_id: str, stamp, connect, send):
        """send(client) in the agent's session with this server. A call that may have run is never sent twice: when it leaves the
        session in doubt, the error goes to the agent and its next call opens a new session. Only a call the server did not
        run, because it had dropped the session, is sent once more in a new one, as the MCP specification asks."""
        try:
            return await self._call(agent, server_id, stamp, connect, send)
        except SessionExpired:
            return await self._call(agent, server_id, stamp, connect, send)

    async def _call(self, agent: str, server_id: str, stamp, connect, send):
        session = self._session((agent, server_id), stamp, connect)
        session.active += 1
        sent = False
        try:
            await asyncio.shield(session.ready)
            sent = True
            return await send(session.client)
        except HubError:  # refused before anything was sent, or the server could not be reached
            raise
        except MCPError as exc:
            if exc.code not in ANSWERS:
                self._retire(session)
            raise
        except BaseException:  # cancelled or timed out: the server may still be working on it
            if sent:
                self._retire(session)
            raise
        finally:
            session.active -= 1
            session.used = time.monotonic()
            if not session.active and (self._sessions.get(session.key) is not session or not session.ready.done()):
                self._retire(session)

    def drop(self, *, agent: str | None = None, server_id: str | None = None) -> None:
        """An agent's session ended, or a server was changed, switched off, signed out or deleted."""
        for session in list(self._sessions.values()):
            if agent in (None, session.key[0]) and server_id in (None, session.key[1]):
                self._retire(session)

    async def close(self) -> None:
        sessions = {*self._sessions.values(), *self._closing}
        self._sessions.clear()
        for session in sessions:
            session.close()
        if sessions:
            _, late = await asyncio.wait([session.task for session in sessions], timeout=CLOSE_SECONDS)
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)
