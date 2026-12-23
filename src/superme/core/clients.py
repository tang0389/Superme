"""MCP clients: registration on tool listing or call, call counts, per-client enable switch, presence."""

from __future__ import annotations

import json
import threading
import time
from typing import NamedTuple
from uuid import uuid4

from sqlalchemy import delete, insert, select, update

from .errors import HubError, validation_error
from .registry import _now
from .store import client_tokens, clients

MAX_NAME, MAX_VERSION = 64, 32
ACTIVITY = 50  # the newest calls shown per client
UNKNOWN = "unknown"
ENABLED, DISABLED, PENDING = "enabled", "disabled", "pending"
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


class Identity(NamedTuple):
    """Who is calling: the token of the export it was installed from, and the name it reports. The name is only a label;
    another token with the same name is another client. token_id is None only where no token is required (tests)."""
    token_id: str | None
    name: str

    @property
    def agent(self) -> str:
        """Stands for the MCP session of a client whose protocol version (2026-07-28 on) has none."""
        return f"client {self.token_id} {self.name}"


class Presence:
    """In memory only: a client is online while one of its MCP sessions made a request within
    IDLE_SECONDS and was not ended by the client (DELETE, e.g. the bridge when its app quits). A restart forgets it all."""

    def __init__(self):
        self._lock = threading.Lock()
        self._seen: dict[Identity, dict[str, float]] = {}  # client -> {session id, or "" without one: last request}

    def touch(self, who: Identity, session: str | None) -> None:
        now = time.monotonic()
        with self._lock:
            sessions = self._seen.setdefault(who, {})
            sessions[session or ""] = now
            for key in [key for key, seen in sessions.items() if now - seen > IDLE_SECONDS]:
                del sessions[key]

    def end(self, session: str) -> None:
        with self._lock:
            for sessions in self._seen.values():
                sessions.pop(session, None)

    def sessions(self, who: Identity) -> list[str]:
        with self._lock:
            return [session for session in self._seen.get(who, {}) if session]

    def online(self, who: Identity) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(now - seen <= IDLE_SECONDS for seen in self._seen.get(who, {}).values())


def _is(who: Identity):
    return clients.c.token_id.is_not_distinct_from(who.token_id) & (clients.c.name == who.name)


class ClientRegistry:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime, *, enable_new: bool = False):
        self.runtime = runtime
        self.presence = Presence()
        self.enable_new = enable_new
        self.on_stopped = lambda session: None  # called with each MCP session of a client that is switched off or forgotten
        # The id and state last read or set per client, so a transient store error does not take the tools
        # away from an enabled client for its whole session (clients list tools once); never-seen clients stay refused.
        self._known: dict[Identity, tuple[str, str]] = {}

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    def list(self) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(self._select().order_by(clients.c.last_seen.desc(), clients.c.name, clients.c.id))
            return [self._dto(row) for row in rows.mappings()]

    @staticmethod
    def _select():
        """`export` says what the client was installed from; None: it has no token, so it needs a new export."""
        return select(clients, client_tokens.c.kind.label("export")).outerjoin(client_tokens, clients.c.token_id == client_tokens.c.id)

    def _dto(self, row) -> dict:
        item = dict(row)
        who = Identity(item.pop("token_id"), item["name"])
        return {**item, "online": self.presence.online(who)}

    def _get(self, connection, client_id: str) -> dict:
        row = connection.execute(self._select().where(clients.c.id == client_id)).mappings().first()
        if row is None:
            raise HubError("not_found", "Client was not found.", 404)
        return dict(row)

    def touch(self, who: Identity, version: str | None, *, call: bool = False) -> str:
        """Register or update a client when it lists or calls tools; return its state. A client seen for the first time
        waits (pending) until the user allows it."""
        now = _now()
        with self.store.transaction(write=True) as connection:
            row = connection.execute(select(clients).where(_is(who))).mappings().first()
            if row is None:
                # Deleted while this request was on its way (forget): a token that is gone gets no new record.
                if who.token_id is not None and connection.execute(select(client_tokens.c.id).where(client_tokens.c.id == who.token_id)).first() is None:
                    return DISABLED
                client_id = str(uuid4())
                connection.execute(insert(clients).values(id=client_id, token_id=who.token_id, name=who.name, version=version,
                                                          first_seen=now, last_seen=now, calls=1 if call else 0,
                                                          enabled=self.enable_new, pending=not self.enable_new))
                state = ENABLED if self.enable_new else PENDING
            else:
                client_id = row["id"]
                values = {"last_seen": now, "calls": clients.c.calls + (1 if call else 0)}
                if version is not None:
                    values["version"] = version
                connection.execute(update(clients).where(clients.c.id == client_id).values(**values))
                state = self._state(row["enabled"], row["pending"])
            if who.token_id is not None:
                connection.execute(update(client_tokens).where(client_tokens.c.id == who.token_id).values(last_used=now))
        self._known[who] = client_id, state
        return state

    @staticmethod
    def _state(enabled, pending) -> str:
        return ENABLED if enabled else PENDING if pending else DISABLED

    def state(self, who: Identity) -> str:
        """The client's state without registering it (only a list or call registers it); a client never seen gets
        the state a first list would give it."""
        with self.store.transaction() as connection:
            row = connection.execute(select(clients.c.id, clients.c.enabled, clients.c.pending).where(_is(who))).first()
        if row is None:
            return ENABLED if self.enable_new else PENDING
        self._known[who] = row.id, self._state(row.enabled, row.pending)
        return self._known[who][1]

    def known(self, who: Identity) -> str | None:
        """The state last read or set for this client in this process; None if never seen."""
        return self._known.get(who, (None, None))[1]

    def known_id(self, who: Identity) -> str | None:
        return self._known.get(who, (None, None))[0]

    def set_enabled(self, client_id: str, enabled: bool) -> dict:
        if type(enabled) is not bool:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            row = self._get(connection, client_id)
            connection.execute(update(clients).where(clients.c.id == client_id).values(enabled=enabled, pending=False))
            if enabled and row["token_id"] is not None:  # installed again after the shared token: the old record is done
                connection.execute(delete(clients).where(clients.c.token_id.is_(None), clients.c.name == row["name"]))
            result = self._dto(self._get(connection, client_id))
        self._known[Identity(row["token_id"], row["name"])] = client_id, self._state(enabled, False)
        if not enabled:
            self._stopped(row)
        return result

    def _stopped(self, row) -> None:
        who = Identity(row["token_id"], row["name"])
        for session in [*self.presence.sessions(who), who.agent]:
            self.on_stopped(session)

    def activity(self, client_id: str) -> list[dict]:
        """This client's newest tool calls from the rotating hub log (newest first): time, tool, status, duration."""
        with self.store.transaction() as connection:
            row = self._get(connection, client_id)
        since = row["first_seen"]  # a forgotten client starts over when it returns
        items: list[dict] = []
        for line in self.runtime.log_records('"event":"client_call"'):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            # Records of earlier versions carry only the name; they belong to the clients that had no token yet.
            mine = record["client_id"] == client_id if "client_id" in record else row["token_id"] is None and record.get("client") == row["name"]
            if mine and str(record.get("time", "")) >= since[:23]:
                items.append({"time": record.get("time"), "tool": record.get("tool"), "status": record.get("status"),
                              "duration_ms": record.get("duration_ms")})
                if len(items) == ACTIVITY:
                    break
        return items

    def forget(self, client_id: str) -> None:
        """Delete the client and its token. A token other clients also use (one export can serve several) stays until the
        last of them is deleted; until then a deleted one waits for approval when it comes back."""
        with self.store.transaction(write=True) as connection:
            row = self._get(connection, client_id)
            connection.execute(delete(clients).where(clients.c.id == client_id))
            token_id = row["token_id"]
            last = token_id is not None and connection.execute(select(clients.c.id).where(clients.c.token_id == token_id)).first() is None
            if last:
                connection.execute(delete(client_tokens).where(client_tokens.c.id == token_id))
        if last:
            self.runtime.client_tokens.revoked(token_id)
        self._known.pop(Identity(row["token_id"], row["name"]), None)
        self._stopped(row)
