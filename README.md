# google-home-sdm-mcp

Minimal local [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server wrapping the Google Smart Device Management (SDM) API over stdio transport.

## Architecture

- **Transport:** `stdio` via `mcp` v2 (`MCPServer`).
- **Auth:** OAuth 2.0 refresh-token exchange against `https://www.googleapis.com/oauth2/v4/token` with in-memory access-token caching (60s expiry margin) and automatic single-retry refresh on HTTP `401`.
- **Configuration:** Lazy-loaded from `.env` adjacent to `server.py` (`override=False`), so host-injected MCP `env` variables take precedence and credential edits apply without restarting the server.
- **Error Handling:** Missing credentials and upstream HTTP errors are surfaced via MCP `ToolError` rather than terminating the server process.

## Exposed Tools

| Tool | Description |
| :--- | :--- |
| `list_devices` | Lists all authorized SDM devices with short IDs, types, custom names, parent relations, and traits. |
| `get_device_state` | Fetches full state/traits for a device (accepts short `device_id` or full `enterprises/{project_id}/devices/{device_id}` path). |
| `send_command` | Executes an SDM command (`:executeCommand`) with an optional `params` object. |
| `list_structures` | Lists authorized Google Home structures in the Device Access project. |

### Common `send_command` Payloads

- **Thermostat mode:** `sdm.devices.commands.ThermostatMode.SetMode` with `{"mode": "HEAT" | "COOL" | "HEATCOOL" | "OFF"}`
- **Heat setpoint:** `sdm.devices.commands.ThermostatTemperatureSetpoint.SetHeat` with `{"heatCelsius": 21.0}`
- **Cool setpoint:** `sdm.devices.commands.ThermostatTemperatureSetpoint.SetCool` with `{"coolCelsius": 24.0}`
- **Eco mode:** `sdm.devices.commands.ThermostatEco.SetMode` with `{"mode": "MANUAL_ECO" | "OFF"}`
- **Fan timer:** `sdm.devices.commands.Fan.SetTimer` with `{"timerMode": "ON" | "OFF", "duration": "900s"}`

## Setup

### 1. Install Dependencies

```bash
uv venv .venv
uv pip install --python .venv/bin/python mcp httpx python-dotenv
```

### 2. Configure Google SDM Credentials

1. Register at the [Device Access Console](https://console.nest.google.com/device-access/) (one-time $5 fee).
2. In [Google Cloud Console](https://console.cloud.google.com/), enable **Smart Device Management API**, configure the OAuth consent screen, and create an **OAuth 2.0 Web application** client with redirect URI `https://www.google.com`.
3. Create a Device Access project linked to your OAuth Client ID and copy the generated Project ID.
4. Authorize your devices at:
   ```text
   https://nestservices.google.com/partnerconnections/<PROJECT_ID>/auth?redirect_uri=https://www.google.com&access_type=offline&prompt=consent&client_id=<CLIENT_ID>&response_type=code&scope=https://www.googleapis.com/auth/sdm.service
   ```
5. Exchange the returned `code` parameter for a refresh token:
   ```bash
   curl -L -X POST 'https://www.googleapis.com/oauth2/v4/token' \
     -d 'client_id=<CLIENT_ID>' \
     -d 'client_secret=<CLIENT_SECRET>' \
     -d 'code=<AUTH_CODE>' \
     -d 'grant_type=authorization_code' \
     -d 'redirect_uri=https://www.google.com'
   ```
6. Populate `.env` (gitignored):
   ```bash
   cp .env.example .env
   ```

### 3. Register in Antigravity (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "google-home-sdm": {
      "command": "/path/to/google-home-sdm/.venv/bin/python",
      "args": ["/path/to/google-home-sdm/server.py"]
    }
  }
}
```

## Verification

```bash
.venv/bin/python -m unittest discover -s tests -v
```
