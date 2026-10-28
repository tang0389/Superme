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

@asynccontextmanager
async def session(app_factory, data_dir, sandbox):
    """Serve the hub on real TCP, export the .mcpb, run its bridge with node over stdio and yield (admin, replies)."""
    node = shutil.which('node')
    if node is None:
        pytest.skip('node runtime not found on PATH: the bridge loopback cannot run')
    app = app_factory(data_dir, require_token=True)  # P8b: the real hub requires the token; the bridge gets it from the manifest
    async with serve(app) as url:
        headers = {'Authorization': f'Bearer {app.state.runtime.token}'}
        async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=15, headers=headers) as admin:
            response = await admin.get(f'{ONBOARDING}/claude-desktop.mcpb')
            assert response.status_code == 200, response.text
            archive = Archive(response.content)
            script = sandbox / 'bridge/bridge.mjs'
            script.parent.mkdir()
            script.write_bytes(archive.read('server/bridge.mjs'))
            env = {'PATH': os.environ['PATH'], 'TMPDIR': str(sandbox / 'temp'),  # no HOME: the script needs neither
                   **json.loads(archive.read('manifest.json'))['server']['mcp_config']['env']}  # SUBERGAR_TOKEN, as Claude Desktop would set it
            process = await asyncio.create_subprocess_exec(node, str(script), f'{url}/mcp', stdin=PIPE, stdout=PIPE, stderr=PIPE, env=env, cwd=str(script.parent))
            replies = []
            try:
                for message in REQUESTS:
                    process.stdin.write((json.dumps(message) + '\n').encode())
                    await process.stdin.drain()
                    if 'id' in message:
                        line = await asyncio.wait_for(process.stdout.readline(), 15)
                        assert line.endswith(b'\n'), line
                        replies.append(json.loads(line))
                process.stdin.close()
                await asyncio.wait_for(process.wait(), 5)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            stderr = (await process.stderr.read()).decode('utf-8', 'replace')
            assert process.returncode == 0, stderr
            yield admin, replies

async def test_bridge_completes_initialize_list_and_call_over_stdio(app_factory, data_dir, sandbox):
    async with session(app_factory, data_dir, sandbox) as (_, replies):
        assert [reply['id'] for reply in replies] == [1, 2, 3]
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
