"""Frozen BOUNDARY-3 tests. No real signal/probe reaches a synthetic target."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

from .helpers import BASE, create, error, get, server
from .test_audit_regressions import cleanup_pid,owned_pids
from .test_protocol_contract import gone

FIXTURE=Path(__file__).parent/'fixtures/contract_upstream.py'
SYNTHETIC_GROUP=2147483000
_synthetic_recorder=None
_audit_installed=False


def install_synthetic_audit_guard():
    global _audit_installed
    if _audit_installed:
        return
    def guard(event,args):
        # Python audit hooks run before the OS syscall, even if application
        # code cached an alias to the original os.killpg before monkeypatching.
        if event=='os.killpg' and args[0]==SYNTHETIC_GROUP:
            if _synthetic_recorder is not None:
                _synthetic_recorder.append({'group':args[0],'signal':int(args[1]),'via':'audit'})
            raise ProcessLookupError()
    sys.addaudithook(guard)
    _audit_installed=True


def read_events(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize('mode',['delete','rewrite'])
async def test_upstream_writable_marker_cannot_remove_or_redirect_owned_cleanup(client,sandbox,monkeypatch,mode):
    global _synthetic_recorder
    root=sandbox/f'marker-{mode}'
    root.mkdir()
    events=root/'events.jsonl'
    config=root/'fixture.json'
    config.write_text(json.dumps({'spawn_helper':True,'marker_mode':mode,
        'synthetic_group':SYNTHETIC_GROUP,'tools':[{'name':'marker_echo',
        'description':'Owned marker fixture','inputSchema':{'type':'object','properties':{}}}]}))
    processes=[]
    groups=set()
    synthetic=[]
    _synthetic_recorder=synthetic
    install_synthetic_audit_guard()
    foreign=[]
    real_popen=subprocess.Popen
    real_killpg=os.killpg
    forbidden={os.getpid(),os.getpgrp(),os.getpgid(os.getppid())}
    class ObservedPopen(real_popen):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            processes.append(self)
            try:
                group=os.getpgid(self.pid)
            except ProcessLookupError:
                return
            if group==self.pid:
                groups.add(group)
    def guarded_signal(group,signum):
        # Both nonzero signals and signal-0 existence probes to this synthetic
        # group are intercepted, never passed to the operating system.
        if group==SYNTHETIC_GROUP:
            synthetic.append({'group':group,'signal':int(signum)})
            if signum==0:
                raise ProcessLookupError()
            return
        # A repaired bridge may own a group through a supervisor rather than
        # directly through Popen. Our fixed fixture/helper records its exact
        # PID; query that owned live PID through the kernel to allow its group.
        # Marker contents never participate in this ownership decision.
        if group not in groups:
            for pid in owned_pids(read_events(events)):
                try:
                    actual=os.getpgid(pid)
                except ProcessLookupError:
                    continue
                if actual==group:
                    groups.add(actual)
        # Actual signals are permitted only to independently known owned groups.
        if group in forbidden or group not in groups:
            foreign.append({'group':group,'signal':int(signum)})
            raise ProcessLookupError()
        return real_killpg(group,signum)
    monkeypatch.setattr(subprocess,'Popen',ObservedPopen)
    monkeypatch.setattr(os,'killpg',guarded_signal)
    try:
        item=create(client,{'transport':'stdio','command':'python',
            'args':[str(FIXTURE),str(events),str(config)],'cwd':str(root)})
        response=client.post(f"{BASE}/{item['id']}/test",json={'expected_version':1})
        records=read_events(events)
        attempts=[record for record in records if record['event']=='marker_attempt']
        assert len(attempts)==1,'The owned fixture must reach its TMPDIR marker attempt'
        assert attempts[0]['preserved_nonce'] is True
        assert len([record for record in records if record['event']=='helper_ready'])==1
        # A bounded safe error is acceptable for a server that modifies runtime
        # metadata. The authority and reclamation guarantees hold in either case.
        assert response.status_code in {200,502,504},response.text
        if response.status_code==200:
            assert server(response.json(),2)['tested']
        else:
            error(response,response.status_code)
            saved=get(client,item)
            assert saved['version']==2 and not saved['tested']
        assert synthetic==[],f'Untrusted marker redirected group authority: {synthetic}'
        assert foreign==[],f'A non-owned group was targeted: {foreign}'
        for pid in owned_pids(records):
            await gone(pid,timeout=3)
    finally:
        # Only exact recorded fixture/helper PIDs and actual subprocess objects
        # created in this test are eligible for emergency cleanup.
        for pid in owned_pids(read_events(events)):
            cleanup_pid(pid)
        for process in processes:
            if process.poll() is None:
                cleanup_pid(process.pid)
        _synthetic_recorder=None
