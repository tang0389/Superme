"""Real TCP provider fixture behind a real TCP gateway; run once outside the sandbox by the user."""
from __future__ import annotations

import asyncio
import time

from fastmcp import Client
import httpx2
import pytest

from .conftest import serve
from .fixtures.provider import SSE
from .helpers import BASE, CREDENTIALS, SAMPLE, SECRET, endpoint, gateway_name
from .helpers import gateway_tools

pytestmark = pytest.mark.loopback

async def register(admin, provider_url, endpoints):
    response = await admin.post(CREDENTIALS, json={'name':'loopback key','secret':SECRET})
    assert response.status_code == 201, response.text
    response = await admin.post(BASE, json={'name':'loopback provider','base_url':provider_url,
                                            'auth':{'type':'bearer','credential_id':response.json()['id']},'endpoints':endpoints})
    for method, suffix, payload in ((admin.post, '/test', {'endpoint':endpoints[0]['name']}), (admin.put, '/enabled', {'enabled':True})):
        assert response.status_code in (200, 201), response.text
        item = response.json()
        response = await method(f"{BASE}/{item['id']}{suffix}", json={'expected_version':item['version'], **payload})
    assert response.status_code == 200, response.text
    return response.json()

async def test_real_tcp_provider_through_real_tcp_gateway(app_factory, data_dir, provider, monkeypatch):
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    provider.auth = ('bearer', SECRET)
    async with serve(provider.app) as provider_url, serve(app_factory(data_dir, transport=None)) as gateway_url:
        async with httpx2.AsyncClient(base_url=gateway_url, trust_env=False, timeout=15) as admin:
            item = await register(admin, provider_url, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('models','/v1/models','GET')])
            async with Client(gateway_url+'/mcp') as gateway:
                assert {tool.name for tool in await gateway_tools(gateway)} == {entry['gateway_name'] for entry in item['endpoints']}
                left, right = await asyncio.gather(gateway.call_tool(gateway_name(item, 'emb'), {'input':'left'}),
                                                   gateway.call_tool(gateway_name(item, 'models'), {'page':2}))
                assert left.structured_content['status'] == 200 and right.structured_content == {'status':200,'body':{'object':'list','data':[{'id':'fixture-model'}]}}
                response = await admin.put(f"{BASE}/{item['id']}/enabled", json={'expected_version':item['version'],'enabled':False})
                assert response.status_code == 200, response.text
                sent = len(provider.requests)
                result = await gateway.call_tool(gateway_name(item, 'emb'), {'input':'revoked'}, raise_on_error=False)
                assert result.is_error and len(provider.requests) == sent
    assert all(entry['headers']['authorization'] == f'Bearer {SECRET}' for entry in provider.requests)
    # P14 (supervisor): the two calls run concurrently, so find the GET by path instead of assuming it arrived last
    assert [entry['query'] for entry in provider.requests if entry['path'] == '/v1/models'] == [{'page':'2'}]

async def test_real_tcp_streaming_timeout_and_redirect(app_factory, data_dir, provider, monkeypatch):
    # Product default is 60s (CORE_SCOPE §4); the bound assertion uses a short budget over a real socket.
    from superme.core import api_gateway
    monkeypatch.setattr(api_gateway, 'CALL_TIMEOUT', 1.0)
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    provider.auth, provider.delay = ('bearer', SECRET), 3
    async with serve(provider.app) as provider_url, serve(app_factory(data_dir, transport=None)) as gateway_url:
        async with httpx2.AsyncClient(base_url=gateway_url, trust_env=False, timeout=15) as admin:
            item = await register(admin, provider_url, [endpoint('chat','/v1/chat/completions',sample={'stream':False}),
                                                        endpoint('slow','/slow'), endpoint('redirect','/redirect')])
            async with Client(gateway_url+'/mcp') as gateway:
                streamed = await gateway.call_tool(gateway_name(item, 'chat'), {'stream':True})
                assert streamed.structured_content == {'status':200,'body':SSE} and streamed.content[0].text == SSE
                start = time.monotonic()
                slow = await gateway.call_tool(gateway_name(item, 'slow'), {}, raise_on_error=False)
                assert slow.is_error and time.monotonic() - start < 4
                redirected = await gateway.call_tool(gateway_name(item, 'redirect'), {}, raise_on_error=False)
                assert redirected.is_error
            response = await admin.get(f"{BASE}/{item['id']}")
            assert response.json()['status'] == 'ready' and SECRET not in response.text
    assert [entry['path'] for entry in provider.requests] == ['/v1/chat/completions','/v1/chat/completions','/slow','/redirect']
