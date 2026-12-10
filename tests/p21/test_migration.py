"""§8 schema 18 -> 19 and backups: fixtures/v18.sql (HEAD's own code, see its first line) opened twice keeps its data (the dataset written
as a technique stays a technique and a record of that name lists it as similar, §2), gains three tables and takes records and results; a backup carries rows of the three tables and a
restore brings back the node page, the record page and the log; restoring a schema-18 backup gives what the migration gives. Real SQLite,
in-process app, self-made Library in tmp_path."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import zipfile

from p20b.test_migration import seen

from .conftest import GRAPH, G, files, http_log, inside, ok, opened, quoted, recs, restore, results

V18 = Path(__file__).parent / 'fixtures/v18.sql'
DAPO, MATH17K, PAPER = '17d38de4-ce3d-4b22-a929-a0f3995676b4', 'a43deedf-3cf9-4eac-9a0c-1c1339dfa973', 'd5becc73-1375-437e-9074-242747498d53'
PDF = quoted('Wiki', 'papers/dapo.pdf', 'algorithm, which reaches 50 points on AIME 2024', pages='1')
NEW = ('training_data', 'evaluation', 'result')

def v18(path, lib):
    database = inside(path) / 'state/superme.sqlite'
    database.parent.mkdir(parents=True)
    with closing(sqlite3.connect(database)) as db:
        db.executescript(V18.read_text().replace('@LIB@', os.path.realpath(lib / 'Wiki')))
    return database

def tables(database):
    with closing(sqlite3.connect(database)) as db:
        names = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}

def test_a_schema_18_database_upgrades_to_19_and_backups_carry_records_and_results(sandbox, lib, tmp_path):
    files(lib)
    database, before = v18(sandbox / 'old', lib), set(tables(v18(sandbox / 'reference', lib)))
    for opening in range(2):
        with opened(sandbox / 'old') as active:
            g = G(active)
            if opening == 0:
                assert g.read()['counts'] == {'direction': 1, 'problem': 1, 'technique': 3, 'finding': 0, 'paper': 1, **dict.fromkeys(NEW, 0)}
                assert g.read(node=MATH17K)['node']['type'] == 'technique' and (recs(g.read(node=DAPO)), results(g.read(node=DAPO))) == ([], {})
                near = g.write('record', type='training_data', kind='dataset', name='DAPO-Math-17K', node=DAPO, role='rl', evidence={'paper': PAPER})
                assert near['status'] == 'similar' and [(x['id'], x['type'], bool(x['reason'])) for x in near['similar']] == [(MATH17K, 'technique', True)], near
                mix = g.record('training_data', 'dataset', 'DAPO-Math-17K', DAPO, 'rl', evidence={'paper': PAPER}, allow_similar=True)  # §2 (user 2026-11-17)
                aime = g.record('evaluation', 'benchmark', 'AIME 2024', DAPO, 'evaluated_on', evidence=PDF)
                r = g.result(DAPO, aime, 'avg@32', 50, evidence={'paper': PAPER, **PDF}, setting={'model': 'Qwen2.5-32B'})
            else:
                assert {k: g.read()['counts'][k] for k in NEW} == dict.fromkeys(NEW, 1) and {mix, aime, r} <= {x['item'] for x in g.everything()}
                view = lambda: {'node': ok(active.get(f'{GRAPH}/nodes/{DAPO}')), 'record': ok(active.get(f'{GRAPH}/records/{aime}')), 'log': http_log(active)}  # noqa: E731
                saved, response = view(), active.get('/api/v1/backup')
                assert response.status_code == 200 and active.delete(f'{GRAPH}/nodes/{DAPO}').status_code == 204 and 'not found' in g.missing(record=mix)
    with closing(sqlite3.connect(database)) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (21,) and db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    added = set(tables(database)) - before - {'ui_order', 'wiki_pages', 'wiki_history'}  # v0.30.2's display order is not part of backups; P24's wiki is empty here
    (snapshot := tmp_path / 'snapshot.sqlite').write_bytes(zipfile.ZipFile(io.BytesIO(response.content)).read('graph.sqlite'))  # P26 (supervisor): the graph module's file
    assert len(added) == 3 and all(tables(snapshot)[name] > 0 for name in added), (added, tables(snapshot))
    (archive := tmp_path / 'backup.zip').write_bytes(response.content)
    assert restore(sandbox / 'old', archive) == 0
    with opened(sandbox / 'old') as active:
        assert view() == saved
    v18(sandbox / 'migrated', lib)
    with opened(sandbox / 'migrated') as active:
        expected = seen(active)
    body = v18(sandbox / 'source', lib).read_bytes()
    parts = {'state/superme.sqlite': body, 'resources.html': b'<!doctype html><title>Superme resources</title>'}
    manifest = {'format': 'superme-backup', 'format_version': 1, 'schema_version': 18, 'created_at': '2026-11-17T09:00:00Z',
                'files': [{'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in parts.items()]}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as bundle:
        for name, data in {'manifest.json': json.dumps(manifest).encode(), **parts}.items():
            bundle.writestr(name, data)
    (archive := tmp_path / 'superme-backup-20261117.zip').write_bytes(out.getvalue())
    assert restore(sandbox / 'old', archive) == 0  # over the schema-19 graph with records and results
    with opened(sandbox / 'old') as active:
        assert seen(active) == expected and expected['graph']['']['counts'] == {'direction': 1, 'problem': 1, 'technique': 3, 'finding': 0, 'paper': 1, **dict.fromkeys(NEW, 0)}
