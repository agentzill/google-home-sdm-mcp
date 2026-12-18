"""Hermetic unit and stdio protocol tests for the Google Home SDM MCP server."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402


TEST_ENV = {
    "SDM_PROJECT_ID": "proj-1234",
    "SDM_CLIENT_ID": "client-id",
    "SDM_CLIENT_SECRET": "client-secret",
    "SDM_REFRESH_TOKEN": "refresh-token",
}


def _mock_response(status_code: int, payload: dict | None = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text or (json.dumps(payload) if payload is not None else "")
    resp.content = resp.text.encode() if resp.text else b""
    resp.json.return_value = payload if payload is not None else {}
    return resp


class SDMClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.client = server.SDMClient()

    def test_missing_env_raises_config_tool_error(self) -> None:
        with patch.dict(os.environ, {}, clear=True), patch.object(
            server, "ENV_PATH", ROOT / ".nonexistent.env"
        ):
            with self.assertRaises(server.SDMConfigError) as ctx:
                self.client._get_config()
            self.assertIsInstance(ctx.exception, ToolError)
            for key in server.REQUIRED_ENV_VARS:
                self.assertIn(key, str(ctx.exception))

    def test_normalize_device_path_accepts_short_and_full_names(self) -> None:
        with patch.dict(os.environ, TEST_ENV, clear=True):
            self.assertEqual(
                self.client.normalize_device_path("dev-abc"),
                "enterprises/proj-1234/devices/dev-abc",
            )
            self.assertEqual(
                self.client.normalize_device_path("enterprises/proj-1234/devices/dev-abc"),
                "enterprises/proj-1234/devices/dev-abc",
            )

    def test_normalize_device_path_rejects_traversal_and_cross_project(self) -> None:
        with patch.dict(os.environ, TEST_ENV, clear=True):
            for bad in (
                "",
                "../structures",
                "dev-abc?foo=bar",
                "dev-abc/extra",
                "enterprises/other-proj/devices/dev-abc",
            ):
                with self.assertRaises(ToolError):
                    self.client.normalize_device_path(bad)

    async def test_token_caching_and_401_retry(self) -> None:
        token_calls = [
            _mock_response(200, {"access_token": "tok-1", "expires_in": 3600}),
            _mock_response(200, {"access_token": "tok-2", "expires_in": 3600}),
        ]
        api_calls = [
            _mock_response(401, {"error": {"message": "expired"}}),
            _mock_response(200, {"devices": []}),
        ]

        mock_http = AsyncMock()
        mock_http.post.side_effect = token_calls
        mock_http.request.side_effect = api_calls

        cm = AsyncMock()
        cm.__aenter__.return_value = mock_http
        cm.__aexit__.return_value = False

        with patch.dict(os.environ, TEST_ENV, clear=True), patch(
            "server.httpx.AsyncClient", return_value=cm
        ):
            result = await self.client.request("GET", "enterprises/proj-1234/devices")

        self.assertEqual(result, {"devices": []})
        self.assertEqual(mock_http.post.call_count, 2)
        self.assertEqual(mock_http.request.call_count, 2)
        # Second attempt should use the refreshed token.
        _, second_kwargs = mock_http.request.call_args_list[1]
        self.assertEqual(second_kwargs["headers"]["Authorization"], "Bearer tok-2")


class StdioProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_initialize_and_tool_discovery(self) -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(ROOT / "server.py")],
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools = await session.list_tools()

        self.assertEqual(init.server_info.name, "google-home-sdm")
        tool_names = {t.name for t in tools.tools}
        self.assertEqual(
            tool_names,
            {"list_devices", "get_device_state", "send_command", "list_structures"},
        )


if __name__ == "__main__":
    unittest.main()
