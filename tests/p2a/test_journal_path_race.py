"""Temporary SQLite journal disappearance is safe; link rejection stays intact."""
from __future__ import annotations

import os
from pathlib import Path

import pytest


def test_journal_disappearing_after_presence_check_is_safe(client,data_dir,monkeypatch):
    root=data_dir/'state/path-probes'
    root.mkdir()
    journal=root/'controlled.sqlite-journal'
    journal.write_bytes(b'Owned temporary journal fixture')
    original_exists=Path.exists
    observed=[]
    def disappears(path,*args,**kwargs):
        present=original_exists(path,*args,**kwargs)
        if path==journal and present and not observed:
            # The true presence observation is returned, but the file vanishes
            # before the caller can stat it, just as SQLite commit can unlink it.
            observed.append(True)
            journal.unlink()
        return present
    monkeypatch.setattr(Path,'exists',disappears)
    client.app.state.runtime.paths.check(journal)
    # A repaired checker may make one atomic metadata observation and avoid
    # Path.exists entirely. Removing that race window is an ordinary success;
    # explicitly missing temporary journals must still validate safely.
    if not observed:
        journal.unlink()
    client.app.state.runtime.paths.check(journal)
    assert not journal.exists()


@pytest.mark.parametrize('kind',['symlink','hardlink'])
def test_journal_link_targets_remain_rejected_and_unchanged(client,data_dir,kind):
    from subergar.core.errors import HubError
    root=data_dir/'state/path-probes'
    root.mkdir()
    target=root/'owned-target'
    target.write_bytes(b'Preserve the owned link target')
    journal=root/'controlled.sqlite-journal'
    if kind=='symlink':
        journal.symlink_to(target)
    else:
        os.link(target,journal)
        assert journal.stat().st_nlink==2
    with pytest.raises(HubError) as caught:
        client.app.state.runtime.paths.check(journal)
    assert caught.value.code
    assert target.read_bytes()==b'Preserve the owned link target'
    if kind=='symlink':
        assert journal.is_symlink()
    else:
        assert journal.stat().st_ino==target.stat().st_ino
        assert journal.stat().st_nlink==2
