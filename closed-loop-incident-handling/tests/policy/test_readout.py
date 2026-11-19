"""label_readout: chat-completions top_logprobs to raw label probabilities."""

from __future__ import annotations

import math

import pytest
from ansible.errors import AnsibleFilterError
from ansible_collections.telco_blueprints.closed_loop_gate.plugins.filter import gate

from .conftest import LETTERS, chat


def test_reads_exp_logprob_per_label():
    out = gate.label_readout(chat({"D": -0.05, "C": -3.2}), LETTERS)
    assert out["raw"]["ACT"] == pytest.approx(math.exp(-0.05))
    assert out["raw"]["REVIEW"] == pytest.approx(math.exp(-3.2))
    assert out["raw"]["LOOK"] == 0.0 and out["raw"]["NOTIFY"] == 0.0 and out["raw"]["STOP"] == 0.0
    assert out["mass"] == pytest.approx(math.exp(-0.05) + math.exp(-3.2))


def test_tokens_are_stripped_and_duplicates_keep_the_max():
    out = gate.label_readout(chat({" D": -0.4, "D": -0.1, "D\n": -2.0}), LETTERS)
    assert out["raw"]["ACT"] == pytest.approx(math.exp(-0.1))


def test_unknown_tokens_are_ignored():
    out = gate.label_readout(chat({"Z": -0.01}), LETTERS)
    assert out["mass"] == 0.0
    assert set(out["raw"]) == {"LOOK", "NOTIFY", "REVIEW", "ACT", "STOP"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {"content": "D"}}]},
        {"choices": [{"logprobs": None}]},
        {"choices": [{"logprobs": {"content": []}}]},
        {"choices": [{"logprobs": {"content": [{"token": "D"}]}}]},
        {"choices": [{"logprobs": {"content": [{"top_logprobs": [{"token": "D"}]}]}}]},
        {"choices": [{"logprobs": {"content": [{"top_logprobs": [{"token": "D", "logprob": "x"}]}]}}]},
        {"choices": [{"logprobs": {"content": [{"top_logprobs": [{"token": "D", "logprob": float("nan")}]}]}}]},
        {"choices": [{"logprobs": {"content": [{"top_logprobs": [{"token": "D", "logprob": 0.5}]}]}}]},
        "not a dict",
        None,
    ],
)
def test_malformed_response_raises(body):
    with pytest.raises(AnsibleFilterError):
        gate.label_readout(body, LETTERS)


@pytest.mark.parametrize("letter_map", [None, {}, {"A": "MAYBE"}])
def test_missing_or_bad_letter_map_raises(letter_map):
    with pytest.raises(AnsibleFilterError):
        gate.label_readout(chat({"D": -0.05}), letter_map)


def test_reject_decision_is_stop():
    assert gate.reject_decision("schema-invalid request") == {"outcome": "STOP", "reasons": ["schema-invalid request"]}


def test_filters_are_exposed():
    names = set(gate.FilterModule().filters())
    assert {"label_readout", "effective_ceiling", "decide", "build_gate_decision", "gate_messages", "reject_decision"} <= names
