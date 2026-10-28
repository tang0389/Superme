"""Contract §2/§5 on a real `python -m subergar`, launched exactly as the window program launches it (runner -> uv run --no-sync)."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from .conftest import PROJECT, TREE

pytestmark = [pytest.mark.loopback, pytest.mark.skipif(os.environ.get('SUBERGAR_P1B_LOOPBACK') != '1',
              reason='real loopback TCP: run in the user terminal with SUBERGAR_P1B_LOOPBACK=1')]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]

def http(url, method='GET', token=None):
    headers = {'Authorization': f'Bearer {token}'} if token else {}  # P8b: /api/* needs the data_dir's token
    with OPENER.open(urllib.request.Request(url, method=method, headers=headers), timeout=5) as response:
        return response.status, json.load(response)

class Backend:
    """scripts/backend.py --scope desktop-like run <uv> run --no-sync python -m subergar --data-dir D --port P (contract §3 step 3)."""
    def __init__(self, data_dir, port, prefix):
        self.data_dir, self.url, self.err = data_dir, f'http://127.0.0.1:{port}', prefix.with_suffix('.err')
        command = [sys.executable, str(PROJECT / 'scripts/backend.py'), '--scope', 'p8-tests-process', '--cwd', str(TREE), 'run',
                   shutil.which('uv') or 'uv', 'run', '--no-sync', 'python', '-m', 'subergar', '--data-dir', str(data_dir), '--port', str(port)]
        self.process = subprocess.Popen(command, cwd=TREE, env=os.environ.copy(), stdin=subprocess.DEVNULL,
                                        stdout=prefix.with_suffix('.out').open('wb'), stderr=self.err.open('wb'))

    def stderr(self):
        return self.err.read_text(encoding='utf-8', errors='replace')

    def token(self):
        return (self.data_dir / 'config/token').read_text(encoding='utf-8').strip()

    def wait_ready(self, timeout=30):
        """server.json appears and GET <url>/health answers 200 with the same instance_id; returns the parsed server.json."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            assert self.process.poll() is None, 'backend exited during startup: ' + self.stderr()[-2000:]
            try:
                info = json.loads((self.data_dir / 'server.json').read_text(encoding='utf-8'))
                status, health = http(info['url'] + '/health')
            except (OSError, ValueError, KeyError):
                time.sleep(.05)
                continue
            assert status == 200 and health['instance_id'] == info['instance_id'], (health, info)
            return info
        pytest.fail('server.json/health did not come up within %ss: %s' % (timeout, self.stderr()[-2000:]))

@pytest.fixture
def backends(sandbox, data_dir):
    started = []
    def start():
        started.append(Backend(data_dir, free_port(), sandbox / f'backend-{len(started)}'))
        return started[-1]
    yield start
    for backend in started:
        if backend.process.poll() is None:
            backend.process.terminate()
            try:
                backend.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                backend.process.kill()
                backend.process.wait(timeout=5)

def test_server_file_lock_shutdown_and_restart(data_dir, backends):
    server = data_dir / 'server.json'
    first = backends()
    info = first.wait_ready()
    assert set(info) == {'url', 'pid', 'instance_id'} and info['url'] == first.url, info
    assert oct(server.stat().st_mode & 0o777) == '0o600'
    os.kill(info['pid'], 0)  # the advertised pid is the live backend

    duplicate = backends()  # same data_dir, its own free port: the only conflict is the instance lock
    assert duplicate.process.wait(timeout=30) != 0
    assert 'instance_locked' in duplicate.stderr(), duplicate.stderr()[-2000:]
    assert json.loads(server.read_text(encoding='utf-8')) == info, 'a refused duplicate must leave the live address file alone'
    assert http(first.url + '/health')[1]['instance_id'] == info['instance_id']

    assert http(first.url + '/api/v1/shutdown', method='POST', token=first.token()) == (202, {'status': 'stopping'})
    assert first.process.wait(timeout=15) == 0, first.stderr()[-2000:]
    assert not server.exists()

    third = backends()  # the lock is free again
    fresh = third.wait_ready()
    assert fresh['instance_id'] != info['instance_id'] and fresh['url'] == third.url
    assert http(third.url + '/api/v1/shutdown', method='POST', token=third.token())[0] == 202
    assert third.process.wait(timeout=15) == 0 and not server.exists()
