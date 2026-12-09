from __future__ import annotations

from datetime import datetime, timedelta
import re
from uuid import UUID

BASE = '/api/v1/mcp/servers'
FIELDS = {'id','type','name','description','enabled','capabilities','credential_ref','icon',
          'version','status','created_at','updated_at','config','tested','last_test_at',
          'last_error','tools','oauth'}  # P22: null unless the server signs in with OAuth
TOOL_FIELDS = {'name','gateway_name','description','input_schema','output_schema','selected'}


def request_id(response):
    value = response.headers['X-Request-ID']
    assert str(UUID(value)) == value
    return value


def error(response, status, code=None, forbidden=()):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'}
    assert set(body['error']) == {'code','message','request_id'}
    assert body['error']['request_id'] == request_id(response)
    assert isinstance(body['error']['message'], str) and 0 < len(body['error']['message']) <= 240
    assert isinstance(body['error']['code'], str) and body['error']['code']
    if code is not None:
        assert body['error']['code'] == code
    for marker in forbidden:
        assert marker not in response.text
    return body


def server(value, version=None):
    assert set(value) == FIELDS
    assert str(UUID(value['id'])) == value['id']
    assert value['type'] == 'mcp'
    assert value['capabilities'] == [] and value['credential_ref'] is None
    assert type(value['version']) is int and value['version'] > 0
    assert type(value['enabled']) is bool and type(value['tested']) is bool
    assert value['status'] in {'unconfigured','stopped','ready','failed'}
    if version is not None:
        assert value['version'] == version
    for field in ('created_at','updated_at'):
        assert datetime.fromisoformat(value[field].replace('Z','+00:00')).utcoffset() == timedelta(0)
    for tool in value['tools']:
        assert set(tool) == TOOL_FIELDS
        assert re.fullmatch(r'[A-Za-z0-9_-]{1,64}', tool['gateway_name'])
        assert isinstance(tool['input_schema'], dict)
        assert tool['output_schema'] is None or isinstance(tool['output_schema'], dict)
        assert type(tool['selected']) is bool
    assert len({tool['gateway_name'] for tool in value['tools']}) == len(value['tools'])
    if value['last_error'] is not None:
        assert set(value['last_error']) == {'code','message'}
    return value


def create(client, config, **changes):
    payload = {'name':'独立 MCP fixture','config':config, **changes}
    response = client.post(BASE, json=payload)
    assert response.status_code == 201, response.text
    request_id(response)
    value = server(response.json(), 1)
    assert value['enabled'] is False and value['tested'] is False
    assert value['status'] == 'unconfigured' and value['tools'] == []
    return value


def get(client, item):
    response = client.get(f"{BASE}/{item['id']}")
    assert response.status_code == 200, response.text
    return server(response.json())


def write(client, item, operation, payload):
    method = client.post if operation == 'test' else client.put
    response = method(f"{BASE}/{item['id']}/{operation}", json={'expected_version':item['version'], **payload})
    assert response.status_code == 200, response.text
    return server(response.json(), item['version']+1)


def discover(client, upstream):
    return write(client, create(client, upstream.config), 'test', {})


def enabled(client, upstream, names=('echo',)):
    item = discover(client, upstream)
    item = write(client, item, 'tools', {'selected_tools':list(names)})
    return write(client, item, 'enabled', {'enabled':True})


def gateway_name(item, raw='echo'):
    return next(tool['gateway_name'] for tool in item['tools'] if tool['name'] == raw)

async def gateway_tools(client):
    """Upstream tools only; the hub's two fixed memory tools (P5) are excluded."""
    return [tool for tool in await client.list_tools() if tool.name not in {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write', 'skill_list', 'skill_read'}]
