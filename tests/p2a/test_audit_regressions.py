"""Frozen audit regressions: define failures before inspecting any repair tree."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
import pytest

from .helpers import BASE, create, enabled, error, gateway_name, get, write
from .test_protocol_contract import gone

FIXTURES=Path(__file__).parent/'fixtures'


def owned_pids(events):
    """Only PIDs emitted by our own fixture scripts, never a process-name scan."""
    result=set()
    for event in events:
        if event.get('event') in {'start','helper_ready'}:
            result.add(event['pid'])
        if event.get('event')=='helper':
            result.add(event['helper_pid'])
    assert all(type(pid) is int and pid>1 and pid!=os.getpid() for pid in result)
    return result


def cleanup_pid(pid):
    for signum,timeout in [(signal.SIGTERM,.4),(signal.SIGKILL,1.5)]:
        try:
            os.kill(pid,signum)
        except ProcessLookupError:
            return
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:
                os.waitpid(pid,os.WNOHANG)
            except ChildProcessError:
                pass
            try:
                os.kill(pid,0)
            except ProcessLookupError:
                return
            time.sleep(.02)


async def test_disable_during_initialization_denies_request_before_tools_call(client,upstream):
    item=enabled(client,upstream)
    before=len(upstream.read('start'))
    upstream.set_control(init_delay=1.5)
    pending=None
    try:
        async with Client(client.app.state.mcp) as gateway:
            pending=asyncio.create_task(gateway.call_tool(gateway_name(item),
                {'message':'must-not-send-after-initialize'},raise_on_error=False,timeout=12))
            await upstream.wait('start',before+1)
            assert upstream.read('call')==[], 'The fixture must still be initializing'
            started=time.monotonic()
            disabled=await asyncio.to_thread(write,client,item,'enabled',{'enabled':False})
            assert not disabled['enabled'] and time.monotonic()-started<1
            assert upstream.read('call')==[]
            try:
                result=await pending
            except Exception:
                pass
            else:
                assert result.is_error, 'Initialization completed after disable but the call still succeeded'
            assert upstream.read('call')==[], 'A not-yet-sent request was issued after disable'
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
        if pending is not None:
            await asyncio.gather(pending,return_exceptions=True)
        for pid in owned_pids(upstream.read()):
            cleanup_pid(pid)


@pytest.mark.parametrize('mode',['test','call','cancel'])
async def test_normal_stdio_descendants_reaped_after_success_or_cancel(client,upstream,mode):
    pending=None
    try:
        if mode=='test':
            upstream.set_control(spawn_helper=True)
            item=create(client,upstream.config)
            result=await asyncio.to_thread(write,client,item,'test',{})
            assert result['tested']
        else:
            item=enabled(client,upstream)
            upstream.set_control(spawn_helper=True)
            async with Client(client.app.state.mcp) as gateway:
                pending=asyncio.create_task(gateway.call_tool(gateway_name(item),
                    {'message':f'helper-{mode}','delay':60 if mode=='cancel' else 0},timeout=20))
                await upstream.wait('helper_ready')
                await upstream.wait('call')
                if mode=='cancel':
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                else:
                    assert (await pending).data['message']=='helper-call'
        await upstream.wait('helper_ready')
        helpers=upstream.read('helper')
        assert len(helpers)==1
        starts=upstream.read('start')
        await gone(starts[-1]['pid'])
        # The helper has independent stdio and a 120-second workload. It must
        # be reclaimed by the gateway even when its MCP parent exits promptly.
        await gone(helpers[0]['helper_pid'],timeout=3)
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
        if pending is not None:
            await asyncio.gather(pending,return_exceptions=True)
        for pid in owned_pids(upstream.read()):
            cleanup_pid(pid)


@pytest.mark.parametrize('command,args',[
    ('python',['-m','pip','--version']),
    ('python3',['-m','uv','--version']),
    (sys.executable,['-m','pip','--version']),
    ('python',['-I','-m','pip','--version']),
])
def test_installer_module_entries_rejected_before_transport_or_process(client,monkeypatch,command,args):
    item=create(client,{'transport':'stdio','command':command,'args':args})
    attempts=[]
    def blocked_transport(*arguments,**keywords):
        attempts.append('transport')
        raise RuntimeError('Fixture prevented an installer transport from starting')
    def blocked_process(*arguments,**keywords):
        attempts.append('process')
        raise RuntimeError('Fixture prevented an installer process from starting')
    # Public SDK constructor plus process creation guard. No pip/uv command,
    # module, installer, network action or package operation can actually run.
    monkeypatch.setattr(StdioTransport,'__init__',blocked_transport)
    monkeypatch.setattr(subprocess,'Popen',blocked_process)
    monkeypatch.setattr(asyncio,'create_subprocess_exec',blocked_process)
    response=client.post(f"{BASE}/{item['id']}/test",json={'expected_version':item['version']})
    error(response,502,'unsupported_launcher')
    saved=get(client,item)
    assert saved['version']==item['version']+1 and not saved['tested'] and saved['status']=='failed'
    assert saved['last_error']['code']=='unsupported_launcher'
    assert attempts==[], 'A known installer module reached a transport/process constructor'


@pytest.mark.parametrize('direction',['input','output'])
def test_pathological_schema_validation_is_bounded_and_keeps_health_responsive(sandbox,direction):
    root=sandbox/f'schema-{direction}'
    root.mkdir()
    output=root/'stdout.txt'
    errors=root/'stderr.txt'
    process=None
    records=[]
    try:
        with output.open('w') as stdout,errors.open('w') as stderr:
            process=subprocess.Popen([sys.executable,str(FIXTURES/'schema_probe.py'),direction,str(root)],
                cwd=root,env=os.environ.copy(),stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
                start_new_session=True)
            try:
                process.wait(timeout=28)
            except subprocess.TimeoutExpired:
                pytest.fail('Isolated schema probe exceeded its 28-second OS-process hard deadline')
        assert process.returncode==0,errors.read_text()[-3000:]
        report=json.loads((root/'report.json').read_text())
        events=root/'events.jsonl'
        records=[json.loads(line) for line in events.read_text().splitlines()] if events.exists() else []
        assert report['health_status']==200
        assert report['discovery_elapsed']<=12.8
        if report['discovery_status']!=200:
            # An explicit bounded rejection during discovery is also safe;
            # silently dropping a schema or allowing invalid data is not.
            assert report['discovery_status'] in {502,504}
            assert report['discovery_version']==2 and report['discovery_tested'] is False
        else:
            assert report['health_elapsed']<=1.5,report
            assert report['health_samples']>=1
            assert report['call_elapsed']<=15.8,report
            assert report['call_failed'] is True, 'Invalid patterned input/output was silently accepted'
            if direction=='input':
                assert not any(event['event']=='call' for event in records)
        for pid in owned_pids(records):
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                try:
                    os.kill(pid,0)
                except ProcessLookupError:
                    break
                time.sleep(.03)
            else:
                pytest.fail('Isolated schema probe left an owned MCP process alive')
    finally:
        # The probe starts a dedicated session: this exact owned group covers
        # its own workers. MCP stdio sessions are recorded and cleaned by PID.
        if process is not None:
            try:
                os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=3)
        events=root/'events.jsonl'
        if events.exists():
            records=[json.loads(line) for line in events.read_text().splitlines()]
        for pid in owned_pids(records):
            cleanup_pid(pid)
