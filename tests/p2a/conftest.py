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
PREPARED_FUNCTIONS = frozenset({
    'test_version_conflict_unknown_duplicate_selection_and_managed_resource_guard',
    'test_name_description_edits_preserve_test_but_config_edit_clears_atomically',
    'test_restart_preserves_config_selection_switch_without_any_execution',
    'test_discovery_preserves_schemas_and_gateway_exposes_selected_only',
    'test_two_downstream_clients_get_independent_concurrent_upstream_sessions',
    'test_namespaces_stable_unique_and_schema_survives_same_server_names',
    'test_old_client_cached_tool_denied_without_spawning_after_revocation',
    'test_protocol_result_keeps_text_structured_image_resource_link_and_business_error',
    'test_retest_same_description_preserves_selection_changed_description_revokes',
    'test_global_limit_four_rechecks_queued_policy_after_disable',
    'test_schema_positions_preserve_literals_and_local_refs_but_reject_external',
})


def pytest_addoption(parser):
    parser.addoption('--p2a-prepare-dependencies', action='store_true', default=False,
                     help='Prepare only explicitly marked business semantics with copied dependency pyc')
    parser.addoption('--p2a-diagnostics', action='store_true', default=False,
                     help='Observe owned execution phases and one 100ms heartbeat task per app loop')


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
    config.addinivalue_line('markers', 'prepared_dependencies: reviewed business-only dependency pyc copies')


@pytest.fixture(scope='session')
def dependency_seed(tmp_path_factory):
    from .dependency_seed import build_seed
    return build_seed(PROJECT, inside(tmp_path_factory.getbasetemp() / '_dependency_seed'))


@pytest.fixture
def sandbox(tmp_path, monkeypatch, request):
    inside(tmp_path)
    boundary = tmp_path / 'boundary'
    boundary.mkdir()
    temp = boundary / 'temp'
    temp.mkdir()
    monkeypatch.setenv('SUBERGAR_WORKSPACE_ROOT', str(boundary))
    for key in ('TMPDIR', 'TMP', 'TEMP'):
        monkeypatch.setenv(key, str(temp))
    if request.config.getoption('--p2a-prepare-dependencies') and request.node.get_closest_marker('prepared_dependencies'):
        assert request.node.originalname in PREPARED_FUNCTIONS, 'Unreviewed prepared-dependency test'
        assert not request.node.get_closest_marker('cold_gate')
        from .dependency_seed import copy_seed
        seed = request.getfixturevalue('dependency_seed')
        manifest = copy_seed(seed, boundary)
        assert type(manifest['file_count']) is int and manifest['file_count'] > 0
        # Keep full manifests with the seed/copy helper; phase logs need only
        # safe identity/count fields, never full installed-file lists.
        request.node._p2a_preparation = {key: manifest[key] for key in (
            'file_count', 'bytes', 'manifest_sha256', 'python', 'cache_tag', 'lock_sha256')}
    return boundary


@pytest.fixture(autouse=True)
def phase_trace(sandbox, monkeypatch, request):
    if not request.config.getoption('--p2a-diagnostics'):
        yield None
        return
    from .diagnostics import Recorder
    recorder = Recorder(sandbox, request.node.nodeid,
                        getattr(request.node, '_p2a_preparation', None))
    recorder.install(monkeypatch)
    monkeypatch.setenv('SUBERGAR_P2A_DIAGNOSTICS', '1')
    try:
        yield recorder
    finally:
        recorder.close()


@pytest.fixture
def data_dir(sandbox):
    return sandbox / 'data'


@pytest.fixture
def app_factory(phase_trace):
    from subergar.app import create_app
    def factory(path):
        app = create_app(data_dir=inside(path))
        if phase_trace is not None:
            phase_trace.attach_app(app)
        return app
    return factory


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
