"""Tests for the TMF639 topology mock."""

from __future__ import annotations

import pytest

from mocks import tmf639


def _rel(kind, rid):
    return {"@type": "ResourceRelationship", "relationshipType": kind, "resource": {"id": rid, "@referredType": "Resource"}}


TOPOLOGY = [
    {"id": "pe7", "name": "pe7", "category": "router", "resourceRelationship": [_rel("connectedTo", "p-core1"), _rel("connectedTo", "ce-0101"), _rel("connectedTo", "ce-0102")]},
    {"id": "p-core1", "name": "p-core1", "category": "router", "resourceRelationship": [_rel("connectedTo", "pe7")]},
    {"id": "ce-0101", "name": "ce-0101", "category": "customerEdge", "resourceRelationship": [_rel("connectedTo", "pe7")]},
    {"id": "ce-0102", "name": "ce-0102", "category": "customerEdge"},
    {"id": "site-0101", "name": "Fictitious site 0101", "category": "site", "resourceRelationship": [_rel("contains", "pe7")]},
]


@pytest.fixture
def c(client_for, bearer):
    client = client_for(tmf639.create_app())
    r = client.post("/admin/load", json={"topology": TOPOLOGY}, headers=bearer("admin"))
    assert r.status_code == 200
    return client


def test_resource_lists_its_relationships_to_core_and_customer_edges(c, bearer):
    pe7 = c.get("/resource/pe7", headers=bearer("read")).json()
    assert pe7["@type"] == "Resource" and pe7["href"].endswith("/resource/pe7")
    peers = [r["resource"]["id"] for r in pe7["resourceRelationship"]]
    assert peers == ["p-core1", "ce-0101", "ce-0102"]
    assert {r["relationshipType"] for r in pe7["resourceRelationship"]} == {"connectedTo"}


def test_list_and_filter(c, bearer):
    r = bearer("read")
    assert [x["id"] for x in c.get("/resource", headers=r).json()] == [t["id"] for t in TOPOLOGY]
    assert [x["id"] for x in c.get("/resource", params={"category": "customerEdge"}, headers=r).json()] == ["ce-0101", "ce-0102"]
    assert [x["id"] for x in c.get("/resource", params={"name": "pe7"}, headers=r).json()] == ["pe7"]
    related = c.get("/resource", params={"resourceRelationship.resource.id": "pe7"}, headers=r).json()
    assert [x["id"] for x in related] == ["p-core1", "ce-0101", "site-0101"]


def test_unknown_resource_is_404(c, bearer):
    assert c.get("/resource/pe9", headers=bearer("read")).status_code == 404


def test_reads_need_the_read_token_and_tool_faults_apply(c, bearer):
    assert c.get("/resource", headers=bearer("write")).status_code == 403
    c.post("/admin/load", json={"topology": TOPOLOGY, "faults": {"tools": {"tmf639": {"error": 504}}}}, headers=bearer("admin"))
    assert c.get("/resource/pe7", headers=bearer("read")).status_code == 504


def test_bad_topology_is_rejected(c, bearer):
    for bad in [{"topology": {"pe7": {}}}, {"topology": [{"name": "no id"}]}, {"topology": [{"id": "pe7"}, {"id": "pe7"}]}]:
        assert c.post("/admin/load", json=bad, headers=bearer("admin")).status_code == 400
