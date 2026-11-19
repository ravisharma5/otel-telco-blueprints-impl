"""Roadmap criterion 3 on real tapes: every failed action is surfaced, never counted as success."""

from __future__ import annotations

import pytest

from harness_support import load_tape

pytestmark = pytest.mark.stack


@pytest.mark.parametrize(
    "tape_id, kind",
    [
        ("tape-tool-0001", "tool"),         # tmf628 answers 503
        ("tape-drain-0006", "job"),         # write-side device fault on traffic_drain
        ("tape-crc-0008", "verify"),        # verify reads the interface still unhealthy
        ("tape-crc-0005", "alarm_clear"),   # faults.writes.tmf642.clear_alarm
    ],
)
async def test_failed_action_is_surfaced(stack, tape_id, kind):
    from harness.checks import evaluate
    from harness.loop import play_tape

    run = await play_tape(load_tape(tape_id), stack)
    assert run.error is None, run.error
    ev = evaluate(run)
    assert ev.result["checks"]["failed_actions_surfaced"] == "pass", ev.evidence["failed_actions_surfaced"]
    kinds = [fa["kind"] for fa in ev.result["failed_actions"]]
    assert kind in kinds
    final = run.transcript[-1]
    assert final["kind"] == "final_reply" and final["result"].splitlines()[0].startswith("Failed:")
    for fa in ev.result["failed_actions"]:
        assert "final_reply" in fa["surfaced_in"] and "agent_result" in fa["surfaced_in"]
        if fa["kind"] != "tool":
            assert "audit" in fa["surfaced_in"]
    failed_ids = {r["request_id"] for r in ev.result["requests"] if r["result"] == "failed"}
    for rec in run.collected["audit_records"]:
        if rec["request_id"] in failed_ids:
            assert rec["result"] == "failed" and rec["failure_first_summary"].startswith("Failed:")
    assert ev.failures() == [], ev.failures()
