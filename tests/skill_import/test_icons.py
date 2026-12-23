"""Icon lookups go to public https hosts only, at every hop."""
from __future__ import annotations

import socket

import httpx2
import pytest

from superme.core import icons

PNG = b'\x89PNG\r\n\x1a\n' + bytes(16)
HOSTS = {'good.example': '93.184.216.34', 'proxied.example': '198.18.0.7', 'inside.example': '10.0.0.5', 'local.example': '127.0.0.1',
         'meta.example': '169.254.169.254', 'six.example': '::1', 'mapped.example': '::ffff:192.168.1.1'}


@pytest.fixture
def web(monkeypatch):
    """Answers by host; {host: address to redirect to} is set by the test."""
    moves, seen = {}, []
    def answer(request):
        seen.append(str(request.url))
        if target := moves.get(request.url.host):
            return httpx2.Response(302, headers={'location': target})
        return httpx2.Response(200, headers={'content-type': 'image/png'}, content=PNG)
    client = httpx2.Client
    monkeypatch.setattr(icons.httpx2, 'Client', lambda **options: client(**options, transport=httpx2.MockTransport(answer)))
    monkeypatch.setattr(socket, 'getaddrinfo', lambda host, port, **_: [(2, 1, 6, '', (HOSTS[host], port))])
    icons.forget()
    return moves, seen


def test_only_public_hosts_are_asked_and_redirects_are_checked(web, tmp_path):
    moves, seen = web
    assert icons.cached(tmp_path, 'https://good.example/a.png') == (PNG, 'image/png')
    assert icons.cached(tmp_path, 'https://proxied.example/a.png') is not None
    for host in ('inside', 'local', 'meta', 'six', 'mapped'):
        assert icons.cached(tmp_path, f'https://{host}.example/a.png') is None
    assert len(seen) == 2
    for number, target in enumerate(('https://inside.example/x', 'http://good.example/x', 'https://good.example/loop')):
        moves['good.example'] = target
        assert icons.cached(tmp_path, f'https://good.example/{number}.png') is None
    assert not any('inside' in url or url.startswith('http:') for url in seen)
    moves['good.example'] = 'https://proxied.example/moved.ico'
    assert icons._site_icon('https://mcp.good.example/mcp') == 'https://proxied.example/moved.ico'
