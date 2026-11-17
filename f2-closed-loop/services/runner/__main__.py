"""python -m runner: serve the runner API with uvicorn (port 8800 by default).

Fails fast when a required token is missing. F2_PORT and F2_BIND_HOST
override the port and the bind address (compose sets 0.0.0.0).
"""

from __future__ import annotations

import os

import uvicorn

from common import settings
from runner.app import create_app

REQUIRED = ("F2_RUNNER_TOKEN", "F2_READ_TOKEN", "F2_WRITE_TOKEN", "F2_ADMIN_TOKEN")


def main() -> None:
    settings.load(required=REQUIRED)
    port = int(os.environ.get("F2_PORT", "") or settings.DEFAULT_PORTS["runner"])
    host = os.environ.get("F2_BIND_HOST", "") or "127.0.0.1"
    uvicorn.run(create_app(), host=host, port=port, workers=1, log_level=os.environ.get("F2_LOG_LEVEL", "info"))


if __name__ == "__main__":
    main()
