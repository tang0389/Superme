"""P26 review round 1 (supervisor): a backup whose manifest hashes are valid but whose skill file name holds an empty segment
(skills/b//<absolute path>) is refused when checked and never writes outside the data directory."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile

from .conftest import CHECK, backup, inside, opened, unpacked


def test_a_skill_file_name_with_an_empty_segment_is_refused_and_writes_nothing(data_dir, tmp_path):
    victim = inside(tmp_path) / 'victim.txt'
    victim.write_text('mine\n')
    with opened(data_dir) as active:
        manifest, files = unpacked(backup(active, ['skills']))
        files['skills.yaml'] = b'- name: b\n  enabled: false\n'
        files[f'skills/b/{victim}'.replace('skills/b/', 'skills/b//', 1)] = b'replaced by a crafted backup\n'
        manifest['files'] = [{'path': n, 'size': len(d), 'sha256': hashlib.sha256(d).hexdigest()} for n, d in sorted(files.items())]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as bundle:
            bundle.writestr('manifest.json', json.dumps(manifest))
            for name, data in files.items():
                bundle.writestr(name, data)
        response = active.post(CHECK, content=buffer.getvalue(), headers={'Content-Type': 'application/octet-stream'})
    assert response.status_code == 422, response.text
    assert victim.read_text() == 'mine\n'


def test_a_backup_holding_a_skill_file_with_a_backslash_in_its_name_can_be_restored(data_dir, tmp_path):
    """P26 round 2: a backslash is an ordinary character in a macOS file name; such a skill file must not make the whole backup
    unrestorable."""
    skill = inside(tmp_path) / 'p26-slash'
    skill.mkdir()
    (skill / 'SKILL.md').write_text('---\nname: p26-slash\ndescription: P26 skill\n---\n# p26-slash\n')
    (skill / 'notes\\windows.md').write_text('# notes\n')
    with opened(data_dir) as active:
        assert active.post('/api/v1/skills', json={'path': str(skill)}).status_code == 201
        archive = backup(active)
        response = active.post(CHECK, content=archive, headers={'Content-Type': 'application/octet-stream'})
    assert response.status_code == 200, response.text
    assert 'skills/p26-slash/notes\\windows.md' in unpacked(archive)[1]
