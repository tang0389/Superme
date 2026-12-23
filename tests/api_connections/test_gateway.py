"""Gateway behaviour through the real FastMCP in-memory client and the in-process call entry."""
from __future__ import annotations

import json
import time

from fastmcp import Client
import pytest

from .fixtures.provider import DECISION, EMBEDDING, RERANK, SSE
from .helpers import (BASE, CREDENTIALS, PROVIDER_URL, SAMPLE, SCHEMA, SECRET, create, endpoint, error, gateway_name,
                      get, new_credential, pairs, ready, sent_json, write)
from .helpers import gateway_tools

async def rejected(gateway, name, args):
    try:
        result = await gateway.call_tool(name, args, raise_on_error=False, timeout=5)
    except Exception:
        return
    assert result.is_error, 'Revoked cached invocation returned successful content'

async def test_list_tools_exposes_enabled_endpoints_of_enabled_tested_connections_with_distinct_names(client, provider):
    provider.auth = ('bearer', SECRET)
    item = create(client, [endpoint('emb','/v1/embeddings',sample=SAMPLE,description='Embed text',input_schema=SCHEMA),
                           endpoint('models','/v1/models','GET'), endpoint('off','/echo',enabled=False)])
    async with Client(client.app.state.mcp) as gateway:
        assert await gateway_tools(gateway) == []
        item = write(client, item, 'test', {'endpoint':'emb'})
        assert await gateway_tools(gateway) == []
        item = write(client, item, 'enabled', {'enabled':True})
        tools = {tool.name:tool for tool in await gateway_tools(gateway)}
        emb, models = tools[gateway_name(item, 'emb')], tools[gateway_name(item, 'models')]
        assert set(tools) == {emb.name, models.name}
        assert emb.description.startswith('Embed text\nExample arguments: {') and emb.input_schema == SCHEMA  # the sample is shown as an example
        assert models.description == 'GET /v1/models' and models.input_schema == {'type':'object'}
        twin = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE)], name=item['name'])
        assert twin['name'] == item['name'] and gateway_name(twin, 'emb') != emb.name
        assert {tool.name for tool in await gateway_tools(gateway)} == {emb.name, models.name, gateway_name(twin, 'emb')}
        write(client, item, 'enabled', {'enabled':False})
        assert [tool.name for tool in await gateway_tools(gateway)] == [gateway_name(twin, 'emb')]
    assert len(provider.requests) == 2 and get(client, twin)['endpoints'][0]['gateway_name'] == gateway_name(twin, 'emb')

async def test_call_forwards_json_verbatim_and_returns_status_body(client, provider):
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('echo','/echo')], headers={'X-Static':'static-value'})
    arguments = {'b':1,'a':['中文',2.5],'flag':False,'none':None,'nested':{'z':'last','y':[{'k':'v'}]}}
    async with Client(client.app.state.mcp) as gateway:
        result = await gateway.call_tool(gateway_name(item, 'echo'), arguments)
    sent = provider.requests[-1]
    assert not result.is_error and sent['method'] == 'POST' and sent['path'] == '/echo' and sent['query'] == {}
    assert sent_json(sent) == pairs(arguments) and sent['headers']['content-type'].startswith('application/json')
    assert sent['headers']['authorization'] == f'Bearer {SECRET}' and sent['headers']['x-static'] == 'static-value'
    answer = sent['response'].decode().replace(SECRET, '[credential]')  # verbatim, but for the key this upstream echoes
    assert result.structured_content == {'status':200,'body':json.loads(answer)}
    assert [block.type for block in result.content] == ['text'] and result.content[0].text == answer
    assert result.structured_content['body']['body'] == sent['body'].decode() and get(client, item) == item

@pytest.mark.parametrize('method', ['GET','DELETE'])
async def test_query_mapping_and_custom_header_auth(client, provider, method):
    provider.auth = ('header', 'x-api-key', SECRET)
    auth = {'type':'header','name':'X-Api-Key','credential_id':new_credential(client)['id']}
    item = ready(client, provider, [endpoint('echo','/echo',method,sample={'probe':'x'})], auth=auth)
    arguments = {'q':'hello world','n':3,'flag':True,'items':[1,'a'],'obj':{'k':'v'},'none':None}
    async with Client(client.app.state.mcp) as gateway:
        result = await gateway.call_tool(gateway_name(item, 'echo'), arguments)
    sent = provider.requests[-1]
    assert sent['method'] == method and sent['path'] == '/echo' and sent['body'] == b''
    assert sent['query']['q'] == 'hello world' and sent['query']['n'] == '3' and sent['query']['flag'] == 'true' and sent['query']['none'] == 'null'
    assert json.loads(sent['query']['items']) == [1,'a'] and json.loads(sent['query']['obj']) == {'k':'v'}
    assert sent['headers']['x-api-key'] == SECRET and 'authorization' not in sent['headers']
    assert result.structured_content['status'] == 200 and result.structured_content['body']['query'] == sent['query']

async def test_non_2xx_is_error_and_a_failed_endpoint_test_keeps_working_endpoints_serving(client, provider):
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), *(endpoint(f'e{code}',f'/status/{code}',sample={}) for code in (404,429,500))])
    async with Client(client.app.state.mcp) as gateway:
        for code in (404, 429, 500):
            result = await gateway.call_tool(gateway_name(item, f'e{code}'), {'probe':1}, raise_on_error=False)
            sent = provider.requests[-1]
            assert result.is_error and result.structured_content == {'status':code,'body':json.loads(sent['response'])}
            assert result.content[0].text == sent['response'].decode()
        assert get(client, item) == item
        body = error(client.post(f"{BASE}/{item['id']}/test", json={'expected_version':item['version'],'endpoint':'e500'}), 502, 'upstream_status')
        failed = get(client, item)
        assert failed['version'] == item['version']+1 and failed['tested'] and failed['enabled'] and failed['status'] == 'ready'
        assert failed['last_error'] == {'code':'upstream_status','message':body['error']['message']} and '500' in body['error']['message']
        assert failed['last_test_at'] >= item['last_test_at'] and len(await gateway_tools(gateway)) == 4
        assert (await gateway.call_tool(gateway_name(item, 'emb'), {'input':'still serving'})).structured_content['status'] == 200
        recovered = write(client, failed, 'test', {'endpoint':'emb'})
        assert recovered['last_error'] is None and recovered['status'] == 'ready'

async def test_streaming_response_is_buffered_as_text(client, provider):
    item = ready(client, provider, [endpoint('chat','/v1/chat/completions',sample={'messages':[],'stream':False})])
    async with Client(client.app.state.mcp) as gateway:
        result = await gateway.call_tool(gateway_name(item, 'chat'), {'messages':[{'role':'user','content':'hi'}],'stream':True})
    assert not result.is_error and result.structured_content == {'status':200,'body':SSE} and result.content[0].text == SSE
    assert json.loads(provider.requests[-1]['body'])['stream'] is True

@pytest.mark.parametrize('name,path,code', [('redirect','/redirect','upstream_redirect'), ('big','/big','upstream_too_large')])
async def test_redirect_and_oversize_responses_fail_closed(client, provider, monkeypatch, name, path, code):
    # Product limit is 16 MiB; the oversize assertion uses a small budget instead of generating 16 MiB.
    from superme.core import api_gateway, errors
    monkeypatch.setattr(api_gateway, 'MAX_RESPONSE_BYTES', 1024)
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint(name, path)])
    with pytest.raises(errors.HubError) as caught:
        await client.app.state.api_gateway.call(item['id'], name, {})
    assert caught.value.code == code and caught.value.status_code == 502
    async with Client(client.app.state.mcp) as gateway:
        result = await gateway.call_tool(gateway_name(item, name), {}, raise_on_error=False)
    assert result.is_error and 'x'*64 not in result.content[0].text and PROVIDER_URL not in result.content[0].text
    assert [entry['path'] for entry in provider.requests[1:]] == [path, path] and get(client, item) == item

async def test_json_bodies_above_one_mebibyte_are_delivered_as_text(client, provider):
    item = ready(client, provider, [endpoint('echo','/echo',sample={})])
    async with Client(client.app.state.mcp) as gateway:
        small = await gateway.call_tool(gateway_name(item,'echo'), {'pad':'x'*1000})
        assert isinstance(small.structured_content['body'], dict) and small.structured_content['body']['body'].startswith('{"pad"')
        large = await gateway.call_tool(gateway_name(item,'echo'), {'pad':'x'*1_100_000})
        assert isinstance(large.structured_content['body'], str) and large.content[0].text == large.structured_content['body']
        assert len(json.loads(large.structured_content['body'])['body']) > 1_100_000
    direct = await client.app.state.api_gateway.call(item['id'], 'echo', {'pad':'x'*1_100_000})
    assert direct['status'] == 200 and isinstance(direct['body'], str)

async def test_call_timeout_is_bounded_and_leaves_backend_healthy(client, provider, monkeypatch):
    # Product default is 60s; the bound assertions use a short budget.
    from superme.core import api_gateway, errors
    monkeypatch.setattr(api_gateway, 'CALL_TIMEOUT', 0.5)
    provider.delay = 3
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('slow','/slow')])
    start = time.monotonic()
    with pytest.raises(errors.HubError) as caught:
        await client.app.state.api_gateway.call(item['id'], 'slow', {})
    assert caught.value.code == 'upstream_timeout' and caught.value.status_code == 504 and time.monotonic() - start < 2.5
    async with Client(client.app.state.mcp) as gateway:
        start = time.monotonic()
        result = await gateway.call_tool(gateway_name(item, 'slow'), {}, raise_on_error=False)
        assert result.is_error and time.monotonic() - start < 2.5
    assert client.get('/health').status_code == 200 and get(client, item) == item

async def test_revoked_policy_rejects_before_any_upstream_request(client, provider, subtests):
    from superme.core.errors import HubError
    endpoints = [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('echo','/echo')]
    async with Client(client.app.state.mcp) as cached:
      for change in ('disable','endpoint_off','delete','reconfigure'):
        with subtests.test(change=change):
            item = ready(client, provider, endpoints)
            assert gateway_name(item, 'echo') in {tool.name for tool in await gateway_tools(cached)}
            if change == 'disable':
                write(client, item, 'enabled', {'enabled':False})
            elif change == 'endpoint_off':
                write(client, item, 'patch', {'endpoints':[endpoints[0], endpoint('echo','/echo',enabled=False)]})
            elif change == 'delete':
                assert client.delete(f"{BASE}/{item['id']}", params={'expected_version':item['version']}).status_code == 204
            else:
                write(client, item, 'patch', {'headers':{'X-Static':'changed'}})
            sent = len(provider.requests)
            assert gateway_name(item, 'echo') not in {tool.name for tool in await gateway_tools(cached)}
            await rejected(cached, gateway_name(item, 'echo'), {'probe':'must-not-send'})
            with pytest.raises(HubError) as caught:
                await client.app.state.api_gateway.call(item['id'], 'echo', {'probe':'must-not-send'})
            assert caught.value.status_code == 409 and len(provider.requests) == sent

async def test_in_process_entry_roundtrips_embedding_rerank_and_decision_bytes(client, provider):
    item = ready(client, provider, [endpoint('embed','/v1/embeddings',sample=SAMPLE,capability='embed'),
                                    endpoint('rerank','/v1/rerank',capability='rerank'), endpoint('decide','/v1/chat/completions',capability='decide')])
    calls = {'embed':({'model':'fixture-embed','input':['中文 text','second']}, EMBEDDING),
             'rerank':({'model':'fixture-rerank','query':'q','documents':['a','b'],'top_n':2}, RERANK),
             'decide':({'model':'fixture-chat','messages':[{'role':'user','content':'decide'}],'response_format':{'type':'json_object'}}, DECISION)}
    for name, (arguments, raw) in calls.items():
        result = await client.app.state.api_gateway.call(item['id'], name, arguments)
        sent = provider.requests[-1]
        assert sent['headers']['authorization'] == f'Bearer {SECRET}' and sent_json(sent) == pairs(arguments)
        assert sent['response'] == raw and result == {'status':200,'body':json.loads(raw)}
        assert json.dumps(result['body'], separators=(',',':'), ensure_ascii=False).encode() == raw
    assert isinstance(result['body']['choices'][0]['message']['content'], str) and len(provider.requests) == 4

async def test_secret_never_reaches_data_dir_responses_or_tool_results(client, provider, data_dir):
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample={'probe':'SAMPLE_BODY_SENTINEL'}), endpoint('bad','/status/500',sample={'probe':'SAMPLE_BODY_SENTINEL'})])
    texts = [client.get(BASE).text, client.get(CREDENTIALS).text, client.get('/api/v1/resources').text]
    async with Client(client.app.state.mcp) as gateway:
        result = await gateway.call_tool(gateway_name(item, 'emb'), {'input':'ARGUMENT_BODY_SENTINEL'})
        texts.append(json.dumps(result.structured_content) + ''.join(block.text for block in result.content))
    texts.append(client.post(f"{BASE}/{item['id']}/test", json={'expected_version':item['version'],'endpoint':'bad'}).text)
    texts.append(client.get(f"{BASE}/{item['id']}").text)
    assert provider.requests[-1]['headers']['authorization'] == f'Bearer {SECRET}' and all(SECRET not in text for text in texts)
    files = [path for path in data_dir.rglob('*') if path.is_file()]
    assert files and all(SECRET.encode() not in path.read_bytes() for path in files)
    logs = b''.join(path.read_bytes() for path in (data_dir/'logs').rglob('*') if path.is_file())
    for marker in (b'SAMPLE_BODY_SENTINEL', b'ARGUMENT_BODY_SENTINEL', b'UPSTREAM_BODY_SENTINEL', b'/v1/embeddings', b'/status/500'):
        assert marker not in logs

async def test_an_echoed_secret_is_masked_for_agents(client, provider):
    provider.auth = ('bearer', SECRET)
    item = ready(client, provider, [endpoint('echo', sample={'x': 1})])
    async with Client(client.app.state.mcp) as gateway:
        result = await gateway.call_tool(gateway_name(item, 'echo'), {'x': 1})
    body = result.structured_content['body']
    assert body['headers']['authorization'] == 'Bearer [credential]' and SECRET not in result.content[0].text
