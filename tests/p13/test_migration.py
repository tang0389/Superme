"""v0.34.1: a database from schema 21 keeps every client's switch, and none of its clients is asked about."""
from __future__ import annotations

import sqlite3

from .conftest import Gateway, clients, enabled, inside

def test_clients_from_schema_21_keep_their_switch_and_do_not_wait(start, data_dir):
    with start() as active:
        for name, value in (('p13-on', True), ('p13-off', False)):
            Gateway(active, name).tools()
            enabled(active, name, value)
    with sqlite3.connect(inside(data_dir) / 'state/superme.sqlite') as db:
        db.execute('ALTER TABLE clients DROP COLUMN pending')
        db.execute('PRAGMA user_version = 21')
    with start() as again:
        assert {name: (item['enabled'], item['pending']) for name, item in clients(again).items()} == {'p13-on': (True, False), 'p13-off': (False, False)}
