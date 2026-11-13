"""Structured work-experience entries maintained by agents (P11), with a table-local FTS5 index and version history; P18 typed
details (version, number, identifier) are the precise part of the evidence and filter recall."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from uuid import uuid4

from packaging.version import InvalidVersion, Version
from sqlalchemy import delete, func, insert, select, update

from .errors import HubError, validation_error
from .mcp_manager import conflict
from .registry import _id, _now, _version
from .memory_rules import fuzzy_matches, shingle_index
from .store import memory_details, memory_entries, memory_history, memory_index_state, memory_topic_entries, memory_topics

MAX_TITLE, MAX_BODY, MAX_SCOPE, MAX_TAGS, MAX_TAG, MAX_REASON = 120, 4000, 200, 10, 32, 500
RECALL_LIMIT, RECALL_MAX, RECALL_BYTES, SIMILAR = 5, 20, 8192, 5  # P12: 5 candidates as in memory-lancedb-pro and LangMem
LIST_LIMIT, LIST_MAX = 50, 200
_CJK = r"[぀-ヿ㐀-鿿豈-﫿]"
_TOKEN = re.compile(_CJK + r"+|[^\s぀-ヿ㐀-鿿豈-﫿]+")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
FIELDS = ("id", "title", "approach", "outcome", "scope", "verified", "tags", "source_client", "pinned", "suppressed",
          "content_hash", "version", "created_at", "updated_at", "superseded", "superseded_reason", "superseded_by",
          "updated_by", "use_count", "last_used_at")
HEADER = ("id", "title", "scope", "verified", "tags", "pinned", "superseded", "updated_at", "version", "source_client", "updated_by")
SNAPSHOT = ("title", "approach", "outcome", "scope", "tags", "verified", "pinned", "suppressed", "superseded",
            "superseded_reason", "superseded_by")
CONTENT = ("title", "approach", "outcome", "scope", "tags")
KINDS = {"version": ({"subject": 80, "version": 64}, {}), "number": ({"name": 80}, {"unit": 16}), "identifier": ({"value": 200}, {})}
MAX_DETAILS, MAX_CONDITION, OPS = 20, 200, ("=", "<", "<=", ">", ">=")
DETAILS_ERROR = ("Invalid details: a list of up to 20 objects, each {kind: 'version', subject (1-80 chars), version (1-64)}, "
                 "{kind: 'number', name (1-80), value (a finite number), unit (up to 16)} or {kind: 'identifier', value (1-200)}; "
                 "any of them may add condition (up to 200 chars).")
FILTER_ERROR = ("Invalid detail filter: {kind: 'version', subject, op, version}, {kind: 'number', name, op, value} or "
                "{kind: 'identifier', value, prefix}; op is one of =, <, <=, >, >= (default =) and needs version or value; "
                "a version that is not PEP 440 only allows '='.")


def exists() -> HubError:
    return HubError("memory_exists", "An entry with the same content already exists.", 409)


def not_found() -> HubError:
    return HubError("not_found", "Memory entry was not found.", 404)


def pinned() -> HubError:
    return HubError("memory_pinned", "This entry is pinned by the user; agents cannot change it.", 409)


def changed() -> HubError:
    return HubError("version_conflict", "The entry changed; recall it and retry.", 409)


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
    allowed = {"title", "approach", "outcome", "scope", "tags", "verified", "details"} | (
        {"pinned", "suppressed", "superseded", "superseded_reason", "superseded_by"} if partial else set())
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
    if "details" in payload or not partial:
        result["details"] = validate_details(payload.get("details", []))
    for key in ("pinned", "suppressed", "superseded"):
        if key in payload:
            result[key] = _bool(payload[key])
    if "superseded_reason" in payload:
        result["superseded_reason"] = _text(payload["superseded_reason"], MAX_REASON, empty=True)
    if "superseded_by" in payload:
        result["superseded_by"] = None if payload["superseded_by"] is None else _id(payload["superseded_by"])
    return result


def details_error() -> HubError:
    return HubError("validation_error", DETAILS_ERROR, 422)


def filter_error() -> HubError:
    return HubError("validation_error", FILTER_ERROR, 422)


def _detail_text(value, maximum: int, error, *, empty: bool = False) -> str:
    """Review P18: a lone surrogate cannot be stored as UTF-8 and would make later reads of the entry fail, so it is refused here."""
    try:
        text = _text(value, maximum, empty=empty)
        text.encode("utf-8")
        return text
    except (HubError, UnicodeEncodeError):
        raise error() from None


def _finite(value, error) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise error()
    try:
        if math.isfinite(float(value)):
            return value
    except OverflowError:
        pass
    raise error()


def parsed_version(text: str) -> Version | None:
    try:
        return Version(text)
    except InvalidVersion:
        return None


def detail_key(detail: dict) -> str:
    """The compared form: subject or name like a scope (NFKC, trimmed, casefolded); an identifier exactly."""
    return detail["value"] if detail["kind"] == "identifier" else scope_key(detail.get("subject") or detail["name"])


def validate_details(value) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_DETAILS:
        raise details_error()
    details, seen = [], set()
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("kind"), str) or item["kind"] not in KINDS:
            raise details_error()
        required, optional = KINDS[item["kind"]]
        needed = set(required) | ({"value"} if item["kind"] == "number" else set())
        if not needed <= item.keys() <= needed | set(optional) | {"kind", "condition"}:
            raise details_error()
        detail = {"kind": item["kind"]}
        for key, maximum in required.items():
            detail[key] = _detail_text(item[key], maximum, details_error)
        if item["kind"] == "version":
            found = parsed_version(detail["version"])
            detail["version"] = detail["version"] if found is None else str(found)
        if item["kind"] == "number":
            detail["value"] = _finite(item["value"], details_error)
        for key, maximum in {**optional, "condition": MAX_CONDITION}.items():
            text = _detail_text(item.get(key, ""), maximum, details_error, empty=True)
            if text:
                detail[key] = text
        # Duplicates compare the normalized forms: subject / name like a scope, a version without case, a number as a float.
        same = {key: value for key, value in detail.items() if key not in ("subject", "name")}
        same.update(key=detail_key(detail), version=detail.get("version", "").casefold())
        if detail["kind"] == "number":
            same["value"] = float(detail["value"])
        mark = json.dumps(same, sort_keys=True)
        if mark not in seen:
            seen.add(mark)
            details.append(detail)
    return details


def detail_filter(value) -> dict:
    """A validated memory_recall `detail`."""
    if not isinstance(value, dict) or not isinstance(value.get("kind"), str) or value["kind"] not in KINDS:
        raise filter_error()
    kind = value["kind"]
    if kind == "identifier":
        if not {"value"} <= value.keys() <= {"kind", "value", "prefix"} or type(value.get("prefix", False)) is not bool:
            raise filter_error()
        return {"kind": kind, "key": _detail_text(value["value"], 200, filter_error), "prefix": value.get("prefix", False)}
    name, target = ("subject", "version") if kind == "version" else ("name", "value")
    if not {name} <= value.keys() <= {"kind", name, "op", target} or ("op" in value and target not in value):
        raise filter_error()
    result = {"kind": kind, "key": scope_key(_detail_text(value[name], 80, filter_error))}
    if target in value:
        result["op"] = value.get("op", "=")
        if result["op"] not in OPS:
            raise filter_error()
        if kind == "version":
            result["version"] = _detail_text(value["version"], 64, filter_error)
            result["parsed"] = parsed_version(result["version"])
            if result["parsed"] is None and result["op"] != "=":
                raise filter_error()
        else:
            result["value"] = _finite(value["value"], filter_error)
    return result


def _compare(left, op: str, right) -> bool:
    return left == right if op == "=" else left < right if op == "<" else left <= right if op == "<=" else \
        left > right if op == ">" else left >= right


def detail_matches(flt: dict, detail: dict) -> bool:
    if "op" not in flt:
        return True
    if flt["kind"] == "number":
        return _compare(detail["value"], flt["op"], flt["value"])
    stored = parsed_version(detail["version"])
    if flt["op"] == "=" and (stored is None or flt["parsed"] is None):
        return detail["version"].casefold() == flt["version"].casefold()
    return stored is not None and _compare(stored, flt["op"], flt["parsed"])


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


def typed(row) -> dict:
    """A memory_entries row with JSON and boolean columns decoded (raw SQL returns them as text and integers)."""
    row = dict(row)
    if isinstance(row["tags"], str):
        row["tags"] = json.loads(row["tags"])
    for key in ("verified", "pinned", "suppressed", "superseded"):
        row[key] = bool(row[key])
    return row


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

    @staticmethod
    def details_of(connection, ids: list[str]) -> dict[str, list[dict]]:
        found: dict[str, list[dict]] = {item: [] for item in ids}
        if ids:
            for entry_id, data in connection.execute(select(memory_details.c.entry_id, memory_details.c.data).where(
                    memory_details.c.entry_id.in_(ids)).order_by(memory_details.c.seq)):
                found[entry_id].append(data)
        return found

    @staticmethod
    def _store_details(connection, entry_id: str, details: list[dict]) -> None:
        connection.execute(delete(memory_details).where(memory_details.c.entry_id == entry_id))
        for detail in details:
            connection.execute(insert(memory_details).values(entry_id=entry_id, kind=detail["kind"], key=detail_key(detail),
                                                             data=detail))

    def _with_details(self, connection, entries: list[dict]) -> list[dict]:
        details = self.details_of(connection, [entry["id"] for entry in entries])
        return [dict(entry, details=details[entry["id"]]) for entry in entries]

    @staticmethod
    def topics_of(connection, entry_id: str) -> list[dict]:
        return [dict(row) for row in connection.execute(
            select(memory_topics.c.id, memory_topics.c.title).join(memory_topic_entries, memory_topic_entries.c.topic_id == memory_topics.c.id)
            .where(memory_topic_entries.c.entry_id == entry_id).order_by(memory_topics.c.title_key)).mappings()]

    def unfiled_ids(self) -> set[str]:
        with self.store.transaction() as connection:
            return set(connection.execute(select(memory_entries.c.id).where(
                memory_entries.c.id.not_in(select(memory_topic_entries.c.entry_id)))).scalars())

    def matching_details(self, flt: dict) -> dict[str, list[dict]]:
        """Entry id -> its details that satisfy a validated detail filter, in submission order."""
        query = select(memory_details.c.entry_id, memory_details.c.data).where(memory_details.c.kind == flt["kind"])
        if flt.get("prefix"):
            query = query.where(func.substr(memory_details.c.key, 1, len(flt["key"])) == flt["key"])
        else:
            query = query.where(memory_details.c.key == flt["key"])
        with self.store.transaction() as connection:
            rows = connection.execute(query.order_by(memory_details.c.seq)).all()
        found: dict[str, list[dict]] = {}
        for entry_id, data in rows:
            if detail_matches(flt, data):
                found.setdefault(entry_id, []).append(data)
        return found

    def _row(self, connection, entry_id: str) -> dict:
        row = connection.execute(select(memory_entries).where(memory_entries.c.id == entry_id)).mappings().first()
        if row is None:
            raise not_found()
        return dict(row)

    def _by_hash(self, connection, digest: str) -> dict | None:
        row = connection.execute(select(memory_entries).where(memory_entries.c.content_hash == digest)).mappings().first()
        return None if row is None else dict(row)

    def _insert(self, connection, fields: dict, source_client: str | None) -> dict:
        now = _now()
        fields = dict(fields)
        details = fields.pop("details", [])
        row = dict(fields, id=str(uuid4()), source_client=source_client, updated_by=source_client, pinned=False,
                   suppressed=False, superseded=False, superseded_reason="", superseded_by=None, use_count=0,
                   last_used_at=None, version=1, created_at=now, updated_at=now, **self._indexed(fields))
        connection.execute(insert(memory_entries).values(**row))
        self._store_details(connection, row["id"], details)
        return dict(entry_dto(row), details=details)

    def _write(self, connection, current: dict, changes: dict, editor: str | None) -> dict:
        """Apply changes as the next version and keep the current one in the history (details included)."""
        changes = dict(changes)
        details = changes.pop("details", None)
        before = self.details_of(connection, [current["id"]])[current["id"]]
        if changes.get("superseded") is False:
            changes.update(superseded_reason="", superseded_by=None)
        if changes.get("superseded_by") is not None:
            if changes["superseded_by"] == current["id"]:
                raise validation_error()
            self._row(connection, changes["superseded_by"])
        merged = dict(current, **changes)
        indexed = self._indexed(merged)
        other = self._by_hash(connection, indexed["content_hash"])
        if other is not None and other["id"] != current["id"]:
            raise exists()
        if merged["tags"] != current["tags"] and indexed["content_hash"] == current["content_hash"]:
            # Tags are not in the content hash but are in the indexed text: make the layers redo this entry.
            connection.execute(delete(memory_index_state).where(memory_index_state.c.entry_id == current["id"]))
        connection.execute(insert(memory_history).values(
            entry_id=current["id"], version=current["version"], snapshot={**{key: current[key] for key in SNAPSHOT}, "details": before},
            changed_by=current["updated_by"], changed_at=current["updated_at"]))
        row = connection.execute(update(memory_entries)
                                 .where(memory_entries.c.id == current["id"], memory_entries.c.version == current["version"])
                                 .values(**changes, **indexed, updated_by=editor, version=memory_entries.c.version + 1,
                                         updated_at=_now())
                                 .returning(*memory_entries.c)).mappings().first()
        if row is None:
            raise conflict()
        if details is not None:
            self._store_details(connection, current["id"], details)
        return dict(entry_dto(row), details=before if details is None else details)

    # ----- the keyword path (the primary format's own search) -----

    def recall(self, *, query: str | None = None, scope: str | None = None, tags: list[str] | None = None,
               limit: int = RECALL_LIMIT, suppressed: bool = False, superseded: bool | None = False,
               allowed: set[str] | None = None) -> list[dict]:
        """Rows matching the filters; bm25 order with a query, otherwise newest first. superseded None = either;
        allowed: only these ids (P18 detail and unfiled filters)."""
        match = fts_query(query) if query else None
        if query and match is None:
            return []
        sql = "SELECT e.* FROM memory_entries e"
        where, params = ["e.suppressed = ?"], [1 if suppressed else 0]
        if superseded is not None:
            where.append("e.superseded = ?")
            params.append(1 if superseded else 0)
        if match is not None:
            sql += " JOIN memory_fts f ON f.rowid = e.seq"
            where.append("memory_fts MATCH ?")
            params.append(match)
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY bm25(memory_fts), e.updated_at DESC" if match is not None else " ORDER BY e.updated_at DESC, e.seq DESC"
        with self.store.transaction() as connection:
            rows = [typed(row) for row in connection.exec_driver_sql(sql, tuple(params)).mappings()]
        if scope is not None:  # P12: ignore case and surrounding blanks, the same comparison as the other lanes
            rows = [row for row in rows if same_scope(row["scope"], scope)]
        if tags:
            rows = [row for row in rows if set(tags) <= set(row["tags"])]
        if allowed is not None:
            rows = [row for row in rows if row["id"] in allowed]
        return [entry_dto(row) for row in rows[:limit]]

    def rows(self, ids: list[str]) -> dict[str, dict]:
        """Entries by id (unknown ids are left out)."""
        if not ids:
            return {}
        with self.store.transaction() as connection:
            found = connection.execute(select(memory_entries).where(memory_entries.c.id.in_(ids))).mappings().all()
        return {row["id"]: entry_dto(row) for row in found}

    # ----- management (HTTP) -----

    def list(self, *, query=None, scope=None, tag=None, suppressed=False, superseded=False, unfiled=False,
             limit=LIST_LIMIT) -> list[dict]:
        if query is not None:
            query = _text(query, MAX_SCOPE, empty=True) or None
        if scope is not None:
            scope = _text(scope, MAX_SCOPE, empty=True) or None
        if tag is not None:
            tag = _text(tag, MAX_TAG, empty=True) or None
        if type(limit) is not int or not 1 <= limit <= LIST_MAX or type(suppressed) is not bool or type(superseded) is not bool \
                or type(unfiled) is not bool:
            raise validation_error()
        rows = self.recall(query=query, scope=scope, tags=[tag] if tag else None, limit=limit, suppressed=suppressed,
                           superseded=None if suppressed else superseded, allowed=self.unfiled_ids() if unfiled else None)
        with self.store.transaction() as connection:
            return self._with_details(connection, rows)

    def get(self, entry_id: str) -> dict:
        """The full entry with its details and the topics that reference it."""
        with self.store.transaction() as connection:
            entry = self._with_details(connection, [entry_dto(self._row(connection, _id(entry_id)))])[0]
            return dict(entry, topics=self.topics_of(connection, entry["id"]))

    def history(self, entry_id: str) -> list[dict]:
        entry_id = _id(entry_id)
        with self.store.transaction() as connection:
            self._row(connection, entry_id)
            rows = connection.execute(select(memory_history).where(memory_history.c.entry_id == entry_id)
                                      .order_by(memory_history.c.version.desc())).mappings().all()
        return [{"version": row["version"], "changed_by": row["changed_by"], "changed_at": row["changed_at"],
                 "entry": row["snapshot"]} for row in rows]

    def create(self, payload, source_client: str | None = "user") -> dict:
        fields = validate_fields(payload, partial=False)
        with self.store.transaction(write=True) as connection:
            if self._by_hash(connection, self._indexed(fields)["content_hash"]) is not None:
                raise exists()
            return self._insert(connection, fields, source_client)

    def update(self, entry_id: str, expected_version: int, changes) -> dict:
        """The user's edit: not limited by pinned."""
        _version(expected_version)
        entry_id = _id(entry_id)
        changes = validate_fields(changes, partial=True)
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, entry_id)
            if current["version"] != expected_version:
                raise conflict()
            return self._write(connection, current, changes, "user")

    def delete(self, entry_id: str, expected_version: int) -> None:
        _version(expected_version)
        entry_id = _id(entry_id)
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, entry_id)
            if current["version"] != expected_version:
                raise conflict()
            connection.execute(delete(memory_entries).where(memory_entries.c.id == entry_id))  # cascades: history, details, topic references

    # ----- gateway tools -----

    def remember_check(self, arguments) -> tuple[dict, bool, dict | None]:
        """Validated fields, allow_similar, and the answer when the same content is already saved."""
        if not isinstance(arguments, dict):
            raise validation_error()
        allow_similar = _bool(arguments.get("allow_similar"), False)
        fields = validate_fields({key: value for key, value in arguments.items() if key != "allow_similar"}, partial=False)
        with self.store.transaction() as connection:
            same = self._by_hash(connection, self._indexed(fields)["content_hash"])
        if same is None:
            return fields, allow_similar, None
        return fields, allow_similar, {"status": "suppressed"} if same["suppressed"] else {"status": "exists", "entry": header(same)}

    def remember(self, fields: dict, allow_similar: bool, source_client: str | None,
                 near: list[tuple[str, float]] = ()) -> dict:
        """P12: candidates are listed for the calling agent to decide, as Mem0, memory-lancedb-pro and LangMem leave it to an
        LLM. near: (id, cosine) of entries whose vectors pass the Duplicate threshold, closest first."""
        scores: dict[str, tuple[str, float]] = {}
        if not allow_similar:  # titles: Graphiti's fuzzy name rule, computed before taking the write lock
            with self.store.transaction() as connection:
                titles = dict(connection.execute(select(memory_entries.c.id, memory_entries.c.title)
                                                 .where(memory_entries.c.suppressed.is_(False))).all())
            scores.update((entry_id, ("title", score)) for entry_id, score in fuzzy_matches(fields["title"], shingle_index(titles)).items())
        with self.store.transaction(write=True) as connection:
            same = self._by_hash(connection, self._indexed(fields)["content_hash"])
            if same is not None:
                return {"status": "suppressed"} if same["suppressed"] else {"status": "exists", "entry": header(same)}
            for entry_id, score in near:
                if score > scores.get(entry_id, ("", -1.0))[1]:
                    scores[entry_id] = ("meaning", score)
            similar = self._candidates(connection, scores)
            if similar and not allow_similar:
                return {"status": "similar", "similar": similar}
            entry = self._insert(connection, fields, source_client)
            result = {"status": "created", "entry": header(entry), **self._scope_hint(connection, entry["id"], entry["scope"])}
            if similar:  # allow_similar: the agent decided; it may still supersede the older entries
                result["similar"] = similar
            return capped_hint(result)

    @staticmethod
    def _candidates(connection, scores: dict[str, tuple[str, float]]) -> list[dict]:
        if not scores:
            return []
        rows = {row["id"]: row for row in connection.execute(select(memory_entries).where(
            memory_entries.c.id.in_(list(scores)), memory_entries.c.suppressed.is_(False))).mappings()}
        ranked = sorted((item for item in scores if item in rows), key=lambda item: -scores[item][1])[:SIMILAR]
        return [dict(header(rows[item]), reason=scores[item][0], score=round(scores[item][1], 2)) for item in ranked]

    @staticmethod
    def _scope_hint(connection, entry_id: str, scope: str) -> dict:
        """P12: a scope no other enabled entry uses gets the list of known scopes, so agents converge on one vocabulary."""
        used = connection.exec_driver_sql(
            "SELECT trim(scope), COUNT(*) FROM memory_entries WHERE suppressed = 0 AND id != ? "
            "GROUP BY lower(trim(scope)) ORDER BY COUNT(*) DESC, trim(scope)", (entry_id,)).all()
        names: dict[str, str] = {}
        for name, _ in used:  # SQLite's lower() folds ASCII only; group again with NFKC + casefold
            names.setdefault(scope_key(name), name)
        if scope_key(scope) in names:
            return {}
        return {"new_scope": True, "known_scopes": list(names.values())}

    def update_tool(self, arguments, client: str | None) -> tuple[dict, bool]:
        """An agent's edit. Returns the result and whether the content changed."""
        allowed = {"id", "version", "title", "approach", "outcome", "scope", "tags", "verified", "details", "superseded", "reason",
                   "superseded_by"}
        if not isinstance(arguments, dict) or not arguments.keys() <= allowed or len(arguments.keys() - {"id", "version"}) == 0:
            raise validation_error()
        entry_id = _id(arguments["id"]) if "id" in arguments else None
        if entry_id is None:
            raise validation_error()
        expected = arguments.get("version")
        if expected is not None:
            _version(expected)
        changes = validate_fields({key: arguments[key] for key in arguments.keys() & {*CONTENT, "verified", "details"}},
                                  partial=True) if arguments.keys() & {*CONTENT, "verified", "details"} else {}
        if "superseded" in arguments:
            changes["superseded"] = _bool(arguments["superseded"])
            if changes["superseded"]:
                changes["superseded_reason"] = _text(arguments.get("reason"), MAX_REASON)
                changes["superseded_by"] = None if arguments.get("superseded_by") is None else _id(arguments["superseded_by"])
        elif "reason" in arguments or "superseded_by" in arguments:
            raise validation_error()
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, entry_id)
            if current["suppressed"]:
                raise not_found()
            if current["pinned"]:
                raise pinned()
            if expected is not None and current["version"] != expected:
                raise changed()
            try:
                row = self._write(connection, current, changes, client)
            except HubError as exc:
                raise changed() if exc.code == "version_conflict" else exc
            hint = self._scope_hint(connection, row["id"], row["scope"]) if row["scope"] != current["scope"] else {}
        return capped_hint({"status": "updated", "entry": header(row), **hint}), any(current[key] != row[key] for key in CONTENT)

    def read_tool(self, entry_id) -> dict:
        """recall by id: the full entry with its details and topics, counted as one use."""
        entry_id = _id(entry_id)
        with self.store.transaction(write=True) as connection:
            current = self._row(connection, entry_id)
            if current["suppressed"]:
                raise not_found()
            connection.execute(update(memory_entries).where(memory_entries.c.id == entry_id)
                               .values(use_count=memory_entries.c.use_count + 1, last_used_at=_now()))
            entry = self._with_details(connection, [entry_dto(self._row(connection, entry_id))])[0]
            return dict(entry, topics=self.topics_of(connection, entry_id))


def scope_key(scope: str) -> str:
    return unicodedata.normalize("NFKC", scope).strip().casefold()


def same_scope(first: str, second: str) -> bool:
    return scope_key(first) == scope_key(second)


def capped_hint(result: dict) -> dict:
    """known_scopes is cut so the whole tool result stays within the 8 KiB recall cap."""
    known = result.get("known_scopes")
    if known:
        size = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        while known and size > RECALL_BYTES:
            size -= len(json.dumps(known.pop(), ensure_ascii=False).encode("utf-8")) + 2
    return result


RECALL_KEYS = {"id", "query", "scope", "tags", "limit", "include_superseded", "detail", "unfiled", "topic"}


def recall_arguments(arguments) -> dict:
    """Validated memory_recall arguments (search form). `searching` is False when no condition was given: the topic index."""
    if not isinstance(arguments, dict) or not arguments.keys() <= RECALL_KEYS:
        raise validation_error()
    query = _text(arguments["query"], MAX_SCOPE, empty=True) if arguments.get("query") is not None else None
    scope = _text(arguments["scope"], MAX_SCOPE, empty=True) if arguments.get("scope") is not None else None
    tags = _tags(arguments.get("tags"))
    limit = arguments.get("limit")
    if limit is not None and (type(limit) is not int or not 1 <= limit <= RECALL_MAX):
        raise validation_error()
    detail = None if arguments.get("detail") is None else detail_filter(arguments["detail"])
    unfiled = _bool(arguments.get("unfiled"), False)
    return {"query": query or None, "scope": scope or None, "tags": tags, "limit": limit, "detail": detail, "unfiled": unfiled,
            "include_superseded": _bool(arguments.get("include_superseded"), False),
            "searching": bool(query or scope or tags or detail or unfiled)}


def capped(headers: list[dict]) -> list[dict]:
    while headers and len(json.dumps({"entries": headers}, ensure_ascii=False).encode("utf-8")) > RECALL_BYTES:
        headers.pop()
    return headers
