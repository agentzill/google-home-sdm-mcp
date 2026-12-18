"""Local MCP server wrapping the Google Smart Device Management (SDM) API."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# Load .env next to this script without overriding variables passed via MCP config.
ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=False)

SDM_API_BASE = "https://smartdevicemanagement.googleapis.com/v1"
OAUTH_TOKEN_URL = "https://www.googleapis.com/oauth2/v4/token"
REQUIRED_ENV_VARS = (
    "SDM_PROJECT_ID",
    "SDM_CLIENT_ID",
    "SDM_CLIENT_SECRET",
    "SDM_REFRESH_TOKEN",
)
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_.=-]+$")

mcp = MCPServer("google-home-sdm")


class SDMConfigError(ToolError):
    """Raised when required Google SDM credentials are missing."""


class SDMClient:
    """Minimal async client for Google's Smart Device Management API."""

    def __init__(self) -> None:
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    def _get_config(self) -> dict[str, str]:
        # Re-read .env if newly added/updated after startup (without overriding explicit env vars).
        if ENV_PATH.exists():
            load_dotenv(dotenv_path=ENV_PATH, override=False)

        values = {key: os.getenv(key, "").strip() for key in REQUIRED_ENV_VARS}
        missing = [key for key, value in values.items() if not value]
        if missing:
            raise SDMConfigError(
                f"Missing required Google SDM environment variable(s): {', '.join(missing)}. "
                f"Set them in {ENV_PATH} or in your MCP server env configuration."
            )
        return values

    async def _get_access_token(self, cfg: dict[str, str], force_refresh: bool = False) -> str:
        now = time.monotonic()
        if not force_refresh and self._access_token and now < self._token_expires_at:
            return self._access_token

        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                OAUTH_TOKEN_URL,
                data={
                    "client_id": cfg["SDM_CLIENT_ID"],
                    "client_secret": cfg["SDM_CLIENT_SECRET"],
                    "refresh_token": cfg["SDM_REFRESH_TOKEN"],
                    "grant_type": "refresh_token",
                },
            )

        if response.status_code != 200:
            raise ToolError(
                f"Failed to refresh Google OAuth access token (HTTP {response.status_code}): "
                f"{response.text}"
            )

        payload = response.json()
        token = payload.get("access_token")
        if not token:
            keys = sorted(payload.keys()) if isinstance(payload, dict) else []
            raise ToolError(
                f"OAuth token response did not include access_token (keys present: {keys})."
            )

        expires_in = int(payload.get("expires_in", 3600))
        self._access_token = token
        self._token_expires_at = now + max(expires_in - 60, 30)
        return token

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = self._get_config()
        url = f"{SDM_API_BASE}/{path.lstrip('/')}"

        for attempt in range(2):
            token = await self._get_access_token(cfg, force_refresh=(attempt == 1))
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.request(
                    method,
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    json=json_body,
                )

            if response.status_code == 401 and attempt == 0:
                continue

            if response.status_code >= 400:
                raise ToolError(
                    f"Google SDM API error (HTTP {response.status_code}) on {method} {path}: "
                    f"{response.text}"
                )

            return response.json() if response.content else {}

        raise ToolError("Google SDM API request failed after token refresh.")

    def normalize_device_path(self, device_id: str) -> str:
        cfg = self._get_config()
        project_id = cfg["SDM_PROJECT_ID"]
        cleaned = device_id.strip().lstrip("/")
        prefix = f"enterprises/{project_id}/devices/"

        if cleaned.startswith("enterprises/"):
            if not cleaned.startswith(prefix):
                raise ToolError(
                    "Invalid device resource path: must match the configured SDM_PROJECT_ID."
                )
            short_id = cleaned[len(prefix) :]
        else:
            short_id = cleaned

        if not short_id or ".." in short_id or not _DEVICE_ID_RE.match(short_id):
            raise ToolError(f"Invalid device_id format: {device_id!r}")

        return f"{prefix}{short_id}"

    def project_prefix(self) -> str:
        cfg = self._get_config()
        return f"enterprises/{cfg['SDM_PROJECT_ID']}"


sdm = SDMClient()


def _format_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True)


@mcp.tool()
async def list_devices() -> str:
    """List all Google Home / Nest devices accessible via the Smart Device Management API."""
    data = await sdm.request("GET", f"{sdm.project_prefix()}/devices")
    devices = data.get("devices", [])
    summary = [
        {
            "device_id": d.get("name", "").split("/")[-1],
            "name": d.get("name"),
            "type": d.get("type"),
            "custom_name": d.get("traits", {})
            .get("sdm.devices.traits.Info", {})
            .get("customName"),
            "parent_relations": d.get("parentRelations", []),
            "traits": d.get("traits", {}),
        }
        for d in devices
    ]
    return _format_json({"count": len(summary), "devices": summary})


@mcp.tool()
async def get_device_state(device_id: str) -> str:
    """Get the current state and traits for a specific Google Home / Nest device.

    Args:
        device_id: Either the short device ID or the full resource name
            (enterprises/{project_id}/devices/{device_id}).
    """
    path = sdm.normalize_device_path(device_id)
    device = await sdm.request("GET", path)
    return _format_json(device)


@mcp.tool()
async def send_command(
    device_id: str,
    command: str,
    params: dict[str, Any] | None = None,
) -> str:
    """Execute a Google Smart Device Management command on a device.

    Args:
        device_id: Either the short device ID or the full resource name.
        command: Full SDM command name, for example:
            - "sdm.devices.commands.ThermostatMode.SetMode" with {"mode": "HEAT"|"COOL"|"HEATCOOL"|"OFF"}
            - "sdm.devices.commands.ThermostatTemperatureSetpoint.SetHeat" with {"heatCelsius": 21.0}
            - "sdm.devices.commands.ThermostatTemperatureSetpoint.SetCool" with {"coolCelsius": 24.0}
            - "sdm.devices.commands.ThermostatTemperatureSetpoint.SetRange" with {"heatCelsius": 20.0, "coolCelsius": 24.0}
            - "sdm.devices.commands.ThermostatEco.SetMode" with {"mode": "MANUAL_ECO"|"OFF"}
            - "sdm.devices.commands.Fan.SetTimer" with {"timerMode": "ON"|"OFF", "duration": "900s"}
        params: Optional dictionary of command parameters.
    """
    path = f"{sdm.normalize_device_path(device_id)}:executeCommand"
    body: dict[str, Any] = {"command": command, "params": params or {}}
    result = await sdm.request("POST", path, json_body=body)
    return _format_json({"status": "ok", "device": device_id, "command": command, "result": result})


@mcp.tool()
async def list_structures() -> str:
    """List all Google Home structures (homes) accessible in the SDM project."""
    data = await sdm.request("GET", f"{sdm.project_prefix()}/structures")
    return _format_json(data)


if __name__ == "__main__":
    mcp.run(transport="stdio")
