"""Frozen P6 gateway acceptance through the real fastmcp in-memory client (contract §2–§4, §6): fixed tools, browse, read by kind, search,
path rules, read-only invariance and logs. PDFs are parsed by the real pypdf; the folder is a self-made fixture."""
from __future__ import annotations

import base64

from .conftest import ALPHA, BODY, HIDDEN, OUTSIDE, PNG, ROOT, agent, call, failed, snapshot

TOOLS = {'library_browse', 'library_read', 'library_search', 'library_graph_read', 'library_graph_write', 'library_wiki_read', 'library_wiki_write'}  # P19 adds the graph tools
NOT_FOUND = 'Path not found in this folder.'

async def browse(gateway, path='', offset=None):
    arguments = {'folder': 'Docs', 'path': path, **({} if offset is None else {'offset': offset})}
    return await call(gateway, 'library_browse', **arguments)

async def read(gateway, path, **arguments):
    return await call(gateway, 'library_read', folder='Docs', path=path, **arguments)

async def search(gateway, query, **arguments):
    result = await call(gateway, 'library_search', query=query, **arguments)
    assert set(result) == {'hits', 'truncated', 'scanned_files'} and type(result['scanned_files']) is int
    for hit in result['hits']:
        assert hit['kind'] in ('name', 'line') and len(hit.get('text') or '') <= 200
    return result

async def test_three_fixed_tools_are_listed_without_any_folder(client):
    async with agent(client) as gateway:
        tools = {tool.name: tool for tool in await gateway.list_tools()}
        assert TOOLS <= set(tools) and {'memory_remember', 'memory_recall'} <= set(tools)
        assert await call(gateway, 'library_browse') == {'folders': []}
        assert (await search(gateway, 'kickoff'))['hits'] == []
    assert {'folder', 'path', 'offset'} <= set(tools['library_browse'].input_schema['properties'])
    assert {'folder', 'path', 'start_line', 'anchor', 'pages'} <= set(tools['library_read'].input_schema['properties'])
    assert {'query', 'folder', 'path', 'limit'} <= set(tools['library_search'].input_schema['properties'])
    for name in TOOLS:
        assert tools[name].description and tools[name].description.isascii()
    assert 'read-only' in tools['library_read'].description.lower() or 'read only' in tools['library_read'].description.lower()

async def test_browse_lists_folders_dirs_first_sorted_with_the_guide(client, folder):
    async with agent(client) as gateway:
        assert await call(gateway, 'library_browse') == {'folders': [{'name': 'Docs', 'description': 'Fixture library'}]}
        root = await browse(gateway)
        notes = await browse(gateway, 'notes')
    assert root['folder'] == 'Docs' and root['path'] == '' and root['truncated'] is False
    assert [(e['name'], e['type'], e.get('kind')) for e in root['entries']] == [
        ('many', 'dir', None), ('notes', 'dir', None), ('zeta', 'dir', None), ('blob.bin', 'file', 'binary'), ('broken.pdf', 'file', 'pdf'),
        ('doc.pdf', 'file', 'pdf'), ('huge.png', 'file', 'image'), ('huge.txt', 'file', 'text'), ('index.md', 'file', 'text'),
        ('page.html', 'file', 'html'), ('pic.png', 'file', 'image'), ('readme.MD', 'file', 'text')]
    assert next(e for e in root['entries'] if e['name'] == 'pic.png')['size'] == len(PNG) and all(e['modified'] for e in root['entries'])
    guide = root['guide']
    assert guide['name'] == 'readme.MD' and guide['text'].startswith('# Guide\nStart in notes/.') and len(guide['text'].encode()) <= 16 * 1024
    assert [e['name'] for e in notes['entries']] == ['deep', 'alpha.md', 'beta.txt', 'project plan.md'] and not notes.get('guide')

async def test_browse_pages_500_entries_with_offset(client, folder):
    async with agent(client) as gateway:
        first = await browse(gateway, 'many')
        rest = await browse(gateway, 'many', offset=500)
    assert len(first['entries']) == 500 and first['truncated'] is True and first['entries'][0]['name'] == 'f000.txt' and first['entries'][-1]['name'] == 'f499.txt'
    assert [e['name'] for e in rest['entries']] == [f'f{n}.txt' for n in range(500, 510)] and rest['truncated'] is False

async def test_dotdot_and_escaping_symlinks_count_as_missing(client, folder, lib):
    async with agent(client) as gateway:
        assert (await read(gateway, 'notes/../notes/alpha.md'))['text'] == ALPHA.rstrip('\n')  # supervisor: chunks hold whole lines, no final newline
        for path in ('../outside/secret.txt', 'notes/../../outside/secret.txt', 'escape/secret.txt', 'notes/link.txt', str(lib.parent / 'outside/secret.txt')):
            text = await failed(gateway, 'library_read', folder='Docs', path=path)
            assert text == NOT_FOUND and OUTSIDE not in text
        assert await failed(gateway, 'library_browse', folder='Docs', path='escape') == NOT_FOUND
        assert 'escape' not in [e['name'] for e in (await browse(gateway))['entries']]
        assert 'link.txt' not in [e['name'] for e in (await browse(gateway, 'notes'))['entries']]
        assert (await search(gateway, OUTSIDE))['hits'] == [] and (await search(gateway, 'secret'))['hits'] == []

async def test_hidden_items_are_neither_listed_searched_nor_read(client, folder):
    async with agent(client) as gateway:
        names = [e['name'] for e in (await browse(gateway))['entries'] + (await browse(gateway, 'notes'))['entries']]
        assert not [name for name in names if name.startswith('.')]
        for path in ('.dot.md', '.hidden/secret.md', 'notes/.private.txt'):
            assert await failed(gateway, 'library_read', folder='Docs', path=path) == NOT_FOUND
        assert await failed(gateway, 'library_browse', folder='Docs', path='.hidden') == NOT_FOUND
        assert (await search(gateway, HIDDEN))['hits'] == [] and (await search(gateway, 'dot'))['hits'] == []

async def test_text_reads_in_whole_line_pages_up_to_32_kib(client, folder, lib):
    lines, start, pages, source = [], 1, 0, (lib / 'notes/beta.txt').read_text()
    async with agent(client) as gateway:
        while start is not None:
            page = await read(gateway, 'notes/beta.txt', start_line=start)
            assert page['kind'] == 'text' and page['total_lines'] == 3000 and page['start_line'] == start and page['folder'] == 'Docs'
            assert len(page['text'].encode()) <= 32 * 1024 and len(page['text'].split('\n')) == page['end_line'] - start + 1
            assert page['next_start_line'] in (None, page['end_line'] + 1)
            lines += page['text'].split('\n')
            start, pages = page['next_start_line'], pages + 1
        tail = await read(gateway, 'notes/beta.txt', start_line=2999)
    assert '\n'.join(lines).rstrip('\n') == source.rstrip('\n') and pages >= 7
    assert (tail['start_line'], tail['end_line'], tail['next_start_line']) == (2999, tail['total_lines'], None) and tail['text'].startswith('line 02999')

async def test_anchor_reads_heading_and_id_sections_until_the_next_boundary(client, folder):
    async with agent(client) as gateway:
        setup = await read(gateway, 'notes/alpha.md', anchor='Setup')
        deep = await read(gateway, 'notes/alpha.md', anchor='deep-link')
        other = await read(gateway, 'notes/alpha.md', anchor='other')
        usage = await read(gateway, 'notes/alpha.md', anchor='Usage')
        for missing in ('Missing', 'intro line', 'Set', 'Usag'):
            assert await failed(gateway, 'library_read', folder='Docs', path='notes/alpha.md', anchor=missing) == 'Anchor not found.'
    assert (setup['start_line'], setup['end_line']) == (3, 4) and setup['text'].splitlines() == ['## Setup', 'setup body']
    assert (deep['start_line'], deep['end_line']) == (5, 6) and 'anchored text' in deep['text'] and 'other text' not in deep['text']
    assert other['start_line'] == 7 and 'other text' in other['text'] and 'anchored text' not in other['text']
    assert (usage['start_line'], usage['end_line']) == (9, 10) and usage['text'].splitlines() == ['## Usage notes', 'usage body']

async def test_html_is_read_as_extracted_text_without_script_or_style(client, folder):
    async with agent(client) as gateway:
        page = await read(gateway, 'page.html')
    assert page['kind'] == 'html' and '<' not in page['text'] and 'SCRIPT_SENTINEL_P6' not in page['text'] and 'STYLE_SENTINEL_P6' not in page['text']
    lines = [line.strip() for line in page['text'].splitlines() if line.strip()]
    assert f'Para one {BODY}' in lines and 'Para two kickoff meeting' in lines

async def test_pdf_reads_page_ranges_of_at_most_20_pages(client, folder):
    async with agent(client) as gateway:
        first = await read(gateway, 'doc.pdf')
        middle = await read(gateway, 'doc.pdf', pages='5-8')
        last = await read(gateway, 'doc.pdf', pages='22')
        assert await failed(gateway, 'library_read', folder='Docs', path='broken.pdf') == 'PDF text could not be extracted.'
    assert (first['kind'], first['page_count'], first['start_page'], first['end_page'], first['next_page']) == ('pdf', 22, 1, 20, 21)
    assert first['text'].startswith('--- page 1 ---') and 'PDFPAGE20' in first['text'] and 'PDFPAGE21' not in first['text']
    assert (middle['start_page'], middle['end_page'], middle['next_page']) == (5, 8, 9)
    assert '--- page 5 ---' in middle['text'] and '--- page 8 ---' in middle['text'] and 'PDFPAGE08 kickoff meeting' in middle['text']
    assert 'PDFPAGE04' not in middle['text'] and 'PDFPAGE09' not in middle['text']
    assert (last['start_page'], last['end_page'], last['next_page']) == (22, 22, None) and 'PDFPAGE22' in last['text']

async def test_image_returns_image_content_and_oversized_files_only_metadata(client, folder):
    async with agent(client) as gateway:
        result = await gateway.call_tool('library_read', {'folder': 'Docs', 'path': 'pic.png'})
        huge = await read(gateway, 'huge.png')
        blob = await read(gateway, 'blob.bin')
        big = await read(gateway, 'huge.txt')
    assert not result.is_error and [block.type for block in result.content] == ['image']
    assert base64.b64decode(result.content[0].data) == PNG and (getattr(result.content[0], 'mime_type', None) or result.content[0].mimeType) == 'image/png'
    assert result.structured_content == {'folder': 'Docs', 'path': 'pic.png', 'kind': 'image', 'size': len(PNG), 'mime_type': 'image/png'}
    for value, kind, size in [(huge, 'image', 10 * 1024 * 1024 + 1), (blob, 'binary', 300), (big, 'text', 16 * 1024 * 1024 + 1)]:
        assert {'folder', 'path', 'kind', 'size', 'modified'} <= set(value) and (value['kind'], value['size']) == (kind, size)
        assert 'text' not in value and 'data' not in value

async def test_search_name_hits_first_then_line_hits_with_and_semantics(client, folder):
    async with agent(client) as gateway:
        meeting = await search(gateway, 'kickoff MEETING')
        named = await search(gateway, 'PROJECT plan')
        alpha = await search(gateway, 'alpha')
        deep = await search(gateway, 'deep')
        scoped = await search(gateway, 'deep', folder='Docs', path='notes/deep')
        for skipped in ('PDFPAGE01', 'SCRIPT_SENTINEL_P6', 'Para two'):
            assert (await search(gateway, skipped))['hits'] == [], skipped
    assert [(h['folder'], h['path'], h['kind'], h['line']) for h in meeting['hits']] == [('Docs', 'notes/project plan.md', 'line', 1)]
    assert meeting['hits'][0]['text'].startswith('Kickoff Meeting moved to Friday') and meeting['scanned_files'] >= 5 and meeting['truncated'] is False
    assert [(h['path'], h['kind']) for h in named['hits']] == [('notes/project plan.md', 'name')]
    assert [(h['path'], h['kind'], h.get('line')) for h in alpha['hits']] == [('notes/alpha.md', 'name', None), ('notes/alpha.md', 'line', 1)]
    assert ('notes/alpha.md', 'line') in [(h['path'], h['kind']) for h in deep['hits']]
    assert scoped['hits'] and all(h['path'].startswith('notes/deep/') for h in scoped['hits']) and ('line', 1) in [(h['kind'], h.get('line')) for h in scoped['hits']]

async def test_search_limit_sets_truncated(client, folder):
    async with agent(client) as gateway:
        names = await search(gateway, 'many f0', limit=5)
        lines = await search(gateway, 'LINE 00', folder='Docs', path='notes', limit=100)
        assert await failed(gateway, 'library_search', query='kickoff', limit=101)
        assert await failed(gateway, 'library_search', query='')
    assert len(names['hits']) == 5 and names['truncated'] is True and all(h['kind'] == 'name' and h['path'].startswith('many/f0') for h in names['hits'])
    assert len(lines['hits']) == 100 and lines['truncated'] is True and all(h['path'] == 'notes/beta.txt' for h in lines['hits'])

async def test_deleted_registration_is_invisible_to_tools(client, folder, lib):
    before = snapshot(lib)
    assert client.delete(f"{ROOT}/folders/{folder['id']}", params={'expected_version': 1}).status_code == 204
    async with agent(client) as gateway:
        assert await call(gateway, 'library_browse') == {'folders': []}
        assert (await search(gateway, 'kickoff'))['hits'] == []
        assert BODY not in await failed(gateway, 'library_read', folder='Docs', path='notes/deep/inner.txt')
        await failed(gateway, 'library_browse', folder='Docs')
    assert snapshot(lib) == before

async def test_full_reads_and_searches_leave_the_folder_untouched(client, folder, lib):
    before = snapshot(lib)
    async with agent(client) as gateway:
        for path in ('', 'notes', 'notes/deep', 'zeta', 'many'):
            await browse(gateway, path)
        await browse(gateway, 'many', offset=500)
        for path in ('readme.MD', 'index.md', 'notes/alpha.md', 'notes/project plan.md', 'notes/deep/inner.txt', 'page.html', 'doc.pdf', 'huge.png', 'huge.txt', 'blob.bin', 'zeta/z.md'):
            await read(gateway, path)
        await read(gateway, 'notes/beta.txt', start_line=1500)
        await read(gateway, 'notes/alpha.md', anchor='Usage')
        await read(gateway, 'doc.pdf', pages='3-22')
        await gateway.call_tool('library_read', {'folder': 'Docs', 'path': 'pic.png'})
        await failed(gateway, 'library_read', folder='Docs', path='broken.pdf')
        for query in ('kickoff', 'line', 'f0', 'alpha'):
            await search(gateway, query)
    for path in ('pic.png', 'doc.pdf', 'notes/alpha.md'):
        assert client.get(f"{ROOT}/folders/{folder['id']}/file", params={'path': path}).status_code == 200
    assert snapshot(lib) == before

async def test_logs_record_tool_events_but_no_paths_queries_or_text(client, folder, lib, data_dir):
    async with agent(client) as gateway:
        await browse(gateway, 'notes')
        await read(gateway, 'notes/deep/inner.txt')
        await read(gateway, 'doc.pdf', pages='1-2')
        await search(gateway, 'QUERY_SENTINEL_P6')
        await search(gateway, 'kickoff meeting')
        await failed(gateway, 'library_read', folder='Docs', path='MISSING_PATH_SENTINEL_P6.md')
    logs = b''.join(path.read_bytes() for path in (data_dir / 'logs').rglob('*') if path.is_file())
    assert b'library_tool' in logs and all(name.encode() in logs for name in ('library_browse', 'library_read', 'library_search'))  # the ones called here
    for marker in (BODY, 'QUERY_SENTINEL_P6', 'MISSING_PATH_SENTINEL_P6', 'inner.txt', 'kickoff', 'PDFPAGE', str(lib)):
        assert marker.encode() not in logs, marker
