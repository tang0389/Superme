"""SQLAlchemy store with explicit SQLite transactions and ordered migrations."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Iterator
from uuid import uuid4

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Column, Float, ForeignKey, Integer, MetaData, PrimaryKeyConstraint, String, Table,
    Text, UniqueConstraint, create_engine, event, select,
)
from sqlalchemy.engine import Connection, URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from .errors import HubError
from .paths import RuntimePaths


SCHEMA_VERSION = 24
metadata = MetaData()
resources = Table(
    "resources", metadata,
    Column("id", String(36), primary_key=True),
    Column("type", String(8), nullable=False),
    Column("name", String(80), nullable=False),
    Column("description", Text, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("capabilities", JSON, nullable=False),
    Column("credential_ref", String(128), nullable=True),
    Column("version", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
    CheckConstraint("type IN ('mcp', 'skill', 'api', 'tool')", name="resource_type"),
    CheckConstraint("version >= 1", name="positive_version"),
    CheckConstraint("enabled IN (0, 1)", name="boolean_enabled"),
    CheckConstraint("status = 'unconfigured'", name="unconfigured_status"),
    CheckConstraint("length(name) BETWEEN 1 AND 80", name="name_length"),
    CheckConstraint("length(description) <= 500", name="description_length"),
)
# The order the Resources page shows a list in, for display only: every list Superme returns, Agents' included,
# keeps the order resources were added in. A list is mcp, api, skill or tool (resource ids) or endpoints:<connection id> (endpoint names).
ui_order = Table(
    "ui_order", metadata,
    Column("list", String(48), primary_key=True),
    Column("keys", JSON, nullable=False),
)

mcp_servers = Table(
    "mcp_servers", metadata,
    Column("resource_id", String(36), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True),
    Column("config", JSON, nullable=False),
    Column("tested", Boolean, nullable=False, default=False),
    Column("last_test_at", String(32), nullable=True),
    Column("last_error", JSON, nullable=True),
    Column("tools", JSON, nullable=False),
    Column("icon", JSON, nullable=True),  # the server's own logo (https URL or data:image URI) from its last test
    Column("restored", JSON, nullable=True),  # from a backup, until the first test: {"enabled", "tools": the selected names or null}
)

credentials = Table(
    "credentials", metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(80), nullable=False),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
    CheckConstraint("length(name) BETWEEN 1 AND 80", name="credential_name_length"),
)

api_connections = Table(
    "api_connections", metadata,
    Column("resource_id", String(36), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True),
    Column("base_url", Text, nullable=False),
    Column("auth_type", String(8), nullable=False),
    Column("auth_header", String(128), nullable=True),
    Column("credential_id", String(36), ForeignKey("credentials.id", ondelete="RESTRICT"), nullable=True),
    Column("headers", JSON, nullable=False),
    Column("endpoints", JSON, nullable=False),
    Column("tested", Boolean, nullable=False, default=False),
    Column("last_test_at", String(32), nullable=True),
    Column("last_error", JSON, nullable=True),
    CheckConstraint("auth_type IN ('none', 'bearer', 'header')", name="api_auth_type"),
)

skills = Table(
    "skills", metadata,
    Column("resource_id", String(36), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True),
    Column("skill_name", String(64), nullable=False, unique=True),
    Column("source_path", Text, nullable=False),
    Column("frontmatter", JSON, nullable=False),
    Column("file_count", Integer, nullable=False),
    Column("byte_count", Integer, nullable=False),
    Column("imported_at", String(32), nullable=False),
    Column("icon", JSON, nullable=True),  # the publisher's logo, when a GitHub organization publishes the skill
    Column("collection", Text, nullable=True),  # the folder or owner/repo a batch import came from; None for one skill
    Column("origin", Text, nullable=True),  # the GitHub address Reimport pulls again; None for a local folder
    Column("commit", String(40), nullable=True),  # the GitHub commit last downloaded (the archive's comment); None if unknown
)

memory_entries = Table(
    "memory_entries", metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("id", String(36), nullable=False, unique=True),
    Column("title", String(120), nullable=False),
    Column("approach", Text, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("scope", String(200), nullable=False),
    Column("verified", Boolean, nullable=False),
    Column("tags", JSON, nullable=False),
    Column("source_client", String(64), nullable=True),
    Column("pinned", Boolean, nullable=False),
    Column("suppressed", Boolean, nullable=False),
    Column("content_hash", String(64), nullable=False, unique=True),
    Column("version", Integer, nullable=False),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
    Column("search", Text, nullable=False),
    Column("title_search", Text, nullable=False),
    Column("updated_by", String(64), nullable=True),
    Column("last_used_at", String(32), nullable=True),
    Column("use_count", Integer, nullable=False, server_default="0"),
)

# Earlier versions of an entry (the snapshot is the entry as it was at `version`).
memory_history = Table(
    "memory_history", metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("entry_id", String(36), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("snapshot", JSON, nullable=False),
    Column("changed_by", String(64), nullable=True),
    Column("changed_at", String(32), nullable=False),
)

# One row (id 1) holding the optional retrieval layers and the ranking parameters.
memory_retrieval = Table(
    "memory_retrieval", metadata,
    Column("id", Integer, primary_key=True),
    Column("config", JSON, nullable=False),
    Column("version", Integer, nullable=False),
)

# Per entry and layer, the content hash the layer last processed; a different hash means pending.
memory_index_state = Table(
    "memory_index_state", metadata,
    Column("entry_id", String(36), ForeignKey("memory_entries.id", ondelete="CASCADE"), primary_key=True),
    Column("layer", String(16), primary_key=True),
    Column("content_hash", String(64), nullable=False),
    Column("status", String(16), nullable=False),  # indexed | retry | failed
    Column("attempts", Integer, nullable=False),
    Column("error", String(200), nullable=True),
)

# Typed details of an entry (version, number, identifier); `key` is the compared form, `data` the detail as returned.
memory_details = Table(
    "memory_details", metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("entry_id", String(36), ForeignKey("memory_entries.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", String(16), nullable=False),
    Column("key", String(200), nullable=False),
    Column("data", JSON, nullable=False),
)

# Topic pages that agents keep over the entries; the references are rows of their own, added and removed as a set.
memory_topics = Table(
    "memory_topics", metadata,
    Column("id", String(36), primary_key=True),
    Column("title", String(80), nullable=False),
    Column("title_key", String(80), nullable=False, unique=True),
    Column("description", String(200), nullable=False),
    Column("summary", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_by", String(64), nullable=True),
    Column("updated_by", String(64), nullable=True),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
)
memory_topic_entries = Table(
    "memory_topic_entries", metadata,
    Column("topic_id", String(36), ForeignKey("memory_topics.id", ondelete="CASCADE"), primary_key=True),
    Column("entry_id", String(36), ForeignKey("memory_entries.id", ondelete="CASCADE"), primary_key=True, index=True),
    Column("added_at", String(32), nullable=False),
)

# One token per exported client configuration (core/client_tokens.py); the token itself is never stored.
client_tokens = Table(
    "client_tokens", metadata,
    Column("id", String(36), primary_key=True),
    Column("kind", String(32), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("created_at", String(32), nullable=False),
    Column("last_used", String(32), nullable=True),
)

# A client is the token it connects with plus the name it reports: a name alone proves nothing. token_id is null for the
# clients of versions with one shared token (they need a new export) and where no token is required (tests).
clients = Table(
    "clients", metadata,
    Column("id", String(36), primary_key=True),
    Column("token_id", String(36), nullable=True),
    Column("name", String(64), nullable=False),
    Column("version", String(32), nullable=True),
    Column("first_seen", String(32), nullable=False),
    Column("last_seen", String(32), nullable=False),
    Column("calls", Integer, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("pending", Boolean, nullable=False, server_default="0"),  # waiting for the user's first Allow or Don't allow
    UniqueConstraint("token_id", "name", name="uq_clients_token_name"),
)

# One user-written Python function per Tool; `tool` is what the last good test found (gateway name, schema,
# docstring, interpreter) and stays through later failed tests and config edits.
tools = Table(
    "tools", metadata,
    Column("resource_id", String(36), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True),
    Column("config", JSON, nullable=False),
    Column("tested", Boolean, nullable=False, default=False),
    Column("last_test_at", String(32), nullable=True),
    Column("last_error", JSON, nullable=True),
    Column("tool", JSON, nullable=True),
)

library_folders = Table(
    "library_folders", metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(64), nullable=False, unique=True),
    Column("path", Text, nullable=False, unique=True),
    Column("description", Text, nullable=False),
    Column("excluded", JSON, nullable=False),
    Column("included", JSON, nullable=False),  # paths shown to Agents below a hidden path
    Column("version", Integer, nullable=False),
    Column("created_at", String(32), nullable=False),
    Column("updated_at", String(32), nullable=False),
)

# The Library knowledge graph. Concepts are nodes, papers attach to nodes, every write leaves a log row.
_STAMPS = ("created_by", "updated_by", "created_at", "updated_at")
graph_nodes = Table(
    "graph_nodes", metadata,
    Column("id", String(36), primary_key=True),
    Column("type", String(16), nullable=False),
    Column("name", String(120), nullable=False),
    Column("name_key", String(120), nullable=False),
    Column("aliases", JSON, nullable=False),
    Column("description", Text, nullable=False),
    Column("kind", String(16), nullable=True),
    Column("stage", String(16), nullable=True),
    Column("condition", Text, nullable=True),
    Column("pages", JSON, nullable=False),
    Column("evidence", JSON, nullable=True),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
)
graph_papers = Table(
    "graph_papers", metadata,
    Column("id", String(36), primary_key=True),
    Column("title", String(300), nullable=False),
    Column("title_key", String(300), nullable=False),
    Column("authors", JSON, nullable=False),
    Column("year", Integer, nullable=True),
    Column("venue", String(300), nullable=True),
    Column("locations", JSON, nullable=False),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
)
graph_identifiers = Table(
    "graph_identifiers", metadata,
    Column("scheme", String(8), nullable=False),
    Column("value", String(300), nullable=False),
    Column("paper_id", String(36), ForeignKey("graph_papers.id", ondelete="CASCADE"), nullable=False),
    PrimaryKeyConstraint("scheme", "value"),
)
graph_relations = Table(
    "graph_relations", metadata,
    Column("id", String(36), primary_key=True),
    Column("source", String(36), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
    Column("type", String(16), nullable=False),
    Column("target", String(36), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
    Column("problem", String(36), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=True),
    Column("problem_key", String(36), nullable=False),
    Column("condition", Text, nullable=True),
    Column("evidence", JSON, nullable=True),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
    UniqueConstraint("source", "type", "target", "problem_key"),
)
graph_attachments = Table(
    "graph_attachments", metadata,
    Column("id", String(36), primary_key=True),
    Column("paper_id", String(36), ForeignKey("graph_papers.id", ondelete="CASCADE"), nullable=False),
    Column("node_id", String(36), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(16), nullable=False),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
    UniqueConstraint("paper_id", "node_id", "role"),
)
graph_log = Table(
    "graph_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("time", String(32), nullable=False),
    Column("client", String(64), nullable=False),
    Column("op", String(8), nullable=False),
    Column("kind", String(12), nullable=False),
    Column("item", String(36), nullable=False),
    Column("before", JSON, nullable=True),
    Column("after", JSON, nullable=True),
    Column("cascade", JSON, nullable=True),
)
# Training data and evaluations are records like papers, attached to nodes (never nodes themselves); a result is
# a technique's value on an evaluation record under a setting, with its quote.
graph_records = Table(
    "graph_records", metadata,
    Column("id", String(36), primary_key=True),
    Column("type", String(16), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("name", String(120), nullable=False),
    Column("name_key", String(120), nullable=False),
    Column("aliases", JSON, nullable=False),
    Column("description", Text, nullable=False),
    Column("derived_from", JSON, nullable=False),
    Column("overlaps", JSON, nullable=False),
    Column("adopts", JSON, nullable=False),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
)
graph_record_links = Table(
    "graph_record_links", metadata,
    Column("id", String(36), primary_key=True),
    Column("record_id", String(36), ForeignKey("graph_records.id", ondelete="CASCADE"), nullable=False),
    Column("node_id", String(36), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(24), nullable=False),
    Column("evidence", JSON, nullable=False),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
    UniqueConstraint("record_id", "node_id", "role"),
)
graph_results = Table(
    "graph_results", metadata,
    Column("id", String(36), primary_key=True),
    Column("technique", String(36), ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
    Column("evaluation", String(36), ForeignKey("graph_records.id", ondelete="CASCADE"), nullable=False),
    Column("metric", String(80), nullable=False),
    Column("value", Float, nullable=False),
    Column("unit", String(16), nullable=True),
    Column("lower_is_better", Boolean, nullable=False),
    Column("setting", JSON, nullable=False),
    Column("evidence", JSON, nullable=False),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
)
RECORD_TABLES = (graph_records, graph_record_links, graph_results)
GRAPH_TABLES = (graph_nodes, graph_papers, graph_identifiers, graph_relations, graph_attachments, graph_log, *RECORD_TABLES)
# The Library wiki, Markdown pages Agents maintain. A page keeps the fingerprints of every file it ever linked;
# its history keeps the newest version in full and each older one as a line delta from the version after it.
wiki_pages = Table(
    "wiki_pages", metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(120), nullable=False),
    Column("name_key", String(240), nullable=False, unique=True),
    Column("text", Text, nullable=False),
    Column("version", Integer, nullable=False),
    Column("prints", JSON, nullable=False),
    *(Column(name, String(64 if name.endswith("_by") else 32), nullable=name.endswith("_by")) for name in _STAMPS),
)
wiki_history = Table(
    "wiki_history", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("page_id", String(36), nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("op", String(8), nullable=False),
    Column("name", String(120), nullable=False),
    Column("name_key", String(240), nullable=False),
    Column("text", Text, nullable=True),
    Column("delta", JSON, nullable=True),
    Column("client", String(64), nullable=False),
    Column("time", String(32), nullable=False),
)

# Fixed gateway tool names of the memory and library modules; MCP tools and API endpoints never take them.
RESERVED_GATEWAY_NAMES = frozenset({"memory_remember", "memory_recall", "memory_update", "memory_topic", "library_browse", "library_read",
                                    "library_search", "library_graph_read", "library_graph_write", "library_wiki_read", "library_wiki_write",
                                    "skill_list", "skill_read"})

_MEMORY_FTS = (
    "CREATE VIRTUAL TABLE memory_fts USING fts5(title_search, search, content='memory_entries', "
    "content_rowid='seq', tokenize='unicode61')",
    "CREATE TRIGGER memory_ai AFTER INSERT ON memory_entries BEGIN "
    "INSERT INTO memory_fts(rowid, title_search, search) VALUES (new.seq, new.title_search, new.search); END",
    "CREATE TRIGGER memory_ad AFTER DELETE ON memory_entries BEGIN "
    "INSERT INTO memory_fts(memory_fts, rowid, title_search, search) VALUES ('delete', old.seq, old.title_search, old.search); END",
    _MEMORY_AU := (
        # Only the indexed columns; a use count or a flag change leaves the FTS row alone.
        "CREATE TRIGGER memory_au AFTER UPDATE OF title_search, search ON memory_entries BEGIN "
        "INSERT INTO memory_fts(memory_fts, rowid, title_search, search) VALUES ('delete', old.seq, old.title_search, old.search); "
        "INSERT INTO memory_fts(rowid, title_search, search) VALUES (new.seq, new.title_search, new.search); END"),
)


def gateway_names(connection: Connection, exclude_resource_id: str | None = None) -> set[str]:
    """Every gateway tool name currently held by MCP tools, API endpoints and Tools."""
    names: set[str] = set(RESERVED_GATEWAY_NAMES)
    for table, column in ((mcp_servers, mcp_servers.c.tools), (api_connections, api_connections.c.endpoints)):
        query = select(table.c.resource_id, column)
        if exclude_resource_id is not None:
            query = query.where(table.c.resource_id != exclude_resource_id)
        for _, items in connection.execute(query):
            names.update(item["gateway_name"] for item in items)
    query = select(tools.c.tool).where(tools.c.tool.is_not(None))
    if exclude_resource_id is not None:
        query = query.where(tools.c.resource_id != exclude_resource_id)
    names.update(found["gateway_name"] for found in connection.execute(query).scalars() if found)
    return names


def _migration_1(connection: Connection) -> None:
    # No checkfirst: an unversioned pre-existing table is not a verified schema.
    resources.create(connection, checkfirst=False)


def _migration_2(connection: Connection) -> None:
    mcp_servers.create(connection, checkfirst=False)


def _migration_3(connection: Connection) -> None:
    credentials.create(connection, checkfirst=False)
    api_connections.create(connection, checkfirst=False)


def _migration_4(connection: Connection) -> None:
    skills.create(connection, checkfirst=False)


def _migration_5(connection: Connection) -> None:
    memory_entries.create(connection, checkfirst=False)
    for statement in _MEMORY_FTS:
        connection.exec_driver_sql(statement)


def _migration_6(connection: Connection) -> None:
    clients.create(connection, checkfirst=False)


def _migration_7(connection: Connection) -> None:
    library_folders.create(connection, checkfirst=False)


def _migration_8(connection: Connection) -> None:
    # Migration 2 creates mcp_servers from the current table definition, which already has the column.
    if "icon" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(mcp_servers)")}:
        connection.exec_driver_sql("ALTER TABLE mcp_servers ADD COLUMN icon JSON")


def _migration_9(connection: Connection) -> None:
    # Migration 4 creates skills from the current table definition, which already has the column.
    if "icon" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(skills)")}:
        connection.exec_driver_sql("ALTER TABLE skills ADD COLUMN icon JSON")


def _migration_10(connection: Connection) -> None:
    if "collection" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(skills)")}:
        connection.exec_driver_sql("ALTER TABLE skills ADD COLUMN collection TEXT")


def _migration_11(connection: Connection) -> None:
    tools.create(connection, checkfirst=False)


def _migration_12(connection: Connection) -> None:
    # Migration 5 creates memory_entries from the current table definition, which already has the columns.
    present = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(memory_entries)")}
    for statement in ("superseded BOOLEAN NOT NULL DEFAULT 0", "superseded_reason TEXT NOT NULL DEFAULT ''",
                      "superseded_by VARCHAR(36)", "updated_by VARCHAR(64)", "last_used_at VARCHAR(32)",
                      "use_count INTEGER NOT NULL DEFAULT 0"):
        if statement.split()[0] not in present:
            connection.exec_driver_sql("ALTER TABLE memory_entries ADD COLUMN " + statement)
    connection.exec_driver_sql("UPDATE memory_entries SET updated_by = source_client WHERE updated_by IS NULL")
    connection.exec_driver_sql("DROP TRIGGER memory_au")
    connection.exec_driver_sql(_MEMORY_AU)
    for table in (memory_history, memory_retrieval, memory_index_state):
        table.create(connection, checkfirst=False)  # the memory graph tables are no longer made; migration 14 drops old ones


def _migration_13(connection: Connection) -> None:
    # Migration 7 creates library_folders from the current table definition, which already has the column.
    if "included" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(library_folders)")}:
        connection.exec_driver_sql("ALTER TABLE library_folders ADD COLUMN included JSON NOT NULL DEFAULT '[]'")


def _migration_14(connection: Connection) -> None:
    # The knowledge-graph layer is gone (derived data; entries, history and entry vectors stay).
    for name in ("memory_relationships", "memory_mentions", "memory_entities"):
        connection.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
    connection.exec_driver_sql("DELETE FROM memory_index_state WHERE layer = 'graph'")
    row = connection.execute(select(memory_retrieval.c.config).where(memory_retrieval.c.id == 1)).first()
    if row is not None and isinstance(row[0], dict):
        config = {part: value for part, value in row[0].items() if part != "graph"}
        if isinstance(config.get("ranking"), dict):
            config["ranking"] = {key: value for key, value in config["ranking"].items()
                                 if key not in ("graph_weight", "max_depth", "entity_threshold")}
        connection.execute(memory_retrieval.update().where(memory_retrieval.c.id == 1).values(config=config))
    for table in (memory_details, memory_topics, memory_topic_entries):
        table.create(connection, checkfirst=False)


def _migration_15(connection: Connection) -> None:
    # Reimport pulls GitHub skills again. A batch from a repository recorded owner/repo as its collection;
    # a single skill downloaded from GitHub has no such record and is updated by importing its address again.
    if "origin" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(skills)")}:  # a new database already has it
        connection.exec_driver_sql("ALTER TABLE skills ADD COLUMN origin TEXT")
    connection.exec_driver_sql("UPDATE skills SET origin = collection WHERE collection LIKE '%_/_%' AND source_path LIKE '%/skill-sources/%'")


def _migration_16(connection: Connection) -> None:
    # The commit a GitHub skill was imported at, for the backup's resource list; unknown until the next download.
    if "commit" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(skills)")}:
        connection.exec_driver_sql('ALTER TABLE skills ADD COLUMN "commit" VARCHAR(40)')


def _migration_17(connection: Connection) -> None:
    # The Library knowledge graph.
    for table in GRAPH_TABLES:
        table.create(connection, checkfirst=False)


def _migration_18(connection: Connection) -> None:
    # No more Superseded. A superseded entry stays hidden from Agents as a disabled one; its superseded version,
    # with the reason and the replacing entry, is kept in its history as the next edit would keep it.
    for row in connection.exec_driver_sql("SELECT id, version, title, approach, outcome, scope, tags, verified, pinned, suppressed, superseded_reason, "
                                          "superseded_by, updated_by, updated_at FROM memory_entries WHERE superseded").mappings().all():
        details = [json.loads(data) for (data,) in connection.exec_driver_sql(
            "SELECT data FROM memory_details WHERE entry_id = ? ORDER BY seq", (row["id"],))]
        snapshot = {**{key: row[key] for key in ("title", "approach", "outcome", "scope", "superseded_reason", "superseded_by")},
                    "tags": json.loads(row["tags"]), **{key: bool(row[key]) for key in ("verified", "pinned", "suppressed")},
                    "superseded": True, "details": details}
        connection.exec_driver_sql("INSERT INTO memory_history (entry_id, version, snapshot, changed_by, changed_at) VALUES (?, ?, ?, ?, ?)",
                                   (row["id"], row["version"], json.dumps(snapshot), row["updated_by"], row["updated_at"]))
        connection.exec_driver_sql("UPDATE memory_entries SET suppressed = 1, version = version + 1, updated_by = 'superme' WHERE id = ?",
                                   (row["id"],))  # updated_at stays: recency and order do not move
    for column in ("superseded", "superseded_reason", "superseded_by"):
        connection.exec_driver_sql("ALTER TABLE memory_entries DROP COLUMN " + column)


def _migration_19(connection: Connection) -> None:
    # Training data and evaluation records, their attachments, and results. Migration 17 already makes them on a new database.
    for table in RECORD_TABLES:
        table.create(connection, checkfirst=True)


def _migration_20(connection: Connection) -> None:
    # The order the Resources page shows its lists in.
    ui_order.create(connection, checkfirst=False)


def _migration_21(connection: Connection) -> None:
    # The Library wiki.
    wiki_pages.create(connection, checkfirst=False)
    wiki_history.create(connection, checkfirst=False)


def _migration_22(connection: Connection) -> None:
    # New clients wait for approval; existing ones keep their switch. Migration 6 creates clients from the
    # current table definition, which already has the column.
    if "pending" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(clients)")}:
        connection.exec_driver_sql("ALTER TABLE clients ADD COLUMN pending BOOLEAN NOT NULL DEFAULT 0")


def _migration_23(connection: Connection) -> None:
    # Clients get an id and the token they connect with; the existing ones keep their record and switch without a token.
    client_tokens.create(connection, checkfirst=True)
    if "id" in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(clients)")}:
        return  # created by migration 6 from the current table definition
    rows = connection.exec_driver_sql("SELECT name, version, first_seen, last_seen, calls, enabled, pending FROM clients").all()
    connection.exec_driver_sql("DROP TABLE clients")
    clients.create(connection)
    for name, version, first_seen, last_seen, calls, enabled, pending in rows:
        connection.execute(clients.insert().values(id=str(uuid4()), token_id=None, name=name, version=version, first_seen=first_seen,
                                                   last_seen=last_seen, calls=calls, enabled=bool(enabled), pending=bool(pending)))


def _migration_24(connection: Connection) -> None:
    # What a restored MCP server had switched on, kept until its first test lists the tools again.
    if "restored" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(mcp_servers)")}:
        connection.exec_driver_sql("ALTER TABLE mcp_servers ADD COLUMN restored JSON")


MIGRATIONS = ((1, _migration_1), (2, _migration_2), (3, _migration_3), (4, _migration_4), (5, _migration_5),
              (6, _migration_6), (7, _migration_7), (8, _migration_8), (9, _migration_9), (10, _migration_10),
              (11, _migration_11), (12, _migration_12), (13, _migration_13), (14, _migration_14), (15, _migration_15), (16, _migration_16), (17, _migration_17), (18, _migration_18), (19, _migration_19),
              (20, _migration_20), (21, _migration_21), (22, _migration_22),
              (23, _migration_23), (24, _migration_24))


class SQLiteStore:
    def __init__(self, paths: RuntimePaths):
        self.paths = paths
        self.closed = False
        self.engine = create_engine(
            URL.create("sqlite+pysqlite", database=str(paths.database)),
            connect_args={"check_same_thread": False, "timeout": 5.0},
            poolclass=NullPool,
            hide_parameters=True,
        )

        @event.listens_for(self.engine, "connect")
        def configure(dbapi_connection, _record):
            # SQLAlchemy 2.1's documented cross-version transaction strategy:
            # disable sqlite3's legacy implicit BEGIN and emit our own below.
            # This makes DDL and PRAGMA user_version rollback together.
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
            finally:
                cursor.close()

        @event.listens_for(self.engine, "begin")
        def begin(connection):
            write = connection.get_execution_options().get("sqlite_write", False)
            connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")

    def migrate(self) -> int:
        self.paths.validate()
        try:
            with self.transaction(write=True) as connection:
                current = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
                if current > SCHEMA_VERSION:
                    raise HubError("future_schema", "Database schema is newer than supported.", 400)
                for version, migrate in MIGRATIONS:
                    if current < version:
                        migrate(connection)
                        # Version is an internal constant, never submitted SQL.
                        connection.exec_driver_sql(f"PRAGMA user_version={version}")
                        current = version
                # Detect a version marker without its expected table/columns.
                connection.execute(resources.select().limit(0))
                for table in (mcp_servers, credentials, api_connections, skills, memory_entries, clients, client_tokens, library_folders, tools, ui_order,
                              memory_history, memory_retrieval, memory_index_state, memory_details, memory_topics,
                              memory_topic_entries, *GRAPH_TABLES, wiki_pages, wiki_history):
                    connection.execute(table.select().limit(0))
                connection.exec_driver_sql("SELECT rowid FROM memory_fts LIMIT 0")
            return current
        except HubError as exc:
            if exc.code == "store_error":
                raise HubError("migration_failed", "Database migration failed.", 500) from None
            raise
        except Exception:
            raise HubError("migration_failed", "Database migration failed.", 500) from None

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Connection]:
        if self.closed:
            raise HubError("not_ready", "Backend is not ready.", 503)
        self.paths.validate()
        try:
            with self.engine.connect().execution_options(sqlite_write=write) as connection:
                with connection.begin():
                    yield connection
        except SQLAlchemyError:
            raise HubError("store_error", "Database operation failed.", 500) from None

    def close(self) -> None:
        self.closed = True
        self.engine.dispose()
