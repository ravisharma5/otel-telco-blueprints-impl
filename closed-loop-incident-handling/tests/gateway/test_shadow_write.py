"""Shadow stage: the agent may submit, but an ACT-labelled request ends as LOOK.

The shadow stage keeps submit_action_request (so the run records what the
agent would have done); the gate's stage ceiling, not the role file, keeps it
from changing anything. This drives the real runner (offline workflow, test
stand-in jobs) through the gateway and the action-request server.
"""

from __future__ import annotations

import contextlib
import dataclasses
import math
from pathlib import Path

import pytest

from gw_support import http_json, random_tokens, serve_app, tool_path

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PROJECT = CLOSED_LOOP_ROOT / "tests" / "workflow" / "fixtures" / "project"
RID = "req-3107-0042"
REQUEST = {
    "kind": "action_request",
    "schema_version": "1",
    "request_id": RID,
    "correlation_id": "inc-3107",
    "submitted_at": "2026-11-09T10:15:00Z",
    "agent_identity": "noc-triage-agent",
    "capability": "router.restart_interface",
    "risk_class": "write_low",
    "proposed_step": {"summary": "Restart interface eth0 on router pe7", "parameters": {"device": "pe7", "interface": "eth0"}},
    "evidence_bundle": {
        "observed": ["eth0 on pe7 shows rising CRC errors since 09:58"],
        "conclusion_strength": "correlated",
        "existing_ticket": None,
        "recent_change": None,
    },
    "state_changing": True,
    "playbook_id": "pb-interface-restart",
    "advisory_label": "ACT",
}


def act_label() -> dict:
    top = [{"token": "D", "logprob": math.log(0.95)}, {"token": "C", "logprob": math.log(0.05)}]
    return {
        "id": "cmpl-0001",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "D"},
                "logprobs": {"content": [{"token": "D", "logprob": top[0]["logprob"], "top_logprobs": top}]},
                "finish_reason": "length",
            }
        ],
    }


@pytest.fixture
def shadow_stack(tmp_path):
    from mocks import audit as audit_mod
    from mocks import inbox as inbox_mod
    from runner.app import create_app as runner_app
    from runner.profile import load_profile

    tokens = random_tokens()
    with pytest.MonkeyPatch.context() as mp, contextlib.ExitStack() as es:
        for name, value in tokens.items():
            mp.setenv(name, value)
        inbox_url = es.enter_context(serve_app(inbox_mod.create_app()))
        audit_url = es.enter_context(serve_app(audit_mod.create_app()))

        def factory():
            prof = load_profile(CLOSED_LOOP_ROOT / "config" / "offline.yml")
            prof = dataclasses.replace(
                prof,
                services={**prof.services, "inbox_url": inbox_url, "audit_url": audit_url},
                tape_set_version="tapes-test-0001",
            )
            return runner_app(profile=prof, project_dir=FIXTURE_PROJECT, private_root=tmp_path)

        with tool_path(mp, tokens, runner_app_factory=factory) as s:
            s.urls["inbox"] = inbox_url
            # The default register: every risk class at shadow.
            status, body = http_json("POST", s.urls["runner"] + "/admin/reset", tokens["CLOSED_LOOP_ADMIN_TOKEN"], {})
            assert status == 200, body
            assert body["stage_register"]["closed-loop/write_low"]["stage"] == "shadow"
            status, body = http_json("POST", inbox_url + "/admin/load", tokens["CLOSED_LOOP_ADMIN_TOKEN"], {"labels": {RID: act_label()}})
            assert status == 200, body
            yield s


async def test_shadow_act_label_ends_as_look_with_no_device_write(shadow_stack):
    s = shadow_stack
    async with s.client(s.token("shadow")) as c:
        names = {t.name for t in await c.list_tools()}
        assert "action_submit_action_request" in names
        result = await c.call_tool("action_submit_action_request", {"request": REQUEST})
        jobs = await c.call_tool("action_job_status", {"request_id": RID})
    body = result.structured_content
    assert body["outcome"] == "LOOK"
    assert body["result"] == "no_change"
    assert body["failure_first_summary"].startswith("No change: gate outcome LOOK")
    # Write-request visibility: the request is recorded, ends as no change, and
    # no execution node ran.
    [job] = jobs.structured_content["jobs"]
    assert job["request_id"] == RID and job["outcome"] == "LOOK"
    ran = {n["identifier"] for n in job["nodes"] if n["status"] != "skipped"}
    assert not ran & {"run", "verify", "rollback", "clear_alarm", "approve"}
    assert s.writes("device") == []
    entry = [e for e in s.audit() if e["tool"] == "submit_action_request"][-1]
    assert (entry["status"], entry["request_id"]) == ("ok", RID)
