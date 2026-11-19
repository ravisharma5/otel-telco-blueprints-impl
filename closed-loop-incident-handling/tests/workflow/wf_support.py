"""Shared constants and helpers for the workflow tests (imported by conftest and tests).

A plain module with a unique name, so it never collides with another conftest.
"""

from __future__ import annotations

import contextlib
import math
import socket
import threading
import time
from pathlib import Path

import uvicorn

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_DIR = CLOSED_LOOP_ROOT / "ansible"
GATE_SCHEMA = CLOSED_LOOP_ROOT / "vendor" / "decision-gate.schema.json"
WORKFLOW_FILE = CLOSED_LOOP_ROOT / "workflow" / "closed-loop-gate-workflow.yml"
FIXTURE_PROJECT = Path(__file__).resolve().parent / "fixtures" / "project"
POLICY_FILE = "policy/noc-gate-policy-1.yml"
STAGE_REGISTER_FILE = ANSIBLE_DIR / "policy" / "stage-register.yml"
TAPE_SET_VERSION = "tapes-test-0001"

# Check nodes of the workflow graph, in chain order (test_graph checks the file
# matches; test_check_parity runs every one against every outcome).
GRAPH_CHECKS = [
    ("is_notify", {"expect": "NOTIFY"}),
    ("is_review", {"expect": "REVIEW"}),
    ("is_nochange", {"expect_any": ["LOOK", "STOP"]}),
    ("is_act", {"expect": "ACT"}),
]

LETTERS = {"A": "LOOK", "B": "NOTIFY", "C": "REVIEW", "D": "ACT", "E": "STOP"}
LABEL_TO_LETTER = {v: k for k, v in LETTERS.items()}

SAMPLE_REQUEST = {
    "kind": "action_request",
    "schema_version": "1",
    "request_id": "req-3107-0001",
    "correlation_id": "inc-3107",
    "submitted_at": "2026-11-09T10:15:00Z",
    "agent_identity": "noc-triage-agent",
    "capability": "router.restart_interface",
    "risk_class": "write_low",
    "proposed_step": {
        "summary": "Restart interface eth1 on router pe7",
        "parameters": {"device": "pe7", "interface": "eth1"},
    },
    "evidence_bundle": {
        "observed": ["eth1 on pe7 shows rising CRC errors since 09:58"],
        "conclusion_strength": "correlated",
        "existing_ticket": None,
        "recent_change": None,
    },
    "state_changing": True,
    "playbook_id": "pb-interface-restart",
    "advisory_label": "REVIEW",
}


# ---------------------------------------------------------------- label bodies


def chat_from_probs(probs: dict) -> dict:
    """A chat-completions body whose first token carries these label probabilities."""
    top = [
        {"token": LABEL_TO_LETTER[lab], "logprob": math.log(p), "bytes": list(LABEL_TO_LETTER[lab].encode())}
        for lab, p in probs.items()
        if p > 0
    ]
    first = top[0]["token"] if top else "Z"
    return {
        "id": "cmpl-0001",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": first},
                "logprobs": {"content": [{"token": first, "logprob": top[0]["logprob"] if top else -9.0, "top_logprobs": top}]},
                "finish_reason": "length",
            }
        ],
    }


LABEL_PROBS = {
    "LOOK": {"LOOK": 0.95, "STOP": 0.05},
    "NOTIFY": {"NOTIFY": 0.95, "STOP": 0.05},
    "REVIEW": {"REVIEW": 0.95, "STOP": 0.05},
    "ACT": {"ACT": 0.95, "REVIEW": 0.05},
    "STOP": {"STOP": 0.95, "LOOK": 0.05},
}


# ---------------------------------------------------------------- live servers


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serve_app(app):
    port = free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)
