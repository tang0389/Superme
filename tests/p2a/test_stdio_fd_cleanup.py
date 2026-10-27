"""Finite stdout tails must not leave pipes open after successful tool sessions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from .test_audit_regressions import cleanup_pid

FIXTURE=Path(__file__).parent/'fixtures/fd_probe.py'


@pytest.mark.parametrize('tail_bytes',[0,4*1024*1024],ids=['ordinary-result','finite-4MiB-tail'])
def test_successful_session_closes_fds_without_waiting_for_gc(sandbox,tail_bytes):
    root=sandbox/f'fd-{tail_bytes}'
    root.mkdir()
    process=None
    pids=set()
    try:
        with (root/'stdout.txt').open('w') as output,(root/'stderr.txt').open('w') as errors:
            process=subprocess.Popen([sys.executable,str(FIXTURE),str(root),str(tail_bytes)],
                cwd=root,env=os.environ.copy(),stdin=subprocess.DEVNULL,stdout=output,stderr=errors,
                start_new_session=True)
            try:
                process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                pytest.fail('Isolated finite-output FD probe exceeded its 35-second hard deadline')
        assert process.returncode==0,(root/'stderr.txt').read_text()[-3000:]
        report=json.loads((root/'report.json').read_text())
        records=[json.loads(line) for line in (root/'events.jsonl').read_text().splitlines()]
        pids={row['pid'] for row in records if row['event'] in {'start','observed_spawn'}}
        assert report['call_ok'] is True,report
        assert report['call_elapsed']<=15.8,report
        assert report['gc_disabled_during_measurement'] is True
        assert report['stable_before'] and report['stable_after'],report
        assert report['threads_before']==report['threads_after'],report
        assert len([row for row in records if row['event']=='call'])==1
        if tail_bytes:
            assert any(row['event']=='tail_start' and row['bytes']==tail_bytes for row in records)
        for pid in pids:
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                try:
                    os.kill(pid,0)
                except ProcessLookupError:
                    break
                time.sleep(.02)
            else:
                pytest.fail('The finite-output probe left an owned process alive')
        assert len(report['after'])==len(report['before']),{
            'before':report['before'],'after':report['after'],
            'after_explicit_gc':report['after_explicit_gc'],
            'message':'The session requires GC to release an FD instead of closing it deterministically'}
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
