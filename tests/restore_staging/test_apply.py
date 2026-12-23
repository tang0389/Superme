"""The start-up step restores a staged copy before the backend starts (data back to the copy, the replaced database in
backups/pre-restore-*, restore-pending removed); while another Superme holds the data directory it neither applies nor removes it; a staged
file that is refused at start leaves the data as it was and is removed, with the refusal main writes to standard error."""
from __future__ import annotations

from .conftest import FOLDERS, MEMORY, NAME, RESTORE, SKIP, STAGED, copies, listings, next_start, pending, todays, tree

def test_the_next_start_applies_a_staged_copy(populated, start, data_dir):
    _, backed_up, stop = populated
    state = data_dir / 'state'
    todays(state)
    stop()
    todays(state).unlink()  # the populated backend's copy may predate its writes; the next start makes one after them
    with start() as active:
        copy = todays(state)
        (data_dir.parent / 'later').mkdir()
        for path, body in ((MEMORY, {'title': 'Added after the copy', 'approach': 'a', 'outcome': 'ok', 'scope': 'p18c'}),
                           (FOLDERS, {'path': str(data_dir.parent / 'later'), 'name': 'Later', 'description': 'after the copy'})):
            assert active.post(path, json=body).status_code == 201
        response = active.post(RESTORE, json={'copy': copy.name})
        assert (response.status_code, response.json()) == (202, STAGED), response.text
        held = tree(data_dir, skip=('logs/', 'clients/'))
        assert isinstance(next_start(data_dir), Exception)  # this backend still holds the data directory: kept for the next start
        assert tree(data_dir, skip=('logs/', 'clients/')) == held and pending(data_dir).exists()
    folder = data_dir / 'backups' / 'daily'  # daily backups are ZIPs there; the replaced database is kept as a copy
    dailies = {n: (folder / n).read_bytes() for n in copies(folder)}
    printed = next_start(data_dir)
    [kept] = (data_dir / 'backups').glob('pre-restore-*')
    import sqlite3
    with sqlite3.connect(kept / 'state/superme.sqlite') as previous:
        assert ('Added after the copy',) in previous.execute('SELECT title FROM memory_entries').fetchall()
    assert kept.name in printed and not pending(data_dir).exists()
    assert {n: (folder / n).read_bytes() for n in copies(folder)} == dailies
    with start() as again:  # Settings asks how it ended once the backend is back
        assert again.get(f'{RESTORE}/result').json() == {'result': 'restored'}
    with start() as again:  # the memory and the folder added after the copy are gone; everything else is as it was
        assert listings(again) == backed_up

def test_a_refused_restore_at_start_keeps_the_data(populated, start, data_dir):
    active, _, stop = populated
    response = active.post(RESTORE, json={'copy': todays(data_dir / 'state').name})
    assert (response.status_code, response.json()) == (202, STAGED), response.text
    stop()
    staged = pending(data_dir)
    for path in [staged] if staged.is_file() else [p for p in staged.rglob('*') if p.is_file()]:
        path.write_bytes(b'damaged after staging\n' * 64)  # as a disk error between staging and the start would leave it
    before = tree(data_dir, skip=SKIP)
    refusal = next_start(data_dir)
    assert isinstance(refusal, Exception) and str(refusal).strip(), refusal  # main writes it to standard error
    assert tree(data_dir, skip=SKIP) == before and not list((data_dir / 'backups').glob('pre-restore-*')) and not staged.exists()
    with start() as again:  # the backend comes back with the old data, so Settings must be told that the restore failed
        assert again.get(f'{RESTORE}/result').json() == {'result': 'failed'}
        assert again.post(RESTORE, json={'copy': todays(data_dir / 'state').name}).status_code == 202
        assert again.get(f'{RESTORE}/result').json() == {'result': None}  # a new choice has no outcome yet
