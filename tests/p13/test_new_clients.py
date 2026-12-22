"""A client registered on its first tool listing or call waits for the user's approval (user 2026-12-22): it sees the tools, its calls
are refused, and Allow lets it in without a reconnect; existing records keep their switch; after Delete the next connection waits again; a registration read that fails refuses instead of letting the call through."""
from __future__ import annotations

import sqlite3

from superme.core.clients import ClientRegistry

from .conftest import REFUSED, TOOLS, WAITING, Gateway, clients, enabled, forget, memories

NOTE, RECALL = {'title': 'P13 note', 'approach': 'stored only once the client is on', 'scope': 'p13'}, {'scope': 'p13'}

def test_a_new_client_sees_the_tools_but_waits_for_approval_and_works_in_the_same_session_once_allowed(start):
    def switch(active, name):
        return clients(active)[name]['enabled'], clients(active)[name]['pending']
    with start() as active:
        lister, caller = Gateway(active, 'p13-newcomer'), Gateway(active, 'p13-caller')
        assert clients(active) == {}  # P9: the handshake alone registers nothing
        assert lister.tools() == TOOLS and switch(active, 'p13-newcomer') == (False, True)
        assert lister.call('memory_remember', NOTE) == WAITING and lister.call('memory_recall', RECALL) == WAITING
        assert caller.call('memory_remember', NOTE) == WAITING and switch(active, 'p13-caller') == (False, True)  # no listing before
        assert memories(active) == []
        enabled(active, 'p13-newcomer', True)
        enabled(active, 'p13-caller', False)
        assert lister.call('memory_remember', NOTE)[0] is False and len(memories(active)) == 1  # no reconnect needed
        assert switch(active, 'p13-newcomer') == (True, False) and switch(active, 'p13-caller') == (False, False)
        assert caller.call('memory_recall', RECALL) == REFUSED and Gateway(active, 'p13-caller').tools() == set()
    with start() as again:  # a refused client is not asked about again
        assert switch(again, 'p13-caller') == (False, False)
        assert Gateway(again, 'p13-caller').tools() == set() and switch(again, 'p13-caller') == (False, False)

def test_existing_clients_keep_their_switch_on_reconnect_and_restart(start):
    with start() as active:
        for name in ('p13-trusted', 'p13-blocked'):
            Gateway(active, name).tools()
            enabled(active, name, True)
        enabled(active, 'p13-blocked', False)  # turned off by the user after having been on
        before = {name: (item['enabled'], item['first_seen']) for name, item in clients(active).items()}
    with start() as again:
        trusted, blocked = Gateway(again, 'p13-trusted'), Gateway(again, 'p13-blocked')
        assert trusted.tools() == TOOLS and trusted.call('memory_recall', RECALL)[0] is False
        assert blocked.tools() == set() and blocked.call('memory_recall', RECALL) == REFUSED
        assert {name: (item['enabled'], item['first_seen']) for name, item in clients(again).items()} == before

def test_a_deleted_client_waits_for_approval_when_it_comes_back(start):
    with start() as active:
        Gateway(active, 'p13-returning').tools()
        enabled(active, 'p13-returning', True)
        assert Gateway(active, 'p13-returning').call('memory_recall', RECALL)[0] is False
        forget(active, 'p13-returning')
        gateway = Gateway(active, 'p13-returning')
        assert gateway.tools() == TOOLS
        assert (clients(active)['p13-returning']['pending'], clients(active)['p13-returning']['calls']) == (True, 0)
        assert gateway.call('memory_remember', NOTE) == WAITING and memories(active) == []

def test_a_failing_registration_read_refuses_instead_of_letting_calls_through(start, monkeypatch):
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError('database is locked')
    with start() as active:
        Gateway(active, 'p13-steady').tools()
        enabled(active, 'p13-steady', True)
        with monkeypatch.context() as patch:
            patch.setattr(ClientRegistry, 'touch', unavailable)  # the SQLite registration read; presence stays in memory
            # addendum (user 2026-11-06): a client switched on in this process keeps its tools; one never seen is refused
            assert Gateway(active, 'p13-steady').tools() == TOOLS
            unseen = Gateway(active, 'p13-unseen')
            assert unseen.tools() == set() and unseen.call('memory_remember', NOTE)[0] is True
            assert memories(active) == []
        gateway = Gateway(active, 'p13-steady')  # the store is back and the switch never changed
        assert gateway.tools() == TOOLS and gateway.call('memory_recall', RECALL)[0] is False
