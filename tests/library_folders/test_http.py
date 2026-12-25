"""HTTP acceptance: folder registration rules, CRUD with CAS, the read/browse/file/search endpoints, 422 without echo."""
from __future__ import annotations

import os
from datetime import datetime
from uuid import UUID, uuid4

from .conftest import BODY, OUTSIDE, PNG, ROOT, error, make_pdf

FIELDS = {'id', 'name', 'path', 'description', 'excluded', 'included', 'version', 'created_at', 'updated_at'}  # included
ECHO = 'NO_ECHO_SENTINEL_P6'

def folder_dto(value, version=None):
    assert set(value) == FIELDS and str(UUID(value['id'])) == value['id']
    assert 1 <= len(value['name']) <= 64 and len(value['description']) <= 500 and os.path.isabs(value['path'])
    assert type(value['version']) is int and (version is None or value['version'] == version)
    datetime.fromisoformat(value['created_at'].replace('Z', '+00:00')); datetime.fromisoformat(value['updated_at'].replace('Z', '+00:00'))
    return value

def listed(client):
    response = client.get(f'{ROOT}/folders')
    assert response.status_code == 200, response.text
    assert set(response.json()) == {'items'}
    return [folder_dto(item) for item in response.json()['items']]

def test_registration_rules_realpath_default_name_nesting_and_duplicates(client, folder, lib, tmp_path, subtests):
    folder_dto(folder, 1)
    assert folder['name'] == 'Docs' and folder['path'] == os.path.realpath(lib) and folder['description'] == 'Fixture library'
    invalid = [{'path': 'fixture/lib'}, {'path': str(lib / 'nope')}, {'path': str(lib / 'pic.png')}]
    for body in invalid:
        with subtests.test(body=str(body)[-30:]):
            error(client.post(f'{ROOT}/folders', json=body), 422, 'folder_invalid')
    rejected = [{'path': ''}, {'path': str(lib), 'name': ''}, {'path': str(lib), 'name': 'n' * 65}, {'path': str(lib), 'name': 'x', 'description': 'd' * 501},
                {'path': str(lib), 'name': 'x', 'unknown': ECHO}, {'path': 7}, {'name': 'only'}, [], {'path': str(lib), 'name': 3}]
    for body in rejected:
        with subtests.test(body=str(body)[-30:]):
            error(client.post(f'{ROOT}/folders', json=body), 422, forbidden=(ECHO, 'd' * 100, 'n' * 65))
    nested = client.post(f'{ROOT}/folders', json={'path': str(lib / 'notes')})
    assert nested.status_code == 201, nested.text
    nested = folder_dto(nested.json(), 1)
    assert nested['name'] == 'notes' and nested['description'] == '' and nested['path'] == os.path.realpath(lib / 'notes')
    alias = tmp_path / 'alias'
    os.symlink(lib, alias)
    for body in [{'path': str(alias), 'name': 'Alias'}, {'path': str(lib) + '/', 'name': 'Slash'}, {'path': str(lib / 'zeta'), 'name': 'Docs'}]:
        with subtests.test(duplicate=body['name']):
            error(client.post(f'{ROOT}/folders', json=body), 409, 'folder_exists')
    assert sorted(item['name'] for item in listed(client)) == ['Docs', 'notes']

def test_patch_and_delete_use_versions_and_only_forget_the_registration(client, folder, lib):
    url = f"{ROOT}/folders/{folder['id']}"
    response = client.patch(url, json={'expected_version': 1, 'description': 'Renamed shelf'})
    assert response.status_code == 200, response.text
    edited = folder_dto(response.json(), 2)
    assert edited['description'] == 'Renamed shelf' and edited['name'] == 'Docs' and edited['path'] == folder['path'] and edited['created_at'] == folder['created_at']
    renamed = folder_dto(client.patch(url, json={'expected_version': 2, 'name': 'Shelf'}).json(), 3)
    assert renamed['name'] == 'Shelf' and listed(client) == [renamed]
    error(client.patch(url, json={'expected_version': 2, 'name': 'Stale'}), 409, 'version_conflict')
    for body in [{'expected_version': 3}, {'name': 'x'}, {'expected_version': 3, 'path': '/elsewhere'}, {'expected_version': 3, 'name': ''},
                 {'expected_version': 3, 'unknown': ECHO}, {'expected_version': '3', 'name': 'x'}]:
        error(client.patch(url, json=body), 422, forbidden=(ECHO,))
    error(client.delete(url, params={'expected_version': 2}), 409, 'version_conflict')
    assert client.delete(url, params={'expected_version': 3}).status_code == 204
    assert listed(client) == [] and (lib / 'notes/alpha.md').is_file() and len(list((lib / 'many').iterdir())) == 510
    for response in [client.patch(url, json={'expected_version': 3, 'name': 'x'}), client.delete(url, params={'expected_version': 3}),
                     client.get(f'{url}/entries'), client.get(f'{ROOT}/folders/{uuid4()}/read', params={'path': 'index.md'})]:
        error(response, 404, 'not_found')

def test_entries_read_file_and_search_endpoints_match_the_shared_functions(client, folder):
    base = f"{ROOT}/folders/{folder['id']}"
    entries = client.get(f'{base}/entries', params={'path': 'notes'}).json()
    assert entries['folder'] == 'Docs' and entries['path'] == 'notes' and entries['truncated'] is False
    assert [(e['name'], e['type']) for e in entries['entries']] == [('deep', 'dir'), ('alpha.md', 'file'), ('beta.txt', 'file'), ('project plan.md', 'file')]
    section = client.get(f'{base}/read', params={'path': 'notes/alpha.md', 'anchor': 'Setup'}).json()
    assert section['kind'] == 'text' and section['start_line'] == 3 and 'setup body' in section['text'] and 'usage body' not in section['text']
    pdf = client.get(f'{base}/read', params={'path': 'doc.pdf', 'pages': '2-3'}).json()
    assert (pdf['kind'], pdf['page_count'], pdf['start_page'], pdf['end_page'], pdf['next_page']) == ('pdf', 22, 2, 3, 4) and 'PDFPAGE03' in pdf['text']
    image = client.get(f'{base}/read', params={'path': 'pic.png'}).json()
    assert image['kind'] == 'image' and image['size'] == len(PNG) and 'data' not in image
    raw = client.get(f'{base}/file', params={'path': 'pic.png'})
    assert raw.status_code == 200 and raw.content == PNG and raw.headers['content-type'].startswith('image/png')
    assert raw.headers['x-content-type-options'] == 'nosniff' and 'sandbox' in raw.headers['content-security-policy']
    pdf_raw = client.get(f'{base}/file', params={'path': 'doc.pdf'})
    assert pdf_raw.headers['content-type'].startswith('application/pdf') and pdf_raw.content.startswith(b'%PDF')
    text_raw = client.get(f'{base}/file', params={'path': 'notes/deep/inner.txt'})
    assert text_raw.content == f'deep line {BODY}\n'.encode() and text_raw.headers['x-content-type-options'] == 'nosniff'
    hits = client.get(f'{ROOT}/search', params={'q': 'kickoff MEETING', 'folder': 'Docs'}).json()
    assert [(h['folder'], h['path'], h['kind'], h.get('line')) for h in hits['hits']] == [('Docs', 'notes/project plan.md', 'line', 1)] and hits['truncated'] is False
    for path in ('../outside/secret.txt', 'escape/secret.txt', 'notes/link.txt', '.dot.md', 'missing.md'):
        for endpoint in ('read', 'file'):
            error(client.get(f'{base}/{endpoint}', params={'path': path}), 404, 'not_found', forbidden=(OUTSIDE,))
    error(client.get(f'{base}/entries', params={'path': 'escape'}), 404, 'not_found', forbidden=(OUTSIDE,))

def test_query_parameters_out_of_range_are_422_without_echo(client, folder, subtests):
    base = f"{ROOT}/folders/{folder['id']}"
    cases = [(f'{ROOT}/search', {'q': ''}), (f'{ROOT}/search', {'q': ECHO + 'q' * 200}), (f'{ROOT}/search', {'q': 'kickoff', 'limit': 0}),
             (f'{ROOT}/search', {'q': 'kickoff', 'limit': 101}), (f'{ROOT}/search', {'q': 'kickoff', 'limit': 'many'}), (f'{ROOT}/search', {}),
             (f'{base}/entries', {'offset': -1}), (f'{base}/entries', {'offset': ECHO}), (f'{base}/read', {'path': 'notes/beta.txt', 'start_line': 0}), (f'{base}/read', {'path': 'notes/beta.txt', 'start_line': 99999}),
             (f'{base}/read', {'path': 'notes/beta.txt', 'start_line': ECHO}), (f'{base}/read', {'path': 'doc.pdf', 'pages': ECHO})]
    for url, params in cases:
        with subtests.test(url=url[-8:], params=str(params)[:40]):
            error(client.get(url, params=params), 422, forbidden=(ECHO, 'q' * 100))


def test_excluded_subdirectories_are_invisible_to_browse_read_and_search(client, folder, lib):
    """Excluded paths are hidden from Agents
    only: the Web UI still lists and reads them, marked hidden."""
    url = f"{ROOT}/folders/{folder['id']}"
    for body in [{'expected_version': 1, 'excluded': ['../x']}, {'expected_version': 1, 'excluded': ['/abs']}, {'expected_version': 1, 'excluded': ['.']}]:
        error(client.patch(url, json=body), 422)
    edited = folder_dto(client.patch(url, json={'expected_version': 1, 'excluded': ['notes/deep/', 'zeta']}).json(), 2)
    assert edited['excluded'] == ['notes/deep', 'zeta']
    assert {e['name']: e['hidden'] for e in client.get(f'{url}/entries').json()['entries']}['zeta'] is True
    assert {e['name']: e['hidden'] for e in client.get(f'{url}/entries', params={'path': 'notes'}).json()['entries']}['deep'] is True
    library = client.app.state.library  # the Agents' side: the core the library_* tools call
    current = library.get(folder['id'])
    for path in ('notes/deep/inner.txt', 'notes/deep', 'zeta', 'notes/../notes/deep/inner.txt', 'Notes/DEEP/inner.txt', 'ZETA'):  # review: case-folded
        try:
            library.read(current, path)
        except Exception as exc:
            assert getattr(exc, 'code', None) == 'not_found', path
        else:
            raise AssertionError(path)
    typed = 'Notes/DEEP/inner.txt' if (lib / 'Notes').exists() else 'notes/deep/inner.txt'  # Linux tells the cases apart
    ui = client.get(f'{url}/read', params={'path': typed})
    assert ui.status_code == 200 and ui.json()['hidden'] is True
    hits = client.get(f'{ROOT}/search', params={'q': 'deep line'}).json()['hits']
    assert hits and all(hit['hidden'] for hit in hits) and library.search([current], 'deep line')['hits'] == []
    assert client.get(f'{url}/read', params={'path': 'notes/alpha.md'}).json()['hidden'] is False
    restored = folder_dto(client.patch(url, json={'expected_version': 2, 'excluded': []}).json(), 3)
    assert restored['excluded'] == [] and client.get(f'{url}/read', params={'path': 'notes/deep/inner.txt'}).status_code == 200

def test_a_line_or_page_longer_than_one_read_says_it_was_cut(client, folder, lib):
    (lib / 'long.txt').write_text('first\n' + 'x' * 40000 + 'TAIL\nlast\n')
    make_pdf(lib / 'long.pdf', ['y' * 40000, 'short'])
    url = f"{ROOT}/folders/{folder['id']}/read"
    first, second, third = (client.get(url, params={'path': 'long.txt', 'start_line': n}).json() for n in (1, 2, 3))
    assert 'truncated' not in first and first['next_start_line'] == 2
    assert second['truncated'] is True and 'cut here: this line is longer than 32 KiB' in second['text'] and 'TAIL' not in second['text']
    assert len(second['text'].encode()) <= 32768 and second['next_start_line'] == 3 and (third['text'], 'truncated' in third) == ('last', False)
    page = client.get(url, params={'path': 'long.pdf'}).json()
    assert page['truncated'] is True and 'this page is longer' in page['text'] and page['next_page'] == 2
    assert 'truncated' not in client.get(url, params={'path': 'long.pdf', 'pages': '2'}).json()

def test_a_named_pipe_and_a_huge_pdf_are_refused_without_waiting(client, folder, lib):
    for name in ('pipe', 'pipe.pdf', 'pipe.png', 'pipe.md'):
        os.mkfifo(lib / 'zeta' / name)
    os.mkfifo(lib / 'zeta/AGENTS.md')
    with open(lib / 'zeta/huge.pdf', 'wb') as handle:
        handle.truncate(65 << 20)
    url = f"{ROOT}/folders/{folder['id']}"
    entries = client.get(f'{url}/entries', params={'path': 'zeta'}).json()['entries']
    assert {entry['kind'] for entry in entries if 'pipe' in entry['name']} == {'binary'}
    assert client.get(f'{url}/read', params={'path': 'zeta/pipe'}).status_code == 404
    assert client.get(f'{ROOT}/search', params={'q': 'nothing like this', 'path': 'zeta', 'folder': folder['name']}).status_code == 200
    error(client.get(f'{url}/read', params={'path': 'zeta/huge.pdf'}), 422, 'pdf_too_large')


def test_the_search_for_moved_files_ends_on_time(lib, monkeypatch):
    from superme.core import library
    finder = library.Finder([{'path': str(lib)}])
    stat, sha = (lib / 'index.md').stat().st_size, library.fingerprint(str(lib / 'index.md'))['sha256']
    assert [path for _, path, _ in finder.copies(stat, sha)] == ['index.md']
    monkeypatch.setattr(library, 'FIND_SECONDS', -1)
    assert library.Finder([{'path': str(lib)}]).copies(stat, sha) == []
