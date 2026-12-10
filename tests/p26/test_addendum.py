"""P26 addendum (user 2026-12-09, supervisor): home paths travel as ~ and a backup's YAML may be edited before a restore."""
from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

from .conftest import CHECK, SERVERS, backup, ok, opened, restore, unpacked


def test_a_backup_carries_home_as_tilde_and_its_yaml_may_be_edited(data_dir, lib, sandbox):
    work = lib.parent / 'boundary/p26-work'  # inside SUPERME_WORKSPACE_ROOT, as the tester's resources
    work.mkdir(parents=True)
    config = {'transport': 'stdio', 'command': sys.executable, 'args': ['--mode=plain'], 'cwd': str(work),
              'env': {'P26_MODE': 'plain'}}
    with opened(data_dir) as active:
        ok(active.post(SERVERS, json={'name': 'p26-local', 'config': config}), 201)
        manifest, files = unpacked(backup(active, ['mcp']))
    text = files['mcp.yaml'].decode()
    assert '--mode=plain' in text and 'P26_MODE: plain' in text, text
    if work.is_relative_to(Path.home()):
        assert str(Path.home()) not in text and '~/' in text, text
    files['mcp.yaml'] = text.replace('description: \'\'', 'description: edited by hand', 1).encode()  # the manifest is not updated
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        bundle.writestr('manifest.json', json.dumps(manifest))
        for name, data in files.items():
            bundle.writestr(name, data)
    with opened(sandbox / 'other') as active:
        response = active.post(CHECK, content=buffer.getvalue(), headers={'Content-Type': 'application/octet-stream'})
        assert response.status_code == 200, response.text
        results, _ = restore(active, response.json()['file'], ['mcp'])
        servers = {item['name']: item for item in active.get(SERVERS).json()['items']}
    assert results[('mcp', 'p26-local')] == ('added', '', ())
    assert servers['p26-local']['config']['cwd'] == str(work) and servers['p26-local']['description'] == 'edited by hand'
