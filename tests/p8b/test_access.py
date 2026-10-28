"""Contract §2/§5: the default create_app requires `Authorization: Bearer <token>` on /api/ and /mcp, leaves the public routes and the
CORS preflight open, keeps the token file private and stable, refuses a corrupt one; require_token=False opens everything."""
from __future__ import annotations

import stat

import pytest

from .conftest import HEX64, INDEX, INITIALIZE, MCP_HEADERS, SETTINGS, bearer, log_text, token_of, unauthorized

PREFLIGHT = {'Origin': 'http://127.0.0.1:5173', 'Access-Control-Request-Method': 'GET', 'Access-Control-Request-Headers': 'authorization, content-type'}
WRONG = 'f' * 64  # well formed, not ours

def test_api_requires_the_bearer_token(client, data_dir):
    token = token_of(data_dir)
    assert token != WRONG
    unauthorized(client.get(SETTINGS))
    unauthorized(client.get('/backend' + SETTINGS))  # §2: checked after the /backend/ prefix is stripped
    unauthorized(client.get(SETTINGS, headers=bearer(WRONG)))
    for path in (SETTINGS, '/backend' + SETTINGS):
        response = client.get(path, headers=bearer(token))
        assert response.status_code == 200, response.text
    assert token not in log_text(data_dir)  # §2: the 401s reach the log as status codes only, never the token

def test_mcp_requires_the_bearer_token(client, data_dir):
    unauthorized(client.post('/mcp', json=INITIALIZE, headers=MCP_HEADERS))
    response = client.post('/mcp', json=INITIALIZE, headers={**MCP_HEADERS, **bearer(token_of(data_dir))})
    assert response.status_code == 200, response.text

@pytest.mark.parametrize('path', ['/health', '/ready', '/'])
def test_public_routes_need_no_token(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.content == INDEX if path == '/' else response.json()['status']

def test_cors_preflight_needs_no_token_and_allows_authorization(client):
    response = client.options(SETTINGS, headers=PREFLIGHT)
    assert response.status_code == 204, response.text
    allowed = {name.strip().lower() for name in response.headers['Access-Control-Allow-Headers'].split(',')}
    assert {'authorization', 'content-type'} <= allowed, response.headers
    assert response.headers['Access-Control-Allow-Origin'] == PREFLIGHT['Origin'], response.headers

def test_token_file_is_private_hex_and_survives_restart(start, data_dir):
    path = data_dir / 'config/token'
    with start() as first:
        token = token_of(data_dir)
        assert HEX64.fullmatch(token) and stat.S_IMODE(path.stat().st_mode) == 0o600, (token, oct(path.stat().st_mode))
        assert first.app.state.runtime.token == token
        assert first.get(SETTINGS, headers=bearer(token)).status_code == 200
    with start() as second:  # a restart on the same data_dir keeps the token
        assert token_of(data_dir) == token == second.app.state.runtime.token
        assert second.get(SETTINGS, headers=bearer(token)).status_code == 200
    path.unlink()  # §2: rotation = delete the file, restart
    with start():
        rotated = token_of(data_dir)
        assert HEX64.fullmatch(rotated) and rotated != token

def test_corrupted_token_file_fails_startup(start, data_dir):
    from subergar.core.errors import HubError
    (data_dir / 'config').mkdir(parents=True)
    (data_dir / 'config/token').write_text('abc\n', encoding='utf-8')
    with pytest.raises(HubError) as caught:
        with start():
            pass
    assert caught.value.code == 'invalid_token_file', vars(caught.value)
    assert (data_dir / 'config/token').read_text(encoding='utf-8') == 'abc\n'  # never overwritten: the user deletes it to rotate

def test_require_token_false_serves_without_header(start):
    with start(require_token=False) as active:
        response = active.get(SETTINGS)
        assert response.status_code == 200, response.text
        assert active.post('/mcp', json=INITIALIZE, headers=MCP_HEADERS).status_code == 200
