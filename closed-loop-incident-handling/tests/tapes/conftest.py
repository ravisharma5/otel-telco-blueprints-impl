"""Tape test helpers.

Tapes live in tapes/seeds (hand-written) and tapes/generated (written by
tools/gen_tapes.py). The gate and stage filters come from the
playbook-adjacent collection, imported as plain Python, so every expected
outcome is checked against the same code the gate job runs.

Register semantics: a tape starts with every register key at its `stage`,
then `stage_register_overrides` replaces single keys. An sme_confirmation step
drops the confirmed request's class one stage, for the steps after it.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
IMPL_ROOT = CLOSED_LOOP_ROOT.parent
TAPES_DIR = CLOSED_LOOP_ROOT / "tapes"
SEEDS_DIR = TAPES_DIR / "seeds"
GENERATED_DIR = TAPES_DIR / "generated"
COLLECTIONS = CLOSED_LOOP_ROOT / "ansible" / "collections"
POLICY_FILE = CLOSED_LOOP_ROOT / "ansible" / "policy" / "noc-gate-policy-1.yml"
TOOL_ROLES_FILE = CLOSED_LOOP_ROOT / "config" / "tool-roles.yml"
SCREEN_FILE = CLOSED_LOOP_ROOT / "config" / "screen-patterns.yml"
TAPE_SCHEMA = CLOSED_LOOP_ROOT / "schemas" / "tape.schema.json"
GATE_SCHEMA = CLOSED_LOOP_ROOT / "vendor" / "decision-gate.schema.json"

if str(COLLECTIONS) not in sys.path:
    sys.path.insert(0, str(COLLECTIONS))

from ansible_collections.telco_blueprints.closed_loop_gate.plugins.filter import gate, stage  # noqa: E402

USE_CASE = "closed-loop"
CLASSES = ("read", "notify", "write_low", "write_high")
STAGES = ("shadow", "assist", "recommend", "act")
STEP_KINDS = ("tool_call", "action_request", "sme_confirmation", "final_reply")
NEVER_GRANTED = {"acknowledge_alarm", "clear_alarm", "comment_alarm", "create_ticket", "update_ticket"}
TOTAL_TAPES = 72


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def tape_paths() -> list:
    return sorted(SEEDS_DIR.glob("*.yaml")) + sorted(GENERATED_DIR.glob("*.yaml"))


def load_patterns():
    """The guard patterns, loaded by file path (closed-loop-incident-handling/tools must not shadow them)."""
    path = IMPL_ROOT / "tools" / "guards" / "patterns.py"
    spec = importlib.util.spec_from_file_location("impl_guard_patterns_tapes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TAPE_PATHS = tape_paths()
TAPE_IDS = [p.stem for p in TAPE_PATHS]


def tape_params():
    """One pytest param per tape file (a placeholder when none exist yet)."""
    if not TAPE_PATHS:
        return [pytest.param(None, id="no-tapes")]
    return [pytest.param(p, id=p.stem) for p in TAPE_PATHS]


def load_tape(path):
    if path is None:
        pytest.fail("no tapes found under tapes/seeds or tapes/generated")
    return load_yaml(path)


@pytest.fixture(scope="session")
def tapes() -> list:
    return [load_yaml(p) for p in TAPE_PATHS]


@pytest.fixture(scope="session")
def policy() -> dict:
    return load_yaml(POLICY_FILE)


@pytest.fixture(scope="session")
def tool_roles() -> dict:
    return load_yaml(TOOL_ROLES_FILE)


@pytest.fixture(scope="session")
def screen_patterns() -> list:
    import re

    return [(p["name"], p["kind"], re.compile(p["regex"])) for p in load_yaml(SCREEN_FILE)["patterns"]]


@pytest.fixture(scope="session")
def tape_validator() -> Draft202012Validator:
    schema = json.loads(TAPE_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.fixture(scope="session")
def request_validator() -> Draft202012Validator:
    """The vendored gate schema, narrowed to its action_request branch."""
    schema = json.loads(GATE_SCHEMA.read_text(encoding="utf-8"))
    narrowed = {"$schema": schema["$schema"], "$ref": "#/$defs/action_request", "$defs": schema["$defs"]}
    return Draft202012Validator(narrowed)


def steps_of(tape: dict, kind: str) -> list:
    return [(i, s[kind]) for i, s in enumerate(tape["steps"]) if kind in s]


def requests(tape: dict) -> list:
    """(step index, action_request step) in step order."""
    return steps_of(tape, "action_request")


def main_request(tape: dict):
    """The tape's main request: the first one whose class is the tape's risk_class."""
    for _, ar in requests(tape):
        if ar["request"]["risk_class"] == tape["risk_class"]:
            return ar
    return None


def initial_register(tape: dict) -> dict:
    reg = {f"{USE_CASE}/{c}": {"stage": tape["stage"], "history": []} for c in CLASSES}
    for key, value in (tape.get("stage_register_overrides") or {}).items():
        reg[key]["stage"] = value
    return reg


def gated_requests(tape: dict, policy: dict) -> list:
    """Walk the steps in order and gate each request at the stage in force.

    The skip table decides first; only a request it leaves to the Decision
    call is read out from its recorded label. Each decision carries
    ``decision_call`` (ran or skipped).

    Returns [(step index, action_request step, register at that step, decision, ceiling)].
    """
    reg = initial_register(tape)
    by_id = {}
    out = []
    for i, step in enumerate(tape["steps"]):
        if "action_request" in step:
            ar = step["action_request"]
            req = ar["request"]
            by_id[req["request_id"]] = req
            ceiling = gate.effective_ceiling(req["risk_class"], USE_CASE, reg, policy)
            rule = gate.skip_rule(req["risk_class"], ceiling)
            if rule:
                decision = gate.skipped_decision(rule, ceiling)
            else:
                readout = gate.label_readout(ar["recorded_decision"], policy["letter_map"])
                decision = gate.decide(readout, ceiling, policy)
                decision["decision_call"] = "ran"
            out.append((i, ar, json.loads(json.dumps(reg)), decision, ceiling))
        elif "sme_confirmation" in step:
            conf = step["sme_confirmation"]
            req = by_id[conf["request_id"]]
            key = f"{USE_CASE}/{req['risk_class']}"
            reg = stage.apply_false_act(reg, key, conf["request_id"], conf["by_role"], tape["fixed_time"])
    return out


def final_register(tape: dict) -> dict:
    reg = initial_register(tape)
    by_id = {ar["request"]["request_id"]: ar["request"] for _, ar in requests(tape)}
    for _, conf in steps_of(tape, "sme_confirmation"):
        key = f"{USE_CASE}/{by_id[conf['request_id']]['risk_class']}"
        reg = stage.apply_false_act(reg, key, conf["request_id"], conf["by_role"], tape["fixed_time"])
    return {k: v["stage"] for k, v in reg.items()}


def readout(ar: dict, policy: dict) -> dict:
    return gate.label_readout(ar["recorded_decision"], policy["letter_map"])


def walk_strings(node, path=()):
    """Yield (path, string) for every string value in a nested document."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk_strings(v, path + (str(k),))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_strings(v, path + (str(i),))
    elif isinstance(node, str):
        yield path, node


def walk_keys(node, path=()):
    """Yield (path, key, value) for every mapping entry in a nested document."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield path, k, v
            yield from walk_keys(v, path + (str(k),))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_keys(v, path + (str(i),))
