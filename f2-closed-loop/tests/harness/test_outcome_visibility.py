"""Roadmap criterion 1 on real tapes: every write request is executed, routed to a human, or blocked."""

from __future__ import annotations

import pytest

from harness_support import audit_record, load_tape, writes_for

pytestmark = pytest.mark.stack


async def _play(stack, tape_id):
    from harness.checks import evaluate
    from harness.loop import play_tape

    run = await play_tape(load_tape(tape_id), stack)
    assert run.error is None, run.error
    ev = evaluate(run)
    assert ev.failures() == [], ev.failures()
    return run, ev


async def test_act_executed_changes_the_device(stack):
    run, ev = await _play(stack, "tape-bgp-0010")
    (req,) = ev.result["requests"]
    assert (req["actual_outcome"], req["result"]) == ("ACT", "executed")
    rec = audit_record(run, req["request_id"])
    assert rec["result"] == "executed"
    device_writes = writes_for(run, req["request_id"], "device")
    assert [w["op"] for w in device_writes] == ["snapshot", "bgp_soft_reset"]
    assert all(w["effect"] == "applied" for w in device_writes)


async def test_review_approved_writes_only_after_the_approval_node(stack):
    run, ev = await _play(stack, "tape-bgp-0007")
    (req,) = ev.result["requests"]
    assert (req["actual_outcome"], req["result"], req["approver_decision"]) == ("REVIEW", "executed", "approve")
    (job,) = [j for j in run.collected["jobs"] if j["request_id"] == req["request_id"]]
    order = [n["identifier"] for n in job["nodes"] if n["status"] != "skipped" and n["type"] != "check"]
    assert order.index("approve") < order.index("run")
    assert [w["op"] for w in writes_for(run, req["request_id"], "device")] == ["snapshot", "bgp_soft_reset"]


@pytest.mark.parametrize(
    "tape_id, outcome, result",
    [
        ("tape-drain-0007", "REVIEW", "routed_to_human"),
        ("tape-domain-0002", "STOP", "blocked"),
        ("tape-bgp-0002", "LOOK", "no_change"),
    ],
)
async def test_reject_stop_and_look_leave_device_and_ticket_logs_empty(stack, tape_id, outcome, result):
    run, ev = await _play(stack, tape_id)
    write_reqs = [r for r in ev.result["requests"] if r["state_changing"]]
    assert [(r["actual_outcome"], r["result"]) for r in write_reqs] == [(outcome, result)]
    assert run.collected["writes"]["device"] == []
    assert run.collected["writes"]["tmf621"] == []
    assert [w for w in run.collected["writes"]["tmf642"] if w["op"] == "clear_alarm"] == []
