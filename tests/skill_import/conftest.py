"""Only public factory/HTTP entrypoints; all writes remain in Superme; the keyring is never consulted (runner pins null)."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from .fixtures import Sources

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/skill_import/.artifacts' / uuid4().hex)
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
def skills(sandbox):
    """Skill source trees generated inside the sandbox for this test only."""
    return Sources(sandbox)

@pytest.fixture
def app_factory():
    from superme.app import create_app
    return lambda path: create_app(data_dir=inside(path), require_token=False, enable_new_clients=True)

@pytest.fixture
def client(app_factory, data_dir):
    from fastapi.testclient import TestClient
    with TestClient(app_factory(data_dir), base_url='http://127.0.0.1:8766', raise_server_exceptions=False) as active:
        yield active
