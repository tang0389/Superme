"""P14 fixtures: P10's sandbox, MemoryKeyring, Tool helpers and Gateway (real /mcp route over ASGI, a stateful session per clientInfo
name, no TCP); production client default (P13); API calls go to a MockTransport; MCP upstreams are a project-owned FastMCP stdio fixture."""
from __future__ import annotations

import json
import re

import httpx2
import pytest

from p7.helpers import clients, enabled  # noqa: F401
from p10.conftest import BASE, TOOLS, Gateway, add, data_dir, inside, keyring, sandbox, source, succeed  # noqa: F401

SERVERS, APIS = '/api/v1/mcp/servers', '/api/v1/api/connections'
TITLES = ('MCP servers', 'Models (API endpoints, by capability)', 'Tools')  # §2: fixed titles and order
URL, HEADER, ENV = 'https://url-sentinel-p14.invalid/v1', 'HEADER_SENTINEL_P14', 'ENV_SENTINEL_P14'
UPSTREAM = ("import sys\nfrom fastmcp import FastMCP\napp = FastMCP('p14 fixture', instructions='UPSTREAM_INSTRUCTIONS_SENTINEL_P14')\n"
            "for name in sys.argv[1:]:\n    app.tool(lambda: 'ok', name=name, description=f'Upstream tool {name}.')\napp.run(transport='stdio', show_banner=False)\n")

@pytest.fixture
def start(data_dir, keyring):
    from fastapi.testclient import TestClient
    from superme.app import create_app
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json={'ok': True}))
    return lambda: TestClient(create_app(data_dir=inside(data_dir), require_token=False, keyring=keyring, transport=transport),
                              base_url=BASE, raise_server_exceptions=False)

class Session(Gateway):  # P10's Gateway, keeping what initialize returned as `instructions`
    def request(self, method, params):
        message = super().request(method, params)
        self.instructions = message['result'].get('instructions') if method == 'initialize' else self.instructions
        return message

def trusted(active, name):
    """P13: a first listing registers the client disabled; the user switches it on; -> a fresh session of that client."""
    Session(active, name).tools()
    enabled(active, name, True)
    return Session(active, name)

def mapped(text, base):
    """§2: the map follows the original text after a blank line -> {title: item lines}, titles in the fixed order; English, ≤ 4096."""
    assert text.startswith(base + '\n\n') and len(text) <= 4096 and not re.search(r'[　-鿿]', text), text
    groups = []
    for line in filter(str.strip, text[len(base):].splitlines()):
        groups[-1][1].append(line) if line.startswith('- ') else groups.append((line, []))
    found = {next(title for title in TITLES if title in head): items for head, items in groups if items}
    assert list(found) == [title for title in TITLES if title in found], text
    return found

def discover(active, name, version='2026-07-28'):
    """Protocol simulation of a 2026-07-28 client: one self-contained server/discover POST, no session -> its result."""
    meta = {f'io.modelcontextprotocol/{key}': value for key, value in
            (('protocolVersion', version), ('clientCapabilities', {}), ('clientInfo', {'name': name, 'version': '0.1'}))}
    response = active.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'server/discover', 'params': {'_meta': meta}},
                           headers={'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': version, 'Mcp-Method': 'server/discover'})
    assert response.status_code == 200, response.text
    return json.loads(([line[5:] for line in response.text.split('\n') if line.startswith('data:')] or [response.text])[-1])['result']

def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()

def put(active, path, item, key, **body):
    return ok(active.put(f"{path}/{item['id']}/{key}", json={'expected_version': item['version'], **body}))

def server(active, sandbox, name, tools, selected=None, description='', on=True):
    """The fixture with these tool names (command, args, cwd, an env value), tested (P9: the first discovery enables all)."""
    script = source(sandbox, 'upstream.py', UPSTREAM)
    config = {'transport': 'stdio', 'command': 'python', 'args': [str(script), *tools], 'cwd': str(script.parent), 'env': {'P14_ENV': ENV}}
    item = ok(active.post(SERVERS, json={'name': name, 'description': description, 'config': config}), 201)
    item = ok(active.post(f"{SERVERS}/{item['id']}/test", json={'expected_version': item['version']}))
    item = put(active, SERVERS, item, 'tools', selected_tools=selected) if selected else item
    return item if on else put(active, SERVERS, item, 'enabled', enabled=False)

def connection(active, name, endpoints, tested=True):
    """P3: (name, capability, enabled) endpoints and a static header; tested with the first endpoint and switched on unless tested=False."""
    endpoints = [{'name': key, 'method': 'POST', 'path': f'/{key}', 'description': '', 'capability': capability, 'input_schema': None,
                  'sample': {'input': 'hi'}, 'enabled': on} for key, capability, on in endpoints]
    item = ok(active.post(APIS, json={'name': name, 'base_url': URL, 'auth': {'type': 'none'}, 'headers': {'X-Static': HEADER}, 'endpoints': endpoints}), 201)
    if tested:
        item = ok(active.post(f"{APIS}/{item['id']}/test", json={'expected_version': item['version'], 'endpoint': endpoints[0]['name']}))
        item = put(active, APIS, item, 'enabled', enabled=True)
    return item

def tool(active, sandbox, name, description, on=True):
    """P10: a Python Tool, tested (the first success enables it), then switched off unless on."""
    item = succeed(active, add(active, source(sandbox, 'tools.py', 'def run(text: str = "") -> str:\n    return text\n'), 'run', name, description))
    return item if on else put(active, TOOLS, item, 'enabled', enabled=False)
