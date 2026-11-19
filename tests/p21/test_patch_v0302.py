"""v0.30.2 (supervisor, user 2026-11-19): the order the Resources page shows its lists in (resources of a type, a connection's endpoints)
is kept for display only: every list Superme returns, the one Agents see included, keeps the order resources were added in, and no
version changes. An order for a list that changed meanwhile, or for another type, is refused. In-process app, no network."""
from __future__ import annotations

ORDER, CONNECTIONS = '/api/v1/resource-order', '/api/v1/api/connections'


def endpoint(name):
    return {'name': name, 'method': 'POST', 'path': f'/{name}', 'description': '', 'capability': None, 'input_schema': None, 'sample': None, 'enabled': True}


def test_the_display_order_changes_no_list_superme_returns(client):
    def add(name, *endpoints):
        made = client.post(CONNECTIONS, json={'name': name, 'base_url': f'https://{name.lower()}.example.com/v1', 'auth': {'type': 'none'},
                                              'endpoints': [endpoint(item) for item in endpoints]})
        assert made.status_code == 201, made.text
        return made.json()['id']

    def listed():
        return [(item['name'], item['version'], [e['name'] for e in item['endpoints']]) for item in client.get(CONNECTIONS).json()['items']]

    a, b, c = add('A', 'first', 'second'), add('B'), add('C')
    before = listed()
    assert client.put(ORDER, json={'name': 'api', 'keys': [c, a, b]}).status_code == 204
    assert client.put(ORDER, json={'name': f'endpoints:{a}', 'keys': ['second', 'first']}).status_code == 204
    assert client.get(ORDER).json() == {'lists': {'api': [c, a, b], f'endpoints:{a}': ['second', 'first']}}
    assert listed() == before and [item['name'] for item in client.app.state.api_gateway.list()] == ['A', 'B', 'C']
    d = add('D')
    for stale, status in (({'name': 'api', 'keys': [c, a, b]}, 409), ({'name': 'api', 'keys': [c, a, b, d, d]}, 409), ({'name': 'mcp', 'keys': [a]}, 409),
                          ({'name': f'endpoints:{a}', 'keys': ['first']}, 409), ({'name': f'endpoints:{"0" * 8}-0000-4000-8000-{"0" * 12}', 'keys': []}, 404)):
        assert client.put(ORDER, json=stale).status_code == status, stale
    assert client.delete(f'{CONNECTIONS}/{a}', params={'expected_version': before[0][1]}).status_code == 204
    assert client.put(ORDER, json={'name': 'api', 'keys': [d, c, b]}).status_code == 204
    assert client.get(ORDER).json() == {'lists': {'api': [d, c, b]}}  # a deleted connection's endpoint order goes too
