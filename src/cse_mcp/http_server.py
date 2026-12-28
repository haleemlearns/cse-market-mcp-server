"""HTTP (Streamable HTTP) transport + OAuth for the CSE MCP Server.

Why this module exists
----------------------
The original server only spoke *stdio* — a client (Claude Desktop,
Cursor, Gemini CLI) spawns it as a local subprocess. That cannot work
for the Gemini *web/app* : Google's cloud servers cannot spawn a
subprocess on your PC. They connect to an HTTPS URL instead
(Gemini → Settings → Connected Apps → Add a custom app → MCP URL)
and expect an OAuth sign-in flow (discovery + Dynamic Client
Registration, or a manual Client ID / Secret entered in that form).

This module wraps the existing low-level MCP ``app`` (tools are
unchanged) in a Streamable HTTP starlette app with:

* ``POST/GET/DELETE /mcp``        — the MCP endpoint (Bearer-protected)
* ``GET  /.well-known/oauth-protected-resource``
* ``GET  /.well-known/oauth-authorization-server``  (+ openid-configuration alias)
* ``GET  /authorize``             — personal single-user auto-approve
* ``POST /token``                 — authorization_code (PKCE) + refresh_token
* ``POST /register``              — Dynamic Client Registration (RFC 7591)
* ``POST /revoke``                — token revocation
* ``GET  /health``                — {"status": "ok", ...} (no auth)

Design / security notes (personal read-only server):
* Tools are read-only market-data lookups; there are no write tools.
* ``authorize`` auto-approves because there is exactly one user (you).
  The access *token* still requires the client secret + PKCE verifier.
* Dynamic Client Registration can be turned OFF
  (``CSE_MCP_ENABLE_DCR=false``) — then register one client yourself
  with ``CSE_MCP_OAUTH_CLIENT_ID`` / ``CSE_MCP_OAUTH_CLIENT_SECRET``
  and type those into Gemini's "Client ID / Client secret" fields.
  If the env vars are unset, a client is generated and printed once
  in the startup log.
* All state is in-memory: restarting the server invalidates tokens
  and Gemini must be re-linked. Persistence is out of scope for this
  free/personal deployment tier.
* ``CSE_MCP_AUTH=none`` disables OAuth entirely — for LOCAL tests and
  trusted tunnels only. Never use it on a public URL.

Environment variables (see README "Gemini Web / HTTP deployment"):
    CSE_MCP_PUBLIC_URL          e.g. https://abc.trycloudflare.com (no
                                trailing slash/path). Used as OAuth
                                issuer + resource URL. Falls back to
                                http://<host>:<port>.
    CSE_MCP_HOST                bind host (default 0.0.0.0)
    PORT or CSE_MCP_PORT        bind port (default 8000) — hosting
                                panels (Botkeep etc.) inject PORT.
    CSE_MCP_AUTH                "oauth" (default) | "none"
    CSE_MCP_ENABLE_DCR          "true" (default) | "false"
    CSE_MCP_OAUTH_CLIENT_ID     pre-registered client (optional)
    CSE_MCP_OAUTH_CLIENT_SECRET pre-registered client secret (optional)
"""

import os
import secrets
import time
from urllib.parse import urlparse

from pydantic import AnyHttpUrl
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.applications import Starlette

from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import (
    BearerAuthBackend,
    RequireAuthMiddleware,
)
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    ProviderTokenVerifier,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes, cors_middleware
from mcp.server.auth.handlers.metadata import ProtectedResourceMetadataHandler
from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthToken,
    ProtectedResourceMetadata,
)

from cse_mcp.server import app as mcp_app

ACCESS_TOKEN_TTL = 3600          # 1 hour (refresh tokens keep Gemini linked)
AUTH_CODE_TTL = 600              # 10 minutes
REFRESH_TOKEN_TTL = 60 * 60 * 24 * 30  # 30 days

class _WildcardRedirectClient(OAuthClientInformationFull):
    """Pre-registered client whose redirect_uri check supports ``*``
    patterns (e.g. Gemini's https://oauth-redirect.googleusercontent.com/r/*).

    The SDK's default ``validate_redirect_uri`` is exact-match only,
    which rejects Gemini's per-account redirect URLs. Dynamic-client
    -registered clients don't need this (they register exact URIs);
    this class is only used for the manually pre-registered client.
    """

    def validate_redirect_uri(self, redirect_uri):
        if redirect_uri is not None:
            import fnmatch

            for pattern in self.redirect_uris or []:
                if fnmatch.fnmatch(str(redirect_uri), str(pattern)):
                    return redirect_uri
            from mcp.shared.auth import InvalidRedirectUriError

            raise InvalidRedirectUriError(
                f"Redirect URI '{redirect_uri}' not registered for client"
            )
        return super().validate_redirect_uri(redirect_uri)


GEMINI_REDIRECT_PATTERNS = [
    "https://oauth-redirect.googleusercontent.com/r/*",
    "https://oauth-redirect.googleusercontent.com/a/*",
    "https://oauth-redirect-sandbox.googleusercontent.com/r/*",
    "https://oauth-redirect-sandbox.googleusercontent.com/a/*",
    "https://oauth-redirect-test.googleusercontent.com/r/*",
    "https://oauth-redirect-test.googleusercontent.com/a/*",
    # NOTE: wildcard ports ("http://127.0.0.1:*") are rejected by pydantic
    # URL validation, so local clients register an exact redirect_uri
    # via DCR instead (e.g. http://127.0.0.1:8765/callback).
]


def _env_bool(name, default=True):
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


class InMemoryOAuthProvider(OAuthAuthorizationServerProvider):
    """Minimal single-user OAuth provider (protocol from mcp SDK)."""

    def __init__(self):
        self.clients = {}   # client_id -> OAuthClientInformationFull
        self.codes = {}     # code -> AuthorizationCode
        self.access_tokens = {}   # token -> AccessToken
        self.refresh_tokens = {}  # token -> RefreshToken

    # -- clients ------------------------------------------------------
    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self.clients[client_info.client_id] = client_info

    async def get_client(self, client_id: str):
        return self.clients.get(client_id)

    # -- authorize ----------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        code = secrets.token_urlsafe(32)
        self.codes[code] = AuthorizationCode(
            code=code,
            client_id=client.client_id,
            scopes=params.scopes or [],
            expires_at=int(time.time()) + AUTH_CODE_TTL,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
        )
        # params.redirect_uri is a pydantic AnyUrl in this SDK version;
        # construct_redirect_uri expects a plain string.
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(self, client, authorization_code: str):
        code_obj = self.codes.get(authorization_code)
        if code_obj is None or code_obj.client_id != client.client_id:
            return None
        if code_obj.expires_at < time.time():
            self.codes.pop(authorization_code, None)
            return None
        return code_obj

    # -- tokens -------------------------------------------------------
    def _issue_tokens(self, client_id, scopes, resource=None, refresh_value=None):
        access_value = secrets.token_urlsafe(32)
        self.access_tokens[access_value] = AccessToken(
            token=access_value,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(time.time()) + ACCESS_TOKEN_TTL,
            resource=resource,
        )
        refresh_value = refresh_value or secrets.token_urlsafe(32)
        self.refresh_tokens[refresh_value] = RefreshToken(
            token=refresh_value,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(time.time()) + REFRESH_TOKEN_TTL,
        )
        return OAuthToken(
            access_token=access_value,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL,
            scope=" ".join(scopes) if scopes else None,
            refresh_token=refresh_value,
        )

    async def exchange_authorization_code(self, client, authorization_code) -> OAuthToken:
        self.codes.pop(authorization_code.code, None)  # one-time use
        return self._issue_tokens(
            client.client_id,
            list(authorization_code.scopes or []),
            resource=authorization_code.resource,
        )

    async def load_refresh_token(self, client, refresh_token: str):
        stored = self.refresh_tokens.get(refresh_token)
        if stored is None or stored.client_id != client.client_id:
            return None
        if stored.expires_at < time.time():
            self.refresh_tokens.pop(refresh_token, None)
            return None
        return stored

    async def exchange_refresh_token(self, client, refresh_token, scopes) -> OAuthToken:
        # Keep the SAME refresh token value (extend expiry) so Gemini
        # does not need re-linking; only the access token rotates.
        self.refresh_tokens.pop(refresh_token.token, None)
        return self._issue_tokens(
            client.client_id,
            list(scopes) if scopes else list(refresh_token.scopes or []),
            refresh_value=refresh_token.token,
        )

    async def load_access_token(self, token: str):
        stored = self.access_tokens.get(token)
        if stored is None:
            return None
        if stored.expires_at < time.time():
            self.access_tokens.pop(token, None)
            return None
        return stored

    async def revoke_token(self, token) -> None:
        value = getattr(token, "token", None)
        if value:
            self.access_tokens.pop(value, None)
            self.refresh_tokens.pop(value, None)


def _preregister_client(provider: InMemoryOAuthProvider) -> None:
    client_id = os.environ.get("CSE_MCP_OAUTH_CLIENT_ID")
    client_secret = os.environ.get("CSE_MCP_OAUTH_CLIENT_SECRET")
    generated = False
    if not client_id:
        client_id = "cse-market-" + secrets.token_urlsafe(9)
        generated = True
    if not client_secret:
        client_secret = secrets.token_urlsafe(32)
        generated = True
    provider.clients[client_id] = _WildcardRedirectClient(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uris=GEMINI_REDIRECT_PATTERNS,
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        scope="mcp",
        token_endpoint_auth_method="client_secret_post",
    )
    if generated:
        print("=" * 64, flush=True)
        print("CSE MCP pre-registered OAuth client (save this!):", flush=True)
        print(f"  CSE_MCP_OAUTH_CLIENT_ID={client_id}", flush=True)
        print(f"  CSE_MCP_OAUTH_CLIENT_SECRET={client_secret}", flush=True)
        print("  -> Gemini primary flow: leave Client ID/Secret BLANK (auto-register).", flush=True)
        print("  -> Manual fallback fields (if Gemini asks): paste the two values above.", flush=True)
        print("=" * 64, flush=True)


def _security_settings(public_url: str):
    host = urlparse(public_url).hostname or ""
    allowed_hosts = ["127.0.0.1:*", "localhost:*", "*"]
    if host:
        allowed_hosts = [f"{host}:*", host, *allowed_hosts]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=["*"],
    )


async def _health(_request: Request):
    return JSONResponse(
        {
            "status": "ok",
            "service": "cse-market-mcp",
            "transport": "streamable-http",
            "tools": 12,
        }
    )


def build_http_app():
    """Build the Starlette app. Returns (starlette_app, config_dict)."""
    host = os.environ.get("CSE_MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT") or os.environ.get("CSE_MCP_PORT") or 8000)
    public_url = (
        os.environ.get("CSE_MCP_PUBLIC_URL")
        or f"http://127.0.0.1:{port}"
    ).rstrip("/")
    auth_mode = os.environ.get("CSE_MCP_AUTH", "oauth").strip().lower()

    session_manager = StreamableHTTPSessionManager(
        app=mcp_app,
        event_store=None,
        json_response=True,     # stateless JSON responses: simplest, tunnel-friendly
        stateless=True,
        security_settings=_security_settings(public_url),
    )

    # Local ASGI wrapper (same pattern as FastMCP.streamable_http_app)
    class _StreamableHTTPASGIApp:
        def __init__(self, manager):
            self.manager = manager

        async def __call__(self, scope, receive, send):
            await self.manager.handle_request(scope, receive, send)

    routes = [Route("/health", endpoint=_health, methods=["GET"])]
    middleware = []

    if auth_mode == "none":
        print("WARNING: CSE_MCP_AUTH=none — HTTP endpoint is UNAUTHENTICATED. "
              "Local/trusted use only!", flush=True)
        routes.append(Route("/mcp", endpoint=_StreamableHTTPASGIApp(session_manager)))
    else:
        provider = InMemoryOAuthProvider()
        _preregister_client(provider)
        token_verifier = ProviderTokenVerifier(provider)
        issuer_url = AnyHttpUrl(public_url)
        auth_settings = AuthSettings(
            issuer_url=issuer_url,
            resource_server_url=issuer_url,
            required_scopes=[],
            client_registration_options=ClientRegistrationOptions(
                enabled=_env_bool("CSE_MCP_ENABLE_DCR", True),
                valid_scopes=["mcp"],
                default_scopes=["mcp"],
            ),
            revocation_options=RevocationOptions(enabled=True),
        )
        auth_routes = create_auth_routes(
            provider=provider,
            issuer_url=issuer_url,
            service_documentation_url=None,
            client_registration_options=auth_settings.client_registration_options,
            revocation_options=auth_settings.revocation_options,
        )
        routes.extend(auth_routes)

        resource_metadata = ProtectedResourceMetadata(
            resource=issuer_url,
            authorization_servers=[issuer_url],
            scopes_supported=["mcp"],
        )
        routes.append(
            Route(
                "/.well-known/oauth-protected-resource",
                endpoint=cors_middleware(
                    ProtectedResourceMetadataHandler(resource_metadata).handle,
                    ["GET", "OPTIONS"],
                ),
                methods=["GET", "OPTIONS"],
            )
        )
        routes.append(
            Route(
                "/mcp",
                endpoint=RequireAuthMiddleware(
                    _StreamableHTTPASGIApp(session_manager),
                    required_scopes=[],
                    resource_metadata_url=AnyHttpUrl(
                        public_url + "/.well-known/oauth-protected-resource"
                    ),
                ),
            )
        )
        middleware = [
            Middleware(AuthenticationMiddleware, backend=BearerAuthBackend(token_verifier)),
            Middleware(AuthContextMiddleware),
        ]

    starlette_app = Starlette(
        debug=False,
        routes=routes,
        middleware=middleware,
        lifespan=lambda _app: session_manager.run(),
    )
    config = {
        "host": host,
        "port": port,
        "public_url": public_url,
        "auth_mode": auth_mode,
    }
    return starlette_app, config


def run_http():
    import uvicorn

    starlette_app, config = build_http_app()
    print(f"CSE MCP HTTP server on http://{config['host']}:{config['port']}/mcp", flush=True)
    print(f"Public URL (issuer): {config['public_url']}   Auth: {config['auth_mode']}", flush=True)
    uvicorn.run(starlette_app, host=config["host"], port=config["port"], log_level="info")
