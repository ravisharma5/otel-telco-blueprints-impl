"""Fixtures for the MCP server tests: live mocks, a fake runner, and MCP clients.

This folder has no __init__.py on purpose: with it, a tests/mcp package would
shadow the installed mcp SDK package (and tests/mocks would shadow
services/mocks), so every import of the MCP SDK would break.

Mocks and the fake runner run as live uvicorn servers on free ports, because
the MCP servers reach them over HTTP. The MCP servers themselves are called
in memory with fastmcp.Client(server).
"""

from __future__ import annotations

import contextlib

import pytest

from mcp_support import FakeRunner, Mocks, serve_app


@pytest.fixture
def mocks(tokens):
    from mocks import device, tmf621, tmf628, tmf639, tmf642

    modules = {"tmf642": tmf642, "tmf621": tmf621, "tmf628": tmf628, "tmf639": tmf639, "device": device}
    with contextlib.ExitStack() as stack:
        urls = {}
        for name, mod in modules.items():
            kwargs = {}
            if name == "tmf628":
                # The KPI mock reads device state only to pick the post-action
                # series; these tests need the pre series only.
                async def pre_series_only(_name):
                    return 200, {"fix_applied": False}

                kwargs = {"device_reader": pre_series_only}
            urls[name] = stack.enter_context(serve_app(mod.create_app(**kwargs)))
        m = Mocks(urls, tokens["CLOSED_LOOP_ADMIN_TOKEN"])
        m.load_all()
        yield m


@pytest.fixture
def fake_runner(tokens):
    runner = FakeRunner(tokens)
    with serve_app(runner.app()) as url:
        runner.url = url
        yield runner
