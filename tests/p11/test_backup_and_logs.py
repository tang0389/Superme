"""Contract §6 backup and restore (SQLite with entries, history, retrieval settings and, since P18, topics instead of graph results; no
Qdrant; vectors rebuilt by the indexing task; the summary counts memory topics) and §4 / CORE_SCOPE §4 privacy: logs carry no memory
text or query, and the endpoint secret never reaches a response or a log while the gateway injects it on every call. Protocol
simulation (FakeAI)."""
from __future__ import annotations

import json
import re
import zipfile

from .conftest import (APIS, BODY, CF_URL, CLOUDFLARE, MEMORY, PARAPHRASE, QDRANT, RETRIEVAL, SECRET, UPSTREAM, Agent, connect, create, error,
                       history, listed, logs, ok, put_layer, reindex, restore, settle, turn_on)

KEPT = [{'title': 'kgone Zephyrine formats notebooks', 'approach': f'Zephyrine calls Quokkalib to parse cells. {BODY}', 'scope': 'graph'},
        {'title': 'kgthree Marblestack ships inside Fennelworks', 'approach': f'Upgrade both together. {BODY}', 'scope': 'graph'}]

def test_backup_has_no_vectors_and_restore_reembeds_while_topics_and_history_come_back(start, fake, data_dir, tmp_path, capsys):
    with start() as active:  # P18: a topic over two of the three entries replaces the graph results (the counts differ)
        made = [create(active, **fields) for fields in KEPT]
        target = create(active, **QDRANT)
        Agent(active).do('memory_update', id=target['id'], outcome=f'A second opener fails at once. {BODY}')
        topic = Agent(active).do('memory_topic', title='Notebook tooling', description='Formatters and their libraries.',
                                 add=[item['id'] for item in made])['topic']
        cf = connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        turn_on(active, 'semantic', (cf, 'qwen3'))
        before = settle(active, semantic=3)
        assert before['semantic']['indexed'] == 3
        past = history(active, target)
        response = active.get('/api/v1/backup')
        assert response.status_code == 200, response.text
        later = create(active, title='Added after the backup', approach=f'later {BODY}')
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(response.content)
    with zipfile.ZipFile(archive) as bundle:
        assert not any('qdrant' in name for name in bundle.namelist()), bundle.namelist()
    capsys.readouterr()
    assert restore(data_dir, archive) == 0
    printed = capsys.readouterr().out
    assert re.search(r'(?i)\b1\b[^\d,]{0,12}topic', printed) and 'entit' not in printed.lower(), printed  # P18: counts topics
    seen = len(fake.requests)
    with start() as again:
        value = settle(again, semantic=3)
        assert (value['semantic']['enabled'], value['semantic']['indexed']) == (True, 3)
        sent = json.dumps(fake.bodies('qwen3-embedding-0.6b', seen))
        assert all(item['title'] in sent for item in (*made, target))  # every entry was embedded again
        index = Agent(again).do('memory_recall')  # P18: the topic came back with SQLite
        assert [(item['id'], item['entries']) for item in index['topics']] == [(topic['id'], 2)] and index['unfiled'] == 1
        assert history(again, target) == past and later['id'] not in listed(again)
        ids, semantic = Agent(again).recall(query=PARAPHRASE)
        assert semantic and ids[0] == target['id']

def test_logs_and_responses_carry_no_memory_text_query_or_endpoint_secret(start, fake, data_dir):
    with start() as active:
        cf = connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        item = create(active, title='logmark LOG_TITLE_SENTINEL_P11 qdrant lock', approach=f'approach {BODY}', outcome=f'outcome {BODY}',
                      scope='LOG_SCOPE_P11', tags=['LOG_TAG_P11'])
        turn_on(active, 'semantic', (cf, 'qwen3'), rerank=(cf, 'bge'))
        settle(active, semantic=1)
        agent = Agent(active)
        assert agent.recall(query='LOG_QUERY_SENTINEL_P11 vector')[1] is True
        agent.do('memory_recall', id=item['id'])
        agent.do('memory_update', id=item['id'], outcome=f'changed {BODY}')
        settle(active, semantic=1)
        ok(reindex(active, 'semantic'))
        settle(active, semantic=1)
        fake.fail['qwen3-embedding-0.6b'] = 503
        assert agent.recall(query='LOG_QUERY_SENTINEL_P11 again')[1] is False
        error(put_layer(active, 'semantic', (cf, 'qwen3')), 502)
        texts = [active.get(path).text for path in (APIS, RETRIEVAL, MEMORY, f"{MEMORY}/{item['id']}", f"{MEMORY}/{item['id']}/history")]
    assert not any(SECRET in text or UPSTREAM in text for text in texts)
    assert {request['auth'] for request in fake.requests} == {f'Bearer {SECRET}'}  # injected by the gateway on every call
    written = logs(data_dir)
    for marker in (BODY, 'LOG_TITLE_SENTINEL_P11', 'LOG_SCOPE_P11', 'LOG_TAG_P11', 'LOG_QUERY_SENTINEL_P11', SECRET, UPSTREAM):
        assert marker.encode() not in written, marker
    assert b'"memory_index"' in written  # contract §4: the indexing task logs layer, count, duration and status
