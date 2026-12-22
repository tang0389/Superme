"""Fixtures: the in-process app (create_app(..., require_token=False, enable_new_clients=True), MemoryKeyring, TestClient), self-made
Library and Graph helper; the app on another data directory; the Agent on the real /mcp route. fixtures/v17.sql is a schema-17 database
that HEAD 98ac288's own code wrote (see its first line). Every path stays in the runner's basetemp."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

from memory_search.conftest import MEMORY, Agent, restore  # noqa: F401
from memory_topics.conftest import TOPICS, opened  # noqa: F401  (the app on another data directory: an old database, a restored backup)
from graph_core.conftest import GRAPH, Graph, client, data_dir, error, folders, inside, items, lib, ok, quoted, sandbox, strings  # noqa: F401

V17 = Path(__file__).parent / 'fixtures/v17.sql'
CLIP = 'the policy does not collapse into low entropy, which keeps exploration alive'  # Wiki rl/dapo.md, section Clip-Higher

def v17(path):
    """Fixtures/v17.sql as <path>/state/superme.sqlite; -> the database file."""
    database = inside(path) / 'state/superme.sqlite'
    database.parent.mkdir(parents=True)
    with closing(sqlite3.connect(database)) as db:
        db.executescript(V17.read_text())
    return database

def bare(value):
    """No field of an entry, header or row names superseded."""
    assert not any('supersed' in key for key in value), sorted(value)
    return value
