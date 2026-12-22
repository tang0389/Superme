"""Contract §1 / §2 (migration 16 → 17, the graph tables and the log join the P18d backup): fixtures/v16.sql is a database made by HEAD's
own code (see its first line); opened twice, it keeps its memory, topic and folder (with its hidden path), starts an empty graph and takes
graph writes. A backup holds the six graph tables; restoring it brings back the graph and its log exactly. Real SQLite, in-process app."""
from __future__ import annotations

from contextlib import closing, contextmanager
import io
import os
from pathlib import Path
import sqlite3
import zipfile

from superme.core.credentials import MemoryKeyring

from .conftest import BASE, FOLDERS, GRAPH, Graph, inside, ok, quoted, restore, where

V16 = Path(__file__).parent / 'fixtures/v16.sql'
SIX = {'graph_nodes', 'graph_papers', 'graph_identifiers', 'graph_relations', 'graph_attachments', 'graph_log'}  # status file, Design
CLIP = 'the policy does not collapse into low entropy, which keeps exploration alive'
EMPTY = {'directions': [], 'counts': dict.fromkeys(('direction', 'problem', 'technique', 'finding', 'paper', 'training_data', 'evaluation', 'result'), 0)}  # P20b: no unsourced count  # P21

@contextmanager
def opened(data_dir):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    app = create_app(data_dir=inside(data_dir), require_token=False, enable_new_clients=True, keyring=MemoryKeyring())
    with TestClient(app, base_url=BASE, raise_server_exceptions=False) as active:
        yield active

def test_a_schema_16_database_upgrades_to_17_keeps_its_data_and_takes_graph_writes(data_dir, lib):
    database = inside(data_dir) / 'state/superme.sqlite'
    database.parent.mkdir(parents=True)
    with closing(sqlite3.connect(database)) as db:
        db.executescript(V16.read_text().replace('@LIB@', os.path.realpath(lib / 'Wiki')))
    for opening in range(2):
        with opened(data_dir) as active:
            [entry] = ok(active.get('/api/v1/memory/entries'))['items']
            details = ok(active.get(f"/api/v1/memory/entries/{entry['id']}"))['details']
            assert entry['title'] == 'Quillmesh local mode needs close' and [(d['subject'], d['version']) for d in details] == [('quillmesh', '1.4.0')]
            assert [t['title'] for t in ok(active.get('/api/v1/memory/topics'))['items']] == ['Local stores']
            [folder] = ok(active.get(FOLDERS))['items']
            assert (folder['name'], folder['excluded'], folder['path']) == ('Docs', ['private'], os.path.realpath(lib / 'Wiki')), folder
            g = Graph(active)
            if opening == 0:
                assert g.read() == EMPTY and g.log() == {'items': [], 'next': None} and ok(active.get(GRAPH)) == EMPTY
                t, p = g.node('technique', 'DAPO'), g.node('problem', 'Entropy collapse', evidence=quoted('Docs', 'rl/dapo.md', CLIP, anchor='Clip-Higher'))  # P20b
                g.relate(t, 'solves', p, evidence=quoted('Docs', 'rl/dapo.md', CLIP, anchor='Clip-Higher'))
                assert 'not found' in g.refused('node', type='problem', name='Entropy drops early',
                                                evidence=quoted('Docs', 'private/notes.md', 'Policy entropy drops sharply', anchor='Entropy'))
            else:
                assert [(x['op'], x['kind']) for x in g.everything()] == [('create', 'relation'), ('create', 'node'), ('create', 'node')]
                assert g.read()['counts'] == {**EMPTY['counts'], 'technique': 1, 'problem': 1}
    with closing(sqlite3.connect(database)) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (22,) and db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert SIX <= {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

def test_a_backup_holds_the_graph_and_its_log_and_restoring_it_brings_both_back(data_dir, lib, tmp_path):
    with opened(data_dir) as active:
        ok(active.post(FOLDERS, json={'path': str(lib / 'Wiki'), 'name': 'Wiki', 'description': 'Wiki notes'}), 201)
        g = Graph(active)
        t, p = g.node('technique', 'Decoupled Clip and Dynamic Sampling', aliases=['DAPO']), g.node('problem', 'Entropy collapse')
        g.relate(t, 'solves', p, evidence=quoted('Wiki', 'rl/dapo.md', CLIP, anchor='Clip-Higher'))
        pa = g.made('paper', title='DAPO', identifiers=[{'type': 'arxiv', 'value': '2503.14476'}], locations=[where('Wiki', 'papers/dapo.pdf')])
        g.made('attach', paper=pa, node=t, role='proposes')
        view = lambda: {'overview': g.read(), 'node': g.read(node=t), 'paper': g.read(paper=pa), 'log': g.everything()}  # noqa: E731
        saved = view()
        response = active.get('/api/v1/backup')
        assert response.status_code == 200, response.text
        assert active.delete(f'{GRAPH}/nodes/{t}').status_code == 204 and g.write('delete', kind='paper', id=pa)['status'] == 'deleted'
    archive = inside(tmp_path) / 'backup.zip'
    archive.write_bytes(response.content)
    snapshot = tmp_path / 'snapshot.sqlite'
    snapshot.write_bytes(zipfile.ZipFile(io.BytesIO(response.content)).read('graph.sqlite'))  # P26 (supervisor): the graph module's file
    with closing(sqlite3.connect(snapshot)) as db:
        assert {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] > 0 for name in SIX} == dict.fromkeys(SIX, True)
    assert restore(data_dir, archive) == 0
    with opened(data_dir) as active:
        g = Graph(active)
        assert view() == saved and g.write('paper', title='Other', identifiers=[{'type': 'arxiv', 'value': '2503.14476v2'}])['status'] == 'exists'
