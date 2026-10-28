"""Contract §2 UI serving: ui_dir files, SPA fallback, JSON 404 under /api/, no traversal, the unbuilt 503, ui_dir=None parity with P7."""
from __future__ import annotations

from .conftest import ASSETS, INDEX, SECRET, UNBUILT, error

def index(response):
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].split(';')[0].strip() == 'text/html', response.headers
    assert response.headers['cache-control'] == 'no-cache', response.headers
    assert response.content == INDEX
    return response

def test_root_serves_index_with_no_cache(client):
    index(client.get('/'))

def test_assets_served_with_mime_by_extension(client):
    for name, (body, types) in ASSETS.items():
        response = client.get('/' + name)
        assert response.status_code == 200, response.text
        assert response.headers['content-type'].split(';')[0].strip() in types, response.headers
        assert response.content == body

def test_deep_links_fall_back_to_index(client):
    index(client.get('/memory'))
    index(client.get('/clients/onboarding'))

def test_unknown_api_path_stays_json_404(client):
    error(client.get('/api/v1/nothing'), 404, 'not_found')

def test_dot_dot_never_leaves_ui_dir(client, sandbox):
    assert (sandbox / 'secret.txt').read_bytes() == SECRET  # ui_dir/../secret.txt exists on disk
    for path in ('/%2e%2e/secret.txt', '/..%2fsecret.txt', '/assets/%2e%2e/%2e%2e/secret.txt'):  # decoded to ../ by the ASGI layer
        response = client.get(path)
        assert SECRET not in response.content, path
        assert response.status_code == 200 and response.content == INDEX, (path, response.status_code, response.text[:200])

def test_missing_index_is_503_plain_text(open_client, sandbox):
    (sandbox / 'unbuilt').mkdir()
    active = open_client(ui_dir=sandbox / 'unbuilt')
    for path in ('/', '/memory'):
        response = active.get(path)
        assert response.status_code == 503, response.text
        assert response.headers['content-type'].split(';')[0].strip() == 'text/plain', response.headers
        assert response.text == UNBUILT
    error(active.get('/api/v1/nothing'), 404, 'not_found')

def test_ui_dir_none_keeps_json_404(open_client):
    active = open_client()
    error(active.get('/'), 404, 'not_found')
    error(active.get('/memory'), 404, 'not_found')
    assert active.get('/health').status_code == 200
