"""Contract §2: a client registered on its first tool listing or call starts disabled (empty list, refused calls, listed as disabled)
and is let in after the user turns it on and it reconnects; existing records keep their switch; after Forget the next connection is
new again; a registration read that fails refuses instead of letting the call through."""
from __future__ import annotations

import sqlite3

from superme.core.clients import ClientRegistry

from .conftest import REFUSED, TOOLS, Gateway, clients, enabled, forget, memories

NOTE, RECALL = {'title': 'P13 note', 'approach': 'stored only once the client is on', 'scope': 'p13'}, {'scope': 'p13'}

def test_a_new_client_is_listed_disabled_sees_no_tools_and_is_refused_until_turned_on(start):
    with start() as active:
        lister = Gateway(active, 'p13-newcomer')
        assert clients(active) == {}  # P9: the handshake alone registers nothing
        assert lister.tools() == set() and clients(active)['p13-newcomer']['enabled'] is False
        assert lister.call('memory_remember', NOTE) == REFUSED and lister.call('memory_recall', RECALL) == REFUSED
        caller = Gateway(active, 'p13-caller')  # registered by a first call that no listing preceded
        assert caller.call('memory_remember', NOTE) == REFUSED and clients(active)['p13-caller']['enabled'] is False
        assert memories(active) == []
        enabled(active, 'p13-newcomer', True)
        again = Gateway(active, 'p13-newcomer')  # most clients ignore list-changed notifications and reconnect (§2)
        assert again.tools() == TOOLS and again.call('memory_remember', NOTE)[0] is False
        failed, text = again.call('memory_recall', RECALL)
        assert not failed and 'P13 note' in text and len(memories(active)) == 1, text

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

def test_a_forgotten_client_comes_back_as_a_new_disabled_client(start):
    with start() as active:
        Gateway(active, 'p13-returning').tools()
        enabled(active, 'p13-returning', True)
        assert Gateway(active, 'p13-returning').call('memory_recall', RECALL)[0] is False
        forget(active, 'p13-returning')
        gateway = Gateway(active, 'p13-returning')
        assert gateway.tools() == set()
        assert (clients(active)['p13-returning']['enabled'], clients(active)['p13-returning']['calls']) == (False, 0)
        assert gateway.call('memory_remember', NOTE) == REFUSED and memories(active) == []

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
