"""§2 migration 17 → 18 and §3 old data: fixtures/v17.sql (HEAD's own code) opened twice turns its superseded entries into disabled ones,
drops the three columns and keeps every entry; its unsourced graph items stay with source none, and deleting a paper takes only what cited
it. A schema-17 backup ZIP restored over another memory gives what the migration gives. Real SQLite, in-process app."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import sqlite3
import zipfile

from .conftest import GRAPH, MEMORY, TOPICS, Agent, Graph, bare, items, ok, opened, restore, v17

A, B, C, D = ('db89affc-2917-4c18-8f02-cc0003d36c82', 'e76a8094-88ef-4086-abbd-05326fb43992', 'd898d1d9-6132-49a8-b698-fe0b33ba9b90',
              'e18e73f9-ce13-4917-8fff-fac2ecbf30a6')  # kept, superseded by A, disabled, pinned and superseded
PAPER, PROBLEM, LENGTH = '9a5fc0ed-83ee-4572-9c08-14497cb7dbd5', 'd778b45d-bfe9-4db0-941d-7a55f0a136f9', 'f54c62ad-fd96-4c34-931d-df2a31a00be6'
SOLVES, REVEALS = 'fbf97fa9-f1dd-46a1-aa54-c658f768ffc3', 'b2f81951-7b9d-4952-bba4-c745a362750d'  # unsourced at schema 17
COUNTS = {'direction': 1, 'problem': 2, 'technique': 1, 'finding': 1, 'paper': 1, 'training_data': 0, 'evaluation': 0, 'result': 0}  # P21

def listed(active, **params):
    return [bare(item)['id'] for item in ok(active.get(MEMORY, params=params))['items']]

def seen(active):
    """Memory and graph as the user sees them: entries in both lists with history, topics, the graph overview, lists, pages and log."""
    graph = {path: ok(active.get(f'{GRAPH}{path}')) for path in ('', '/nodes', '/log')}  # P20c: no paper page; PAPER is in its node's details
    nodes = [node['id'] for group in graph['/nodes'].values() for node in group['items']]
    return {'entries': {i: (ok(active.get(f'{MEMORY}/{i}')), ok(active.get(f'{MEMORY}/{i}/history'))) for i in listed(active) + listed(active, suppressed='true')},
            'topics': ok(active.get(TOPICS)), 'graph': graph, 'nodes': {n: ok(active.get(f'{GRAPH}/nodes/{n}')) for n in nodes}}

def test_a_schema_17_database_turns_superseded_into_disabled_and_keeps_its_unsourced_graph(sandbox):
    path = sandbox / 'old'
    database = v17(path)
    for opening in range(2):
        with opened(path) as active:
            assert listed(active) == [A] and sorted(listed(active, suppressed='true')) == sorted([B, C, D])
            full = {i: bare(ok(active.get(f'{MEMORY}/{i}'))) for i in (A, B, C, D)}
            assert [(full[i]['suppressed'], full[i]['pinned']) for i in (A, B, C, D)] == [(False, False), (True, False), (True, False), (True, True)]
            assert (full[A]['version'], full[A]['updated_by'], full[A]['verified'], full[A]['details'][0]['version']) == (1 + opening, 'codex' if opening == 0 else 'claude-code', True, '1.4.0')
            assert (full[C]['version'], full[C]['updated_by']) == (2, 'user') and listed(active, q='quillmesh') == [A]
            past = ok(active.get(f'{MEMORY}/{B}/history'))['items'][0]  # supervisor (review pre-pass): the superseded version stays in the history
            assert (past['entry']['superseded'], past['entry']['superseded_by'], bool(past['entry']['superseded_reason']), full[B]['updated_by']) == (True, A, True, 'superme')
            g, agent = Graph(active), Agent(active, 'claude-code')
            [topic] = ok(active.get(TOPICS))['items']
            assert A in [bare(row)['id'] for row in ok(active.get(f"{TOPICS}/{topic['id']}"))['entries'] + agent.do('memory_recall', topic=topic['id'])['entries']]
            overview = g.read()  # §3: no unsourced count
            assert set(overview) == {'directions', 'counts'} and overview['counts'] == (COUNTS if opening == 0 else {**COUNTS, 'problem': 1, 'paper': 0})
            page = g.read(node=PROBLEM)
            assert page['node']['source'] == 'none' and {r['id']: r['source_status'] for r in items(page['incoming'])} == {SOLVES: 'none', REVEALS: 'none'}
            if opening == 0:  # the old data takes new writes; deleting the paper takes only the problem it sourced
                assert agent.do('memory_update', id=A, version=1, outcome='No lock errors after close().')['entry']['version'] == 2
                assert g.write('delete', kind='paper', id=PAPER)['status'] == 'deleted' and 'not found' in g.missing(node=LENGTH)
    with closing(sqlite3.connect(database)) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (19,) and db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert not {'superseded', 'superseded_reason', 'superseded_by'} & {row[1] for row in db.execute('PRAGMA table_info(memory_entries)')}
        assert db.execute('SELECT COUNT(*) FROM memory_entries').fetchone() == (4,)

def test_restoring_a_schema_17_backup_gives_what_the_migration_gives(sandbox, tmp_path):
    v17(sandbox / 'migrated')
    with opened(sandbox / 'migrated') as active:
        expected = seen(active)
    data = v17(sandbox / 'source').read_bytes()
    files = {'state/superme.sqlite': data, 'resources.html': b'<!doctype html><title>Superme resources</title>'}
    manifest = {'format': 'superme-backup', 'format_version': 1, 'schema_version': 17, 'created_at': '2026-11-15T09:00:00Z',
                'files': [{'path': name, 'size': len(body), 'sha256': hashlib.sha256(body).hexdigest()} for name, body in files.items()]}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as bundle:
        for name, body in {'manifest.json': json.dumps(manifest).encode(), **files}.items():
            bundle.writestr(name, body)
    (archive := tmp_path / 'superme-backup-20261115.zip').write_bytes(out.getvalue())
    with opened(sandbox / 'current') as active:  # the memory and graph the restore replaces
        ok(active.post(MEMORY, json={'title': 'Current entry', 'approach': 'Written after the backup.', 'scope': 'p20b'}), 201)
        Graph(active).node('direction', 'Current direction')
    assert restore(sandbox / 'current', archive) == 0
    with opened(sandbox / 'current') as active:
        assert seen(active) == expected and B in expected['entries'] and expected['entries'][B][0]['suppressed'] is True
