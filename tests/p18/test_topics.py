"""Contract §5 (memory_topic, citation check, topic index, topic page, unfiled, the id form), §7 (tool list and instructions) and §9 (the
HTTP topics API). Protocol simulation over the real /mcp route (P11 Agent) and HTTP through TestClient; no retrieval layer is on here."""
from __future__ import annotations

import json
import re
from uuid import uuid4

from .conftest import (MEMORY, ROW, TOPIC, TOPICS, Agent, create, error, get, identifier, ids, listed, ok, patch, refused, size, topic,
                       version)

# P14: the opening that stands alone (HEAD src/superme/interfaces/mcp.py INSTRUCTIONS, first 250 characters).
OPENING = ("Superme shares the user's tools (MCP servers, model APIs, Python Tools), skills, a read-only document library and an R&D memory "
           "across AI clients. Call memory_recall before non-trivial work; save reusable lessons with memory_remember.\n\nThe memory hol")
GRAPH = re.compile(r'(?i)entit(y|ies)|relationship|\bgraph')

def test_tool_list_offers_memory_topic_and_no_graph_wording(start):
    with start() as active:
        agent = Agent(active)
        tools = agent.tools()
        instructions = agent.initialized['instructions']
    memory = {name: tools[name] for name in tools if name.startswith('memory_')}
    assert set(memory) == {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic'}  # still no delete tool
    props = {name: set(tool['inputSchema']['properties']) for name, tool in memory.items()}
    assert 'details' in props['memory_remember'] and 'details' in props['memory_update']
    assert {'id', 'query', 'scope', 'tags', 'limit', 'include_superseded', 'detail', 'unfiled', 'topic'} <= props['memory_recall']
    assert {'id', 'title', 'description', 'summary', 'add', 'remove', 'version'} <= props['memory_topic']
    assert not any(re.search('(?i)delete|forget|drop', key) for key in props['memory_topic'])  # agents cannot delete topics
    assert instructions[:250] == OPENING and 'memory_topic' in instructions and 'details' in instructions
    library_graph_read = re.compile(r'library_graph_read(_write)?|a concept graph')  # P19: the Library's own graph, not memory's
    for text in [library_graph_read.sub('', instructions), *(json.dumps(tool, ensure_ascii=False) for tool in memory.values())]:
        assert not GRAPH.search(text), GRAPH.search(text)
        assert not re.search(r'[　-鿿]', text)  # English only

def test_agents_create_name_unique_topics_and_change_references_as_sets(start):
    with start() as active:
        codex, claude = Agent(active, 'codex'), Agent(active, 'claude-code')
        a, b, c = (create(active, f'Topic set entry {n}')['id'] for n in 'abc')
        pinned = patch(active, create(active, 'Topic set pinned entry'), pinned=True)
        off = patch(active, create(active, 'Topic set disabled entry'), suppressed=True)['id']
        made = topic(codex, title='Qdrant Local Mode', description='How the local Qdrant store behaves.', add=[a, a, pinned['id']])
        key = made['topic']['id']
        assert made['status'] == 'created' and (made['topic']['entries'], made['topic']['version']) == (2, 1)
        same = topic(claude, title='ＱＤＲＡＮＴ local MODE', description='Another description.')  # NFKC + casefold
        assert same == {'status': 'exists', 'topic': {'id': key, 'title': 'Qdrant Local Mode', 'description': 'How the local Qdrant store behaves.', 'entries': 2}}
        assert len(ok(active.get(TOPICS))['items']) == 1
        moved = topic(claude, id=key, add=[b, c, pinned['id']], remove=[a, a])  # no version: applied to the current set
        assert moved['status'] == 'updated' and (moved['topic']['entries'], moved['topic']['version']) == (3, 2)
        refused(codex, 'memory_topic', id=key, version=1, summary='Stale summary.')
        assert topic(codex, id=key, version=2, summary='Open it from one process.')['topic']['version'] == 3
        for change in ({'add': [str(uuid4())]}, {'add': [off]}, {}, {'add': [str(uuid4()) for _ in range(51)]}, {'remove': [str(uuid4()) for _ in range(51)]},
                       {'title': 'T' * 81}, {'description': ''}, {'description': 'd' * 201}, {'summary': 's' * 4001}):
            refused(codex, 'memory_topic', id=key, **change)
        for fields in ({'title': 'Only a title'}, {'description': 'Only a description'}, {'title': '', 'description': 'd'}, {'title': 'T' * 81, 'description': 'd'}):
            refused(codex, 'memory_topic', **fields)
        page = codex.do('memory_recall', topic=key)
        assert (page['version'], page['updated_by'], page['summary']) == (3, 'codex', 'Open it from one process.')
        assert {row['id'] for row in page['entries']} == {b, c, pinned['id']}
        assert get(active, pinned)['version'] == pinned['version']  # a reference does not change the pinned entry
        assert topic(codex, title='T' * 80, description='d' * 200, summary='s' * 4000)['status'] == 'created'

def test_summaries_may_cite_only_entries_the_topic_references(start):
    with start() as active:
        agent = Agent(active)
        a, b, c = (create(active, f'Citation entry {n}')['id'] for n in 'abc')
        stray = str(uuid4())
        text = refused(agent, 'memory_topic', title='Cited', description='Citations.', summary=f'Lock first ({a}).', add=[b])
        assert a in text and b not in text  # names the ids that are not referenced
        assert ok(active.get(TOPICS))['items'] == []
        key = topic(agent, title='Cited', description='Citations.', summary=f'Lock first ({a}).', add=[a])['topic']['id']
        assert stray in refused(agent, 'memory_topic', id=key, summary=f'Lock first ({a}), see {stray}.')
        assert topic(agent, id=key, summary=f'Lock first ({a}); retry ({c}).', add=[c])['topic']['entries'] == 2  # the same call adds c
        assert a in refused(agent, 'memory_topic', id=key, remove=[a])  # still cited
        assert agent.do('memory_recall', topic=key)['version'] == 2
        assert topic(agent, id=key, remove=[a], summary=f'Retry ({c}).')['topic']['entries'] == 1
        gone = get(active, c)
        assert active.delete(f'{MEMORY}/{c}', params={'expected_version': gone["version"]}).status_code == 204  # the user deletes c
        page = agent.do('memory_recall', topic=key)
        assert page['entries'] == [] and page['summary'] == f'Retry ({c}).'  # the reference goes, the text stays
        assert topic(agent, id=key, add=[b])['topic']['entries'] == 1  # adding alone is not checked
        assert c in refused(agent, 'memory_topic', id=key, summary=f'Retry ({c}) and {b}.')
        topic(agent, id=key, summary=f'Use {b}.')
        assert agent.do('memory_recall', topic=key)['summary'] == f'Use {b}.'

def test_recall_without_conditions_is_the_topic_index_with_the_unfiled_count(start):
    with start() as active:
        agent = Agent(active)
        e1, e2, e3, e4, loose = (create(active, f'Index entry {n}')['id'] for n in range(5))
        old = create(active, 'Index superseded loose entry')
        patch(active, old, superseded=True, superseded_reason='Replaced', superseded_by=loose)
        patch(active, create(active, 'Index disabled loose entry'), suppressed=True)
        hidden = create(active, 'Index filed entry the user disables')
        for title, members in (('Gamma', [e2, e4]), ('Beta', [e1, e2, e3]), ('Alpha', [e1, e4]), ('Delta', [hidden['id']])):
            topic(agent, title=title, description=f'{title} notes.', add=members)
        patch(active, hidden, suppressed=True)  # Delta now references no enabled entry
        index = agent.do('memory_recall')
        assert set(index) == {'topics', 'unfiled'} and all(set(head) == TOPIC for head in index['topics']), index
        assert [(head['title'], head['entries']) for head in index['topics']] == [('Beta', 3), ('Alpha', 2), ('Gamma', 2), ('Delta', 0)]
        assert index['unfiled'] == 1  # superseded and disabled entries are not counted
        for n in range(40):
            ok(active.post(TOPICS, json={'title': f'Bulk topic {n:02d}', 'description': f'{n:02d} ' + 'd' * 197}), 201)
        index = agent.do('memory_recall', limit=3, include_superseded=True)
        assert set(index) == {'topics', 'unfiled', 'more'} and index['more'] > 0 and len(index['topics']) + index['more'] == 44
        assert [head['title'] for head in index['topics'][:3]] == ['Beta', 'Alpha', 'Gamma'] and size(index) <= 8192

def test_topic_pages_list_references_newest_first_truncate_and_count_no_use_while_the_id_form_shows_topics(start):
    with start() as active:
        agent = Agent(active, 'codex')
        made = [create(active, f'Page entry {n:02d} ' + 'w' * 100, scope='paging')['id'] for n in range(45)]
        old = patch(active, get(active, made[0]), superseded=True, superseded_reason='Replaced', superseded_by=made[1])
        off = create(active, 'Page disabled entry', [identifier('x')])
        key = topic(agent, title='Paging', description='Many references.', add=[*made, off['id']])['topic']['id']
        patch(active, off, suppressed=True)
        page = agent.do('memory_recall', topic=key)
        assert {'title', 'description', 'summary', 'version', 'updated_by', 'updated_at', 'entries', 'more'} <= set(page), page
        rows = page['entries']
        assert all(set(row) == ROW for row in rows) and page['more'] > 0 and len(rows) + page['more'] == 45 and size(page) <= 8192
        assert rows[0] == {'id': old['id'], 'title': old['title'], 'scope': 'paging', 'verified': False, 'pinned': False, 'superseded': True}
        stamps = [get(active, row['id'])['updated_at'] for row in rows]
        assert stamps == sorted(stamps, reverse=True) and off['id'] not in {row['id'] for row in rows}
        assert get(active, made[5])['use_count'] == 0  # a topic page is not a use
        for other in ({'query': 'page'}, {'scope': 'paging'}, {'unfiled': True}, {'detail': {'kind': 'identifier', 'value': 'x'}}):
            refused(agent, 'memory_recall', topic=key, **other)
        full = agent.do('memory_recall', id=made[5])
        assert full['topics'] == [{'id': key, 'title': 'Paging'}] and full['details'] == []
        assert 'entities' not in full and 'relationships' not in full and get(active, made[5])['use_count'] == 1

def test_unfiled_keeps_entries_no_topic_references_for_agents_and_the_list(start):
    with start() as active:
        agent = Agent(active)
        filed = create(active, 'Unfiled probe filed', [version('uv', '0.5')])['id']
        loose = create(active, 'Unfiled probe loose', [version('uv', '0.4')])['id']
        old = patch(active, create(active, 'Unfiled probe superseded'), superseded=True, superseded_reason='Replaced', superseded_by=loose)['id']
        off = patch(active, create(active, 'Unfiled probe disabled'), suppressed=True)['id']
        key = topic(agent, title='Filed', description='Filed entries.', add=[filed])['topic']['id']
        assert ids(agent, unfiled=True) == [loose] and set(ids(agent, unfiled=True, include_superseded=True)) == {loose, old}
        assert ids(agent, unfiled=True, query='probe') == [loose] and ids(agent, unfiled=True, scope='p18') == [loose]
        assert ids(agent, unfiled=True, detail={'kind': 'version', 'subject': 'uv'}) == [loose]
        assert ids(agent, detail={'kind': 'version', 'subject': 'uv'}) == [loose, filed]
        assert listed(active, unfiled='true') == [loose] and listed(active, unfiled='true', superseded='true') == [old]
        assert listed(active, unfiled='true', suppressed='true') == [off] and set(listed(active)) == {filed, loose}
        topic(agent, id=key, remove=[filed])
        assert set(ids(agent, unfiled=True)) == {filed, loose} and agent.do('memory_recall')['unfiled'] == 2

def test_the_user_manages_topics_over_http_with_versions_and_the_same_checks(start):
    with start() as active:
        a, b, c, d = (create(active, f'HTTP topic entry {n}')['id'] for n in 'abcd')
        off = patch(active, get(active, d), suppressed=True)['id']
        made = ok(active.post(TOPICS, json={'title': 'Release Notes', 'description': 'What shipped.'}), 201)
        key = made['id']
        error(active.post(TOPICS, json={'title': 'release notes', 'description': 'Again.'}), 409, 'topic_exists')
        for body in ({'title': '', 'description': 'd'}, {'title': 'T' * 81, 'description': 'd'}, {'title': 'No description'}, {'title': 'x', 'description': 'd', 'summary': 's' * 4001}):
            error(active.post(TOPICS, json=body), 422, 'validation_error')
        listing = ok(active.get(TOPICS))
        assert set(listing) == {'items', 'unfiled'} and listing['unfiled'] == 3
        [item] = listing['items']
        assert set(item) == TOPIC | {'version', 'updated_by', 'updated_at'} and (item['id'], item['entries'], item['version'], item['updated_by']) == (key, 0, 1, 'user')
        url = f'{TOPICS}/{key}'
        error(active.patch(url, json={'summary': 'No version.'}), 422)
        error(active.patch(url, json={'expected_version': 9, 'summary': 'Stale.'}), 409, 'version_conflict')
        changed = ok(active.patch(url, json={'expected_version': 1, 'title': 'Release notes v2', 'summary': f'Shipped ({a}).', 'add': [a, b]}))
        assert changed['version'] == 2 and changed['updated_by'] == 'user'
        for body, cited in (({'summary': f'Also ({c}).'}, c), ({'remove': [a]}, a)):  # c is not referenced; a is still cited
            response = active.patch(url, json={'expected_version': 2, **body})
            assert error(response, 422, 'topic_citation') and cited in response.json()['error']['message']
        error(active.patch(url, json={'expected_version': 2, 'add': [off]}), 404, 'not_found')  # disabled entries cannot be added
        patch(active, get(active, b), suppressed=True)
        one = ok(active.get(url))
        assert (one['title'], one['summary'], one['version']) == ('Release notes v2', f'Shipped ({a}).', 2)
        assert {row['id']: row['suppressed'] for row in one['entries']} == {a: False, b: True}  # the user sees disabled references, marked
        assert ok(active.get(TOPICS))['items'][0]['entries'] == 1 and get(active, a)['topics'] == [{'id': key, 'title': 'Release notes v2'}]
        assert 'entities' not in get(active, a) and 'relationships' not in get(active, a)
        error(active.delete(url, params={'expected_version': 1}), 409, 'version_conflict')
        assert active.delete(url, params={'expected_version': 2}).status_code == 204
        assert active.get(url).status_code == 404 and ok(active.get(TOPICS))['items'] == []
        assert get(active, a)['version'] == 1 and get(active, a)['topics'] == [] and set(listed(active, unfiled='true')) == {a, c}
