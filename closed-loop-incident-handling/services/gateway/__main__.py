"""Run the tool gateway: `python -m gateway` (port 8080, path /mcp).

Needs CLOSED_LOOP_GATEWAY_KEY, CLOSED_LOOP_ADMIN_TOKEN, and CLOSED_LOOP_SOC_TOKEN. Backend and SOC URLs
come from the run profile (tool_path), never from requests.
"""

from __future__ import annotations

import os

from common.settings import DEFAULT_PORTS
from gateway.shim import create_app


def main() -> None:
    import uvicorn

    app = create_app()
    host = os.environ.get("CLOSED_LOOP_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("CLOSED_LOOP_PORT", DEFAULT_PORTS["gateway"]))
    uvicorn.run(app, host=host, port=port, workers=1, log_level=os.environ.get("CLOSED_LOOP_LOG_LEVEL", "info"))


if __name__ == "__main__":
    main()
