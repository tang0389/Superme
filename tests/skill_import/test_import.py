"""Import/validation acceptance for skills."""
from __future__ import annotations

from .fixtures import BODY, DESCRIPTION, FILES, FRONTMATTER, skill_md
from .helpers import BASE, content, copy_of, error, get, imported, listed, tree

def test_import_copies_tree_byte_identical_and_projects_dto(client, data_dir, skills):
    item = imported(client, data_dir, skills.demo, frontmatter=FRONTMATTER, description=DESCRIPTION, name='demo-skill')
    assert item['file_count'] == 4 and item['frontmatter']['metadata'] == {'author':'fixture','tags':['a','b']}
    assert client.get(BASE).json() == {'items':[item]} and get(client, item) == item
    assert content(client, item) == (skills.demo / 'SKILL.md').read_text(encoding='utf-8') and BODY in content(client, item)
    assert sorted(tree(copy_of(data_dir, item))) == ['SKILL.md', 'assets/sub/data.json', 'references/REFERENCE.md', 'scripts/run.py']
    assert [p.name for p in (data_dir / 'skills').iterdir()] == [item['id']]
    assert [p.name for p in (data_dir / 'skills' / item['id']).iterdir()] == ['demo-skill']

def test_symlinked_file_is_copied_as_a_regular_file(client, data_dir, skills):
    item = imported(client, data_dir, skills.linked)
    copied = copy_of(data_dir, item) / 'references/shared.md'
    assert copied.is_file() and not copied.is_symlink() and copied.read_bytes() == b'# shared target\n'
    assert item['file_count'] == 3 and item['byte_count'] == sum(map(len, tree(skills.linked).values()))

def test_validation_table_rejects_without_row_directory_or_echo(client, data_dir, skills, subtests):
    for label, path, codes in skills.invalid:
        with subtests.test(case=label):
            body = error(client.post(BASE, json={'path': path}), 422, forbidden=(str(skills.root),))
            assert body['error']['code'] in codes, body
            assert client.get(BASE).json() == {'items':[]} and client.get('/api/v1/resources').json() == {'items':[]}
            assert not (data_dir / 'skills').exists() or list((data_dir / 'skills').iterdir()) == []

def test_same_name_twice_conflicts_until_the_first_is_deleted(client, data_dir, skills):
    item = imported(client, data_dir, skills.demo)
    twin = skills.make('demo-skill', parent=skills.root / 'alt', files=FILES)
    error(client.post(BASE, json={'path': str(twin)}), 409, 'skill_exists', forbidden=(str(skills.root),))
    item = client.post(BASE, json={'path': str(skills.demo)}).json()  # the same place again updates it
    assert item['version'] == 2 and client.get(BASE).json() == {'items':[item]} and [p.name for p in (data_dir / 'skills').iterdir()] == [item['id']]
    assert client.delete(f"{BASE}/{item['id']}", params={'expected_version': 2}).status_code == 204
    again = imported(client, data_dir, twin)
    assert again['id'] != item['id'] and client.get(BASE).json() == {'items':[again]}

def test_size_limits_reject_before_anything_is_written(client, data_dir, skills, monkeypatch, subtests):
    for constant, value in (('MAX_FILES', 2), ('MAX_BYTES', 1)):
        with subtests.test(limit=constant), monkeypatch.context() as patch:
            patch.setattr(f'superme.core.skills.{constant}', value)
            error(client.post(BASE, json={'path': str(skills.demo)}), 422, 'skill_too_large', forbidden=(str(skills.root),))
            assert client.get(BASE).json() == {'items':[]}
            assert not (data_dir / 'skills').exists() or list((data_dir / 'skills').iterdir()) == []
    item = imported(client, data_dir, skills.demo)
    before = tree(copy_of(data_dir, item))
    monkeypatch.setattr('superme.core.skills.MAX_FILES', 2)
    error(client.post(f"{BASE}/{item['id']}/reimport", json={'expected_version': 1}), 422, 'skill_too_large', forbidden=(str(skills.root),))
    assert get(client, item) == item and tree(copy_of(data_dir, item)) == before

def test_frontmatter_over_16kib_is_reduced_and_description_truncated_to_500(client, data_dir, skills):
    fat = skills.make('fat-skill', skill_md('fat-skill', extra='padding: ' + 'p' * (17 * 1024) + '\n'))
    item = imported(client, data_dir, fat, frontmatter={'name':'fat-skill','description':DESCRIPTION}, description=DESCRIPTION)
    assert content(client, item) == (fat / 'SKILL.md').read_text(encoding='utf-8')
    wide = skills.make('wide-skill', skill_md('wide-skill', 'w' * 1024))
    item = imported(client, data_dir, wide, description='w' * 500)
    assert item['frontmatter'] == {**FRONTMATTER, 'name':'wide-skill', 'description':'w' * 1024}
    assert [entry['name'] for entry in listed(client, '/api/v1/resources')] == ['fat-skill', 'wide-skill']

def test_a_header_that_grows_or_cannot_be_read_is_refused_at_once(client, skills):
    import time
    bomb = 'a: &a [x, x, x, x, x, x, x, x, x]\n' + ''.join(f'{chr(98 + n)}: &{chr(98 + n)} [{", ".join([f"*{chr(97 + n)}"] * 9)}]\n' for n in range(9))
    started = time.monotonic()
    for number, extra in enumerate((bomb, 'deep: ' + '[' * 20000, 'when: 2026-13-45', 'pad: ' + 'x' * 70000, f'n: {"9" * 5000}')):
        source = skills.make(f'bad-{number}', f'---\nname: bad-{number}\ndescription: d\n{extra}\n---\n')
        error(client.post(BASE, json={'path': str(source)}), 422, 'skill_invalid')
    assert time.monotonic() - started < 10
