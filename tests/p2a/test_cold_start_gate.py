"""Cold discovery remains a gate independently of prepared business semantics."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

from .test_audit_regressions import cleanup_pid

PROBE = Path(__file__).parent / 'fixtures/cold_start_probe.py'


@pytest.mark.cold_gate
@pytest.mark.parametrize('mode', ['none', 'outside', 'symlink'])
def test_empty_fallback_new_store_first_fastmcp_discovery_is_bounded(sandbox, mode):
    root = sandbox / f'cold-start-{mode}'
    root.mkdir()
    process = None
    try:
        with (root / 'stdout.txt').open('w') as output, (root / 'stderr.txt').open('w') as errors:
            process = subprocess.Popen([sys.executable, str(PROBE), str(root), mode],
                cwd=root, env=os.environ.copy(), stdin=subprocess.DEVNULL,
                stdout=output, stderr=errors, start_new_session=True)
            try:
                process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                pytest.fail('Empty-cache FastMCP cold gate exceeded its 35-second outer hard deadline')
        report = json.loads((root / 'report.json').read_text())
        assert process.returncode == 0, report
        assert report['dependency_preparation'] is False
        assert report['new_store'] and report['initial_servers_empty']
        assert report['before_pyc_count'] == 0 and not report['prepared_manifest_present']
        assert report['spawns_before_test'] == 0
        assert report['create_status'] == 201 and report['test_status'] == 200, report
        # Preserve the frozen initialization-test wall-clock ceiling. Internal
        # initialization/test/schema deadlines and error mappings are unchanged.
        assert report['test_elapsed'] <= 12.8, report
        assert report['tested'] and not report['enabled'] and report['version'] == 2
        assert report['selected_count'] == 0
        assert report['tool_names'] == ['echo', 'fail', 'logical_error', 'mixed']
        assert report['start_count'] == report['stop_count'] == 1
        assert report['observed_fallbacks'] == [report['expected_fallback']]
        assert report['after_pyc_count'] > 0
        assert report['health_statuses'] and set(report['health_statuses']) == {200}
        assert report['health_max_delay'] <= 1.5, report
        assert report['target_unchanged'] and report['link_preserved']
        assert report['owned_pids'] and report['alive_after_close'] == [], report
    finally:
        if process is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=3)
        events = root / 'fixture/events.jsonl'
        if events.exists():
            rows = [json.loads(line) for line in events.read_text().splitlines()]
            for pid in {row['pid'] for row in rows if row['event'] in {'start', 'observed_spawn'}}:
                cleanup_pid(pid)
