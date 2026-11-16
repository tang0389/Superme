"""§2 over the real /mcp route, HTTP and the CLI: memory_update and memory_recall refuse the superseded arguments (the same calls without
them succeed), headers, full entries and HTTP entries carry no superseded field, a PATCH with one is a validation_error, the instructions say
to update the entry instead, and --explain has no --include-superseded. In-process app, protocol simulation."""
from __future__ import annotations

import json

import pytest

from .conftest import MEMORY, Agent, bare, error, ok

UPDATE = 'When newer experience replaces an entry, update that entry; its earlier versions stay in its history.'

def test_agents_the_api_and_the_cli_no_longer_take_superseded(client, data_dir, capsys):
    agent = Agent(client)
    entry = bare(agent.do('memory_remember', title='Close Quillmesh before reopening', approach='Call close() first.', scope='p20b')['entry'])
    for extra in ({'superseded': True}, {'reason': 'Merged into the newer entry'}, {'superseded_by': entry['id']}):
        assert agent.call('memory_update', id=entry['id'], version=1, outcome='Seen twice.', **extra)[0], extra
    assert agent.call('memory_recall', query='quillmesh', include_superseded=True)[0]
    assert bare(ok(client.get(f"{MEMORY}/{entry['id']}")))['version'] == 1  # the refusals wrote nothing
    assert bare(agent.do('memory_update', id=entry['id'], version=1, outcome='Seen twice.')['entry'])['version'] == 2
    [head] = agent.do('memory_recall', query='quillmesh')['entries']
    assert bare(head)['id'] == entry['id'] and bare(agent.do('memory_recall', id=entry['id']))['outcome'] == 'Seen twice.'
    assert error(client.patch(f"{MEMORY}/{entry['id']}", json={'expected_version': 2, 'superseded': True, 'superseded_reason': 'Merged'}), 422) == 'validation_error'
    assert [bare(item)['version'] for item in ok(client.get(MEMORY))['items']] == [2]
    tools, instructions = agent.tools(), agent.initialized['instructions']
    assert UPDATE in instructions and 'supersed' not in (json.dumps([tools['memory_update'], tools['memory_recall']]) + instructions).lower()
    from superme.__main__ import main
    with pytest.raises(SystemExit) as stop:
        main(['--data-dir', str(data_dir), '--explain', 'quillmesh', '--include-superseded'])
    assert stop.value.code == 2 and '--include-superseded' in capsys.readouterr().err
