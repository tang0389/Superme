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
# P9: Claude Desktop's shared pool opens with a request other than initialize; the hub refuses it (400, naming the session it
# just discarded) and the initialize that follows must still open a fresh session instead of reusing that dead ID (404).
PROBE = {'jsonrpc': '2.0', 'id': 0, 'method': 'tools/list'}

async def spawn(admin, url, sandbox):
    """Export the .mcpb from the hub at url and start its bridge with node over stdio, as Claude Desktop would."""
    node = shutil.which('node')
    if node is None:
        pytest.skip('node runtime not found on PATH: the bridge loopback cannot run')
    response = await admin.get(f'{ONBOARDING}/claude-desktop.mcpb')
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
    return app_factory(data_dir, require_token=True)  # P8b: the real hub requires the token; the bridge gets it from the manifest

def admin_client(app, url):
    """The token exists once the hub has started."""
    return httpx.AsyncClient(base_url=url, trust_env=False, timeout=15, headers={'Authorization': f'Bearer {app.state.runtime.token}'})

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
    """P9: a restarted hub no longer knows the bridge's session (404); the bridge shakes hands again with the client's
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
