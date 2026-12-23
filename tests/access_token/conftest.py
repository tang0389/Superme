"""Fixtures: in-process create_app(data_dir, ...) with its default require_token=True; the admin token is read back
from <data_dir>/config/admin-token exactly as the window does, a client token comes from an export; every write stays in Superme."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import io
from pathlib import Path
import re
import socket
import threading
import time
from uuid import UUID, uuid4
import zipfile

import pytest

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8766'
MCP_URL = BASE + '/mcp'  # http://<settings.host>:<port>/mcp under the default settings.yaml
SETTINGS, ONBOARDING = '/api/v1/settings', '/api/v1/onboarding'
INDEX = b'<!doctype html><title>Superme fixture</title><div id="root"></div>\n'
HEX64 = re.compile(r'[0-9a-f]{64}')
INITIALIZE = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
              'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'p8b-probe', 'version': '0.1'}}}
MCP_HEADERS = {'Accept': 'application/json, text/event-stream'}

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/access_token/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)
    config.addinivalue_line('markers', 'loopback: real project-owned local TCP; needs SUPERME_LOOPBACK=1 outside the sandbox')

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
def ui_dir(sandbox):
    (sandbox / 'ui').mkdir()
    (sandbox / 'ui/index.html').write_bytes(INDEX)
    return sandbox / 'ui'

@pytest.fixture
def app_factory():
    from superme.app import create_app
    return lambda path, **kwargs: create_app(data_dir=inside(path), **{'enable_new_clients': True, **kwargs})

@pytest.fixture
def start(app_factory, data_dir):
    """start(path=data_dir, **create_app kwargs) -> an unentered TestClient; `with start() as active:` runs the lifespan (runtime.start)."""
    from fastapi.testclient import TestClient
    return lambda path=None, **kwargs: TestClient(app_factory(path or data_dir, **kwargs), base_url=BASE, raise_server_exceptions=False)

@pytest.fixture
def client(start, ui_dir):
    with start(ui_dir=ui_dir) as active:
        yield active

def issue(client, data_dir, kind='claude-code'):
    """What the user copies on the Clients page: a new token, for /mcp only."""
    response = client.post(f'{ONBOARDING}/exports/{kind}', headers=bearer(admin_of(data_dir)))
    assert response.status_code == 200, response.text
    token, = re.findall(r'[0-9a-f]{64}', response.json()['text'])
    return token

def admin_of(data_dir):
    """The token of the window and the web UI, for /api only, lives at <data_dir>/config/admin-token."""
    return (data_dir / 'config/admin-token').read_text(encoding='utf-8').strip()

def bearer(token):
    return {'Authorization': f'Bearer {token}'}

def unauthorized(response):
    """401, the envelope with code unauthorized and the fixed message, plus WWW-Authenticate: Bearer."""
    assert response.status_code == 401, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code', 'message', 'request_id'}, body
    assert body['error']['code'] == 'unauthorized' and body['error']['message'] == 'Access token is required.', body
    assert body['error']['request_id'] == response.headers['X-Request-ID'] == str(UUID(response.headers['X-Request-ID']))
    assert re.match(r'Bearer\b', response.headers['WWW-Authenticate']), response.headers
    return body

def log_text(data_dir):
    return ''.join(file.read_text(encoding='utf-8') for file in sorted((data_dir / 'logs').glob('hub.jsonl*')))

def download(client, filename, headers):
    """Fetch an export with the token: 200 application/zip; returns the zip held in memory."""
    kind = {'claude-desktop.mcpb': 'claude-desktop', 'chatgpt-plugin.zip': 'chatgpt'}.get(filename)
    response = client.post(f'{ONBOARDING}/exports/{kind}', headers=headers) if kind else client.get(f'{ONBOARDING}/{filename}', headers=headers)
    assert response.status_code == 200 and response.headers['content-type'].split(';')[0] == 'application/zip', response.text
    return zipfile.ZipFile(io.BytesIO(response.content))

@asynccontextmanager
async def serve(app):
    """House style: uvicorn on a project-owned 127.0.0.1 socket in a thread; the lifespan (so runtime.start) completes before the URL is yielded."""
    import uvicorn
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
    except OSError:
        sock.close()
        raise  # Needs real local TCP; a sandbox that refuses it fails the test.
    server = uvicorn.Server(uvicorn.Config(app, log_level='warning', lifespan='on'))
    errors = []
    def run():
        try:
            server.run(sockets=[sock])
        except BaseException as error:
            errors.append(type(error).__name__)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    try:
        while not server.started:
            assert thread.is_alive() and not errors, errors
            assert time.monotonic() < deadline, 'Fixture startup exceeded 15s'
            await asyncio.sleep(.02)
        yield f'http://127.0.0.1:{sock.getsockname()[1]}'
    finally:
        server.should_exit = True
        await asyncio.to_thread(thread.join, 20)
        sock.close()
        assert not thread.is_alive(), 'Fixture HTTP connection failed to close'
        assert not errors, errors
