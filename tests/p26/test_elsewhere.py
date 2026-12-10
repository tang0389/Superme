"""Contract §4 "在另一台 Mac 上用": a backup of only Graph and Wiki restored into another data directory that keeps its own memory and
registered folders; the same files sit there under another folder (id, name and path) and partly at other relative paths, so the graph's
paper and quote locations and the wiki's file links are found by content (size and sha256) and rewritten, while a linked file this data
directory does not have stays unavailable. In-process app, MemoryKeyring, self-made Library copied with shutil."""
from __future__ import annotations

import shutil

from .conftest import (FOLDERS, Graph, Wiki, apply, backup, check, entry, found, holes, items, ok, opened, raws, restore, text, world)

def test_graph_and_wiki_alone_find_their_files_by_content_in_another_data_directory(data_dir, lib, keyring, sandbox):
    with opened(data_dir, keyring) as active:
        made = world(active, lib, keyring)
        archive = backup(active, ['graph', 'wiki'])
    mirror = sandbox / 'elsewhere/Papers'
    shutil.copytree(lib / 'raw', mirror)
    (mirror / 'moved').mkdir()
    (mirror / 'papers/dapo.pdf').rename(mirror / 'moved/dapo final.pdf')
    (mirror / 'rl/dapo.md').rename(mirror / 'dapo notes.md')
    (mirror / 'rl/grpo.md').unlink()  # a linked file this data directory does not have
    other = sandbox / 'other'
    with opened(other) as active:
        ok(active.post(FOLDERS, json={'path': str(mirror), 'name': 'Mirror', 'description': 'registered here'}), 201)
        entry(active, 'Own entry', 'ownword')
        folders = sorted((f['id'], f['name'], f['path']) for f in ok(active.get(FOLDERS))['items'])
        token, listed, _ = check(active, archive)
        assert set(listed) == {'graph', 'wiki'}, listed
        restore(active, token, ['graph', 'wiki'])
    apply(other)
    with opened(other) as active:
        assert sorted((f['id'], f['name'], f['path']) for f in ok(active.get(FOLDERS))['items']) == folders and found(active, 'ownword') == ['Own entry']
        page = text(Wiki(active).read(page='Notes'))
        assert raws(page) == ['Mirror/dapo notes.md', 'Mirror/moved/dapo final.pdf'] and holes(page) == [(2, 3)], page
        assert '#Clip-Higher)' in page and '#page=1)' in page
        g = Graph(active)
        assert [(x['folder'], x['path']) for x in g.read(paper=made['paper'])['paper']['locations']] == [('Mirror', 'moved/dapo final.pdf')]
        [solves] = [r for r in items(g.read(node=made['technique'])['outgoing']) if r['id'] == made['relation']]
        assert (solves['evidence']['location']['folder'], solves['evidence']['location']['path']) == ('Mirror', 'dapo notes.md'), solves
