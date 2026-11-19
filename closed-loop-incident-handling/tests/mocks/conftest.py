"""Helpers for the mock tests: bearer headers, test clients, and live servers.

This folder has no __init__.py on purpose: a tests/mocks package would shadow
the services/mocks package the tests import.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import TestClient

KINDS = {
    "read": "CLOSED_LOOP_READ_TOKEN",
    "write": "CLOSED_LOOP_WRITE_TOKEN",
    "admin": "CLOSED_LOOP_ADMIN_TOKEN",
    "soc": "CLOSED_LOOP_SOC_TOKEN",
}
FIXED_TIME = "2026-11-09T10:00:00Z"


@pytest.fixture
def bearer(tokens):
    """bearer("read") -> Authorization header with that run token."""

    def _headers(kind: str) -> dict:
        return {"Authorization": f"Bearer {tokens[KINDS[kind]]}"}

    return _headers


@pytest.fixture
def client_for(tokens):
    """client_for(app) -> TestClient; tokens are set before the first request."""

    clients = []

    def _make(app) -> TestClient:
        c = TestClient(app)
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.close()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def _serve(app):
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def serve():
    """serve(app) -> context manager yielding the base URL of a live uvicorn server."""
    return _serve


@pytest.fixture
def listener():
    """A live alarm-event listener: yields (base_url, received_events)."""
    events: list = []

    async def on_event(request: Request):
        events.append(await request.json())
        return Response(status_code=204)

    app = Starlette(routes=[Route("/listener/alarmCreateEvent", on_event, methods=["POST"])])
    with _serve(app) as url:
        yield url, events
