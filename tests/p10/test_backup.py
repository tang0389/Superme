"""Contract §6: Tools travel in the database snapshot, their Keychain secrets do not, and the restore summary counts them."""
from __future__ import annotations

import re
import zipfile

from .conftest import TOOLS, add, inside, source, succeed

SECRET = 'P10_BACKUP_SECRET_SENTINEL_77d0'


def test_backup_carries_tools_without_their_secret_and_restore_counts_them(start, sandbox, data_dir, tmp_path, capsys):
    from superme.__main__ import main
    file = source(sandbox, 'kept.py', 'def kept(word: str):\n    return word.upper()\n')
    with start() as active:
        item = succeed(active, add(active, file, 'kept', 'p10 kept', 'P10 kept fixture', env={'P10_TOKEN': {'secret': SECRET}}))
        before = active.get(TOOLS).json()
        backup = active.get('/api/v1/backup')
        assert backup.status_code == 200, backup.text
        assert active.delete(f"{TOOLS}/{item['id']}", params={'expected_version': item['version']}).status_code == 204
    archive = tmp_path / 'backup.zip'
    archive.write_bytes(backup.content)
    with zipfile.ZipFile(archive) as bundle:
        assert all(SECRET.encode() not in bundle.read(name) for name in bundle.namelist())  # §6: Keychain values stay out
    capsys.readouterr()
    try:
        code = main(['--data-dir', str(inside(data_dir)), '--restore', str(inside(archive))])
    except SystemExit as exit_:
        code = exit_.code
    printed = capsys.readouterr().out
    assert (code or 0) == 0, printed
    assert re.search(r'(?i)\btools?\b\D{0,12}\b1\b|\b1\b\D{0,3}\btools?\b', printed), printed  # §6: the summary counts Tools
    with start() as again:
        assert again.get(TOOLS).json() == before  # the deleted Tool is back as it was backed up
