"""Both bridge packages carry a token of their own in env.SUPERME_TOKEN (never in args) and each copied text its own;
the shown snippets carry none, and no token appears anywhere else in the exports, the database or the logs."""
from __future__ import annotations

import json
import re

from .conftest import HEX64, MCP_URL, ONBOARDING, admin_of, bearer, download, issue, log_text

FIELDS = {'mcp_url', 'version', 'node_required', 'skills', 'snippets', 'skills_folder'}  # adds skills_folder
CARRIERS = {'claude-desktop.mcpb': 'manifest.json', 'chatgpt-plugin.zip': '.codex/plugins/superme/.mcp.json'}  # Codex plugin format
CLIENTS = '/api/v1/clients'

def test_exports_carry_a_token_each_and_the_page_none(client, data_dir, sandbox, start):
    admin = bearer(admin_of(data_dir))
    body = client.get(ONBOARDING, headers=admin).json()
    assert set(body) == FIELDS and body['mcp_url'] == MCP_URL, body  # the onboarding fields are unchanged
    assert not re.search(r'[0-9a-f]{64}', json.dumps(body)) and body['snippets']['generic_http'].endswith('Bearer <token>')
    assert client.get(CLIENTS, headers=admin).json() == {'items': []}
    archives = {name: download(client, name, admin) for name in ('claude-desktop.mcpb', 'chatgpt-plugin.zip', 'skills.zip')}
    member = lambda archive: json.loads(archives[archive].read(CARRIERS[archive]))
    manifest, plugin = member('claude-desktop.mcpb')['server']['mcp_config'], member('chatgpt-plugin.zip')['mcpServers']['superme']
    assert manifest['args'] == ['${__dirname}/server/bridge.mjs', MCP_URL] and plugin['args'] == ['server/bridge.mjs', MCP_URL]
    tokens = [manifest['env']['SUPERME_TOKEN'], plugin['env']['SUPERME_TOKEN'], issue(client, data_dir, 'codex'), issue(client, data_dir, 'codex')]
    assert len({*tokens, admin_of(data_dir)}) == 5 and all(HEX64.fullmatch(token) for token in tokens)
    for name, archive in archives.items():  # the bridge takes the token from env: no other member carries it
        for path in archive.namelist():
            assert any(token.encode() in archive.read(path) for token in tokens) is (path == CARRIERS.get(name)), path
    stored = b''.join(path.read_bytes() for path in (data_dir / 'state').glob('superme.sqlite*'))
    assert not [token for token in tokens if token in log_text(data_dir) or token.encode() in stored]  # only hashes are kept
    with start(sandbox / 'other') as alternate:  # a second data_dir accepts none of them
        assert [token for token in tokens if alternate.app.state.runtime.client_tokens.find(token)] == []
