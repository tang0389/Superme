"""Initialization, stdin backpressure and courtesy cleanup share one total budget."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

from .test_audit_regressions import cleanup_pid

FIXTURE=Path(__file__).parent/'fixtures/budget_probe.py'


@pytest.mark.parametrize('protocol',['legacy','modern'])
def test_combined_initialization_backpressure_and_cleanup_stays_within_call_budget(sandbox,protocol):
    root=sandbox/f'combined-budget-{protocol}'
    root.mkdir()
    process=None
    try:
        with (root/'stdout.txt').open('w') as output,(root/'stderr.txt').open('w') as errors:
            process=subprocess.Popen([sys.executable,str(FIXTURE),str(root),protocol],cwd=root,env=os.environ.copy(),
                stdin=subprocess.DEVNULL,stdout=output,stderr=errors,start_new_session=True)
            try:
                process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                pytest.fail('Combined-budget probe exceeded its 35-second outer hard deadline')
        assert process.returncode==0,(root/'stderr.txt').read_text()[-3000:]
        report=json.loads((root/'report.json').read_text())
        records=[json.loads(line) for line in (root/'events.jsonl').read_text().splitlines()]
        assert any(row['event']=='start' and row['delay']==0 and not row['pause'] for row in records)
        assert any(row['event']=='start' and row['delay']==4.5 and row['pause'] for row in records)
        assert report['argument_bytes']==4*1024*1024
        assert report['protocol']==protocol
        if protocol=='modern':
            initialized=[row for row in records if row['event']=='initialized']
            assert initialized and all(row.get('protocol')=='modern' for row in initialized),records
        assert not any(row['event']=='call' for row in records),'The paused fixture must not consume tools/call'
        assert report['call_failed'] is True,'A service that never reads tools/call cannot return a valid result'
        assert report['call_elapsed']<=15.0,report
        assert report['health_statuses'] and set(report['health_statuses'])=={200}
        assert report['health_max_delay']<=1.5,report
        assert report['gc_disabled_during_measurement'] is True
        assert report['stable_before'] and report['stable_after'],report
        assert report['threads_before']==report['threads_after'],report
        assert report['alive_after_call']==[],report
        assert len(report['after'])==len(report['before']),report
    finally:
        if process is not None:
            try:
                os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=3)
        events=root/'events.jsonl'
        if events.exists():
            pids={row['pid'] for row in map(json.loads,events.read_text().splitlines())
                  if row['event'] in {'start','observed_spawn'}}
            for pid in pids:
                cleanup_pid(pid)
