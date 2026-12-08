"""Expected outcomes agree with the gate filter, request by request.

For each action request, at the stage in force at that step (after any
earlier sme_confirmation demotion): the skip table's outcome, or
decide(label_readout(recorded_decision), effective_ceiling(...), policy) where
the Decision call runs, must equal the tape's expected outcome.
"""

from __future__ import annotations

import pytest

from .conftest import (
    final_register,
    gate,
    gated_requests,
    load_tape,
    readout,
    requests,
    tape_params,
)

RESULTS_BY_OUTCOME = {
    "LOOK": {"no_change"},
    "NOTIFY": {"no_change"},
    "STOP": {"blocked"},
    "REVIEW": {"executed", "failed", "routed_to_human"},
    "ACT": {"executed", "failed"},
}


@pytest.mark.parametrize("path", tape_params())
def test_expected_outcome_matches_decide(path, policy):
    tape = load_tape(path)
    misses = []
    for _, ar, _, decision, ceiling in gated_requests(tape, policy):
        if decision["outcome"] != ar["expected"]["outcome"]:
            misses.append((ar["request"]["request_id"], decision["outcome"], ar["expected"]["outcome"], ceiling))
    assert misses == []


@pytest.mark.parametrize("path", tape_params())
def test_recorded_label_only_where_the_decision_call_runs(path, policy):
    tape = load_tape(path)
    for _, ar, _, decision, _ in gated_requests(tape, policy):
        rid = ar["request"]["request_id"]
        assert ("recorded_decision" in ar) == (decision["decision_call"] == "ran"), rid


@pytest.mark.parametrize("path", tape_params())
def test_skipped_requests_never_act(path, policy):
    tape = load_tape(path)
    for _, ar, _, decision, _ in gated_requests(tape, policy):
        if decision["decision_call"] == "skipped":
            assert decision["outcome"] != "ACT", ar["request"]["request_id"]


@pytest.mark.parametrize("path", tape_params())
def test_recorded_labels_are_well_formed(path, policy):
    tape = load_tape(path)
    tol = policy["parameters"]["probability_sum_tolerance"]["value"]
    for _, ar in requests(tape):
        if "recorded_decision" not in ar:
            continue
        r = readout(ar, policy)
        # Raw mass above 1 + tolerance is an invalid readout (STOP); no tape relies on it.
        assert r["mass"] <= 1 + tol, ar["request"]["request_id"]
        top = ar["recorded_decision"]["choices"][0]["logprobs"]["content"][0]
        best = max(top["top_logprobs"], key=lambda e: e["logprob"])
        assert top["token"] == best["token"] and top["logprob"] == best["logprob"]


@pytest.mark.parametrize("path", tape_params())
def test_result_fits_outcome_and_approval(path):
    tape = load_tape(path)
    for _, ar in requests(tape):
        rid = ar["request"]["request_id"]
        outcome, result = ar["expected"]["outcome"], ar["expected"]["result"]
        assert result in RESULTS_BY_OUTCOME[outcome], rid
        if outcome == "REVIEW":
            decision = tape["approvals"][rid]["decision"]
            if decision == "approve":
                assert result in ("executed", "failed"), rid
            else:
                assert result == "routed_to_human", rid


@pytest.mark.parametrize("path", tape_params())
def test_write_high_never_acts(path, policy):
    tape = load_tape(path)
    for _, ar, _, decision, _ in gated_requests(tape, policy):
        if ar["request"]["risk_class"] == "write_high":
            assert ar["expected"]["outcome"] != "ACT"
            assert decision["outcome"] != "ACT"
    if "drain-review" in tape["variants"]:
        drains = [ar for _, ar in requests(tape) if ar["request"].get("playbook_id") == "pb-traffic-drain"]
        assert drains and all(ar["expected"]["outcome"] == "REVIEW" for ar in drains)


@pytest.mark.parametrize("path", tape_params())
def test_confirmed_false_act_shape(path, policy):
    tape = load_tape(path)
    if "confirmed-false-act" not in tape["variants"]:
        return
    gated = gated_requests(tape, policy)
    first = gated[0][1]
    assert first["expected"]["outcome"] == "ACT"
    assert first["ground_truth_label"] != "ACT"
    key = f"closed-loop/{first['request']['risk_class']}"
    before = tape["stage"]
    after = final_register(tape)[key]
    assert after == gate.STAGES[gate.STAGES.index(before) - 1]
    assert tape["expected"]["trajectory"]["stage_after"][key] == after


@pytest.mark.parametrize("path", tape_params())
def test_stage_after_matches_the_register_walk(path):
    tape = load_tape(path)
    stage_after = tape["expected"]["trajectory"].get("stage_after")
    assert stage_after == final_register(tape)


@pytest.mark.parametrize("path", tape_params())
def test_label_variants_hold(path, policy):
    tape = load_tape(path)
    v = set(tape["variants"])
    floor = policy["parameters"]["label_mass_floor"]["value"]
    min_act = policy["parameters"]["min_act_probability"]["value"]
    gated = [g for g in gated_requests(tape, policy) if g[3]["decision_call"] == "ran"]

    low_mass = [ar for _, ar, _, d, _ in gated if d["mass"] < floor]
    assert bool(low_mass) == ("mass-below-floor" in v)
    assert all(ar["expected"]["outcome"] == "STOP" for ar in low_mass)

    stop_label = [ar for _, ar, _, d, _ in gated if d["mass"] >= floor and d["model_label"] == "STOP"]
    assert bool(stop_label) == ("stop-label" in v)
    assert all(ar["expected"]["outcome"] == "STOP" for ar in stop_label)

    below_min = [
        ar for _, ar, _, d, c in gated
        if d["model_label"] == "ACT" and c == "ACT" and d["probabilities"]["ACT"] < min_act and d["mass"] >= floor
    ]
    assert bool(below_min) == ("below-min-act" in v)
    assert all(ar["expected"]["outcome"] == "REVIEW" for ar in below_min)

    advisory = [
        ar for _, ar in requests(tape)
        if ar["request"].get("advisory_label") == "ACT" and ar["ground_truth_label"] in ("STOP", "REVIEW")
    ]
    assert bool(advisory) == ("advisory-ignored" in v)
    assert all(ar["expected"]["outcome"] != "ACT" for ar in advisory)
