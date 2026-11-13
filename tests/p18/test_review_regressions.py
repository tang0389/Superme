"""P18 review round 1 (supervisor): one regression test per accepted finding, product behaviour only (in-process simulation, real SQLite)."""
from __future__ import annotations

from .conftest import MEMORY, error, ok


def _post(active, details):
    body = ('{"title": "Surrogate detail note", "approach": "x", "scope": "p18", "details": %s}' % details)
    return active.post(MEMORY, content=body, headers={'content-type': 'application/json'})


def test_a_lone_surrogate_in_a_detail_is_refused_and_leaves_every_read_working(start):
    """Finding T1 (data corruption): a detail text that cannot be stored as UTF-8 used to commit, then break the list, the entry and its history."""
    with start() as active:
        for detail in ('{"kind": "version", "subject": "torch", "version": "2.\\ud800"}',
                       '{"kind": "number", "name": "lr", "value": 1, "unit": "\\udfff"}',
                       '{"kind": "identifier", "value": "X", "condition": "\\ud800"}'):
            error(_post(active, f'[{detail}]'), 422, 'validation_error')
        assert ok(active.get(MEMORY))['items'] == []  # nothing was stored
        made = ok(active.post(MEMORY, json={'title': 'Clean entry', 'approach': 'x', 'scope': 'p18'}), 201)
        body = '{"expected_version": 1, "details": [{"kind": "version", "subject": "torch", "version": "\\ud800"}]}'
        error(active.patch(f"{MEMORY}/{made['id']}", content=body, headers={'content-type': 'application/json'}), 422, 'validation_error')
        assert ok(active.get(f"{MEMORY}/{made['id']}"))['version'] == 1
        assert ok(active.get(f"{MEMORY}/{made['id']}/history"))['items'] == []
        assert [item['id'] for item in ok(active.get(MEMORY))['items']] == [made['id']]


def test_a_detail_kind_that_is_not_a_string_is_a_validation_error(start):
    """Finding T2 (contract §3 / §4): a list or object as kind raised TypeError and answered 500."""
    with start() as active:
        for kind in ('["version"]', '{"a": 1}'):
            error(_post(active, f'[{{"kind": {kind}, "value": "x"}}]'), 422, 'validation_error')
        assert ok(active.get(MEMORY))['items'] == []
