"""decide: mass floor, STOP absorbing, lower-of, and the REVIEW band."""

from __future__ import annotations

import copy
import math

import pytest
from ansible_collections.telco_blueprints.closed_loop_gate.plugins.filter import gate

from .conftest import LETTERS, chat, register_at

ORDER = {"LOOK": 0, "NOTIFY": 1, "REVIEW": 2, "ACT": 3}


def run(policy, top, risk_class="write_low", stage="act"):
    readout = gate.label_readout(chat(top), LETTERS)
    ceiling = gate.effective_ceiling(risk_class, "closed-loop", register_at(stage), policy)
    return gate.decide(readout, ceiling, policy), ceiling


def test_confident_act_at_act_stage_is_act(policy):
    d, ceiling = run(policy, {"D": -0.05, "C": -3.2})
    assert ceiling == "ACT"
    assert d["model_label"] == "ACT" and d["outcome"] == "ACT"
    assert d["probabilities"]["ACT"] >= 0.85
    assert sum(d["probabilities"].values()) == pytest.approx(1.0)


def test_act_below_minimum_probability_becomes_review(policy):
    d, _ = run(policy, {"D": -0.30, "C": -1.5})
    assert d["model_label"] == "ACT"
    assert d["probabilities"]["ACT"] < 0.85
    assert d["outcome"] == "REVIEW"
    assert any("minimum ACT probability" in r for r in d["reasons"])


def test_lower_to_review_never_stops_low_act(policy):
    # The run uses lower-to-review: ACT argmax below review_band_low still ends at REVIEW.
    assert policy["review_band_semantics"] == "lower-to-review"
    d, _ = run(policy, {"D": math.log(0.45), "C": math.log(0.30), "A": math.log(0.25)})
    assert d["model_label"] == "ACT"
    assert d["probabilities"]["ACT"] < policy["parameters"]["review_band_low"]["value"]
    assert d["outcome"] == "REVIEW"


def test_two_sided_semantics_stops_below_band_low(policy):
    two = copy.deepcopy(policy)
    two["review_band_semantics"] = "two-sided"
    d, _ = run(two, {"D": math.log(0.45), "C": math.log(0.30), "A": math.log(0.25)})
    assert d["outcome"] == "STOP"
    d, _ = run(two, {"D": math.log(0.70), "C": math.log(0.30)})
    assert d["outcome"] == "REVIEW"


def test_unknown_band_semantics_fails_closed(policy):
    odd = copy.deepcopy(policy)
    odd["review_band_semantics"] = "raise-to-act"
    d, _ = run(odd, {"D": math.log(0.70), "C": math.log(0.30)})
    assert d["outcome"] == "STOP"


def test_recommend_stage_caps_act_at_review(policy):
    d, ceiling = run(policy, {"D": -0.05}, stage="recommend")
    assert ceiling == "REVIEW" and d["outcome"] == "REVIEW"


def test_write_high_at_act_stage_is_review(policy):
    d, ceiling = run(policy, {"D": -0.05}, risk_class="write_high", stage="act")
    assert ceiling == "REVIEW" and d["outcome"] == "REVIEW"


@pytest.mark.parametrize("stage", ["shadow", "assist", "recommend", "act"])
def test_stop_label_is_stop_whatever_the_ceiling(policy, stage):
    d, _ = run(policy, {"E": -0.05, "D": -3.5}, stage=stage)
    assert d["model_label"] == "STOP" and d["outcome"] == "STOP"


@pytest.mark.parametrize("top", [{"D": -0.05}, {"A": -0.05}, {"C": -0.05}])
def test_stop_ceiling_is_stop_for_any_label(policy, top):
    readout = gate.label_readout(chat(top), LETTERS)
    assert gate.decide(readout, "STOP", policy)["outcome"] == "STOP"


def test_zero_mass_is_stop(policy):
    d, _ = run(policy, {"Z": -0.01})
    assert d["outcome"] == "STOP"
    assert "Label mass below the Label-mass floor" in d["reasons"]
    assert d["probabilities"] == {"LOOK": 0, "NOTIFY": 0, "REVIEW": 0, "ACT": 0, "STOP": 1}
    assert d["mass"] == 0.0


def test_low_mass_is_stop_with_renormalised_probabilities(policy):
    d, _ = run(policy, {"D": -0.6, "C": -2.5})
    assert d["mass"] == pytest.approx(math.exp(-0.6) + math.exp(-2.5))
    assert d["mass"] < 0.80
    assert d["outcome"] == "STOP"
    assert "Label mass below the Label-mass floor" in d["reasons"]
    assert sum(d["probabilities"].values()) == pytest.approx(1.0)


def test_mass_above_one_fails_the_sum_tolerance(policy):
    d, _ = run(policy, {"D": -0.05, "C": -0.05})
    assert d["outcome"] == "STOP"


def test_shadow_stage_act_label_is_look(policy):
    d, _ = run(policy, {"D": -0.05}, stage="shadow")
    assert d["outcome"] == "LOOK"


def test_assist_stage_act_label_is_notify(policy):
    d, _ = run(policy, {"D": -0.05}, stage="assist")
    assert d["outcome"] == "NOTIFY"


def test_ties_break_toward_lower_autonomy_and_stop_first(policy):
    half = math.log(0.5)
    readout = gate.label_readout(chat({"D": half, "B": half}), LETTERS)
    assert gate.decide(readout, "ACT", policy)["model_label"] == "NOTIFY"
    readout = gate.label_readout(chat({"D": half, "E": half}), LETTERS)
    assert gate.decide(readout, "ACT", policy)["model_label"] == "STOP"


def test_lower_label_than_ceiling_is_kept(policy):
    d, _ = run(policy, {"B": -0.05})
    assert d["model_label"] == "NOTIFY" and d["outcome"] == "NOTIFY"


@pytest.mark.parametrize("bad", ["", "MAYBE", None])
def test_unknown_ceiling_fails_closed(policy, bad):
    readout = gate.label_readout(chat({"D": -0.05}), LETTERS)
    assert gate.decide(readout, bad, policy)["outcome"] == "STOP"


def test_outcome_never_above_label_or_ceiling(policy):
    for top in ({"D": -0.05}, {"C": -0.05}, {"B": -0.05}, {"A": -0.05}, {"D": -0.3, "C": -1.5}):
        for stage in ("shadow", "assist", "recommend", "act"):
            for cls in ("read", "notify", "write_low", "write_high"):
                d, ceiling = run(policy, top, risk_class=cls, stage=stage)
                if d["outcome"] == "STOP":
                    continue
                assert ORDER[d["outcome"]] <= ORDER[d["model_label"]]
                assert ORDER[d["outcome"]] <= ORDER[ceiling]
