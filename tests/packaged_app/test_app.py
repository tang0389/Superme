"""On the built app, read in place and never opened as a window (that would use ~/Library and the Keychain). Real library
execution of the bundled interpreter; the backend run needs loopback TCP (user terminal when the sandbox refuses it)."""
from __future__ import annotations

import json
import os
import plistlib
import socket
import subprocess
import time
import urllib.error
import urllib.request

import pytest

from .conftest import APP, FOLDER, NEEDLES, PROJECT, PYTHON, RESOURCES, built, bundled, bundled_env, codesign, inside, snapshot

pytestmark = built
PY = RESOURCES / 'python'
LIB, SITE = PY / 'lib/python3.12', PY / 'lib/python3.12/site-packages'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
IMPORT_ALL = r'''
import importlib, importlib.metadata as md, pkgutil, sys
import superme
names = sorted({n for n in md.packages_distributions() if n.isidentifier() and not n.startswith('_')}
               | {m.name for m in pkgutil.walk_packages(superme.__path__, 'superme.') if not m.name.endswith('__main__')})
failed = []
for name in names:
    try:
        importlib.import_module(name)
    except Exception as error:
        failed.append(f'{name}: {type(error).__name__}: {error}')
print(len(names), 'imported', *failed, sep='\n'); sys.exit(1 if failed else 0)
'''


def test_layout_keeps_only_the_window_python_superme_and_the_ui(tmp_path):
    assert sorted(os.listdir(FOLDER)) == ['Applications', 'Superme.app'] and os.readlink(FOLDER / 'Applications') == '/Applications'
    assert os.listdir(APP / 'Contents/MacOS') == ['superme-desktop'] and os.access(APP / 'Contents/MacOS/superme-desktop', os.X_OK)
    identifier = json.loads((PROJECT / 'desktop/macos/src-tauri/tauri.conf.json').read_text())['identifier']
    assert plistlib.loads((APP / 'Contents/Info.plist').read_bytes())['CFBundleIdentifier'] == identifier  # unchanged
    notices = (RESOURCES / 'THIRD_PARTY_NOTICES.txt').read_text()
    assert all(f'\n{name} ' in notices for name in ('Python', 'fastapi', 'react', 'tauri'))
    assert sorted(os.listdir(PY / 'bin')) == ['python3', 'python3.12'] and (PY / 'bin/python3').resolve() == PYTHON.resolve()
    assert (SITE / 'superme/__init__.py').is_file() and any((SITE / 'superme/core/assets').iterdir())
    assert (RESOURCES / 'ui/index.html').read_bytes() == (PROJECT / 'frontend/dist/index.html').read_bytes()
    removed = [LIB / name for name in ('idlelib', 'tkinter', 'turtledemo', 'ensurepip')] + [SITE / 'pip', PY / 'include', PY / 'share']
    removed += [p for pattern in ('tcl*', 'tk*', 'libtcl*', 'itcl*', 'thread*') for p in (PY / 'lib').glob(pattern)] + list(SITE.glob('pip-*'))
    removed += list((SITE / 'superme').rglob('tests'))
    assert [str(path.relative_to(APP)) for path in removed if path.exists()] == []
    names = {part for path in APP.rglob('*') for part in path.relative_to(APP).parts}
    assert not names & {'.local', '.cache', 'node_modules', 'src-tauri', 'uv.lock', 'Cargo.lock', 'package-lock.json', 'pyproject.toml'}
    assert not [p for p in (RESOURCES / 'ui').rglob('*') if p.suffix in {'.ts', '.tsx'}]  # the built UI, no frontend source
    sources = sorted((SITE / 'superme').rglob('*.py'))
    assert sources and [s for s in sources if not (s.parent / '__pycache__' / f'{s.stem}.cpython-312.pyc').is_file()] == []
    assert [p for p in APP.rglob('*.pyc') if not int.from_bytes(p.read_bytes()[4:8], 'little') & 1] == []  # PEP 552 hash-based
    shown = bundled('import marshal, sys; print(marshal.loads(open(sys.argv[1], "rb").read()[16:]).co_filename)', tmp_path,
                    str(SITE / 'superme/__pycache__/app.cpython-312.pyc'))
    assert shown.stdout.strip().endswith('Contents/Resources/python/lib/python3.12/site-packages/superme/app.py'), shown  # in-package


def test_no_file_in_the_app_names_the_build_workspace():
    found = [str(path.relative_to(FOLDER)) for path in [APP, *APP.rglob('*')]
             if any(needle in (os.readlink(path).encode() if path.is_symlink() else path.read_bytes() if path.is_file() else b'')
                    for needle in NEEDLES)]
    assert found == [], found[:30]


def test_ad_hoc_signature_passes_strict_deep_verification():
    codesign('--verify', '--deep', '--strict', '--verbose=2')
    assert 'Signature=adhoc' in codesign('-dv', '--verbose=2')


def test_importing_superme_and_every_dependency_with_isolated_no_bytecode_writes_nothing(tmp_path):
    before = snapshot()
    result = bundled(IMPORT_ALL, tmp_path)
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    assert snapshot() == before
    codesign('--verify', '--deep', '--strict')


def call(url, path, token=None, body=None, method=None):
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'} if token else {}
    request = urllib.request.Request(url + path, json.dumps(body).encode() if body else None, headers, method=method)
    try:
        with OPENER.open(request, timeout=90) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def ready(data, process, log, before=None):
    """server.json is there and /health answers with its instance_id (another one than before) -> server.json."""
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        assert process.poll() is None, log.read_text(errors='replace')[-3000:]
        try:
            info = json.loads((data / 'server.json').read_text())
            if json.loads(call(info['url'], '/health')[1])['instance_id'] == info['instance_id'] != before:
                return info
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(.1)
    pytest.fail(log.read_text(errors='replace')[-3000:])


def test_bundled_backend_runs_a_tool_restores_and_stops_without_writing_into_the_app(tmp_path):
    try:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
    except PermissionError:
        pytest.skip('loopback bind refused by this sandbox: user terminal, python3 scripts/backend.py --scope acceptance test tests/packaged_app')
    data, log, tool, url = inside(tmp_path / 'data'), tmp_path / 'backend.log', tmp_path / 'p23_where.py', f'http://127.0.0.1:{port}'
    (data / 'config').mkdir(parents=True)
    (data / 'config/settings.yaml').write_text(f'schema_version: 1\nhost: 127.0.0.1\nport: {port}\nlog_level: INFO\n')  # not 8766
    tool.write_text('import sys\n\n\ndef where() -> str:\n    """Name the interpreter."""\n    return sys.executable\n')
    before = snapshot()
    command = [str(PYTHON), '-I', '-B', '-m', 'superme', '--data-dir', str(data), '--ui-dir', str(RESOURCES / 'ui')]  # as the window
    process = subprocess.Popen(command, cwd=data, env=bundled_env(tmp_path, SUPERME_WORKSPACE_ROOT=str(PROJECT)), stdin=subprocess.DEVNULL,
                               stdout=log.open('wb'), stderr=subprocess.STDOUT, start_new_session=True)
    try:
        first, token = ready(data, process, log), (data / 'config/admin-token').read_text().strip()
        assert (first['url'], first['pid']) == (url, process.pid) and call(url, '/') == (200, (RESOURCES / 'ui/index.html').read_bytes())
        config = {'file': str(tool), 'function': 'where', 'interpreter': ''}  # '' = Superme's own Python
        status, body = call(url, '/api/v1/tools', token, {'name': 'p23 where', 'description': '', 'config': config})
        assert status == 201, body
        status, body = call(url, f"/api/v1/tools/{json.loads(body)['id']}/test", token, {'expected_version': 1})
        assert status == 200 and json.loads(body)['tested'] and str(PYTHON).encode() in body, body  # the bundled Python 3.12
        deadline = time.monotonic() + 30
        while not (copies := json.loads(call(url, '/api/v1/backup/restore', token)[1])['copies']):  # the daily backup written at start
            assert time.monotonic() < deadline
            time.sleep(.2)
        status, body = call(url, '/api/v1/backup/restore', token, {'copy': copies[0]['name']})
        assert (status, json.loads(body)) == (202, {'restarting': True}), body
        second = ready(data, process, log, before=first['instance_id'])  # re-executed in place
        shown = subprocess.run(['/bin/ps', '-ww', '-o', 'command=', '-p', str(process.pid)], capture_output=True, text=True)
        assert (second['url'], second['pid'], shown.stdout.split()) == (url, process.pid, command)  # same interpreter and arguments
        status, body = call(url, '/api/v1/shutdown', token, method='POST')
        assert (status, json.loads(body), process.wait(timeout=30)) == (202, {'status': 'stopping'}, 0)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, 9)
            process.wait(timeout=10)
    assert snapshot() == before
    codesign('--verify', '--deep', '--strict')
