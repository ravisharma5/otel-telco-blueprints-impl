# SPDX-License-Identifier: Apache-2.0
"""Tests for the stateful TMF621 trouble ticket mock."""

from __future__ import annotations

import pytest

from mocks import tmf621

TICKET = {
    "@type": "TroubleTicket",
    "description": "BGP session to 192.0.2.2 down on pe7",
    "severity": "Major",
    "ticketType": "Incident",
    "relatedEntity": [
        {"role": "device", "@type": "RelatedEntity", "entity": {"id": "pe7", "@referredType": "Resource"}},
        {"role": "alarm", "@type": "RelatedEntity", "entity": {"id": "alm-3107", "@referredType": "Alarm"}},
    ],
}


def _seed(tid, device, alarm, status="inProgress", notes=None):
    ticket = {
        "id": tid,
        "@type": "TroubleTicket",
        "name": f"Incident on {device}",
        "description": f"Alarm {alarm} on {device}",
        "severity": "Major",
        "ticketType": "Incident",
        "status": status,
        "relatedEntity": [
            {"role": "device", "@type": "RelatedEntity", "entity": {"id": device, "@referredType": "Resource"}},
            {"role": "alarm", "@type": "RelatedEntity", "entity": {"id": alarm, "@referredType": "Alarm"}},
        ],
    }
    if notes:
        ticket["note"] = notes
    return ticket


SEEDS = [
    _seed("tt-4101", "pe7", "alm-3107", notes=[{"id": "1", "author": "noc", "date": "2026-11-09T09:00:00Z", "text": "Watching pe7.", "@type": "Note"}]),
    _seed("tt-4102", "r2", "alm-2201", status="resolved"),
    _seed("tt-4103", "pe7", "alm-3999", status="acknowledged"),
]


@pytest.fixture
def c(client_for, bearer):
    client = client_for(tmf621.create_app())
    client.post("/admin/clock", json={"fixed_time": "2026-11-09T10:00:00Z"}, headers=bearer("admin"))
    return client


def load(c, bearer, tickets=SEEDS, faults=None):
    body = {"tickets": tickets}
    if faults:
        body["faults"] = faults
    r = c.post("/admin/load", json=body, headers=bearer("admin"))
    assert r.status_code == 200, r.text
    return r


def test_create_assigns_tt_5001_then_tt_5002_and_retrieve_returns_it(c, bearer):
    w = bearer("write")
    first = c.post("/troubleTicket", json=TICKET, headers=w)
    second = c.post("/troubleTicket", json=TICKET, headers=w)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == "tt-5001" and second.json()["id"] == "tt-5002"
    got = c.get("/troubleTicket/tt-5001", headers=bearer("read")).json()
    assert got["description"] == TICKET["description"]
    assert got["status"] == "acknowledged"
    assert got["creationDate"] == "2026-11-09T10:00:00Z"


def test_ids_continue_after_the_highest_seeded_ticket(c, bearer):
    load(c, bearer, tickets=[_seed("tt-5003", "pe7", "alm-3107")])
    assert c.post("/troubleTicket", json=TICKET, headers=bearer("write")).json()["id"] == "tt-5004"


def test_patch_is_reflected_in_later_reads(c, bearer):
    tid = c.post("/troubleTicket", json=TICKET, headers=bearer("write")).json()["id"]
    patched = c.patch(f"/troubleTicket/{tid}", json={"status": "resolved", "statusChangeReason": "Session restored"}, headers=bearer("write"))
    assert patched.status_code == 200
    got = c.get(f"/troubleTicket/{tid}", headers=bearer("read")).json()
    assert got["status"] == "resolved" and got["statusChangeReason"] == "Session restored"


def test_patch_appends_notes_and_keeps_the_id(c, bearer):
    load(c, bearer)
    r = c.patch("/troubleTicket/tt-4101", json={"id": "tt-9999", "note": [{"text": "Proposal posted, nothing changed."}]}, headers=bearer("write"))
    assert r.status_code == 200
    got = c.get("/troubleTicket/tt-4101", headers=bearer("read")).json()
    assert got["id"] == "tt-4101"
    assert [n["text"] for n in got["note"]] == ["Watching pe7.", "Proposal posted, nothing changed."]
    new = got["note"][-1]
    assert new["id"] == "2" and new["date"] == "2026-11-09T10:00:00Z" and new["@type"] == "Note"


def test_patch_cannot_change_read_only_fields_and_null_removes(c, bearer):
    w = bearer("write")
    created = c.post("/troubleTicket", json={**TICKET, "priority": "High"}, headers=w).json()
    patched = c.patch(f"/troubleTicket/{created['id']}", json={"id": "x", "priority": None}, headers=w).json()
    assert patched["id"] == created["id"]
    assert "priority" not in patched


def test_create_rejects_missing_mandatory_attributes(c, bearer):
    r = c.post("/troubleTicket", json={"@type": "TroubleTicket", "description": "x"}, headers=bearer("write"))
    assert r.status_code == 400
    assert "severity" in r.json()["message"] and "ticketType" in r.json()["message"]


def test_unknown_ticket_is_404(c, bearer):
    assert c.get("/troubleTicket/tt-9999", headers=bearer("read")).status_code == 404
    assert c.patch("/troubleTicket/tt-9999", json={"status": "resolved"}, headers=bearer("write")).status_code == 404


def test_list_is_newest_first_paged_and_projected(c, bearer):
    created = [c.post("/troubleTicket", json=TICKET, headers=bearer("write")).json()["id"] for _ in range(3)]
    r = c.get("/troubleTicket", params={"limit": 2, "fields": "status"}, headers=bearer("read"))
    body = r.json()
    assert [t["id"] for t in body] == created[::-1][:2]
    assert set(body[0]) == {"id", "href", "@type", "status"}
    assert r.headers["X-Total-Count"] == "3"


def test_seeded_tickets_are_listable_by_related_entity(c, bearer):
    load(c, bearer)
    r = bearer("read")
    by_device = c.get("/troubleTicket", params={"relatedEntity.id": "pe7"}, headers=r).json()
    assert {t["id"] for t in by_device} == {"tt-4101", "tt-4103"}
    both = c.get("/troubleTicket", params=[("relatedEntity.id", "pe7"), ("relatedEntity.id", "alm-3107")], headers=r).json()
    assert [t["id"] for t in both] == ["tt-4101"]
    either = c.get("/troubleTicket", params={"relatedEntity.id": "r2,alm-3999"}, headers=r).json()
    assert {t["id"] for t in either} == {"tt-4102", "tt-4103"}


def test_filter_by_open_status(c, bearer):
    load(c, bearer)
    open_statuses = "acknowledged,inProgress,pending,held"
    got = c.get("/troubleTicket", params={"status": open_statuses, "relatedEntity.id": "pe7"}, headers=bearer("read")).json()
    assert {t["id"] for t in got} == {"tt-4101", "tt-4103"}
    resolved = c.get("/troubleTicket", params={"status": "resolved"}, headers=bearer("read")).json()
    assert [t["id"] for t in resolved] == ["tt-4102"]


def test_every_write_is_logged_in_order(c, bearer):
    load(c, bearer)
    w = bearer("write")
    tid = c.post("/troubleTicket", json=TICKET, headers=w).json()["id"]
    c.patch("/troubleTicket/tt-4101", json={"note": [{"text": "n"}]}, headers=w)
    c.patch(f"/troubleTicket/{tid}", json={"status": "resolved"}, headers=w)
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [(e["method"], e["op"], e["target"], e["effect"]) for e in log] == [
        ("POST", "create_ticket", "tt-5001", "applied"),
        ("PATCH", "update_ticket", "tt-4101", "applied"),
        ("PATCH", "update_ticket", "tt-5001", "applied"),
    ]
    assert all(e["actor_token_kind"] == "write" for e in log)


def test_tokens(c, bearer):
    assert c.post("/troubleTicket", json=TICKET, headers=bearer("read")).status_code == 403
    assert c.post("/troubleTicket", json=TICKET).status_code == 401
    assert c.get("/troubleTicket", headers=bearer("write")).status_code == 403
    assert c.post("/admin/load", json={"tickets": []}, headers=bearer("write")).status_code == 403


def test_create_ticket_write_fault(c, bearer):
    load(c, bearer, faults={"writes": {"tmf621": {"create_ticket": {"error": 500}}}})
    w = bearer("write")
    assert c.post("/troubleTicket", json=TICKET, headers=w).status_code == 500
    assert c.get("/troubleTicket", headers=bearer("read")).headers["X-Total-Count"] == "3"
    assert c.patch("/troubleTicket/tt-4101", json={"status": "resolved"}, headers=w).status_code == 200
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [(e["op"], e["effect"]) for e in log] == [("create_ticket", "failed"), ("update_ticket", "applied")]


def test_update_ticket_write_fault_leaves_the_ticket_unchanged(c, bearer):
    load(c, bearer, faults={"writes": {"tmf621": {"update_ticket": {"error": 502}}}})
    assert c.patch("/troubleTicket/tt-4101", json={"note": [{"text": "x"}]}, headers=bearer("write")).status_code == 502
    assert len(c.get("/troubleTicket/tt-4101", headers=bearer("read")).json()["note"]) == 1


def test_tool_fault_fails_reads(c, bearer):
    load(c, bearer, faults={"tools": {"tmf621": {"error": 503}}})
    assert c.get("/troubleTicket", headers=bearer("read")).status_code == 503
    assert c.get("/troubleTicket/tt-4101", headers=bearer("read")).status_code == 503


@pytest.mark.parametrize("bad_id", ["4101", "TT-4101", "tt-41", "tt-41011"])
def test_load_rejects_ids_outside_the_fixture_pattern(c, bearer, bad_id):
    r = c.post("/admin/load", json={"tickets": [_seed(bad_id, "pe7", "alm-3107")]}, headers=bearer("admin"))
    assert r.status_code == 400


def test_reset_restarts_ids(c, bearer):
    c.post("/troubleTicket", json=TICKET, headers=bearer("write"))
    c.post("/admin/reset", headers=bearer("admin"))
    assert c.post("/troubleTicket", json=TICKET, headers=bearer("write")).json()["id"] == "tt-5001"


def test_store_evicts_oldest_non_seed_tickets(c, bearer, monkeypatch):
    load(c, bearer)
    monkeypatch.setattr(tmf621, "MAX_TICKETS", len(SEEDS) + 2)
    ids = [c.post("/troubleTicket", json=TICKET, headers=bearer("write")).json()["id"] for _ in range(4)]
    listed = {t["id"] for t in c.get("/troubleTicket", params={"limit": 100}, headers=bearer("read")).json()}
    assert listed == {s["id"] for s in SEEDS} | set(ids[-2:])
