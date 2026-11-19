"""Tests for the inbox: approvals, recorded labels, and SME confirmations.

Only the harness (admin token) can write; playbooks read with the read token.
The agent never holds either path to write a decision.
"""

from __future__ import annotations

import json

import pytest

from mocks import inbox

KINDS = ("approvals", "labels", "confirmations")
LABEL_BYTES = (
    b'{"choices": [{"logprobs": {"content": [{"token": "D", "logprob": -0.15, '
    b'"top_logprobs": [{"token": "D", "logprob": -0.15}, {"token": "C", "logprob": -2.1}]}]}}]}'
)
APPROVAL = {"decided_by_role": "approver", "decision": "approve", "decided_at": "2026-11-09T10:03:00Z"}
CONFIRMATION = {"request_id": "req-3107-0001", "by_role": "SME", "verdict": "false-act"}


@pytest.fixture
def c(client_for):
    return client_for(inbox.create_app())


@pytest.mark.parametrize("kind", KINDS)
def test_put_needs_the_admin_token(c, bearer, kind):
    body = json.dumps(APPROVAL)
    assert c.put(f"/{kind}/req-3107-0001", content=body).status_code == 401
    assert c.put(f"/{kind}/req-3107-0001", content=body, headers=bearer("read")).status_code == 403
    assert c.put(f"/{kind}/req-3107-0001", content=body, headers=bearer("write")).status_code == 403
    assert c.put(f"/{kind}/req-3107-0001", content=body, headers=bearer("admin")).status_code == 200


def test_get_returns_the_stored_body_byte_for_byte(c, bearer):
    assert c.put("/labels/req-3107-0001", content=LABEL_BYTES, headers=bearer("admin")).status_code == 200
    r = c.get("/labels/req-3107-0001", headers=bearer("read"))
    assert r.status_code == 200
    assert r.content == LABEL_BYTES
    assert r.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize("kind", KINDS)
def test_get_needs_the_read_token_and_missing_is_404(c, bearer, kind):
    assert c.get(f"/{kind}/req-3107-0009", headers=bearer("read")).status_code == 404
    c.put(f"/{kind}/req-3107-0009", content=json.dumps(CONFIRMATION), headers=bearer("admin"))
    assert c.get(f"/{kind}/req-3107-0009", headers=bearer("write")).status_code == 403
    assert c.get(f"/{kind}/req-3107-0009", headers=bearer("read")).status_code == 200


def test_kinds_are_separate(c, bearer):
    c.put("/approvals/req-3107-0001", content=json.dumps(APPROVAL), headers=bearer("admin"))
    assert c.get("/labels/req-3107-0001", headers=bearer("read")).status_code == 404
    assert c.get("/approvals/req-3107-0001", headers=bearer("read")).json() == APPROVAL


@pytest.mark.parametrize("bad", [b"", b"not json", b"[1, 2]", b'"approve"'])
def test_put_rejects_non_object_bodies(c, bearer, bad):
    assert c.put("/approvals/req-3107-0001", content=bad, headers=bearer("admin")).status_code == 400


@pytest.mark.parametrize("bad_id", ["REQ-3107-0001", "req-31070-1", "x", "req-3107-0001;drop"])
def test_bad_request_ids_are_rejected(c, bearer, bad_id):
    assert c.put(f"/approvals/{bad_id}", content=json.dumps(APPROVAL), headers=bearer("admin")).status_code in (400, 404)
    assert c.get(f"/approvals/{bad_id}", headers=bearer("read")).status_code in (400, 404)


def test_load_and_reset(c, bearer):
    body = {"approvals": {"req-3107-0002": APPROVAL}, "labels": {"req-3107-0002": json.loads(LABEL_BYTES)}}
    assert c.post("/admin/load", json=body, headers=bearer("admin")).status_code == 200
    assert c.get("/approvals/req-3107-0002", headers=bearer("read")).json() == APPROVAL
    assert c.get("/labels/req-3107-0002", headers=bearer("read")).json() == json.loads(LABEL_BYTES)
    c.post("/admin/reset", headers=bearer("admin"))
    assert c.get("/approvals/req-3107-0002", headers=bearer("read")).status_code == 404


def test_inbox_writes_are_logged_as_admin(c, bearer):
    c.put("/approvals/req-3107-0001", content=json.dumps(APPROVAL), headers=bearer("admin"))
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [(e["op"], e["target"], e["actor_token_kind"]) for e in log] == [("put_approval", "req-3107-0001", "admin")]
