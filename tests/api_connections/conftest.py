"""Only public factory/HTTP/protocol entrypoints; all writes remain in Superme."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import socket
import threading
import time
from uuid import uuid4

import pytest

from .fixtures.provider import Provider

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/api_connections/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)
    config.addinivalue_line('markers', 'loopback: real project-owned local TCP fixture')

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
def provider():
    return Provider()

@pytest.fixture
def keyring_backend():
    from superme.core.credentials import MemoryKeyring
    return MemoryKeyring()

@pytest.fixture
def app_factory(provider, keyring_backend):
    """transport='fixture' routes the gateway into the in-process provider; None means real network."""
    import httpx2
    from superme.app import create_app
    def factory(path, keyring=None, transport='fixture'):
        transport = httpx2.ASGITransport(app=provider.app) if transport == 'fixture' else transport
        return create_app(data_dir=inside(path), require_token=False, enable_new_clients=True, keyring=keyring_backend if keyring is None else keyring, transport=transport)
    return factory

@pytest.fixture
def client(app_factory, data_dir):
    from fastapi.testclient import TestClient
    with TestClient(app_factory(data_dir), base_url='http://127.0.0.1:8766', raise_server_exceptions=False) as active:
        yield active

@asynccontextmanager
async def serve(app):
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
