"""Fixtures: in-process create_app(..., require_token=False) over TestClient with the project MemoryKeyring and
an httpx2 MockTransport, so every API-gateway call lands in FakeAI, a protocol simulation of Cloudflare Workers AI (qwen3 embedding,
bge rerank, text generation) and an OpenAI-compatible API (embeddings, chat completions): deterministic, never a real provider, never
the network, never the Keychain. The MCP gateway is the real /mcp route (style). Every path, Qdrant included, stays in the basetemp."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import UUID, uuid4

import httpx2
import pytest

from superme.core.credentials import MemoryKeyring

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8766'
MEMORY, RETRIEVAL, APIS = '/api/v1/memory/entries', '/api/v1/memory/retrieval', '/api/v1/api/connections'
SECRET = 'sk-P11-ENDPOINT-SECRET-3b7e0c'
BODY = 'P11_MEMORY_BODY_SENTINEL_c41d'  # only inside approach / outcome text
UPSTREAM = 'UPSTREAM_BODY_SENTINEL_P11'
HEADER = {'id', 'title', 'scope', 'verified', 'tags', 'pinned', 'updated_at', 'version', 'source_client', 'updated_by'}  # addendum: provenance; no superseded
FIELDS = {'id', 'title', 'approach', 'outcome', 'scope', 'verified', 'tags', 'source_client', 'pinned', 'suppressed', 'content_hash', 'version',
          'created_at', 'updated_at', 'updated_by', 'use_count', 'last_used_at', 'details'}  # details; no superseded
SNAPSHOT = {'title', 'approach', 'outcome', 'scope', 'tags', 'verified', 'pinned', 'suppressed', 'details'}  # no superseded # history snapshots keep the details
RANKING = {'keyword_weight': 1.0, 'semantic_weight': 0.6, 'min_similarity': 0.1, 'duplicate_threshold': 0.57, 'recency_weight': 0.3,
           'half_life_days': 90, 'top_k': 5}  # graph_weight, max_depth and entity_threshold went with the graph layer

def endpoint(name, path, capability, sample):
    return {'name': name, 'method': 'POST', 'path': path, 'description': '', 'capability': capability, 'input_schema': None, 'sample': sample, 'enabled': True}

CF_URL, OA_URL, ODD_URL = 'https://cf.fixture.invalid/client/v4/accounts/p11/ai/run', 'https://oa.fixture.invalid/v1', 'https://odd.fixture.invalid'
CLOUDFLARE = [endpoint('qwen3', '/@cf/qwen/qwen3-embedding-0.6b', 'embed', {'text': ['hello']}),
              endpoint('bge', '/@cf/baai/bge-reranker-base', 'rerank', {'query': 'q', 'contexts': [{'text': 'a'}, {'text': 'b'}]}),
              endpoint('llama', '/@cf/meta/llama-3.1-8b-instruct', 'generate',
                       {'messages': [{'role': 'user', 'content': 'hi'}], 'max_tokens': 512, 'response_format': {'type': 'json_object'}})]
OPENAI = [endpoint('embeddings', '/embeddings', 'embed', {'model': 'fixture-embed', 'input': 'hello', 'encoding_format': 'float'}),
          endpoint('chat', '/chat/completions', 'generate', {'model': 'fixture-chat', 'messages': [{'role': 'user', 'content': 'hi'}], 'temperature': 0})]
ODD = [endpoint('unreadable', '/odd', 'embed', {'input': 'hello', 'messages': [{'role': 'user', 'content': 'hi'}]}),  # answers an unknown shape
       endpoint('no_text', '/odd', 'generate', {'prompt': 'hello'})]  # sample has neither text / input nor messages
CF_PATH = {'semantic': 'qwen3-embedding-0.6b'}
# Local servers' formats — Ollama /api/embed, vLLM /v2/embed, llama.cpp's bare list of {index, embedding}, the documents /
# results rerank of llama.cpp, vLLM, SGLang and OpenRouter, the texts / bare-list rerank of llama.cpp and SGLang — plus a rerank
# whose reply holds no readable score.
LOCAL_URL = 'http://127.0.0.1:1234'
LOCAL = [endpoint('ollama', '/api/embed', 'embed', {'model': 'bge-m3', 'input': 'hello'}),
         endpoint('vllm', '/v2/embed', 'embed', {'model': 'bge-m3', 'texts': ['hello']}),
         endpoint('items', '/llama/embedding', 'embed', {'input': 'hello'}),
         endpoint('documents', '/v1/rerank', 'rerank', {'model': 'bge-reranker-v2-m3', 'query': 'q', 'documents': ['a', 'b'], 'top_n': 1}),
         endpoint('texts', '/rerank', 'rerank', {'query': 'q', 'texts': ['a', 'b']}),
         endpoint('blank', '/v1/blank', 'rerank', {'query': 'q', 'documents': ['a']})]

# Fixed concept vocabulary: a paraphrase sharing no keyword with an entry but the same concepts lands next to it (cosine 0.99);
# 256 / 384 dimensions keep the hashed traces of unrelated texts apart (off-topic cosine <= 0.03).
CONCEPTS = (('qdrant', 'vector', 'vectors', 'embedding', 'embeddings', '向量'), ('lock', 'locks', 'mutex', 'process', 'concurrent', 'workers', '锁', '并发'),
            ('deploy', 'uvicorn', 'nginx', 'server', '部署'), ('pytest', 'flaky', 'tests', '测试'), ('react', 'vite', 'css', 'frontend', '界面'))
QDRANT = {'title': 'QdrantClient path mode holds a file lock', 'approach': f'Only one process may open the qdrant directory; close() releases the lock. {BODY}',
          'outcome': f'A second opener fails fast. {BODY}', 'scope': 'superme', 'tags': ['qdrant']}
PARAPHRASE = 'vector database 锁 shared by concurrent workers'  # no keyword in common with QDRANT

def vector(text, size):
    lowered = text.lower()
    tokens = re.findall(r'[a-z0-9]+|[^\x00-\x7f]', lowered)
    values = [1.0 if any(word in tokens if word.isascii() else word in lowered for word in group) else 0.0 for group in CONCEPTS]
    values += [0.0] * (size - len(values))
    for token in tokens:  # a faint hashed trace of every token, so no text is a zero vector
        values[len(CONCEPTS) + int(hashlib.sha256(token.encode()).hexdigest(), 16) % (size - len(CONCEPTS))] += 0.02
    return values

def prompt(body):
    messages = body.get('messages') if isinstance(body, dict) else None
    return '\n'.join(item['content'] if isinstance(item.get('content'), str) else json.dumps(item.get('content'), ensure_ascii=False)
                     for item in messages or [] if isinstance(item, dict))

class FakeAI:
    """httpx2 MockTransport handler. `fail` maps a path suffix to an HTTP status; `extract` maps a marker found in a generation prompt to
    the extraction object (or a raw reply text); anything else gets an empty extraction. Records every request with its Authorization."""
    def __init__(self):
        self.requests, self.fail, self.extract, self.refuse = [], {}, {}, None  # refuse: a text the embedding models answer with 400

    def bodies(self, suffix, since=0):
        return [item['body'] for item in self.requests[since:] if item['path'].endswith(suffix)]

    def prompts(self, suffix, since=0):
        return [prompt(body) for body in self.bodies(suffix, since)]

    def reply(self, body, wrapped):
        text = prompt(body)
        for marker, answer in self.extract.items():
            if marker in text:
                return answer if isinstance(answer, str) else ('Extraction:\n```json\n' + json.dumps(answer) + '\n```' if wrapped else json.dumps(answer))
        return json.dumps({'entities': [], 'relationships': []})

    def __call__(self, request):
        path = request.url.path
        try:
            body = json.loads(request.content or b'{}')
        except ValueError:
            body = None
        self.requests.append({'path': path, 'body': body, 'auth': request.headers.get('authorization')})
        for suffix, status in self.fail.items():
            if path.endswith(suffix):
                return httpx2.Response(status, json={'error': UPSTREAM})
        if self.refuse is not None and self.refuse in json.dumps(body, ensure_ascii=False):
            return httpx2.Response(400, json={'error': UPSTREAM})
        body = body if isinstance(body, dict) else {}
        def texts(key):
            value = body.get(key, '')
            return [str(item) for item in value] if isinstance(value, list) else [str(value)]
        if path.endswith('qwen3-embedding-0.6b'):
            data = [vector(text, 384) for text in texts('text')]
            return httpx2.Response(200, json={'result': {'shape': [len(data), 384], 'data': data}, 'success': True, 'errors': [], 'messages': []})
        if path.endswith('/embeddings'):  # data in reverse order: a reader has to go by index
            data = [{'object': 'embedding', 'index': index, 'embedding': vector(text, 256)} for index, text in enumerate(texts('input'))]
            return httpx2.Response(200, json={'object': 'list', 'data': data[::-1], 'model': body.get('model'), 'usage': {'prompt_tokens': 1, 'total_tokens': 1}})
        if path.endswith('/api/embed'):  # Ollama: a list of vectors under embeddings
            return httpx2.Response(200, json={'model': body.get('model'), 'embeddings': [vector(text, 256) for text in texts('input')]})
        if path.endswith('/v2/embed'):  # vLLM: embeddings.float
            return httpx2.Response(200, json={'embeddings': {'float': [vector(text, 256) for text in texts('texts')]}})
        if path.endswith('/llama/embedding'):  # a bare list of {index, embedding}, last first
            return httpx2.Response(200, json=[{'index': index, 'embedding': vector(text, 256)} for index, text in enumerate(texts('input'))][::-1])
        favour = lambda index, text: 7.5 if 'kingfisher' in text.lower() else -1.0 - index / 100
        if path.endswith('/v1/rerank'):  # best first, cut to top_n
            ranked = sorted(({'index': index, 'relevance_score': favour(index, text), 'document': {'text': text}}
                             for index, text in enumerate(body.get('documents') or [])), key=lambda item: -item['relevance_score'])
            return httpx2.Response(200, json={'model': body.get('model'), 'results': ranked[:body.get('top_n') or len(ranked)]})
        if path.endswith('/rerank'):  # llama.cpp with texts, SGLang: a bare list of {index, score}, best first
            ranked = sorted(({'index': index, 'score': favour(index, text)} for index, text in enumerate(body.get('texts') or [])),
                            key=lambda item: -item['score'])
            return httpx2.Response(200, json=ranked)
        if path.endswith('/v1/blank'):
            return httpx2.Response(200, json={'results': [{'position': 0, 'value': 1.0}]})
        if path.endswith('bge-reranker-base'):  # favours 'kingfisher'; unsorted, scores outside 0-1
            contexts = [item.get('text', '') if isinstance(item, dict) else '' for item in body.get('contexts') or []]
            scores = [{'id': index, 'score': 7.5 if 'kingfisher' in text.lower() else -1.0 - index / 100} for index, text in enumerate(contexts)]
            return httpx2.Response(200, json={'result': {'response': scores[::-1]}, 'success': True, 'errors': [], 'messages': []})
        if path.endswith('llama-3.1-8b-instruct'):
            return httpx2.Response(200, json={'result': {'response': self.reply(body, True)}, 'success': True, 'errors': [], 'messages': []})
        if path.endswith('/chat/completions'):
            return httpx2.Response(200, json={'id': 'chatcmpl-p11', 'object': 'chat.completion', 'choices': [
                {'index': 0, 'message': {'role': 'assistant', 'content': self.reply(body, False)}, 'finish_reason': 'stop'}]})
        if path.endswith('/odd'):
            return httpx2.Response(200, json={'result': {'unexpected': True}})
        return httpx2.Response(404, json={'error': 'no such fixture path'})

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/memory_search/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    inside(tmp_path)
    boundary = tmp_path / 'boundary'
    (boundary / 'temp').mkdir(parents=True)
    monkeypatch.setenv('SUPERME_WORKSPACE_ROOT', str(boundary))
    for key in ('TMPDIR', 'TMP', 'TEMP'):
        monkeypatch.setenv(key, str(boundary / 'temp'))
    return boundary

@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'data'

@pytest.fixture
def fake():
    return FakeAI()

@pytest.fixture
def start(data_dir, fake):
    """start() -> an unentered TestClient on data_dir; one MemoryKeyring across restarts, every outbound request answered by `fake`."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    keyring = MemoryKeyring()
    def build():
        app = create_app(data_dir=inside(data_dir), require_token=False, enable_new_clients=True, keyring=keyring, transport=httpx2.MockTransport(fake))
        return TestClient(app, base_url=BASE, raise_server_exceptions=False)
    return build

def ok(response, status=200):
    assert response.status_code == status, response.text
    assert SECRET not in response.text and UPSTREAM not in response.text
    return response.json() if response.content else None

def error(response, status, code=None):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code', 'message', 'request_id'}, body
    assert code is None or body['error']['code'] == code, body
    for marker in (SECRET, BODY, UPSTREAM):
        assert marker not in response.text, marker
    return body['error']['code']

def connect(active, name, base_url, endpoints):
    """Register a connection with a bearer credential, test it with its first endpoint, switch it on; -> resource id."""
    credential = ok(active.post('/api/v1/credentials', json={'name': f'{name} key', 'secret': SECRET}), 201)
    item = ok(active.post(APIS, json={'name': name, 'base_url': base_url, 'auth': {'type': 'bearer', 'credential_id': credential['id']}, 'endpoints': endpoints}), 201)
    item = ok(active.post(f"{APIS}/{item['id']}/test", json={'expected_version': item['version'], 'endpoint': endpoints[0]['name']}))
    item = ok(active.put(f"{APIS}/{item['id']}/enabled", json={'expected_version': item['version'], 'enabled': True}))
    assert item['enabled'] and item['tested'], item
    return item['id']

def retrieval(active):
    value = ok(active.get(RETRIEVAL))
    assert set(value) == {'version', 'endpoints', 'keyword', 'semantic', 'ranking'} and value['keyword'] == {'enabled': True}, value  # no graph
    assert {'enabled', 'embedding', 'rerank', 'dimension', 'indexed', 'pending', 'failed', 'last_error'} <= set(value['semantic'])
    assert BODY not in json.dumps(value, ensure_ascii=False)
    return value

def explain(active, **body):
    """debugging: POST .../retrieval/explain -> (semantic, rerank, items in order, items by id)."""
    value = ok(active.post(f'{RETRIEVAL}/explain', json=body))
    assert set(value) == {'semantic', 'rerank', 'items'}, value
    for item in value['items']:
        assert set(item) == {'id', 'title', 'scope', 'final', 'fused', 'recency', 'keyword', 'semantic', 'rerank'}, item  # no graph
    return value['semantic'], value['rerank'], [item['id'] for item in value['items']], {item['id']: item for item in value['items']}

def put_layer(active, layer, model, rerank=None):
    """Raw PUT .../retrieval/{layer}; model and rerank are (resource_id, endpoint) pairs (semantic is the only layer)."""
    pick = lambda pair: None if pair is None else {'resource_id': pair[0], 'endpoint': pair[1]}
    body = {'embedding': pick(model), 'rerank': pick(rerank)}
    return active.put(f'{RETRIEVAL}/{layer}', json={'expected_version': retrieval(active)['version'], **body})

def turn_on(active, layer, model, **extra):
    before = retrieval(active)
    value = ok(put_layer(active, layer, model, **extra))
    chosen = value[layer]['embedding']
    assert value['version'] == before['version'] + 1 and value[layer]['enabled'] is True, value
    assert (chosen['resource_id'], chosen['endpoint']) == model, value
    return value

def turn_off(active, layer):
    value = ok(active.delete(f'{RETRIEVAL}/{layer}', params={'expected_version': retrieval(active)['version']}))
    assert value[layer]['enabled'] is False, value
    return value

def reindex(active, layer):
    return active.post(f'{RETRIEVAL}/{layer}/reindex', json={'expected_version': retrieval(active)['version']})

def rank(active, **changes):
    current = retrieval(active)
    value = ok(active.put(f'{RETRIEVAL}/ranking', json={'expected_version': current['version'], **{**current['ranking'], **changes}}))
    assert value['ranking'] == {**current['ranking'], **changes}, value
    return value

def settle(active, timeout=30.0, **counts):
    """Poll GET .../retrieval until no switched-on layer has pending entries (and, per layer given, indexed + failed == count)."""
    deadline = time.monotonic() + timeout
    while True:
        value = retrieval(active)
        if all(value[layer]['pending'] == 0 for layer in ('semantic',) if value[layer]['enabled']) and all(
                value[layer]['indexed'] + value[layer]['failed'] == count for layer, count in counts.items()):
            return value
        assert time.monotonic() < deadline, value
        time.sleep(.05)

def entry(value, extra=()):
    assert set(value) == FIELDS | set(extra) and str(UUID(value['id'])) == value['id'], sorted(value)
    assert type(value['use_count']) is int
    return value

def ident(item):
    return item['id'] if isinstance(item, dict) else item

def create(active, **fields):
    return entry(ok(active.post(MEMORY, json={'scope': 'p11', **fields}), 201))

def get(active, item):
    return entry(ok(active.get(f'{MEMORY}/{ident(item)}')), ('topics',))  # topics instead of entities / relationships

def patch(active, item, **changes):
    value = entry(ok(active.patch(f"{MEMORY}/{item['id']}", json={'expected_version': item['version'], **changes})))
    assert value['version'] == item['version'] + 1 and value['updated_by'] == 'user', value
    return value

def listed(active, **params):
    return [entry(value)['id'] for value in ok(active.get(MEMORY, params=params))['items']]

def history(active, item):
    items = ok(active.get(f'{MEMORY}/{ident(item)}/history'))['items']
    for value in items:
        assert set(value) == {'version', 'changed_by', 'changed_at', 'entry'} and set(value['entry']) == SNAPSHOT, value
    return items

class Agent:
    """One MCP session on POST /mcp whose clientInfo.name is `name` (initialize, initialized, then requests); SSE or JSON bodies."""
    def __init__(self, active, name='codex'):
        self.active, self.headers, self.count = active, {'Accept': 'application/json, text/event-stream'}, 0
        self.initialized = self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': name, 'version': '0.1'}})['result']
        self.active.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}, headers=self.headers)

    def request(self, method, params):
        self.count += 1
        response = self.active.post('/mcp', json={'jsonrpc': '2.0', 'id': self.count, 'method': method, 'params': params}, headers=self.headers)
        assert response.status_code == 200, response.text
        assert SECRET not in response.text
        self.headers.setdefault('mcp-session-id', response.headers.get('mcp-session-id', ''))
        if response.headers.get('content-type', '').startswith('text/event-stream'):
            messages = [json.loads(line[5:]) for line in response.text.split('\n') if line.startswith('data:')]
        else:
            messages = [response.json()]
        return next(message for message in messages if message.get('id') == self.count)

    def tools(self):
        return {tool['name']: tool for tool in self.request('tools/list', {})['result']['tools']}

    def call(self, name, **arguments):
        """-> (is_error, structured result or the error text); a JSON-RPC error counts as a tool error."""
        message = self.request('tools/call', {'name': name, 'arguments': arguments})
        if 'error' in message:
            return True, json.dumps(message['error'])
        result = message['result']
        text = ''.join(block.get('text', '') for block in result['content'] if block.get('type') == 'text')
        return (True, text) if result.get('isError') else (False, result.get('structuredContent') or json.loads(text))

    def do(self, name, **arguments):
        failed, value = self.call(name, **arguments)
        assert not failed, value
        return value

    def refused(self, name, message, **arguments):
        failed, text = self.call(name, **arguments)
        assert failed and message in text, text
        assert BODY not in text
        return text

    def recall(self, **arguments):
        """-> (ids in order, semantic flag); headers carry no body text."""
        value = self.do('memory_recall', **arguments)
        assert set(value) == {'entries', 'semantic'} and type(value['semantic']) is bool, value
        for head in value['entries']:
            assert set(head) == HEADER | {'matched'} and BODY not in json.dumps(head, ensure_ascii=False), head  # adds matched
        return [head['id'] for head in value['entries']], value['semantic']

def age(data_dir, item, days):
    """No public seam moves time: with the backend stopped, move an entry's last change (columns) `days` into the past."""
    with closing(sqlite3.connect(inside(data_dir / 'state/superme.sqlite'))) as db, db:
        (stamp,) = db.execute('SELECT updated_at FROM memory_entries WHERE id = ?', (item['id'],)).fetchone()
        then = datetime.fromisoformat(stamp.replace('Z', '+00:00')) - timedelta(days=days)
        text = then.isoformat().replace('+00:00', 'Z') if stamp.endswith('Z') else then.isoformat()
        db.execute('UPDATE memory_entries SET updated_at = ?, created_at = ?, last_used_at = NULL WHERE id = ?', (text, text, item['id']))

def restore(data_dir, archive):
    """Python -m superme --data-dir <dir> --restore <zip>, in-process; returns the exit code."""
    from superme.__main__ import main
    try:
        code = main(['--data-dir', str(inside(data_dir)), '--restore', str(inside(archive))])
    except SystemExit as exit_:
        code = exit_.code
    return code or 0

def logs(data_dir):
    return b''.join(path.read_bytes() for path in sorted((data_dir / 'logs').rglob('*')) if path.is_file())
