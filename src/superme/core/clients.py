"""Self-reported MCP clients: registration on handshake, call counts, per-client enable switch."""

from __future__ import annotations

from sqlalchemy import delete, insert, select, update

from .errors import HubError, validation_error
from .registry import _now
from .store import clients

MAX_NAME, MAX_VERSION = 64, 32
UNKNOWN = "unknown"


def _clean(value, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = "".join(character for character in value.strip() if character.isprintable())[:maximum]
    return value or None


def client_name(value) -> str:
    return _clean(value, MAX_NAME) or UNKNOWN


def client_version(value) -> str | None:
    return _clean(value, MAX_VERSION)


class ClientRegistry:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime):
        self.runtime = runtime

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(select(clients).order_by(clients.c.last_seen.desc(), clients.c.name))
            return [dict(row) for row in rows.mappings()]

    def _get(self, connection, name: str) -> dict:
        row = connection.execute(select(clients).where(clients.c.name == name)).mappings().first()
        if row is None:
            raise HubError("not_found", "Client was not found.", 404)
        return dict(row)

    def touch(self, name: str, version: str | None, *, call: bool = False) -> bool:
        """Register or update a client on handshake / listing / call; return whether it is enabled."""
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
            return self._get(connection, name)

    def forget(self, name: str) -> None:
        with self.store.transaction(write=True) as connection:
            self._get(connection, name)
            connection.execute(delete(clients).where(clients.c.name == name))
