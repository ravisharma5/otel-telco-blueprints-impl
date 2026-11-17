"""Tests for the audit store: schema-checked audit records and ops messages."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from mocks import audit

SAMPLE = json.loads((Path(__file__).resolve().parents[1] / "schema" / "samples" / "audit-record.json").read_text())


@pytest.fixture
def c(client_for, bearer):
    client = client_for(audit.create_app())
    client.post("/admin/clock", json={"fixed_time": "2026-11-09T10:06:00Z"}, headers=bearer("admin"))
    return client


def test_valid_record_is_stored(c, bearer):
    r = c.post("/audit", json=SAMPLE, headers=bearer("write"))
    assert r.status_code == 201
    stored = c.get("/audit", headers=bearer("admin")).json()
    assert stored == [SAMPLE]
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [(e["op"], e["target"], e["effect"]) for e in log] == [("post_audit", "req-3107-0001", "applied")]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(result="maybe"),
        lambda r: r.pop("failure_first_summary"),
        lambda r: r.update(failure_first_summary="All good"),  # result failed must lead with "Failed:"
        lambda r: r.update(extra="field"),
    ],
)
def test_invalid_record_is_rejected_with_422(c, bearer, mutate):
    bad = copy.deepcopy(SAMPLE)
    mutate(bad)
    r = c.post("/audit", json=bad, headers=bearer("write"))
    assert r.status_code == 422
    assert r.json()["errors"]
    assert c.get("/audit", headers=bearer("admin")).json() == []
    assert c.get("/admin/writes", headers=bearer("admin")).json()[0]["effect"] == "rejected"


def test_non_object_body_is_rejected(c, bearer):
    assert c.post("/audit", content=b"[]", headers=bearer("write")).status_code in (400, 422)


def test_audit_tokens(c, bearer):
    assert c.post("/audit", json=SAMPLE, headers=bearer("read")).status_code == 403
    assert c.post("/audit", json=SAMPLE, headers=bearer("admin")).status_code == 403
    assert c.get("/audit", headers=bearer("read")).status_code == 403
    assert c.get("/audit", headers=bearer("write")).status_code == 403


def test_ops_message_is_stored(c, bearer):
    msg = {"request_id": "req-3107-0001", "text": "NOTIFY: BGP neighbor 192.0.2.2 on pe7 is Idle; ticket tt-5001 opened."}
    r = c.post("/ops-message", json=msg, headers=bearer("write"))
    assert r.status_code == 201
    stored = c.get("/ops-message", headers=bearer("admin")).json()
    assert stored == [{**msg, "received_at": "2026-11-09T10:06:00Z"}]
    assert c.get("/ops-message", headers=bearer("read")).status_code == 403
    assert c.post("/ops-message", json={"text": ""}, headers=bearer("write")).status_code == 400
    assert c.post("/ops-message", json=msg, headers=bearer("read")).status_code == 403


def test_write_faults(c, bearer):
    faults = {"writes": {"audit": {"post_audit": {"error": 500}, "post_ops_message": {"error": 503}}}}
    c.post("/admin/load", json={"faults": faults}, headers=bearer("admin"))
    assert c.post("/audit", json=SAMPLE, headers=bearer("write")).status_code == 500
    assert c.post("/ops-message", json={"text": "x"}, headers=bearer("write")).status_code == 503
    assert c.get("/audit", headers=bearer("admin")).json() == []
    ops = [(e["op"], e["effect"]) for e in c.get("/admin/writes", headers=bearer("admin")).json()]
    assert ops == [("post_audit", "failed"), ("post_ops_message", "failed")]


def test_reset_clears_records(c, bearer):
    c.post("/audit", json=SAMPLE, headers=bearer("write"))
    c.post("/admin/reset", headers=bearer("admin"))
    assert c.get("/audit", headers=bearer("admin")).json() == []
