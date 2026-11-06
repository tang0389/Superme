"""P11 review regressions (supervisor): one test per accepted finding."""
from __future__ import annotations

import http.client
import json

from .conftest import BODY, CF_URL, CLOUDFLARE, connect, create, settle, turn_on


def test_explain_sends_the_token_only_to_the_loopback_backend_even_with_a_proxy_in_the_environment(data_dir, monkeypatch):
    """Secret class: --explain must not hand the access token to an http_proxy from the user's shell."""
    from superme.__main__ import _explain
    (data_dir / 'config').mkdir(parents=True)
    (data_dir / 'config' / 'token').write_text('p11-review-token')
    (data_dir / 'server.json').write_text(json.dumps({'url': 'http://127.0.0.1:9'}))
    monkeypatch.setenv('http_proxy', 'http://proxy.fixture.invalid:3128')
    monkeypatch.setenv('HTTP_PROXY', 'http://proxy.fixture.invalid:3128')
    monkeypatch.delenv('no_proxy', raising=False)
    monkeypatch.delenv('NO_PROXY', raising=False)
    reached = []

    def connect_to(self):
        reached.append((self.host, self.port))
        raise ConnectionRefusedError()

    monkeypatch.setattr(http.client.HTTPConnection, 'connect', connect_to)
    assert _explain(data_dir, 'question', None, [], False) == 1
    assert reached == [('127.0.0.1', 9)]


def test_an_unstorable_entity_name_is_dropped_and_extraction_goes_on(start, fake):
    """§3: a lone surrogate in a model's entity name no longer stalls the graph layer; the rest of the reply is kept."""
    fake.extract.update({'kgodd': '{"entities": [{"name": "bad\\ud800name", "type": "tool"}, {"name": "Okname", "type": "tool"}], "relationships": []}'})
    with start() as active:
        create(active, title='kgold an older entry', approach=f'Still extracted. {BODY}', scope='graph')
        create(active, title='kgodd odd model reply', approach=f'Reply has a lone surrogate next to Okname. {BODY}', scope='graph')  # P12: names must occur in the text
        cf = connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        turn_on(active, 'graph', (cf, 'llama'))
        value = settle(active, graph=2)['graph']
        assert (value['indexed'], value['failed'], value['entities']) == (2, 0, 1)


def test_extraction_reads_the_json_object_with_entities_even_after_other_json(start, fake):
    """§3 (user report, a cloud generate endpoint): a reply that writes other JSON or thoughts first still yields the extraction."""
    fake.extract.update({'kgthink': 'Draft {"entities": [{"name": "Draftname", "type": "tool"}]} {"step": 1} answer '
                                    '{"entities": [{"name": "Okname", "type": "tool"}], "relationships": []}'})
    with start() as active:
        entry = create(active, title='kgthink a model that thinks out loud', approach=f'Reply has JSON before the answer about Okname. {BODY}', scope='graph')  # P12: names must occur in the text
        cf = connect(active, 'cloudflare', CF_URL, CLOUDFLARE)
        turn_on(active, 'graph', (cf, 'llama'))
        value = settle(active, graph=1)['graph']
        assert (value['indexed'], value['failed'], value['entities']) == (1, 0, 1)
        assert [item['name'] for item in active.get(f"/api/v1/memory/entries/{entry['id']}").json()['entities']] == ['Okname']  # the final answer
