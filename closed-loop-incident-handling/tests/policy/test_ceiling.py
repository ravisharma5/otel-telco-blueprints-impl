"""effective_ceiling: lower of the class ceiling and the stage ceiling."""

from __future__ import annotations

import copy

import pytest
from ansible_collections.telco_blueprints.closed_loop_gate.plugins.filter import gate

from .conftest import register_at

EXPECTED = {
    # (risk_class, stage): ceiling under the run policy
    ("write_low", "shadow"): "LOOK",
    ("write_low", "assist"): "NOTIFY",
    ("write_low", "recommend"): "REVIEW",
    ("write_low", "act"): "ACT",
    ("write_high", "shadow"): "LOOK",
    ("write_high", "assist"): "NOTIFY",
    ("write_high", "recommend"): "REVIEW",
    ("write_high", "act"): "REVIEW",
    ("notify", "act"): "NOTIFY",
    ("notify", "shadow"): "LOOK",
    ("read", "act"): "LOOK",
}


@pytest.mark.parametrize(("risk_class", "stage"), sorted(EXPECTED))
def test_lower_of_class_and_stage(policy, risk_class, stage):
    assert gate.effective_ceiling(risk_class, "closed-loop", register_at(stage), policy) == EXPECTED[(risk_class, stage)]


def test_write_high_never_above_review_even_if_policy_says_act(policy):
    loose = copy.deepcopy(policy)
    loose["class_ceilings"]["write_high"] = "ACT"
    assert gate.effective_ceiling("write_high", "closed-loop", register_at("act"), loose) == "REVIEW"


def test_missing_register_entry_fails_closed(policy):
    assert gate.effective_ceiling("write_low", "f9", register_at("act"), policy) == "STOP"


def test_unknown_class_or_stage_fails_closed(policy):
    assert gate.effective_ceiling("delete_all", "closed-loop", register_at("act"), policy) == "STOP"
    bad = register_at("act")
    bad["closed-loop/write_low"]["stage"] = "autopilot"
    assert gate.effective_ceiling("write_low", "closed-loop", bad, policy) == "STOP"

