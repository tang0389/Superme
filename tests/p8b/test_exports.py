"""Contract §3/§5: both bridge packages carry the token in env.SUPERME_TOKEN (never in args) and the four snippets carry this data_dir's token exactly
as written; the token appears nowhere else in the exports or the logs, and another data_dir exports its own token."""
from __future__ import annotations

import json

from .conftest import MCP_URL, ONBOARDING, bearer, download, log_text, token_of

FIELDS = {'mcp_url', 'version', 'node_required', 'skills', 'snippets', 'skills_folder'}  # P16 adds skills_folder
CARRIERS = {'manifest.json', '.codex/plugins/superme/.mcp.json'}  # P15: Codex plugin format

def exports(active, data_dir):
    """GET onboarding and the three downloads with this data_dir's token; returns (token, snippets, {filename: ZipFile})."""
    token = token_of(data_dir)
    response = active.get(ONBOARDING, headers=bearer(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == FIELDS and body['mcp_url'] == MCP_URL, body  # §3: the onboarding fields are unchanged
    archives = {name: download(active, name, bearer(token)) for name in ('claude-desktop.mcpb', 'chatgpt-plugin.zip', 'skills.zip')}
    member = lambda archive, name: json.loads(archives[archive].read(name))
    manifest, plugin = member('claude-desktop.mcpb', 'manifest.json')['server']['mcp_config'], member('chatgpt-plugin.zip', '.codex/plugins/superme/.mcp.json')['mcpServers']['superme']
    assert manifest['args'] == ['${__dirname}/server/bridge.mjs', MCP_URL] and manifest['env'] == {'SUPERME_TOKEN': token}
    assert plugin['args'] == ['server/bridge.mjs', MCP_URL] and plugin['env'] == {'SUPERME_TOKEN': token}
    return token, body['snippets'], archives

def test_exports_and_snippets_embed_this_data_dir_token(client, data_dir, sandbox, start):
    token, snippets, archives = exports(client, data_dir)
    assert snippets['codex_toml'] == f'[mcp_servers.superme]\nurl = "{MCP_URL}"\nhttp_headers = {{ Authorization = "Bearer {token}" }}'
    assert snippets['codex_command'] == f'codex mcp add superme --url {MCP_URL}  # then add the http_headers line from the snippet to ~/.codex/config.toml'  # P8c: English literal
    assert snippets['claude_code_command'] == f'claude mcp add --transport http --scope user superme {MCP_URL} --header "Authorization: Bearer {token}"'
    assert json.loads(snippets['claude_code_mcp_json']) == {'mcpServers': {'superme': {'type': 'http', 'url': MCP_URL, 'headers': {'Authorization': f'Bearer {token}'}}}}
    assert snippets['generic_http'] == f'URL: {MCP_URL}\nTransport: Streamable HTTP\nHeader: Authorization: Bearer {token}'  # P9
    for archive in archives.values():  # the bridge takes the token from env: no member other than the two configs carries it
        for name in archive.namelist():
            assert (token.encode() in archive.read(name)) is (name in CARRIERS), name
    assert token not in log_text(data_dir)
    other = sandbox / 'other'  # a second data_dir has its own token and its exports carry that one, never a token from elsewhere
    with start(other) as alternate:
        assert exports(alternate, other)[0] != token
