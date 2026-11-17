"""Per-tool roles at the gateway: deny unless allowed, hide what a token cannot call."""

from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

READS_WITHOUT_LIST_ALARMS = {"tmf642": ["get_alarm"], "device": ["device_show"]}


async def listed(stack, token=None, headers=None) -> set:
    async with stack.client(token, headers) as c:
        return {t.name for t in await c.list_tools()}


async def test_full_token_sees_namespaced_read_tools_and_the_write_path(fresh):
    names = await listed(fresh, fresh.token("act"))
    assert names == {
        "tmf642_list_alarms",
        "tmf642_get_alarm",
        "tmf621_list_tickets",
        "tmf621_get_ticket",
        "tmf628_list_measurement_jobs",
        "tmf628_get_measurement_job",
        "tmf628_list_tracking_records",
        "tmf639_list_resources",
        "tmf639_get_resource",
        "device_device_show",
        "classify_classify_cause",
        "action_submit_action_request",
        "action_job_status",
    }


async def test_allowed_call_goes_through(fresh):
    async with fresh.client(fresh.token("shadow")) as c:
        r = await c.call_tool("tmf642_list_alarms", {})
    assert [a["id"] for a in r.structured_content["result"]] == ["alm-3107"]
    assert fresh.audit()[-1]["status"] == "ok"


async def test_token_without_the_role_cannot_call_and_cannot_see_the_tool(fresh):
    token = fresh.custom_token(READS_WITHOUT_LIST_ALARMS)
    names = await listed(fresh, token)
    assert names == {"tmf642_get_alarm", "device_device_show"}
    async with fresh.client(token) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool("tmf642_list_alarms", {})
    entry = fresh.audit()[-1]
    assert (entry["server"], entry["tool"], entry["status"]) == ("tmf642", "list_alarms", "denied")
    assert fresh.recorders["tmf642"].calls == []


@pytest.mark.parametrize("tool", ["tmf642_clear_alarm", "tmf642_acknowledge_alarm", "tmf621_create_ticket", "tmf621_update_ticket"])
async def test_tmf_write_tools_are_denied_and_audited_before_any_backend_call(fresh, tool):
    async with fresh.client(fresh.token("act")) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool(tool, {"alarmPattern": [{"id": "alm-3107"}]})
    entry = fresh.audit()[-1]
    server, name = tool.split("_", 1)
    assert (entry["server"], entry["tool"], entry["status"]) == (server, name, "denied")
    assert all(rec.calls == [] for rec in fresh.recorders.values())
    assert fresh.writes("tmf642") == [] and fresh.writes("tmf621") == []


async def test_client_routing_headers_do_not_change_the_decision(fresh):
    token = fresh.custom_token(READS_WITHOUT_LIST_ALARMS)
    spoof = {"x-mcp-servername": "tmf642", "x-mcp-toolname": "get_alarm"}
    async with fresh.client(token, headers=spoof) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool("tmf642_list_alarms", {})
        ok = await c.call_tool("tmf642_get_alarm", {"id": "alm-3107"})
    assert ok.data["id"] == "alm-3107"
    entries = fresh.audit()
    assert [(e["tool"], e["status"]) for e in entries] == [("list_alarms", "denied"), ("get_alarm", "ok")]


async def test_headers_and_agent_token_are_not_forwarded_to_backends(fresh):
    token = fresh.token("act")
    spoof = {"x-mcp-servername": "device", "x-mcp-toolname": "device_show"}
    async with fresh.client(token, headers=spoof) as c:
        await c.call_tool("tmf642_get_alarm", {"id": "alm-3107"})
    seen = fresh.recorders["tmf642"].calls
    assert [s["name"] for s in seen] == ["get_alarm"]
    headers = seen[0]["headers"]
    assert "x-mcp-servername" not in headers and "x-mcp-toolname" not in headers
    assert token not in str(headers)


async def test_no_token_is_denied_audited_and_sees_no_tools(fresh):
    assert await listed(fresh, None) == set()
    async with fresh.client(None) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool("tmf642_list_alarms", {})
    entry = fresh.audit()[-1]
    assert entry["status"] == "denied"
    assert entry["user"] is None
    assert fresh.recorders["tmf642"].calls == []


async def test_forged_and_expired_tokens_are_denied(fresh):
    forged = fresh.custom_token({"tmf642": ["list_alarms"]}, key="f" * 48)
    expired = fresh.custom_token({"tmf642": ["list_alarms"]}, exp_offset=-60)
    for token in (forged, expired, "not-a-jwt"):
        assert await listed(fresh, token) == set()
        async with fresh.client(token) as c:
            with pytest.raises(ToolError, match="^denied"):
                await c.call_tool("tmf642_list_alarms", {})
    assert [e["status"] for e in fresh.audit()] == ["denied"] * 3
    assert fresh.recorders["tmf642"].calls == []


async def test_unknown_server_prefix_is_denied(fresh):
    async with fresh.client(fresh.token("act")) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool("billing_refund", {})
    entry = fresh.audit()[-1]
    assert (entry["server"], entry["tool"], entry["status"]) == (None, "billing_refund", "denied")


async def test_a_role_for_one_server_does_not_open_another(fresh):
    """tool:device_show on device does not allow a same-named tool on another server."""
    token = fresh.custom_token({"device": ["device_show"], "classify": []})
    async with fresh.client(token) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool("classify_classify_cause", {"alarm_id": "alm-3107"})


@pytest.mark.parametrize("stage", ["shadow", "assist", "recommend", "act"])
async def test_every_stage_has_one_write_path_only(fresh, stage):
    names = await listed(fresh, fresh.token(stage))
    writes = {n for n in names if n.startswith("action_submit")}
    assert writes == {"action_submit_action_request"}
    assert not any(w in n for n in names for w in ("clear", "acknowledge", "comment", "create", "update"))
