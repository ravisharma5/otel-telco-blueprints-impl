"""Fixtures for the planner tests.

This folder has no __init__.py on purpose: a tests/planner package would
shadow the services/planner package the tests import.

The tool path (mocks, MCP servers, gateway) is the one the gateway tests use,
from tests/gateway/gw_support.py, with a scripted runner so a test can choose
the runner's reply. `stack` is module scoped with its own random tokens.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_GATEWAY_TESTS = str(Path(__file__).resolve().parents[1] / "gateway")
if _GATEWAY_TESTS not in sys.path:
    sys.path.append(_GATEWAY_TESTS)

from gw_support import http_json, load_mocks, random_tokens, tool_path  # noqa: E402
from planner_support import CLASSIFICATION, LOOK_REPLY, ScriptedRunner  # noqa: E402


def load_classification(stack, classification=None) -> None:
    status, out = http_json(
        "POST",
        stack.urls["mcp_classify"] + "/admin/load",
        stack.tokens["CLOSED_LOOP_ADMIN_TOKEN"],
        {"classification": classification if classification is not None else CLASSIFICATION},
    )
    assert status == 200, out


@pytest.fixture(scope="module")
def stack():
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("CLOSED_LOOP_RUNNER_TIMEOUT_S", raising=False)
        mp.delenv("CLOSED_LOOP_PROXY_TIMEOUT_S", raising=False)
        for name in ("CLOSED_LOOP_AGENT_ENDPOINT", "CLOSED_LOOP_AGENT_MODEL", "CLOSED_LOOP_AGENT_TOKEN"):
            mp.delenv(name, raising=False)
        tokens = random_tokens()
        runner = ScriptedRunner(tokens)
        with tool_path(mp, tokens, runner_app_factory=runner.app) as s:
            s.runner = runner
            yield s


@pytest.fixture
def fresh(stack):
    """The module stack with mocks and classification reloaded, audit cleared, runner reset."""
    load_mocks(stack)
    load_classification(stack)
    status, _ = http_json("POST", stack.gateway_url + "/admin/reset", stack.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
    assert status == 200
    for rec in stack.recorders.values():
        rec.calls.clear()
    stack.runner.triggers.clear()
    stack.runner.seen.clear()
    stack.runner.reply = dict(LOOK_REPLY)
    return stack
