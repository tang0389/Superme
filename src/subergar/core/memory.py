"""Structured work-experience entries with a table-local FTS5 index; one recall entry point."""

from __future__ import annotations

import hashlib
import json
import re
from uuid import uuid4

from sqlalchemy import delete, insert, select, update

from .errors import HubError, validation_error
from .mcp_manager import conflict
from .registry import _id, _now, _version
from .store import memory_entries

MAX_TITLE, MAX_BODY, MAX_SCOPE, MAX_TAGS, MAX_TAG = 120, 4000, 200, 10, 32
RECALL_LIMIT, RECALL_MAX, RECALL_BYTES, SIMILAR = 5, 20, 8192, 3
LIST_LIMIT, LIST_MAX = 50, 200
_CJK = r"[぀-ヿ㐀-鿿豈-﫿]"
_TOKEN = re.compile(_CJK + r"+|[^\s぀-ヿ㐀-鿿豈-﫿]+")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
FIELDS = ("id", "title", "approach", "outcome", "scope", "verified", "tags", "source_client", "pinned", "suppressed",
          "content_hash", "version", "created_at", "updated_at")
HEADER = ("id", "title", "scope", "verified", "tags", "pinned", "updated_at")


def exists() -> HubError:
    return HubError("memory_exists", "An entry with the same content already exists.", 409)


def _text(value, maximum: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or len(value) > maximum:
        raise validation_error()
    value = value.strip()
    if not value and not empty:
        raise validation_error()
    return value


def _tags(value) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_TAGS:
        raise validation_error()
    tags: list[str] = []
    for item in value:
        item = _text(item, MAX_TAG)
        if item not in tags:
            tags.append(item)
    return tags


def _bool(value, default=None) -> bool:
    if value is None and default is not None:
        return default
    if type(value) is not bool:
        raise validation_error()
    return value


def validate_fields(payload, *, partial: bool) -> dict:
    allowed = {"title", "approach", "outcome", "scope", "tags", "verified"} | ({"pinned", "suppressed"} if partial else set())
    if not isinstance(payload, dict) or not payload.keys() <= allowed or (partial and not payload):
        raise validation_error()
    if not partial and not {"title", "approach", "scope"} <= payload.keys():
        raise validation_error()
    result = {}
    for key, maximum in (("title", MAX_TITLE), ("approach", MAX_BODY), ("scope", MAX_SCOPE)):
        if key in payload:
            result[key] = _text(payload[key], maximum)
    if "outcome" in payload or not partial:
        result["outcome"] = _text(payload.get("outcome", ""), MAX_BODY, empty=True)
    if "tags" in payload or not partial:
        result["tags"] = _tags(payload.get("tags"))
    if "verified" in payload or not partial:
        result["verified"] = _bool(payload.get("verified"), False)
    for key in ("pinned", "suppressed"):
        if key in payload:
            result[key] = _bool(payload[key])
    return result


def content_hash(title: str, approach: str, outcome: str, scope: str) -> str:
    parts = [" ".join(value.lower().split()) for value in (title, approach, outcome, scope)]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _cjk_terms(run: str) -> list[str]:
    return [run] if len(run) == 1 else [run[index:index + 2] for index in range(len(run) - 1)]


def search_text(*parts: str) -> str:
    """CJK runs become single characters plus character bigrams; other text is left for unicode61."""
    tokens: list[str] = []
    for text in parts:
        for token in _TOKEN.findall(text):
            tokens.extend((list(token) + _cjk_terms(token)) if re.match(_CJK, token) else [token])
    return " ".join(tokens)


def fts_query(text: str, operator: str = "AND") -> str | None:
    terms: list[str] = []
    for token in _TOKEN.findall(text):
        terms.extend(_cjk_terms(token) if re.match(_CJK, token) else _WORD.findall(token))
    terms = terms[:32]
    if not terms:
        return None
    return f" {operator} ".join('"' + term.replace('"', '""') + '"' for term in terms)


def entry_dto(row) -> dict:
    return {key: row[key] for key in FIELDS}


def header(row) -> dict:
    return {key: row[key] for key in HEADER}


class MemoryStore:
    """Synchronous operations; callers run them off the event loop."""

    def __init__(self, runtime):
        self.runtime = runtime

    @property
    def store(self):
        if not self.runtime.started or self.runtime._store is None:
            raise HubError("not_ready", "Backend is not ready.", 503)
        return self.runtime._store

    @staticmethod
    def _indexed(fields: dict) -> dict:
        return {"content_hash": content_hash(fields["title"], fields["approach"], fields["outcome"], fields["scope"]),
                "search": search_text(fields["title"], fields["approach"], fields["outcome"], fields["scope"], *fields["tags"]),
                "title_search": search_text(fields["title"])}

    def _row(self, connection, entry_id: str) -> dict:
        row = connection.execute(select(memory_entries).where(memory_entries.c.id == entry_id)).mappings().first()
        if row is None:
            raise HubError("not_found", "Memory entry was not found.", 404)
        return dict(row)

    def _by_hash(self, connection, digest: str) -> dict | None:
        row = connection.execute(select(memory_entries).where(memory_entries.c.content_hash == digest)).mappings().first()
        return None if row is None else dict(row)

    def _insert(self, connection, fields: dict, source_client: str | None) -> dict:
        now = _now()
        row = dict(fields, id=str(uuid4()), source_client=source_client, pinned=False, suppressed=False,
                   version=1, created_at=now, updated_at=now, **self._indexed(fields))
        connection.execute(insert(memory_entries).values(**row))
        return entry_dto(row)

    # ----- the single recall entry point -----

    def recall(self, *, query: str | None = None, scope: str | None = None, tags: list[str] | None = None,
               limit: int = RECALL_LIMIT, suppressed: bool = False) -> list[dict]:
        """Rows matching the filters; bm25 order with a query, otherwise newest first."""
        match = fts_query(query) if query else None
        if query and match is None:
            return []
        sql = "SELECT e.* FROM memory_entries e"
        params: list = []
        where = ["e.suppressed = ?"]
        params.append(1 if suppressed else 0)
        if match is not None:
            sql += " JOIN memory_fts f ON f.rowid = e.seq"
            where.append("memory_fts MATCH ?")
            params.append(match)
        if scope is not None:
            where.append("e.scope = ?")
            params.append(scope)
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY bm25(memory_fts), e.updated_at DESC" if match is not None else " ORDER BY e.updated_at DESC, e.seq DESC"
        with self.store.transaction() as connection:
            rows = [dict(row) for row in connection.exec_driver_sql(sql, tuple(params)).mappings()]
        for row in rows:
            row["tags"] = json.loads(row["tags"]) if isinstance(row["tags"], str) else row["tags"]
            row["verified"], row["pinned"], row["suppressed"] = bool(row["verified"]), bool(row["pinned"]), bool(row["suppressed"])
        if tags:
            rows = [row for row in rows if set(tags) <= set(row["tags"])]
        return [entry_dto(row) for row in rows[:limit]]

    # ----- management (HTTP) -----

    def list(self, *, query=None, scope=None, tag=None, suppressed=False, limit=LIST_LIMIT) -> list[dict]:
        if query is not None:
            query = _text(query, MAX_SCOPE, empty=True) or None
        if scope is not None:
            scope = _text(scope, MAX_SCOPE, empty=True) or None
        if tag is not None:
            tag = _text(tag, MAX_TAG, empty=True) or None
        if type(limit) is not int or not 1 <= limit <= LIST_MAX or type(suppressed) is not bool:
            raise validation_error()
        return self.recall(query=query, scope=scope, tags=[tag] if tag else None, limit=limit, suppressed=suppressed)

    def get(self, entry_id: str) -> dict:
        with self.store.transaction() as connection:
            return entry_dto(self._row(connection, _id(entry_id)))

    def create(self, payload, source_client: str | None = "user") -> dict:
        fields = validate_fields(payload, partial=False)
        with self.store.transaction(write=True) as connection:
            if self._by_hash(connection, self._indexed(fields)["content_hash"]) is not None:
                raise exists()
            return self._insert(connection, fields, source_client)

    def update(self, entry_id: str, expected_version: int, changes) -> dict:
        _version(expected_version)
        entry_id = _id(entry_id)
        changes = validate_fields(changes, partial=True)
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, entry_id)
            if current["version"] != expected_version:
                raise conflict()
            merged = dict(current, **changes)
            indexed = self._indexed(merged)
            other = self._by_hash(connection, indexed["content_hash"])
            if other is not None and other["id"] != entry_id:
                raise exists()
            row = connection.execute(update(memory_entries).where(memory_entries.c.id == entry_id, memory_entries.c.version == expected_version)
                                     .values(**changes, **indexed, version=memory_entries.c.version + 1, updated_at=_now())
                                     .returning(*memory_entries.c)).mappings().first()
            if row is None:
                raise conflict()
            return entry_dto(row)

    def delete(self, entry_id: str, expected_version: int) -> None:
        _version(expected_version)
        entry_id = _id(entry_id)
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, entry_id)
            if current["version"] != expected_version:
                raise conflict()
            connection.execute(delete(memory_entries).where(memory_entries.c.id == entry_id))

    # ----- gateway tools -----

    def remember(self, arguments, source_client: str | None) -> dict:
        if not isinstance(arguments, dict):
            raise validation_error()
        allow_similar = _bool(arguments.get("allow_similar"), False)
        fields = validate_fields({key: value for key, value in arguments.items() if key != "allow_similar"}, partial=False)
        indexed = self._indexed(fields)
        with self.store.transaction(write=True) as connection:
            same = self._by_hash(connection, indexed["content_hash"])
            if same is not None:
                return {"status": "suppressed"} if same["suppressed"] else {"status": "exists", "entry": header(same)}
            match = fts_query(fields["title"], "OR")
            if match is not None and not allow_similar:
                rows = connection.exec_driver_sql(
                    "SELECT e.* FROM memory_entries e JOIN memory_fts f ON f.rowid = e.seq "
                    "WHERE memory_fts MATCH ? AND e.suppressed = 0 ORDER BY bm25(memory_fts) LIMIT ?",
                    ("title_search : (" + match + ")", SIMILAR)).mappings().all()
                if rows:
                    similar = [header(dict(row, tags=json.loads(row["tags"]) if isinstance(row["tags"], str) else row["tags"],
                                           verified=bool(row["verified"]), pinned=bool(row["pinned"]))) for row in rows]
                    return {"status": "similar", "similar": similar}
            return {"status": "created", "entry": header(self._insert(connection, fields, source_client))}

    def recall_tool(self, arguments) -> dict:
        if not isinstance(arguments, dict) or not arguments.keys() <= {"id", "query", "scope", "tags", "limit"}:
            raise validation_error()
        if arguments.get("id") is not None:
            entry = self.get(arguments["id"])
            if entry["suppressed"]:
                raise HubError("not_found", "Memory entry was not found.", 404)
            return entry
        query = _text(arguments["query"], MAX_SCOPE, empty=True) if arguments.get("query") is not None else None
        scope = _text(arguments["scope"], MAX_SCOPE, empty=True) if arguments.get("scope") is not None else None
        tags = _tags(arguments.get("tags"))
        limit = arguments.get("limit", RECALL_LIMIT)
        if type(limit) is not int or not 1 <= limit <= RECALL_MAX:
            raise validation_error()
        if not (query or scope or tags):
            raise HubError("scope_required", "Give a query, a scope or tags to recall.", 422)
        headers = [header(row) for row in self.recall(query=query or None, scope=scope or None, tags=tags, limit=limit)]
        while headers and len(json.dumps({"entries": headers}, ensure_ascii=False).encode("utf-8")) > RECALL_BYTES:
            headers.pop()
        return {"entries": headers}
