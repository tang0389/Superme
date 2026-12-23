"""Loopback: the exported bridge.mjs, run by the local node runtime over stdio, against a real TCP hub (real library execution)."""
from __future__ import annotations

import asyncio
from asyncio.subprocess import PIPE
from contextlib import asynccontextmanager
import json
import os
import shutil

import httpx
import pytest

from .conftest import serve
from .helpers import CLIENTS, ONBOARDING, TOOLS, Archive, record

pytestmark = pytest.mark.loopback

REQUESTS = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'bridge-probe', 'version': '0.1'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'memory_recall', 'arguments': {'scope': 'probe'}}}]
# Claude Desktop's shared pool opens with a request other than initialize; the hub refuses it (400, naming the session it
# just discarded) and the initialize that follows must still open a fresh session instead of reusing that dead ID (404).
PROBE = {'jsonrpc': '2.0', 'id': 0, 'method': 'tools/list'}

async def spawn(admin, url, sandbox):
    """Export the .mcpb from the hub at url and start its bridge with node over stdio, as Claude Desktop would."""
    node = shutil.which('node')
    if node is None:
        pytest.skip('node runtime not found on PATH: the bridge loopback cannot run')
    response = await admin.post(f'{ONBOARDING}/exports/claude-desktop')
    assert response.status_code == 200, response.text
    archive = Archive(response.content)
    script = sandbox / 'bridge/bridge.mjs'
    script.parent.mkdir(exist_ok=True)
    script.write_bytes(archive.read('server/bridge.mjs'))
    env = {'PATH': os.environ['PATH'], 'TMPDIR': str(sandbox / 'temp'),  # no HOME: the script needs neither
           **json.loads(archive.read('manifest.json'))['server']['mcp_config']['env']}  # SUPERME_TOKEN, as Claude Desktop would set it
    return await asyncio.create_subprocess_exec(node, str(script), f'{url}/mcp', stdin=PIPE, stdout=PIPE, stderr=PIPE, env=env, cwd=str(script.parent))

async def exchange(process, message):
    """Write one message; return the reply line for a request, None for a notification."""
    process.stdin.write((json.dumps(message) + '\n').encode())
    await process.stdin.drain()
    if 'id' not in message:
        return None
    line = await asyncio.wait_for(process.stdout.readline(), 15)
    assert line.endswith(b'\n'), line
    return json.loads(line)

async def finish(process):
    process.stdin.close()
    try:
        await asyncio.wait_for(process.wait(), 5)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    stderr = (await process.stderr.read()).decode('utf-8', 'replace')
    assert process.returncode == 0, stderr

def hub(app_factory, data_dir):
    return app_factory(data_dir, require_token=True)  # the real hub requires the token; the bridge gets it from the manifest

def admin_client(app, url):
    """The token exists once the hub has started."""
    return httpx.AsyncClient(base_url=url, trust_env=False, timeout=15, headers={'Authorization': f'Bearer {app.state.runtime.admin_token}'})

@asynccontextmanager
async def session(app_factory, data_dir, sandbox, requests=REQUESTS):
    """Serve the hub on real TCP, run the exported bridge through the requests and yield (admin, replies)."""
    app = hub(app_factory, data_dir)
    async with serve(app) as url:
        async with admin_client(app, url) as admin:
            process = await spawn(admin, url, sandbox)
            try:
                replies = [reply for message in requests if (reply := await exchange(process, message)) is not None]
            finally:
                await finish(process)
            yield admin, replies

async def test_bridge_completes_initialize_list_and_call_over_stdio(app_factory, data_dir, sandbox):
    async with session(app_factory, data_dir, sandbox, [PROBE, *REQUESTS]) as (_, replies):
        assert [reply['id'] for reply in replies] == [0, 1, 2, 3]
        assert 'error' in replies.pop(0)
        assert all(reply['jsonrpc'] == '2.0' and 'result' in reply and 'error' not in reply for reply in replies), replies
        assert replies[0]['result']['protocolVersion'] and replies[0]['result']['serverInfo']['name']
        assert {tool['name'] for tool in replies[1]['result']['tools']} == TOOLS
        assert replies[2]['result'].get('isError') is not True and isinstance(replies[2]['result']['content'], list)

async def test_bridge_session_is_listed_as_bridge_probe(app_factory, data_dir, sandbox):
    async with session(app_factory, data_dir, sandbox) as (admin, replies):
        assert len(replies) == 3
        response = await admin.get(CLIENTS)
        assert response.status_code == 200, response.text
        items = {item['name']: record(item) for item in response.json()['items']}
        assert items['bridge-probe']['version'] == '0.1' and items['bridge-probe']['calls'] == 1 and items['bridge-probe']['enabled'] is True

async def test_bridge_reopens_its_session_after_a_hub_restart_and_presence_follows_it(app_factory, data_dir, sandbox):
    """A restarted hub no longer knows the bridge's session (404); the bridge shakes hands again with the client's
    own initialize and the call succeeds without the client noticing. The client is online while the bridge runs and
    offline as soon as it exits (it ends its session)."""
    app = hub(app_factory, data_dir)
    async with serve(app) as url:
        async with admin_client(app, url) as admin:
            process = await spawn(admin, url, sandbox)
        try:
            assert [await exchange(process, message) is not None for message in REQUESTS[:3]] == [True, False, True]
        except BaseException:
            process.kill()
            raise
    try:
        app = hub(app_factory, data_dir)
        async with serve(app, int(url.rsplit(':', 1)[1])) as again:
            assert again == url
            reply = await exchange(process, REQUESTS[3])
            assert reply['id'] == 3 and 'result' in reply and reply['result'].get('isError') is not True, reply
            async with admin_client(app, url) as admin:
                response = await admin.get(CLIENTS)
                assert {item['name']: item['online'] for item in response.json()['items']} == {'bridge-probe': True}
                await finish(process)
                response = await admin.get(CLIENTS)
                assert {item['name']: item['online'] for item in response.json()['items']} == {'bridge-probe': False}
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

async def test_a_slow_call_holds_up_nothing_and_one_lost_session_is_reopened_once(sandbox):
    """A stub hub: each POST is answered with its id; 'slow' waits for the cancellation that arrives after it."""
    from superme.core.onboarding import BRIDGE_MJS
    seen, cancelled, sessions = [], asyncio.Event(), []

    async def answer(reader, writer):
        head = (await reader.readuntil(b'\r\n\r\n')).decode().lower()
        size = next((int(line.split(':')[1]) for line in head.splitlines() if line.startswith('content-length')), 0)
        message = json.loads(await reader.readexactly(size) or b'{}')
        method, status, extra = message.get('method'), 200, ''
        sent = next((line.split(': ')[1] for line in head.splitlines() if line.startswith('mcp-session-id')), None)
        seen.append((method, sent))
        if method == 'initialize':
            sessions.append(f's{len(sessions) + 1}')
            extra = f'mcp-session-id: {sessions[-1]}\r\n'
        elif sent != (sessions[-1] if sessions else None):
            status = 404
        elif method == 'slow':
            await cancelled.wait()
        elif method == 'notifications/cancelled':
            cancelled.set()
        body = json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': {}}).encode() if 'id' in message else b''
        writer.write(f'HTTP/1.1 {status} X\r\ncontent-type: application/json\r\n{extra}content-length: {len(body)}\r\nconnection: close\r\n\r\n'.encode() + body)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, '127.0.0.1', 0)
    script = sandbox / 'bridge.mjs'
    script.write_text(BRIDGE_MJS)
    process = await asyncio.create_subprocess_exec(shutil.which('node') or pytest.skip('no node'), str(script), f'http://127.0.0.1:{server.sockets[0].getsockname()[1]}/mcp',
                                                   stdin=PIPE, stdout=PIPE, stderr=PIPE, env={'PATH': os.environ['PATH']})
    try:
        send = lambda *messages: process.stdin.write(b''.join(json.dumps({'jsonrpc': '2.0', **m}).encode() + b'\n' for m in messages))  # noqa: E731
        async def replies(count):
            return [json.loads(await asyncio.wait_for(process.stdout.readline(), 10))['id'] for _ in range(count)]
        send(REQUESTS[0], REQUESTS[1], {'id': 2, 'method': 'slow'}, {'id': 3, 'method': 'quick'})  # written at once
        assert await replies(2) == [1, 3]  # the handshake first, then the quick one, while the slow one waits
        assert [method for method, _ in seen[:2]] == ['initialize', 'notifications/initialized']
        send({'method': 'notifications/cancelled', 'params': {'requestId': 2}})
        assert await replies(1) == [2]
        sessions.append('gone')  # the hub lost the session
        send(*({'id': n, 'method': 'quick'} for n in range(10, 15)))
        assert sorted(await replies(5)) == [10, 11, 12, 13, 14] and sessions == ['s1', 'gone', 's3']
        await finish(process)
        assert seen[-1] == (None, 's3')  # DELETE of the session in use
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        server.close()
