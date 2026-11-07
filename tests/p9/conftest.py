"""P9 fixtures (contract §2/§3): in-process create_app(..., require_token=False) over TestClient, a self-made skill source and library
folder, and the restore CLI called in-process through superme.__main__.main. Every path stays under the pytest basetemp in Superme."""
from __future__ import annotations

import hashlib
import io
import json
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4
import zipfile

import pytest

PROJECT = Path(__file__).resolve().parents[2].resolve()
TREE = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8766'
BACKUP = '/api/v1/backup'
MEMORY, SKILLS, FOLDERS = '/api/v1/memory/entries', '/api/v1/skills', '/api/v1/library/folders'
BODY = 'P9_BODY_SENTINEL_e51c'

def inside(path):
    path = Path(path).resolve()
    assert path.is_relative_to(PROJECT), 'All P9 artifacts must remain in Superme'
    return path

def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(TREE / 'tests/p9/.artifacts' / uuid4().hex)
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
def start(data_dir):
    """start(**create_app kwargs) -> an unentered TestClient on data_dir; require_token defaults to False here."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    def build(**kwargs):
        kwargs.setdefault('require_token', False)
        return TestClient(create_app(data_dir=inside(data_dir), **{'enable_new_clients': True, **kwargs}), base_url=BASE, raise_server_exceptions=False)
    return build

@pytest.fixture
def populated(start, sandbox):
    """One memory, one imported skill, one library folder on a running backend; yields (client, listings, stop)."""
    source = sandbox / 'sources/p9-skill-folder'  # P9: the folder name may differ from the header name
    (source / 'references').mkdir(parents=True)
    (source / 'SKILL.md').write_text(f'---\nname: p9-skill\ndescription: P9 fixture skill\n---\n# p9-skill\n\n{BODY}\n')
    (source / 'references/notes.md').write_text('# notes\n')
    library = sandbox / 'library'
    library.mkdir()
    (library / 'a.md').write_text('# A\nlibrary text\n')
    with ExitStack() as stack:
        active = stack.enter_context(start())
        for path, payload in ((MEMORY, {'title': 'Kept memory', 'approach': f'approach {BODY}', 'outcome': 'ok', 'scope': 'p9'}),
                              (SKILLS, {'path': str(source)}), (FOLDERS, {'path': str(library), 'name': 'Docs', 'description': 'P9 folder'})):
            response = active.post(path, json=payload)
            assert response.status_code == 201, response.text
        yield active, listings(active), stack.close  # stop() is idempotent: the lifespan ends once

def listings(active):
    out = {}
    for path in (MEMORY, SKILLS, FOLDERS):
        response = active.get(path)
        assert response.status_code == 200, response.text
        out[path] = response.json()
    return out

def take_backup(active, headers=None):
    response = active.get(BACKUP, headers=headers or {})
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].split(';')[0] == 'application/zip', response.headers
    return response

def sha(data):
    return hashlib.sha256(data).hexdigest()

def tree(root, skip=('logs/',)):
    """Every file under root with its bytes, except the excluded prefixes (the log may record the attempt)."""
    root = Path(root)
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*'))
            if p.is_file() and not str(p.relative_to(root)).startswith(skip)}

def rebuild(original: bytes, edit) -> bytes:
    """Copy a backup ZIP into a dict {name: bytes}, let edit(manifest, files) change it, and write a new ZIP (ZipInfo keeps names verbatim)."""
    with zipfile.ZipFile(io.BytesIO(original)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files.pop('manifest.json'))
    edit(manifest, files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr(zipfile.ZipInfo('manifest.json'), json.dumps(manifest))
        for name, data in files.items():
            archive.writestr(zipfile.ZipInfo(name), data)
    return out.getvalue()

def restore(data_dir, archive):
    """Contract §3: python -m superme --data-dir <dir> --restore <zip>, in-process; returns the exit code."""
    from superme.__main__ import main
    try:
        code = main(['--data-dir', str(inside(data_dir)), '--restore', str(inside(archive))])
    except SystemExit as exit_:
        code = exit_.code
    return code or 0
