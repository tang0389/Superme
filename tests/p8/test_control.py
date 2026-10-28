"""Contract §2: /backend/ is stripped before routing; POST /api/v1/shutdown stops the server only through the injected callback."""
from __future__ import annotations

import pytest

from .conftest import error, log_events

@pytest.mark.parametrize('path', ['/health', '/api/v1/settings'])
def test_backend_prefix_is_stripped(client, path):
    direct, prefixed = client.get(path), client.get('/backend' + path)
    assert direct.status_code == prefixed.status_code == 200, prefixed.text
    assert prefixed.json() == direct.json()

def test_shutdown_calls_injected_stop_server(open_client, data_dir):
    calls = []
    def inject(app):
        app.state.stop_server = lambda *args, **kwargs: calls.append((args, kwargs))
    active = open_client(inject)
    response = active.post('/api/v1/shutdown')
    assert response.status_code == 202, response.text
    assert response.json() == {'status': 'stopping'}
    assert len(calls) == 1, calls
    assert 'shutdown_requested' in log_events(data_dir)

def test_shutdown_without_callback_is_503(client):
    error(client.post('/api/v1/shutdown'), 503, 'shutdown_unavailable')
