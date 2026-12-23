"""Configuration and sign-in (start, the browser's return to /oauth/callback, the automatic test), protocol simulation."""
from __future__ import annotations

import json
import re

from .conftest import (CLIENT_SECRET, EXPIRED, ISSUER, MCP_URL, NOTES, SERVERS, TOOL, Gateway, back, basic_secret, begin, create, error,
                       gateway, get, ok, page, remote, settled, signed_in, vault)

def test_oauth_config_is_validated_and_the_dto_shows_no_secret(start, keyring):
    """Stdio with auth, auth beside an Authorization header and a client_id outside 1-200 are validation errors; the DTO's oauth;
    client_secret is stored like a header secret; an mcpServers import does not take auth. start on a server without OAuth is 409."""
    with start() as active:
        for config in ({'transport': 'stdio', 'command': 'python', 'auth': {'type': 'oauth'}}, remote(headers={'Authorization': 'Bearer p22'}),
                       remote(client_id=''), remote(client_id='c' * 201)):
            error(active.post(SERVERS, json={'name': 'p22-bad', 'config': config}), 422, 'validation_error')
        plain = create(active, 'p22-plain', {'transport': 'streamable-http', 'url': MCP_URL})
        assert plain['oauth'] is None
        error(active.post(f"{SERVERS}/{plain['id']}/oauth/start", json={'expected_version': plain['version']}), 409)
        assert create(active, 'p22-bare', remote())['oauth'] == {'signed_in': False, 'pending': False, 'client': None}
        given = create(active, 'p22-given', remote(client_id='c' * 200, client_secret={'secret': CLIENT_SECRET}))
        assert given['oauth'] == {'signed_in': False, 'pending': False, 'client': 'provided'}
        assert given['config']['auth'] == {'type': 'oauth', 'client_id': 'c' * 200, 'client_secret': {'stored': True}}, given
        assert vault(keyring, given, 'oauth:client_secret') == CLIENT_SECRET
        document = {'mcpServers': {'p22-imported': {'type': 'http', 'url': MCP_URL, 'auth': {'type': 'oauth'}}}}
        error(active.post('/api/v1/mcp/import', json={'document': document}), 422, 'validation_error')  # adapted: refused like any unknown key
        assert 'p22-imported' not in active.get(SERVERS).text

def test_sign_in_registers_a_native_public_client_then_tests_and_serves_the_tool(start, fake, keyring):
    """Start with dynamic registration -> https authorization_url (PKCE S256, resource, loopback redirect_uri), pending; the callback
    exchanges the code, keeps the tokens in the keyring and runs the test; every MCP request then carries the Bearer; an Agent calls."""
    with start() as active:
        item = create(active, 'Acme', remote())
        url, query = begin(active, item)
        [registration] = [r['body'] for r in fake.requests if r['path'] == '/tenant/register']
        assert registration['application_type'] == 'native' and registration['token_endpoint_auth_method'] == 'none', registration
        assert re.fullmatch(r'http://127\.0\.0\.1:\d+/oauth/callback', query['redirect_uri']) and registration['redirect_uris'] == [query['redirect_uri']]
        assert url.startswith('https://auth.p22.invalid/tenant/authorize?') and query['client_id'].startswith('p22-registered-')
        assert (query['response_type'], query['code_challenge_method'], query['resource']) == ('code', 'S256', MCP_URL), query
        shown = get(active, item)
        assert (shown['oauth']['signed_in'], shown['oauth']['pending']) == (False, True), shown  # adapted: client is null until the callback
        assert query['state'] not in json.dumps(shown) and query['code_challenge'] not in json.dumps(shown)
        assert page(back(active, fake, query), 200) == 'Signed in to Acme. You can close this tab.'
        item = settled(active, item)
        assert item['oauth'] == {'signed_in': True, 'pending': False, 'client': 'registered'} and item['last_error'] is None, item
        assert item['status'] == 'ready' and item['enabled'] and [tool['name'] for tool in item['tools']] == [TOOL], item
        [exchange] = fake.grants('authorization_code')
        assert (exchange['resource'], exchange['client_id']) == (MCP_URL, query['client_id']), exchange
        token = fake.live()
        assert token in vault(keyring, item) and [r for r in fake.calls() if r['auth'] == f'Bearer {token}'], fake.calls()
        signed = fake.calls()[-1]['at']
        assert Gateway(active, 'p22-agent').call(gateway(item)) == (False, NOTES)
        assert {r['auth'] for r in fake.calls(signed)} == {f'Bearer {token}'} and not [r for r in fake.calls() if 'SENTINEL' in r['url']]

def test_a_provided_client_id_is_used_without_registration(start, fake, keyring):
    """A client ID from Advanced is used as is (no registration); its secret authenticates the code exchange; the secret's key."""
    with start() as active:
        item = create(active, 'p22-provided', remote(client_id='p22-provided-client', client_secret={'secret': CLIENT_SECRET}))
        _, query = begin(active, item)
        assert query['client_id'] == 'p22-provided-client' and not [r for r in fake.requests if r['path'] == '/tenant/register']
        assert get(active, item)['oauth'] == {'signed_in': False, 'pending': True, 'client': 'provided'}
        assert page(back(active, fake, query), 200) == 'Signed in to p22-provided. You can close this tab.'
        item = settled(active, item)
        assert item['oauth'] == {'signed_in': True, 'pending': False, 'client': 'provided'} and [t['name'] for t in item['tools']] == [TOOL]
        [exchange] = [r for r in fake.requests if r['path'] == '/tenant/token']
        assert CLIENT_SECRET in (exchange['body'].get('client_secret'), basic_secret(exchange['auth'])), exchange
        assert vault(keyring, item, 'oauth:client_secret') == CLIENT_SECRET and fake.live() in vault(keyring, item)

def test_start_reports_a_missing_client_an_insecure_endpoint_and_failed_discovery(start, fake, keyring):
    """No client ID and no registration_endpoint -> 422 oauth_client_required; a non-https authorization endpoint -> 502
    oauth_metadata_invalid; no metadata, or metadata naming another issuer -> 502; nothing pending, no token kept."""
    with start() as active:
        item = create(active, 'p22-start', remote())
        path = f"{SERVERS}/{item['id']}/oauth/start"
        fake.register = False
        failed = error(active.post(path, json={'expected_version': get(active, item)['version']}), 422, 'oauth_client_required')
        assert failed['message'] == 'This server needs a client ID. Add one under Advanced.'
        fake.register, fake.scheme = True, 'http'
        error(active.post(path, json={'expected_version': get(active, item)['version']}), 502, 'oauth_metadata_invalid')
        fake.scheme, fake.discovery = 'https', False
        error(active.post(path, json={'expected_version': get(active, item)['version']}), 502, 'oauth_discovery_failed')
        fake.discovery, fake.issuer = True, 'https://other.p22.invalid/tenant'
        assert error(active.post(path, json={'expected_version': get(active, item)['version']}), 502)['code'] in {'oauth_discovery_failed', 'oauth_metadata_invalid'}
        assert get(active, item)['oauth']['signed_in'] is False and get(active, item)['oauth']['pending'] is False
        assert vault(keyring, item) is None or 'SENTINEL' not in vault(keyring, item)

def test_unknown_states_and_provider_errors_sign_nobody_in(start, fake, keyring):
    """The callback: an unknown, replaced, used or cancelled state -> 400 expired page, nothing changed; the AS's error -> 400 page with
    the error cut to [A-Za-z0-9_.-]{,64}, written to last_error; a failed exchange -> 502 page; the callback needs no access token
    but a loopback Host."""
    with start() as active:
        item = create(active, 'p22-callback', remote())
        _, first = begin(active, item)
        _, second = begin(active, item)  # a second start replaces the first
        before, kept = get(active, item), dict(keyring._values)
        for params in ({'state': 'p22-unknown-state', 'code': 'P22-CODE-SENTINEL-x'}, {'state': first['state'], 'code': fake.approve(first), 'iss': ISSUER}):
            assert page(back(active, fake, first, **params), 400) == EXPIRED
        assert get(active, item) == before and keyring._values == kept and not fake.grants('authorization_code')
        refused = back(active, fake, second, state=second['state'], error='access_denied<script>alert(1)</script>', error_description='P22 description', iss=ISSUER)
        text = page(refused, 400)
        assert re.fullmatch(r'Sign-in failed: access_denied[A-Za-z0-9_.-]{0,51}', text) and 'description' not in text, text
        after = get(active, item)
        assert after['oauth'] == {**before['oauth'], 'pending': False} and text.split(': ', 1)[1] in after['last_error']['message'], after
        assert (after['tested'], after['tools'], after['enabled']) == (before['tested'], before['tools'], before['enabled'])
        assert keyring._values == kept and not fake.grants('authorization_code')
        assert page(back(active, fake, second, state=second['state'], code=fake.approve(second), iss=ISSUER), 400) == EXPIRED  # used once
        _, third = begin(active, item)
        fake.token = 'refuse'
        assert page(back(active, fake, third), 502) == 'Sign-in failed. Try again in Superme.'
        assert get(active, item)['oauth']['signed_in'] is False and get(active, item)['last_error'], get(active, item)
        fake.token = 'ok'
        _, fourth = begin(active, item)
        assert active.delete(f"{SERVERS}/{item['id']}/oauth/pending").status_code == 204
        assert get(active, item)['oauth']['pending'] is False and page(back(active, fake, fourth), 400) == EXPIRED
    with start(require_token=True) as guarded:
        assert page(guarded.get('/oauth/callback', params={'state': 'p22-unknown-state', 'code': 'x'}), 400) == EXPIRED
        assert guarded.get(SERVERS).status_code == 401
        error(guarded.get('/oauth/callback', params={'state': 'p22-unknown-state'}, headers={'Host': 'evil.p22.invalid'}), 400)  # loopback Host only


def test_the_browser_comes_back_to_the_address_superme_listens_on(start):
    with start() as active:
        item = create(active, 'Acme', remote())
        app = active.app
        app.state.listen_port_override = 9123
        app.state.runtime.settings = app.state.runtime.settings.model_copy(update={'host': '::1'})
        assert begin(active, item)[1]['redirect_uri'] == 'http://[::1]:9123/oauth/callback'
