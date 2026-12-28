import asyncio
import os
import unittest
from unittest.mock import patch

from pydantic import AnyUrl

from cse_mcp import http_server


class TestProvider(unittest.TestCase):
    def setUp(self):
        self.provider = http_server.InMemoryOAuthProvider()
        env = {
            "CSE_MCP_OAUTH_CLIENT_ID": "test-client",
            "CSE_MCP_OAUTH_CLIENT_SECRET": "test-secret-for-unit-test",
        }
        with patch.dict(os.environ, env, clear=False):
            http_server._preregister_client(self.provider)
        self.client = asyncio.run(self.provider.get_client("test-client"))

    def test_wildcard_redirect_accepted_and_evil_rejected(self):
        ok = self.client.validate_redirect_uri(
            AnyUrl("https://oauth-redirect.googleusercontent.com/r/gemini-abc")
        )
        self.assertIn("oauth-redirect.googleusercontent.com", str(ok))
        with self.assertRaises(Exception):
            self.client.validate_redirect_uri(AnyUrl("https://evil.example.com/callback"))

    def test_authorize_exchange_refresh_flow(self):
        async def go():
            redirect = await self.provider.authorize(
                self.client,
                http_server.AuthorizationParams(
                    state="st1",
                    scopes=["mcp"],
                    code_challenge="challenge-value",
                    redirect_uri=AnyUrl("https://oauth-redirect.googleusercontent.com/r/abc"),
                    redirect_uri_provided_explicitly=True,
                    resource=None,
                ),
            )
            self.assertIn("code=", redirect)
            self.assertIn("state=st1", redirect)
            code = redirect.split("code=")[1].split("&")[0]
            code_obj = await self.provider.load_authorization_code(self.client, code)
            self.assertIsNotNone(code_obj)
            tokens = await self.provider.exchange_authorization_code(self.client, code_obj)
            self.assertTrue(tokens.access_token)
            self.assertTrue(tokens.refresh_token)
            # code is one-time use
            self.assertIsNone(await self.provider.load_authorization_code(self.client, code))
            access = await self.provider.load_access_token(tokens.access_token)
            self.assertIsNotNone(access)
            refreshed = await self.provider.exchange_refresh_token(
                self.client,
                await self.provider.load_refresh_token(self.client, tokens.refresh_token),
                ["mcp"],
            )
            # same refresh token value retained (no forced re-link)
            self.assertEqual(refreshed.refresh_token, tokens.refresh_token)
            await self.provider.revoke_token(access)
            self.assertIsNone(await self.provider.load_access_token(tokens.access_token))

        asyncio.run(go())


class TestHttpApp(unittest.TestCase):
    def test_health_metadata_and_unauthenticated_blocked(self):
        from starlette.testclient import TestClient

        env = {
            "CSE_MCP_PUBLIC_URL": "http://127.0.0.1:8765",
            "CSE_MCP_PORT": "8765",
            "CSE_MCP_OAUTH_CLIENT_ID": "test-client",
            "CSE_MCP_OAUTH_CLIENT_SECRET": "test-secret-for-unit-test",
        }
        with patch.dict(os.environ, env, clear=False):
            app, config = http_server.build_http_app()
            self.assertEqual(config["auth_mode"], "oauth")
            with TestClient(app) as client:
                r = client.get("/health")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["tools"], 13)

                r = client.get("/.well-known/oauth-authorization-server")
                self.assertEqual(r.status_code, 200)
                meta = r.json()
                self.assertIn("registration_endpoint", meta)
                self.assertIn("token_endpoint", meta)
                self.assertIn("authorization_endpoint", meta)

                r = client.get("/.well-known/oauth-protected-resource")
                self.assertEqual(r.status_code, 200)

                r = client.post(
                    "/mcp",
                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                )
                self.assertEqual(r.status_code, 401)


if __name__ == "__main__":
    unittest.main()
