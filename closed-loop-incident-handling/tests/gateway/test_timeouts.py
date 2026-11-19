"""Timeouts: a slow runner is an error to the agent, never a success."""

from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

from gw_support import random_tokens, tool_path

REQUEST = {"kind": "action_request", "request_id": "req-3107-0009", "risk_class": "write_low"}


@pytest.fixture(params=[("1", "1"), ("1", "8")], ids=["both-1s", "runner-1s-proxy-8s"])
def slow_stack(request):
    runner_s, proxy_s = request.param
    with pytest.MonkeyPatch.context() as mp:
        env = {"CLOSED_LOOP_RUNNER_TIMEOUT_S": runner_s, "CLOSED_LOOP_PROXY_TIMEOUT_S": proxy_s}
        with tool_path(mp, random_tokens(), extra_env=env) as s:
            s.runner.delay_s = 3
            s.expected_proxy_timeout = float(proxy_s)
            yield s


async def test_slow_runner_gives_a_failed_error_through_the_gateway(slow_stack):
    """Whichever timeout fires first (gateway proxy or runner client), the agent gets a Failed: error."""
    s = slow_stack
    assert s.gateway_app.state.proxy_timeout_s == s.expected_proxy_timeout
    async with s.client(s.token("act")) as c:
        with pytest.raises(ToolError) as info:
            await c.call_tool("action_submit_action_request", {"request": REQUEST})
    message = str(info.value)
    assert message.startswith("Failed: action request not completed"), message
    assert "LOOK" not in message and "successful" not in message
    entry = s.audit()[-1]
    assert (entry["tool"], entry["status"], entry["request_id"]) == ("submit_action_request", "error", "req-3107-0009")
    assert all(e["status"] != "ok" for e in s.audit())
    assert len(s.runner.triggers) == 1


def test_timeouts_default_to_120_seconds(monkeypatch):
    from common.settings import SettingsError, timeout_seconds

    monkeypatch.delenv("CLOSED_LOOP_RUNNER_TIMEOUT_S", raising=False)
    monkeypatch.delenv("CLOSED_LOOP_PROXY_TIMEOUT_S", raising=False)
    assert timeout_seconds("CLOSED_LOOP_RUNNER_TIMEOUT_S") == 120.0
    assert timeout_seconds("CLOSED_LOOP_PROXY_TIMEOUT_S") == 120.0
    for bad in ("0", "-5", "soon", "99999"):
        monkeypatch.setenv("CLOSED_LOOP_PROXY_TIMEOUT_S", bad)
        with pytest.raises(SettingsError):
            timeout_seconds("CLOSED_LOOP_PROXY_TIMEOUT_S")


def test_default_stack_uses_120_second_timeouts(stack):
    assert stack.gateway_app.state.proxy_timeout_s == 120.0
