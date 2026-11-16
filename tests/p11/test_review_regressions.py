"""P11 review regressions (supervisor): one test per accepted finding. P18 removed the graph-extraction regressions with the graph layer."""
from __future__ import annotations

import http.client
import json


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
    assert _explain(data_dir, 'question', None, []) == 1  # P20b: no include_superseded
    assert reached == [('127.0.0.1', 9)]

