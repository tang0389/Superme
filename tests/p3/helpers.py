from __future__ import annotations

from datetime import datetime, timedelta
import json
import re
from uuid import UUID

BASE = '/api/v1/api/connections'
CREDENTIALS = '/api/v1/credentials'
PROVIDER_URL = 'http://127.0.0.1:1'  # loopback http is allowed; the in-process ASGI transport never connects
SECRET = 'sk-P3-SECRET-SENTINEL-9f1c2d'
SAMPLE = {'model': 'fixture-embed', 'input': ['中文', 'two'], 'n': 1.5, 'nested': {'z': None, 'a': [1, {'b': False}]}}
SCHEMA = {'type': 'object', 'properties': {'input': {'type': 'string'}}, 'required': ['input']}
FIELDS = {'id','type','name','description','enabled','capabilities','credential_ref','version','status',
          'created_at','updated_at','base_url','auth','headers','endpoints','tested','last_test_at','last_error'}
ENDPOINT_FIELDS = {'name','gateway_name','method','path','description','capability','input_schema','sample','enabled'}

def request_id(response):
    value = response.headers['X-Request-ID']
    assert str(UUID(value)) == value
    return value

def error(response, status, code=None, forbidden=()):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code','message','request_id'}
    assert body['error']['request_id'] == request_id(response)
    assert isinstance(body['error']['message'], str) and 0 < len(body['error']['message']) <= 240
    assert isinstance(body['error']['code'], str) and body['error']['code']
    assert code is None or body['error']['code'] == code, body
    for marker in (SECRET, *forbidden):
        assert marker not in response.text
    return body

def stamp(value):
    assert datetime.fromisoformat(value.replace('Z','+00:00')).utcoffset() == timedelta(0)
    return value

def pairs(value):
    """Key order plus values, so a forwarded JSON document can be compared verbatim."""
    if isinstance(value, dict):
        return [(key, pairs(item)) for key, item in value.items()]
    return [pairs(item) for item in value] if isinstance(value, list) else value

def sent_json(entry):
    return json.loads(entry['body'], object_pairs_hook=list)

def credential(value):
    assert set(value) == {'id','name','created_at','updated_at'} and str(UUID(value['id'])) == value['id']
    assert isinstance(value['name'], str) and 0 < len(value['name']) <= 80
    stamp(value['created_at']); stamp(value['updated_at'])
    return value

def connection(value, version=None):
    assert set(value) == FIELDS and str(UUID(value['id'])) == value['id']
    assert value['type'] == 'api' and value['capabilities'] == [] and value['credential_ref'] is None
    assert type(value['version']) is int and value['version'] > 0 and (version is None or value['version'] == version)
    assert type(value['enabled']) is bool and type(value['tested']) is bool and (value['tested'] or not value['enabled'])
    derived = ('ready' if value['enabled'] else 'stopped') if value['tested'] else ('failed' if value['last_error'] else 'unconfigured')
    assert value['status'] == derived, value
    stamp(value['created_at']); stamp(value['updated_at'])
    assert value['last_test_at'] is None or stamp(value['last_test_at'])
    assert isinstance(value['base_url'], str) and isinstance(value['auth'], dict) and isinstance(value['headers'], dict)
    assert value['last_error'] is None or set(value['last_error']) == {'code','message'}
    for item in value['endpoints']:
        assert set(item) == ENDPOINT_FIELDS and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', item['gateway_name'])
        assert item['method'] in {'GET','POST','PUT','PATCH','DELETE'} and item['path'].startswith('/')
        assert item['capability'] in {None,'generate','decide','embed','rerank','search','other'} and type(item['enabled']) is bool
        assert item['input_schema'] is None or isinstance(item['input_schema'], dict)
        assert item['sample'] is None or isinstance(item['sample'], dict)
    assert len({item['gateway_name'] for item in value['endpoints']}) == len(value['endpoints']) == len({item['name'] for item in value['endpoints']})
    assert SECRET not in json.dumps(value)
    return value

def endpoint(name, path='/echo', method='POST', **changes):
    return {'name':name,'method':method,'path':path,'description':'','capability':None,
            'input_schema':None,'sample':None,'enabled':True, **changes}

def new_credential(client, name='fixture key', secret=SECRET):
    response = client.post(CREDENTIALS, json={'name':name,'secret':secret})
    assert response.status_code == 201, response.text
    request_id(response)
    assert secret not in response.text
    return credential(response.json())

def create(client, endpoints, auth=None, **changes):
    if auth is None:
        auth = {'type':'bearer','credential_id':new_credential(client)['id']}
    response = client.post(BASE, json={'name':'独立 API fixture','base_url':PROVIDER_URL,'auth':auth,'endpoints':endpoints, **changes})
    assert response.status_code == 201, response.text
    request_id(response)
    value = connection(response.json(), 1)
    assert value['enabled'] is False and value['tested'] is False and value['status'] == 'unconfigured'
    assert value['last_error'] is None and value['last_test_at'] is None and [item['name'] for item in value['endpoints']] == [item['name'] for item in endpoints]
    return value

def get(client, item):
    response = client.get(f"{BASE}/{item['id']}")
    assert response.status_code == 200, response.text
    return connection(response.json())

def write(client, item, operation, payload):
    method = {'patch':client.patch,'test':client.post}.get(operation, client.put)
    response = method(f"{BASE}/{item['id']}" + ('' if operation == 'patch' else f'/{operation}'), json={'expected_version':item['version'], **payload})
    assert response.status_code == 200, response.text
    value = response.json()
    if operation == 'test':  # P9: a passed test also reports what the endpoint answered
        result = value.pop('test_result')
        assert result['endpoint'] == payload['endpoint'] and 200 <= result['status'] < 300 and isinstance(result['body'], str)
    return connection(value, item['version']+1)

def ready(client, provider, endpoints, auth=None, **changes):
    """Register, test the first endpoint against the fixture, enable. Bearer unless auth is given."""
    if auth is None:
        provider.auth = ('bearer', SECRET)
    item = write(client, create(client, endpoints, auth, **changes), 'test', {'endpoint':endpoints[0]['name']})
    assert item['tested'] and item['status'] == 'stopped' and item['last_error'] is None and stamp(item['last_test_at'])
    item = write(client, item, 'enabled', {'enabled':True})
    assert item['status'] == 'ready'
    return item

def gateway_name(item, name):
    return next(entry['gateway_name'] for entry in item['endpoints'] if entry['name'] == name)

async def gateway_tools(client):
    """Upstream tools only; the hub's two fixed memory tools (P5) are excluded."""
    return [tool for tool in await client.list_tools() if tool.name not in {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write', 'skill_list', 'skill_read'}]
