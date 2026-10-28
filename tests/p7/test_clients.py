"""Frozen client-identification acceptance: handshake registration, per-client switch, forget, encoded names, restart."""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from .helpers import CLIENTS, DISABLED, MEMORY, PROBE, TOOLS, agent, clients, enabled, error, forget, moment, path_of, tool_error

NOTE = {'title': 'Disabled probe note', 'approach': 'must never be stored', 'scope': 'probe'}

async def test_handshake_registers_name_and_version_and_tool_calls_count(client):
    assert clients(client) == {}
    async with agent(client) as gateway:
        on_handshake = clients(client)  # contract §2: initialize alone registers; asserted last so the rest still runs
        assert {tool.name for tool in await gateway.list_tools()} == TOOLS
        first = clients(client)[PROBE]
        assert first['version'] == '9.9' and first['calls'] == 0 and first['enabled'] is True
        for n in range(1, 4):
            await gateway.call_tool('memory_recall', {'scope': 'probe'})
            item = clients(client)[PROBE]
            assert item['calls'] == n and item['first_seen'] == first['first_seen'] and moment(item['last_seen']) >= moment(first['last_seen'])
    async with agent(client, version='10.0') as gateway:  # same self-reported name: one record, version refreshed, counter kept
        await gateway.call_tool('memory_recall', {'scope': 'probe'})
    async with agent(client, 'second-probe', '0.1'):
        pass
    seen = clients(client)
    assert seen[PROBE]['version'] == '10.0' and seen[PROBE]['calls'] == 4 and seen[PROBE]['first_seen'] == first['first_seen']
    assert moment(seen[PROBE]['last_seen']) >= moment(item['last_seen']) and seen[PROBE]['enabled'] is True
    assert set(on_handshake) == {PROBE} and set(seen) == {PROBE, 'second-probe'} and seen['second-probe']['calls'] == 0

async def test_unprintable_names_record_unknown_and_long_values_truncate(client, subtests):
    cases = [('empty-name', '', '1.0', 'unknown', '1.0'), ('control-chars', '\x00\x01\x7f', '1.0', 'unknown', '1.0'),
             ('long-name', 'n' * 80, '1.0', 'n' * 64, '1.0'), ('long-version', 'lv-probe', 'v' * 40, 'lv-probe', 'v' * 32)]
    for label, name, version, expected_name, expected_version in cases:
        with subtests.test(case=label):
            async with agent(client, name, version) as gateway:
                assert {tool.name for tool in await gateway.list_tools()} == TOOLS
            item = clients(client)[expected_name]
            assert item['version'] == expected_version and item['enabled'] is True and item['calls'] == 0
    assert set(clients(client)) <= {'unknown', 'n' * 64, 'lv-probe'}

async def test_disabled_client_sees_no_tools_and_calls_fail_without_executing(client):
    async with agent(client) as gateway:
        assert {tool.name for tool in await gateway.list_tools()} == TOOLS
        assert enabled(client, PROBE, False)['calls'] == 0
        assert await gateway.list_tools() == []
        assert tool_error(await gateway.call_tool('memory_remember', NOTE, raise_on_error=False)) == DISABLED
        assert client.get(MEMORY).json() == {'items': []}
    async with agent(client) as gateway:  # a fresh handshake while disabled keeps the switch and executes nothing
        assert await gateway.list_tools() == []
        assert tool_error(await gateway.call_tool('memory_remember', NOTE, raise_on_error=False)) == DISABLED
        assert tool_error(await gateway.call_tool('memory_recall', {'scope': 'probe'}, raise_on_error=False)) == DISABLED
        assert client.get(MEMORY).json() == {'items': []} and clients(client)[PROBE]['enabled'] is False
        async with agent(client, 'other-probe') as other:  # the switch is per client
            assert {tool.name for tool in await other.list_tools()} == TOOLS
            assert not (await other.call_tool('memory_recall', {'scope': 'probe'}, raise_on_error=False)).is_error
        assert enabled(client, PROBE, True)['enabled'] is True
        assert {tool.name for tool in await gateway.list_tools()} == TOOLS
        result = await gateway.call_tool('memory_remember', NOTE, raise_on_error=False)
        assert not result.is_error and result.structured_content['status'] == 'created'
    assert len(client.get(MEMORY).json()['items']) == 1
    seen = clients(client)
    assert seen[PROBE]['enabled'] is True and seen['other-probe']['enabled'] is True and seen['other-probe']['calls'] == 1

async def test_forget_removes_record_and_reconnect_registers_fresh(client):
    async with agent(client) as gateway:
        await gateway.call_tool('memory_recall', {'scope': 'probe'})
    assert enabled(client, PROBE, False)['calls'] == 1
    forget(client, PROBE)
    assert clients(client) == {}
    error(client.put(f'{CLIENTS}/{PROBE}/enabled', json={'enabled': True}), 404)
    async with agent(client, version='2.0') as gateway:
        assert {tool.name for tool in await gateway.list_tools()} == TOOLS
    item = clients(client)[PROBE]
    assert item['enabled'] is True and item['calls'] == 0 and item['version'] == '2.0'

async def test_encoded_names_unknown_names_and_strict_payloads(client, subtests):
    name = 'Probe Client/v2'
    assert path_of(name) == f'{CLIENTS}/Probe%20Client%2Fv2'
    async with agent(client, name) as gateway:
        on_handshake = client.put(f'{path_of(name)}/enabled', json={'enabled': False})  # contract §2: registered at initialize; asserted last
        await gateway.list_tools()
    assert enabled(client, name, False)['name'] == name and clients(client)[name]['enabled'] is False
    error(client.put(f'{CLIENTS}/absent-client/enabled', json={'enabled': True}), 404)
    error(client.put(f'{CLIENTS}/Probe%20Client/enabled', json={'enabled': True}), 404)
    bad = [{}, {'enabled': 'true'}, {'enabled': 1}, {'enabled': None}, {'enabled': True, 'extra': 'NO_ECHO_SENTINEL'}, [True], 'true', None]
    for index, payload in enumerate(bad):
        with subtests.test(case=index):
            error(client.put(f'{path_of(name)}/enabled', json=payload), 422, 'validation_error', forbidden=('NO_ECHO_SENTINEL',))
            assert clients(client)[name]['enabled'] is False
    assert enabled(client, name, True)['enabled'] is True
    forget(client, name)
    assert clients(client) == {}
    error(client.put(f'{path_of(name)}/enabled', json={'enabled': True}), 404)
    assert on_handshake.status_code == 200, on_handshake.text

async def test_restart_restores_clients_and_generic_resources_exclude_them(app_factory, data_dir):
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        async with agent(active, 'RESTART_SENTINEL_A') as gateway:
            await gateway.call_tool('memory_recall', {'scope': 'probe'})
        async with agent(active, 'RESTART_SENTINEL_B', '3.1') as gateway:
            on_handshake = clients(active)  # contract §2: registered at initialize; asserted last
            await gateway.list_tools()
        enabled(active, 'RESTART_SENTINEL_B', False)
        before = clients(active)
        assert set(before) == {'RESTART_SENTINEL_A', 'RESTART_SENTINEL_B'}
        assert active.get('/api/v1/resources').json() == {'items': []}
    with TestClient(app_factory(data_dir), base_url='http://localhost') as active:
        assert clients(active) == before and active.get('/ready').json()['schema_version'] == 6
        async with agent(active, 'RESTART_SENTINEL_B') as gateway:
            assert await gateway.list_tools() == []
        async with agent(active, 'RESTART_SENTINEL_A') as gateway:
            await gateway.call_tool('memory_recall', {'scope': 'probe'})
        after = clients(active)
        assert after['RESTART_SENTINEL_A']['calls'] == 2 and after['RESTART_SENTINEL_A']['first_seen'] == before['RESTART_SENTINEL_A']['first_seen']
        assert after['RESTART_SENTINEL_B']['enabled'] is False and after['RESTART_SENTINEL_B']['first_seen'] == before['RESTART_SENTINEL_B']['first_seen']
        assert 'RESTART_SENTINEL' not in active.get('/api/v1/resources').text
    with sqlite3.connect(data_dir / 'state/subergar.sqlite') as db:
        assert db.execute('PRAGMA user_version').fetchone() == (6,) and db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    assert 'RESTART_SENTINEL_B' in on_handshake
