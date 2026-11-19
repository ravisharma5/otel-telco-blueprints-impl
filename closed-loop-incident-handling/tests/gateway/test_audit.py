"""Audit: one JSONL entry for every tools/call, including early rejections."""

from __future__ import annotations

import json

import pytest
from fastmcp.exceptions import ToolError

from gw_support import AGENT, AUDIT_FIELDS, http_json

REQUEST = {"kind": "action_request", "request_id": "req-3107-0007", "risk_class": "write_low"}


async def test_every_call_writes_exactly_one_entry_with_all_fields(fresh):
    async with fresh.client(fresh.token("act")) as c:
        await c.call_tool("tmf642_list_alarms", {})
        r = await c.call_tool("tmf642_get_alarm", {"id": "alm-9999"}, raise_on_error=False)
        assert r.is_error
        with pytest.raises(ToolError):
            await c.call_tool("tmf642_clear_alarm", {})
    entries = fresh.audit()
    assert [e["status"] for e in entries] == ["ok", "error", "denied"]
    for e in entries:
        assert set(e) == AUDIT_FIELDS
        assert e["user"] == AGENT
        assert e["server"] == "tmf642"
        assert e["request_id"] is None
        assert isinstance(e["ts"], str) and e["ts"].endswith("Z")
        assert e["session_id"]


async def test_submit_entries_carry_the_request_id(fresh):
    async with fresh.client(fresh.token("recommend")) as c:
        r = await c.call_tool("action_submit_action_request", {"request": REQUEST})
        assert r.structured_content["result"] == "no_change"
        with pytest.raises(ToolError, match="duplicate"):
            await c.call_tool("action_submit_action_request", {"request": REQUEST})
        await c.call_tool("action_job_status", {"request_id": "req-3107-0007"})
    entries = fresh.audit()
    assert [(e["tool"], e["status"], e["request_id"]) for e in entries] == [
        ("submit_action_request", "ok", "req-3107-0007"),
        ("submit_action_request", "error", "req-3107-0007"),
        ("job_status", "ok", None),
    ]
    assert len(fresh.runner.triggers) == 2


async def test_denied_submit_still_records_the_request_id(fresh):
    token = fresh.custom_token({"tmf642": ["list_alarms"]})
    async with fresh.client(token) as c:
        with pytest.raises(ToolError, match="^denied"):
            await c.call_tool("action_submit_action_request", {"request": REQUEST})
    entry = fresh.audit()[-1]
    assert (entry["tool"], entry["status"], entry["request_id"]) == ("submit_action_request", "denied", "req-3107-0007")
    assert fresh.runner.triggers == []


async def test_odd_request_ids_are_not_copied_into_the_audit(fresh):
    async with fresh.client(fresh.token("act")) as c:
        await c.call_tool("action_submit_action_request", {"request": {"request_id": "x" * 500}})
    assert fresh.audit()[-1]["request_id"] is None


def test_audit_endpoint_needs_the_admin_token(fresh):
    url = fresh.gateway_url + "/admin/audit"
    assert http_json("GET", url)[0] == 401
    assert http_json("GET", url, fresh.tokens["CLOSED_LOOP_READ_TOKEN"])[0] == 403
    assert http_json("GET", url, fresh.tokens["CLOSED_LOOP_GATEWAY_KEY"])[0] == 403
    assert http_json("POST", fresh.gateway_url + "/admin/reset", fresh.tokens["CLOSED_LOOP_READ_TOKEN"])[0] == 403
    status, body = http_json("GET", url + "?since=0", fresh.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
    assert status == 200 and body["entries"] == []
    assert http_json("GET", url + "?since=-1", fresh.tokens["CLOSED_LOOP_ADMIN_TOKEN"])[0] == 400


async def test_since_returns_only_newer_entries_and_reset_clears(fresh):
    async with fresh.client(fresh.token("act")) as c:
        await c.call_tool("tmf642_list_alarms", {})
        await c.call_tool("tmf639_list_resources", {})
    assert [e["server"] for e in fresh.audit(since=1)] == ["tmf639"]
    status, _ = http_json("POST", fresh.gateway_url + "/admin/reset", fresh.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
    assert status == 200
    assert fresh.audit() == []


async def test_audit_log_holds_no_tokens_or_arguments(fresh):
    token = fresh.token("act")
    async with fresh.client(token) as c:
        await c.call_tool("action_submit_action_request", {"request": REQUEST})
    blob = json.dumps(fresh.audit())
    assert token not in blob
    for value in fresh.tokens.values():
        assert value not in blob
    assert "write_low" not in blob


def test_audit_jsonl_file(tmp_path, monkeypatch):
    from gateway.audit import AuditLog

    path = tmp_path / "audit.jsonl"
    log = AuditLog(path=path)
    log.record(user="a", server="tmf642", tool="list_alarms", status="ok", request_id=None, session_id="s1")
    log.record(user=None, server=None, tool="x", status="denied", request_id=None, session_id=None)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["status"] for line in lines] == ["ok", "denied"]
    assert all(set(line) == AUDIT_FIELDS for line in lines)
    with pytest.raises(ValueError):
        log.record(user="a", server="tmf642", tool="t", status="maybe", request_id=None, session_id=None)
