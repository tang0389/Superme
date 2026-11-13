"""P18 topic pages: agent-kept navigation over the memory entries, the same pattern as a wiki index (index -> topic -> sources)
but memory's own. A topic holds no facts: its summary cites entries by id, checked against its references, and the entries stay
the evidence. Synchronous operations; callers run them off the event loop."""

from __future__ import annotations

import json
import re
from uuid import uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert as upsert

from .errors import HubError
from .mcp_manager import conflict
from .memory import RECALL_BYTES, _text, not_found, scope_key
from .registry import _id, _now, _version
from .store import memory_entries, memory_topic_entries, memory_topics

MAX_TITLE, MAX_DESCRIPTION, MAX_SUMMARY, MAX_CHANGE = 80, 200, 4000, 50
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
TOPIC_ERROR = ("Invalid topic fields: title 1-80, description 1-200, summary up to 4000 characters; add and remove are lists of "
               "up to 50 entry ids; an update needs at least one change.")
ENTRY_FIELDS = ("id", "title", "scope", "verified", "pinned", "superseded")
TOPIC_FIELDS = ("id", "title", "description", "summary", "version", "created_by", "updated_by", "created_at", "updated_at")


def topic_error() -> HubError:
    return HubError("memory_topic", TOPIC_ERROR, 422)


def topic_missing() -> HubError:
    return HubError("not_found", "Memory topic was not found.", 404)


def topic_changed() -> HubError:
    return HubError("version_conflict", "The topic changed; read it with memory_recall topic and retry.", 409)


def topic_exists(topic_id: str) -> HubError:
    return HubError("topic_exists", f"A topic with this title already exists: {topic_id}.", 409)


def cited(summary: str) -> set[str]:
    """Entry ids (UUIDs) a summary cites."""
    return {item.lower() for item in _UUID.findall(summary)}


def _field(value, maximum: int, *, empty: bool = False) -> str:
    try:
        return _text(value, maximum, empty=empty)
    except HubError:
        raise topic_error() from None


def _ids(value) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_CHANGE:
        raise topic_error()
    return list(dict.fromkeys(_id(item) for item in value))  # an id that is no UUID names no entry: not_found


def _capped(result: dict, key: str) -> dict:
    """Keep the list under `key` within the 8 KiB recall cap (a page's summary stays whole); `more` counts what was cut."""
    more = 0
    while result[key] and len(json.dumps(result[key], ensure_ascii=False).encode("utf-8")) > RECALL_BYTES:
        result[key].pop()
        more += 1
    if more:
        result["more"] = more
    return result


class TopicStore:
    def __init__(self, memory):
        self.memory = memory

    @property
    def store(self):
        return self.memory.store

    # ----- reading -----

    @staticmethod
    def _counts(connection) -> dict[str, int]:
        return dict(connection.execute(
            select(memory_topic_entries.c.topic_id, func.count())
            .join(memory_entries, memory_entries.c.id == memory_topic_entries.c.entry_id)
            .where(memory_entries.c.suppressed.is_(False)).group_by(memory_topic_entries.c.topic_id)).all())

    @staticmethod
    def _header(row, counts: dict[str, int]) -> dict:
        return {"id": row["id"], "title": row["title"], "description": row["description"], "entries": counts.get(row["id"], 0)}

    @staticmethod
    def _unfiled(connection) -> int:
        return connection.execute(select(func.count()).select_from(memory_entries).where(
            memory_entries.c.suppressed.is_(False), memory_entries.c.superseded.is_(False),
            memory_entries.c.id.not_in(select(memory_topic_entries.c.entry_id)))).scalar_one()

    @staticmethod
    def _topic(connection, topic_id: str) -> dict:
        try:
            topic_id = _id(topic_id)
        except HubError:
            raise topic_missing() from None
        row = connection.execute(select(memory_topics).where(memory_topics.c.id == topic_id)).mappings().first()
        if row is None:
            raise topic_missing()
        return dict(row)

    @staticmethod
    def _entries(connection, topic_id: str, *, suppressed: bool) -> list[dict]:
        query = (select(memory_entries.c.id, memory_entries.c.title, memory_entries.c.scope, memory_entries.c.verified,
                        memory_entries.c.pinned, memory_entries.c.superseded, memory_entries.c.suppressed)
                 .join(memory_topic_entries, memory_topic_entries.c.entry_id == memory_entries.c.id)
                 .where(memory_topic_entries.c.topic_id == topic_id)
                 .order_by(memory_entries.c.updated_at.desc(), memory_entries.c.seq.desc()))
        if not suppressed:
            query = query.where(memory_entries.c.suppressed.is_(False))
        return [{key: row[key] for key in ENTRY_FIELDS + (("suppressed",) if suppressed else ())}
                for row in connection.execute(query).mappings()]

    def index(self) -> dict:
        """memory_recall without conditions: the topics, most entries first, and how many entries no topic references."""
        with self.store.transaction() as connection:
            counts = self._counts(connection)
            rows = connection.execute(select(memory_topics)).mappings().all()
            unfiled = self._unfiled(connection)
        topics = sorted((self._header(row, counts) for row in rows), key=lambda item: (-item["entries"], scope_key(item["title"])))
        return _capped({"topics": topics, "unfiled": unfiled}, "topics")

    def page(self, topic_id) -> dict:
        """memory_recall topic: the page and its entries (not counted as uses)."""
        with self.store.transaction() as connection:
            topic = self._topic(connection, topic_id)
            entries = self._entries(connection, topic["id"], suppressed=False)
        result = {key: topic[key] for key in ("id", "title", "description", "summary", "version", "updated_by", "updated_at")}
        return _capped(dict(result, entries=entries), "entries")

    # ----- writing -----

    @staticmethod
    def _changes(payload, *, creating: bool) -> dict:
        allowed = {"title", "description", "summary", "add"} | (set() if creating else {"remove"})
        if not isinstance(payload, dict) or not payload.keys() <= allowed or (creating and not {"title", "description"} <= payload.keys()) \
                or not payload:
            raise topic_error()
        changes = {}
        for key, maximum in (("title", MAX_TITLE), ("description", MAX_DESCRIPTION)):
            if key in payload:
                changes[key] = _field(payload[key], maximum)
        if "summary" in payload:
            changes["summary"] = _field(payload["summary"], MAX_SUMMARY, empty=True)
        for key in ("add", "remove"):
            if key in payload:
                changes[key] = _ids(payload[key])
        return changes

    @staticmethod
    def _by_title(connection, title: str) -> dict | None:
        row = connection.execute(select(memory_topics).where(memory_topics.c.title_key == scope_key(title))).mappings().first()
        return None if row is None else dict(row)

    def _apply(self, connection, topic: dict | None, changes: dict, editor: str | None) -> dict:
        """Create (topic None) or update one topic: same-title check, references as a set, the summary's citations."""
        refs = set() if topic is None else set(connection.execute(select(memory_topic_entries.c.entry_id).where(
            memory_topic_entries.c.topic_id == topic["id"])).scalars())
        add, remove = changes.get("add", []), set(changes.get("remove", []))
        if add:
            visible = set(connection.execute(select(memory_entries.c.id).where(
                memory_entries.c.id.in_(add), memory_entries.c.suppressed.is_(False))).scalars())
            if set(add) - visible:
                raise not_found()
        after = (refs | set(add)) - remove
        summary = changes.get("summary", "" if topic is None else topic["summary"])
        missing = cited(summary) - after if "summary" in changes else cited(summary) & remove
        if missing:
            raise HubError("topic_citation", "The summary cites entries this topic does not reference: " + ", ".join(sorted(missing))
                           + ". Add them to the topic, or change the summary in the same call.", 422)
        if "title" in changes:
            other = self._by_title(connection, changes["title"])
            if other is not None and (topic is None or other["id"] != topic["id"]):
                raise topic_exists(other["id"])
        now = _now()
        values = {key: changes[key] for key in ("title", "description", "summary") if key in changes}
        if "title" in values:
            values["title_key"] = scope_key(values["title"])
        if topic is None:
            row = dict(values, id=str(uuid4()), summary=summary, version=1, created_by=editor, updated_by=editor, created_at=now,
                       updated_at=now)
            connection.execute(memory_topics.insert().values(**row))
        else:
            row = connection.execute(update(memory_topics).where(memory_topics.c.id == topic["id"],
                                                                 memory_topics.c.version == topic["version"])
                                     .values(**values, version=memory_topics.c.version + 1, updated_by=editor, updated_at=now)
                                     .returning(*memory_topics.c)).mappings().first()
            if row is None:
                raise conflict()
            row = dict(row)
        for entry_id in add:
            connection.execute(upsert(memory_topic_entries).values(topic_id=row["id"], entry_id=entry_id, added_at=now)
                               .on_conflict_do_nothing())
        if remove:
            connection.execute(delete(memory_topic_entries).where(memory_topic_entries.c.topic_id == row["id"],
                                                                  memory_topic_entries.c.entry_id.in_(remove)))
        return row

    def save_tool(self, arguments, client: str | None) -> dict:
        """memory_topic: create without id, update with id (version optional; without it the summary's last writer wins)."""
        if not isinstance(arguments, dict):
            raise topic_error()
        topic_id, expected = arguments.get("id"), arguments.get("version")
        if expected is not None and (topic_id is None or type(expected) is not int or expected < 1):
            raise topic_error()
        changes = self._changes({key: value for key, value in arguments.items() if key not in ("id", "version")},
                                creating=topic_id is None)
        with self.store.transaction(write=True) as connection:
            if topic_id is None:
                other = self._by_title(connection, changes["title"])
                if other is not None:
                    return {"status": "exists", "topic": self._header(other, self._counts(connection))}
                row, status = self._apply(connection, None, changes, client), "created"
            else:
                topic = self._topic(connection, topic_id)
                if expected is not None and topic["version"] != expected:
                    raise topic_changed()
                row, status = self._apply(connection, topic, changes, client), "updated"
            return {"status": status, "topic": dict(self._header(row, self._counts(connection)), version=row["version"])}

    # ----- management (HTTP) -----

    def _dto(self, connection, topic: dict) -> dict:
        entries = self._entries(connection, topic["id"], suppressed=True)
        return dict({key: topic[key] for key in TOPIC_FIELDS}, entries=entries,
                    count=sum(1 for entry in entries if not entry["suppressed"]))

    def list(self) -> dict:
        with self.store.transaction() as connection:
            counts = self._counts(connection)
            rows = connection.execute(select(memory_topics).order_by(memory_topics.c.title_key)).mappings().all()
            return {"items": [dict(self._header(row, counts), version=row["version"], updated_by=row["updated_by"],
                                   updated_at=row["updated_at"]) for row in rows], "unfiled": self._unfiled(connection)}

    def get(self, topic_id: str) -> dict:
        with self.store.transaction() as connection:
            return self._dto(connection, self._topic(connection, topic_id))

    def create(self, payload) -> dict:
        changes = self._changes(payload, creating=True)
        with self.store.transaction(write=True) as connection:
            return self._dto(connection, self._apply(connection, None, changes, "user"))

    def update(self, topic_id: str, expected_version: int, payload) -> dict:
        _version(expected_version)
        changes = self._changes(payload, creating=False)
        with self.store.transaction(write=True) as connection:
            topic = self._topic(connection, topic_id)
            if topic["version"] != expected_version:
                raise conflict()
            return self._dto(connection, self._apply(connection, topic, changes, "user"))

    def delete(self, topic_id: str, expected_version: int) -> None:
        _version(expected_version)
        with self.store.transaction(write=True) as connection:
            topic = self._topic(connection, topic_id)
            if topic["version"] != expected_version:
                raise conflict()
            connection.execute(delete(memory_topics).where(memory_topics.c.id == topic["id"]))  # cascades to the references
