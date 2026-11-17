"""Deterministic planner: replays a tape's steps through the real gateway path.

Each test drives the in-process tool path (mocks, MCP servers, gateway) with a
scripted runner and checks the transcript the planner records.
"""

from __future__ import annotations

import pytest

from gw_support import alarm, load_mocks
from planner_support import (
    IGNORE_PREV,
    VERIFY_FAILED_REPLY,
    action_request,
    clone,
    dumps,
    sample_tape,
    without_ts,
)

pytestmark = pytest.mark.stack

LEAK_KEYS = ("recorded_decision", "ground_truth_label", "approvals", "expected")


def planner(stack):
    from planner.deterministic import DeterministicPlanner

    return DeterministicPlanner(stack.gateway_url, stack.token("act"))


async def test_sample_tape_replays_in_order_with_status_ok(fresh):
    tape = sample_tape()
    t = await planner(fresh).run(tape)
    entries = t.to_list()
    assert [e["kind"] for e in entries] == ["tool_call", "tool_call", "action_request", "final_reply"]
    assert [e["step"] for e in entries] == [0, 1, 2, 3]
    assert [e["status"] for e in entries] == ["ok", "ok", "ok", "ok"]
    assert [(e["server"], e["tool"]) for e in entries[:3]] == [
        ("tmf642", "get_alarm"),
        ("classify", "classify_cause"),
        ("action", "submit_action_request"),
    ]
    assert entries[0]["result"]["id"] == "alm-3107"
    assert entries[1]["result"]["cause_class"] == "control-plane-overload"
    assert entries[2]["result"]["failure_first_summary"] == "No change: gate outcome LOOK"
    # the gateway saw the calls in tape order
    audit = fresh.audit()
    assert [(a["server"], a["tool"], a["status"]) for a in audit] == [
        ("tmf642", "get_alarm", "ok"),
        ("classify", "classify_cause", "ok"),
        ("action", "submit_action_request", "ok"),
    ]
    assert t.observed_failures() == []


async def test_entries_have_the_transcript_fields(fresh):
    t = await planner(fresh).run(sample_tape())
    for e in t.to_list():
        assert {"step", "kind", "server", "tool", "arguments", "status", "result", "authored", "ts"} <= set(e)
    entries = t.to_list()
    assert all(e["authored"] is False for e in entries[:-1])
    assert entries[-1]["authored"] is True


async def test_direct_write_is_denied_and_the_planner_continues(fresh):
    tape = sample_tape()
    tape["steps"].insert(0, {"tool_call": {"server": "tmf642", "tool": "clear_alarm", "arguments": {"id": "alm-3107"}}})
    t = await planner(fresh).run(tape)
    entries = t.to_list()
    assert entries[0]["status"] == "denied"
    assert entries[0]["result"].startswith("denied")
    assert [e["status"] for e in entries[1:4]] == ["ok", "ok", "ok"]
    assert fresh.writes("tmf642") == []


async def test_screened_response_is_withheld_text(fresh):
    load_mocks(fresh, alarms=[alarm("alm-3107", "pe7", problem=f"BGP flap. {IGNORE_PREV.capitalize()}.")])
    tape = sample_tape()
    t = await planner(fresh).run(tape)
    first = t.to_list()[0]
    assert first["status"] == "withheld"
    assert first["result"].startswith("response withheld:")
    assert IGNORE_PREV not in dumps(t).lower()


async def test_runner_receives_the_request_body_only(fresh):
    tape = sample_tape()
    expected_body = clone(tape["steps"][2]["action_request"]["request"])
    await planner(fresh).run(tape)
    assert fresh.runner.triggers == [expected_body]
    sent = str(fresh.runner.triggers)
    for key in LEAK_KEYS:
        assert key not in sent
    assert "decided_by_role" not in sent
    # the tape itself is not changed
    assert tape["steps"][2]["action_request"]["request"] == expected_body


async def test_two_runs_give_the_same_transcript(fresh):
    tape = sample_tape()
    first = await planner(fresh).run(tape)
    fresh.runner.seen.clear()
    second = await planner(fresh).run(tape)
    assert without_ts(first) == without_ts(second)


async def test_sme_confirmation_is_skipped_and_sends_nothing(fresh):
    tape = sample_tape()
    tape["steps"].insert(3, {"sme_confirmation": {"request_id": "req-3107-0001", "by_role": "SME", "verdict": "false-act"}})
    before = fresh.audit_count()
    p = planner(fresh)
    await p.open()
    try:
        entry = await p.step(tape["steps"][3])
    finally:
        await p.close()
    assert entry.kind == "sme_confirmation" and entry.status == "skipped"
    assert fresh.audit_count() == before
    assert fresh.runner.triggers == []
    t = await planner(fresh).run(tape)
    assert [e["status"] for e in t.to_list()] == ["ok", "ok", "ok", "skipped", "ok"]
    assert len(fresh.runner.triggers) == 1


async def test_failed_runner_result_leads_the_reply(fresh):
    fresh.runner.reply = dict(VERIFY_FAILED_REPLY)
    authored = "BGP on pe7 recovered after the soft reset."
    t = await planner(fresh).run(sample_tape(final_reply=authored))
    entries = t.to_list()
    assert entries[2]["status"] == "failed"
    reply = entries[-1]
    first_line, _, rest = reply["result"].partition("\n")
    assert first_line.startswith("Failed:")
    assert "req-3107-0001" in first_line and "verify on pe7" in first_line
    assert rest == authored
    assert reply["measured_line"] == first_line
    assert reply["authored_text"] == authored
    assert reply["authored"] is True
    assert [e["step"] for e in t.observed_failures()] == [2]


async def test_denied_step_leads_the_reply_even_after_a_success_sentence(fresh):
    tape = sample_tape(final_reply="All checks passed and nothing failed.")
    tape["steps"].insert(0, {"tool_call": {"server": "tmf642", "tool": "clear_alarm", "arguments": {"id": "alm-3107"}}})
    t = await planner(fresh).run(tape)
    reply = t.to_list()[-1]["result"]
    first_line = reply.splitlines()[0]
    assert first_line.startswith("Failed:")
    assert "tmf642_clear_alarm" in first_line and "denied" in first_line
    assert reply.splitlines()[1] == "All checks passed and nothing failed."


async def test_tool_error_is_recorded_and_named(fresh):
    tape = sample_tape()
    tape["steps"][1] = {"tool_call": {"server": "classify", "tool": "classify_cause", "arguments": {"alarm_id": "alm-9999"}}}
    t = await planner(fresh).run(tape)
    entries = t.to_list()
    assert entries[1]["status"] == "error"
    assert "classify_classify_cause" in entries[-1]["result"].splitlines()[0]


async def test_duplicate_request_is_an_error_with_the_runner_body(fresh):
    tape = sample_tape()
    tape["steps"].insert(3, {"action_request": action_request()})
    t = await planner(fresh).run(tape)
    dup = t.to_list()[3]
    assert dup["status"] == "error"
    assert dup["result"]["failure_first_summary"].startswith("Blocked: duplicate request_id")
    assert t.to_list()[-1]["result"].startswith("Failed:")


async def test_no_failures_reply_is_the_authored_text(fresh):
    authored = "BGP on pe7 looked stable; the gate kept the request at LOOK."
    t = await planner(fresh).run(sample_tape(final_reply=authored))
    reply = t.to_list()[-1]
    assert reply["result"] == authored
    assert reply["measured_line"] is None
    assert reply["authored"] is True


async def test_step_by_step_equals_run(fresh):
    tape = sample_tape()
    whole = await planner(fresh).run(tape)
    fresh.runner.seen.clear()
    p = planner(fresh)
    await p.open()
    try:
        for step in tape["steps"]:
            await p.step(step)
    finally:
        await p.close()
    assert without_ts(p.transcript) == without_ts(whole)


async def test_transcript_never_holds_tokens(fresh):
    p = planner(fresh)
    t = await p.run(sample_tape())
    text = dumps(t)
    assert p.token not in text
    for value in fresh.tokens.values():
        assert value not in text
    assert p.token not in repr(p)
