"""Isolated product probe. The parent applies a hard OS-process deadline."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import time

import httpx

FIXTURE_DIRECTORY = Path(__file__).resolve().parent
assert FIXTURE_DIRECTORY.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
sys.path.insert(0, str(FIXTURE_DIRECTORY))
from probe_diagnostics import observer


async def run(direction,root,recorder=None):
    from subergar.app import create_app
    root=root.resolve()
    assert root.is_relative_to(Path('/Users/me/Desktop/workspace/Subergar'))
    events=root/'events.jsonl'
    report={'direction':direction}
    app=create_app(data_dir=root/'data')
    if recorder is not None:
        recorder.attach_app(app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://localhost',trust_env=False) as admin:
            response=await admin.post('/api/v1/mcp/servers',json={
                'name':'Bounded schema fixture','config':{'transport':'stdio','command':'python',
                'args':[str(Path(__file__).with_name('schema_upstream.py')),direction,str(events)],'cwd':str(root)}})
            assert response.status_code==201,response.text
            item=response.json()
            started=time.monotonic()
            response=await admin.post(f"/api/v1/mcp/servers/{item['id']}/test",json={'expected_version':item['version']})
            report['discovery_elapsed']=time.monotonic()-started
            report['discovery_status']=response.status_code
            if response.status_code!=200:
                saved=(await admin.get(f"/api/v1/mcp/servers/{item['id']}")).json()
                report.update(discovery_version=saved['version'],discovery_tested=saved['tested'],
                              discovery_error=response.json()['error']['code'])
                report['health_status']=(await admin.get('/health')).status_code
                return report
            item=response.json()
            for suffix,payload in [('tools',{'selected_tools':['schema_probe']}),('enabled',{'enabled':True})]:
                response=await admin.put(f"/api/v1/mcp/servers/{item['id']}/{suffix}",json={'expected_version':item['version'],**payload})
                assert response.status_code==200,response.text
                item=response.json()
            name=next(tool['gateway_name'] for tool in item['tools'] if tool['name']=='schema_probe')
            started=time.monotonic()
            finished=asyncio.Event()
            async def calling():
                try:
                    # This official public FastMCP entry still traverses the
                    # actual gateway and upstream SDK, with no downstream SDK
                    # output validator that could confound service latency.
                    value=await app.state.mcp.call_tool(name,{'value':'a'*29+'!' if direction=='input' else 'safe'})
                except Exception as exc:
                    report['call_error_type']=type(exc).__name__
                    report['call_failed']=True
                else:
                    report['call_failed']=bool(value.is_error)
                report['call_elapsed']=time.monotonic()-started
                finished.set()
            async def health():
                maximum=0.0
                samples=0
                while not finished.is_set() or samples==0:
                    scheduled=time.monotonic()
                    await asyncio.sleep(.1)
                    response=await admin.get('/health')
                    report['health_status']=response.status_code
                    maximum=max(maximum,time.monotonic()-scheduled)
                    samples+=1
                report['health_elapsed']=maximum
                report['health_samples']=samples
            await asyncio.gather(health(),calling())
    return report


if __name__=='__main__':
    direction=sys.argv[1]
    root=Path(sys.argv[2])
    recorder=observer(root)
    try:
        report=asyncio.run(run(direction,root,recorder))
        (root/'report.json').write_text(json.dumps(report,sort_keys=True),encoding='utf-8')
    finally:
        if recorder is not None:
            recorder.close()
