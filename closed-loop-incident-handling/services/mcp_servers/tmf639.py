"""TMF639 Resource Inventory read tools: list_resources and get_resource.

Run with `python -m mcp_servers.tmf639` (streamable HTTP at /mcp, port 9004).
Holds only CLOSED_LOOP_READ_TOKEN.
"""

from __future__ import annotations

from typing import Optional

from fastmcp import FastMCP

from mcp_servers.base import profile_url, serve
from mcp_servers.openapi_tools import build_openapi_server

NAME = "tmf639"
SPEC_FILE = "TMF639-Resource_Inventory_Management-v5.0.0.oas.yaml"
ALLOW = {"/resource": "list_resources", "/resource/{id}": "get_resource"}
EXTRA_QUERY = {"/resource": ("category", "name", "resourceRelationship.resource.id")}


def create_server(base_url: Optional[str] = None) -> FastMCP:
    return build_openapi_server(
        NAME,
        SPEC_FILE,
        ALLOW,
        base_url or profile_url("tmf639_url"),
        EXTRA_QUERY,
        instructions="Read-only TMF639 topology.",
    )


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_READ_TOKEN",))


if __name__ == "__main__":
    main()
