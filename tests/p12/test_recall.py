"""Contract §4 recall headers carry `matched` (the lanes an entry came from, keyword / semantic order (P18: no graph); empty for a filter-only
recall) and scope filters ignore case and surrounding spaces; §5 a scope no other enabled entry uses comes back with new_scope and the
known scopes by use, and the write still happens. Protocol simulation (FakeAI) over the real /mcp route and the HTTP list."""
from __future__ import annotations

from .conftest import BODY, LANES, PARAPHRASE, Agent, create, heads, lanes, listed, patch, semantic_layer, settle

def test_matched_names_the_lanes_each_entry_came_from(start):
    with start() as active:
        one = create(active, title='matchone Quillmesh local mode needs close', scope='match',
                     approach=f'Call close() before reopening the qdrant directory: one process holds the lock and Marblestack waits. {BODY}')['id']
        two = create(active, title='matchtwo Marblestack release checklist', approach=f'Tag, build, sign. {BODY}', scope='match')['id']
        semantic_layer(active)
        settle(active, semantic=2)
        agent = Agent(active)
        for question, expected in (('Quillmesh qdrant lock', {one: list(LANES)}),  # P18: two came only over the graph, now gone
                                   (PARAPHRASE, {one: ['semantic']})):
            assert heads(agent, query=question) == expected == lanes(active, question), question
        assert heads(agent, scope='match') == {one: [], two: []}

def test_scope_filters_ignore_case_and_surrounding_spaces(start):
    with start() as active:
        upper = create(active, title='scopecase Pin the interpreter', approach=f'Pin it per project. {BODY}', scope='Python')['id']
        lower = create(active, title='scopecase Vendor the wheels', approach=f'Keep wheels offline. {BODY}', scope='python')['id']
        create(active, title='scopecase Cargo offline builds', approach=f'Vendor the crates. {BODY}', scope='rust')
        agent = Agent(active)
        assert set(listed(active, scope=' PYTHON ')) == {upper, lower}
        assert heads(agent, query='scopecase', scope='pYthon  ') == {upper: ['keyword'], lower: ['keyword']}
        assert heads(agent, scope='  python') == {upper: [], lower: []}

def test_a_scope_no_other_enabled_entry_uses_comes_back_with_the_known_scopes_by_use(start):
    with start() as active:
        for scope, count in (('python', 4), ('testing', 3), ('frontend', 2)):
            for n in range(count):
                create(active, title=f'scopeuse {scope} note {n}', approach=f'Step {n} for {scope}. {BODY}', scope=scope)
        patch(active, create(active, title='scopeuse disabled note', approach=f'Hidden. {BODY}', scope='hidden-area'), suppressed=True)
        agent = Agent(active)
        remember = lambda title, scope: agent.do('memory_remember', title=title, approach=f'{title}. {BODY}', scope=scope)
        known = remember('scopeuse known in another case', 'Python')
        assert known['status'] == 'created' and not known.get('new_scope') and 'known_scopes' not in known
        fresh = remember('scopeuse a brand new area', 'superme-p12')
        assert fresh['status'] == 'created' and fresh['new_scope'] is True  # a hint, not a refusal
        assert [scope.lower() for scope in fresh['known_scopes']][:3] == ['python', 'testing', 'frontend']
        assert remember('scopeuse only a disabled entry had it', 'Hidden-Area')['new_scope'] is True
        moved = agent.do('memory_update', id=known['entry']['id'], scope='Frontend')
        assert moved['status'] == 'updated' and not moved.get('new_scope')
        moved = agent.do('memory_update', id=known['entry']['id'], scope='brand-new-area')
        assert moved['new_scope'] is True and 'python' in [scope.lower() for scope in moved['known_scopes']]
        assert not agent.do('memory_update', id=known['entry']['id'], outcome=f'Unchanged scope. {BODY}').get('new_scope')
