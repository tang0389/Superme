"""P23 fixtures (contract §3, §5). §5: P10's sandbox, whose boundary (SUPERME_WORKSPACE_ROOT) stands for the home folder (never the real
HOME) with the data_dir inside it, and the in-process create_app over TestClient (no TCP); MCP servers are copies of a project-owned stdio
probe. §3: the app the supervisor built at .local/package/Superme-<version>-macos-arm64/Superme.app, read in place; skipped without it."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4

import pytest

from p10.conftest import PROJECT, data_dir, inside, keyring, sandbox, start  # noqa: F401

SERVERS = '/api/v1/mcp/servers'
VERSION = re.search(r'__version__ = "([^"]+)"', (PROJECT / 'src/superme/__init__.py').read_text())[1]
FOLDER = PROJECT / f'.local/package/Superme-{VERSION}-macos-arm64'
APP, RESOURCES = FOLDER / 'Superme.app', FOLDER / 'Superme.app/Contents/Resources'
PYTHON = RESOURCES / 'python/bin/python3.12'
NEEDLES = {str(PROJECT).encode(), str(Path(__file__).resolve().parents[2]).encode()}  # the build machine's workspace path
built = pytest.mark.skipif(not APP.is_dir(), reason=f'no built app at {APP.relative_to(PROJECT)}: the supervisor runs python3 scripts/package.py')

def probe_config(home, **config):
    """stdio config for a fresh probe copy inside home; the probe writes {'cwd', 'prefix'} as it saw them to args[1]."""
    root = home / 'fixture' / uuid4().hex[:8]
    root.mkdir(parents=True)
    shutil.copyfile(Path(__file__).parent / 'fixtures/probe.py', root / 'probe.py')
    return {'transport': 'stdio', 'command': 'python', 'args': [str(root / 'probe.py'), str(root / 'report.json')], **config}

def probed(active, home, **config):
    """Add the probe and test it (Superme starts it, lists its tool, stops it) -> what the child saw at start."""
    value = probe_config(home, **config)
    response = active.post(SERVERS, json={'name': f'p23 probe {uuid4().hex[:6]}', 'config': value})
    assert response.status_code == 201, response.text
    response = active.post(f"{SERVERS}/{response.json()['id']}/test", json={'expected_version': response.json()['version']})
    assert response.status_code == 200 and response.json()['tested'], response.text
    return json.loads(Path(value['args'][1]).read_text())

def snapshot():
    """Every path in the app with mode, size and mtime: a new, removed or rewritten file or folder shows."""
    paths = [Path(top, name) for top, dirs, files in os.walk(APP) for name in dirs + files]
    return {str(p.relative_to(APP)): (p.lstat().st_mode, p.lstat().st_size, p.lstat().st_mtime_ns) for p in paths}

def codesign(*args):
    result = subprocess.run(['/usr/bin/codesign', *args, str(APP)], capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr[-3000:]
    return result.stderr

def bundled_env(tmp, **extra):
    """§4 inheritance: this environment without *_API_KEY or the runner's Python, uv and Superme settings; workspace TMPDIR; null keyring."""
    env = {k: v for k, v in os.environ.items() if not k.endswith('_API_KEY') and not k.startswith(('PYTHON', 'SUPERME_', 'UV_', 'VIRTUAL_ENV'))}
    return {**env, 'TMPDIR': str(inside(tmp)), 'PYTHON_KEYRING_BACKEND': 'keyring.backends.null.Keyring', **extra}

def bundled(code, tmp, *args):
    """Run code with the bundled interpreter as the window runs it (-I -B)."""
    return subprocess.run([str(PYTHON), '-I', '-B', '-c', code, *args], cwd=tmp, env=bundled_env(tmp), capture_output=True, text=True, timeout=300)
