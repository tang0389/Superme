"""<data_dir>/clients/ holds exactly the enabled skills and follows every skill change and every start (also after a
move to a spaced path); the ChatGPT zip ships one link to it instead of skill copies; the new snippets quote the path."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess

from fastapi.testclient import TestClient

from client_exports.helpers import FILES, ONBOARDING, SKILLS, Archive, copy_tree, download, skill, skill_source, switch
from .helpers import BASE, DELETE, check, folder, info, inside, links, sentences, snippet_paths

ROOT = '.codex/plugins/superme/'
FIXED = ['.agents/plugins/marketplace.json'] + [ROOT + name for name in  # the files
         ('.codex-plugin/plugin.json', '.mcp.json', 'assets/icon.png', 'plugin.json', 'server/bridge.mjs', 'README.txt')]

def stamps(root):
    return {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in [root, *root.rglob('*')]}

def test_folder_follows_import_enable_disable_reimport_and_delete(client, data_dir, sandbox):
    skills = data_dir / 'clients/plugin/skills'
    assert check(client, data_dir) == set()  # first start: manifests and an empty plugin/skills/
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), False)
    beta = skill(client, skill_source(sandbox / 'sources', 'beta-skill'), False)
    assert check(client, data_dir) == set() and not os.listdir(skills)  # imported skills start disabled
    node = skills.stat().st_ino
    alpha, beta = switch(client, alpha, True), switch(client, beta, True)
    assert check(client, data_dir) == {'alpha-skill', 'beta-skill'}
    kept = stamps(skills / 'alpha-skill')
    beta = switch(client, beta, False)
    assert check(client, data_dir) == {'alpha-skill'} and stamps(skills / 'alpha-skill') == kept  # an unchanged skill is not touched
    source = sandbox / 'sources/alpha-skill'
    (source / 'SKILL.md').write_text('---\nname: alpha-skill\ndescription: Second description\n---\n# changed\n', encoding='utf-8')
    (source / 'scripts/run.py').unlink()
    (source / 'references/new.md').write_bytes(b'added later\n')
    for item in (alpha, beta):
        response = client.post(f"{SKILLS}/{item['id']}/reimport", json={'expected_version': item['version']})
        assert response.status_code == 200, response.text
    assert check(client, data_dir) == {'alpha-skill'} and (skills / 'alpha-skill/SKILL.md').read_text().endswith('# changed\n')
    assert not (skills / 'alpha-skill/scripts').exists() and (skills / 'alpha-skill/references/new.md').read_bytes() == b'added later\n'
    alpha = client.get(f"{SKILLS}/{alpha['id']}").json()
    assert client.delete(f"{SKILLS}/{alpha['id']}", params={'expected_version': alpha['version']}).status_code == 204
    assert check(client, data_dir) == set() and not os.listdir(skills) and skills.stat().st_ino == node  # plugin/skills/ never swapped

def test_start_rebuilds_the_folder_after_tampering_and_a_move_to_a_spaced_path(app_factory, data_dir, sandbox):
    with TestClient(app_factory(data_dir), base_url=BASE) as first:
        for name, on in (('alpha-skill', True), ('beta-skill', True), ('gamma-skill', False)):
            skill(first, skill_source(sandbox / 'sources', name, FILES), on)
        original = folder(data_dir)
    moved = inside(sandbox / 'moved here' / 'Superme data')  # restore or move to another place; the folder is rebuilt at start
    shutil.copytree(data_dir, moved, symlinks=True)
    skills = moved / 'clients/plugin/skills'
    (skills / 'stray-skill').mkdir()
    (skills / 'stray-skill/SKILL.md').write_text('---\nname: stray-skill\ndescription: placed by hand\n---\n', encoding='utf-8')
    shutil.rmtree(skills / 'beta-skill')
    (skills / 'alpha-skill/SKILL.md').write_text('stale copy\n', encoding='utf-8')
    with TestClient(app_factory(moved), base_url=BASE) as second:
        assert check(second, moved) == {'alpha-skill', 'beta-skill'}
        body = info(second)
        assert Path(body['skills_folder']) == moved / 'clients' and snippet_paths(body['snippets']) == (moved / 'clients', skills)
        assert info(second)['snippets']['codex_skills_command'] in download(second, 'chatgpt-plugin.zip').text(ROOT + 'README.txt')
    assert folder(data_dir) == original  # the old location is left alone

def test_chatgpt_zip_unzips_into_the_home_folder_and_its_link_command_follows_superme(client, data_dir, sandbox, tmp_path):
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    beta = skill(client, skill_source(sandbox / 'sources', 'beta-skill'), False)
    response = client.post(f'{ONBOARDING}/exports/chatgpt')
    assert response.status_code == 200, response.text
    archive, target = Archive(response.content), inside(data_dir) / 'clients/plugin/skills'
    assert links(archive) == {} and target.is_absolute()
    assert sorted(archive.files) == sorted(FIXED)  # no skill entries, and nothing directly in the home folder
    readme = archive.text(ROOT + 'README.txt')
    first = re.search(r'^1\.(.*?)^2\.', readme, re.S | re.M)
    assert first and re.search(r'unzip -o \S+ -d ~(\s|$)', first.group(1)), readme  # item 1 gives the exact command
    assert '-x .agents/plugins/marketplace.json' in readme and '~/.agents/skills/superme' in readme, readme
    for old in ('~/.codex/plugins/superme/skills', '~/.codex/skills'):
        assert any(old in s and DELETE.search(s) for s in sentences(readme)), old
    bundle, home = tmp_path / 'superme-chatgpt-plugin.zip', tmp_path / 'home'  # a stand-in home inside the workspace, never ~
    bundle.write_bytes(response.content)
    home.mkdir()
    (home / 'README.txt').write_text('mine')
    command, = re.findall(r'^ +(mkdir -p ~/.agents/skills && ln -sfn .+)$', readme, re.M)
    link = home / '.agents/skills/superme'
    for _ in range(2):  # unzipping again over the same home works; this sandbox refuses to create files named .mcp.json
        done = subprocess.run([shutil.which('unzip') or '/usr/bin/unzip', '-o', str(bundle), '-d', str(home), '-x', '*.mcp.json'],
                              capture_output=True, text=True, timeout=60)
        subprocess.run(['/bin/sh', '-c', command], env={'HOME': str(home), 'PATH': '/usr/bin:/bin'}, check=True, timeout=60)
        assert done.returncode == 0 and (home / 'README.txt').read_text() == 'mine' and link.is_symlink() and Path(os.readlink(link)) == target, done.stdout + done.stderr
    assert (link / 'alpha-skill/SKILL.md').read_bytes() == copy_tree(data_dir, alpha)['SKILL.md'] and not (link / 'beta-skill').exists()
    assert not (home / ROOT / 'skills').exists()
    switch(client, alpha, False)
    beta = switch(client, beta, True)  # no re-export, no re-unzip
    assert not (link / 'alpha-skill').exists() and (link / 'beta-skill/SKILL.md').read_bytes() == copy_tree(data_dir, beta)['SKILL.md']

def test_new_snippets_quote_the_spaced_path_and_the_skills_zip_no_longer_says_copy(client, data_dir, sandbox):
    alpha = skill(client, skill_source(sandbox / 'sources', 'alpha-skill', FILES), True)
    skill(client, skill_source(sandbox / 'sources', 'beta-skill'), False)
    clients = inside(data_dir) / 'clients'
    assert ' ' in str(clients) and snippet_paths(info(client)['snippets']) == (clients, clients / 'plugin/skills')
    archive = download(client, 'skills.zip')  # contents unchanged, README rewritten for clients that cannot read the folder
    assert archive.files == sorted(['README.txt'] + [f'alpha-skill/{rel}' for rel in copy_tree(data_dir, alpha)])
    readme = archive.text('README.txt')
    assert 'upload' in readme.lower(), readme
    for sentence in sentences(readme):  # a mention of the old skills directories may only ask to delete the copies there
        assert not re.search(r'~/\.(claude|codex)/skills', sentence) or DELETE.search(sentence), sentence
