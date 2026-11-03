"""Real FastMCP clients plus project-owned stdio processes; no real agent/provider."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import time

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
import pytest

from .helpers import BASE, create, enabled, error, gateway_name, get, server, discover, write
from .helpers import gateway_tools


async def gone(pid, timeout=5):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            os.kill(pid,0)
        except ProcessLookupError:
            return
        await asyncio.sleep(.04)
    pytest.fail(f'Owned stdio PID {pid} remained alive after connection ended')


async def rejected(client,name,args=None):
    try:
        result=await client.call_tool(name,args or {},raise_on_error=False,timeout=5)
    except Exception:
        return
    assert result.is_error, 'Revoked cached invocation returned successful content'


async def test_fixture_itself_exercises_actual_library_stdio_and_content(upstream):
    """Fixture self-test is independent of Superme implementation."""
    transport=StdioTransport(command=os.sys.executable,args=upstream.config['args'],
                             cwd=upstream.config['cwd'],env=os.environ.copy(),keep_alive=False)
    async with Client(transport) as direct:
        names={tool.name for tool in await gateway_tools(direct)}
        assert names=={'echo','mixed','logical_error','fail'}
        result=await direct.call_tool('echo',{'message':'self-test'})
        assert result.data['message']=='self-test'
        mixed=await direct.call_tool('mixed')
        assert {block.type for block in mixed.content}=={'text','image','resource_link'}
        assert mixed.structured_content=={'source':'fixture'}
        refusal=await direct.call_tool('logical_error',raise_on_error=False)
        assert refusal.is_error and refusal.structured_content=={'reason':'fixture'}
    await gone(upstream.read('start')[-1]['pid'])


async def test_discovery_preserves_schemas_and_gateway_exposes_selected_only(client,upstream):
    item=discover(client,upstream)
    assert item['last_test_at'] and item['last_error'] is None
    assert {tool['name'] for tool in item['tools']}=={'echo','mixed','logical_error','fail'}
    echo=next(tool for tool in item['tools'] if tool['name']=='echo')
    assert echo['input_schema']['properties']['message']['type']=='string'
    assert 'message' in echo['input_schema']['required']
    assert echo['output_schema']['type']=='object'
    starts=len(upstream.read('start'))
    async with Client(client.app.state.mcp) as gateway:
        item=write(client,item,'tools',{'selected_tools':[]})  # P9: the first discovery exposed every tool; start from none
        assert await gateway_tools(gateway)==[]
        item=write(client,item,'tools',{'selected_tools':['echo']})
        assert await gateway_tools(gateway)==[]
        item=write(client,item,'enabled',{'enabled':True})
        tools=await gateway_tools(gateway)
        assert len(upstream.read('start'))==starts, 'Selection, enable and discovery must not connect upstream'
        assert [tool.name for tool in tools]==[gateway_name(item)]
        assert tools[0].input_schema==echo['input_schema']
        assert tools[0].output_schema==echo['output_schema']
        result=await gateway.call_tool(gateway_name(item),{'message':'真实 stdio 结果'})
        assert result.data['message']=='真实 stdio 结果'
    for event in upstream.read('start'):
        await gone(event['pid'])


async def test_two_downstream_clients_get_independent_concurrent_upstream_sessions(client,upstream):
    item=enabled(client,upstream)
    async with Client(client.app.state.mcp) as left, Client(client.app.state.mcp) as right:
        results=await asyncio.gather(
            left.call_tool(gateway_name(item),{'message':'left','delay':.25}),
            right.call_tool(gateway_name(item),{'message':'right','delay':.25}))
        assert [result.data['message'] for result in results]==['left','right']
        assert results[0].data['instance']!=results[1].data['instance']
        next_result=await left.call_tool(gateway_name(item),{'message':'again'})
        assert next_result.data['instance'] not in {result.data['instance'] for result in results}
    assert len(upstream.read('call'))==3
    for event in upstream.read('start'):
        await gone(event['pid'])


async def test_namespaces_stable_unique_and_schema_survives_same_server_names(client,upstream):
    first=enabled(client,upstream)
    second=enabled(client,upstream)
    assert first['name']==second['name']
    assert gateway_name(first)!=gateway_name(second)
    async with Client(client.app.state.mcp) as gateway:
        names={tool.name for tool in await gateway_tools(gateway)}
        assert names=={gateway_name(first),gateway_name(second)}
        assert all(re.fullmatch(r'[A-Za-z0-9_-]{1,64}',name) for name in names)


@pytest.mark.parametrize('change',['disable','unselect','delete','config'])
async def test_old_client_cached_tool_denied_without_spawning_after_revocation(client,upstream,change):
    item=enabled(client,upstream)
    async with Client(client.app.state.mcp) as cached:
        old=(await gateway_tools(cached))[0]
        old_object=await client.app.state.mcp.get_tool(old.name)
        assert old_object is not None
        before=len(upstream.read('start'))
        if change=='disable':
            write(client,item,'enabled',{'enabled':False})
        elif change=='unselect':
            saved=write(client,item,'tools',{'selected_tools':[]})
            assert not saved['enabled']
        elif change=='delete':
            assert client.delete(f"{BASE}/{item['id']}",params={'expected_version':item['version']}).status_code==204
        else:
            response=client.patch(f"{BASE}/{item['id']}",json={'expected_version':item['version'],'config':{**upstream.config,'args':upstream.config['args']+['new']}})
            assert response.status_code==200
        assert await gateway_tools(cached)==[]
        await rejected(cached,old.name,{'message':'must-not-send'})
        try:
            result=await old_object.run({'message':'cached-object-must-not-send'})
        except Exception:
            pass
        else:
            assert result.is_error, 'A cached FastMCP Tool object bypassed current policy'
        assert len(upstream.read('start'))==before
        assert upstream.read('call')==[]


async def test_protocol_result_keeps_text_structured_image_resource_link_and_business_error(client,upstream):
    item=enabled(client,upstream,names=('mixed','logical_error'))
    async with Client(client.app.state.mcp) as gateway:
        mixed=await gateway.call_tool(gateway_name(item,'mixed'))
        assert not mixed.is_error
        assert mixed.structured_content=={'source':'fixture'}
        assert {block.type for block in mixed.content}=={'text','image','resource_link'}
        assert next(block.text for block in mixed.content if block.type=='text')=='<b>literal upstream text</b>'
        assert next(block.data for block in mixed.content if block.type=='image')=='iVBORw0KGgo='
        assert str(next(block.uri for block in mixed.content if block.type=='resource_link'))=='https://example.invalid/fixture'
        refusal=await gateway.call_tool(gateway_name(item,'logical_error'),raise_on_error=False)
        assert refusal.is_error
        assert refusal.structured_content=={'reason':'fixture'}
        assert refusal.content[0].text=='Controlled business refusal'
    saved=get(client,item)
    assert saved['tested'] and saved['enabled'] and saved['last_error'] is None


async def test_retest_same_description_preserves_selection_changed_description_revokes(client,upstream):
    item=enabled(client,upstream)
    item=write(client,item,'test',{})
    assert next(tool for tool in item['tools'] if tool['name']=='echo')['selected']
    upstream.set_control(revision=2)
    item=write(client,item,'test',{})
    assert not next(tool for tool in item['tools'] if tool['name']=='echo')['selected']
    async with Client(client.app.state.mcp) as gateway:
        assert await gateway_tools(gateway)==[]
        await rejected(gateway,gateway_name(item),{'message':'changed-schema-old-cache'})


async def test_close_during_slow_test_returns_immediately_and_late_test_cannot_overwrite(client,upstream):
    item=create(client,upstream.config)
    upstream.set_control(init_delay=1.5)
    pending=asyncio.create_task(asyncio.to_thread(client.post,f"{BASE}/{item['id']}/test",json={'expected_version':1}))
    await upstream.wait('start')
    start=time.monotonic()
    disabled=await asyncio.to_thread(write,client,item,'enabled',{'enabled':False})
    assert time.monotonic()-start<1, 'Closing waited for upstream operation or a SQLite transaction'
    error(await pending,409,'version_conflict')
    assert get(client,disabled)==disabled
    assert disabled['tested'] is False
    await gone(upstream.read('start')[-1]['pid'])


@pytest.mark.parametrize('change',['edit','delete'])
async def test_late_test_cannot_restore_edited_or_deleted_configuration(client,upstream,change):
    item=create(client,upstream.config)
    upstream.set_control(init_delay=1.5)
    pending=asyncio.create_task(asyncio.to_thread(client.post,f"{BASE}/{item['id']}/test",json={'expected_version':1}))
    await upstream.wait('start')
    if change=='edit':
        response=client.patch(f"{BASE}/{item['id']}",json={'expected_version':1,'config':{**upstream.config,'args':upstream.config['args']+['edited']}})
        assert response.status_code==200
        saved=response.json()
    else:
        assert client.delete(f"{BASE}/{item['id']}",params={'expected_version':1}).status_code==204
    error(await pending,409)
    if change=='edit':
        assert get(client,item)==saved
    else:
        error(client.get(f"{BASE}/{item['id']}"),404)


async def test_global_limit_four_rechecks_queued_policy_after_disable(client,upstream):
    item=enabled(client,upstream)
    async with Client(client.app.state.mcp) as gateway:
        running=[asyncio.create_task(gateway.call_tool(gateway_name(item),{'message':f'entered-{i}','delay':2},timeout=12)) for i in range(4)]
        await upstream.wait('call',4)
        queued=asyncio.create_task(gateway.call_tool(gateway_name(item),{'message':'queued-must-not-send'},raise_on_error=False,timeout=12))
        await asyncio.sleep(.15)
        assert len(upstream.read('call'))==4
        item=write(client,item,'enabled',{'enabled':False})
        results=await asyncio.gather(*running)
        assert all(not result.is_error for result in results), 'Already-entered calls may finish on close'
        try:
            queued_result=await queued
        except Exception:
            pass
        else:
            assert queued_result.is_error
        assert len(upstream.read('call'))==4
        assert (await asyncio.to_thread(client.get,'/health')).status_code==200


async def test_cancelled_tool_reaps_owned_process_and_leaves_healthy_backend(client,upstream):
    item=enabled(client,upstream)
    async with Client(client.app.state.mcp) as gateway:
        pending=asyncio.create_task(gateway.call_tool(gateway_name(item),{'message':'cancel-me','delay':60},timeout=20))
        calls=await upstream.wait('call')
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        await gone(calls[-1]['pid'],timeout=6)
    assert client.get('/health').status_code==200


async def test_test_initialization_timeout_is_bounded_persisted_and_reaps_process(client,upstream,monkeypatch):
    # Product default is 30s (CORE_SCOPE §4); the bound/persist/reap assertions use a short budget.
    from superme.core import mcp_manager
    monkeypatch.setattr(mcp_manager,'TEST_TIMEOUT',3.0)
    item=create(client,upstream.config)
    upstream.set_control(init_delay=60)
    start=time.monotonic()
    response=await asyncio.to_thread(client.post,f"{BASE}/{item['id']}/test",json={'expected_version':1})
    error(response,504,forbidden=(str(upstream.script),str(upstream.control),'TimeoutError'))
    assert time.monotonic()-start<=12.8
    saved=get(client,item)
    assert saved['version']==2 and not saved['tested'] and saved['status']=='failed'
    assert saved['last_error']
    await gone(upstream.read('start')[-1]['pid'])


async def test_call_timeout_is_bounded_and_reaps_subprocess(client,upstream,monkeypatch):
    # Product default is 60s (CORE_SCOPE §4); the bound/reap assertions use a short budget.
    from superme.core import mcp_manager
    monkeypatch.setattr(mcp_manager,'CALL_TIMEOUT',3.0)
    item=enabled(client,upstream)
    async with Client(client.app.state.mcp) as gateway:
        start=time.monotonic()
        await rejected_with_timeout(gateway,gateway_name(item),{'message':'timeout-me','delay':60})
        assert time.monotonic()-start<=15.8
    await gone(upstream.read('call')[-1]['pid'])
    assert client.get('/health').status_code==200


async def rejected_with_timeout(gateway,name,args):
    try:
        result=await gateway.call_tool(name,args,raise_on_error=False,timeout=18)
    except Exception:
        return
    assert result.is_error


async def test_provider_credentials_not_inherited_and_child_tmp_paths_are_project_local(client,upstream,monkeypatch):
    for name in ('OPENAI_API_KEY','ANTHROPIC_API_KEY','AWS_SECRET_ACCESS_KEY','P2A_TOKEN'):
        monkeypatch.setenv(name,'PROVIDER_SECRET_SENTINEL')
    discover(client,upstream)
    start=upstream.read('start')[-1]
    assert not any(start['secrets'].values())
    project=Path(__file__).resolve().parents[2].resolve()
    for value in start['paths'].values():
        assert value and Path(value).resolve().is_relative_to(project)


def test_test_failure_safe_persisted_and_retry_uses_new_version(client,upstream,data_dir):
    item=create(client,upstream.config)
    upstream.set_control(fail_start=True)
    response=client.post(f"{BASE}/{item['id']}/test",json={'expected_version':1})
    error(response,502,forbidden=('UPSTREAM_EXCEPTION_SECRET_SENTINEL',str(upstream.script),'RuntimeError','Traceback'))
    saved=get(client,item)
    assert saved['version']==2 and saved['status']=='failed' and not saved['tested']
    assert saved['last_error'] and 'UPSTREAM_EXCEPTION_SECRET_SENTINEL' not in json.dumps(saved['last_error'])
    error(client.post(f"{BASE}/{item['id']}/test",json={'expected_version':1}),409,'version_conflict')
    upstream.set_control()
    recovered=write(client,saved,'test',{})
    assert recovered['tested'] and recovered['last_error'] is None
    assert client.get('/health').status_code==200
    raw='\n'.join(path.read_text() for path in (data_dir/'logs').glob('*') if path.is_file())
    assert 'UPSTREAM_EXCEPTION_SECRET_SENTINEL' not in raw
    assert str(upstream.script) not in raw


async def test_failed_retest_revokes_current_gateway_even_when_previously_ready(client,upstream):
    item=enabled(client,upstream)
    async with Client(client.app.state.mcp) as cached:
        await gateway_tools(cached)
        upstream.set_control(fail_start=True)
        response=await asyncio.to_thread(client.post,f"{BASE}/{item['id']}/test",json={'expected_version':item['version']})
        error(response,502)
        saved=get(client,item)
        assert not saved['tested'] and saved['status']=='failed'
        assert await gateway_tools(cached)==[]
        before=len(upstream.read('start'))
        await rejected(cached,gateway_name(item),{'message':'after-failed-retest'})
        assert len(upstream.read('start'))==before


async def test_application_shutdown_cancels_owned_slow_process(app_factory,data_dir,upstream):
    # The ASGI lifespan and MCP request share the deployment event loop. A
    # synchronous TestClient would put lifespan on another thread/loop.
    import httpx
    app=app_factory(data_dir)
    lifetime=app.router.lifespan_context(app)
    await lifetime.__aenter__()
    closed=False
    pending=None
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://localhost',trust_env=False) as admin:
            response=await admin.post(BASE,json={'name':'shutdown fixture','config':upstream.config})
            assert response.status_code==201,response.text
            item=response.json()
            for suffix,payload,method in [('test',{},admin.post),
                    ('tools',{'selected_tools':['echo']},admin.put),
                    ('enabled',{'enabled':True},admin.put)]:
                response=await method(f"{BASE}/{item['id']}/{suffix}",json={'expected_version':item['version'],**payload})
                assert response.status_code==200,response.text
                item=response.json()
        async def calling():
            async with Client(app.state.mcp) as gateway:
                return await gateway.call_tool(gateway_name(item),
                    {'message':'shutdown-me','delay':60},raise_on_error=False,timeout=20)
        pending=asyncio.create_task(calling())
        calls=await upstream.wait('call')
        async with asyncio.timeout(18):
            await lifetime.__aexit__(None,None,None)
        closed=True
        await gone(calls[-1]['pid'])
        try:
            result=await asyncio.wait_for(pending,timeout=3)
        except (Exception,asyncio.CancelledError):
            pass
        else:
            assert result.is_error
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
        if pending is not None:
            await asyncio.gather(pending,return_exceptions=True)
        if not closed:
            await lifetime.__aexit__(None,None,None)
