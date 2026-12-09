"""§2 history (only the newest version is stored whole, older ones as line deltas: tested by behaviour, every version reads back
exactly) and §4 history listing (newest first, 50 per call, `before` for more); §0.1 the user's "Restore this version" writes an old
version back as a new one (op restore, client user) without checking its links again, and a file that version linked, moved since, is
found by the fingerprint the page keeps (§2: one set per page, only added to). In-process app, self-made Library."""
from __future__ import annotations

from .conftest import Wiki, history, lk, text, ui_delete, ui_head, ui_history, ui_restore, ui_text, ui_version

def step(v, body):
    """One edit per version, by turns: one line changed through old/new, a line added on top and one dropped, two dropped and one added."""
    lines = body.split('\n')[:-1]
    target = lines[v % len(lines)]
    if v % 3 == 0 and body.count(target) == 1:
        return {'old': target, 'new': f'{target} Revised at {v}.'}, body.replace(target, f'{target} Revised at {v}.')
    lines = [f'Added {v}: 中文 ü.', ''] + lines[:-1] if v % 3 == 1 else lines[:v % 7] + lines[v % 7 + 2:] + [f'Tail {v}.']
    return {'text': '\n'.join(lines) + '\n'}, '\n'.join(lines) + '\n'

def test_every_version_reads_back_and_history_pages_by_fifty(client, folders):
    w = Wiki(client)
    texts = {1: ''.join(f'Line {i}: entropy note {i}.\n' for i in range(30))}
    assert w.create('Journal', texts[1]) == 1
    for v in range(1, 55):
        form, texts[v + 1] = step(v, texts[v])
        assert w.edit('Journal', v, **form) == v + 1
    first, cursor = history(w.read(page='Journal', history=True))
    assert [row[0] for row in first] == list(range(55, 5, -1)) and cursor is not None
    rest, end = history(w.read(page='Journal', history=True, before=cursor))
    assert [row[0] for row in rest] == [5, 4, 3, 2, 1] and end is None
    assert {row[1:] for row in first + rest[:-1]} == {('edit', 'Journal', 'codex')} and rest[-1][1:] == ('create', 'Journal', 'codex')
    for v, body in texts.items():
        assert text(w.read(page='Journal', version=v)) == body, v
        assert ui_version(client, 'Journal', v) == body, v

def test_the_user_restores_an_old_version_without_a_link_check(client, folders, lib):
    w = Wiki(client)
    w.create('B', '# B\n')
    first = f'# A\nSee [[B]] and [grpo]({lk("Raw", "rl/grpo.md")}).\n'
    assert w.create('A', first) == 1 and w.edit('A', 1, text='# A\nNo links now.\n') == 2
    ui_delete(client, 'B')
    (lib / 'raw/rl/grpo.md').rename(lib / 'Shelf/grpo moved.md')
    assert ui_restore(client, 'A', 1) == 3
    seen, v = w.whole('A')
    assert v == 3 and '[[B]]' in seen and lk('Shelf', 'grpo moved.md') in seen, seen  # no link check; the moved file is found
    assert ui_text(client, 'A') == first.replace(lk('Raw', 'rl/grpo.md'), lk('Shelf', 'grpo moved.md'))
    assert ui_history(client, 'A') == [(3, 'restore', 'user'), (2, 'edit', 'codex'), (1, 'create', 'codex')]
    assert ui_head(client, 'A')[:2] == (3, 'user') and ui_head(client, 'A')[2]  # §7 page head
    assert (ui_version(client, 'A', 1), ui_version(client, 'A', 2)) == (first, '# A\nNo links now.\n')
    assert w.edit('A', 3, old='# A', new='# A again') == 4
    assert history(w.read(page='A', history=True))[0][1] == (3, 'restore', 'A', 'user')
