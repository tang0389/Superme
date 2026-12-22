"""Contract §4 items 1-5: the tool map an MCP client receives from initialize and server/discover (protocol simulation, ASGI)."""
from __future__ import annotations

from .conftest import ENV, HEADER, SERVERS, TOOLS, URL, Session, clients, connection, discover, enabled, mapped, ok, put, server, tool, trusted
from superme.interfaces.mcp import INSTRUCTIONS  # supervisor (review 2026-11-06): compare with the real original, not a same-build baseline

FMT = 'Formats Python code with Ruff. Never touches the network.'
LONG = ('Delta keeps\nexperiment   notes.\n\nIt answers questions about runs, sweeps, artifacts and reports for the research group, '
        'and it also tracks what changed between versions.')

def test_1_lines_list_only_what_tools_list_shows_by_source_and_capability_without_config(start, sandbox):
    with start() as active:
        base = trusted(active, 'p14-agent').instructions
        server(active, sandbox, 'alpha', ['query_runs', 'query_rows', 'list_runs'], ['query_runs', 'query_rows'], 'Alpha research runs.')
        server(active, sandbox, 'bravo', ['ping'], description='Bravo pings.')
        server(active, sandbox, 'charlie', ['echo'], description='Charlie is off.', on=False)
        acme = connection(active, 'acme', [('write', 'generate', True), ('vectors', 'embed', True), ('judge', None, True),
                                           ('similar', 'embed', True), ('muted', 'embed', False)])
        connection(active, 'zulu', [('lookup', 'search', True)], tested=False)
        tool(active, sandbox, 'p14 fmt', FMT)
        tool(active, sandbox, 'p14 off', 'Switched off tool sentence.', on=False)
        session = Session(active, 'p14-agent')
        listed, fmt, found = session.tools(), session.named(FMT), mapped(session.instructions, base)
    names = {item['name']: item['gateway_name'] for item in acme['endpoints']}
    assert {'alpha_query_runs', 'alpha_query_rows', 'bravo_ping'} <= set(listed) and 'alpha_list_runs' not in listed
    assert found['MCP servers'][0] == '- alpha_query_* (2 tools): Alpha research runs.'  # common prefix cut at the last '_'
    assert found['MCP servers'][1:] == ['- bravo_ping (1 tool): Bravo pings.']  # one tool: full name, singular (§2)
    assert found['Models (API endpoints, by capability)'] == [  # by capability, not provider; unset -> other; the switched-off one is gone
        f"- generate (write or chat): {names['write']}", f"- embed (text to vectors): {', '.join(sorted([names['similar'], names['vectors']]))}",
        f"- other (other or unlabelled endpoints): {names['judge']}"]
    assert found['Tools'] in ([f'- {fmt}: Formats Python code with Ruff.'], [f'- {fmt}: Formats Python code with Ruff'])  # first sentence
    for absent in ('alpha_list_runs', 'charlie', names['muted'], 'zulu', 'lookup', 'Switched off', 'Upstream tool', 'UPSTREAM_INSTRUCTIONS',
                   str(sandbox), 'upstream.py', ENV, URL, 'url-sentinel', HEADER):
        assert absent not in session.instructions, absent

def test_2_blank_description_gives_prefix_and_count_long_one_is_cut_at_120_and_newlines_become_spaces(start, sandbox):
    with start() as active:
        base = trusted(active, 'p14-agent').instructions
        delta = server(active, sandbox, 'delta', ['a_one', 'b_two'])
        assert mapped(Session(active, 'p14-agent').instructions, base) == {'MCP servers': ['- delta_* (2 tools)']}  # never the upstream's text
        ok(active.patch(f"{SERVERS}/{delta['id']}", json={'expected_version': delta['version'], 'description': LONG}))
        [line] = mapped(Session(active, 'p14-agent').instructions, base)['MCP servers']
    head, text = line.split(': ', 1)
    flat, kept = ' '.join(LONG.split()), text[:-1].rstrip()
    assert head == '- delta_* (2 tools)' and text.endswith('…') and 100 <= len(text) <= 121, line
    assert flat.startswith(kept) and not flat[len(kept)].isalnum(), line  # whitespace runs merged, no word split

def test_3_a_live_session_keeps_its_map_new_sessions_follow_changes_and_nothing_listable_adds_nothing(start, sandbox):
    with start() as active:
        base = (live := trusted(active, 'p14-agent')).instructions
        assert base == INSTRUCTIONS and len(base.split('\n\n')[0]) <= 512  # nothing listable: exactly the original text
        item = tool(active, sandbox, 'p14 fmt', FMT)
        fresh = Session(active, 'p14-agent')
        assert list(mapped(fresh.instructions, base)) == ['Tools']
        assert fresh.named(FMT) in live.tools() and '"instructions"' not in live.texts[-1]  # the open session is told nothing new
        put(active, TOOLS, item, 'enabled', enabled=False)
        assert Session(active, 'p14-agent').instructions == base  # nothing listable again: the original text, unchanged

def test_4_a_disabled_client_gets_the_original_text_and_an_unseen_one_the_map_without_being_registered(start, sandbox):
    with start() as active:
        base = trusted(active, 'p14-on').instructions
        assert base == INSTRUCTIONS
        tool(active, sandbox, 'p14 fmt', FMT)
        Session(active, 'p14-off').tools()
        enabled(active, 'p14-off', False)
        assert 'Tools' in mapped(Session(active, 'p14-unseen').instructions, base) and Session(active, 'p14-off').instructions == base
        assert 'p14-unseen' not in clients(active) and clients(active)['p14-off']['enabled'] is False  # initialize registers nobody
        enabled(active, 'p14-off', True)
        assert 'Tools' in mapped(Session(active, 'p14-off').instructions, base)

def test_5_server_discover_returns_the_same_map_as_initialize(start, sandbox):
    with start() as active:
        base = trusted(active, 'p14-modern').instructions
        assert base == INSTRUCTIONS
        tool(active, sandbox, 'p14 fmt', FMT)
        handshake = Session(active, 'p14-modern').instructions
        result = discover(active, 'p14-modern')
        assert result['instructions'] == handshake and 'Tools' in mapped(handshake, base) and result.get('ttlMs', 0) == 0
        assert discover(active, 'p14-unseen-modern')['instructions'] == handshake and 'p14-unseen-modern' not in clients(active)
