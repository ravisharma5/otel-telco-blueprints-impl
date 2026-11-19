"""Shared pieces of the MCP servers: URLs from the profile, tokens, aliasing, serving.

- URLs come from the run profile (common.endpoints.profile_url): the
  services map (mock URLs) and the tool_path map (runner URL). Never from
  request data.
- Each server reads only the token it needs: CLOSED_LOOP_READ_TOKEN for every read
  server, plus CLOSED_LOOP_RUNNER_TOKEN for the action-request server.
- Keys that start with "@" (TMF @type, @referredType, ...) are renamed to
  "at_..." in every structured result, because some agent clients mishandle
  "@" in JSON keys.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from fastmcp.server.middleware import Middleware
from fastmcp.tools.base import ToolResult

from common import settings
from common.endpoints import profile_url  # noqa: F401  (re-exported for the servers)

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]

# Port per MCP server (9001..9007).
PORTS = {
    "tmf642": 9001,
    "tmf621": 9002,
    "tmf628": 9003,
    "tmf639": 9004,
    "device": 9005,
    "classify": 9006,
    "action": 9007,
}

# Backend HTTP timeout for read calls to the mocks.
READ_TIMEOUT_S = 30.0


def bearer(token_var: str) -> dict:
    """Authorization header with one token, read when the server is built."""
    token = settings.load(required=(token_var,)).token(token_var)
    return {"Authorization": f"Bearer {token}"}


def alias_at(value: Any) -> Any:
    """Rename every key starting with "@" to "at_..." (recursively)."""
    if isinstance(value, dict):
        return {("at_" + k[1:] if isinstance(k, str) and k.startswith("@") else k): alias_at(v) for k, v in value.items()}
    if isinstance(value, list):
        return [alias_at(v) for v in value]
    return value


class AtAliasMiddleware(Middleware):
    """Applies alias_at to the structured content (and text) of every tool result."""

    async def on_call_tool(self, context, call_next):
        result = await call_next(context)
        if isinstance(result, ToolResult) and result.structured_content is not None:
            aliased = alias_at(result.structured_content)
            return ToolResult(
                content=json.dumps(aliased, separators=(",", ":")),
                structured_content=aliased,
                meta=result.meta,
            )
        return result


def serve(server, name: str, required: tuple, host: Optional[str] = None) -> None:
    """Run one MCP server over streamable HTTP at /mcp (port from CLOSED_LOOP_PORT or PORTS)."""
    import uvicorn

    settings.load(required=required)
    host = host or os.environ.get("CLOSED_LOOP_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("CLOSED_LOOP_PORT", PORTS[name]))
    uvicorn.run(server.http_app(path="/mcp"), host=host, port=port, workers=1, log_level=os.environ.get("CLOSED_LOOP_LOG_LEVEL", "info"))
