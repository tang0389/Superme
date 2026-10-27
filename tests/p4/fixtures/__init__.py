"""Skill source trees are generated inside the sandbox at test time; nothing large is committed."""
from __future__ import annotations

BODY = 'SKILL_BODY_SENTINEL_7c3e'  # only ever in the markdown body, never in frontmatter
DESCRIPTION = 'Independent P4 fixture skill used only by tests'
FRONTMATTER = {'name':'demo-skill','description':DESCRIPTION,'license':'MIT','metadata':{'author':'fixture','tags':['a','b']}}
FILES = {'scripts/run.py':b'print("fixture")\n', 'references/REFERENCE.md':'# 参考\n'.encode(), 'assets/sub/data.json':b'{"k": [1, 2]}\n'}

def skill_md(name, description=DESCRIPTION, extra=''):
    return f'---\nname: {name}\ndescription: {description}\nlicense: MIT\nmetadata:\n  author: fixture\n  tags: [a, b]\n{extra}---\n# {name}\n\n{BODY}\n'

def write(directory, files):
    directory.mkdir(parents=True, exist_ok=True)
    for relative, data in files.items():
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode())
    return directory

INVALID = [  # directory name, SKILL.md content (None = absent), accepted error codes
    ('no-frontmatter', f'# no header\n\n{BODY}\n', {'skill_invalid'}),
    ('bad-yaml', f'---\nname: [unclosed\ndescription: x\n---\n{BODY}\n', {'skill_invalid'}),
    ('list-frontmatter', f'---\n- name\n- description\n---\n{BODY}\n', {'skill_invalid'}),
    ('no-description', f'---\nname: no-description\n---\n{BODY}\n', {'skill_invalid'}),
    ('empty-description', skill_md('empty-description', '""'), {'skill_invalid'}),
    ('Upper-Case', skill_md('Upper-Case'), {'skill_invalid'}),
    ('double--hyphen', skill_md('double--hyphen'), {'skill_invalid'}),
    ('-leading', skill_md('-leading'), {'skill_invalid'}),
    ('trailing-', skill_md('trailing-'), {'skill_invalid'}),
    ('mismatch', skill_md('other-name'), {'skill_invalid'}),
    ('long-description', skill_md('long-description', 'd' * 1001 + BODY), {'skill_invalid'}),
    ('x' * 65, skill_md('x' * 65), {'skill_invalid'}),
    ('not-utf8', b'---\nname: not-utf8\ndescription: \xff\xfe\n---\n' + BODY.encode(), {'skill_invalid'}),
    ('big-skill', skill_md('big-skill') + 'x' * (256 * 1024), {'skill_too_large'}),
    ('no-skill-md', None, {'path_not_found', 'skill_invalid'}),  # contract §2 fixes no single code for a directory without SKILL.md
]

class Sources:
    """<sandbox>/sources holds every skill source; `invalid` is the validation table of (label, path, accepted codes)."""
    def __init__(self, sandbox):
        self.root = sandbox / 'sources'
        self.demo = write(self.root / 'demo-skill', {'SKILL.md': skill_md('demo-skill'), **FILES})
        target = write(sandbox / 'shared', {'target.md': b'# shared target\n'}) / 'target.md'
        self.linked = write(self.root / 'linked-skill', {'SKILL.md': skill_md('linked-skill'), 'references/own.md': b'own\n'})
        (self.linked / 'references/shared.md').symlink_to(target)
        (self.root / 'file-not-dir').write_bytes(b'not a directory')
        self.invalid = [(name, str(write(self.root / name, {} if text is None else {'SKILL.md': text})), codes) for name, text, codes in INVALID]
        self.invalid += [('missing', str(self.root / 'missing'), {'path_not_found'}), ('file', str(self.root / 'file-not-dir'), {'path_not_found'}),
                         ('relative', 'demo-skill', {'path_not_found', 'validation_error'}), ('empty', '', {'path_not_found', 'validation_error'}),
                         ('nul', str(self.demo) + '\x00', {'path_not_found', 'validation_error'})]

    def make(self, name, text=None, parent=None, files=None):
        return write((parent or self.root) / name, {'SKILL.md': skill_md(name) if text is None else text, **(files or {})})
