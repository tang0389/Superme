"""HTTP/DTO/CAS acceptance for API connections; no candidate internals."""
from __future__ import annotations

import json
import sqlite3
import time
from uuid import uuid4

from fastapi.testclient import TestClient
from fastmcp import Client
import pytest

from .helpers import (BASE, CREDENTIALS, PROVIDER_URL, SAMPLE, SCHEMA, SECRET, create, endpoint, error, gateway_name,
                      get, new_credential, pairs, ready, sent_json, stamp, write)
from .helpers import gateway_tools

S = 'VALIDATION_SECRET_SENTINEL'
EP = endpoint('echo')
BAD = [
    {'base_url':'ftp://127.0.0.1/x'}, {'base_url':'http://remote.invalid/v1'}, {'base_url':f'https://user:{S}@remote.invalid'},
    {'base_url':f'https://remote.invalid/?key={S}'}, {'base_url':f'https://remote.invalid/#{S}'}, {'base_url':'https://remote.invalid/a b'},
    {'base_url':'https://remote.invalid/\x00'}, {'base_url':'https://remote.invalid/'+'x'*2049}, {'auth':{}}, {'auth':{'type':'bearer'}},
    {'auth':{'type':'basic','credential_id':'@cred@'}}, {'auth':{'type':'bearer','credential_id':'not-a-uuid'}},
    {'auth':{'type':'bearer','credential_id':str(uuid4())}}, {'auth':{'type':'header','credential_id':'@cred@'}},
    {'auth':{'type':'header','name':'Bad Name','credential_id':'@cred@'}}, {'auth':{'type':'bearer','credential_id':'@cred@','secret':S}},
    {'headers':{'Authorization':S}}, {'headers':{'proxy-authorization':S}}, {'headers':{'Cookie':S}}, {'headers':{'Host':'x'}},
    {'headers':{'Content-Length':'1'}}, {'headers':{'X Bad':'v'}}, {'headers':{'X-Ok':f'v\r\n{S}'}}, {'headers':{'X-Ok':'x'*1025}},
    {'headers':{f'X-{i}':'v' for i in range(17)}}, {'endpoints':[endpoint(f'e{i}') for i in range(33)]}, {'endpoints':[EP, endpoint('echo','/other')]},
    {'endpoints':[endpoint('x','echo')]}, {'endpoints':[endpoint('x',f'/echo?k={S}')]}, {'endpoints':[endpoint('x','/echo#f')]},
    {'endpoints':[endpoint('x','/e cho')]}, {'endpoints':[endpoint('x','/'+'x'*512)]}, {'endpoints':[endpoint('x',method='OPTIONS')]},
    {'endpoints':[endpoint('')]}, {'endpoints':[endpoint('x'*65)]}, {'endpoints':[endpoint('x',description='d'*501)]},
    {'endpoints':[endpoint('x',capability='magic')]}, {'endpoints':[endpoint('x',input_schema={'type':'nonsense'})]},
    {'endpoints':[endpoint('x',input_schema={'$ref':'https://remote.invalid/s.json'})]}, {'endpoints':[endpoint('x',sample=[S])]},
    {'endpoints':[endpoint('x',sample={'pad':'x'*65537})]}, {'endpoints':[{**EP,'extra':S}]}, {'endpoints':[{**EP,'gateway_name':'forced'}]},
    {'endpoints':[endpoint(f'e{i}',sample={'pad':'x'*60000}) for i in range(5)]}, {'enabled':True}, {'tested':True}, {'extra':S}, {'name':''}, {'name':'x'*81},
]

def test_create_list_get_project_and_generic_resource_guard(client, provider):
    endpoints = [endpoint('emb','/v1/embeddings',sample=SAMPLE,description='Embed',capability='embed',input_schema=SCHEMA),
                 endpoint('models','/v1/models','GET')]
    item = create(client, endpoints, description='Description', headers={'X-Static':'static-value'})
    assert client.get(BASE).json() == {'items':[item]} and get(client, item) == item
    assert item['headers'] == {'X-Static':'static-value'} and item['base_url'] == PROVIDER_URL and item['description'] == 'Description'
    assert [{**entry,'gateway_name':None} for entry in item['endpoints']] == [{**entry,'gateway_name':None} for entry in endpoints]
    assert client.get('/api/v1/resources').json() == {'items':[item]}
    assert client.get(generic := f"/api/v1/resources/{item['id']}").json() == item
    error(client.patch(generic, json={'expected_version':1,'changes':{'enabled':True}}), 409, 'managed_resource')
    error(client.delete(generic, params={'expected_version':1}), 409, 'managed_resource')
    assert provider.requests == []
    assert client.delete(f"{BASE}/{item['id']}", params={'expected_version':1}).status_code == 204
    error(client.get(f"{BASE}/{item['id']}"), 404, 'not_found')
    assert client.get('/api/v1/resources').json() == {'items':[]} and client.get(BASE).json() == {'items':[]}

def test_strict_registration_rejects_without_echo_or_partial_write(client, subtests):
    cred = new_credential(client)['id']
    for index, bad in enumerate(BAD):
        with subtests.test(case=index, field=next(iter(bad))):
            payload = {'name':'fixture','base_url':PROVIDER_URL,'auth':{'type':'bearer','credential_id':cred},'endpoints':[EP], **bad}
            error(client.post(BASE, json=json.loads(json.dumps(payload).replace('@cred@', cred))), 422, forbidden=(S,))
            assert client.get(BASE).json() == {'items':[]} and client.get('/api/v1/resources').json() == {'items':[]}

def test_cas_conflicts_strict_types_and_unknown_routes(client):
    item = create(client, [endpoint('echo',sample={})])
    url = f"{BASE}/{item['id']}"
    for response in [client.patch(url, json={'expected_version':2,'name':'stale'}), client.post(url+'/test', json={'expected_version':2,'endpoint':'echo'}),
                     client.put(url+'/enabled', json={'expected_version':2,'enabled':False}), client.delete(url, params={'expected_version':2})]:
        error(response, 409, 'version_conflict')
    for value in (True, '1', 0, 1.5, None):
        error(client.patch(url, json={'expected_version':value,'name':'x'}), 422)
    for payload in ({}, {'extra':'NO_ECHO_SENTINEL'}, {'headers':{'Authorization':'NO_ECHO_SENTINEL'}}):
        error(client.patch(url, json={'expected_version':1, **payload}), 422, forbidden=('NO_ECHO_SENTINEL',))
    error(client.put(url+'/enabled', json={'expected_version':1,'enabled':'false'}), 422)
    error(client.post(url+'/test', json={'expected_version':1,'endpoint':'missing'}), 422)
    assert get(client, item) == item
    missing = f'{BASE}/{uuid4()}'
    for response in [client.get(missing), client.patch(missing, json={'expected_version':1,'name':'x'}),
                     client.post(missing+'/test', json={'expected_version':1,'endpoint':'echo'}),
                     client.put(missing+'/enabled', json={'expected_version':1,'enabled':False}), client.delete(missing, params={'expected_version':1})]:
        error(response, 404, 'not_found')

def test_config_change_resets_enabled_tested_and_last_error_atomically(client, provider, subtests):
    for change in ({'base_url':PROVIDER_URL + '/v2'}, {'auth':{'type':'none'}}, {'headers':{'X-Static':'changed'}}):
        with subtests.test(change=next(iter(change))):
            item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('bad','/status/500',sample={})])
            error(client.post(f"{BASE}/{item['id']}/test", json={'expected_version':item['version'],'endpoint':'bad'}), 502, 'upstream_status')
            item = get(client, item)
            assert item['last_error'] and item['status'] == 'ready' and item['version'] == 4
            sent = len(provider.requests)
            reset = write(client, item, 'patch', change)
            assert not reset['enabled'] and not reset['tested'] and reset['status'] == 'unconfigured' and reset['last_error'] is None
            assert reset['endpoints'] == item['endpoints'] and len(provider.requests) == sent
            assert all(reset[key] == value for key, value in change.items())
            error(client.put(f"{BASE}/{reset['id']}/enabled", json={'expected_version':reset['version'],'enabled':True}), 409, 'api_not_tested')

def test_name_description_endpoint_edits_keep_tested_and_gateway_names_stable(client, provider):
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('models','/v1/models','GET')])
    names = {entry['name']:entry['gateway_name'] for entry in item['endpoints']}
    renamed = write(client, item, 'patch', {'name':'New name','description':'New description'})
    assert renamed['tested'] and renamed['status'] == 'ready' and renamed['endpoints'] == item['endpoints']
    edited = write(client, renamed, 'patch', {'endpoints':[endpoint('emb','/v1/embeddings',sample=SAMPLE,description='changed',capability='embed'),
                                                           endpoint('rerank','/v1/rerank',sample={'q':1}), endpoint('models','/v1/models','GET',enabled=False)]})
    assert edited['tested'] and edited['status'] == 'ready' and edited['last_test_at'] == item['last_test_at']
    after = {entry['name']:entry['gateway_name'] for entry in edited['endpoints']}
    assert after['emb'] == names['emb'] and after['models'] == names['models'] and after['rerank'] not in names.values()
    assert [entry['name'] for entry in edited['endpoints']] == ['emb','rerank','models']
    assert edited['endpoints'][0]['description'] == 'changed' and edited['endpoints'][2]['enabled'] is False
    again = write(client, edited, 'patch', {'endpoints':[endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('catalog','/v1/models','GET')]})
    assert gateway_name(again, 'emb') == names['emb'] and gateway_name(again, 'catalog') != names['models']
    assert again['tested'] and len(provider.requests) == 1

def test_enable_requires_test_and_an_enabled_endpoint(client, provider):
    provider.auth = ('bearer', SECRET)
    item = create(client, [endpoint('emb','/v1/embeddings',sample=SAMPLE)])
    error(client.put(f"{BASE}/{item['id']}/enabled", json={'expected_version':1,'enabled':True}), 409, 'api_not_tested')
    assert get(client, item) == item and provider.requests == []
    item = write(client, item, 'test', {'endpoint':'emb'})
    assert item['tested'] and item['status'] == 'stopped'
    item = write(client, item, 'patch', {'endpoints':[endpoint('emb','/v1/embeddings',sample=SAMPLE,enabled=False)]})
    assert item['tested']
    error(client.put(f"{BASE}/{item['id']}/enabled", json={'expected_version':item['version'],'enabled':True}), 409, 'api_not_tested')
    item = write(client, item, 'patch', {'endpoints':[endpoint('emb','/v1/embeddings',sample=SAMPLE)]})
    item = write(client, item, 'enabled', {'enabled':True})
    assert item['status'] == 'ready'
    item = write(client, item, 'enabled', {'enabled':False})
    assert item['status'] == 'stopped' and item['tested'] and len(provider.requests) == 1

async def test_removing_all_enabled_endpoints_disables_connection_atomically(client, provider):
    item = ready(client, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('models','/v1/models','GET')])
    async with Client(client.app.state.mcp) as gateway:
        assert len(await gateway_tools(gateway)) == 2
        off = write(client, item, 'patch', {'endpoints':[endpoint('emb','/v1/embeddings',sample=SAMPLE,enabled=False)]})
        assert not off['enabled'] and off['tested'] and off['status'] == 'stopped'
        assert await gateway_tools(gateway) == []
        emptied = write(client, off, 'patch', {'endpoints':[]})
        assert emptied['endpoints'] == [] and not emptied['enabled'] and emptied['tested']
        back = write(client, emptied, 'patch', {'endpoints':[endpoint('emb','/v1/embeddings',sample=SAMPLE)]})
        back = write(client, back, 'enabled', {'enabled':True})
        assert back['status'] == 'ready' and [tool.name for tool in await gateway_tools(gateway)] == [gateway_name(back, 'emb')]

def test_endpoint_test_sends_sample_verbatim_with_bearer_and_marks_tested(client, provider):
    provider.auth = ('bearer', SECRET)
    item = create(client, [endpoint('emb','/v1/embeddings',sample=SAMPLE)], headers={'X-Static':'static-value'})
    tested = write(client, item, 'test', {'endpoint':'emb'})
    assert tested['tested'] and not tested['enabled'] and tested['status'] == 'stopped' and tested['last_error'] is None and stamp(tested['last_test_at'])
    [sent] = provider.requests
    assert sent['method'] == 'POST' and sent['path'] == '/v1/embeddings' and sent['query'] == {}
    assert sent['headers']['authorization'] == f'Bearer {SECRET}' and sent['headers']['x-static'] == 'static-value'
    assert 'cookie' not in sent['headers'] and sent['headers']['content-type'].startswith('application/json')
    assert sent_json(sent) == pairs(SAMPLE)
    error(client.post(f"{BASE}/{item['id']}/test", json={'expected_version':1,'endpoint':'emb'}), 409, 'version_conflict')
    again = write(client, tested, 'test', {'endpoint':'emb'})
    assert again['tested'] and again['last_test_at'] >= tested['last_test_at'] and len(provider.requests) == 2

def test_endpoint_test_failures_persist_fixed_errors_without_echo(client, provider, monkeypatch, subtests):
    # Product default is 30s; the bound/persist assertions use a short budget.
    from superme.core import api_gateway
    monkeypatch.setattr(api_gateway, 'TEST_TIMEOUT', 0.5)
    provider.auth, provider.delay = ('bearer', SECRET), 3
    forbidden = ('UPSTREAM_REQUEST_SENTINEL','UPSTREAM_BODY_SENTINEL','Traceback',PROVIDER_URL)
    for case in ('status','timeout','no_sample'):
        with subtests.test(case=case):
            item = create(client, [endpoint('status','/status/401',sample={'probe':'UPSTREAM_REQUEST_SENTINEL'}), endpoint('timeout','/slow',sample={}),
                                   endpoint('no_sample','/echo')])
            sent, start = len(provider.requests), time.monotonic()
            response = client.post(f"{BASE}/{item['id']}/test", json={'expected_version':1,'endpoint':case})
            if case == 'no_sample':
                error(response, 422, forbidden=forbidden)
                assert get(client, item) == item and len(provider.requests) == sent
                continue
            status, code = (502, 'upstream_status') if case == 'status' else (504, 'upstream_timeout')
            body = error(response, status, code, forbidden=forbidden)
            assert time.monotonic() - start < 2.5 and ('401' in body['error']['message']) == (case == 'status')
            saved = get(client, item)
            assert saved['version'] == 2 and not saved['tested'] and saved['status'] == 'failed' and stamp(saved['last_test_at'])
            assert saved['last_error']['code'] == code and ('401' in saved['last_error']['message']) == (case == 'status')
            assert 'UPSTREAM_BODY_SENTINEL' not in json.dumps(saved) and len(provider.requests) == sent + 1
            error(client.post(f"{BASE}/{item['id']}/test", json={'expected_version':1,'endpoint':case}), 409, 'version_conflict')
            cleared = write(client, saved, 'patch', {'headers':{'X-Static':'new'}})
            assert cleared['last_error'] is None and cleared['status'] == 'unconfigured'

async def test_restart_restores_connections_and_lost_keyring_fails_closed(app_factory, data_dir, provider):
    from superme.core.credentials import MemoryKeyring
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        item = ready(active, provider, [endpoint('emb','/v1/embeddings',sample=SAMPLE), endpoint('models','/v1/models','GET')])
        keys = active.get(CREDENTIALS).json()
    sent = len(provider.requests)
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        assert get(active, item) == item and active.get(CREDENTIALS).json() == keys
        assert active.get('/ready').json()['schema_version'] == 24
        async with Client(active.app.state.mcp) as gateway:
            assert {tool.name for tool in await gateway_tools(gateway)} == {entry['gateway_name'] for entry in item['endpoints']}
            result = await gateway.call_tool(gateway_name(item, 'models'))
            assert result.structured_content == {'status':200,'body':{'object':'list','data':[{'id':'fixture-model'}]}}
        assert len(provider.requests) == sent + 1
    with TestClient(app_factory(data_dir, keyring=MemoryKeyring()), base_url='http://localhost') as active:
        assert get(active, item) == item
        async with Client(active.app.state.mcp) as gateway:
            result = await gateway.call_tool(gateway_name(item, 'models'), raise_on_error=False)
            assert result.is_error and SECRET not in result.content[0].text
        error(active.post(f"{BASE}/{item['id']}/test", json={'expected_version':item['version'],'endpoint':'emb'}), 502, 'credential_missing')
        assert len(provider.requests) == sent + 1
    with sqlite3.connect(data_dir/'state/superme.sqlite') as db:
        assert db.execute('PRAGMA user_version').fetchone() == (24,) and db.execute('PRAGMA foreign_key_check').fetchall() == []

@pytest.mark.parametrize('url', ['https://elsewhere.invalid/v1', 'http://127.0.0.1:2'])
def test_a_saved_credential_goes_to_another_host_only_when_confirmed(client, url):
    item = create(client, [EP])
    body = {'expected_version': 1, 'base_url': url}
    error(client.patch(f"{BASE}/{item['id']}", json=body), 422, 'secret_confirm_required')
    assert get(client, item) == item
    assert write(client, item, 'patch', {'base_url': url, 'keep_secrets': True})['base_url'] == url
    other = create(client, [EP])  # another credential, or none, is a choice of its own
    changed = write(client, other, 'patch', {'base_url': url, 'auth': {'type': 'bearer', 'credential_id': new_credential(client)['id']}})
    write(client, changed, 'patch', {'base_url': PROVIDER_URL, 'auth': {'type': 'none'}})

def test_a_name_made_unique_keeps_to_fifty_characters(client):
    long = [endpoint('a very long endpoint name that goes on ' + end) for end in ('and on one', 'and on two')]
    names = [e['gateway_name'] for _ in range(2) for e in create(client, long, name='A connection with a long name')['endpoints']]
    assert len(set(names)) == 4 and max(map(len, names)) == 50
