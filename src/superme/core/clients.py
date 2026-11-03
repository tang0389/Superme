"""Self-reported MCP clients: registration on tool listing or call, call counts, per-client enable switch, presence."""

from __future__ import annotations

import threading
import time

from sqlalchemy import delete, insert, select, update

from .errors import HubError, validation_error
from .registry import _now
from .store import clients

MAX_NAME, MAX_VERSION = 64, 32
UNKNOWN = "unknown"
IDLE_SECONDS = 1800  # the SDK closes an MCP session idle this long (app.py session_idle_timeout)


def _clean(value, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = "".join(character for character in value.strip() if character.isprintable())[:maximum]
    return value or None


def client_name(value) -> str:
    return _clean(value, MAX_NAME) or UNKNOWN


def client_version(value) -> str | None:
    return _clean(value, MAX_VERSION)


class Presence:
    """In memory only (P9, user 2026-11-02): a client is online while one of its MCP sessions made a request within
    IDLE_SECONDS and was not ended by the client (DELETE, e.g. the bridge when its app quits). A restart forgets it all."""

    def __init__(self):
        self._lock = threading.Lock()
        self._seen: dict[str, dict[str, float]] = {}  # client name -> {session id, or "" without one: last request}

    def touch(self, name: str, session: str | None) -> None:
        now = time.monotonic()
        with self._lock:
            sessions = self._seen.setdefault(name, {})
            sessions[session or ""] = now
            for key in [key for key, seen in sessions.items() if now - seen > IDLE_SECONDS]:
                del sessions[key]

    def end(self, session: str) -> None:
        with self._lock:
            for sessions in self._seen.values():
                sessions.pop(session, None)

    def online(self, name: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(now - seen <= IDLE_SECONDS for seen in self._seen.get(name, {}).values())


class ClientRegistry:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.presence = Presence()

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(select(clients).order_by(clients.c.last_seen.desc(), clients.c.name))
            return [self._dto(row) for row in rows.mappings()]

    def _dto(self, row) -> dict:
        return {**row, "online": self.presence.online(row["name"])}

    def _get(self, connection, name: str) -> dict:
        row = connection.execute(select(clients).where(clients.c.name == name)).mappings().first()
        if row is None:
            raise HubError("not_found", "Client was not found.", 404)
        return dict(row)

    def touch(self, name: str, version: str | None, *, call: bool = False) -> bool:
        """Register or update a client when it lists or calls tools; return whether it is enabled."""
        now = _now()
        with self.store.transaction(write=True) as connection:
            row = connection.execute(select(clients).where(clients.c.name == name)).mappings().first()
            if row is None:
                connection.execute(insert(clients).values(name=name, version=version, first_seen=now, last_seen=now,
                                                          calls=1 if call else 0, enabled=True))
                return True
            values = {"last_seen": now, "calls": clients.c.calls + (1 if call else 0)}
            if version is not None:
                values["version"] = version
            connection.execute(update(clients).where(clients.c.name == name).values(**values))
            return bool(row["enabled"])

    def set_enabled(self, name: str, enabled: bool) -> dict:
        if type(enabled) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            self._get(connection, name)
            connection.execute(update(clients).where(clients.c.name == name).values(enabled=enabled))
            return self._dto(self._get(connection, name))

    def forget(self, name: str) -> None:
        with self.store.transaction(write=True) as connection:
            self._get(connection, name)
            connection.execute(delete(clients).where(clients.c.name == name))
