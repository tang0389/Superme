from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
from uuid import UUID

BASE = '/api/v1/memory/entries'
TOOLS = {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write', 'skill_list', 'skill_read'}  # P9 adds the skill tools
FIELDS = {'id','title','approach','outcome','scope','verified','tags','source_client','pinned','suppressed','content_hash','version','created_at','updated_at',
          'updated_by','use_count','last_used_at','details'}  # P11 adds three more (P20b dropped superseded); P18 details
HEADER = {'id','title','scope','verified','tags','pinned','updated_at','version','source_client','updated_by'}  # P11 adds the last three (P20b: no superseded)
BODY = 'MEMORY_BODY_SENTINEL_5a9e'  # only ever inside approach / outcome text: never in errors, headers, tool listings or logs
CLIENT = 'codex-probe'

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
    for marker in (BODY, *forbidden):
        assert marker not in response.text, marker
    return body

def stamp(value):
    assert datetime.fromisoformat(value.replace('Z','+00:00')).utcoffset() == timedelta(0)
    return value

def content_hash(title, approach, outcome, scope):
    """Contract §2: sha256 of title|approach|outcome|scope after lower-casing and folding whitespace."""
    return hashlib.sha256('|'.join(' '.join(part.split()) for part in (title, approach, outcome, scope)).lower().encode()).hexdigest()

def entry(value, version=None):
    assert set(value) - {'topics'} == FIELDS and str(UUID(value['id'])) == value['id']  # P18: GET by id adds topics
    for key, limit in (('title',120), ('approach',4000), ('outcome',4000), ('scope',200)):
        assert isinstance(value[key], str) and len(value[key]) <= limit and value[key] == value[key].strip() and '\x00' not in value[key], key
    assert value['title'] and value['approach'] and value['scope']
    assert isinstance(value['tags'], list) and len(value['tags']) <= 10 and len(set(value['tags'])) == len(value['tags'])
    assert all(isinstance(tag, str) and 0 < len(tag) <= 32 and tag == tag.strip() and '\x00' not in tag for tag in value['tags'])
    assert value['source_client'] is None or (isinstance(value['source_client'], str) and 0 < len(value['source_client']) <= 64)
    assert all(type(value[key]) is bool for key in ('verified','pinned','suppressed'))
    assert type(value['version']) is int and value['version'] > 0 and (version is None or value['version'] == version)
    assert value['content_hash'] == content_hash(value['title'], value['approach'], value['outcome'], value['scope'])
    stamp(value['created_at']); stamp(value['updated_at'])
    return value

def header(value):
    assert set(value) - {'matched', 'reason', 'score'} == HEADER and str(UUID(value['id'])) == value['id']  # P12: recall adds matched, similar adds reason / score
    assert isinstance(value['title'], str) and isinstance(value['scope'], str) and isinstance(value['tags'], list)
    assert type(value['verified']) is bool and type(value['pinned']) is bool and stamp(value['updated_at'])
    assert BODY not in json.dumps(value)
    return value

def payload(n=0, **changes):
    return {'title': f'Fixture entry {n}', 'approach': f'approach {n} {BODY}', 'outcome': f'outcome {n} {BODY}', 'scope': 'fixture', 'tags': ['fixture', f't{n}'], **changes}

def create(client, **fields):
    response = client.post(BASE, json=fields)
    assert response.status_code == 201, response.text
    request_id(response)
    value = entry(response.json(), 1)
    assert value['source_client'] == 'user' and value['pinned'] is False and value['suppressed'] is False
    return value

def get(client, item):
    response = client.get(f"{BASE}/{item['id'] if isinstance(item, dict) else item}")
    assert response.status_code == 200, response.text
    value = entry(response.json())
    return {key: value[key] for key in FIELDS}  # P18: GET by id also carries the entry's topics

def patch(client, item, **changes):
    response = client.patch(f"{BASE}/{item['id']}", json={'expected_version': item['version'], **changes})
    assert response.status_code == 200, response.text
    value = entry(response.json(), item['version'] + 1)
    assert value['id'] == item['id'] and value['created_at'] == item['created_at'] and value['source_client'] == item['source_client']
    return value

def listed(client, **params):
    response = client.get(BASE, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {'items'}
    return [entry(value) for value in body['items']]

def ids(values):
    return [value['id'] for value in values]

def agent(client, name=CLIENT):
    """In-memory fastmcp client whose handshake clientInfo.name is `name` (fastmcp 4.1.3 reads client_info, not name)."""
    from fastmcp import Client
    from mcp.types import Implementation
    return Client(client.app.state.mcp, name=name, client_info=Implementation(name=name, version='9.9'))

def result_of(result, full=False):
    """structured_content is the object and content is its JSON text; only an id lookup may carry approach / outcome."""
    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict) and [block.type for block in result.content] == ['text']
    assert json.loads(result.content[0].text) == result.structured_content
    assert full or BODY not in result.content[0].text
    return result.structured_content

async def failed(gateway, name, arguments, forbidden=()):
    result = await gateway.call_tool(name, arguments, raise_on_error=False)
    assert result.is_error, result.structured_content
    text = ''.join(block.text for block in result.content if block.type == 'text')
    assert text
    for marker in (BODY, *forbidden):
        assert marker not in text, marker
    return text

def unused(item):
    """P11: an id lookup counts a use (P18: and adds topics); compare the entry without those."""
    return {key: item[key] for key in FIELDS - {'use_count', 'last_used_at'}}

async def recalled(gateway, item):
    """Contract §5: an id lookup returns the full entry itself as structured_content (asserted by the caller)."""
    return unused(result_of(await gateway.call_tool('memory_recall', {'id': item['id']}), full=True))

def dumped(value):
    if hasattr(value, 'model_dump'):
        value = value.model_dump(mode='json')
    return json.dumps(value, ensure_ascii=False, default=lambda item: getattr(item, '__dict__', str(item)))
