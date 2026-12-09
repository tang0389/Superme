"""P10 fixtures (contract §1-§4): in-process create_app(..., require_token=False) over TestClient with the project MemoryKeyring; the
gateway is the real /mcp route (stateful Streamable HTTP over the ASGI client, no TCP); every Tool is a fixture .py the test writes
itself, run with sys.executable (or Superme's own Python when interpreter is left empty). Every path stays under the basetemp."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

import pytest

from superme.core.credentials import MemoryKeyring

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8766'
TOOLS = '/api/v1/tools'
BUILTIN = {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write', 'skill_list', 'skill_read'}
INHERITED = {'HOME', 'LOGNAME', 'PATH', 'SHELL', 'TERM', 'USER'}  # contract §4: the only names a Tool process inherits

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All P10 artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/p10/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)
    config.addinivalue_line('markers', 'slow: waits out the real 60 s tool-call timeout (contract §4 gives no shorter public seam)')

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    inside(tmp_path)
    boundary = tmp_path / 'boundary'
    (boundary / 'temp').mkdir(parents=True)
    (boundary / 'fixture').mkdir()
    monkeypatch.setenv('SUPERME_WORKSPACE_ROOT', str(boundary))
    for key in ('TMPDIR', 'TMP', 'TEMP'):
        monkeypatch.setenv(key, str(boundary / 'temp'))
    return boundary

@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'data'

@pytest.fixture
def keyring():
    return MemoryKeyring()

@pytest.fixture
def start(data_dir, keyring):
    """start(**create_app kwargs) -> an unentered TestClient on data_dir; require_token=False and the MemoryKeyring by default."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    def build(**kwargs):
        kwargs.setdefault('require_token', False)
        kwargs.setdefault('keyring', keyring)
        return TestClient(create_app(data_dir=inside(data_dir), **{'enable_new_clients': True, **kwargs}), base_url=BASE, raise_server_exceptions=False)
    return build

def source(sandbox, name, text):
    """Write a project-owned fixture .py into the sandbox and return its absolute path."""
    path = sandbox / 'fixture' / name
    path.write_text(text)
    return path

def config(file, function, interpreter=sys.executable, **extra):
    """Contract §2 fields; interpreter '' = Superme's own Python."""
    return {'file': str(file), 'function': function, 'interpreter': interpreter, **extra}

def add(active, file, function, name, description='', **extra):
    response = active.post(TOOLS, json={'name': name, 'description': description, 'config': config(file, function, **extra)})
    assert response.status_code == 201, response.text
    item = response.json()
    assert item['enabled'] is False and item['tested'] is False and item['version'] == 1, item  # §2: new Tools are off and untested
    return item

def get(active, item):
    response = active.get(f"{TOOLS}/{item['id']}")
    assert response.status_code == 200, response.text
    return response.json()

def patch(active, item, **changes):
    response = active.patch(f"{TOOLS}/{item['id']}", json={'expected_version': item['version'], **changes})
    assert response.status_code == 200, response.text
    assert response.json()['version'] == item['version'] + 1, response.text
    return response.json()

def run_test(active, item):
    return active.post(f"{TOOLS}/{item['id']}/test", json={'expected_version': item['version']})

def succeed(active, item):
    response = run_test(active, item)
    assert response.status_code == 200, response.text
    value = response.json()
    assert value['tested'] is True and value['last_error'] is None and value['version'] == item['version'] + 1, value
    return value

def failed(active, item):
    """A failed test is persisted (version + 1, tested false) with a short fixed error and no traceback (§3)."""
    response = run_test(active, item)
    assert response.status_code >= 400, response.text
    value = get(active, item)
    assert value['tested'] is False and value['version'] == item['version'] + 1, value
    error = value['last_error']
    assert set(error) == {'code', 'message'} and error['code'] and len(error['message']) <= 240, error
    assert 'Traceback' not in response.text + json.dumps(error)
    return value, response

class Gateway:
    """One MCP session on POST /mcp (initialize, initialized, then requests); SSE or JSON bodies both accepted."""
    def __init__(self, active, name='p10-probe'):
        self.active, self.headers, self.count = active, {'Accept': 'application/json, text/event-stream'}, 0
        self.texts = []
        self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': name, 'version': '0.1'}})
        self.active.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}, headers=self.headers)

    def request(self, method, params):
        self.count += 1
        response = self.active.post('/mcp', json={'jsonrpc': '2.0', 'id': self.count, 'method': method, 'params': params}, headers=self.headers)
        assert response.status_code == 200, response.text
        self.texts.append(response.text)
        self.headers.setdefault('mcp-session-id', response.headers.get('mcp-session-id', ''))
        if response.headers.get('content-type', '').startswith('text/event-stream'):
            messages = [json.loads(line[5:]) for line in response.text.split('\n') if line.startswith('data:')]
        else:
            messages = [response.json()]
        return next(message for message in messages if message.get('id') == self.count)

    def tools(self):
        """Gateway tools other than the built-in ones, by name."""
        message = self.request('tools/list', {})
        return {tool['name']: tool for tool in message['result']['tools'] if tool['name'] not in BUILTIN}

    def named(self, description):
        """The one gateway tool carrying this (unique) description."""
        [name] = [name for name, tool in self.tools().items() if tool.get('description') == description]
        return name

    def call(self, name, arguments=None):
        """-> (is_error, joined text); a JSON-RPC error counts as a tool error."""
        message = self.request('tools/call', {'name': name, 'arguments': arguments or {}})
        if 'error' in message:
            return True, json.dumps(message['error'])
        result = message['result']
        return bool(result.get('isError')), ''.join(block.get('text', '') for block in result['content'] if block.get('type') == 'text')

def hub_log(data_dir):
    return ''.join(path.read_text() for path in sorted((data_dir / 'logs').glob('hub.jsonl*')))

def gone(pid, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(.05)
    return False
