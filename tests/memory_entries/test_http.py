"""HTTP acceptance for memory entries: CRUD with CAS, validation table, hash dedup, list filters, restart, generic resources."""
from __future__ import annotations

import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient

from .helpers import BASE, BODY, create, error, get, ids, listed, patch, payload

ECHO = 'NO_ECHO_SENTINEL_P5'

def test_create_get_patch_only_given_fields_cas_and_delete(client):
    item = create(client, title='  Deploy with uvicorn  ', approach=f'  run uvicorn  {BODY}  ', scope=' superme ', tags=['deploy', ' python ', 'deploy'])
    assert item['title'] == 'Deploy with uvicorn' and item['approach'] == f'run uvicorn  {BODY}' and item['scope'] == 'superme'
    assert item['tags'] == ['deploy', 'python'] and item['outcome'] == '' and item['verified'] is False
    assert get(client, item) == item and listed(client) == [item]
    url = f"{BASE}/{item['id']}"
    edited = patch(client, item, outcome=f'worked {BODY}', verified=True)
    assert edited['outcome'] == f'worked {BODY}' and edited['verified'] is True and edited['version'] == 2 and edited['updated_at'] >= item['updated_at']
    assert {**edited, 'outcome': '', 'verified': False, 'version': 1, 'updated_at': item['updated_at'], 'content_hash': item['content_hash']} == item
    pinned = patch(client, edited, pinned=True, tags=['x'])
    assert pinned['pinned'] and pinned['tags'] == ['x'] and pinned['version'] == 3 and pinned['content_hash'] == edited['content_hash']
    assert get(client, item) == pinned and listed(client) == [pinned]
    error(client.patch(url, json={'expected_version': 2, 'title': 'stale'}), 409, 'version_conflict')
    error(client.delete(url, params={'expected_version': 2}), 409, 'version_conflict')
    assert get(client, item) == pinned
    assert client.delete(url, params={'expected_version': 3}).status_code == 204
    assert listed(client) == [] and listed(client, suppressed='true') == []
    for response in [client.get(url), client.patch(url, json={'expected_version': 1, 'title': 'gone'}), client.delete(url, params={'expected_version': 1}),
                     client.get(f'{BASE}/{uuid4()}')]:
        error(response, 404, 'not_found')

def test_validation_table_rejects_without_echo_or_row(client, subtests):
    base = create(client, **payload(0))
    url = f"{BASE}/{base['id']}"
    good = payload(1, outcome=ECHO)
    changes = [{'title': value} for value in ('', '   ', 'x' * 121, 'a\x00b', 1, None, ['t'])]
    changes += [{'approach': value} for value in ('', ' \n ', 'x' * 4001, 'a\x00b', 2, None, {'a': 1})]
    changes += [{'scope': value} for value in ('', ' ', 'x' * 201, 'a\x00b', 3, None, [])]
    changes += [{'outcome': value} for value in ('x' * 4001, 'a\x00b', 4, ['x'])]
    changes += [{'tags': value} for value in ([f't{i}' for i in range(11)], ['x' * 33], [''], ['  '], [5], 'tag', {'a': 1}, ['a\x00b'], [None])]
    changes += [{'verified': value} for value in ('true', 1, None, 'yes')]
    changes += [{'unknown': ECHO}, {'pinned': True}, {'suppressed': False}, {'source_client': 'agent'}, {'id': str(uuid4())}, {'version': 1}, {'content_hash': 'x'}]
    cases = [('post', BASE, {**good, **change}) for change in changes]
    cases += [('post', BASE, {key: value for key, value in good.items() if key != missing}) for missing in ('title', 'approach', 'scope')]
    cases += [('post', BASE, []), ('post', BASE, 'text'), ('post', BASE, None)]
    cases += [('patch', url, {'expected_version': value, 'title': ECHO}) for value in (0, -1, '1', 1.5, True, None, [1])]
    cases += [('patch', url, {'title': ECHO}), ('patch', url, {'expected_version': 1}), ('patch', url, {'expected_version': 1, 'unknown': ECHO}),
              ('patch', url, {'expected_version': 1, 'title': ''}), *(('patch', url, {'expected_version': 1, field: None}) for field in ('title', 'outcome', 'tags', 'verified', 'details', 'pinned', 'suppressed')), ('patch', url, {'expected_version': 1, 'title': 'x' * 121}),
              ('patch', url, {'expected_version': 1, 'approach': 'x' * 4001}), ('patch', url, {'expected_version': 1, 'approach': ''}),
              ('patch', url, {'expected_version': 1, 'outcome': 'x' * 4001}), ('patch', url, {'expected_version': 1, 'scope': 'a\x00b'}),
              ('patch', url, {'expected_version': 1, 'scope': 'x' * 201}), ('patch', url, {'expected_version': 1, 'tags': ['x' * 33]}),
              ('patch', url, {'expected_version': 1, 'tags': [f't{i}' for i in range(11)]}), ('patch', url, {'expected_version': 1, 'tags': 'tag'}),
              ('patch', url, {'expected_version': 1, 'pinned': 'yes'}), ('patch', url, {'expected_version': 1, 'suppressed': 1}),
              ('patch', url, {'expected_version': 1, 'verified': 'true'}), ('patch', url, {'expected_version': 1, 'source_client': 'agent'}),
              ('patch', url, {'expected_version': 1, 'version': 2}), ('patch', url, {'expected_version': 1, 'id': str(uuid4())})]
    for index, (method, target, body) in enumerate(cases):
        with subtests.test(case=index, method=method, body=str(body)[:60]):
            error(getattr(client, method)(target, json=body), 422, forbidden=(ECHO, 'x' * 100))
    for params in ({}, {'expected_version': 0}, {'expected_version': -1}, {'expected_version': 'x'}, {'expected_version': 1.5}):
        with subtests.test(case='delete', params=params):
            error(client.delete(url, params=params), 422)
    assert listed(client) == [base] and listed(client, suppressed='true') == [] and get(client, base) == base

def test_content_hash_dedup_across_post_patch_and_suppression(client):
    item = create(client, title='Title Case', approach=f'do   the thing {BODY}', outcome='it  worked', scope='Proj A')
    twin = {'title': 'title case', 'approach': f'DO the  thing\t{BODY}', 'outcome': 'IT worked', 'scope': 'proj   a'}
    error(client.post(BASE, json=twin), 409, 'memory_exists')
    error(client.post(BASE, json={**twin, 'tags': ['tags', 'do', 'not', 'count']}), 409, 'memory_exists')
    other = create(client, title='Other', approach=f'other {BODY}', scope='proj a')
    error(client.patch(f"{BASE}/{other['id']}", json={'expected_version': 1, **twin}), 409, 'memory_exists')
    error(client.patch(f"{BASE}/{other['id']}", json={'expected_version': 1, 'title': 'TITLE CASE', 'approach': item['approach'], 'outcome': 'it worked', 'scope': 'proj a'}), 409, 'memory_exists')
    assert get(client, other) == other and set(ids(listed(client))) == {item['id'], other['id']}
    different = create(client, **{**twin, 'outcome': 'a different lesson'})
    assert different['content_hash'] != item['content_hash'] and len({item['content_hash'], other['content_hash'], different['content_hash']}) == 3
    hidden = patch(client, item, suppressed=True)
    assert hidden['suppressed'] is True and hidden['content_hash'] == item['content_hash']
    error(client.post(BASE, json=twin), 409, 'memory_exists')
    error(client.patch(f"{BASE}/{other['id']}", json={'expected_version': 1, **twin}), 409, 'memory_exists')
    assert set(ids(listed(client))) == {other['id'], different['id']} and listed(client, suppressed='true') == [hidden]
    restored = patch(client, hidden, suppressed=False)
    assert restored['suppressed'] is False and set(ids(listed(client))) == {item['id'], other['id'], different['id']}

def test_list_filters_query_scope_tag_limit_and_suppressed(client, subtests):
    e1 = create(client, title='部署 FastAPI 服务', approach=f'uvicorn workers {BODY}', scope='superme', tags=['deploy', 'python'])
    e2 = create(client, title='Rotate tokens', approach=f'中文 mixed notes on 部署 {BODY}', outcome=f'lesson learnt {BODY}', scope='ops', tags=['security'])
    e3 = create(client, title='Pin python version', approach=f'uv pin {BODY}', scope='superme', tags=['python'])
    expectations = [({'q': '部署'}, [e1, e2]), ({'q': '署'}, [e1, e2]), ({'q': 'FastAPI 部署'}, [e1]), ({'q': 'Tokens'}, [e2]), ({'q': 'security'}, [e2]),
                    ({'q': 'learnt'}, [e2]), ({'q': 'uvicorn 服务'}, [e1]), ({'q': 'python'}, [e1, e3]), ({'q': 'nothing-matches'}, []),
                    ({'scope': 'superme'}, [e1, e3]), ({'scope': 'nowhere'}, []), ({'tag': 'python'}, [e1, e3]), ({'tag': 'deploy', 'scope': 'superme'}, [e1]),
                    ({'q': 'python', 'scope': 'ops'}, []), ({'q': '部署', 'tag': 'security'}, [e2]), ({}, [e1, e2, e3]), ({'suppressed': 'false'}, [e1, e2, e3])]
    for params, expected in expectations:
        with subtests.test(params=params):
            assert set(ids(listed(client, **params))) == {e['id'] for e in expected}
    assert len(listed(client, limit=1)) == 1 and len(listed(client, limit=2)) == 2 and len(listed(client, limit=200)) == 3
    for params in ({'limit': 0}, {'limit': 201}, {'limit': 'x'}, {'limit': 1.5}, {'suppressed': 'maybe'}):
        with subtests.test(rejected=params):
            error(client.get(BASE, params=params), 422)
    hidden = patch(client, e3, suppressed=True)
    for params in ({}, {'scope': 'superme'}, {'tag': 'python'}, {'q': 'pin'}, {'q': 'python'}):
        with subtests.test(hidden=params):
            assert hidden['id'] not in ids(listed(client, **params))
    assert listed(client, suppressed='true') == [hidden] and listed(client, suppressed='true', scope='ops') == []
    assert listed(client, suppressed='true', q='pin') == [hidden] and ids(listed(client, scope='superme')) == [e1['id']]

def test_restart_restores_entries_and_search(app_factory, data_dir):
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        first = create(active, title='持久化 FastAPI 记忆', approach=f'restart {BODY}', scope='superme', tags=['restart'])
        second = patch(active, create(active, **payload(2)), pinned=True)
        hidden = patch(active, create(active, **payload(3)), suppressed=True)
        assert ids(listed(active, q='记忆')) == [first['id']]
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        assert get(active, first) == first and get(active, second) == second and get(active, hidden) == hidden
        assert set(ids(listed(active))) == {first['id'], second['id']} and listed(active, suppressed='true') == [hidden]
        assert ids(listed(active, q='持久化 restart')) == [first['id']] and ids(listed(active, q='Fixture', tag='t2')) == [second['id']]
        assert active.get('/ready').json()['schema_version'] == 24
        third = create(active, title='After restart', approach=f'indexed after reopen {BODY}', scope='superme')
        assert ids(listed(active, q='reopen')) == [third['id']]
        error(active.post(BASE, json={'title': first['title'].upper(), 'approach': first['approach'], 'scope': first['scope']}), 409, 'memory_exists')
    with sqlite3.connect(data_dir / 'state/superme.sqlite') as db:
        assert db.execute('PRAGMA user_version').fetchone() == (24,) and db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)

def test_generic_resources_exclude_memory_and_origin_host_guard_persists_nothing(client):
    item = create(client, **payload(4))
    assert client.get('/api/v1/resources').json() == {'items': []}
    error(client.get(f"/api/v1/resources/{item['id']}"), 404, 'not_found')
    for header in ({'Host': 'evil.example'}, {'Origin': 'https://evil.example'}, {'Origin': 'null'}):
        status = 400 if 'Host' in header else 403
        error(client.post(BASE, json=payload(5), headers=header), status, forbidden=('evil.example',))
        error(client.patch(f"{BASE}/{item['id']}", json={'expected_version': 1, 'title': 'hijack'}, headers=header), status, forbidden=('evil.example',))
        error(client.delete(f"{BASE}/{item['id']}", params={'expected_version': 1}, headers=header), status, forbidden=('evil.example',))
    assert listed(client) == [item] and get(client, item) == item and client.get('/api/v1/resources').json() == {'items': []}
