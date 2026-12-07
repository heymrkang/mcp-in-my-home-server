"""Exercise path-scoped discovery and browser OAuth through the real MCP ASGI app."""
import base64
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, patch

import httpx

from homemcp import server
from homemcp.auth_store import AuthStore, digest, password_hash
from homemcp.broker_client import TUNNEL_BROKER_SOCKET
from homemcp.config import Config, PolicyError, TUNNEL_SOURCE, TUNNEL_WORKSPACE, load_config
from homemcp.oauth import OAuth
from homemcp.windows_bridge import ACTIONS


class PublicPrefixTests(unittest.TestCase):
    def test_legacy_root_routes(self):
        config = Config("https://mcp.example.invalid", (), ())
        oauth = OAuth(config, None)
        self.assertEqual(config.resource, config.origin + "/mcp")
        self.assertEqual(config.issuer, config.origin + "/")
        self.assertIn("/.well-known/oauth-authorization-server", {route.path for route in oauth.routes()})
        self.assertEqual(oauth.cookie_name, "__Host-home-mcp-auth")
        self.assertEqual(oauth.cookie_path, "/")

    def test_prefix_cannot_inject_routes_or_expand_storage_access(self):
        example = Path(__file__).resolve().parents[1] / "config/config.example.json"
        data = dict(json.loads(example.read_text()), public_prefix="/home-mcp", workspace=TUNNEL_WORKSPACE,
                    source_checkout=TUNNEL_SOURCE, read_only_paths=[])
        with patch("homemcp.config.admin_file", return_value=json.dumps(data)):
            self.assertEqual(load_config().mcp_path, "/home-mcp")
        for change in [{"public_prefix": "//host"}, {"public_prefix": "/../mcp"}, {"public_prefix": "/a?x"},
                       {"read_only_paths": ["/etc/hostname"]}, {"workspace": "/mnt/storage/dev"}]:
            with self.subTest(change=change), patch("homemcp.config.admin_file",
                                                    return_value=json.dumps({**data, **change})):
                with self.assertRaises(PolicyError):
                    load_config()


class TunnelRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.origin = "https://mcp.example.invalid"
        config = Config(self.origin, ("https://chatgpt.com/connector_platform_oauth_redirect",), (),
                        public_prefix="/home-mcp")
        self.resource = config.resource
        self.owner = {"client_id": "home-fixture1234567890", "password_hash": password_hash("fixture"),
                      "client_secret_hash": digest("fixture-client-secret")}
        data = Path(self.enterContext(TemporaryDirectory()))
        self.store = AuthStore(str(data / "tunnel-oauth.sqlite3"), config, self.owner)
        self.addCleanup(self.store.db.close)
        self.broker = AsyncMock(return_value={"ok": True, "root": True, "stdout": "0\n"})
        with (patch.dict(server.os.environ, HOME_MCP_TUNNEL_MODE="ssd"),
              patch.object(server, "load_config", return_value=config),
              patch.object(server.os, "geteuid", return_value=1234),
              patch.object(server.pwd, "getpwnam") as identity,
              patch.object(server, "read_owner", return_value=self.owner),
              patch.object(server, "broker_call", self.broker),
              patch("homemcp.tunnel_runtime.DATA", data),
              patch("homemcp.tunnel_runtime.RotatingFileHandler"),
              patch.object(server, "AuthStore", return_value=self.store)):
            identity.return_value.pw_uid = 1234
            app, _ = server.create_app()
        self.gateway = app.app
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=self.origin))

    async def test_challenge_and_discovery(self):
        challenge = await self.client.post("/home-mcp", json={})
        self.assertEqual(challenge.status_code, 401)
        metadata_url = self.origin + "/.well-known/oauth-protected-resource/home-mcp"
        self.assertIn(f'resource_metadata="{metadata_url}"', challenge.headers["www-authenticate"])
        metadata = (await self.client.get(metadata_url)).json()
        self.assertEqual(metadata["resource"], self.resource)
        self.assertEqual(metadata["authorization_servers"], [self.resource])
        oauth = (await self.client.get("/.well-known/oauth-authorization-server/home-mcp")).json()
        self.assertEqual(oauth["issuer"], self.resource)
        self.assertEqual(oauth["authorization_endpoint"], self.resource + "/oauth/authorize")
        self.assertEqual(oauth["token_endpoint"], self.resource + "/oauth/token")
        self.assertEqual(oauth["revocation_endpoint"], self.resource + "/oauth/revoke")
        self.assertEqual((await self.client.get("/home-mcp/health")).status_code, 200)
        for path in ["/mcp", "/home-mcp/", "/oauth/authorize", "/.well-known/oauth-authorization-server",
                     "/maker-mcp", "/pixelfx-mcp", "/.well-known/oauth-protected-resource/maker-mcp"]:
            self.assertEqual((await self.client.get(path)).status_code, 404, path)
        request = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
                   "params": {"name": "host_run", "arguments": {"command": "id -u"}}}
        async with self.gateway.router.lifespan_context(self.gateway):
            result = await self.client.post("/home-mcp", json=request,
                                            headers={"Accept": "application/json, text/event-stream"})
        self.assertEqual(result.status_code, 401)
        self.broker.assert_not_awaited()

    async def test_windows_agent_routes_are_scoped_and_hdd_optional(self):
        for name in ("poll", "result"):
            suffix = "/windows-agent/v1/" + name
            self.assertEqual((await self.client.post(suffix, json={})).status_code, 404)
            with patch("homemcp.windows_bridge.verify_mount", side_effect=PolicyError("STORAGE_NOT_MOUNTED")):
                response = await self.client.post("/home-mcp" + suffix, json={"body": "x" * 20000})
            self.assertEqual(response.status_code, 503 if name == "result" else 413)
        self.assertEqual((await self.client.get("/home-mcp/health")).status_code, 200)

    async def test_owner_consent_and_token(self):
        verifier = "v" * 64
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        redirect = self.store.config.redirects[0]
        query = {"client_id": self.owner["client_id"], "redirect_uri": redirect, "response_type": "code",
                 "resource": self.resource, "code_challenge": challenge, "code_challenge_method": "S256",
                 "state": "fixture-state"}
        consent = await self.client.get("/home-mcp/oauth/authorize", params=query)
        self.assertEqual(consent.status_code, 200)
        self.assertIn("호스트 root 명령", consent.text)
        self.assertIn('action="/home-mcp/oauth/decision"', consent.text)
        self.assertIn("Path=/home-mcp/oauth", consent.headers["set-cookie"])
        form = dict(re.findall(r'type="hidden" name="(flow|csrf)" value="([^"]+)"', consent.text))
        form.update(password="fixture", decision="allow")
        result = await self.client.post("/home-mcp/oauth/decision", data=form, headers={"Origin": self.origin})
        self.assertEqual(result.status_code, 303)
        location = result.headers["location"]
        self.assertEqual(location.split("?")[0], redirect)
        callback = parse_qs(urlsplit(location).query)
        self.assertEqual(callback["iss"], [self.resource])
        token = await self.client.post("/home-mcp/oauth/token", data={
            "grant_type": "authorization_code", "code_verifier": verifier, "resource": self.resource,
            "code": callback["code"][0], "redirect_uri": redirect, "client_id": self.owner["client_id"],
            "client_secret": "fixture-client-secret"})
        self.assertEqual(token.status_code, 200)
        bearer = token.json()["access_token"]
        self.assertEqual(self.store.access(bearer)["resource"], self.resource)
        headers = {"Authorization": "Bearer " + bearer, "Accept": "application/json, text/event-stream"}
        async with self.gateway.router.lifespan_context(self.gateway):
            tools = await self.client.post("/home-mcp", headers=headers,
                json={"jsonrpc": "2.0", "method": "tools/list", "id": 1})
            host = await self.client.post("/home-mcp", headers=headers,
                json={"jsonrpc": "2.0", "method": "tools/call", "id": 2,
                      "params": {"name": "host_run", "arguments": {"command": "id -u"}}})
        self.assertEqual(tools.status_code, 200)
        self.assertEqual({item["name"] for item in tools.json()["result"]["tools"]},
                         {"host_status", "workspace_status", "files_list", "files_read", "files_image",
                          "files_write", "files_mkdir", "host_run", "windows_devices",
                          "windows_request_status"} | ACTIONS)
        self.assertEqual(host.status_code, 200)
        self.assertEqual(host.json()["result"]["structuredContent"]["stdout"], "0\n")
        self.broker.assert_awaited_once_with("host_run", {"command": "id -u", "cwd": "/", "timeout_seconds": 60},
                                            socket_path=TUNNEL_BROKER_SOCKET)
