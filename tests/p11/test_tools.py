"""Contract §2 (primary format and Agent tools) and the entry / history HTTP shapes: remember -> similar -> update with versions, history
and the changing client; superseded entries hidden by default and restored by the user; pinned and disabled entries refuse Agent
changes; Agents have no delete path. Protocol simulation over the real /mcp route; no retrieval layer is switched on here."""
from __future__ import annotations

import json
import re
from uuid import uuid4

from .conftest import BODY, HEADER, MEMORY, Agent, create, get, history, listed, ok, patch

PINNED = 'This entry is pinned by the user; agents cannot change it.'
MISSING = 'Memory entry was not found.'
STALE = 'The entry changed; recall it and retry.'

def test_tool_list_and_instructions_say_when_to_remember_and_offer_no_delete(start):
    with start() as active:
        create(active, title='INSTRUCTION_TITLE_SENTINEL_P11', approach=f'steps {BODY}', scope='p11')
        agent = Agent(active)
        tools = agent.tools()
        seen = json.dumps(agent.initialized, ensure_ascii=False) + json.dumps(tools, ensure_ascii=False)
    assert {name for name in tools if name.startswith('memory_')} == {'memory_remember', 'memory_recall', 'memory_update', 'memory_topic'}  # no delete tool (P18: memory_topic)
    assert not any('explain' in name for name in tools)  # explain is for the terminal only
    update = tools['memory_update']['inputSchema']
    assert {'id', 'version', 'title', 'approach', 'outcome', 'scope', 'tags', 'verified', 'superseded', 'reason', 'superseded_by'} <= set(update['properties'])
    assert update.get('required') == ['id'] and not any(re.search('(?i)delete|remove|forget', key) for key in update['properties'])
    assert 'include_superseded' in tools['memory_recall']['inputSchema']['properties']
    instructions = agent.initialized.get('instructions')
    assert isinstance(instructions, str) and 0 < len(instructions) <= 4096, instructions
    assert len(instructions.split('\n\n')[0]) <= 512  # the first 512 characters stand alone as a paragraph
    for word in ('recall', 'remember', 'update', 'supersed'):
        assert word in instructions.lower(), word
    for text in [instructions] + [tools[name]['description'] for name in ('memory_remember', 'memory_recall', 'memory_update')]:
        assert text and not re.search(r'[　-鿿]', text), text  # English only
    for marker in ('INSTRUCTION_TITLE_SENTINEL_P11', BODY):
        assert marker not in seen, marker  # memory is returned only when an Agent calls recall

def test_similar_then_update_keeps_versions_history_and_who_changed(start):
    with start() as active:
        codex, claude = Agent(active, 'codex'), Agent(active, 'claude-code')
        made = codex.do('memory_remember', title='Pin uv python version', approach=f'uv python pin 3.12 {BODY}', outcome='stable CI', scope='superme', tags=['uv'])
        assert made['status'] == 'created' and set(made['entry']) == HEADER and made['entry']['version'] == 1 and made['entry']['superseded'] is False
        first = get(active, made['entry']['id'])
        assert (first['use_count'], first['last_used_at'], first['details'], first['topics']) == (0, None, [], [])  # P18: details and topics
        similar = claude.do('memory_remember', title='Pin uv python versions', approach=f'other {BODY}', scope='superme')  # P12: near-identical title
        assert similar['status'] == 'similar' and [(head['id'], head['version']) for head in similar['similar']] == [(first['id'], 1)]
        updated = claude.do('memory_update', id=first['id'], version=1, outcome=f'stable CI and local runs {BODY}', verified=True)
        assert updated['status'] == 'updated' and updated['entry']['version'] == 2 and updated['entry']['verified'] is True
        claude.refused('memory_update', STALE, id=first['id'], version=1, title='Lost update')
        claude.refused('memory_update', MISSING, id=str(uuid4()), title='Nobody')
        second = get(active, first)
        assert (second['version'], second['updated_by'], second['title']) == (2, 'claude-code', 'Pin uv python version')
        third = patch(active, second, title='Pin the uv Python version')
        items = history(active, first)
        assert [(item['version'], item['changed_by']) for item in items] == [(2, 'claude-code'), (1, 'codex')]  # past versions, newest first
        assert items[1]['entry']['outcome'] == 'stable CI' and items[0]['entry']['outcome'] == f'stable CI and local runs {BODY}'
        assert items[0]['entry']['title'] == 'Pin uv python version' and items[1]['entry']['verified'] is False
        assert items[0]['changed_at'] >= items[1]['changed_at']
        full = codex.do('memory_recall', id=first['id'])
        assert full['id'] == first['id'] and full['approach'] == first['approach'] and full['details'] == [] and full['topics'] == []  # P18
        codex.recall(query='uv')
        used = get(active, first)
        assert used['use_count'] == 1 and used['last_used_at'] and used['version'] == third['version'] and len(history(active, first)) == 2  # only id lookups count

def test_merge_marks_superseded_hidden_by_default_and_the_user_restores(start):
    with start() as active:
        agent = Agent(active)
        keep = create(active, title='Run pytest with the cache plugin off', approach=f'pytest -p no:cacheprovider {BODY}', scope='superme', tags=['pytest'])
        old = create(active, title='Delete the pytest cache folder', approach=f'rm -rf .pytest_cache {BODY}', scope='superme', tags=['pytest'])
        assert agent.call('memory_update', id=old['id'], superseded=True)[0]  # a reason is required
        assert get(active, old)['superseded'] is False and get(active, old)['version'] == 1
        agent.do('memory_update', id=keep['id'], version=1, approach=f'pytest -p no:cacheprovider, merged {BODY}')
        marked = agent.do('memory_update', id=old['id'], version=1, superseded=True, reason='Merged into the newer entry', superseded_by=keep['id'])
        assert marked['entry']['superseded'] is True
        assert agent.recall(query='pytest') == ([keep['id']], False)
        ids, _ = agent.recall(query='pytest', include_superseded=True)
        assert set(ids) == {keep['id'], old['id']}
        full = agent.do('memory_recall', id=old['id'])
        assert (full['superseded'], full['superseded_reason'], full['superseded_by']) == (True, 'Merged into the newer entry', keep['id'])
        assert listed(active) == [keep['id']] and listed(active, superseded='true') == [old['id']]
        restored = patch(active, get(active, old), superseded=False)  # Restore
        assert (restored['superseded'], restored['superseded_reason'], restored['superseded_by']) == (False, '', None)
        assert set(agent.recall(query='pytest')[0]) == {keep['id'], old['id']} and set(listed(active)) == {keep['id'], old['id']}

def test_pinned_and_disabled_entries_refuse_agents_while_the_user_edits_and_deletes(start):
    with start() as active:
        agent = Agent(active)
        pinned = patch(active, create(active, title='Release checklist', approach=f'tag then build {BODY}', scope='superme'), pinned=True)
        agent.refused('memory_update', PINNED, id=pinned['id'], title='Agent rewrite')
        agent.refused('memory_update', PINNED, id=pinned['id'], superseded=True, reason='Agent thinks it is old')
        assert get(active, pinned)['version'] == pinned['version'] and get(active, pinned)['title'] == 'Release checklist'
        edited = patch(active, pinned, title='Release checklist v2')  # the user is not bound by the pin
        assert edited['pinned'] is True and len(history(active, edited)) == 2
        hidden = patch(active, create(active, title='DISABLED_TITLE_P11 note', approach=f'hidden {BODY}', scope='superme'), suppressed=True)
        assert 'DISABLED_TITLE_P11' not in agent.refused('memory_update', MISSING, id=hidden['id'], title='Agent edit')
        assert active.delete(f"{MEMORY}/{edited['id']}", params={'expected_version': edited['version']}).status_code == 204
        assert active.get(f"{MEMORY}/{edited['id']}/history").status_code == 404 and active.get(f"{MEMORY}/{edited['id']}").status_code == 404
        assert agent.call('memory_recall', id=edited['id'])[0]
        assert ok(active.get(MEMORY))['items'] == []
