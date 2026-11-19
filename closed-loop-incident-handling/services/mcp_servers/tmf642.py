"""TMF642 Alarm Management read tools: list_alarms and get_alarm.

Acknowledge, clear, and comment are write operations; they are not exposed.

Run with `python -m mcp_servers.tmf642` (streamable HTTP at /mcp, port 9001).
Holds only CLOSED_LOOP_READ_TOKEN.
"""

from __future__ import annotations

from typing import Optional

from fastmcp import FastMCP

from mcp_servers.base import profile_url, serve
from mcp_servers.openapi_tools import build_openapi_server

NAME = "tmf642"
SPEC_FILE = "TMF642_Alarm_v5.0.1.oas.yaml"
ALLOW = {"/alarm": "list_alarms", "/alarm/{id}": "get_alarm"}
EXTRA_QUERY = {"/alarm": ("perceivedSeverity", "state", "ackState", "alarmedObject.id")}


def create_server(base_url: Optional[str] = None) -> FastMCP:
    return build_openapi_server(
        NAME,
        SPEC_FILE,
        ALLOW,
        base_url or profile_url("tmf642_url"),
        EXTRA_QUERY,
        instructions="Read-only TMF642 alarms.",
    )


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_READ_TOKEN",))


if __name__ == "__main__":
    main()
