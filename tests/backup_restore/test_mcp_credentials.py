"""An MCP server's env may name a stored credential; the value reaches only the upstream process."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from superme.core.credentials import MemoryKeyring

SECRET = 'P9_MCP_SECRET_SENTINEL_7d41'
ICON = 'data:image/png;base64,iVBORw0KGgo='
SERVERS = '/api/v1/mcp/servers'
FIXTURE = Path(__file__).resolve().parents[1] / 'mcp_servers/fixtures/upstream.py'  # the project-owned stdio server


def fixture(sandbox):
    """Copy of the fixture (it records, at start, whether P2A_TOKEN is set), here offering a logo in its serverInfo."""
    root = sandbox / 'fixture'
    root.mkdir()
    source = FIXTURE.read_text().replace('from fastmcp import FastMCP\n', 'from fastmcp import FastMCP\nfrom mcp.types import Icon\n')
    (root / 'upstream.py').write_text(source.replace("FastMCP('P2a independent fixture',", f"FastMCP('P2a independent fixture', icons=[Icon(src={ICON!r})],"))
    (root / 'control.json').write_text(json.dumps({'revision': 1, 'init_delay': 0, 'fail_start': False}))
    config = {'transport': 'stdio', 'command': 'python', 'args': [str(root / 'upstream.py'), str(root / 'events.jsonl'), str(root / 'control.json')],
              'cwd': str(root)}
    started = lambda: [json.loads(line) for line in (root / 'events.jsonl').read_text().splitlines() if '"start"' in line]
    return config, started


def test_env_credential_reaches_the_upstream_and_nowhere_else(start, sandbox, data_dir):
    base, started = fixture(sandbox)
    with start(keyring=MemoryKeyring()) as active:
        credential = active.post('/api/v1/credentials', json={'name': 'p9-key', 'secret': SECRET}).json()
        missing = {**base, 'env': {'P2A_TOKEN': {'credential': str(uuid4())}}}
        assert active.post(SERVERS, json={'name': 'p9-env', 'config': missing}).status_code == 422
        config = {**base, 'env': {'P2A_TOKEN': {'credential': credential['id']}, 'P9_PLAIN': 'yes'}}
        server = active.post(SERVERS, json={'name': 'p9-env', 'config': config}).json()
        assert server['config']['env'] == config['env']  # the reference is stored, never the value
        tested = active.post(f"{SERVERS}/{server['id']}/test", json={'expected_version': server['version']})
        assert tested.status_code == 200, tested.text
        assert started()[-1]['secrets']['P2A_TOKEN'] is True
        in_use = active.delete(f"/api/v1/credentials/{credential['id']}")
        assert in_use.status_code == 409 and in_use.json()['error']['code'] == 'credential_in_use'
        visible = active.get(SERVERS).text + active.get(f"{SERVERS}/{server['id']}").text + tested.text
    stored = b''.join(path.read_bytes() for path in data_dir.rglob('*') if path.is_file())
    assert SECRET not in visible and SECRET.encode() not in stored  # database, settings and hub.jsonl included


def test_secret_typed_into_the_form_is_kept_only_in_the_keyring(start, sandbox, data_dir):
    base, started = fixture(sandbox)
    keyring = MemoryKeyring()
    with start(keyring=keyring) as active:
        server = active.post(SERVERS, json={'name': 'p9-typed', 'config': {**base, 'env': {'P2A_TOKEN': {'secret': SECRET}}}}).json()
        assert server['config']['env'] == {'P2A_TOKEN': {'stored': True}}
        assert active.post(SERVERS, json={'name': 'p9-none', 'config': {**base, 'env': {'P2A_TOKEN': {'stored': True}}}}).status_code == 422
        kept = active.patch(f"{SERVERS}/{server['id']}", json={'expected_version': server['version'],
                            'config': {**base, 'env': {'P2A_TOKEN': {'stored': True}, 'P9_PLAIN': 'yes'}}}).json()
        tested = active.post(f"{SERVERS}/{server['id']}/test", json={'expected_version': kept['version']})
        assert tested.status_code == 200, tested.text
        assert tested.json()['enabled'] and all(tool['selected'] for tool in tested.json()['tools'])  # first discovery: all on
        assert tested.json()['icon'] == ICON  # the server's own logo
        one = active.put(f"{SERVERS}/{server['id']}/tools", json={'expected_version': tested.json()['version'], 'selected_tools': ['echo']}).json()
        edited = active.patch(f"{SERVERS}/{server['id']}", json={'expected_version': one['version'], 'config': {**base, 'env': {'P2A_TOKEN': {'stored': True}}}}).json()
        again = active.post(f"{SERVERS}/{server['id']}/test", json={'expected_version': edited['version']}).json()
        assert again['enabled'] and [tool['name'] for tool in again['tools'] if tool['selected']] == ['echo']  # later tests keep the state
        assert started()[-1]['secrets']['P2A_TOKEN'] is True
        document = {'mcpServers': {'p9-imported': {'command': 'python', 'args': [], 'env': {'API_KEY': SECRET, 'MODE': 'local'}}}}
        imported = active.post('/api/v1/mcp/import', json={'document': document}).json()['items'][0]
        assert imported['config']['env'] == {'API_KEY': {'stored': True}, 'MODE': 'local'}
        visible = active.get(SERVERS).text + tested.text
        for item in active.get(SERVERS).json()['items']:
            assert active.delete(f"{SERVERS}/{item['id']}", params={'expected_version': item['version']}).status_code == 204
    stored = b''.join(path.read_bytes() for path in data_dir.rglob('*') if path.is_file())
    assert SECRET not in visible and SECRET.encode() not in stored
    assert SECRET not in keyring._values.values()  # deleting the servers removed their secrets


def test_saved_secrets_go_to_another_host_only_when_confirmed(start):
    config = {'transport': 'streamable-http', 'url': 'https://one.invalid/mcp', 'headers': {'X-Key': {'secret': SECRET}}}
    kept = {**config, 'headers': {'X-Key': {'stored': True}}}
    with start(keyring=MemoryKeyring()) as active:
        server = active.post(SERVERS, json={'name': 'p9-remote', 'config': config}).json()

        def patch(version, config, **more):
            return active.patch(f"{SERVERS}/{server['id']}", json={'expected_version': version, 'config': config, **more})

        assert patch(1, {**kept, 'url': 'https://one.invalid/other'}).status_code == 200
        for url in ('https://two.invalid/mcp', 'https://one.invalid:8443/mcp'):
            response = patch(2, {**kept, 'url': url})
            assert (response.status_code, response.json()['error']['code']) == (422, 'secret_confirm_required')
        assert patch(2, {**config, 'url': 'https://two.invalid/mcp'}).status_code == 200  # entered again
        assert patch(3, {**kept, 'url': 'https://three.invalid/mcp'}, keep_secrets=True).status_code == 200
