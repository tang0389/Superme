"""A client is its export's token plus the name it reports: a name alone gets nobody in, a session belongs to the token that
opened it, and an export used by a new client waits for the user."""
from __future__ import annotations

import json
import sqlite3

from superme.core.clients import DISABLED, PENDING, Identity

from .conftest import INITIALIZE, MCP_HEADERS, admin_of, bearer, issue

CLIENTS = '/api/v1/clients'

class Session:
    """One stateful /mcp session as an MCP client holds it: a token and a reported name."""
    def __init__(self, active, token, name):
        self.active, self.headers = active, {**MCP_HEADERS, **bearer(token)}
        opening = json.loads(json.dumps(INITIALIZE))
        opening['params']['clientInfo']['name'] = name
        response = active.post('/mcp', json=opening, headers=self.headers)
        assert response.status_code == 200, response.text
        self.headers |= {'mcp-session-id': response.headers['mcp-session-id'], 'mcp-protocol-version': '2025-06-18'}
        assert self.post({'method': 'notifications/initialized'}).status_code == 202

    def post(self, message, headers=None):
        return self.active.post('/mcp', json={'jsonrpc': '2.0', **message}, headers=headers or self.headers)

    def call(self, headers=None):
        response = self.post({'id': 2, 'method': 'tools/call', 'params': {'name': 'skill_list', 'arguments': {}}}, headers)
        assert response.status_code == 200, response.text
        data = next(line[5:] for line in response.text.splitlines() if line.startswith('data:'))
        return not json.loads(data)['result'].get('isError', False)

def listed(active, data_dir):
    return active.get(CLIENTS, headers=bearer(admin_of(data_dir))).json()['items']

def allow(active, data_dir, item, value=True):
    response = active.put(f"{CLIENTS}/{item['id']}/enabled", json={'enabled': value}, headers=bearer(admin_of(data_dir)))
    assert response.status_code == 200, response.text
    return response.json()

def test_reporting_an_approved_clients_name_does_not_let_another_token_in(start, data_dir):
    with start(enable_new_clients=False) as active:
        trusted = Session(active, issue(active, data_dir, 'claude-code'), 'claude-code')
        assert not trusted.call()
        item, = listed(active, data_dir)
        assert (item['name'], item['export'], item['pending']) == ('claude-code', 'claude-code', True)
        allow(active, data_dir, item)
        assert trusted.call()
        token = issue(active, data_dir, 'generic')
        for name in ('impostor', 'claude-code'):  # refused under its own name, then trying the approved one
            assert not Session(active, token, name).call()
        waiting = {(i['name'], i['export']) for i in listed(active, data_dir) if i['pending']}
        assert waiting == {('impostor', 'generic'), ('claude-code', 'generic')} and trusted.call()
        assert not any('token_id' in i for i in listed(active, data_dir))

def test_a_session_belongs_to_the_token_that_opened_it(start, data_dir):
    with start() as active:
        owner, other = (Session(active, issue(active, data_dir), 'claude-code') for _ in range(2))
        stolen = {**other.headers, 'mcp-session-id': owner.headers['mcp-session-id']}
        assert owner.post({'id': 3, 'method': 'tools/list'}, stolen).status_code == 404
        assert active.delete('/mcp', headers=stolen).status_code == 404
        assert owner.call() and other.call()  # neither session was touched
        assert active.delete('/mcp', headers=owner.headers).status_code == 200
        assert owner.post({'id': 4, 'method': 'tools/list'}).status_code == 404

def test_a_second_session_header_does_not_reach_another_clients_session(start, data_dir):
    """The MCP SDK takes the first Mcp-Session-Id of a request: one with two is refused, whichever is the sender's own."""
    with start() as active:
        owner, other = (Session(active, issue(active, data_dir), name) for name in ('claude-code', 'codex'))
        theirs, own = owner.headers['mcp-session-id'], other.headers['mcp-session-id']
        rest = [(key, value) for key, value in other.headers.items() if key != 'mcp-session-id']
        for ids in ((theirs, own), (own, theirs)):
            twice = rest + [('mcp-session-id', value) for value in ids]
            call = {'id': 3, 'method': 'tools/call', 'params': {'name': 'skill_list', 'arguments': {}}}
            assert other.post(call, twice).status_code == 404
            assert active.delete('/mcp', headers=twice).status_code == 404
        assert owner.call() and other.call()  # both sessions are still there, and nothing ran in the owner's name
        assert {item['name']: item['calls'] for item in listed(active, data_dir)} == {'claude-code': 1, 'codex': 1}

def test_clients_of_the_shared_token_stay_listed_until_a_new_export_is_allowed(start, data_dir):
    """A schema 22 database: records without a token, which nothing can connect as any more."""
    with start():
        pass
    with sqlite3.connect(data_dir / 'state/superme.sqlite') as db:
        db.executescript('''DROP TABLE clients; DROP TABLE client_tokens;
            CREATE TABLE clients (name VARCHAR(64) PRIMARY KEY, version VARCHAR(32), first_seen VARCHAR(32) NOT NULL, last_seen VARCHAR(32) NOT NULL,
                                  calls INTEGER NOT NULL, enabled BOOLEAN NOT NULL, pending BOOLEAN DEFAULT 0 NOT NULL);
            INSERT INTO clients VALUES ('claude-code', '2.1', '2026-11-01T00:00:00Z', '2026-11-02T00:00:00Z', 7, 1, 0),
                                       ('codex-mcp-client', NULL, '2026-11-01T00:00:00Z', '2026-11-03T00:00:00Z', 0, 0, 0);
            PRAGMA user_version = 22;''')
    with start(enable_new_clients=False) as active:
        kept = [(i['name'], i['export'], i['enabled'], i['calls']) for i in listed(active, data_dir)]
        assert kept == [('codex-mcp-client', None, False, 0), ('claude-code', None, True, 7)]
        again = Session(active, issue(active, data_dir), 'claude-code')
        assert not again.call()  # the old record's switch lets nobody in
        allow(active, data_dir, next(i for i in listed(active, data_dir) if i['export']))
        assert again.call() and [(i['name'], i['export']) for i in listed(active, data_dir)] == [('claude-code', 'claude-code'), ('codex-mcp-client', None)]

def test_an_export_never_used_expires_and_a_used_one_does_not(start, data_dir):
    with start() as active:
        used, unused = issue(active, data_dir), issue(active, data_dir)
        assert Session(active, used, 'claude-code').call()
    with sqlite3.connect(data_dir / 'state/superme.sqlite') as db:
        db.execute("UPDATE client_tokens SET created_at = '2020-01-01T00:00:00.000000Z'")
    with start() as active:
        assert active.app.state.runtime.client_tokens.find(used) and not active.app.state.runtime.client_tokens.find(unused)

def test_deleting_the_last_client_of_a_token_revokes_it(start, data_dir):
    with start() as active:
        token, admin = issue(active, data_dir, 'generic'), bearer(admin_of(data_dir))
        sessions = {name: Session(active, token, name) for name in ('codex', 'chatgpt')}
        assert all(session.call() for session in sessions.values())
        ids = {item['name']: item['id'] for item in listed(active, data_dir)}
        assert active.delete(f"{CLIENTS}/{ids['codex']}", headers=admin).status_code == 204
        assert sessions['chatgpt'].call()  # the other client of the same export keeps working
        assert active.delete(f"{CLIENTS}/{ids['chatgpt']}", headers=admin).status_code == 204
        assert sessions['chatgpt'].post({'id': 3, 'method': 'tools/list'}).status_code == 401
    with start() as active:
        assert active.post('/mcp', json=INITIALIZE, headers={**MCP_HEADERS, **bearer(token)}).status_code == 401

def test_a_token_whose_client_was_deleted_in_0_35_0_is_removed_at_the_next_start(start, data_dir):
    with start(enable_new_clients=False) as active:
        left, waiting, off = (issue(active, data_dir, 'generic') for _ in range(3))
        for token, name in ((left, 'codex'), (waiting, 'chatgpt'), (off, 'claude-code')):
            assert not Session(active, token, name).call()  # registered: it waits for approval
        allow(active, data_dir, next(item for item in listed(active, data_dir) if item['name'] == 'claude-code'), False)
    with sqlite3.connect(data_dir / 'state/superme.sqlite') as db:  # 0.35.0 deleted the record and kept its token
        assert db.execute("DELETE FROM clients WHERE name = 'codex'").rowcount == 1
    with start(enable_new_clients=False) as active:
        tokens = active.app.state.runtime.client_tokens
        assert not tokens.find(left) and tokens.find(waiting) and tokens.find(off)  # waiting or switched off: the token stays
        assert active.post('/mcp', json=INITIALIZE, headers={**MCP_HEADERS, **bearer(left)}).status_code == 401

def test_a_request_on_its_way_when_its_client_is_deleted_leaves_a_record_only_while_the_token_lives(start, data_dir):
    with start(enable_new_clients=False) as active:
        token, admin, registry = issue(active, data_dir, 'generic'), bearer(admin_of(data_dir)), active.app.state.clients
        assert not Session(active, token, 'codex').call() and not Session(active, token, 'chatgpt').call()
        codex = Identity(active.app.state.runtime.client_tokens.find(token), 'codex')
        first = next(item['id'] for item in listed(active, data_dir) if item['name'] == 'codex')
        assert active.delete(f"{CLIENTS}/{first}", headers=admin).status_code == 204
        # touch() is where a request arrives that the boundary let in just before the delete
        assert registry.touch(codex, None) == PENDING and len(listed(active, data_dir)) == 2  # chatgpt keeps the token alive
        for item in listed(active, data_dir):
            assert active.delete(f"{CLIENTS}/{item['id']}", headers=admin).status_code == 204
        assert registry.touch(codex, None, call=True) == DISABLED and listed(active, data_dir) == []  # the token is gone
