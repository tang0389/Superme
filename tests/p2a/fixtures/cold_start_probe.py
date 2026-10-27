"""One genuinely empty child-bytecode fallback and first real FastMCP discovery."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import httpx

FIXTURE_DIRECTORY = Path(__file__).resolve().parent
assert FIXTURE_DIRECTORY.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
sys.path.insert(0, str(FIXTURE_DIRECTORY))
from probe_diagnostics import observer


async def run(root, mode, report, recorder=None):
    root = root.resolve()
    assert root.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
    assert not (root / 'data').exists()
    report['new_store'] = True
    os.environ['SUBERGAR_WORKSPACE_ROOT'] = str(root)
    temp = root / 'temp'
    temp.mkdir()
    for name in ('TMPDIR', 'TMP', 'TEMP'):
        os.environ[name] = str(temp)
    # Prevent this probe's imports from writing into deliberately invalid parent
    # prefixes. The product's child interpreter does not inherit this sys flag.
    sys.dont_write_bytecode = True
    marker = None
    link = None
    if mode == 'none':
        sys.pycache_prefix = None
    elif mode == 'outside':
        target = root.parent / 'outside-parent-prefix'
        target.mkdir()
        marker = target / 'preserve-marker'
        marker.write_bytes(b'Cold gate: preserve target')
        sys.pycache_prefix = str(target)
    elif mode == 'symlink':
        target = root / 'inside-parent-target'
        target.mkdir()
        marker = target / 'preserve-marker'
        marker.write_bytes(b'Cold gate: preserve target')
        link = root / 'parent-prefix-link'
        link.symlink_to(target, target_is_directory=True)
        sys.pycache_prefix = str(link)
    else:
        raise AssertionError('Unknown controlled cold-gate mode')

    fixture = root / 'fixture'
    fixture.mkdir()
    for name in ('upstream.py', 'helper.py'):
        shutil.copyfile(Path(__file__).with_name(name), fixture / name)
    events = fixture / 'events.jsonl'
    control = fixture / 'control.json'
    control.write_text(json.dumps({'revision': 1, 'init_delay': 0, 'fail_start': False}))
    observed = []
    real_popen = subprocess.Popen

    class ObservedPopen(real_popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            observed.append(self.pid)
            with events.open('a') as stream:
                stream.write(json.dumps({'event': 'observed_spawn', 'pid': self.pid,
                                         'monotonic_ns': time.monotonic_ns()}) + '\n')

    subprocess.Popen = ObservedPopen
    from subergar.app import create_app

    fallback = root / '.cache/pycache/subergar'
    app = create_app(data_dir=root / 'data')
    if recorder is not None:
        recorder.attach_app(app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://localhost', trust_env=False) as admin:
            listing = await admin.get('/api/v1/mcp/servers')
            report['initial_servers_empty'] = listing.status_code == 200 and listing.json() == {'items': []}
            response = await admin.post('/api/v1/mcp/servers', json={
                'name': 'Empty-cache cold gate', 'config': {
                    'transport': 'stdio', 'command': 'python',
                    'args': [str(fixture / 'upstream.py'), str(events), str(control)],
                    'cwd': str(fixture)}})
            report['create_status'] = response.status_code
            assert response.status_code == 201
            item = response.json()
            report['before_pyc_count'] = len(list(fallback.rglob('*.pyc')))
            report['spawns_before_test'] = len(observed)
            report['prepared_manifest_present'] = any(root.rglob('*seed-manifest*'))
            done = asyncio.Event()

            async def discover():
                started = time.monotonic()
                try:
                    response = await admin.post(f"/api/v1/mcp/servers/{item['id']}/test",
                                                json={'expected_version': item['version']})
                    report['test_status'] = response.status_code
                    value = response.json()
                    report['error_code'] = value.get('error', {}).get('code')
                    if response.status_code == 200:
                        report['tested'] = value['tested']
                        report['enabled'] = value['enabled']
                        report['version'] = value['version']
                        report['tool_names'] = sorted(tool['name'] for tool in value['tools'])
                        report['selected_count'] = sum(tool['selected'] for tool in value['tools'])
                finally:
                    report['test_elapsed'] = time.monotonic() - started
                    done.set()

            async def health():
                maximum = 0.0
                statuses = []
                while not done.is_set() or not statuses:
                    scheduled = time.monotonic()
                    await asyncio.sleep(.1)
                    response = await admin.get('/health')
                    statuses.append(response.status_code)
                    maximum = max(maximum, time.monotonic() - scheduled)
                report['health_statuses'] = statuses
                report['health_max_delay'] = maximum

            await asyncio.gather(discover(), health())
    rows = [json.loads(line) for line in events.read_text().splitlines()] if events.exists() else []
    starts = [row for row in rows if row['event'] == 'start']
    report['start_count'] = len(starts)
    report['stop_count'] = sum(row['event'] == 'stop' for row in rows)
    report['observed_fallbacks'] = [row['paths']['PYTHONPYCACHEPREFIX'] for row in starts]
    report['expected_fallback'] = str(fallback)
    report['after_pyc_count'] = len(list(fallback.rglob('*.pyc')))
    report['target_unchanged'] = marker is None or (
        marker.read_bytes() == b'Cold gate: preserve target' and list(marker.parent.iterdir()) == [marker])
    report['link_preserved'] = link is None or link.is_symlink()
    pids = set(observed) | {row['pid'] for row in starts}
    deadline = time.monotonic() + 3
    alive = set(pids)
    while alive and time.monotonic() < deadline:
        for pid in tuple(alive):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                alive.remove(pid)
        if alive:
            await asyncio.sleep(.02)
    report['owned_pids'] = sorted(pids)
    report['alive_after_close'] = sorted(alive)


if __name__ == '__main__':
    root = Path(sys.argv[1])
    report = {'mode': sys.argv[2], 'dependency_preparation': False}
    recorder = observer(root)
    try:
        asyncio.run(run(root, sys.argv[2], report, recorder))
    except BaseException as error:
        report['probe_error_type'] = type(error).__name__
        raise
    finally:
        if recorder is not None:
            recorder.close()
        (root / 'report.json').write_text(json.dumps(report, sort_keys=True))
