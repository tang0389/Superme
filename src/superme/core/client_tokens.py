"""One access token per exported client configuration. Only hashes are stored; a token is shown once, in its export."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from uuid import uuid4

from sqlalchemy import delete, insert, select

from .registry import _now
from .store import client_tokens

# What was exported: the Clients page names a client's installation by it.
KINDS = ("claude-desktop", "claude-code", "claude-code-project", "chatgpt", "codex", "generic")
UNUSED_DAYS = 30  # a token never used this long after its export is dropped at the next start


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class ClientTokens:
    """Synchronous; `find` only reads memory, so the HTTP boundary may call it on the event loop."""

    def __init__(self, store):
        self.store = store
        oldest = (datetime.now(timezone.utc) - timedelta(days=UNUSED_DAYS)).isoformat(timespec="microseconds").replace("+00:00", "Z")
        with store.transaction(write=True) as connection:
            connection.execute(delete(client_tokens).where(client_tokens.c.last_used.is_(None), client_tokens.c.created_at < oldest))
            rows = connection.execute(select(client_tokens.c.token_hash, client_tokens.c.id)).all()
        self._ids = {token_hash: token_id for token_hash, token_id in rows}

    def create(self, kind: str) -> str:
        token, token_id = secrets.token_hex(32), str(uuid4())
        with self.store.transaction(write=True) as connection:
            connection.execute(insert(client_tokens).values(id=token_id, kind=kind, token_hash=_hash(token), created_at=_now(),
                                                            last_used=None))
        self._ids[_hash(token)] = token_id
        return token

    def find(self, token: str) -> str | None:
        """The id of a token this hub issued. Looking up its hash tells nothing about a guess, so no constant-time compare."""
        return self._ids.get(_hash(token))
