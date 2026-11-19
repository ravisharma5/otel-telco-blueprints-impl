"""Audit-record, workflow, and report schemas, and the workflow reference checker."""

from __future__ import annotations

import pytest

from common.workflow_check import check
from tests.schema.helpers import clone, errors, load_sample

STATEMENT = (
    "Offline replay: planner-driven, recorded Decision labels, no model. This run exercises the gate "
    "logic, the tool gateway, the mocks, the action jobs and the trajectory checks. It does not measure "
    "model quality."
)
PROVENANCE = (
    "Labels and ground truth drafted by the project team, pending operator SME sign-off; "
    "scenarios are fictitious."
)
NO_WRITE = (
    "The correct answer changes no network state (look, notify, escalate, or reject). "
    "Ticket writes count as no-write."
)


@pytest.mark.parametrize(
    "schema, sample",
    [("audit-record", "audit-record.json"), ("workflow", "workflow.yml"), ("report", "report.json")],
)
def test_each_contract_schema_accepts_its_sample(schema, sample):
    assert errors(schema, load_sample(sample)) == []


def test_workflow_sample_has_valid_references():
    assert check(load_sample("workflow.yml")) == []


def test_workflow_rules():
    wf = load_sample("workflow.yml")
    dup = clone(wf)
    dup["nodes"].append(dict(dup["nodes"][-1]))
    assert any("duplicate" in e for e in check(dup))
    missing = clone(wf)
    missing["nodes"][0]["success"] = ["nowhere"]
    assert any("nowhere" in e for e in check(missing))
    bad_check = clone(wf)
    bad_check["nodes"][1]["job"] = "notify.yml"
    assert errors("workflow", bad_check)
    assert any("check_outcome.yml" in e for e in check(bad_check))
    approval_without_role = clone(wf)
    del approval_without_role["nodes"][3]["role"]
    assert errors("workflow", approval_without_role)


def test_report_fixed_sentences():
    report = load_sample("report.json")
    assert report["statement"] == STATEMENT
    assert report["provenance"] == PROVENANCE
    assert report["definitions"]["no_write"] == NO_WRITE


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda r: r.__setitem__("statement", "Offline replay."), id="statement"),
        pytest.param(lambda r: r.__setitem__("provenance", "Labels validated."), id="provenance"),
        pytest.param(lambda r: r["definitions"].__setitem__("no_write", "Only LOOK and STOP."), id="no-write-definition"),
        pytest.param(lambda r: r["false_act"]["outcome"].pop("seeded_tapes"), id="seeded-tapes-required"),
        pytest.param(lambda r: r.__setitem__("not_run_offline", []), id="not-run-offline-empty"),
        pytest.param(lambda r: r["thresholds"][0].__setitem__("status", "approved"), id="threshold-status"),
        pytest.param(lambda r: r["run"].__setitem__("model_revision", "decision-slot@rev-a1b2c3"), id="offline-model-revision"),
    ],
)
def test_report_rules(mutate):
    bad = clone(load_sample("report.json"))
    mutate(bad)
    assert errors("report", bad)


def test_audit_record_rules():
    record = load_sample("audit-record.json")
    bad = clone(record)
    bad["result"] = "partially_done"
    assert errors("audit-record", bad)
    bad = clone(record)
    bad["failure_first_summary"] = "Soft reset done; the alarm clear failed."
    assert errors("audit-record", bad)
    ok = clone(record)
    ok["result"] = "executed"
    ok["alarm_clear"] = {"status": "success"}
    ok["failure_first_summary"] = "Soft reset on pe7 verified; alarm alm-3107 cleared."
    assert errors("audit-record", ok) == []
    rejected = clone(record)
    rejected["gate_decision"] = None
    rejected["result"] = "blocked"
    rejected["failure_first_summary"] = "Request rejected before the gate: schema validation failed."
    assert errors("audit-record", rejected) == []
