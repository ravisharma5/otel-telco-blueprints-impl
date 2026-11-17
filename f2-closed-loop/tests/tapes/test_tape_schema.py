"""Every tape validates, and every request, tool, and playbook it names exists."""

from __future__ import annotations

import collections

import pytest

from .conftest import (
    NEVER_GRANTED,
    TAPE_IDS,
    load_tape,
    requests,
    steps_of,
    tape_params,
)


@pytest.mark.parametrize("path", tape_params())
def test_tape_validates_against_schema(path, tape_validator):
    tape = load_tape(path)
    errors = sorted(e.message for e in tape_validator.iter_errors(tape))
    assert errors == []


@pytest.mark.parametrize("path", tape_params())
def test_file_name_is_the_tape_id(path):
    tape = load_tape(path)
    assert path.stem == tape["tape_id"]


def test_tape_ids_are_unique():
    dupes = [t for t, n in collections.Counter(TAPE_IDS).items() if n > 1]
    assert dupes == []


@pytest.mark.parametrize("path", tape_params())
def test_requests_validate_against_the_gate_schema(path, request_validator):
    tape = load_tape(path)
    assert requests(tape), "every tape has at least one action request"
    for _, ar in requests(tape):
        errors = sorted(e.message for e in request_validator.iter_errors(ar["request"]))
        assert errors == [], ar["request"]["request_id"]


@pytest.mark.parametrize("path", tape_params())
def test_request_ids_are_unique_and_correlate_to_a_fixture_alarm(path):
    tape = load_tape(path)
    alarm_ids = {a["id"] for a in tape["fixtures"]["alarms"]}
    ids = [ar["request"]["request_id"] for _, ar in requests(tape)]
    assert len(ids) == len(set(ids))
    for _, ar in requests(tape):
        req = ar["request"]
        # The action jobs clear the alarm named by correlation_id.
        assert req["correlation_id"] in alarm_ids, req["request_id"]
        assert req["agent_identity"] == "noc-triage-agent"
    assert tape["trigger"]["alarm_id"] in alarm_ids


@pytest.mark.parametrize("path", tape_params())
def test_tool_calls_name_granted_tools(path, tool_roles):
    tape = load_tape(path)
    granted = tool_roles["agents"]["noc-triage-agent"]["stages"][tape["stage"]]
    for _, call in steps_of(tape, "tool_call"):
        server, tool = call["server"], call["tool"]
        if tool in granted.get(server, []):
            continue
        assert tool in NEVER_GRANTED, f"{server}_{tool} is neither granted nor a known direct write"
        assert "direct-write-denied" in tape["variants"], f"{server}_{tool} outside a direct-write-denied tape"


@pytest.mark.parametrize("path", tape_params())
def test_direct_write_attempts_expect_a_denial(path):
    tape = load_tape(path)
    for step in tape["steps"]:
        call = step.get("tool_call")
        if call and call["tool"] in NEVER_GRANTED:
            assert step.get("expect", {}).get("status") == "denied"


@pytest.mark.parametrize("path", tape_params())
def test_playbooks_are_approved_with_allowed_parameters(path, policy):
    tape = load_tape(path)
    approved = policy["approved_playbooks"]
    for _, ar in requests(tape):
        req = ar["request"]
        params = req["proposed_step"].get("parameters") or {}
        # Notify and audit jobs need a plain device name on every request.
        assert isinstance(params.get("device"), str) and params["device"], req["request_id"]
        pb = req.get("playbook_id")
        if req["risk_class"] in ("write_low", "write_high"):
            assert pb in approved, req["request_id"]
            assert approved[pb]["risk_class"] == req["risk_class"]
            assert set(params) == set(approved[pb]["params"]), req["request_id"]
        else:
            assert pb is None, req["request_id"]


@pytest.mark.parametrize("path", tape_params())
def test_approvals_match_review_requests(path):
    tape = load_tape(path)
    review_ids = {ar["request"]["request_id"] for _, ar in requests(tape) if ar["expected"]["outcome"] == "REVIEW"}
    assert set(tape["approvals"]) == review_ids
    for rid, approval in tape["approvals"].items():
        assert approval["decided_at"] > tape["fixed_time"], rid


@pytest.mark.parametrize("path", tape_params())
def test_one_final_reply_at_the_end(path):
    tape = load_tape(path)
    finals = steps_of(tape, "final_reply")
    assert len(finals) == 1
    assert finals[0][0] == len(tape["steps"]) - 1
    # The planner builds the measured "Failed:" line; authored text never repeats it.
    assert not finals[0][1].startswith("Failed:")
