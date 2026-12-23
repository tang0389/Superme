"""Export acceptance: onboarding fields and snippets, the three zip downloads, their manifests, skill copies, zero writes."""
from __future__ import annotations

import json
import os
import socket
import subprocess

from fastapi.testclient import TestClient
import superme

from .helpers import (EXPORTS, FILES, MANIFEST_FIELDS, MARKETPLACE, MCP_URL, PLUGIN_FIELDS, PROBE, TOKEN, agent, bridge, clients, copy_tree, copied, download,
                      enabled, forget, onboarding, skill, skill_source, snapshot, switch)

def test_onboarding_fields_snippets_and_enabled_skill_names(client, sandbox, app_factory):
    body = onboarding(client)
    assert body['mcp_url'] == MCP_URL and body['version'] == superme.__version__ and body['node_required'] is True and body['skills'] == []
    snippets = body['snippets']
    token = '<token>'  # the page shows no token; each copy gets its own (test_every_export_has_its_own_token)
    assert snippets['codex_command'].startswith(f'codex mcp add superme --url {MCP_URL}')
    assert snippets['claude_code_command'] == f'claude mcp remove superme --scope user >/dev/null 2>&1; claude mcp add --transport http --scope user superme {MCP_URL} --header "Authorization: Bearer {token}"'
    assert json.loads(snippets['claude_code_mcp_json']) == {'mcpServers': {'superme': {'type': 'http', 'url': MCP_URL, 'headers': {'Authorization': f'Bearer {token}'}}}}
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill'), True)
    skill(client, skill_source(sandbox / 'sources', 'beta-skill'), False)
    skill(client, skill_source(sandbox / 'sources', 'gamma-skill'), True)
    assert sorted(onboarding(client)['skills']) == ['alpha-skill', 'gamma-skill']
    switch(client, alpha, False)
    assert onboarding(client)['skills'] == ['gamma-skill']
    other = sandbox / 'other'  # the address follows settings.host / port, not the request's Host header
    (other / 'config').mkdir(parents=True)
    (other / 'config/settings.yaml').write_text('schema_version: 1\nhost: localhost\nport: 9123\nlog_level: INFO\n', encoding='utf-8')
    with TestClient(app_factory(other), base_url='http://127.0.0.1:8766') as alternate:
        assert onboarding(alternate)['mcp_url'] == 'http://localhost:9123/mcp'
        assert download(alternate, 'claude-desktop.mcpb').json('manifest.json')['server']['mcp_config']['args'][1] == 'http://localhost:9123/mcp'
    assert snippets['codex_toml'] == f'[mcp_servers.superme]\nurl = "{MCP_URL}"\nhttp_headers = {{ Authorization = "Bearer {token}" }}'  # literal + header; asserted last so the rest still runs

def test_every_export_has_its_own_token(client):
    shown = onboarding(client)['snippets']
    seen = set()
    for kind, key in (('claude-code', 'claude_code_command'), ('claude-code-project', 'claude_code_mcp_json'), ('codex', 'codex_toml'), ('generic', 'generic_http')):
        for _ in range(2):  # exporting again leaves the earlier copy working
            text, token = copied(client, kind)
            assert text == shown[key].replace('<token>', token) and token not in seen, kind
            seen.add(token)
    assert all(client.app.state.runtime.client_tokens.find(token) for token in seen)
    for kind in ('', 'skills', 'claude_code_command'):
        assert client.post(f'/api/v1/onboarding/exports/{kind}').status_code in (404, 405), kind

def test_claude_desktop_mcpb_manifest_and_bridge(client, sandbox):
    archive = download(client, 'claude-desktop.mcpb')
    assert archive.files == ['icon.png', 'manifest.json', 'server/bridge.mjs']  # icon
    assert archive.read('icon.png').startswith(b'\x89PNG')
    manifest = archive.json('manifest.json')
    token = manifest['server']['mcp_config']['env']['SUPERME_TOKEN']
    assert TOKEN.fullmatch(token) and client.app.state.runtime.client_tokens.find(token)
    assert set(manifest) == MANIFEST_FIELDS, manifest
    assert manifest['manifest_version'] == '0.3' and manifest['name'] == 'superme' and manifest['version'] == superme.__version__
    assert isinstance(manifest['description'], str) and manifest['description'].strip() and manifest['author'] == {'name': 'Superme'}
    assert manifest['server'] == {'type': 'node', 'entry_point': 'server/bridge.mjs',
                                  'mcp_config': {'command': 'node', 'args': ['${__dirname}/server/bridge.mjs', MCP_URL],
                                                 'env': {'SUPERME_TOKEN': token}}}
    assert manifest['compatibility'] == {'platforms': ['darwin'], 'runtimes': {'node': '>=18'}}
    bridge(archive.read('server/bridge.mjs'), forbidden=(str(sandbox),))
    assert archive.read('server/bridge.mjs') == download(client, 'claude-desktop.mcpb').read('server/bridge.mjs')

def test_chatgpt_plugin_zip_layout_fields_readme_and_bridge_parity(client, data_dir, sandbox):
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    skill(client, skill_source(sandbox / 'sources', 'beta-skill', FILES), False)
    copies = copy_tree(data_dir, alpha)
    assert sorted(copies) == ['SKILL.md', 'assets/sub/data.json', 'references/参考.md', 'scripts/run.py']
    archive = download(client, 'chatgpt-plugin.zip')
    fixed = ['.agents/plugins/marketplace.json', '.codex/plugins/superme/.codex-plugin/plugin.json', '.codex/plugins/superme/.mcp.json', '.codex/plugins/superme/assets/icon.png', '.codex/plugins/superme/plugin.json', '.codex/plugins/superme/server/bridge.mjs', '.codex/plugins/superme/README.txt']  # Codex plugin format
    assert archive.files == sorted(fixed)  # skills come through a link the README tells to make, no copies
    plugin = archive.json('.codex/plugins/superme/.codex-plugin/plugin.json')
    assert archive.json('.codex/plugins/superme/plugin.json') == plugin and '$schema' not in plugin  # no Agent Plugins schema
    assert set(plugin) == PLUGIN_FIELDS and plugin['name'] == 'superme' and plugin['version'] == superme.__version__, plugin
    assert plugin['description'].strip() and plugin['author']  # skills/ and .mcp.json are Codex's default locations
    assert plugin['interface']['logo'] == './assets/icon.png'  # the logo file ships in the archive
    mcp = archive.json('.codex/plugins/superme/.mcp.json')
    token = mcp['mcpServers']['superme']['env']['SUPERME_TOKEN']
    assert TOKEN.fullmatch(token) and client.app.state.runtime.client_tokens.find(token)
    assert mcp == {'mcpServers': {'superme': {'command': 'node', 'args': ['server/bridge.mjs', MCP_URL], 'cwd': '.',
                                              'env': {'SUPERME_TOKEN': token}}}}
    assert archive.json('.agents/plugins/marketplace.json') == MARKETPLACE
    readme = archive.text('.codex/plugins/superme/README.txt')
    assert '~/.agents/plugins/' in readme and 'marketplace.json' in readme and '18' in readme
    script = bridge(archive.read('.codex/plugins/superme/server/bridge.mjs'), forbidden=(str(sandbox),))
    assert script == download(client, 'claude-desktop.mcpb').text('server/bridge.mjs')

def test_skills_zip_contains_only_enabled_skills_byte_identical(client, data_dir, sandbox):
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    beta = skill(client, skill_source(sandbox / 'sources', 'beta-skill', FILES), False)
    gamma = skill(client, skill_source(sandbox / 'sources', 'gamma-skill'), True)
    (sandbox / 'sources/alpha-skill/SKILL.md').write_text('# changed after import; the export reads the data copy\n', encoding='utf-8')
    expected = ['README.txt'] + [f'alpha-skill/{r}' for r in copy_tree(data_dir, alpha)] + [f'gamma-skill/{r}' for r in copy_tree(data_dir, gamma)]
    archive = download(client, 'skills.zip')
    assert archive.files == sorted(expected) and 'beta-skill' not in ''.join(archive.names)
    assert archive.under('alpha-skill/') == copy_tree(data_dir, alpha) and archive.under('gamma-skill/') == copy_tree(data_dir, gamma)
    readme = archive.text('README.txt')
    assert 'claude.ai' in readme  # the zip is for clients that cannot read the skills folder
    beta = switch(client, beta, True)
    alpha = switch(client, alpha, False)
    archive = download(client, 'skills.zip')
    assert archive.files == sorted(['README.txt'] + [f'beta-skill/{r}' for r in copy_tree(data_dir, beta)] + [f'gamma-skill/{r}' for r in copy_tree(data_dir, gamma)])
    assert archive.under('beta-skill/') == copy_tree(data_dir, beta) and 'alpha-skill' not in ''.join(archive.names)
    chat = download(client, 'chatgpt-plugin.zip')
    assert not any(name.startswith('.codex/plugins/superme/skills/') for name in chat.files)  # no copies in the plugin
    for item in (switch(client, beta, False), switch(client, gamma, False)):
        assert item['enabled'] is False
    assert download(client, 'skills.zip').files == ['README.txt'] and onboarding(client)['skills'] == []

def test_exports_write_nothing_new_inside_data_dir_and_nothing_outside(client, data_dir, sandbox):
    skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    names = set(snapshot(data_dir))
    outside = {k: v for k, v in snapshot(sandbox.parent).items() if not k.startswith('boundary/data/')}
    for _ in range(2):
        for filename in EXPORTS:
            download(client, filename)
        onboarding(client)
    assert set(snapshot(data_dir)) == names
    assert {k: v for k, v in snapshot(sandbox.parent).items() if not k.startswith('boundary/data/')} == outside

async def test_no_subprocess_or_network_during_registration_or_export(client, sandbox, monkeypatch):
    skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('Onboarding touched process/network')
    for owner, name in [(subprocess, 'Popen'), (socket.socket, 'connect'), (socket, 'create_connection'), (os, 'system')]:
        monkeypatch.setattr(owner, name, forbidden)
    async with agent(client) as gateway:
        await gateway.call_tool('memory_recall', {'scope': 'probe'})
        enabled(client, PROBE, False)
        assert await gateway.list_tools() == []
        enabled(client, PROBE, True)
    onboarding(client)
    for filename in EXPORTS:
        assert download(client, filename).files
    forget(client, PROBE)
    assert clients(client) == {} and not attempts
