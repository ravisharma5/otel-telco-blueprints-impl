"""TMF628 Performance read tools: list_measurement_jobs, get_measurement_job, list_tracking_records.

Run with `python -m mcp_servers.tmf628` (streamable HTTP at /mcp, port 9003).
Holds only CLOSED_LOOP_READ_TOKEN.
"""

from __future__ import annotations

from typing import Optional

from fastmcp import FastMCP

from mcp_servers.base import profile_url, serve
from mcp_servers.openapi_tools import build_openapi_server

NAME = "tmf628"
SPEC_FILE = "TMF628-Performance-v4.0.0.swagger.json"
ALLOW = {
    "/measurementCollectionJob": "list_measurement_jobs",
    "/measurementCollectionJob/{id}": "get_measurement_job",
    "/trackingRecord": "list_tracking_records",
}
EXTRA_QUERY = {}


def create_server(base_url: Optional[str] = None) -> FastMCP:
    return build_openapi_server(
        NAME,
        SPEC_FILE,
        ALLOW,
        base_url or profile_url("tmf628_url"),
        EXTRA_QUERY,
        instructions="Read-only TMF628 KPI series.",
    )


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_READ_TOKEN",))


if __name__ == "__main__":
    main()
