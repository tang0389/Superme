"""Combined wall-clock budget, health and resource check in an isolated process."""
from __future__ import annotations

import asyncio
import gc
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
from fastmcp import Client

FIXTURE_DIRECTORY = Path(__file__).resolve().parent
assert FIXTURE_DIRECTORY.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
sys.path.insert(0, str(FIXTURE_DIRECTORY))
from fd_probe import descriptors,stable_snapshot,threads
from probe_diagnostics import observer


async def run(root,protocol='legacy',recorder=None):
    from subergar.app import create_app
    root=root.resolve()
    assert root.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
    control=root/'control.json'
    events=root/'events.jsonl'
    control.write_text(json.dumps({'init_delay':0,'pause_after_initialize':False,'protocol':protocol}))
    observed=[]
    real_popen=subprocess.Popen
    class ObservedPopen(real_popen):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            observed.append(self.pid)
            with events.open('a') as stream:
                stream.write(json.dumps({'event':'observed_spawn','pid':self.pid})+'\n')
    subprocess.Popen=ObservedPopen
    report={'protocol':protocol}
    app=create_app(data_dir=root/'data')
    if recorder is not None:
        recorder.attach_app(app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://localhost',trust_env=False) as admin:
            response=await admin.post('/api/v1/mcp/servers',json={'name':'Combined budget fixture','config':{
                'transport':'stdio','command':'python',
                'args':[str(Path(__file__).with_name('backpressure_upstream.py')),str(root)],'cwd':str(root)}})
            assert response.status_code==201,response.text
            item=response.json()
            for suffix,body,method in [('test',{},admin.post),('tools',{'selected_tools':['hold_input']},admin.put),
                                       ('enabled',{'enabled':True},admin.put)]:
                response=await method(f"/api/v1/mcp/servers/{item['id']}/{suffix}",
                    json={'expected_version':item['version'],**body})
                assert response.status_code==200,response.text
                item=response.json()
            assert item['tested'] and item['enabled']
            name=item['tools'][0]['gateway_name']
            control.write_text(json.dumps({'init_delay':4.5,'pause_after_initialize':True,'protocol':protocol}))
            async with Client(app.state.mcp) as gateway:
                assert [tool.name for tool in await gateway.list_tools()]==[name]
                was_enabled=gc.isenabled()
                gc.collect()
                gc.disable()
                try:
                    before,stable_before=await stable_snapshot()
                    baseline_threads=threads()
                    report.update(before=before,stable_before=stable_before,threads_before=baseline_threads,
                                  argument_bytes=4*1024*1024,initialization_delay=4.5)
                    finished=asyncio.Event()
                    started=time.monotonic()
                    async def calling():
                        try:
                            # This caller timeout exceeds the contract budget;
                            # it cannot turn slow backend cleanup into a pass.
                            result=await gateway.call_tool_mcp(name,{'text':'a'*(4*1024*1024)},timeout=25)
                        except BaseException as exc:
                            report.update(call_failed=True,error_type=type(exc).__name__)
                        else:
                            report['call_failed']=bool(result.is_error)
                        finally:
                            report['call_elapsed']=time.monotonic()-started
                            finished.set()
                    async def heartbeat():
                        maximum=0.0
                        statuses=[]
                        while not finished.is_set() or not statuses:
                            scheduled=time.monotonic()
                            await asyncio.sleep(.1)
                            response=await admin.get('/health')
                            maximum=max(maximum,time.monotonic()-scheduled)
                            statuses.append(response.status_code)
                        report.update(health_max_delay=maximum,health_statuses=statuses)
                    await asyncio.gather(heartbeat(),calling())
                    after,stable_after=await stable_snapshot(baseline_threads)
                    alive=[]
                    for pid in observed:
                        try:
                            os.kill(pid,0)
                        except ProcessLookupError:
                            pass
                        else:
                            alive.append(pid)
                    report.update(after=after,stable_after=stable_after,threads_after=threads(),
                                  gc_disabled_during_measurement=not gc.isenabled(),alive_after_call=alive)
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
        report=asyncio.run(run(root,sys.argv[2] if len(sys.argv)>2 else 'legacy',recorder))
        (root/'report.json').write_text(json.dumps(report,sort_keys=True),encoding='utf-8')
    finally:
        if recorder is not None:
            recorder.close()
