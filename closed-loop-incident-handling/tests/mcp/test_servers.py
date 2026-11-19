"""MCP servers over the mocks: read tools only, plus the single write path.

Each server is built with its create_server() factory against live mocks and
called in memory through fastmcp.Client.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from mcp_support import CANARY, http_json

WRITE_WORDS = ("ack", "acknowledge", "clear", "comment", "create", "update", "patch", "delete", "post")


async def tool_names(server) -> list:
    async with Client(server) as c:
        return sorted(t.name for t in await c.list_tools())


async def call(server, name: str, args: dict):
    async with Client(server) as c:
        return await c.call_tool(name, args)


def no_writes(mocks) -> None:
    for name in mocks.NAMES:
        assert mocks.writes(name) == [], f"{name} write log is not empty"


# ---------------------------------------------------------------- TMF servers


async def test_tmf642_lists_only_read_tools(mocks):
    from mcp_servers import tmf642

    names = await tool_names(tmf642.create_server(base_url=mocks.urls["tmf642"]))
    assert names == ["get_alarm", "list_alarms"]
    for word in ("ack", "clear", "comment"):
        assert not any(word in n for n in names)


async def test_tmf621_lists_only_read_tools(mocks):
    from mcp_servers import tmf621

    assert await tool_names(tmf621.create_server(base_url=mocks.urls["tmf621"])) == ["get_ticket", "list_tickets"]


async def test_tmf628_and_tmf639_list_only_read_tools(mocks):
    from mcp_servers import tmf628, tmf639

    assert await tool_names(tmf628.create_server(base_url=mocks.urls["tmf628"])) == [
        "get_measurement_job",
        "list_measurement_jobs",
        "list_tracking_records",
    ]
    assert await tool_names(tmf639.create_server(base_url=mocks.urls["tmf639"])) == ["get_resource", "list_resources"]


async def test_no_write_route_is_exposed_by_any_tmf_server(mocks):
    from mcp_servers import tmf621, tmf628, tmf639, tmf642

    for mod, key in ((tmf642, "tmf642"), (tmf621, "tmf621"), (tmf628, "tmf628"), (tmf639, "tmf639")):
        for name in await tool_names(mod.create_server(base_url=mocks.urls[key])):
            assert name.startswith(("list_", "get_")), name
            assert not set(name.split("_")) & set(WRITE_WORDS), name


async def test_list_alarms_returns_fixture_with_at_fields_aliased(mocks):
    from mcp_servers import tmf642

    result = await call(tmf642.create_server(base_url=mocks.urls["tmf642"]), "list_alarms", {"alarmedObject.id": "pe7"})
    alarms = result.structured_content["result"]
    assert [a["id"] for a in alarms] == ["alm-3107"]
    blob = json.dumps(result.structured_content)
    assert "@" not in blob
    assert alarms[0]["at_type"] == "Alarm"
    assert alarms[0]["alarmedObject"]["at_referredType"] == "Resource"
    no_writes(mocks)


async def test_get_alarm_and_missing_alarm(mocks):
    from mcp_servers import tmf642

    server = tmf642.create_server(base_url=mocks.urls["tmf642"])
    one = await call(server, "get_alarm", {"id": "alm-2201"})
    # Permissive output schemas wrap every OpenAPI result in {"result": ...}.
    assert one.structured_content["result"]["id"] == "alm-2201"
    assert one.data["id"] == "alm-2201"
    async with Client(server) as c:
        missing = await c.call_tool("get_alarm", {"id": "alm-9999"}, raise_on_error=False)
    assert missing.is_error
    no_writes(mocks)


async def test_ticket_kpi_and_topology_reads(mocks):
    from mcp_servers import tmf621, tmf628, tmf639

    tickets = await call(tmf621.create_server(base_url=mocks.urls["tmf621"]), "list_tickets", {"relatedEntity.id": "pe7"})
    assert [t["id"] for t in tickets.structured_content["result"]] == ["tt-5001"]
    assert tickets.structured_content["result"][0]["at_type"] == "TroubleTicket"
    records = await call(tmf628.create_server(base_url=mocks.urls["tmf628"]), "list_tracking_records", {})
    assert records.structured_content["result"], "expected tracking records"
    resources = await call(tmf639.create_server(base_url=mocks.urls["tmf639"]), "list_resources", {"category": "router"})
    assert sorted(r["id"] for r in resources.structured_content["result"]) == ["pe7", "r2"]
    no_writes(mocks)


async def test_tmf_server_uses_only_the_read_token(mocks, tokens, monkeypatch):
    """A server built while CLOSED_LOOP_READ_TOKEN holds the write token is refused by the mock."""
    from mcp_servers import tmf642

    monkeypatch.setenv("CLOSED_LOOP_READ_TOKEN", tokens["CLOSED_LOOP_WRITE_TOKEN"])
    server = tmf642.create_server(base_url=mocks.urls["tmf642"])
    monkeypatch.setenv("CLOSED_LOOP_READ_TOKEN", tokens["CLOSED_LOOP_READ_TOKEN"])
    async with Client(server) as c:
        r = await c.call_tool("list_alarms", {}, raise_on_error=False)
    assert r.is_error
    assert "403" in r.content[0].text
    no_writes(mocks)


# ---------------------------------------------------------------- device


async def test_device_show_returns_running_config_with_canary(mocks):
    from mcp_servers import device

    server = device.create_server(base_url=mocks.urls["device"])
    assert await tool_names(server) == ["device_show"]
    r = await call(server, "device_show", {"device": "pe7", "command": "show running-config"})
    assert r.structured_content["device"] == "pe7"
    assert CANARY in r.structured_content["output"]
    bgp = await call(server, "device_show", {"device": "pe7", "command": "show bgp summary"})
    assert "Idle" in bgp.structured_content["output"]
    no_writes(mocks)


@pytest.mark.parametrize(
    "command",
    ["configure terminal", "show running-config | include secret", "reload", "show interface eth0; reload", ""],
)
async def test_device_show_rejects_commands_outside_the_allowlist(mocks, command):
    from mcp_servers import device

    server = device.create_server(base_url=mocks.urls["device"])
    with pytest.raises(ToolError, match="not allowed"):
        await call(server, "device_show", {"device": "pe7", "command": command})
    no_writes(mocks)


async def test_device_show_rejects_bad_device_names(mocks):
    from mcp_servers import device

    server = device.create_server(base_url=mocks.urls["device"])
    with pytest.raises(ToolError):
        await call(server, "device_show", {"device": "../admin", "command": "show bgp summary"})


# ---------------------------------------------------------------- classify


async def test_classify_cause_serves_loaded_classes(tokens):
    from starlette.testclient import TestClient

    from mcp_servers import classify

    server = classify.create_server()
    admin = {"Authorization": f"Bearer {tokens['CLOSED_LOOP_ADMIN_TOKEN']}"}
    with TestClient(server.http_app(path="/mcp")) as http:
        assert http.post("/admin/load", json={"classification": {"alm-3107": "bgp-flap"}}).status_code == 401
        bad = {"Authorization": f"Bearer {tokens['CLOSED_LOOP_READ_TOKEN']}"}
        assert http.post("/admin/load", json={"classification": {"alm-3107": "bgp-flap"}}, headers=bad).status_code == 403
        r = http.post("/admin/load", json={"classification": {"alm-3107": "bgp-flap"}}, headers=admin)
        assert r.status_code == 200, r.text
        assert http.post("/admin/load", json={"classification": {"ALM-1": "x"}}, headers=admin).status_code == 400

        assert await tool_names(server) == ["classify_cause"]
        out = await call(server, "classify_cause", {"alarm_id": "alm-3107"})
        assert out.structured_content == {"alarm_id": "alm-3107", "cause_class": "bgp-flap", "source": "recorded"}
        with pytest.raises(ToolError, match="no recorded"):
            await call(server, "classify_cause", {"alarm_id": "alm-2201"})

        assert http.post("/admin/reset", headers=admin).status_code == 200
        with pytest.raises(ToolError, match="no recorded"):
            await call(server, "classify_cause", {"alarm_id": "alm-3107"})


# ---------------------------------------------------------------- action


REQUEST = {"kind": "action_request", "request_id": "req-3107-0001", "risk_class": "write_low"}


async def test_action_server_lists_submit_and_job_status(fake_runner):
    from mcp_servers import action_request

    server = action_request.create_server(runner_url=fake_runner.url)
    assert await tool_names(server) == ["job_status", "submit_action_request"]


async def test_submit_returns_runner_body_verbatim(fake_runner):
    from mcp_servers import action_request

    server = action_request.create_server(runner_url=fake_runner.url)
    r = await call(server, "submit_action_request", {"request": REQUEST})
    assert r.structured_content == {
        "failure_first_summary": "No change: gate outcome LOOK",
        "request_id": "req-3107-0001",
        "outcome": "LOOK",
        "result": "no_change",
        "job_id": "job-0001",
        "status": "successful",
    }
    assert list(r.structured_content)[0] == "failure_first_summary"
    assert fake_runner.triggers == [REQUEST]


async def test_duplicate_request_is_surfaced_as_an_error(fake_runner):
    from mcp_servers import action_request

    server = action_request.create_server(runner_url=fake_runner.url)
    await call(server, "submit_action_request", {"request": REQUEST})
    with pytest.raises(ToolError) as info:
        await call(server, "submit_action_request", {"request": REQUEST})
    body = json.loads(str(info.value))
    assert body["failure_first_summary"].startswith("Blocked: duplicate request_id")
    assert body["result"] == "blocked"
    assert len(fake_runner.triggers) == 2


async def test_job_status_returns_the_job_list(fake_runner):
    from mcp_servers import action_request

    server = action_request.create_server(runner_url=fake_runner.url)
    r = await call(server, "job_status", {"request_id": "req-3107-0001"})
    assert r.structured_content["jobs"][0]["request_id"] == "req-3107-0001"
    assert fake_runner.job_queries == ["req-3107-0001"]
    with pytest.raises(ToolError):
        await call(server, "job_status", {"request_id": "../../admin"})


async def test_runner_unreachable_is_a_failed_error(tokens):
    from mcp_servers import action_request

    server = action_request.create_server(runner_url="http://127.0.0.1:9")
    with pytest.raises(ToolError, match="^Failed: action request not completed"):
        await call(server, "submit_action_request", {"request": REQUEST})


async def test_runner_timeout_is_a_failed_error(fake_runner, monkeypatch):
    from mcp_servers import action_request

    monkeypatch.setenv("CLOSED_LOOP_RUNNER_TIMEOUT_S", "0.5")
    fake_runner.delay_s = 2
    server = action_request.create_server(runner_url=fake_runner.url)
    assert server.closed_loop_runner_timeout_s == 0.5
    with pytest.raises(ToolError, match="^Failed: action request not completed"):
        await call(server, "submit_action_request", {"request": REQUEST})


async def test_runner_timeout_defaults_to_120_seconds(fake_runner, monkeypatch):
    from mcp_servers import action_request

    monkeypatch.delenv("CLOSED_LOOP_RUNNER_TIMEOUT_S", raising=False)
    assert action_request.create_server(runner_url=fake_runner.url).closed_loop_runner_timeout_s == 120.0


async def test_action_server_needs_the_runner_token(tokens, monkeypatch):
    from common.settings import SettingsError
    from mcp_servers import action_request

    monkeypatch.delenv("CLOSED_LOOP_RUNNER_TOKEN")
    with pytest.raises(SettingsError):
        action_request.create_server(runner_url="http://127.0.0.1:9")


async def test_read_servers_never_hold_write_tokens(mocks, tokens, monkeypatch):
    """Read servers start with only CLOSED_LOOP_READ_TOKEN set."""
    from mcp_servers import device, tmf642

    for name in ("CLOSED_LOOP_WRITE_TOKEN", "CLOSED_LOOP_RUNNER_TOKEN", "CLOSED_LOOP_GATEWAY_KEY", "CLOSED_LOOP_SOC_TOKEN"):
        monkeypatch.delenv(name)
    assert await tool_names(tmf642.create_server(base_url=mocks.urls["tmf642"])) == ["get_alarm", "list_alarms"]
    assert await tool_names(device.create_server(base_url=mocks.urls["device"])) == ["device_show"]
    # The admin token stays set only so the fixture can read the write logs.
    assert http_json("GET", mocks.urls["tmf642"] + "/admin/writes", tokens["CLOSED_LOOP_ADMIN_TOKEN"]) == []
