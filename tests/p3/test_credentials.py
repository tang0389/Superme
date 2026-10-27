"""Frozen credential contract; the keyring is always the injected project-owned memory backend."""
from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from .helpers import BASE, CREDENTIALS, SECRET, create, credential, endpoint, error, get, new_credential, write

def test_credential_lifecycle_rotation_reaches_upstream_and_never_echoes(client, provider):
    item = new_credential(client, 'first key')
    assert client.get(CREDENTIALS).json() == {'items':[item]}
    renamed = client.put(f"{CREDENTIALS}/{item['id']}", json={'name':'renamed key'})
    assert renamed.status_code == 200, renamed.text
    assert credential(renamed.json()) | {'updated_at':item['updated_at']} == item | {'name':'renamed key'}
    provider.auth = ('bearer', 'ROTATED_SECRET_SENTINEL')
    rotated = client.put(f"{CREDENTIALS}/{item['id']}", json={'secret':'ROTATED_SECRET_SENTINEL'})
    assert rotated.status_code == 200 and credential(rotated.json())['name'] == 'renamed key'
    api = create(client, [endpoint('models','/v1/models','GET',sample={})], auth={'type':'bearer','credential_id':item['id']})
    api = write(client, api, 'test', {'endpoint':'models'})
    assert provider.requests[-1]['headers']['authorization'] == 'Bearer ROTATED_SECRET_SENTINEL'
    for text in (renamed.text, rotated.text, client.get(CREDENTIALS).text, client.get(BASE).text):
        assert 'ROTATED_SECRET_SENTINEL' not in text and SECRET not in text
    error(client.put(f"{CREDENTIALS}/{item['id']}", json={}), 422)
    error(client.put(f"{CREDENTIALS}/{item['id']}", json={'name':'ok','extra':'NO_ECHO_SENTINEL'}), 422, forbidden=('NO_ECHO_SENTINEL',))
    assert client.delete(f"{BASE}/{api['id']}", params={'expected_version':api['version']}).status_code == 204
    assert client.delete(f"{CREDENTIALS}/{item['id']}").status_code == 204
    assert client.get(CREDENTIALS).json() == {'items':[]}
    error(client.delete(f"{CREDENTIALS}/{item['id']}"), 404, 'not_found')
    error(client.put(f"{CREDENTIALS}/{item['id']}", json={'name':'gone'}), 404, 'not_found')

def test_credential_validation_rejects_without_echo_or_row(client, subtests):
    for payload in [{'name':'k'}, {'secret':SECRET}, {'name':'','secret':SECRET}, {'name':'x'*81,'secret':SECRET},
                    {'name':'k','secret':''}, {'name':'k','secret':'x'*8193}, {'name':'k','secret':'a\x00b'},
                    {'name':'k','secret':12345}, {'name':None,'secret':SECRET}, {'name':'k','secret':SECRET,'id':str(uuid4())},
                    {'name':'k','secret':SECRET,'extra':'NO_ECHO_SENTINEL'}]:
        with subtests.test(payload=str(payload)[:80]):
            error(client.post(CREDENTIALS, json=payload), 422, forbidden=('NO_ECHO_SENTINEL','x'*81))
            assert client.get(CREDENTIALS).json() == {'items':[]}

def test_credential_in_use_cannot_be_deleted_until_released(client):
    item = new_credential(client)
    api = create(client, [endpoint('echo')], auth={'type':'bearer','credential_id':item['id']})
    error(client.delete(f"{CREDENTIALS}/{item['id']}"), 409, 'credential_in_use')
    assert client.get(CREDENTIALS).json() == {'items':[item]} and get(client, api) == api
    released = write(client, api, 'patch', {'auth':{'type':'none'}})
    assert released['auth'] == {'type':'none'}
    assert client.delete(f"{CREDENTIALS}/{item['id']}").status_code == 204
    assert get(client, released) == released

def test_discarding_keyring_backend_fails_closed_without_row(app_factory, data_dir):
    from keyring.backends.null import Keyring
    with TestClient(app_factory(data_dir, keyring=Keyring()), base_url='http://127.0.0.1:8766', raise_server_exceptions=False) as active:
        error(active.post(CREDENTIALS, json={'name':'lost','secret':SECRET}), 500, 'credential_store_unavailable')
        assert active.get(CREDENTIALS).json() == {'items':[]} and active.get('/health').status_code == 200
