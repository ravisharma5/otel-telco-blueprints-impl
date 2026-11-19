"""Service URLs for the agent tool path, read from the run profile.

URLs come from the profile (CLOSED_LOOP_PROFILE, default config/offline.yml): its
tool_path map (runner, SOC, and MCP server URLs), then its services map (mock
URLs), then the local defaults below. Never from request data.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from common import settings

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_URLS = {
    "tmf642_url": "http://127.0.0.1:8642",
    "tmf621_url": "http://127.0.0.1:8621",
    "tmf628_url": "http://127.0.0.1:8628",
    "tmf639_url": "http://127.0.0.1:8639",
    "device_url": "http://127.0.0.1:8700",
    "soc_url": "http://127.0.0.1:8710",
    "runner_url": "http://127.0.0.1:8800",
    "mcp_tmf642_url": "http://127.0.0.1:9001/mcp",
    "mcp_tmf621_url": "http://127.0.0.1:9002/mcp",
    "mcp_tmf628_url": "http://127.0.0.1:9003/mcp",
    "mcp_tmf639_url": "http://127.0.0.1:9004/mcp",
    "mcp_device_url": "http://127.0.0.1:9005/mcp",
    "mcp_classify_url": "http://127.0.0.1:9006/mcp",
    "mcp_action_url": "http://127.0.0.1:9007/mcp",
}


def _profile() -> dict:
    path = Path(os.environ.get("CLOSED_LOOP_PROFILE", "").strip() or settings.DEFAULT_PROFILE)
    if not path.is_absolute():
        path = CLOSED_LOOP_ROOT / path
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def profile_url(key: str) -> str:
    """One URL by key (for example "runner_url"); must be http(s)."""
    data = _profile()
    value = None
    for section in ("tool_path", "services"):
        value = (data.get(section) or {}).get(key)
        if value:
            break
    if not value:
        value = DEFAULT_URLS.get(key)
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        raise settings.SettingsError(f"profile URL {key} must be http(s)")
    return value.rstrip("/")
