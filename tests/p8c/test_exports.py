"""Contract §3/§4: the onboarding snippets and every text member of the three exports are English, both READMEs keep the
"Superme never writes" sentence, and list_tools exposes English names and descriptions with the frozen scope wording."""
from __future__ import annotations

import json

from .conftest import EXPORTS, ONBOARDING, bearer, cjk_hits, download

CODEX_NOTE = '# then add the http_headers line from the snippet to ~/.codex/config.toml'
SCOPE_NOTE = "Where it applies: project, task type or 'general' (1-200 chars)"

def test_onboarding_snippets_and_exports_are_english_and_readmes_keep_the_no_write_sentence(client, data_dir):
    headers = bearer(data_dir)
    response = client.get(ONBOARDING, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert cjk_hits(json.dumps(body, ensure_ascii=False)) == [], body['snippets']  # decoded, so \uXXXX escapes cannot hide a character
    assert body['snippets']['codex_command'].endswith(CODEX_NOTE), body['snippets']['codex_command']  # §3 literal
    readmes = {}
    for filename in EXPORTS:
        archive = download(client, filename, headers)
        for name in archive.namelist():
            data = archive.read(name)
            try:
                text = data.decode('utf-8')
            except UnicodeDecodeError:
                continue  # a binary member carries no user-visible text
            if name.endswith('.json'):
                text = json.dumps(json.loads(text), ensure_ascii=False)
            assert cjk_hits(text) == [], (filename, name, cjk_hits(text)[:5])
            if name.endswith('README.txt'):
                readmes[filename] = text
    assert set(readmes) == {'chatgpt-plugin.zip', 'skills.zip'}, sorted(readmes)
    for filename, text in readmes.items():
        assert 'Superme never writes' in text, (filename, text)

async def test_list_tools_names_and_descriptions_are_english(client):
    from fastmcp import Client
    from mcp.types import Implementation
    async with Client(client.app.state.mcp, client_info=Implementation(name='p8c-probe', version='0.1')) as gateway:
        tools = {tool.name: tool for tool in await gateway.list_tools()}
    assert set(tools) == {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic', 'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write', 'skill_list', 'skill_read'}, sorted(tools)
    for name, tool in tools.items():
        visible = json.dumps({'name': name, 'description': tool.description, 'input_schema': tool.input_schema}, ensure_ascii=False)
        assert cjk_hits(visible) == [], (name, cjk_hits(visible)[:5])
    remember = json.dumps(tools['memory_remember'].input_schema, ensure_ascii=False)
    assert SCOPE_NOTE in remember, remember  # §3: the scope description names 'general'
