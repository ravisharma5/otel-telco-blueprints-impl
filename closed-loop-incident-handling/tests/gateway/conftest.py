"""Fixtures for the gateway tests.

This folder has no __init__.py on purpose: a tests/gateway package would
shadow the services/gateway package the tests import.

`stack` is module scoped: one tool path (mocks, MCP servers, fake runner,
gateway) per test module, with its own random tokens set in the environment
for the module's lifetime. Tests in these modules use stack.tokens, never the
function-scoped `tokens` fixture (which would replace the values the running
servers read).
"""

from __future__ import annotations

import pytest

from gw_support import load_mocks, random_tokens, tool_path


@pytest.fixture(scope="module")
def stack():
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("CLOSED_LOOP_RUNNER_TIMEOUT_S", raising=False)
        mp.delenv("CLOSED_LOOP_PROXY_TIMEOUT_S", raising=False)
        with tool_path(mp, random_tokens()) as s:
            yield s


@pytest.fixture
def fresh(stack):
    """The module stack with mocks reloaded and the gateway audit and SOC cases cleared."""
    load_mocks(stack)
    from gw_support import http_json

    status, _ = http_json("POST", stack.gateway_url + "/admin/reset", stack.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
    assert status == 200
    for rec in stack.recorders.values():
        rec.calls.clear()
    if stack.runner is not None:
        stack.runner.triggers.clear()
        stack.runner.seen.clear()
        stack.runner.delay_s = 0.0
    return stack
