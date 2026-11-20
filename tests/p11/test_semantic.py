"""Contract §3 common rules and the semantic layer, §4 recall: a layer turns on only with a tested endpoint whose format is understood
(otherwise 422 / 502 and nothing changes); entries are embedded in batches of <= 32 in the background; a paraphrase without shared
keywords is found; a failed query embedding gives "semantic": false; rerank reorders and falls back; a new model rebuilds; switching off
and on with the same model reuses the vectors; near-duplicates by cosine come back as similar. Protocol simulation (FakeAI)."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from .conftest import (APIS, BODY, CF_PATH, CF_URL, CLOUDFLARE, LOCAL, LOCAL_URL, MEMORY, OA_URL, ODD, ODD_URL, OPENAI, PARAPHRASE, QDRANT, RANKING, Agent,
                       connect, create, error, explain, get, ok, patch, put_layer, rank, reindex, retrieval, settle, turn_off, turn_on)

DEPLOY = {'title': 'Deploy FastAPI behind nginx', 'approach': f'uvicorn behind an nginx server {BODY}', 'scope': 'superme'}

@pytest.mark.parametrize('layer', ['semantic'])  # P18: the graph layer is gone
def test_a_layer_turns_on_only_with_a_tested_endpoint_it_can_read(start, fake, layer):
    model = 'qwen3'
    with start() as active:
        fresh = retrieval(active)
        assert fresh['endpoints'] == [] and fresh['ranking'] == RANKING and not fresh['semantic']['enabled']
        assert fresh['semantic']['embedding'] is None
        error(reindex(active, layer), 422, 'memory_layer_off')
        error(put_layer(active, layer, (str(uuid4()), model)), 422, 'memory_no_endpoint')  # nothing registered yet
        idle = ok(active.post(APIS, json={'name': 'untested', 'base_url': OA_URL, 'auth': {'type': 'none'}, 'endpoints': OPENAI}), 201)['id']
        odd, cf = connect(active, 'odd', ODD_URL, ODD), connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        before = retrieval(active)
        assert all(set(item) == {'resource_id', 'connection', 'endpoint', 'capability', 'label'} for item in before['endpoints'])
        offered = {(item['resource_id'], item['endpoint']) for item in before['endpoints']}
        assert offered == {(odd, 'unreadable'), (odd, 'no_text'), (cf, 'qwen3'), (cf, 'bge'), (cf, 'llama')}  # tested and switched on only
        error(put_layer(active, layer, (idle, OPENAI[0]['name'])), 422, 'memory_no_endpoint')
        for name in ('unreadable', 'no_text'):
            error(put_layer(active, layer, (odd, name)), 422, 'memory_endpoint_format')
        fake.fail[CF_PATH[layer]] = 500
        code = error(put_layer(active, layer, (cf, model)), 502)
        assert code.startswith('upstream_') or code == 'memory_endpoint_failed', code
        assert retrieval(active) == before  # every refusal left the configuration as it was
        del fake.fail[CF_PATH[layer]]
        value = turn_on(active, layer, (cf, model))
        assert value['semantic']['dimension'] == 384

def test_semantic_search_backfills_in_batches_and_finds_a_paraphrase(start, fake, data_dir):
    with start() as active:
        target = create(active, **QDRANT)
        create(active, **DEPLOY)
        create(active, title='Flaky pytest runs on CI', approach=f'pytest -p no:randomly isolates order-dependent tests {BODY}', scope='superme')
        filler = [create(active, title=f'Filler note {n}', approach=f'Plain filler text number {n}', scope='bulk') for n in range(32)]
        agent = Agent(active)
        assert agent.recall(query=PARAPHRASE) == ([], False)  # keyword search alone shares nothing with it
        oa = connect(active, 'openai', OA_URL, OPENAI)
        seen = len(fake.requests)
        assert turn_on(active, 'semantic', (oa, 'embeddings'))['semantic']['dimension'] == 256
        value = settle(active, semantic=35)
        assert (value['semantic']['indexed'], value['semantic']['failed'], value['semantic']['last_error']) == (35, 0, None)
        batches = [body for body in fake.bodies('/embeddings', seen) if 'Filler note' in json.dumps(body) or QDRANT['title'] in json.dumps(body)]
        assert len(batches) >= 2 and all(isinstance(body['input'], list) and len(body['input']) <= 32 for body in batches)
        assert all((body['model'], body['encoding_format']) == ('fixture-embed', 'float') for body in batches)  # the other sample keys as given
        assert all(text in json.dumps(batches) for text in (QDRANT['title'], 'Filler note 31'))
        ids, semantic = agent.recall(query=PARAPHRASE)
        assert semantic is True and ids[0] == target['id']
        assert agent.recall(query='weekend hiking route') == ([], True)  # off topic: no entry reaches Min similarity 0.35
        rank(active, min_similarity=0.0)
        assert agent.recall(query='weekend hiking route')[0]  # with 0 the semantic lane takes them
        assert target['id'] not in agent.recall(query=PARAPHRASE, scope='bulk')[0]  # the same scope filter on every route
        late = create(active, title='Split the vite css bundle', approach=f'manualChunks per route keeps the frontend fast {BODY}', scope='superme')
        settle(active, semantic=36)
        assert agent.recall(query='react 界面 loading')[0][0] == late['id']  # a new entry is embedded in the background
        patch(active, get(active, target), suppressed=True)
        indexed = settle(active)['semantic']['indexed']
        assert target['id'] not in agent.recall(query=PARAPHRASE)[0]  # disabled entries stay out of the semantic route too
        fake.fail['/embeddings'] = 500
        ids, semantic = agent.recall(query='Filler note')
        assert semantic is False and len(ids) == 5  # the query could not be embedded: keyword search still answers
        del fake.fail['/embeddings']
        assert active.delete(f"{MEMORY}/{filler[0]['id']}", params={'expected_version': 1}).status_code == 204
        assert settle(active)['semantic']['indexed'] == indexed - 1  # deleting an entry deletes its vector
    files = [path for path in (data_dir / 'memory/qdrant').rglob('*') if path.is_file()]
    assert files and not any(BODY.encode() in path.read_bytes() for path in files)  # Qdrant in the data directory, without entry text

def test_rerank_reorders_and_falls_back_and_a_new_embedding_model_rebuilds(start, fake):
    with start() as active:
        target = create(active, **QDRANT)
        bird = create(active, title='Kingfisher mutex guards the cache', approach=f'Take the mutex before writing cache files. {BODY}', scope='superme')
        create(active, **DEPLOY)
        cf, oa = connect(active, 'cloudflare', CF_URL, CLOUDFLARE), connect(active, 'openai', OA_URL, OPENAI)
        agent = Agent(active)
        value = turn_on(active, 'semantic', (cf, 'qwen3'), rerank=(cf, 'bge'))
        assert (value['semantic']['rerank']['resource_id'], value['semantic']['rerank']['endpoint'], value['semantic']['dimension']) == (cf, 'bge', 384)
        settle(active, semantic=3)
        batches = [body for body in fake.bodies('qwen3-embedding-0.6b') if QDRANT['title'] in json.dumps(body)]
        assert batches and all(isinstance(body['text'], list) and len(body['text']) <= 32 for body in batches)
        seen = len(fake.requests)
        ids, semantic = agent.recall(query=PARAPHRASE)
        assert semantic and ids[:2] == [bird['id'], target['id']]  # reranked by score although the reply was unsorted
        [asked] = fake.bodies('bge-reranker-base', seen)
        assert asked['query'] == PARAPHRASE and 2 <= len(asked['contexts']) <= 20 and all(set(item) == {'text'} for item in asked['contexts'])
        semantic, reranked, order, lanes = explain(active, query=PARAPHRASE)  # §4 debugging: per-lane ranks and scores
        assert (semantic, reranked, order[:2]) == (True, True, [bird['id'], target['id']]) and lanes[target['id']]['keyword'] is None
        assert (lanes[target['id']]['semantic']['rank'], lanes[bird['id']]['semantic']['rank'], lanes[bird['id']]['rerank']) == (1, 2, 7.5)
        assert lanes[target['id']]['semantic']['similarity'] > lanes[bird['id']]['semantic']['similarity'] >= 0.35
        fake.fail['bge-reranker-base'] = 500
        assert agent.recall(query=PARAPHRASE)[0][:2] == [target['id'], bird['id']]  # rerank failed: fusion order
        del fake.fail['bge-reranker-base']
        seen = len(fake.requests)
        value = turn_on(active, 'semantic', (oa, 'embeddings'))  # another embedding model: the layer is rebuilt
        assert value['semantic']['dimension'] == 256 and value['semantic']['rerank'] is None
        assert settle(active, semantic=3)['semantic']['indexed'] == 3
        rebuilt = json.dumps(fake.bodies('/embeddings', seen))
        assert all(item['title'] in rebuilt for item in (target, bird)) and not fake.bodies('qwen3-embedding-0.6b', seen)
        ids, semantic = agent.recall(query=PARAPHRASE)
        assert semantic and ids[:2] == [target['id'], bird['id']]

@pytest.mark.parametrize('embedding, rerank', [('ollama', 'documents'), ('vllm', 'texts'), ('items', 'documents')])
def test_local_servers_formats_work_and_an_unreadable_rerank_is_refused(start, fake, embedding, rerank):
    """v0.30.3 (user 2026-11-20): no provider's format is assumed. Ollama and vLLM embeddings, llama.cpp's bare list of
    {index, embedding}, and the documents (llama.cpp, vLLM, SGLang, OpenRouter) and texts (llama.cpp, SGLang) reranks work like
    Cloudflare's; documents a reply leaves out (top_n) keep their fused order after the scored ones; a rerank whose reply holds
    no readable score is refused when the layer is turned on."""
    with start() as active:
        target = create(active, **QDRANT)
        bird = create(active, title='Kingfisher mutex guards the cache', approach=f'Take the mutex before writing cache files. {BODY}', scope='superme')
        local = connect(active, 'local', LOCAL_URL, LOCAL)
        error(put_layer(active, 'semantic', (local, embedding), rerank=(local, 'blank')), 422, 'memory_endpoint_format')
        assert turn_on(active, 'semantic', (local, embedding), rerank=(local, rerank))['semantic']['dimension'] == 256
        settle(active, semantic=2)
        seen = len(fake.requests)
        ids, semantic = Agent(active).recall(query=PARAPHRASE)
        assert semantic and ids[:2] == [bird['id'], target['id']]  # bird scored, target left out by top_n or scored lower
        [asked] = fake.bodies('rerank', seen)
        documents = asked['documents' if rerank == 'documents' else 'texts']
        assert asked['query'] == PARAPHRASE and len(documents) == 2 and all(isinstance(item, str) for item in documents)

def test_near_duplicates_by_cosine_are_similar_and_off_then_on_reuses_vectors(start, fake):
    with start() as active:
        target = create(active, **QDRANT)
        oa = connect(active, 'openai', OA_URL, OPENAI)
        agent = Agent(active)
        turn_on(active, 'semantic', (oa, 'embeddings'))
        settle(active, semantic=1)
        twin = {'title': 'Vector database 锁 between concurrent workers', 'approach': f'A single worker may open the embedding store at once. {BODY}', 'scope': 'superme'}
        similar = agent.do('memory_remember', **twin)  # no title word in common: only the cosine can find it
        assert similar['status'] == 'similar' and [head['id'] for head in similar['similar']] == [target['id']]
        turn_off(active, 'semantic')
        assert agent.recall(query=PARAPHRASE) == ([], False)
        seen = len(fake.requests)
        value = turn_on(active, 'semantic', (oa, 'embeddings'))  # the same model again: the kept vectors serve at once
        assert (value['semantic']['indexed'], value['semantic']['pending']) == (1, 0)
        assert agent.recall(query=PARAPHRASE) == ([target['id']], True)
        assert len(fake.bodies('/embeddings', seen)) <= 2 and QDRANT['title'] not in json.dumps(fake.bodies('/embeddings', seen))
        made = agent.do('memory_remember', **twin, allow_similar=True)
        assert made['status'] == 'created' and settle(active, semantic=2)['semantic']['indexed'] == 2
