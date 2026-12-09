"""§0.3 and §3 reading follows raw files: a linked file moved or renamed (another folder, a name with a space, a hidden path) is found by
content in every registered folder and its path rewritten in the current text, anchors and pages kept; a renamed folder is rewritten the
same way; the version stays and no history is written; a file edited and moved stays as it was and shows unavailable. The write-back
and Agent writes keep each other: an edit made with the version read before the move, an edit made before any read, and an edit landing
while a read is looking for the file. Superme writes nothing into the folders. In-process app, self-made Library."""
from __future__ import annotations

from .conftest import FOLDERS, Wiki, during_lookup, hide, holes, lk, ok, raws, text, tree, ui_history, ui_marks, ui_page, ui_text, version

LINKS = [f'[clip]({lk("Raw", "rl/dapo.md")}#Clip-Higher)', f'[pdf]({lk("Raw", "papers/dapo.pdf")}#page=1)', f'[survey]({lk("Shelf", "survey.md")})',
         f'[grpo]({lk("Raw", "rl/grpo.md")})', f'[edited]({lk("Raw", "rl/heron.md")})', f'[assets]({lk("Raw", "_assets")})']
TEXT = '# Tracked\n' + '\n'.join(f'{n}. {link}' for n, link in enumerate(LINKS, 1)) + '\n'

def test_moved_files_are_rewritten_in_place_without_a_new_version(client, folders, lib):
    w = Wiki(client)
    assert w.create('Tracked', TEXT) == 1
    hide(client, folders['Raw'], 'private')
    (lib / 'raw/papers/dapo.pdf').rename(lib / 'Shelf/DAPO final.pdf')
    shelf = next(f for f in ok(client.get(FOLDERS))['items'] if f['name'] == 'Shelf')
    ok(client.patch(f"{FOLDERS}/{shelf['id']}", json={'expected_version': shelf['version'], 'name': 'Bookshelf'}))
    (lib / 'raw/rl/grpo.md').rename(lib / 'raw/private/grpo.md')
    (lib / 'raw/old').mkdir()
    (lib / 'raw/old/heron.md').write_text((lib / 'raw/rl/heron.md').read_text() + 'Edited after the move.\n')
    (lib / 'raw/rl/heron.md').unlink()
    files = tree(lib)
    for _ in range(2):  # the second read starts from what the first wrote back
        value = w.read(page='Tracked')
        assert version(value) == 1 and holes(text(value)) == [(1, 4), (1, 5)], value
        assert raws(text(value)) == ['Raw/rl/dapo.md', 'Bookshelf/DAPO final.pdf', 'Bookshelf/survey.md', 'Raw/_assets']
        assert '#Clip-Higher)' in text(value) and '#page=1)' in text(value)
    expected = (TEXT.replace(lk('Raw', 'papers/dapo.pdf'), lk('Bookshelf', 'DAPO final.pdf')).replace(lk('Shelf', 'survey.md'), lk('Bookshelf', 'survey.md'))
                .replace(lk('Raw', 'rl/grpo.md'), lk('Raw', 'private/grpo.md')))
    assert ui_text(client, 'Tracked') == expected and ui_marks(ui_page(client, 'Tracked')) == {4: 'hidden', 5: 'unavailable'}
    assert ui_history(client, 'Tracked') == [(1, 'create', 'codex')] and tree(lib) == files

def move(lib, source, target):
    (lib / target).parent.mkdir(parents=True, exist_ok=True)
    (lib / source).rename(lib / target)

def test_a_path_write_back_keeps_concurrent_agent_writes(client, folders, lib, monkeypatch):
    x, y = Wiki(client, 'codex'), Wiki(client, 'claude-code')
    assert x.create('Race', f'# Race\nFirst line.\n[clip]({lk("Raw", "rl/dapo.md")})\nLast line.\n') == 1
    assert version(x.read(page='Race')) == 1
    move(lib, 'raw/rl/dapo.md', 'raw/rl/dapo 2025.md')
    assert version(y.read(page='Race')) == 1  # y's read wrote the path back
    assert x.edit('Race', 1, old='First line.', new='First line, x.') == 2  # x still holds version 1
    assert ui_text(client, 'Race') == f'# Race\nFirst line, x.\n[clip]({lk("Raw", "rl/dapo 2025.md")})\nLast line.\n'
    move(lib, 'raw/rl/dapo 2025.md', 'raw/papers/dapo.md')
    assert x.edit('Race', 2, old='Last line.', new='Last line, x.') == 3  # before any read finds the file
    assert ui_text(client, 'Race') == f'# Race\nFirst line, x.\n[clip]({lk("Raw", "papers/dapo.md")})\nLast line, x.\n'
    move(lib, 'raw/papers/dapo.md', 'Shelf/dapo.md')
    landed = during_lookup(monkeypatch, lambda: y.edit('Race', 3, old='# Race', new='# Race, y'))
    x.read(page='Race')
    assert landed() == 4, 'the write could not land while the read looked for the file'
    assert ui_text(client, 'Race') == f'# Race, y\nFirst line, x.\n[clip]({lk("Shelf", "dapo.md")})\nLast line, x.\n'
    assert [(v, who) for v, _, who in ui_history(client, 'Race')] == [(4, 'claude-code'), (3, 'codex'), (2, 'codex'), (1, 'codex')]
