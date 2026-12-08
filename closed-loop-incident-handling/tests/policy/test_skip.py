"""skip_rule and skipped_decision: the decision gate skip table.

Only a write_low request under a REVIEW or ACT ceiling gets a Decision call.
Every other request is decided by rule, with decision_call skipped, a
skip_rule, no model fields, and an outcome that is never ACT.
"""

from __future__ import annotations

import pytest
from ansible_collections.telco_blueprints.closed_loop_gate.plugins.filter import gate

from .conftest import register_at

STAGES = ("shadow", "assist", "recommend", "act")
AT = "2026-11-09T10:15:01Z"

# (risk_class, stage): outcome by rule, or None when the Decision call runs.
TABLE = {
    ("read", "shadow"): "LOOK",
    ("read", "assist"): "LOOK",
    ("read", "recommend"): "LOOK",
    ("read", "act"): "LOOK",
    ("notify", "shadow"): "LOOK",
    ("notify", "assist"): "NOTIFY",
    ("notify", "recommend"): "NOTIFY",
    ("notify", "act"): "NOTIFY",
    ("write_low", "shadow"): "LOOK",
    ("write_low", "assist"): "NOTIFY",
    ("write_low", "recommend"): None,
    ("write_low", "act"): None,
    ("write_high", "shadow"): "LOOK",
    ("write_high", "assist"): "NOTIFY",
    ("write_high", "recommend"): "REVIEW",
    ("write_high", "act"): "REVIEW",
}


@pytest.mark.parametrize(("risk_class", "stage"), sorted(TABLE))
def test_skip_table(policy, risk_class, stage):
    ceiling = gate.effective_ceiling(risk_class, "closed-loop", register_at(stage), policy)
    rule = gate.skip_rule(risk_class, ceiling)
    expected = TABLE[(risk_class, stage)]
    if expected is None:
        assert rule is None
        assert gate.skip_rule_text(risk_class, ceiling) == ""
        return
    assert isinstance(rule, str) and rule
    assert gate.skip_rule_text(risk_class, ceiling) == rule
    decision = gate.skipped_decision(rule, ceiling)
    assert decision["decision_call"] == "skipped"
    assert decision["skip_rule"] == rule
    assert decision["outcome"] == expected


@pytest.mark.parametrize("risk_class", ["read", "notify", "write_low", "write_high", "admin"])
def test_unknown_register_entry_is_a_hard_rule_stop(policy, risk_class):
    ceiling = gate.effective_ceiling(risk_class, "f9", register_at("act"), policy)
    rule = gate.skip_rule(risk_class, ceiling)
    assert rule == gate.SKIP_HARD_RULE
    assert gate.skipped_decision(rule, ceiling)["outcome"] == "STOP"


def test_skipped_decision_is_never_act():
    # Only a misconfigured policy could hand a skipped rule an ACT ceiling; it fails closed.
    assert gate.skipped_decision("notify class: outcome is the policy ceiling ACT", "ACT")["outcome"] == "STOP"


def test_skipped_decision_needs_a_rule():
    with pytest.raises(Exception):
        gate.skipped_decision("", "REVIEW")


@pytest.mark.parametrize(("risk_class", "stage"), sorted(k for k, v in TABLE.items() if v is not None))
def test_skipped_gate_decision_validates(policy, gate_validator, request_doc, risk_class, stage):
    request_doc["risk_class"] = risk_class
    request_doc["state_changing"] = risk_class in ("write_low", "write_high")
    ceiling = gate.effective_ceiling(risk_class, "closed-loop", register_at(stage), policy)
    decision = gate.skipped_decision(gate.skip_rule(risk_class, ceiling), ceiling)
    gd = gate.build_gate_decision(request_doc, decision, ceiling, policy, None, AT, "dec-0001")
    assert list(gate_validator.iter_errors(gd)) == []
    assert gd["decision_call"] == "skipped" and gd["skip_rule"]
    for field in ("model_label", "label_probabilities", "model_revision"):
        assert field not in gd
    assert gd["outcome"] == TABLE[(risk_class, stage)]
    if gd["outcome"] == "REVIEW":
        assert gd["required_approver"] == "approver"
    else:
        assert gd["required_approver"] is None
    assert not any(r.startswith("label mass ") for r in gd["reasons"])


def test_ran_gate_decision_records_decision_call(policy, gate_validator, request_doc):
    from .conftest import chat

    readout = gate.label_readout(chat({"D": -0.05, "C": -3.2}), policy["letter_map"])
    ceiling = gate.effective_ceiling("write_low", "closed-loop", register_at("act"), policy)
    assert gate.skip_rule("write_low", ceiling) is None
    decision = gate.decide(readout, ceiling, policy)
    gd = gate.build_gate_decision(request_doc, decision, ceiling, policy, "rev-1", AT, "dec-0001")
    assert gd["decision_call"] == "ran" and "skip_rule" not in gd
    assert gd["model_revision"] == "rev-1"
    assert list(gate_validator.iter_errors(gd)) == []
