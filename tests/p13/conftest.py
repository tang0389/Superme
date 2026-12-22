"""P13 fixtures: P10's sandbox, data_dir, MemoryKeyring and Gateway (the real /mcp route over the ASGI client, one stateful session per
clientInfo name, no TCP) and P7's client HTTP helpers, with create_app's production default: a client seen first waits for the user's
approval (user 2026-12-22)."""
from __future__ import annotations

from datetime import datetime
import json

import pytest

from p7.helpers import clients, enabled, forget, path_of  # noqa: F401
from p10.conftest import BASE, BUILTIN as TOOLS, Gateway as Session, data_dir, hub_log, inside, keyring, sandbox  # noqa: F401

NOT_ENABLED = 'Client is not enabled in Superme; turn it on under Clients.'  # §2, fixed wording
REFUSED = (True, NOT_ENABLED)
WAITING = (True, 'This client is waiting for approval. Ask the user to allow it in the Superme window, then try again.')

@pytest.fixture
def start(data_dir, keyring):
    """start() -> an unentered TestClient on data_dir, enable_new_clients left at its default; a second start() is a restart."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    return lambda: TestClient(create_app(data_dir=inside(data_dir), require_token=False, keyring=keyring), base_url=BASE, raise_server_exceptions=False)

class Gateway(Session):
    def tools(self):
        """tools/list -> every listed name (P10's tools() leaves the built-in ones out)."""
        return {tool['name'] for tool in self.request('tools/list', {})['result']['tools']}

def memories(active):
    return active.get('/api/v1/memory/entries').json()['items']

def activity(active, name):
    """GET /clients/{name}/activity -> [(tool, status)]; checks the §2 item shape and that times run newest first."""
    response = active.get(f'{path_of(name)}/activity')
    assert response.status_code == 200 and set(response.json()) == {'items'}, response.text
    items = response.json()['items']
    for item in items:
        assert set(item) == {'time', 'tool', 'status', 'duration_ms'} and item['status'] in ('ok', 'error', 'refused') and item['duration_ms'] >= 0, item
    times = [datetime.fromisoformat(item['time'].replace('Z', '+00:00')) for item in items]
    assert times == sorted(times, reverse=True) and all(time.tzinfo for time in times), items
    return [(item['tool'], item['status']) for item in items]

def client_calls(data_dir):
    return [record for record in map(json.loads, hub_log(data_dir).splitlines()) if record.get('event') == 'client_call']
