"""Actual Streamable HTTP fixture and credential/OAuth/redirect boundaries."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import webbrowser

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastmcp import Client
import httpx
import pytest

from .conftest import FIXTURE, serve
from .helpers import BASE, create, error, gateway_name, get, write
from .helpers import gateway_tools

pytestmark=pytest.mark.loopback


def fixture_app(upstream):
    spec=importlib.util.spec_from_file_location('p2a_controlled_http_fixture',FIXTURE)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(upstream.events,upstream.control).http_app(path='/mcp')


async def test_real_streamable_http_discovery_and_gateway_client_transport(app_factory,data_dir,upstream):
    async with serve(fixture_app(upstream)) as upstream_url:
        app=app_factory(data_dir)
        async with serve(app) as gateway_url:
            async with httpx.AsyncClient(base_url=gateway_url,trust_env=False,timeout=15) as admin:
                response=await admin.post(BASE,json={'name':'HTTP fixture','config':{'transport':'streamable-http','url':upstream_url+'/mcp'}})
                assert response.status_code==201,response.text
                item=response.json()
                response=await admin.post(f"{BASE}/{item['id']}/test",json={'expected_version':item['version']})
                assert response.status_code==200,response.text
                item=response.json()
                response=await admin.put(f"{BASE}/{item['id']}/tools",json={'expected_version':item['version'],'selected_tools':['echo']})
                assert response.status_code==200
                item=response.json()
                response=await admin.put(f"{BASE}/{item['id']}/enabled",json={'expected_version':item['version'],'enabled':True})
                assert response.status_code==200
                item=response.json()
                async with Client(gateway_url+'/mcp') as left,Client(gateway_url+'/mcp') as right:
                    assert [tool.name for tool in await gateway_tools(left)]==[gateway_name(item)]
                    values=await asyncio.gather(left.call_tool(gateway_name(item),{'message':'http-left'}),right.call_tool(gateway_name(item),{'message':'http-right'}))
                    assert [value.data['message'] for value in values]==['http-left','http-right']
                    response=await admin.put(f"{BASE}/{item['id']}/enabled",json={'expected_version':item['version'],'enabled':False})
                    assert response.status_code==200
                    result=await left.call_tool(gateway_name(item),{'message':'revoked-http'},raise_on_error=False)
                    assert result.is_error


async def test_a_call_the_server_dropped_with_its_session_is_sent_once_more(app_factory,data_dir):
    sessions,attempts,ran,dropping=set(),[],[],[]
    upstream=FastAPI()
    @upstream.post('/mcp')
    async def mcp(request:Request):
        message=await request.json()
        method,number=message['method'],message.get('id')
        def answer(result,**headers):
            return JSONResponse({'jsonrpc':'2.0','id':number,'result':result},headers=headers)
        if method=='initialize':
            sessions.add(f's{len(attempts)}')
            return answer({'protocolVersion':'2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'x','version':'1'}},
                          **{'mcp-session-id':f's{len(attempts)}'})
        if method=='tools/call':
            attempts.append(message['params']['arguments']['n'])
        if request.headers.get('mcp-session-id') not in sessions or (dropping and method=='tools/call'):
            return JSONResponse({'jsonrpc':'2.0','id':number,'error':{'code':-32603,'message':'Session not found'}},status_code=404)
        if number is None:
            return Response(status_code=202)
        if method=='tools/list':
            return answer({'tools':[{'name':'count','inputSchema':{'type':'object'}}]})
        ran.append(message['params']['arguments']['n'])
        return answer({'content':[{'type':'text','text':'done'}]})
    async with serve(upstream) as url,serve(app_factory(data_dir)) as gateway:
        async with httpx.AsyncClient(base_url=gateway,trust_env=False,timeout=15) as admin,Client(gateway+'/mcp') as agent:
            item=(await admin.post(BASE,json={'name':'Drops','config':{'transport':'streamable-http','url':url+'/mcp'}})).json()
            item=(await admin.post(f"{BASE}/{item['id']}/test",json={'expected_version':item['version']})).json()
            async def call(n):
                return (await agent.call_tool(gateway_name(item,'count'),{'n':n},raise_on_error=False)).is_error
            assert not await call(1)
            sessions.clear()  # restarted, or the session sat unused too long
            assert not await call(2)
            assert (attempts,ran)==([1,2,2],[1,2])
            dropping.append(True)
            assert await call(3)  # sent once more, not forever
            assert (attempts,ran)==([1,2,2,3,3],[1,2])


@pytest.mark.parametrize('status',[401,403,307])
async def test_http_auth_redirect_failures_do_not_send_credentials_or_launch_oauth(client,upstream,monkeypatch,data_dir,status):
    calls=[]
    browser=[]
    monkeypatch.setattr(webbrowser,'open',lambda *a,**k:browser.append(True))
    import keyring
    for method in ('get_password','set_password','delete_password'):
        monkeypatch.setattr(keyring,method,lambda *a,**k:browser.append(True))
    app=FastAPI()
    @app.api_route('/RAW_URL_SECRET_SENTINEL',methods=['GET','POST','DELETE'])
    async def protected(request:Request):
        calls.append((request.url.path,dict(request.headers)))
        if status==307:
            return RedirectResponse('/must-not-follow',status_code=307)
        return JSONResponse({'upstream':'UPSTREAM_SECRET_SENTINEL'},status_code=status,
                            headers={'WWW-Authenticate':f'Bearer resource_metadata="{str(request.base_url).rstrip("/")}/oauth"'})
    @app.api_route('/must-not-follow',methods=['GET','POST'])
    async def redirected(request:Request):
        calls.append((request.url.path,dict(request.headers)))
        return JSONResponse({'status':'unexpected'})
    @app.api_route('/oauth',methods=['GET','POST'])
    async def oauth(request:Request):
        browser.append(True)
        return JSONResponse({'status':'unexpected'})
    async with serve(app) as url:
        for name in ('OPENAI_API_KEY','ANTHROPIC_API_KEY','P2A_TOKEN'):
            monkeypatch.setenv(name,'CREDENTIAL_SECRET_SENTINEL')
        # A loopback endpoint acting as an environment proxy must never be used.
        monkeypatch.setenv('HTTP_PROXY',url+'/must-not-follow')
        monkeypatch.setenv('HTTPS_PROXY',url+'/must-not-follow')
        monkeypatch.setenv('ALL_PROXY',url+'/must-not-follow')
        monkeypatch.setenv('NO_PROXY','')
        item=create(client,{'transport':'streamable-http','url':url+'/RAW_URL_SECRET_SENTINEL'})
        response=await asyncio.to_thread(client.post,f"{BASE}/{item['id']}/test",json={'expected_version':1})
        error(response,502,forbidden=(url,'RAW_URL_SECRET_SENTINEL','UPSTREAM_SECRET_SENTINEL','CREDENTIAL_SECRET_SENTINEL'))
        saved=get(client,item)
        assert saved['status']=='failed' and not saved['tested'] and saved['version']==2
    assert calls and all(path=='/RAW_URL_SECRET_SENTINEL' for path,_ in calls)
    for _,headers in calls:
        assert 'authorization' not in headers and 'cookie' not in headers
        assert 'CREDENTIAL_SECRET_SENTINEL' not in json.dumps(headers)
    assert not browser
    raw='\n'.join(path.read_text() for path in (data_dir/'logs').glob('*') if path.is_file())
    for marker in ('RAW_URL_SECRET_SENTINEL','UPSTREAM_SECRET_SENTINEL','CREDENTIAL_SECRET_SENTINEL'):
        assert marker not in raw
