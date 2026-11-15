"""Contract §6 (migration 14 removes the graph layer and keeps entries, history and the semantic settings; graph interfaces are gone) and
§2 / P9 (backups hold topics and details; an old backup is restored and migrated; the restore summary counts memory topics).
fixtures/v13.sql is a schema-13 database composed from HEAD's table definitions (see its first lines); real SQLite, in-process app."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import re
import sqlite3
import zipfile

from .conftest import (MEMORY, RETRIEVAL, TOPICS, Agent, create, error, get, identifier, ids, listed, ok, opened, patch, restore, shape, topic,
                       v13, version)

A, B, C = (f'a1300000-0000-4000-8000-00000000000{x}' for x in 'abc')
R = 'f1300000-0000-4000-8000-0000000000f1'
RANKING = {'keyword_weight': 0.9, 'semantic_weight': 0.5, 'min_similarity': 0.2, 'duplicate_threshold': 0.6, 'recency_weight': 0.25, 'half_life_days': 60,
           'top_k': 7}  # the fixture's values without graph_weight, max_depth and entity_threshold
GRAPH = {'graph_weight': 0.4, 'max_depth': 1, 'entity_threshold': 0.8}

def test_a_schema_13_database_with_a_knowledge_graph_upgrades_to_14(sandbox):
    path = sandbox / 'old'
    database, expected = v13(path), dict(RANKING)
    for opening in range(2):
        with opened(path) as active:
            assert listed(active) == [A] and listed(active, superseded='true') == [B] and listed(active, suppressed='true') == [C]
            kept = get(active, A)
            assert (kept['title'], kept['version'], kept['use_count'], kept['updated_by'], kept['source_client']) == (
                'Quillmesh local mode needs close', 2, 3, 'claude-code', 'codex')
            assert (kept['details'], kept['topics']) == ([], []) and 'entities' not in kept and 'relationships' not in kept
            assert get(active, B)['superseded_by'] == A and get(active, B)['superseded_reason'] == 'Merged into the close() entry'
            [past] = ok(active.get(f'{MEMORY}/{A}/history'))['items']
            assert (past['version'], past['changed_by'], past['entry']['title'], past['entry']['approach']) == (1, 'codex', 'Quillmesh local mode', 'Close it first.')
            value = ok(active.get(RETRIEVAL))
            assert set(value) == {'version', 'endpoints', 'keyword', 'semantic', 'ranking'} and value['ranking'] == expected, value
            semantic = value['semantic']
            assert (semantic['enabled'], semantic['embedding']['resource_id'], semantic['embedding']['endpoint'], semantic['dimension']) == (False, R, 'qwen3', 384)
            for method, url in (('PUT', 'graph'), ('DELETE', 'graph'), ('POST', 'graph/reindex')):  # the P11 graph interface
                sent = {'expected_version': value['version']}
                assert active.request(method, f'{RETRIEVAL}/{url}', params=sent, json=sent).status_code == 404, (method, url)
            items = ok(active.post(f'{RETRIEVAL}/explain', json={'query': 'quillmesh'}))['items']
            assert [item['id'] for item in items] == [A] and 'graph' not in items[0]
            agent = Agent(active)
            assert ids(agent, query='quillmesh') == [A] and ids(agent, scope='qdrant', include_superseded=True) == [B, A]
            assert agent.do('memory_recall') == {'topics': [], 'unfiled': 1}
            if opening == 0:
                error(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': value['version'], **RANKING, **GRAPH}), 422)
                error(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': value['version'], **RANKING, 'max_depth': 2}), 422)
                changed = ok(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': value['version'], **RANKING, 'top_k': 6}))
                expected['top_k'] = 6
                assert changed['ranking'] == expected  # the seven remaining fields save
    with closing(sqlite3.connect(database)) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (17,) and db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert not tables & {'memory_entities', 'memory_mentions', 'memory_relationships'}, tables
        assert db.execute('SELECT entry_id, layer FROM memory_index_state').fetchall() == [(A, 'semantic')]  # graph rows gone, the vector state kept
        (config,) = db.execute('SELECT config FROM memory_retrieval').fetchone()
        assert not re.search('graph|max_depth|entity_threshold', config), config

def test_backups_keep_topics_and_details_and_an_old_backup_is_restored_and_migrated(start, data_dir, sandbox, tmp_path, capsys):
    with start() as active:
        agent = Agent(active)
        item = create(active, 'Backup keeps details and topics', [version('torch', '2.1'), identifier('arXiv:2401.00001')])
        key = topic(agent, title='Backups', description='What a backup holds.', summary=f"Typed details ({item['id']}).", add=[item['id']])['topic']['id']
        topic(agent, title='Second', description='Another topic.', add=[item['id']])
        response = active.get('/api/v1/backup')
        assert response.status_code == 200, response.text
        patch(active, get(active, item), details=[])
        assert active.delete(f'{TOPICS}/{key}', params={'expected_version': 1}).status_code == 204
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(response.content)
    capsys.readouterr()
    assert restore(data_dir, archive) == 0
    printed = capsys.readouterr().out
    assert re.search(r'(?i)memory topics\D{0,12}\b2\b|\b2\b\D{0,12}memory topics', printed) and 'entit' not in printed.lower(), printed
    with start() as again:
        assert shape(get(again, item)['details']) == [('version', 'torch', '2.1', None, None), ('identifier', '', 'arXiv:2401.00001', None, None)]
        page = Agent(again).do('memory_recall', topic=key)
        assert page['summary'] == f"Typed details ({item['id']})." and [row['id'] for row in page['entries']] == [item['id']]
    old = (sandbox / 'v13-source')
    sqlite_bytes = v13(old).read_bytes()
    manifest = {'format': 'superme-backup', 'format_version': 1, 'schema_version': 13, 'created_at': '2026-11-11T09:00:00Z',
                'files': [{'path': 'state/superme.sqlite', 'size': len(sqlite_bytes), 'sha256': hashlib.sha256(sqlite_bytes).hexdigest()}]}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as bundle:
        bundle.writestr('manifest.json', json.dumps(manifest))
        bundle.writestr('state/superme.sqlite', sqlite_bytes)
    (tmp_path / 'v13.zip').write_bytes(out.getvalue())
    target = sandbox / 'restored'
    target.mkdir()
    assert restore(target, tmp_path / 'v13.zip') == 0
    printed = capsys.readouterr().out
    assert 'entit' not in printed.lower(), printed
    with opened(target) as active:
        assert listed(active) == [A] and set(ok(active.get(RETRIEVAL))) == {'version', 'endpoints', 'keyword', 'semantic', 'ranking'}
        assert ok(active.get(TOPICS)) == {'items': [], 'unfiled': 1}
