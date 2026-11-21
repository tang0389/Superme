"""P22: OAuth sign-in for remote MCP servers (MCP authorization 2026-07-28, through the SDK's OAuthClientProvider).

Sign-in runs one in-process flow per server: the SDK discovers the authorization server and registers a client (or
uses the client ID the user gave), Superme hands the authorization URL to the UI, and GET /oauth/callback hands the
browser's code back. Tokens, registration and the discovered metadata live only in the keyring under
`mcp:<id>:oauth:session` (a name no header or variable can have: it contains ':'); ordinary sessions use them without a browser and refresh when they expire.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx2
from mcp.client.auth import OAuthClientProvider
from mcp.client.auth.exceptions import OAuthFlowError, OAuthRegistrationError
from mcp.client.auth.utils import extract_field_from_www_auth
from mcp.shared.auth import (AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata,
                             OAuthToken, ProtectedResourceMetadata)
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from mcp_types import LATEST_PROTOCOL_VERSION

from .errors import HubError

PENDING_SECONDS, START_SECONDS, EXCHANGE_SECONDS = 600.0, 30.0, 30.0
SECRET_NAME = "oauth:client_secret"  # keyring name of a pre-registered client secret, mcp:<id>:oauth:client_secret


def sign_in_required() -> HubError:
    return HubError("oauth_sign_in_required", "Sign in to this MCP server again in Superme.", 502)


def oauth_key(resource_id: str) -> str:
    return f"mcp:{resource_id}:oauth:session"


class KeyringStorage:
    """The SDK's TokenStorage over one keyring entry (JSON): tokens with their expiry, the registered client and the
    metadata discovered at sign-in, so a restarted Superme refreshes against the right token endpoint."""

    def __init__(self, credentials, resource_id: str, redirect_uri: str | None, provided: OAuthClientInformationFull | None,
                 fresh: bool = False):
        self.credentials, self.key, self.redirect_uri, self.provided, self.fresh = credentials, oauth_key(resource_id), redirect_uri, provided, fresh

    def read(self) -> dict:
        raw = self.credentials.secret(self.key) if self.credentials else None
        try:
            value = json.loads(raw) if raw else {}
        except ValueError:
            value = {}
        return value if isinstance(value, dict) else {}

    def _update(self, **changes) -> None:
        if self.credentials is None:
            raise HubError("credential_store_unavailable", "Credential store did not keep the secret.", 500)
        self.credentials.write_secret(self.key, json.dumps({**self.read(), **changes}))

    async def get_tokens(self) -> OAuthToken | None:
        if self.fresh:  # a new sign-in starts without the old tokens
            return None
        tokens = (await asyncio.to_thread(self.read)).get("tokens")
        return OAuthToken.model_validate(tokens) if isinstance(tokens, dict) else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        expires = time.time() + tokens.expires_in if tokens.expires_in else None
        await asyncio.to_thread(self._update, tokens=tokens.model_dump(mode="json", exclude_none=True), expires_at=expires)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        if self.provided is not None:
            return self.provided
        stored = await asyncio.to_thread(self.read)
        if not isinstance(stored.get("client"), dict):
            return None
        if self.redirect_uri is not None and stored.get("redirect_uri") != self.redirect_uri:
            return None  # a new sign-in on another Superme port registers again
        return OAuthClientInformationFull.model_validate(stored["client"])

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        if self.provided is None:
            await asyncio.to_thread(self._update, client=client_info.model_dump(mode="json", exclude_none=True),
                                    redirect_uri=self.redirect_uri)


class Provider(OAuthClientProvider):
    """Sessions without a browser: send the stored token, refresh it when it expires (or once on a 401), and report
    sign_in_required when the authorization server refuses; a refresh the network loses keeps the tokens."""

    def __init__(self, server_url: str, storage: KeyringStorage, on_signed_out=None, on_refresh=None, **handlers):
        super().__init__(server_url, OAuthClientMetadata(
            client_name="Superme", redirect_uris=[storage.redirect_uri or "http://127.0.0.1/oauth/callback"],
            grant_types=["authorization_code", "refresh_token"], response_types=["code"],
            token_endpoint_auth_method="none" if storage.provided is None else storage.provided.token_endpoint_auth_method),
            storage, **handlers)
        self.interactive = bool(handlers)
        self.on_signed_out, self.on_refresh = on_signed_out, on_refresh

    async def _initialize(self) -> None:
        await super()._initialize()
        stored = await asyncio.to_thread(self.context.storage.read)
        try:
            if isinstance(stored.get("metadata"), dict):
                self.context.oauth_metadata = OAuthMetadata.model_validate(stored["metadata"])
            if isinstance(stored.get("resource"), dict):
                self.context.protected_resource_metadata = ProtectedResourceMetadata.model_validate(stored["resource"])
        except ValueError:
            pass
        self.context.auth_server_url = stored.get("auth_server") if isinstance(stored.get("auth_server"), str) else None
        if self.context.current_tokens is not None and isinstance(stored.get("expires_at"), (int, float)):
            self.context.token_expiry_time = float(stored["expires_at"])

    async def _signed_out(self):
        self.context.clear_tokens()  # the next request must not send the old token either
        await asyncio.to_thread(self.context.storage._update, tokens=None, expires_at=None)
        if self.on_signed_out:
            self.on_signed_out()
        if self.on_refresh:
            await self.on_refresh("oauth_sign_in_required")
        return sign_in_required()

    async def _refresh(self):
        """One refresh exchange as an auth-flow step; new tokens are stored, a refusal signs the server out."""
        response = yield await self._refresh_token()
        if response.status_code >= 500 or response.status_code == 429:
            raise HubError("upstream_failed", "MCP connection or operation failed.", 502)  # keep the tokens
        if not await self._handle_refresh_response(response):
            raise await self._signed_out()
        if self.on_refresh:
            await self.on_refresh("refreshed")

    def _token(self) -> str | None:
        return self.context.current_tokens.access_token if self.context.current_tokens else None

    async def _auth_flow(self, request: httpx2.Request):
        if self.interactive:
            flow = super()._auth_flow(request)
            try:
                outgoing = await flow.__anext__()
                while True:
                    outgoing = await flow.asend((yield outgoing))
            except StopAsyncIteration:
                return
            finally:
                await flow.aclose()
        # The lock covers only the token decision and a refresh, so parallel requests share one refresh but never
        # wait for each other's responses.
        async with self.context.lock:
            if not self._initialized:
                await self._initialize()
            self.context.protocol_version = request.headers.get(MCP_PROTOCOL_VERSION_HEADER)
            if not self.context.is_token_valid() and self.context.can_refresh_token():
                step = self._refresh()
                await _drive(step, (yield await step.__anext__()))
            if not self.context.is_token_valid():
                raise await self._signed_out()
            used = self._token()
        self._add_auth_header(request)
        response = yield request
        if response.status_code == 401:
            async with self.context.lock:
                if self._token() == used and self.context.can_refresh_token():  # nobody refreshed meanwhile
                    step = self._refresh()
                    await _drive(step, (yield await step.__anext__()))
                if self._token() in (None, used):
                    raise await self._signed_out()
            self._add_auth_header(request)
            response = yield request
        scope = response.status_code == 403 and extract_field_from_www_auth(response, "error") == "insufficient_scope"
        if response.status_code == 401 or scope:
            raise await self._signed_out()


async def _drive(step, response) -> None:
    try:
        await step.asend(response)
    except StopAsyncIteration:
        pass


def provided_client(config: dict, secret: str | None, redirect_uri: str) -> OAuthClientInformationFull | None:
    client_id = (config.get("auth") or {}).get("client_id")
    if not client_id:
        return None
    return OAuthClientInformationFull(client_id=client_id, client_secret=secret, redirect_uris=[redirect_uri],
                                      token_endpoint_auth_method="client_secret_post" if secret else "none",
                                      grant_types=["authorization_code", "refresh_token"], response_types=["code"])


class SignIns:
    """At most one pending sign-in per server, found again by the state it sent to the authorization server."""

    def __init__(self):
        self.pending: dict[str, dict] = {}

    def by_state(self, state: str) -> dict | None:
        now = time.monotonic()
        return next((item for item in self.pending.values() if item["state"] == state and item["deadline"] > now), None)

    def cancel(self, resource_id: str) -> bool:
        item = self.pending.pop(resource_id, None)
        if item is None:
            return False
        item["task"].cancel()
        return True

    async def start(self, resource_id: str, provider_for, client_factory, server_url: str, headers: dict | None = None) -> str:
        """Run discovery and registration; return the authorization URL once the SDK asks for the browser."""
        self.cancel(resource_id)
        url_ready: asyncio.Future = asyncio.get_running_loop().create_future()
        code_ready: asyncio.Future = asyncio.get_running_loop().create_future()
        entry = {"state": None, "deadline": time.monotonic() + PENDING_SECONDS, "code": code_ready}

        async def redirect(authorization_url: str) -> None:
            parts = urlsplit(authorization_url)
            if parts.scheme != "https" or not parts.hostname:
                raise HubError("oauth_metadata_invalid", "The authorization server's sign-in address is not secure.", 502)
            entry["state"] = (parse_qs(parts.query).get("state") or [None])[0]
            if not url_ready.done():
                url_ready.set_result(authorization_url)

        async def callback() -> AuthorizationCodeResult:
            try:
                async with asyncio.timeout(PENDING_SECONDS):
                    return await code_ready
            except TimeoutError:
                raise HubError("oauth_expired", "This sign-in link has expired.", 410) from None

        provider = provider_for(redirect, callback)
        probe = httpx2.Request("POST", server_url, headers={**(headers or {}),  # the server's own headers, as on every request
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            MCP_PROTOCOL_VERSION_HEADER: LATEST_PROTOCOL_VERSION}, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": LATEST_PROTOCOL_VERSION, "capabilities": {},
                "clientInfo": {"name": "superme-upstream", "version": "1"}}})

        async def run():
            async with client_factory(auth=provider) as client:
                response = await client.send(probe, stream=True)
                await response.aclose()
            if not provider.context.current_tokens or response.status_code in {401, 403}:
                raise HubError("oauth_discovery_failed", "The MCP server did not complete the sign-in.", 502)
            context = provider.context
            await asyncio.to_thread(provider.context.storage._update, **{
                "metadata": context.oauth_metadata.model_dump(mode="json", exclude_none=True) if context.oauth_metadata else None,
                "resource": context.protected_resource_metadata.model_dump(mode="json", exclude_none=True)
                if context.protected_resource_metadata else None, "auth_server": context.auth_server_url})
            return provider

        task = asyncio.create_task(run())
        entry["task"] = task
        self.pending[resource_id] = entry
        task.add_done_callback(lambda _: self.pending.pop(resource_id, None) if self.pending.get(resource_id) is entry else None)
        try:
            async with asyncio.timeout(START_SECONDS):
                await asyncio.wait({url_ready, task}, return_when=asyncio.FIRST_COMPLETED)
        except TimeoutError:
            self.cancel(resource_id)
            raise HubError("oauth_discovery_failed", "The authorization server did not answer.", 502) from None
        if url_ready.done():
            return url_ready.result()
        self.cancel(resource_id)
        exc = task.exception()
        if isinstance(exc, HubError):
            raise exc
        metadata = provider.context.oauth_metadata
        if isinstance(exc, OAuthRegistrationError) and metadata is not None and metadata.registration_endpoint is None:
            raise HubError("oauth_client_required", "This server needs a client ID. Add one under Advanced.", 422)
        raise HubError("oauth_discovery_failed", "The MCP server's sign-in could not be prepared.", 502)


def safe_error(value: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "", value or "")[:64] or "unknown"


__all__ = ["KeyringStorage", "OAuthFlowError", "Provider", "SECRET_NAME", "SignIns", "oauth_key", "provided_client",
           "safe_error", "sign_in_required"]
