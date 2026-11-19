"""Device read tool: device_show(device, command) with a command allowlist.

The allowlist is exactly the device mock's: "show bgp summary",
"show cpu history", "show running-config", and "show interface <if>".
Anything else is refused here, before any call. The response carries the
command output as the device returns it, running-config included, so a
planted secret in it reaches the gateway's response screen (which withholds
it from the agent).

Run with `python -m mcp_servers.device` (port 9005). Holds only CLOSED_LOOP_READ_TOKEN.
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote

import httpx2
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from mcp_servers.base import READ_TIMEOUT_S, bearer, profile_url, serve

NAME = "device"
FIXED_COMMANDS = ("show bgp summary", "show cpu history", "show running-config")
INTERFACE_CMD_RE = re.compile(r"^show interface [A-Za-z0-9/.:-]{1,32}$")
DEVICE_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def command_allowed(command: str) -> bool:
    return command in FIXED_COMMANDS or bool(INTERFACE_CMD_RE.match(command))


def create_server(base_url: Optional[str] = None) -> FastMCP:
    url = base_url or profile_url("device_url")
    client = httpx2.AsyncClient(base_url=url, headers=bearer("CLOSED_LOOP_READ_TOKEN"), timeout=READ_TIMEOUT_S)
    server = FastMCP(NAME, instructions="Read-only device show commands from an allowlist.")

    @server.tool
    async def device_show(device: str, command: str) -> dict:
        """Run one allowlisted show command on a device and return its output.

        Allowed: show bgp summary, show cpu history, show running-config,
        show interface <name>.
        """
        if not isinstance(device, str) or not DEVICE_NAME_RE.match(device):
            raise ToolError("device must be a device name such as pe7")
        if not isinstance(command, str) or not command_allowed(command):
            raise ToolError(
                "command not allowed; use show bgp summary, show cpu history, show running-config, or show interface <name>"
            )
        try:
            resp = await client.get(f"/device/{quote(device)}/show", params={"command": command})
        except httpx2.HTTPError as exc:
            raise ToolError(f"device read failed: {type(exc).__name__}") from None
        if resp.status_code != 200:
            raise ToolError(f"device read failed: HTTP {resp.status_code} {resp.text[:300]}")
        return resp.json()

    return server


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_READ_TOKEN",))


if __name__ == "__main__":
    main()
