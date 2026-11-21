"""P22 fixtures (contract §2-§6): P10's sandbox, data_dir, MemoryKeyring and Gateway (the real /mcp route, no TCP) around the in-process
app, create_app(..., require_token=False, enable_new_clients=True), always entered as a TestClient. Fake is one httpx2 MockTransport
handler playing a remote Streamable HTTP MCP server (JSON replies; 401 with WWW-Authenticate resource_metadata when the Bearer is missing
or stale) and its authorization server (RFC 9728 metadata only at the URL the 401 names, RFC 8414 metadata for an issuer with a path,
RFC 7591 registration, a token endpoint with code + PKCE and rotating refresh grants). Every upstream request reaches it through the
supervisor's seam superme.core.mcp_manager._http_client; the browser step is simulated: the AS approves the authorization_url and the
test calls GET /oauth/callback. Protocol simulation only: hosts are .invalid, never the network or the Keychain."""
from __future__ import annotations

import base64
import hashlib
import inspect
import json
import time
from urllib.parse import parse_qsl, unquote, urlsplit

import anyio
import httpx2
import pytest

from p9.conftest import take_backup  # noqa: F401
from p10.conftest import BASE, Gateway, data_dir, inside, keyring, sandbox  # noqa: F401

SERVERS = '/api/v1/mcp/servers'
MCP_URL, MCP2_URL = 'https://mcp.p22.invalid/mcp', 'https://mcp.p22.invalid/v2/mcp'
PRM_URL = 'https://mcp.p22.invalid/meta/p22-resource'  # non-default: only a client that reads the 401 header finds it
ISSUER, AS = 'https://auth.p22.invalid/tenant', 'auth.p22.invalid'
TOOL, NOTES = 'list_meetings', 'p22 meeting notes'
ICON = 'data:image/png;base64,iVBORw0KGgo='  # P9: a server's own icon, so no favicon lookup leaves the process
CLIENT_SECRET = 'P22-CLIENT-SECRET-SENTINEL-5c2e'
MARKERS = ('P22-ACCESS-SENTINEL', 'P22-REFRESH-SENTINEL', 'P22-CODE-SENTINEL', CLIENT_SECRET)
SIGN_IN = 'Sign in to this MCP server again in Superme.'  # §4
EXPIRED = 'This sign-in link has expired. Start again in Superme.'  # §3

def reply(status=200, body=None, **headers):
    return httpx2.Response(status, json=body, headers=headers) if body is not None else httpx2.Response(status, headers=headers)

class Fake:
    """Knobs: register (advertise registration_endpoint), scheme (of authorization_endpoint), discovery (False: no metadata at all),
    issuer (what the AS metadata claims), expires_in (code-grant tokens), token ('ok' | 'refuse': invalid_grant | 'down': ConnectError),
    mcp ('ok' | '403': insufficient_scope | '401': every token refused)."""
    def __init__(self):
        self.register, self.scheme, self.discovery, self.issuer = True, 'https', True, ISSUER
        self.expires_in, self.token, self.mcp = 3600, 'ok', 'ok'
        self.requests, self.seen, self.minted, self.codes = [], [], [], {}
        self.access, self.refreshes, self.expires_at, self.count = {}, {}, 0.0, 0

    def mint(self, kind):
        self.count += 1
        value = f'P22-{kind}-SENTINEL-{self.count:03d}'
        self.minted.append(value)
        return value

    def approve(self, query):
        """The browser step: the AS accepts the authorization request -> the code it redirects back with."""
        code = self.mint('CODE')
        self.codes[code] = query
        return code

    def pair(self, expires_in):
        access, refresh = self.mint('ACCESS'), self.mint('REFRESH')
        self.access[access], self.refreshes[refresh], self.expires_at = time.time() + expires_in, access, time.time() + expires_in
        return reply(200, {'access_token': access, 'token_type': 'Bearer', 'expires_in': expires_in, 'refresh_token': refresh})

    def __call__(self, request):
        text = request.content.decode()
        body = dict(parse_qsl(text)) if 'form-urlencoded' in request.headers.get('content-type', '') else json.loads(text or 'null')
        self.requests.append({'host': request.url.host, 'path': request.url.path, 'auth': request.headers.get('authorization'), 'body': body,
                              'headers': dict(request.headers),
                              'url': str(request.url), 'at': time.time()})
        if request.url.host == AS:
            return self.authorization_server(request, body)
        if request.url.host == 'mcp.p22.invalid' and request.url.path == '/meta/p22-resource' and self.discovery:
            return reply(200, {'resource': MCP_URL, 'authorization_servers': [ISSUER], 'bearer_methods_supported': ['header']})
        if request.url.host == 'mcp.p22.invalid' and request.url.path.endswith('/mcp'):
            return self.server(request, body)
        return reply(404, {'error': 'not_found'})

    def authorization_server(self, request, body):
        path = request.url.path
        if path in ('/.well-known/oauth-authorization-server/tenant', '/.well-known/openid-configuration/tenant',
                    '/tenant/.well-known/openid-configuration') and self.discovery:
            return reply(200, {'issuer': self.issuer, 'authorization_endpoint': f'{self.scheme}://{AS}/tenant/authorize',
                               'token_endpoint': f'https://{AS}/tenant/token', 'response_types_supported': ['code'],
                               'grant_types_supported': ['authorization_code', 'refresh_token'], 'code_challenge_methods_supported': ['S256'],
                               'token_endpoint_auth_methods_supported': ['none', 'client_secret_post', 'client_secret_basic'],
                               'authorization_response_iss_parameter_supported': True,
                               **({'registration_endpoint': f'https://{AS}/tenant/register'} if self.register else {})})
        if path == '/tenant/register' and self.register:
            return reply(201, {**body, 'client_id': f'p22-registered-{self.count:03d}', 'client_id_issued_at': int(time.time())})
        if path == '/tenant/token':
            return self.token_endpoint(request, body)
        return reply(404, {'error': 'not_found'})

    async def token_endpoint(self, request, body):
        if self.token == 'down':
            raise httpx2.ConnectError('authorization server unreachable', request=request)
        refused = reply(400, {'error': 'invalid_grant'})
        if body.get('grant_type') == 'refresh_token':
            await anyio.sleep(.3)  # concurrent callers overlap here
            if self.token == 'refuse' or body.get('refresh_token') not in self.refreshes:
                return refused
            self.access.pop(self.refreshes.pop(body['refresh_token']), None)  # rotation: the old pair stops working
            return self.pair(3600)
        query = self.codes.pop(body.get('code'), None)
        verifier = body.get('code_verifier') or ''
        self.minted.append(verifier) if verifier else None
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        if self.token != 'ok' or not query or query.get('code_challenge') != challenge or body.get('redirect_uri') != query['redirect_uri']:
            return refused
        return self.pair(self.expires_in)

    def server(self, request, body):
        if request.method != 'POST':
            return reply(405 if request.method == 'GET' else 200)
        token = (request.headers.get('authorization') or '').removeprefix('Bearer ')
        if self.mcp == '403' and token in self.access:
            return reply(403, {'error': 'insufficient_scope'}, **{'www-authenticate': f'Bearer error="insufficient_scope", scope="meetings:write", resource_metadata="{PRM_URL}"'})
        if self.mcp == '401' or self.access.get(token, 0) < time.time():
            return reply(401, {'error': 'invalid_token'}, **{'www-authenticate': f'Bearer error="invalid_token", resource_metadata="{PRM_URL}"'})
        if not isinstance(body, dict) or 'id' not in body:
            return reply(202)
        results = {'initialize': {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': {'name': 'p22-remote', 'version': '1.0', 'icons': [{'src': ICON}]}},
                   'tools/list': {'tools': [{'name': TOOL, 'description': 'List the meetings of the signed-in account.', 'inputSchema': {'type': 'object', 'properties': {}}}]},
                   'tools/call': {'content': [{'type': 'text', 'text': NOTES}], 'isError': False}, 'ping': {}}
        message = ({'result': results[body['method']]} if body['method'] in results else {'error': {'code': -32601, 'message': 'Method not found'}})
        return reply(200, {'jsonrpc': '2.0', 'id': body['id'], **message}, **{'mcp-session-id': 'p22-session'})

    def grants(self, kind):
        return [r['body'] for r in self.requests if r['path'] == '/tenant/token' and r['body'].get('grant_type') == kind]

    def calls(self, since=0.0):  # MCP requests to the resource server
        return [r for r in self.requests if r['path'].endswith('/mcp') and r['at'] >= since]

    def live(self):
        return [value for value in self.minted if value.startswith('P22-ACCESS')][-1]

    def wait_expiry(self):
        time.sleep(max(0.0, self.expires_at - time.time()) + .5)

    def saw(self, response):  # TestClient response hook: every body Superme returned
        response.read()
        self.seen.append(response.text)

@pytest.fixture
def fake():
    return Fake()

@pytest.fixture
def start(data_dir, keyring, fake, monkeypatch):
    """start(**create_app kwargs) -> an unentered TestClient; the seam answers from `fake`, anything else upstream gets 404."""
    from fastapi.testclient import TestClient
    from superme.app import create_app
    import superme.core.mcp_manager as manager
    accepted = set(inspect.signature(httpx2.AsyncClient.__init__).parameters) - {'self', 'transport', 'mounts', 'proxy', 'trust_env'}
    monkeypatch.setattr(manager, '_http_client', lambda **kw: httpx2.AsyncClient(
        transport=httpx2.MockTransport(fake), trust_env=False, **{k: v for k, v in kw.items() if k in accepted}))
    def build(**kwargs):
        app = create_app(data_dir=inside(data_dir), keyring=keyring, transport=httpx2.MockTransport(lambda r: httpx2.Response(404)),
                         **{'require_token': False, 'enable_new_clients': True, **kwargs})
        client = TestClient(app, base_url=BASE, raise_server_exceptions=False)
        client.event_hooks = {'request': [], 'response': [fake.saw]}
        return client
    return build

def clean(text):
    assert not any(marker in text for marker in MARKERS), text
    return text

def ok(response, status=200):
    assert response.status_code == status, response.text
    clean(response.text)
    return response.json() if response.content else None

def error(response, status, code=None):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {'error'} and set(body['error']) == {'code', 'message', 'request_id'}, body
    assert code is None or body['error']['code'] == code, body
    clean(response.text)
    return body['error']

def page(response, status):
    """§3 the callback pages: text/plain, no script, no parameter echoed -> the text."""
    assert response.status_code == status, response.text
    assert response.headers['content-type'].startswith('text/plain') and '<script' not in response.text.lower(), response.headers
    return clean(response.text).strip()

def remote(headers=None, url=MCP_URL, **auth):
    config = {'transport': 'streamable-http', 'url': url, 'auth': {'type': 'oauth', **auth}}
    return {**config, 'headers': headers} if headers else config

def create(active, name, config):
    return ok(active.post(SERVERS, json={'name': name, 'config': config}), 201)

def get(active, item):
    return ok(active.get(f"{SERVERS}/{item['id']}"))

def patch(active, item, **changes):
    return ok(active.patch(f"{SERVERS}/{item['id']}", json={'expected_version': get(active, item)['version'], **changes}))

def run_test(active, item):
    return active.post(f"{SERVERS}/{item['id']}/test", json={'expected_version': get(active, item)['version']})

def begin(active, item):
    """§3 POST .../oauth/start -> (authorization_url, its query)."""
    value = ok(active.post(f"{SERVERS}/{item['id']}/oauth/start", json={'expected_version': get(active, item)['version']}))
    assert set(value) == {'authorization_url'}, value
    return value['authorization_url'], dict(parse_qsl(urlsplit(value['authorization_url']).query))

def back(active, fake, query, **params):
    """The browser comes back to the redirect_uri: approved with a fresh code unless params say otherwise."""
    params = params or {'code': fake.approve(query), 'state': query['state'], 'iss': ISSUER}
    return active.get(urlsplit(query['redirect_uri']).path, params=params)

def settled(active, item, timeout=15.0):
    """Poll until the sign-in finished and its automatic test ran (§3)."""
    deadline = time.monotonic() + timeout
    while True:
        value = get(active, item)
        if value['oauth']['signed_in'] and not value['oauth']['pending'] and value['tested'] and (not item['tested'] or value['last_test_at'] != item['last_test_at']):
            return value
        assert time.monotonic() < deadline, value
        time.sleep(.05)

def signed_in(active, fake, item):
    _, query = begin(active, item)
    assert page(back(active, fake, query), 200) == f"Signed in to {item['name']}. You can close this tab."
    return settled(active, item)

def vault(keyring, item, name='oauth:session'):
    """§6 the Keychain value under mcp:<id>:<name>, or None."""
    found = [value for key, value in keyring._values.items() if f"mcp:{item['id']}:{name}" in key]
    assert len(found) <= 1, found
    return found[0] if found else None

def gateway(item):
    [name] = [tool['gateway_name'] for tool in item['tools'] if tool['name'] == TOOL]
    return name

def basic_secret(header):
    return unquote(base64.b64decode(header.removeprefix('Basic ')).decode().split(':', 1)[1]) if (header or '').startswith('Basic ') else None
