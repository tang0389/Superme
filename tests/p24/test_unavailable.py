"""§5 (P17, fail closed): a raw link the Agent cannot read with library_read (hidden, deleted, dangling) shows as unavailable:V.N, V the
version read and N its number among all raw links of that version; link text stays. Pages, history versions and search are masked; a
write keeping unavailable:V.N keeps the Nth raw link of the current text wherever it moves, one from another version is refused, and an
unreadable link may be dropped and its page deleted (§0.6). A write answers with the numbers of the links the Agent cannot read; the UI
shows every address and marks hidden and unavailable ones. No unreadable address reaches the Agent in results, history, search or errors.
In-process app, self-made Library."""
from __future__ import annotations

import re

from .conftest import Wiki, hide, history, hits, holes, lk, text, ui_marks, ui_page, ui_text, ui_version, unreadable, version

LINES = ['# Sources', f'Clip: [clip]({lk("Raw", "rl/dapo.md")}#Clip-Higher) works.',  # 1
         f'Private: [entropy notes]({lk("Raw", "private/kestrel.md")}) drop.',  # 2, hidden
         f'Figure: ![fig]({lk("Raw", "imgs/fig1.png")})',  # 3
         f'Gone: [gone]({lk("Raw", "rl/heron.md")}) old.',  # 4, deleted
         f'Dangling: [dangle]({lk("Raw", "rl/plover.md")}) link.',  # 5, a dangling link now
         f'Survey: [survey]({lk("Shelf", "survey.md")}) end.']  # 6
TEXT = '\n'.join(LINES) + '\n'
UNREADABLE = (lk('Raw', 'private/kestrel.md'), lk('Raw', 'rl/heron.md'), lk('Raw', 'rl/plover.md'))

def masked(body):
    return re.sub(r'unavailable:\d+\.\d+', '@', body).rstrip('\n')

def covered(body):
    for target in UNREADABLE:
        body = body.replace(target, '@')
    return body.rstrip('\n')

def test_unreadable_links_are_masked_and_kept_by_number(client, folders, lib):
    w = Wiki(client)
    assert w.create('Sources', TEXT) == 1
    hide(client, folders['Raw'], 'private')
    (lib / 'raw/rl/heron.md').unlink()
    (lib / 'raw/rl/plover.md').unlink()
    (lib / 'raw/rl/plover.md').symlink_to(lib / 'raw/rl/nowhere.md')
    seen, v = w.whole('Sources')
    assert v == 1 and holes(seen) == [(1, 2), (1, 4), (1, 5)] and masked(seen) == covered(TEXT), seen
    assert ui_text(client, 'Sources') == TEXT and ui_marks(ui_page(client, 'Sources')) == {2: 'hidden', 4: 'unavailable', 5: 'unavailable'}
    [(page, line)] = hits(w.read(search='private DROP'))
    assert page == 'Sources' and holes(line) == [(1, 2)] and '[entropy notes]' in line
    assert all(hits(w.read(search=word)) == [] for word in ('kestrel', 'heron', 'plover', 'private/'))
    lines = seen.rstrip('\n').split('\n')
    lines[1] = lines[1].replace('works', 'still works')
    lines[2], lines[4] = lines[4], lines[2]  # the placeholders move with their lines
    del lines[5]  # the dangling link is dropped
    value = w.write('edit', page='Sources', base_version=1, text='\n'.join(lines) + '\n')
    assert (version(value), unreadable(value)) == (2, [2, 4]), value
    real = list(LINES)
    real[1] = real[1].replace('works', 'still works')
    real[2], real[4] = real[4], real[2]
    del real[5]
    assert ui_text(client, 'Sources') == '\n'.join(real) + '\n'
    now, v = w.whole('Sources')
    assert v == 2 and holes(now) == [(2, 2), (2, 4)]
    first = text(w.read(page='Sources', version=1))
    assert holes(first) == [(1, 2), (1, 4), (1, 5)] and masked(first) == covered(TEXT) and ui_version(client, 'Sources', 1) == TEXT
    for fields in ({'text': now.replace('unavailable:2.4', 'unavailable:1.2')}, {'text': first},
                   {'old': 'end.', 'new': 'end. [again](unavailable:1.2)'}):
        w.refused('edit', page='Sources', base_version=2, **fields)  # placeholders of another version
    w.refused('edit', page='Sources', base_version=1, text=now)
    w.refused('edit', page='Sources', base_version=2, old='Nothing like this', new='x')
    w.refused('edit', page='Sources', base_version=2, old='end.', new='end. [[unavailable:2.4]] [[Sources#unavailable:2.4]]')  # review: refusals too
    assert w.edit('Sources', 2, old='[entropy notes](unavailable:2.4)', new='[entropy log](unavailable:2.4)') == 3
    assert f'[entropy log]({lk("Raw", "private/kestrel.md")})' in ui_text(client, 'Sources')
    rows, _ = history(w.read(page='Sources', history=True))
    assert [r[1] for r in rows] == ['edit', 'edit', 'create'] and w.leaked() == [], w.leaked()
    hide(client, folders['Raw'], 'private', hidden=False)
    shown, v = w.whole('Sources')
    assert v == 3 and lk('Raw', 'private/kestrel.md') in shown and holes(shown) == [(3, 2)]
    w.write('delete', page='Sources', base_version=3)  # a page with an unreadable link can go
