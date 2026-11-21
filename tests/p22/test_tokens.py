"""P22 §4 use and refresh, §5 sign out and delete, §2 edits that sign out, §6 where tokens and the client secret may live; protocol simulation."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import json
import zipfile

from .conftest import (CLIENT_SECRET, MCP2_URL, MCP_URL, NOTES, SERVERS, SIGN_IN, Gateway, create, error, gateway, get, ok, patch,
                       remote, run_test, signed_in, take_backup, vault)

def test_an_expired_token_is_refreshed_once_for_concurrent_calls_and_written_back(start, fake, keyring):
    """§4: an expired access token with a refresh token is renewed before the request, once for concurrent calls of one server (the
    AS rotates refresh tokens), with resource; the new pair replaces the old one in the keyring; the user sees nothing."""
    fake.expires_in = 2
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-refresh', remote()))
        old, stored = fake.live(), vault(keyring, item)
        assert not fake.grants('refresh_token') and old in stored
        agents = [Gateway(active, f'p22-agent-{n}') for n in range(3)]
        fake.wait_expiry()
        expired = fake.expires_at
        with ThreadPoolExecutor(3) as pool:
            assert list(pool.map(lambda agent: agent.call(gateway(item)), agents)) == [(False, NOTES)] * 3
        [refresh] = fake.grants('refresh_token')
        assert refresh['resource'] == MCP_URL and refresh['refresh_token'] in stored, refresh
        new, kept = fake.live(), vault(keyring, item)
        assert new != old and new in kept and old not in kept and refresh['refresh_token'] not in kept
        assert {r['auth'] for r in fake.calls() if r['at'] > expired} == {f'Bearer {new}'}  # renewed before sending, never the stale one
        assert get(active, item)['oauth']['signed_in'] is True and get(active, item)['last_error'] is None

def test_a_refused_refresh_asks_to_sign_in_again_an_unreachable_server_keeps_the_tokens(start, fake, keyring):
    """§4: the AS unreachable -> the existing upstream error, tokens kept, still signed in; the AS refusing (invalid_grant) -> the Agent
    gets the sign-in sentence as a tool error, the test is 502 oauth_sign_in_required and signed_in turns false."""
    fake.expires_in = 1
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-refused', remote()))
        agent = Gateway(active, 'p22-agent')
        fake.wait_expiry()
        fake.token, stored = 'down', vault(keyring, item)
        failed, text = agent.call(gateway(item))
        assert failed and SIGN_IN not in text, text
        assert get(active, item)['oauth']['signed_in'] is True and vault(keyring, item) == stored
        fake.token = 'refuse'
        failed, text = agent.call(gateway(item))
        assert failed and SIGN_IN in text, text
        assert get(active, item)['oauth']['signed_in'] is False
        assert error(run_test(active, item), 502, 'oauth_sign_in_required')['message'] == SIGN_IN
        assert get(active, item)['last_error']['code'] == 'oauth_sign_in_required'

def test_insufficient_scope_or_a_401_with_a_fresh_token_asks_to_sign_in_again(start, fake):
    """§4: 403 insufficient_scope (no automatic step-up) and a 401 that a fresh token does not cure -> 502 oauth_sign_in_required,
    signed_in false; neither waits for a browser."""
    with start() as active:
        item = create(active, 'p22-scope', remote())
        for behaviour in ('403', '401'):
            fake.mcp = 'ok'
            item = signed_in(active, fake, get(active, item))
            fake.mcp = behaviour
            assert error(run_test(active, item), 502, 'oauth_sign_in_required')['message'] == SIGN_IN
            assert get(active, item)['oauth']['signed_in'] is False

def test_sign_out_and_delete_clear_the_keyring(start, fake, keyring):
    """§5: Sign out -> 204, tokens and registration leave the keyring, tested / tools / enabled stay; then not signed in (§4); deleting the
    server removes every mcp:<id>: key, the client secret included."""
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-out', remote()))
        assert active.delete(f"{SERVERS}/{item['id']}/oauth", params={'expected_version': get(active, item)['version']}).status_code == 204
        after = get(active, item)
        assert after['oauth'] == {'signed_in': False, 'pending': False, 'client': None}, after
        assert (after['tested'], after['tools'], after['enabled']) == (item['tested'], item['tools'], item['enabled']) and vault(keyring, item) is None
        assert error(run_test(active, item), 502, 'oauth_sign_in_required')['message'] == SIGN_IN
        other = signed_in(active, fake, create(active, 'p22-gone', remote(client_id='p22-gone-client', client_secret={'secret': CLIENT_SECRET})))
        assert fake.live() in vault(keyring, other) and vault(keyring, other, 'oauth:client_secret') == CLIENT_SECRET
        assert active.delete(f"{SERVERS}/{other['id']}", params={'expected_version': get(active, other)['version']}).status_code == 204
        assert not [key for key in keyring._values if any(f"mcp:{other['id']}:" in part for part in key)], keyring._values

def test_changing_the_url_or_client_id_signs_out_and_other_edits_do_not(start, fake, keyring):
    """§2: editing the name, description or other config keeps the sign-in; a new url or client_id clears tokens and registration."""
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-edit', remote()))
        item = patch(active, item, description='p22 edited', config=remote(headers={'X-Workspace': 'p22'}))
        assert item['oauth']['signed_in'] is True and fake.live() in vault(keyring, item)
        item = patch(active, item, config=remote(url=MCP2_URL))
        assert item['oauth'] == {'signed_in': False, 'pending': False, 'client': None} and vault(keyring, item) is None, item
        given = signed_in(active, fake, create(active, 'p22-edit-id', remote(client_id='p22-a', client_secret={'secret': CLIENT_SECRET})))
        given = patch(active, given, config=remote(client_id='p22-b', client_secret={'stored': True}))
        assert given['oauth'] == {'signed_in': False, 'pending': False, 'client': 'provided'} and vault(keyring, given) is None, given

def test_tokens_codes_and_the_client_secret_appear_only_in_the_keyring(start, fake, keyring, data_dir):
    """§6 sentinels: after sign-ins (provided secret and registration), a refresh, a refused refresh, an Agent call, a backup and a sign
    out, no access or refresh token, code, code_verifier or client_secret is in any response, log, database file or backup member, while
    the keyring holds them under mcp:<id>:oauth:session and mcp:<id>:oauth:client_secret."""
    fake.expires_in = 1
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-sweep', remote(client_id='p22-sweep-client', client_secret={'secret': CLIENT_SECRET})))
        other = signed_in(active, fake, create(active, 'p22-sweep-dcr', remote()))
        fake.wait_expiry()
        ok(run_test(active, item))  # refreshed
        assert fake.grants('refresh_token') and fake.live() in vault(keyring, item) and vault(keyring, item, 'oauth:client_secret') == CLIENT_SECRET
        fake.token = 'refuse'
        error(run_test(active, other), 502, 'oauth_sign_in_required')
        fake.token = 'ok'
        assert Gateway(active, 'p22-agent').call(gateway(get(active, item))) == (False, NOTES)
        backup = take_backup(active).content
        assert active.delete(f"{SERVERS}/{item['id']}/oauth", params={'expected_version': get(active, item)['version']}).status_code == 204
    secrets = {CLIENT_SECRET, *fake.minted}
    files = [path for path in data_dir.rglob('*') if path.is_file()]
    archives = [backup, *(path.read_bytes() for path in files if path.suffix == '.zip')]
    blobs = [path.read_bytes() for path in files] + [bundle.read(name) for data in archives for bundle in [zipfile.ZipFile(io.BytesIO(data))]
                                                     for name in bundle.namelist()]
    texts = fake.seen + [blob.decode('latin-1') for blob in blobs]
    assert [t for t in fake.seen if 'authorization_url' in t] and [t for t in fake.seen if 'Signed in to p22-sweep.' in t]  # responses were seen
    assert len(secrets) > 8 and not [(secret, n) for secret in secrets for n, text in enumerate(texts) if secret in text]

def test_each_sign_in_step_is_logged_as_mcp_oauth(start, fake, data_dir):
    """§6: the log records mcp_oauth events with the server id and the step (start / callback / refresh / sign_out)."""
    fake.expires_in = 1
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-log', remote()))
        fake.wait_expiry()
        ok(run_test(active, item))
        assert fake.grants('refresh_token')
        assert active.delete(f"{SERVERS}/{item['id']}/oauth", params={'expected_version': get(active, item)['version']}).status_code == 204
    records = [json.loads(line) for path in (data_dir / 'logs').rglob('*') if path.is_file() for line in path.read_text().splitlines()
               if line.startswith('{') and '"mcp_oauth"' in line]
    values = {value for record in records for value in record.values() if isinstance(value, str)}
    assert item['id'] in values and {'start', 'callback', 'refresh', 'sign_out'} <= values, records


def test_secret_headers_named_like_the_oauth_entries_keep_their_own_values(start, fake, keyring):
    """P22 review (round 1, finding 1): header secrets named oauth or CLIENT_SECRET next to an OAuth sign-in keep their own Keychain
    entries and are sent as given; the tokens and the client secret reach the MCP server only as Authorization: Bearer."""
    with start() as active:
        item = signed_in(active, fake, create(active, 'p22-header-names', remote(
            headers={'oauth': {'secret': 'P22-HEADER-A'}, 'CLIENT_SECRET': {'secret': 'P22-HEADER-B'}},
            client_id='p22-header-client', client_secret={'secret': CLIENT_SECRET})))
        assert vault(keyring, item, 'oauth') == 'P22-HEADER-A' and vault(keyring, item, 'CLIENT_SECRET') == 'P22-HEADER-B'
        assert vault(keyring, item, 'oauth:client_secret') == CLIENT_SECRET and fake.live() in vault(keyring, item)
        sent = [call['headers'] for call in fake.calls()]
        assert sent and all(headers.get('oauth') == 'P22-HEADER-A' and headers.get('client_secret') == 'P22-HEADER-B' for headers in sent)
        assert not any(marker in json.dumps(sent) for marker in ('P22-REFRESH-SENTINEL', CLIENT_SECRET))
