"""P9 (user 2026-11-02): skill_list / skill_read let any MCP client use the enabled skills through the gateway, read-only."""
from __future__ import annotations

import io
from pathlib import Path
import zipfile

from fastmcp import Client
import httpx2

from .conftest import BODY, SKILLS


def switch(active, enabled):
    skill = active.get(SKILLS).json()['items'][0]
    response = active.put(f"{SKILLS}/{skill['id']}/enabled", json={'expected_version': skill['version'], 'enabled': enabled})
    assert response.status_code == 200, response.text


async def test_skill_tools_list_and_read_only_enabled_skills_inside_their_directory(populated, data_dir):
    active, _, _ = populated
    async with Client(active.app.state.mcp) as gateway:
        assert (await gateway.call_tool('skill_list', {})).structured_content == {'skills': []}  # imported skills start disabled
    switch(active, True)
    async with Client(active.app.state.mcp) as gateway:
        assert (await gateway.call_tool('skill_list', {})).structured_content == {'skills': [{'name': 'p9-skill', 'description': 'P9 fixture skill'}]}
        main = (await gateway.call_tool('skill_read', {'name': 'p9-skill'})).structured_content
        assert main['path'] == 'SKILL.md' and BODY in main['text'] and main['files'] == ['references/notes.md'] and main['next_start_line'] is None
        assert (Path(main['directory']) / 'references/notes.md').is_file()  # scripts can be run from the copy
        notes = (await gateway.call_tool('skill_read', {'name': 'p9-skill', 'path': 'references/notes.md'})).structured_content
        assert notes['text'] == '# notes' and 'files' not in notes
        token = (data_dir / 'config/token').read_text().strip()
        for arguments in ({'name': 'p9-skill', 'path': '../../../config/token'}, {'name': 'p9-skill', 'path': '/etc/hosts'},
                          {'name': 'p9-skill', 'start_line': 99}, {'name': 'absent'}, {'name': 'p9-skill', 'extra': 1}):
            result = await gateway.call_tool('skill_read', arguments, raise_on_error=False)
            assert result.is_error and token not in str(result.content), arguments
    switch(active, False)
    async with Client(active.app.state.mcp) as gateway:
        assert (await gateway.call_tool('skill_list', {})).structured_content == {'skills': []}
        assert (await gateway.call_tool('skill_read', {'name': 'p9-skill'}, raise_on_error=False)).is_error


def test_a_folder_without_skill_md_imports_every_skill_below_and_reports_the_rest(start, sandbox):
    root = sandbox / 'downloaded-repo'
    for relative, name in (('skills/engineering/tdd', 'tdd'), ('skills/productivity/grill-me', 'grill-me'),
                           ('skills/productivity/broken', 'Not A Name'), ('.github/hidden', 'hidden')):
        (root / relative).mkdir(parents=True)
        (root / relative / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: P9 batch fixture\n---\n# {name}\n')
    with start() as active:
        first = active.post(SKILLS, json={'path': str(root)})
        assert first.status_code == 201, first.text
        assert sorted(item['name'] for item in first.json()['items']) == ['grill-me', 'tdd']
        assert all(item['enabled'] is False and item['collection'] == 'downloaded-repo' for item in first.json()['items'])  # one group per batch
        assert first.json()['skipped'] == [{'path': 'skills/productivity/broken', 'code': 'skill_invalid', 'message': 'SKILL.md is missing or its header is invalid.'}]
        again = active.post(SKILLS, json={'path': str(root)}).json()
        assert again['items'] == [] and len(again['updated']) == 2 and [item['code'] for item in again['skipped']] == ['skill_invalid']  # same place: refreshed
        (sandbox / 'empty').mkdir()
        assert active.post(SKILLS, json={'path': str(sandbox / 'empty')}).json()['error']['code'] == 'skill_invalid'  # nothing to import


def test_a_github_address_is_downloaded_into_the_data_directory_and_imported(start, data_dir, monkeypatch):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as bundle:
        bundle.writestr('skills-main/skills/productivity/grill-me/SKILL.md', '---\nname: grill-me\ndescription: P9 download fixture\n---\n# grill-me\n')
        bundle.writestr('skills-main/README.md', '# skills')
        bundle.writestr('skills-main/../escape.txt', 'outside')
    seen = []
    def github(request):  # stands in for GitHub; no network in tests
        seen.append(str(request.url))
        return httpx2.Response(200, content=archive.getvalue())
    real = httpx2.Client
    monkeypatch.setattr(httpx2, 'Client', lambda **options: real(transport=httpx2.MockTransport(github), **options))
    with start() as active:
        imported = active.post(SKILLS, json={'path': 'https://github.com/mattpocock/skills'})
        assert imported.status_code == 201, imported.text
        # P9 review: one skill imported again from the same place is updated, as the form promises, not a 409
        again = active.post(SKILLS, json={'path': 'mattpocock/skills/tree/main/skills/productivity/grill-me'})
        assert again.status_code in (200, 201), again.text
        assert again.json()['id'] == imported.json()['items'][0]['id'] and again.json()['version'] > imported.json()['items'][0]['version']
    assert seen == ['https://github.com/mattpocock/skills/archive/HEAD.zip', 'https://github.com/mattpocock/skills/archive/main.zip']
    [skill] = imported.json()['items']
    assert skill['name'] == 'grill-me' and skill['enabled'] is False and skill['collection'] == 'mattpocock/skills'
    assert Path(skill['source_path']).is_relative_to(data_dir / 'skill-sources/mattpocock-skills')
    assert not (data_dir / 'skill-sources/escape.txt').exists() and not (data_dir / 'escape.txt').exists()
