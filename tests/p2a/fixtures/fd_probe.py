"""Measure deterministic session FD closure in an isolated process, without GC help."""
from __future__ import annotations

import asyncio
import gc
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
import time

import httpx
from fastmcp import Client

FIXTURE_DIRECTORY = Path(__file__).resolve().parent
assert FIXTURE_DIRECTORY.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
sys.path.insert(0, str(FIXTURE_DIRECTORY))
from probe_diagnostics import observer


def descriptors():
    result={}
    # This fresh process inherits only 0/1/2, and allocates a small number of
    # handles. fstat opens no directory/descriptor while counting actual FDs.
    for fd in range(4096):
        try:
            info=os.fstat(fd)
        except OSError:
            continue
        result[str(fd)]={'kind':stat.S_IFMT(info.st_mode),'inode':info.st_ino}
    return result


def threads():
    return sorted((thread.ident,thread.name) for thread in threading.enumerate())


async def stable_snapshot(expected_threads=None):
    previous=descriptors()
    deadline=time.monotonic()+1.5
    while time.monotonic()<deadline:
        await asyncio.sleep(.1)
        current=descriptors()
        if current==previous and (expected_threads is None or threads()==expected_threads):
            return current,True
        previous=current
    return previous,False


async def run(root,tail,recorder=None):
    from subergar.app import create_app
    root=root.resolve()
    assert root.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
    events=root/'events.jsonl'
    payload=root/'fixture.json'
    payload.write_text(json.dumps({'tools':[{'name':'fd_tail','description':'Finite trailing output',
        'inputSchema':{'type':'object','properties':{}}}],'result':{'ok':True},'stdout_tail_bytes':tail}))
    real_popen=subprocess.Popen
    class ObservedPopen(real_popen):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            with events.open('a') as stream:
                stream.write(json.dumps({'event':'observed_spawn','pid':self.pid})+'\n')
    subprocess.Popen=ObservedPopen
    report={'tail_bytes':tail}
    app=create_app(data_dir=root/'data')
    if recorder is not None:
        recorder.attach_app(app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://localhost',trust_env=False) as admin:
            response=await admin.post('/api/v1/mcp/servers',json={'name':'FD closure fixture','config':{
                'transport':'stdio','command':'python','args':[str(Path(__file__).with_name('contract_upstream.py')),
                str(events),str(payload)],'cwd':str(root)}})
            assert response.status_code==201,response.text
            item=response.json()
            for suffix,body,method in [('test',{},admin.post),('tools',{'selected_tools':['fd_tail']},admin.put),
                                       ('enabled',{'enabled':True},admin.put)]:
                response=await method(f"/api/v1/mcp/servers/{item['id']}/{suffix}",
                    json={'expected_version':item['version'],**body})
                assert response.status_code==200,response.text
                item=response.json()
            name=item['tools'][0]['gateway_name']
            async with Client(app.state.mcp) as gateway:
                assert [tool.name for tool in await gateway.list_tools()]==[name]
                was_enabled=gc.isenabled()
                gc.collect()
                gc.disable()
                try:
                    before,stable_before=await stable_snapshot()
                    thread_baseline=threads()
                    started=time.monotonic()
                    try:
                        result=await gateway.call_tool_mcp(name,{})
                    except Exception as exc:
                        report.update(call_ok=False,error_type=type(exc).__name__)
                    else:
                        report['call_ok']=not result.is_error and result.structured_content=={'ok':True}
                    report['call_elapsed']=time.monotonic()-started
                    after,stable_after=await stable_snapshot(thread_baseline)
                    report.update(before=before,after=after,stable_before=stable_before,
                                  stable_after=stable_after,threads_before=thread_baseline,threads_after=threads(),
                                  gc_disabled_during_measurement=not gc.isenabled())
                    # Diagnostic only. Passing requires closure before this GC.
                    report['explicit_gc_collected']=gc.collect()
                    await asyncio.sleep(.1)
                    report['after_explicit_gc']=descriptors()
                finally:
                    if was_enabled:
                        gc.enable()
    return report


if __name__=='__main__':
    root=Path(sys.argv[1])
    recorder=observer(root)
    try:
        report=asyncio.run(run(root,int(sys.argv[2]),recorder))
        (root/'report.json').write_text(json.dumps(report,sort_keys=True),encoding='utf-8')
    finally:
        if recorder is not None:
            recorder.close()
