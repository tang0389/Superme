"""Only public factory/HTTP/protocol entrypoints; all writes remain in Subergar."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import shutil
import socket
import threading
import time
from uuid import uuid4

import pytest

PROJECT = Path('/Users/me/Desktop/workspace/Subergar').resolve()
TREE = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / 'fixtures/upstream.py'


def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All P2a artifacts must remain in Subergar'
    return path


def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/p2a/.artifacts' / uuid4().hex)
    inside(config.option.basetemp)
    config.addinivalue_line('markers', 'loopback: real project-owned local TCP fixture')
    config.addinivalue_line('markers', 'cold_gate: empty fallback/new store/first real FastMCP discovery')


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    inside(tmp_path)
    boundary = tmp_path / 'boundary'
    boundary.mkdir()
    temp = boundary / 'temp'
    temp.mkdir()
    monkeypatch.setenv('SUBERGAR_WORKSPACE_ROOT', str(boundary))
    for key in ('TMPDIR', 'TMP', 'TEMP'):
        monkeypatch.setenv(key, str(temp))
    return boundary


@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'data'


@pytest.fixture
def app_factory():
    from subergar.app import create_app
    return lambda path: create_app(data_dir=inside(path))


@pytest.fixture
def client(app_factory, data_dir):
    from fastapi.testclient import TestClient
    with TestClient(app_factory(data_dir), base_url='http://127.0.0.1:8766',
                    raise_server_exceptions=False) as active:
        yield active


class Fixture:
    def __init__(self, sandbox):
        self.root = sandbox / 'fixture'
        self.root.mkdir()
        self.script = self.root / 'upstream.py'
        shutil.copyfile(FIXTURE, self.script)
        shutil.copyfile(FIXTURE.with_name('helper.py'),self.root/'helper.py')
        self.events = self.root / 'events.jsonl'
        self.control = self.root / 'control.json'
        self.set_control()

    def set_control(self, **changes):
        value = {'revision': 1, 'init_delay': 0, 'fail_start': False}
        value.update(changes)
        self.control.write_text(json.dumps(value), encoding='utf-8')

    @property
    def config(self):
        return {'transport': 'stdio', 'command': 'python',
                'args': [str(self.script), str(self.events), str(self.control)],
                'cwd': str(self.root)}

    def read(self, kind=None):
        values = [json.loads(line) for line in self.events.read_text().splitlines()] if self.events.exists() else []
        return values if kind is None else [item for item in values if item['event'] == kind]

    async def wait(self, kind, count=1, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            events = self.read(kind)
            if len(events) >= count:
                return events
            await asyncio.sleep(.03)
        pytest.fail(f'Fixture did not report {kind} x {count} within {timeout}s')


@pytest.fixture
def upstream(sandbox):
    return Fixture(sandbox)


@asynccontextmanager
async def serve(app):
    import uvicorn
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(('127.0.0.1', 0))
        sock.listen(128)
    except OSError:
        sock.close()
        raise  # Supervisor must authorize local TCP; never skip or escalate here.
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
