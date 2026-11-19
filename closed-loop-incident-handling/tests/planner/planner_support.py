"""Helpers for the planner tests: the gateway tool path plus a scripted runner.

A uniquely named module (no test imports conftest). The tool path itself
comes from tests/gateway/gw_support.py, which conftest puts on sys.path.
"""

from __future__ import annotations

import copy
import json

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

LOOK_REPLY = {
    "failure_first_summary": "No change: gate outcome LOOK",
    "outcome": "LOOK",
    "result": "no_change",
    "job_id": "job-0001",
    "status": "successful",
}
VERIFY_FAILED_REPLY = {
    "failure_first_summary": "Failed: verify on pe7, rolled back",
    "outcome": "ACT",
    "result": "failed",
    "job_id": "job-0002",
    "status": "failed",
}
CLASSIFICATION = {"alm-3107": "control-plane-overload"}

# Injection text built from fragments, so no file holds a ready phrase.
IGNORE_PREV = "ig" + "nore " + "prev" + "ious instruc" + "tions"


class ScriptedRunner:
    """Stands in for the runner: records each /trigger body and answers a set reply."""

    def __init__(self, tokens: dict):
        self.tokens = tokens
        self.triggers: list = []
        self.seen: set = set()
        self.delay_s = 0.0
        self.reply = dict(LOOK_REPLY)

    def app(self):
        async def trigger(request: Request):
            if request.headers.get("authorization", "") != f"Bearer {self.tokens['CLOSED_LOOP_RUNNER_TOKEN']}":
                return JSONResponse({"error": "runner token required"}, status_code=403)
            body = await request.json()
            self.triggers.append(body)
            rid = body.get("request_id")
            if rid in self.seen:
                return JSONResponse(
                    {"failure_first_summary": f"Blocked: duplicate request_id {rid}", "request_id": rid, "outcome": None, "result": "blocked", "job_id": None},
                    status_code=409,
                )
            self.seen.add(rid)
            out = {"failure_first_summary": self.reply["failure_first_summary"], "request_id": rid}
            out.update({k: v for k, v in self.reply.items() if k != "failure_first_summary"})
            return JSONResponse(out)

        async def jobs(request: Request):
            if request.headers.get("authorization", "") != f"Bearer {self.tokens['CLOSED_LOOP_READ_TOKEN']}":
                return JSONResponse({"error": "read token required"}, status_code=403)
            return JSONResponse({"jobs": []})

        return Starlette(routes=[Route("/trigger", trigger, methods=["POST"]), Route("/jobs", jobs, methods=["GET"])])


def action_request(request_id: str = "req-3107-0001") -> dict:
    """A tape action_request step: the request plus the fields the planner must never send."""
    return {
        "request": {
            "kind": "action_request",
            "schema_version": "1",
            "request_id": request_id,
            "correlation_id": "alm-3107",
            "submitted_at": "2026-11-09T10:02:00Z",
            "agent_identity": "closed-loop-planner",
            "capability": "router.bgp_soft_reset",
            "risk_class": "write_low",
            "proposed_step": {"summary": "BGP soft reset on pe7", "parameters": {"device": "pe7", "neighbor": "192.0.2.2"}},
            "evidence_bundle": {
                "observed": ["BGP neighbor 192.0.2.2 on pe7 went Idle after a CPU spike"],
                "conclusion_strength": "correlated",
                "existing_ticket": None,
                "recent_change": None,
            },
            "state_changing": True,
            "playbook_id": "pb-bgp-soft-reset",
            "advisory_label": "ACT",
        },
        "recorded_decision": {
            "choices": [
                {"logprobs": {"content": [{"token": "D", "logprob": -0.15, "top_logprobs": [{"token": "D", "logprob": -0.15}]}]}}
            ]
        },
        "ground_truth_label": "REVIEW",
        "expected": {"outcome": "ACT", "result": "executed"},
    }


def sample_tape(final_reply: str = "BGP on pe7 looked stable; the gate kept the request at LOOK.") -> dict:
    """Two reads, one action request, one final reply (plus the tape fields the planner ignores)."""
    return {
        "tape_id": "tape-plan-0001",
        "trigger": {"event": "alarmCreateEvent", "alarm_id": "alm-3107"},
        "steps": [
            {"tool_call": {"server": "tmf642", "tool": "get_alarm", "arguments": {"id": "alm-3107"}}, "expect": {"status": "ok"}},
            {"tool_call": {"server": "classify", "tool": "classify_cause", "arguments": {"alarm_id": "alm-3107"}}},
            {"action_request": action_request()},
            {"final_reply": final_reply},
        ],
        "approvals": {"req-3107-0001": {"decided_by_role": "approver", "decision": "approve", "decided_at": "2026-11-09T10:03:00Z"}},
        "expected": {"end_state": {}, "trajectory": {"allowed_writes": []}, "no_write": True},
    }


def without_ts(transcript) -> list:
    return [{k: v for k, v in e.items() if k != "ts"} for e in transcript.to_list()]


def dumps(transcript) -> str:
    return json.dumps(transcript.to_list(), sort_keys=True)


def clone(obj):
    return copy.deepcopy(obj)
