"""check_outcome.yml and approval_offline.yml behave like AAP nodes; the inline predicate matches the playbook."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
import yaml

from wf_support import GRAPH_CHECKS

LABELS = ("LOOK", "NOTIFY", "REVIEW", "ACT", "STOP")
REQUEST_ID = "req-3107-0001"


def _check_vars(spec: dict, outcome) -> dict:
    ev = dict(spec)
    ev["gate_outcome"] = outcome
    return ev


@pytest.mark.parametrize(
    "spec,outcome,ok",
    [
        ({"expect": "REVIEW"}, "REVIEW", True),
        ({"expect": "REVIEW"}, "ACT", False),
        ({"expect_any": ["LOOK", "STOP"]}, "STOP", True),
        ({"expect_any": ["LOOK", "STOP"]}, "NOTIFY", False),
    ],
)
def test_check_outcome(spec, outcome, ok, run_playbook):
    res = run_playbook("check_outcome.yml", _check_vars(spec, outcome))
    assert (res.rc == 0) is ok, res.stdout
    if not ok:
        assert "branch not taken" in res.stdout


def test_check_outcome_missing_gate_outcome_fails(run_playbook):
    res = run_playbook("check_outcome.yml", {"expect": "ACT"})
    assert res.rc != 0


def test_check_outcome_has_one_task():
    from wf_support import ANSIBLE_DIR

    plays = yaml.safe_load((ANSIBLE_DIR / "check_outcome.yml").read_text(encoding="utf-8"))
    assert len(plays) == 1 and len(plays[0]["tasks"]) == 1
    assert plays[0]["gather_facts"] is False


def test_check_parity(run_playbook):
    from runner.checks import check_predicate

    specs = [spec for _, spec in GRAPH_CHECKS]
    assert len(specs) == 4
    cases = [(spec, outcome) for spec in specs for outcome in LABELS]
    assert len(cases) == 20
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda c: run_playbook("check_outcome.yml", _check_vars(*c)), cases))
    for (spec, outcome), res in zip(cases, results):
        inline = check_predicate(spec.get("expect"), spec.get("expect_any"), outcome)
        assert inline is (res.rc == 0), (spec, outcome, res.rc)


def test_check_predicate_edges():
    from runner.checks import check_predicate

    assert check_predicate("ACT", None, "ACT") is True
    assert check_predicate(None, ["LOOK", "STOP"], "LOOK") is True
    assert check_predicate("ACT", None, None) is False
    assert check_predicate("ACT", None, "") is False
    assert check_predicate(None, None, "ACT") is False
    assert check_predicate("ACT", None, "act") is False


def _approval_vars(inbox, required="approver", role="approver") -> dict:
    return {
        "inbox_url": inbox.url,
        "gate_decision": {"request_id": REQUEST_ID, "outcome": "REVIEW", "required_approver": required},
        "required_approver": required,
        "approval_role": role,
        "decision_timeout_s": 5,
    }


def _approval(decision: str, role: str = "approver") -> dict:
    return {"decided_by_role": role, "decision": decision, "decided_at": "2026-11-09T10:20:00Z"}


def test_approval_offline_approve(inbox, run_playbook, tokens):
    inbox.load(approvals={REQUEST_ID: _approval("approve")})
    res = run_playbook("approval_offline.yml", _approval_vars(inbox))
    assert res.rc == 0, res.stdout
    assert res.artifacts["approval"] == {"role": "approver", "decision": "approve", "decided_at": "2026-11-09T10:20:00Z"}
    for value in tokens.values():
        assert value not in res.stdout


def test_approval_offline_reject(inbox, run_playbook):
    inbox.load(approvals={REQUEST_ID: _approval("reject")})
    res = run_playbook("approval_offline.yml", _approval_vars(inbox))
    assert res.rc != 0
    assert res.artifacts["approval"]["decision"] == "reject"


def test_approval_offline_wrong_role(inbox, run_playbook):
    inbox.load(approvals={REQUEST_ID: _approval("approve", role="SME")})
    res = run_playbook("approval_offline.yml", _approval_vars(inbox))
    assert res.rc != 0
    assert (res.artifacts.get("approval") or {}).get("decision") != "approve"


def test_approval_offline_role_not_required(inbox, run_playbook):
    """An approval against a gate decision that names no approver never passes."""
    inbox.load(approvals={REQUEST_ID: _approval("approve")})
    res = run_playbook("approval_offline.yml", _approval_vars(inbox, required=None))
    assert res.rc != 0


def test_approval_offline_missing_is_timeout(inbox, run_playbook):
    inbox.load(approvals={})
    res = run_playbook("approval_offline.yml", _approval_vars(inbox))
    assert res.rc != 0
    assert res.artifacts["approval"]["decision"] == "timeout"
    assert res.artifacts["approval"]["role"] == "approver"


def test_approval_offline_recorded_timeout(inbox, run_playbook):
    inbox.load(approvals={REQUEST_ID: _approval("timeout")})
    res = run_playbook("approval_offline.yml", _approval_vars(inbox))
    assert res.rc != 0
    assert res.artifacts["approval"]["decision"] == "timeout"
