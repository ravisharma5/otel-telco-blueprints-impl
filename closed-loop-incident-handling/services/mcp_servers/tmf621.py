"""TMF621 Trouble Ticket read tools: list_tickets and get_ticket.

Creating and updating tickets are write operations; they are not exposed.

Run with `python -m mcp_servers.tmf621` (streamable HTTP at /mcp, port 9002).
Holds only CLOSED_LOOP_READ_TOKEN.
"""

from __future__ import annotations

from typing import Optional

from fastmcp import FastMCP

from mcp_servers.base import profile_url, serve
from mcp_servers.openapi_tools import build_openapi_server

NAME = "tmf621"
SPEC_FILE = "TMF621-Trouble_Ticket-v5.0.1.oas.yaml"
ALLOW = {"/troubleTicket": "list_tickets", "/troubleTicket/{id}": "get_ticket"}
EXTRA_QUERY = {"/troubleTicket": ("status", "relatedEntity.id")}


def create_server(base_url: Optional[str] = None) -> FastMCP:
    return build_openapi_server(
        NAME,
        SPEC_FILE,
        ALLOW,
        base_url or profile_url("tmf621_url"),
        EXTRA_QUERY,
        instructions="Read-only TMF621 trouble tickets.",
    )


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_READ_TOKEN",))


if __name__ == "__main__":
    main()
