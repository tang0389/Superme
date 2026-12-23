"""skill_list / skill_read let any MCP client use the enabled skills through the gateway, read-only."""
from __future__ import annotations

import io
from pathlib import Path
import zipfile

from fastmcp import Client
import httpx2
import pytest
from sqlalchemy import select, update

from .conftest import BODY, SKILLS


def switch(active, enabled):
    skill = active.get(SKILLS).json()['items'][0]
    response = active.put(f"{SKILLS}/{skill['id']}/enabled", json={'expected_version': skill['version'], 'enabled': enabled})
    assert response.status_code == 200, response.text


async def test_skill_tools_list_and_read_only_enabled_skills_inside_their_directory(populated, data_dir):
    active, _, _ = populated
    async with Client(active.app.state.mcp) as gateway:
        assert (await gateway.call_tool('skill_list', {})).structured_content == {'skills': [{'name': 'p9-skill', 'description': 'P9 fixture skill'}]}
        main = (await gateway.call_tool('skill_read', {'name': 'p9-skill'})).structured_content
        assert main['path'] == 'SKILL.md' and BODY in main['text'] and main['files'] == ['references/notes.md'] and main['next_start_line'] is None
        assert (Path(main['directory']) / 'references/notes.md').is_file()  # scripts can be run from the copy
        notes = (await gateway.call_tool('skill_read', {'name': 'p9-skill', 'path': 'references/notes.md'})).structured_content
        assert notes['text'] == '# notes' and 'files' not in notes
        token = (data_dir / 'config/admin-token').read_text().strip()
        for arguments in ({'name': 'p9-skill', 'path': '../../../config/admin-token'}, {'name': 'p9-skill', 'path': '/etc/hosts'},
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
        assert all(item['enabled'] is True and item['collection'] == 'downloaded-repo' for item in first.json()['items'])  # one group per batch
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
        imported = active.post(SKILLS, json={'path': 'https://github.com/acme-dev/skills'})
        assert imported.status_code == 201, imported.text
        # One skill imported again from the same place is updated, as the form promises, not a 409
        again = active.post(SKILLS, json={'path': 'acme-dev/skills/tree/main/skills/productivity/grill-me'})
        assert again.status_code in (200, 201), again.text
        assert again.json()['id'] == imported.json()['items'][0]['id'] and again.json()['version'] > imported.json()['items'][0]['version']
    assert seen == ['https://github.com/acme-dev/skills/archive/HEAD.zip', 'https://github.com/acme-dev/skills/archive/main.zip']
    [skill] = imported.json()['items']
    assert skill['name'] == 'grill-me' and skill['enabled'] is True and skill['collection'] == 'acme-dev/skills'
    assert Path(skill['source_path']).is_relative_to(data_dir / 'skill-sources/acme-dev_skills')
    assert not (data_dir / 'skill-sources/escape.txt').exists() and not (data_dir / 'escape.txt').exists()


def test_v0241_reimport_pulls_a_github_skill_again_and_reads_a_local_folder_again(start, data_dir, sandbox, monkeypatch):
    """Reimport of a GitHub skill downloads the latest; a local skill is read from its folder."""
    version = {'text': 'first'}
    def archive():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as bundle:
            bundle.writestr('kit-main/grill-me/SKILL.md', f"---\nname: grill-me\ndescription: {version['text']}\n---\n# grill-me\n")
        return buffer.getvalue()
    seen = []
    def github(request):
        seen.append(str(request.url))
        return httpx2.Response(200, content=archive())
    real = httpx2.Client
    monkeypatch.setattr(httpx2, 'Client', lambda **options: real(transport=httpx2.MockTransport(github), **options))
    local = sandbox / 'local-skill'
    local.mkdir()
    (local / 'SKILL.md').write_text('---\nname: local-one\ndescription: first\n---\n')
    with start() as active:
        [remote] = active.post(SKILLS, json={'path': 'someone/kit'}).json()['items']
        mine = active.post(SKILLS, json={'path': str(local)}).json()
        assert remote['origin'] == 'someone/kit' and mine['origin'] is None
        version['text'] = 'second'
        (local / 'SKILL.md').write_text('---\nname: local-one\ndescription: second\n---\n')
        pulled = active.post(f"{SKILLS}/{remote['id']}/reimport", json={'expected_version': remote['version']})
        reread = active.post(f"{SKILLS}/{mine['id']}/reimport", json={'expected_version': mine['version']})
        assert pulled.status_code == 200 and pulled.json()['description'] == 'second', pulled.text
        assert reread.status_code == 200 and reread.json()['description'] == 'second', reread.text
    assert seen == ['https://github.com/someone/kit/archive/HEAD.zip'] * 2  # the local Reimport never went to GitHub


def test_v0241_upgrade_records_the_repository_of_skills_imported_from_github_in_a_batch(start, data_dir, sandbox, monkeypatch):
    import sqlite3
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        bundle.writestr('kit-main/grill-me/SKILL.md', '---\nname: grill-me\ndescription: d\n---\n')
    real = httpx2.Client
    monkeypatch.setattr(httpx2, 'Client', lambda **options: real(transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=buffer.getvalue())), **options))
    local = sandbox / 'batch'
    (local / 'one').mkdir(parents=True)
    (local / 'one' / 'SKILL.md').write_text('---\nname: local-one\ndescription: d\n---\n')
    with start() as active:
        active.post(SKILLS, json={'path': 'someone/kit'})
        active.post(SKILLS, json={'path': str(local)})
    database = sqlite3.connect(data_dir / 'state/superme.sqlite')  # as a schema-14 database left it: no origin column
    database.execute('ALTER TABLE skills DROP COLUMN origin')
    for table in ('wiki_history', 'wiki_pages', 'ui_order', 'graph_results', 'graph_record_links', 'graph_records', 'graph_log', 'graph_attachments', 'graph_relations', 'graph_identifiers', 'graph_papers', 'graph_nodes'):
        database.execute(f'DROP TABLE {table}')  # a schema-14 database has no graph tables either
    for column in ("superseded BOOLEAN NOT NULL DEFAULT 0", "superseded_reason TEXT NOT NULL DEFAULT ''", "superseded_by VARCHAR(36)"):
        database.execute('ALTER TABLE memory_entries ADD COLUMN ' + column)  # a schema-14 database still has these
    database.execute('PRAGMA user_version=14')
    database.commit()
    database.close()
    with start() as active:
        origins = {item['skill_name']: item['origin'] for item in active.get(SKILLS).json()['items']}
    assert origins == {'grill-me': 'someone/kit', 'local-one': None}


def test_the_backup_list_names_the_commit_a_github_skill_set_was_imported_at(start, monkeypatch):
    """The resource list marks a GitHub skill with the commit it was imported at (GitHub writes it as the ZIP comment)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        bundle.comment = b'7fd1a60b01f91b314f59955a4e4d4e80d8edf11d'
        bundle.writestr('kit-main/a/SKILL.md', '---\nname: kit-a\ndescription: d\n---\n')
        bundle.writestr('kit-main/b/SKILL.md', '---\nname: kit-b\ndescription: d\n---\n')
    real = httpx2.Client
    monkeypatch.setattr(httpx2, 'Client', lambda **options: real(transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=buffer.getvalue())), **options))
    with start() as active:
        items = active.post(SKILLS, json={'path': 'someone/kit'}).json()['items']
        listed = zipfile.ZipFile(io.BytesIO(active.get('/api/v1/backup').content)).read('skills.yaml').decode()  # was resources.html
    assert {item['commit'] for item in items} == {'7fd1a60b01f91b314f59955a4e4d4e80d8edf11d'}
    assert listed.count('origin: someone/kit') == 2 and listed.count('commit: 7fd1a60b01f91b314f59955a4e4d4e80d8edf11d') == 2, listed


def repositories(monkeypatch, found):
    """GitHub answers with found[(owner, repo)] = {path in the repository: skill name}; the description is `found['text']`."""
    def github(request):
        owner, repo = request.url.path.split('/')[1:3]
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as bundle:
            for path, name in found[owner, repo].items():
                bundle.writestr(f"{repo}-main/{path}/SKILL.md", f"---\nname: {name}\ndescription: {found['text']}\n---\n")
        return httpx2.Response(200, content=archive.getvalue())
    real = httpx2.Client
    monkeypatch.setattr(httpx2, 'Client', lambda **options: real(transport=httpx2.MockTransport(github), **options))


def test_two_repositories_whose_names_join_alike_keep_their_own_downloads(start, monkeypatch):
    repositories(monkeypatch, {'text': 'first', ('a-b', 'c'): {'one': 'one'}, ('a', 'b-c'): {'two': 'two'}})
    with start() as active:
        [one] = active.post(SKILLS, json={'path': 'a-b/c'}).json()['items']
        [two] = active.post(SKILLS, json={'path': 'a/b-c'}).json()['items']
        assert Path(one['source_path']).is_dir() and Path(two['source_path']).is_dir()
        assert active.post(f"{SKILLS}/{one['id']}/reimport", json={'expected_version': one['version']}).status_code == 200


@pytest.mark.parametrize('address', ['Some-One/my_kit', 'Some-One/my_kit/tree/main/skills', 'Some-One/my_kit/tree/main/skills/grill-me'])
@pytest.mark.parametrize('how', ['import', 'reimport'])
def test_a_skill_downloaded_by_an_older_version_is_updated_from_the_new_download(start, data_dir, monkeypatch, address, how):
    from superme.core.store import skills
    found = {'text': 'first', ('Some-One', 'my_kit'): {'skills/grill-me': 'grill-me'}}
    repositories(monkeypatch, found)
    downloads = data_dir / 'skill-sources'
    with start() as active:
        first = active.post(SKILLS, json={'path': address}).json()
        [item] = first.get('items', [first])
        store = active.app.state.skills.store
        with store.transaction(write=True) as connection:  # as 0.34 left it: the folder was <owner>-<repo>
            path = connection.execute(select(skills.c.source_path)).scalar_one()
            assert path == str(downloads / 'some-one_my_kit/skills/grill-me')
            connection.execute(update(skills).values(source_path=path.replace('some-one_my_kit', 'some-one-my_kit')))
        (downloads / 'some-one_my_kit').rename(downloads / 'some-one-my_kit')
        found['text'] = 'second'
        if how == 'import':
            again = active.post(SKILLS, json={'path': address})
            assert again.status_code in (200, 201), again.text
            [now] = again.json().get('updated', [again.json()])
        else:
            again = active.post(f"{SKILLS}/{item['id']}/reimport", json={'expected_version': item['version']})
            assert again.status_code == 200, again.text
            now = again.json()
        assert (now['id'], now['description'], now['source_path']) == (item['id'], 'second', path)
