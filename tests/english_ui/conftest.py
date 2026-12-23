"""Fixtures: the default create_app(data_dir) (require_token=True) with its token read back from <data_dir>/config/admin-token, as does; no
subprocess, no network, every write stays in Superme."""
from __future__ import annotations

import io
from pathlib import Path
import re
from uuid import uuid4
import zipfile

import pytest

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
ONBOARDING = '/api/v1/onboarding'
EXPORTS = ('claude-desktop.mcpb', 'chatgpt-plugin.zip', 'skills.zip')
# CJK Unified Ideographs, Hiragana + Katakana, full-width ASCII punctuation.
CJK = re.compile('[一-鿿぀-ヿ！-｠]')

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/english_ui/.artifacts' / uuid4().hex)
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
def client(data_dir):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    with TestClient(create_app(data_dir=inside(data_dir), enable_new_clients=True), base_url='http://127.0.0.1:8766', raise_server_exceptions=False) as active:
        yield active

def bearer(data_dir):
    """The token lives at <data_dir>/config/admin-token; clients send it stripped as a bearer."""
    return {'Authorization': f"Bearer {(data_dir / 'config/admin-token').read_text(encoding='utf-8').strip()}"}

def download(client, filename, headers):
    """GET an export with the token: 200 application/zip; returns the zip held in memory."""
    kind = {'claude-desktop.mcpb': 'claude-desktop', 'chatgpt-plugin.zip': 'chatgpt'}.get(filename)
    response = client.post(f'{ONBOARDING}/exports/{kind}', headers=headers) if kind else client.get(f'{ONBOARDING}/{filename}', headers=headers)
    assert response.status_code == 200 and response.headers['content-type'].split(';')[0] == 'application/zip', response.text
    return zipfile.ZipFile(io.BytesIO(response.content))

def cjk_hits(text):
    """Whitespace-delimited fragments that contain a CJK character, for a readable failure."""
    return [fragment for fragment in text.split() if CJK.search(fragment)]
