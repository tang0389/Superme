"""Gateway acceptance through the real FastMCP in-memory client: two fixed tools, remember statuses, recall discipline, logs, guards."""
from __future__ import annotations

import json
import os
import socket
import subprocess
from uuid import uuid4

from .helpers import BASE, BODY, CLIENT, HEADER, TOOLS, agent, create, dumped, error, failed, get, header, ids, listed, patch, payload, recalled, result_of, unused

def remembered(n=0, **changes):
    return {'title': f'Remembered note {n}', 'approach': f'agent approach {n} {BODY}', 'outcome': f'agent outcome {n} {BODY}', 'scope': 'fixture', 'tags': ['agent', f'r{n}'], **changes}

async def recall(gateway, **arguments):
    result = result_of(await gateway.call_tool('memory_recall', arguments))
    assert set(result) - {'more'} == {'entries', 'semantic'} and isinstance(result['entries'], list)  # adds 'semantic'
    return [header(value) for value in result['entries']]

async def test_handshake_and_list_tools_expose_two_fixed_tools_without_entry_text(client):
    item = create(client, title='TITLE_SENTINEL_P5 deploy', approach=f'steps {BODY}', outcome=f'lesson {BODY}', scope='SCOPE_SENTINEL_P5', tags=['TAG_SENTINEL_P5'])
    async with agent(client) as gateway:
        tools = await gateway.list_tools()
        text = dumped(gateway.initialize_result) + ''.join(dumped(tool) + tool.name + str(tool.description) + json.dumps(tool.input_schema) for tool in tools)
    assert sorted(tool.name for tool in tools) == sorted(TOOLS)
    for marker in (BODY, 'TITLE_SENTINEL_P5', 'SCOPE_SENTINEL_P5', 'TAG_SENTINEL_P5', item['id']):
        assert marker not in text, marker
    schema = {tool.name: tool.input_schema for tool in tools}
    assert {'title', 'approach', 'outcome', 'scope', 'tags', 'verified', 'allow_similar'} <= set(schema['memory_remember']['properties'])
    assert {'id', 'query', 'scope', 'tags', 'limit'} <= set(schema['memory_recall']['properties'])
    assert all(isinstance(tool.description, str) and tool.description for tool in tools)

async def test_remember_creates_with_client_info_header_and_full_entry(client):
    fields = remembered(0, tags=['agent', 'dup', 'agent'], verified=True)
    async with agent(client) as gateway:
        result = result_of(await gateway.call_tool('memory_remember', fields))
    assert result['status'] == 'created' and 'entry' in result and set(result) <= {'status', 'entry', 'similar', 'new_scope', 'known_scopes'}  # scope hint
    head = header(result['entry'])
    assert head['title'] == fields['title'] and head['scope'] == 'fixture' and head['tags'] == ['agent', 'dup'] and head['verified'] is True and head['pinned'] is False
    item = get(client, head['id'])
    assert item['source_client'] == CLIENT and item['approach'] == fields['approach'] and item['outcome'] == fields['outcome'] and item['version'] == 1
    assert item['pinned'] is False and item['suppressed'] is False and head == {key: item[key] for key in HEADER} and listed(client) == [item]
    long_name = 'c' * 80
    async with agent(client, long_name) as gateway:
        second = result_of(await gateway.call_tool('memory_remember', remembered(1, title='Completely unrelated wording')))
    assert second['status'] == 'created'
    source = get(client, second['entry']['id'])['source_client']
    assert source is None or (len(source) <= 64 and long_name.startswith(source)), source

async def test_remember_exists_suppressed_similar_and_allow_similar(client):
    first = create(client, title='Deploy FastAPI with uvicorn', approach=f'run uvicorn {BODY}', scope='superme', tags=['deploy'])
    variant = {'title': 'deploy FASTAPI with  uvicorn', 'approach': f'RUN   uvicorn {BODY}', 'scope': 'Superme', 'tags': ['other']}
    async with agent(client) as gateway:
        exists = result_of(await gateway.call_tool('memory_remember', variant))
        assert exists['status'] == 'exists' and exists.get('entry', first)['id'] == first['id'] and not exists.get('similar')
        hidden = patch(client, first, suppressed=True)
        suppressed = result_of(await gateway.call_tool('memory_remember', variant))
        assert suppressed['status'] == 'suppressed' and first['id'] not in json.dumps(suppressed) and first['title'] not in json.dumps(suppressed)
        assert listed(client) == [] and listed(client, suppressed='true') == [hidden]
        second = create(client, title='Deploy FastAPI behind nginx', approach=f'proxy {BODY}', scope='superme')
        # near-identical titles only (Graphiti's fuzzy name rule); candidates carry reason and score
        similar = result_of(await gateway.call_tool('memory_remember', remembered(2, title='Deploy FastAPI behind nginx!')))
        assert similar['status'] == 'similar' and 'entry' not in similar and ids(map(header, similar['similar'])) == [second['id']]
        assert similar['similar'][0]['reason'] == 'title' and similar['similar'][0]['score'] == 1.0
        more = [create(client, title=f'Deploy FastAPI variant {n}', approach=f'variant {n} {BODY}', scope='superme') for n in range(4)]
        similar = result_of(await gateway.call_tool('memory_remember', remembered(2, title='Deploy FastAPI variant')))
        assert similar['status'] == 'similar' and len(similar['similar']) == 4 and set(ids(map(header, similar['similar']))) == set(ids(more))
        assert first['id'] not in json.dumps(similar) and len(listed(client)) == 5
        created = result_of(await gateway.call_tool('memory_remember', remembered(2, title='Deploy FastAPI variant', allow_similar=True)))
        assert created['status'] == 'created' and header(created['entry'])['title'] == 'Deploy FastAPI variant' and len(listed(client)) == 6
        again = result_of(await gateway.call_tool('memory_remember', remembered(2, title='Deploy FastAPI variant', allow_similar=True)))
        assert again['status'] == 'exists' and len(listed(client)) == 6
        unrelated = result_of(await gateway.call_tool('memory_remember', remembered(3, title='Rotate database credentials quarterly')))
        assert unrelated['status'] == 'created' and len(listed(client)) == 7
    assert get(client, created['entry']['id'])['source_client'] == CLIENT

async def test_remember_rejects_invalid_input_with_fixed_text_and_no_echo(client, subtests):
    base = remembered(4)
    fixed = [('missing-scope', {k: v for k, v in base.items() if k != 'scope'}), ('missing-title', {k: v for k, v in base.items() if k != 'title'}),
             ('missing-approach', {k: v for k, v in base.items() if k != 'approach'}), ('approach-5000', {**base, 'approach': 'x' * 5000}),
             ('title-121', {**base, 'title': 'y' * 121}), ('scope-201', {**base, 'scope': 'z' * 201}), ('outcome-4001', {**base, 'outcome': 'w' * 4001}),
             ('tags-11', {**base, 'tags': [f't{i}' for i in range(11)]}), ('tag-33', {**base, 'tags': ['v' * 33]})]
    other = [('title-blank', {**base, 'title': '   '}), ('nul', {**base, 'title': 'a\x00b'}), ('tags-type', {**base, 'tags': 'not-a-list'}),
             ('verified-type', {**base, 'verified': 'yes'}), ('no-arguments', {})]
    texts = {}
    async with agent(client) as gateway:
        for label, arguments in fixed + other:
            with subtests.test(case=label):
                texts[label] = await failed(gateway, 'memory_remember', arguments, forbidden=('x' * 64, 'y' * 64, 'z' * 64, 'w' * 64, 'v' * 33, 'agent approach 4'))
    assert len({texts[label] for label, _ in fixed if label in texts}) == 1, texts
    assert listed(client) == [] and listed(client, suppressed='true') == []

async def test_recall_by_id_filters_limit_default_order_and_suppression(client, subtests):
    e1 = create(client, title='部署 FastAPI 服务', approach=f'uvicorn workers {BODY}', scope='superme', tags=['deploy', 'python'], verified=True)
    e2 = create(client, title='Rotate tokens', approach=f'中文 mixed notes on 部署 {BODY}', scope='ops', tags=['security'])
    e3 = patch(client, create(client, title='Pin python version', approach=f'uv pin {BODY}', scope='superme', tags=['python']), pinned=True)
    hidden = patch(client, create(client, title='HIDDEN_P5 部署 note', approach=f'hidden {BODY}', scope='superme', tags=['python', 'deploy']), suppressed=True)
    bulk = [create(client, title=f'Bulk note {n}', approach=f'bulk {n} {BODY}', scope='bulk', tags=['bulk']) for n in range(7)]
    async with agent(client) as gateway:
        full = await recalled(gateway, e3)
        for arguments in ({'id': hidden['id']}, {'id': str(uuid4())}, {'id': 'not-a-uuid'}, {'scope': 'bulk', 'limit': 0}, {'scope': 'bulk', 'limit': 21}):
            with subtests.test(rejected=arguments):
                await failed(gateway, 'memory_recall', arguments, forbidden=('HIDDEN_P5', hidden['id']))
        for arguments in ({}, {'limit': 5}):  # no condition returns the topic index instead of an error
            assert result_of(await gateway.call_tool('memory_recall', arguments)) == {'topics': [], 'unfiled': 10}
        expectations = [({'query': '部署'}, [e1, e2]), ({'query': 'FastAPI 部署'}, [e1]), ({'query': '署'}, [e1, e2]), ({'query': 'tokens'}, [e2]),
                        ({'query': 'uvicorn 服务'}, [e1]), ({'scope': 'superme'}, [e1, e3]), ({'tags': ['python']}, [e1, e3]), ({'scope': 'superme', 'tags': ['deploy']}, [e1]),
                        ({'query': 'python', 'scope': 'ops'}, []), ({'query': 'hidden'}, []), ({'query': 'note', 'scope': 'superme'}, []),
                        ({'scope': 'bulk', 'limit': 20}, bulk), ({'query': 'bulk', 'limit': 7}, bulk)]
        for arguments, expected in expectations:
            with subtests.test(arguments=arguments):
                heads = await recall(gateway, **arguments)
                assert set(ids(heads)) == {e['id'] for e in expected} and 'HIDDEN_P5' not in json.dumps(heads)
        by_scope = await recall(gateway, scope='bulk')
        assert len(by_scope) == 5 and [h['updated_at'] for h in by_scope] == sorted((h['updated_at'] for h in by_scope), reverse=True)
        assert len(await recall(gateway, scope='bulk', limit=1)) == 1 and len(await recall(gateway, tags=['bulk'], limit=6)) == 6
        heads = {h['id']: h for h in await recall(gateway, scope='superme')}
        # Adds matched to recall headers
        assert {k: v for k, v in heads[e1['id']].items() if k != 'matched'} == {key: e1[key] for key in HEADER} and heads[e3['id']]['pinned'] is True and heads[e1['id']]['pinned'] is False
        assert heads[e1['id']]['verified'] is True and heads[e3['id']]['verified'] is False
    assert full == unused(e3) and full['pinned'] is True

async def test_recall_total_bytes_capped_at_8_kib_by_truncating_entry_count(client):
    for n in range(40):
        create(client, title=(f'{n:03d} ' + 'capacity title ' * 9)[:120], approach=f'cap {n} {BODY}', scope='cap', tags=[f'{n:02d}{k:02d}' + 'g' * 28 for k in range(10)])
    assert len(listed(client, scope='cap', limit=200)) == 40
    async with agent(client) as gateway:
        for arguments in ({'scope': 'cap', 'limit': 20}, {'query': 'capacity title', 'limit': 20}, {'tags': ['0000' + 'g' * 28]}, {'scope': 'cap'}):
            result = await gateway.call_tool('memory_recall', arguments)
            value = dict(result_of(result))
            more = value.pop('more', 0)
            assert set(value) == {'entries', 'semantic'} and (more > 0) == (arguments.get('limit') == 20)  # what did not fit is counted
            entries = [header(item) for item in value['entries']]
            assert len(result.content[0].text.encode()) <= 8192 and len(json.dumps(result.structured_content, separators=(',', ':')).encode()) <= 8192
            assert 1 <= len(entries) <= arguments.get('limit', 5) and all(len(h['title']) == 120 and len(h['tags']) == 10 for h in entries)
        assert len(await recall(gateway, scope='cap', limit=20)) < 20 and len(await recall(gateway, scope='cap', limit=3)) == 3

async def test_pinned_entries_are_never_changed_by_tool_calls(client):
    pinned = patch(client, create(client, title='Pinned guidance', approach=f'keep {BODY}', outcome='stable', scope='superme', tags=['pin']), pinned=True)
    async with agent(client) as gateway:
        assert {tool.name for tool in await gateway.list_tools()} == TOOLS
        exists = result_of(await gateway.call_tool('memory_remember', {'title': 'PINNED guidance', 'approach': f'KEEP {BODY}', 'outcome': 'Stable', 'scope': 'SUPERME', 'tags': ['other'], 'verified': True}))
        assert exists['status'] == 'exists' and get(client, pinned) == pinned
        similar = result_of(await gateway.call_tool('memory_remember', remembered(5, title='Pinned guidance!')))  # near-identical title
        assert similar['status'] == 'similar' and ids(similar['similar']) == [pinned['id']] and header(similar['similar'][0])['pinned'] is True
        created = result_of(await gateway.call_tool('memory_remember', remembered(5, title='Pinned guidance!', allow_similar=True)))
        assert created['status'] == 'created' and created['entry']['id'] != pinned['id']
        full = await recalled(gateway, pinned)
        assert set(ids(await recall(gateway, query='pinned guidance'))) <= {pinned['id'], created['entry']['id']}
    assert unused(get(client, pinned)) == unused(pinned) and pinned['version'] == 2 and pinned['pinned'] is True and len(listed(client)) == 2
    assert full == unused(pinned)

async def test_memory_text_never_reaches_logs_while_tool_events_do(client, data_dir):
    item = create(client, title='LOG_TITLE_SENTINEL_P5', approach=f'approach {BODY}', outcome=f'outcome {BODY}', scope='LOG_SCOPE_SENTINEL_P5', tags=['LOG_TAG_SENTINEL_P5'])
    item = patch(client, item, outcome=f'changed {BODY}')
    error(client.post(BASE, json={'title': 'LOG_TITLE_SENTINEL_P5', 'approach': BODY, 'scope': 'LOG_SCOPE_SENTINEL_P5', 'tags': ['x' * 33]}), 422)
    error(client.post(BASE, json={'title': item['title'], 'approach': item['approach'], 'outcome': item['outcome'], 'scope': item['scope']}), 409, 'memory_exists')
    async with agent(client) as gateway:
        assert result_of(await gateway.call_tool('memory_remember', remembered(6, title='LOG_TITLE_SENTINEL_P5 second', allow_similar=True)))['status'] == 'created'
        assert result_of(await gateway.call_tool('memory_remember', remembered(6, title='LOG_TITLE_SENTINEL_P5 second!')))['status'] == 'similar'  # near-identical title
        assert await recall(gateway, query='LOG_TITLE_SENTINEL_P5') and await recall(gateway, scope='LOG_SCOPE_SENTINEL_P5', tags=['LOG_TAG_SENTINEL_P5'])
        full = await recalled(gateway, item)
        await failed(gateway, 'memory_remember', {'title': 'LOG_TITLE_SENTINEL_P5', 'approach': 'y' * 5000, 'scope': 'LOG_SCOPE_SENTINEL_P5'})
        await failed(gateway, 'memory_recall', {'query': 'LOG_TITLE_SENTINEL_P5', 'limit': 0})
    assert client.delete(f"{BASE}/{item['id']}", params={'expected_version': item['version']}).status_code == 204
    logs = b''.join(path.read_bytes() for path in (data_dir / 'logs').rglob('*') if path.is_file())
    assert b'memory_tool' in logs and b'memory_remember' in logs and b'memory_recall' in logs
    for marker in (b'LOG_TITLE_SENTINEL_P5', b'LOG_SCOPE_SENTINEL_P5', b'LOG_TAG_SENTINEL_P5', BODY.encode(), b'y' * 64, b'x' * 33):
        assert marker not in logs, marker
    assert full == unused(item)

async def test_no_subprocess_or_network_during_any_operation(client, monkeypatch):
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('Memory operation touched process/network')
    for owner, name in [(subprocess, 'Popen'), (socket.socket, 'connect'), (socket, 'create_connection'), (os, 'system')]:
        monkeypatch.setattr(owner, name, forbidden)
    item = patch(client, create(client, **payload(9)), verified=True)
    assert listed(client, q='Fixture') == [item] and get(client, item) == item
    async with agent(client) as gateway:
        assert len(await gateway.list_tools()) == 13  # plus library_wiki_read and library_wiki_write; plus library_graph_read and library_graph_write; plus the three fixed library tools; plus skill_list / skill_read; memory_update; memory_topic
        assert result_of(await gateway.call_tool('memory_remember', remembered(7, allow_similar=True)))['status'] == 'created'
        assert len(await recall(gateway, scope='fixture')) == 2
        full = await recalled(gateway, item)
        await failed(gateway, 'memory_remember', {'title': 'x'})
    assert client.delete(f"{BASE}/{item['id']}", params={'expected_version': 2}).status_code == 204 and not attempts
    assert full == unused(item)
