"""Fixtures: the sandbox and app (create_app(..., require_token=False, enable_new_clients=True)) with the in-memory gateway client,
over a small self-made folder in tmp_path: outputs/run1–run10 (the contract's user example), notes/ and dot-named items. Only the tests
themselves write into that folder, standing in for the user."""
from __future__ import annotations

import pytest

from library_folders.conftest import ROOT, agent, call, client, data_dir, error, failed, inside, sandbox  # noqa: F401

NOT_FOUND = 'Path not found in this folder.'
FIELDS = {'id', 'name', 'path', 'description', 'excluded', 'included', 'version', 'created_at', 'updated_at'}
RUNS = [f'run{n}' for n in range(1, 11)]

def build(root):
    lib = root / 'lib'
    for run in RUNS:
        (lib / 'outputs' / run).mkdir(parents=True)
        (lib / 'outputs' / run / 'a.txt').write_text(f'RUNLINE {run}\n')
    for name in ('notes', '.dot'):
        (lib / name).mkdir()
    (lib / 'readme.md').write_text('# Guide\nStart in outputs/.\n')
    (lib / 'notes/plan.md').write_text('NOTELINE plan\n')
    (lib / 'notes/.private.txt').write_text('DOTLINE private\n')
    (lib / '.dot/secret.md').write_text('DOTLINE secret\n')
    return lib

@pytest.fixture
def lib(tmp_path):
    return build(inside(tmp_path) / 'fixture')

@pytest.fixture
def folder(client, lib):
    response = client.post(f'{ROOT}/folders', json={'path': str(lib), 'name': 'Docs', 'description': 'Runs'})
    assert response.status_code == 201, response.text
    item = response.json()
    assert set(item) == FIELDS and item['excluded'] == item['included'] == [] and item['version'] == 1, item
    return item

def write(client, folder, method, url, **body):
    """One CAS write on the folder (PATCH the folder, PUT .../hidden); 200 with the full Folder and version+1."""
    response = client.request(method, f"{ROOT}/folders/{folder['id']}{url}", json={'expected_version': folder['version'], **body})
    assert response.status_code == 200, response.text
    item = response.json()
    assert set(item) == FIELDS and item['version'] == folder['version'] + 1, item
    assert client.get(f'{ROOT}/folders').json()['items'] == [item]
    return item

def names(result):
    return sorted(entry['name'] for entry in result['entries'])
