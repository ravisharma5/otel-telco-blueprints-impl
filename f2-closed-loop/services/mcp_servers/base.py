"""Shared pieces of the MCP servers: URLs from the profile, tokens, aliasing, serving.

- URLs come from the run profile (F2_PROFILE, default config/offline.yml):
  the services map (mock URLs) and the tool_path map (runner URL). Never from
  request data.
- Each server reads only the token it needs: F2_READ_TOKEN for every read
  server, plus F2_RUNNER_TOKEN for the action-request server.
- Keys that start with "@" (TMF @type, @referredType, ...) are renamed to
  "at_..." in every structured result, because some agent clients mishandle
  "@" in JSON keys.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import yaml
from fastmcp.server.middleware import Middleware
from fastmcp.tools.base import ToolResult

from common import settings

F2_ROOT = Path(__file__).resolve().parents[2]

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

DEFAULT_URLS = {
    "tmf642_url": "http://127.0.0.1:8642",
    "tmf621_url": "http://127.0.0.1:8621",
    "tmf628_url": "http://127.0.0.1:8628",
    "tmf639_url": "http://127.0.0.1:8639",
    "device_url": "http://127.0.0.1:8700",
    "runner_url": "http://127.0.0.1:8800",
}

# Backend HTTP timeout for read calls to the mocks.
READ_TIMEOUT_S = 30.0


def profile_url(key: str) -> str:
    """A service URL from the profile's services or tool_path map, else the default."""
    path = Path(os.environ.get("F2_PROFILE", "").strip() or settings.DEFAULT_PROFILE)
    if not path.is_absolute():
        path = F2_ROOT / path
    data: dict = {}
    if path.is_file():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    for section in ("tool_path", "services"):
        value = (data.get(section) or {}).get(key)
        if value:
            break
    else:
        value = DEFAULT_URLS.get(key)
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        raise settings.SettingsError(f"profile URL {key} must be http(s)")
    return value.rstrip("/")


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
    """Run one MCP server over streamable HTTP at /mcp (port from F2_PORT or PORTS)."""
    import uvicorn

    settings.load(required=required)
    host = host or os.environ.get("F2_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("F2_PORT", PORTS[name]))
    uvicorn.run(server.http_app(path="/mcp"), host=host, port=port, workers=1, log_level=os.environ.get("F2_LOG_LEVEL", "info"))
