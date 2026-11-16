"""P18 fixtures: P11's in-process app (create_app(..., require_token=False, enable_new_clients=True) over TestClient, the project
MemoryKeyring, FakeAI behind an httpx2 MockTransport: a protocol simulation, never a real provider or the network) and its Agent on the
real /mcp route. Only P11 helpers that never touch the removed graph layer are reused; every path stays in the runner's basetemp."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import time
import unicodedata

from p11.conftest import (BASE, BODY, MEMORY, OA_URL, OPENAI, PARAPHRASE, QDRANT, RETRIEVAL, Agent, connect, data_dir, error, fake,  # noqa: F401
                          inside, ok, restore, sandbox, start)

TOPICS = '/api/v1/memory/topics'
HEAD = {'id', 'title', 'scope', 'verified', 'tags', 'pinned', 'updated_at', 'version', 'source_client', 'updated_by', 'matched'}  # P20b: no superseded
TOPIC = {'id', 'title', 'description', 'entries'}  # §5 topic header
ROW = {'id', 'title', 'scope', 'verified', 'pinned'}  # §5 an entry on a topic page (P20b: no superseded)
PINNED = 'This entry is pinned by the user; agents cannot change it.'
V13 = Path(__file__).parent / 'fixtures/v13.sql'

def version(subject, value, **extra):
    return {'kind': 'version', 'subject': subject, 'version': value, **extra}

def number(name, value, unit=None, **extra):
    return {'kind': 'number', 'name': name, 'value': value, **({} if unit is None else {'unit': unit}), **extra}

def identifier(value, **extra):
    return {'kind': 'identifier', 'value': value, **extra}

def fold(text):
    return unicodedata.normalize('NFKC', text).strip().casefold()

def shape(items):
    """§3 details as (kind, folded subject or name, version or value, unit, condition): how they are stored is not frozen, what they mean is."""
    return [(d['kind'], fold(d.get('subject', d.get('name', ''))), d.get('version', d.get('value')), d.get('unit') or None, d.get('condition') or None)
            for d in items]

def create(active, title, details=None, **fields):
    body = {'title': title, 'approach': f'{title} steps. {BODY}', 'scope': 'p18', **fields, **({} if details is None else {'details': details})}
    return ok(active.post(MEMORY, json=body), 201)

def get(active, item):
    return ok(active.get(f"{MEMORY}/{item['id'] if isinstance(item, dict) else item}"))

def patch(active, item, **changes):
    value = ok(active.patch(f"{MEMORY}/{item['id']}", json={'expected_version': item['version'], **changes}))
    assert value['version'] == item['version'] + 1 and value['updated_by'] == 'user', value
    return value

def listed(active, **params):
    return [item['id'] for item in ok(active.get(MEMORY, params=params))['items']]

def heads(agent, **arguments):
    """memory_recall as a search -> headers; §4: a header carries `details` exactly when `detail` was given, and never body text."""
    value = agent.do('memory_recall', **arguments)
    assert set(value) == {'entries', 'semantic'}, value
    for head in value['entries']:
        assert set(head) == HEAD | ({'details'} if 'detail' in arguments else set()), head
        assert BODY not in json.dumps(head, ensure_ascii=False), head
    return value['entries']

def ids(agent, **arguments):
    return [head['id'] for head in heads(agent, **arguments)]

def refused(agent, name, **arguments):
    failed, text = agent.call(name, **arguments)
    assert failed, text
    return text

def topic(agent, **arguments):
    """memory_topic -> {status, topic}; §5: a topic header, plus its version unless the title already existed."""
    value = agent.do('memory_topic', **arguments)
    assert set(value) == {'status', 'topic'} and set(value['topic']) == TOPIC | (set() if value['status'] == 'exists' else {'version'}), value
    return value

def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())

def settle(active, timeout=30.0):
    deadline = time.monotonic() + timeout
    while (value := ok(active.get(RETRIEVAL)))['semantic']['pending']:
        assert time.monotonic() < deadline, value
        time.sleep(.05)
    return value

def semantic_on(active):
    """P11 §3: an OpenAI-compatible embeddings endpoint (FakeAI) on a tested connection as the Semantic search model, every entry indexed."""
    resource = connect(active, 'openai', OA_URL, OPENAI)
    current = ok(active.get(RETRIEVAL))
    ok(active.put(f'{RETRIEVAL}/semantic', json={'expected_version': current['version'], 'embedding': {'resource_id': resource, 'endpoint': 'embeddings'},
                                                  'rerank': None}))
    return settle(active)

@contextmanager
def opened(path):
    """The app on another data directory (an old database, a restored backup)."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    with TestClient(create_app(data_dir=inside(path), require_token=False, enable_new_clients=True), base_url=BASE,
                    raise_server_exceptions=False) as active:
        yield active

def v13(path):
    """fixtures/v13.sql as <path>/state/superme.sqlite, next to the Qdrant folder the semantic layer left; -> the database file."""
    database = inside(path) / 'state/superme.sqlite'
    database.parent.mkdir(parents=True)
    (path / 'memory/qdrant').mkdir(parents=True)
    with closing(sqlite3.connect(database)) as db:
        db.executescript(V13.read_text())
    return database
