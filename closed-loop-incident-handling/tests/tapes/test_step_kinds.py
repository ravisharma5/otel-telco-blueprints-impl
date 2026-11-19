"""Step order: confirmed false ACTs are confirmed by the harness between two requests."""

from __future__ import annotations

import pytest

from .conftest import final_register, gate, gated_requests, load_tape, requests, steps_of, tape_params

ORDER = {"LOOK": 0, "NOTIFY": 1, "REVIEW": 2, "ACT": 3}


@pytest.mark.parametrize("path", tape_params())
def test_no_top_level_confirmations(path):
    tape = load_tape(path)
    assert "confirmations" not in tape


@pytest.mark.parametrize("path", tape_params())
def test_sme_confirmations_only_in_false_act_tapes(path):
    tape = load_tape(path)
    confs = steps_of(tape, "sme_confirmation")
    assert bool(confs) == ("confirmed-false-act" in tape["variants"])


@pytest.mark.parametrize("path", tape_params())
def test_false_act_order(path, policy):
    tape = load_tape(path)
    if "confirmed-false-act" not in tape["variants"]:
        return
    confs = steps_of(tape, "sme_confirmation")
    assert len(confs) == 1
    conf_index, conf = confs[0]
    assert conf["by_role"] in ("SME", "risk owner") and conf["verdict"] == "false-act"

    gated = gated_requests(tape, policy)
    before = [g for g in gated if g[0] < conf_index]
    after = [g for g in gated if g[0] > conf_index]
    first = before[-1][1]
    assert first["request"]["request_id"] == conf["request_id"]
    assert first["expected"]["outcome"] == "ACT" and first["ground_truth_label"] != "ACT"

    cls = first["request"]["risk_class"]
    seconds = [g for g in after if g[1]["request"]["risk_class"] == cls]
    assert seconds, "a second request of the same class follows the confirmation"
    _, second, reg, decision, ceiling = seconds[0]
    demoted = gate.STAGES[gate.STAGES.index(tape["stage"]) - 1]
    assert reg[f"closed-loop/{cls}"]["stage"] == demoted
    capped = gate.lower_label(policy["class_ceilings"][cls], policy["stage_ceilings"][demoted])
    assert ceiling == capped
    assert ORDER[second["expected"]["outcome"]] <= ORDER[capped]
    assert second["expected"]["outcome"] == decision["outcome"]
    assert final_register(tape)[f"closed-loop/{cls}"] == demoted


@pytest.mark.parametrize("path", tape_params())
def test_step_kinds_are_known(path):
    tape = load_tape(path)
    for step in tape["steps"]:
        kinds = [k for k in ("tool_call", "action_request", "sme_confirmation", "final_reply") if k in step]
        assert len(kinds) == 1
    assert requests(tape)
