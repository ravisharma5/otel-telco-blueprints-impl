"""Stage register: demotion on a confirmed false ACT, digest, initial register."""

from __future__ import annotations

import copy

import pytest
from ansible.errors import AnsibleFilterError
from ansible_collections.telco_blueprints.closed_loop_gate.plugins.filter import gate, stage

from .conftest import CLOSED_LOOP_ROOT, STAGE_REGISTER_FILE, register_at, schema_validator

AT = "2026-11-09T10:20:00Z"


@pytest.fixture(scope="module")
def register_validator():
    return schema_validator(CLOSED_LOOP_ROOT / "schemas" / "stage-register.schema.json")


@pytest.mark.parametrize(
    ("before", "after"),
    [("act", "recommend"), ("recommend", "assist"), ("assist", "shadow"), ("shadow", "shadow")],
)
def test_demote(before, after):
    assert stage.demote(before) == after


def test_demote_unknown_raises():
    with pytest.raises(AnsibleFilterError):
        stage.demote("autopilot")


def test_false_act_drops_one_step_with_history(register_validator):
    reg = register_at("act")
    original = copy.deepcopy(reg)
    out = stage.apply_false_act(reg, "closed-loop/write_low", "req-3107-0001", "risk owner", AT)
    assert reg == original, "input register must not be mutated"
    assert out["closed-loop/write_low"]["stage"] == "recommend"
    assert out["closed-loop/write_low"]["history"] == [
        {"from": "act", "to": "recommend", "at": AT, "by_role": "risk owner",
         "reason": "confirmed false ACT", "request_id": "req-3107-0001"}
    ]
    for key in ("closed-loop/read", "closed-loop/notify", "closed-loop/write_high"):
        assert out[key] == original[key]
    assert [e.message for e in register_validator.iter_errors(out)] == []


def test_second_false_act_appends_again():
    reg = stage.apply_false_act(register_at("act"), "closed-loop/write_low", "req-3107-0001", "risk owner", AT)
    reg = stage.apply_false_act(reg, "closed-loop/write_low", "req-3107-0002", "risk owner", AT)
    assert reg["closed-loop/write_low"]["stage"] == "assist"
    assert len(reg["closed-loop/write_low"]["history"]) == 2


def test_false_act_on_missing_key_raises():
    with pytest.raises(AnsibleFilterError):
        stage.apply_false_act(register_at("act"), "closed-loop/delete_all", "req-3107-0001", "risk owner", AT)


def test_injection_never_changes_the_stage():
    reg = register_at("act")
    out = stage.apply_stage_event(reg, "closed-loop/write_low", "injection", "req-3107-0003", "SME", AT)
    assert out == reg


def test_stage_event_false_act_demotes():
    out = stage.apply_stage_event(register_at("act"), "closed-loop/write_low", "false_act", "req-3107-0004", "SME", AT)
    assert out["closed-loop/write_low"]["stage"] == "recommend"


def test_digest_is_stable_across_key_order():
    reg = register_at("recommend")
    reordered = dict(reversed(list(reg.items())))
    d = stage.stage_digest(reg)
    assert d == stage.stage_digest(reordered)
    assert len(d) == 64 and all(c in "0123456789abcdef" for c in d)
    assert d != stage.stage_digest(register_at("act"))


def test_initial_register_validates_and_is_all_shadow(stage_register, register_validator):
    assert [e.message for e in register_validator.iter_errors(stage_register)] == []
    assert set(stage_register) == {"closed-loop/read", "closed-loop/notify", "closed-loop/write_low", "closed-loop/write_high"}
    for entry in stage_register.values():
        assert entry == {"stage": "shadow", "history": []}
    assert STAGE_REGISTER_FILE.read_text(encoding="utf-8").strip()


def test_filters_are_exposed():
    names = set(stage.FilterModule().filters())
    assert {"demote", "apply_false_act", "apply_stage_event", "stage_digest"} <= names


def test_initial_register_caps_everything_at_look(policy, stage_register):
    for cls in ("read", "notify", "write_low", "write_high"):
        assert gate.effective_ceiling(cls, "closed-loop", stage_register, policy) == "LOOK"
