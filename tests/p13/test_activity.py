"""Contract §2 Activity: every tool call over /mcp logs one `client_call` (client, tool, ok / error / refused, duration), never its
arguments or result; GET /api/v1/clients/{name}/activity returns that client's latest 50 from the rolling log, newest first."""
from __future__ import annotations

from .conftest import REFUSED, Gateway, activity, client_calls, enabled, hub_log, path_of

ARGUMENT, RESULT = 'P13_ARGUMENT_SENTINEL_5e1a', 'P13_RESULT_SENTINEL_9c2f'

def test_activity_lists_one_clients_latest_50_calls_newest_first_with_refusals_and_no_arguments_or_results(start, data_dir):
    with start() as active:
        agent, other, idle = Gateway(active, 'p13-agent'), Gateway(active, 'p13-other'), Gateway(active, 'p13-idle')
        assert idle.tools() == set()
        assert agent.call('memory_remember', {'title': f'Refused {ARGUMENT}', 'approach': ARGUMENT, 'scope': 'p13'}) == REFUSED
        enabled(active, 'p13-agent', True)
        agent = Gateway(active, 'p13-agent')
        assert agent.call('memory_remember', {'title': f'Activity {RESULT}', 'approach': ARGUMENT, 'scope': 'p13'})[0] is False
        assert activity(active, 'p13-agent') == [('memory_remember', 'ok'), ('memory_remember', 'refused')]
        assert other.call('skill_list', {'query': ARGUMENT}) == REFUSED
        for _ in range(52):
            failed, text = agent.call('memory_recall', {'scope': 'p13'})
            assert not failed and RESULT in text, text  # the result carries the sentinel; Activity must not
        assert other.call('memory_recall', {'scope': ARGUMENT}) == REFUSED
        assert agent.call('memory_update', {'id': '00000000-0000-4000-8000-000000000013', 'outcome': ARGUMENT})[0] is True
        assert agent.call('skill_list', {})[0] is False
        latest = activity(active, 'p13-agent')
        assert latest == [('skill_list', 'ok'), ('memory_update', 'error')] + [('memory_recall', 'ok')] * 48  # the 50 newest only
        assert activity(active, 'p13-other') == [('memory_recall', 'refused'), ('skill_list', 'refused')]
        assert activity(active, 'p13-idle') == []  # listed tools, never called one
        bodies = [active.get(f'{path_of(name)}/activity').text for name in ('p13-agent', 'p13-other')]
    with start() as again:  # read from the rolling log, so a restart keeps it
        assert activity(again, 'p13-agent') == latest
    assert len(client_calls(data_dir)) == 56 + 2  # one record per tool call: p13-agent 56, p13-other 2, p13-idle none
    for marker in (ARGUMENT, RESULT):
        assert marker not in hub_log(data_dir) and not any(marker in body for body in bodies), marker
