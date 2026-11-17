"""Tests for the TMF628 KPI mock: pre and post-action series follow device state."""

from __future__ import annotations

import pytest

from mocks import device, tmf628

FIXED = "2026-11-09T10:00:00Z"
KPIS = {
    "pe7": {
        "pre": {"cpu_util_pct": [41, 97, 95, 52], "bgp_session_flaps": [0, 3, 5, 6]},
        "post_action": {"bgp_session_flaps": [6, 6, 6, 6]},
    },
    "r2": {"crc_errors_per_min": [0, 120, 340, 610]},
}
DEVICES = {
    "pe7": {"bgp": {"neighbors": {"192.0.2.2": {"state": "Idle", "remote_as": 64512}}}},
    "r2": {"interfaces": {"eth1": {"oper_status": "up", "crc_errors": 1520, "crc_rising": True, "bfd": "down", "traffic_bps": 1}}},
}


class FakeDevice:
    """Stands in for the device mock's state endpoint."""

    def __init__(self):
        self.applied: dict = {}
        self.calls: list = []
        self.status = 200

    async def __call__(self, name):
        self.calls.append(name)
        if self.status != 200:
            return self.status, None
        return 200, {"fix_applied": self.applied.get(name, False)}


@pytest.fixture
def fake():
    return FakeDevice()


@pytest.fixture
def c(client_for, bearer, fake):
    client = client_for(tmf628.create_app(device_reader=fake))
    client.post("/admin/clock", json={"fixed_time": FIXED}, headers=bearer("admin"))
    return client


def load(c, bearer, faults=None):
    body = {"kpis": KPIS}
    if faults:
        body["faults"] = faults
    r = c.post("/admin/load", json=body, headers=bearer("admin"))
    assert r.status_code == 200, r.text


def _series(records, device_name, kpi):
    for rec in records:
        chars = {ch["name"]: ch["value"] for ch in rec["characteristic"]}
        if rec["systemId"] == device_name and chars["kpi"] == kpi:
            return chars["series"], chars["values"]
    raise AssertionError(f"no record for {device_name} {kpi}")


def test_jobs_list_one_job_per_device(c, bearer):
    load(c, bearer)
    jobs = c.get("/measurementCollectionJob", headers=bearer("read")).json()
    assert [j["id"] for j in jobs] == ["mcj-0001", "mcj-0002"]
    assert jobs[0]["@type"] == "MeasurementCollectionJob"
    assert jobs[0]["monitoredClassCriteria"]["objectInstanceFilter"] == "id=pe7"
    one = c.get("/measurementCollectionJob/mcj-0002", headers=bearer("read")).json()
    assert one["trackingRecord"][0]["systemId"] == "r2"
    assert c.get("/measurementCollectionJob/mcj-0099", headers=bearer("read")).status_code == 404


def test_pre_series_before_the_fix(c, bearer, fake):
    load(c, bearer)
    records = c.get("/trackingRecord", headers=bearer("read")).json()
    assert _series(records, "pe7", "bgp_session_flaps") == ("pre", [0, 3, 5, 6])
    assert _series(records, "pe7", "cpu_util_pct") == ("pre", [41, 97, 95, 52])
    assert _series(records, "r2", "crc_errors_per_min") == ("pre", [0, 120, 340, 610])
    assert records[0]["time"] == FIXED
    # Only devices with a post-action series need the device state.
    assert fake.calls == ["pe7"]


def test_post_action_series_after_the_device_reports_the_fix(c, bearer, fake):
    load(c, bearer)
    fake.applied["pe7"] = True
    records = c.get("/trackingRecord", headers=bearer("read")).json()
    assert _series(records, "pe7", "bgp_session_flaps") == ("post_action", [6, 6, 6, 6])
    # A KPI with no post-action series keeps its pre series.
    assert _series(records, "pe7", "cpu_util_pct") == ("pre", [41, 97, 95, 52])
    rec_id = next(r["id"] for r in records if r["systemId"] == "pe7" and "bgp_session_flaps" in r["description"])
    one = c.get(f"/trackingRecord/{rec_id}", headers=bearer("read")).json()
    assert {ch["name"]: ch["value"] for ch in one["characteristic"]}["series"] == "post_action"


def test_record_ids_are_stable_across_series(c, bearer, fake):
    load(c, bearer)
    before = [r["id"] for r in c.get("/trackingRecord", headers=bearer("read")).json()]
    fake.applied["pe7"] = True
    after = [r["id"] for r in c.get("/trackingRecord", headers=bearer("read")).json()]
    assert before == after == ["tr-0001", "tr-0002", "tr-0003"]


def test_device_state_unavailable_is_an_error_not_a_guess(c, bearer, fake):
    load(c, bearer)
    fake.status = 503
    assert c.get("/trackingRecord", headers=bearer("read")).status_code == 502


def test_tool_fault_returns_the_configured_status(c, bearer, fake):
    load(c, bearer, faults={"tools": {"tmf628": {"error": 503}}})
    assert c.get("/trackingRecord", headers=bearer("read")).status_code == 503
    assert c.get("/measurementCollectionJob", headers=bearer("read")).status_code == 503
    assert fake.calls == []


def test_reads_need_the_read_token(c, bearer):
    load(c, bearer)
    assert c.get("/trackingRecord", headers=bearer("write")).status_code == 403
    assert c.get("/trackingRecord").status_code == 401


def test_bad_kpi_fixtures_are_rejected(c, bearer):
    for bad in [{"pe7": [1, 2]}, {"pe7": {"pre": {"cpu": "high"}}}, {"pe7": {"post_action": {"cpu": [1]}}}]:
        assert c.post("/admin/load", json={"kpis": bad}, headers=bearer("admin")).status_code == 400


def test_post_action_follows_the_live_device_mock(client_for, bearer, serve):
    """End to end over HTTP with the read token: device fix -> post-action series."""
    dev_app = device.create_app()
    with serve(dev_app) as dev_url:
        dev = client_for(dev_app)
        dev.post("/admin/load", json={"devices": DEVICES}, headers=bearer("admin"))
        kpi = client_for(tmf628.create_app(device_url=dev_url))
        kpi.post("/admin/load", json={"kpis": KPIS}, headers=bearer("admin"))
        records = kpi.get("/trackingRecord", headers=bearer("read")).json()
        assert _series(records, "pe7", "bgp_session_flaps")[0] == "pre"
        dev.post("/device/pe7/bgp_soft_reset", json={"neighbor": "192.0.2.2"}, headers=bearer("write"))
        records = kpi.get("/trackingRecord", headers=bearer("read")).json()
        assert _series(records, "pe7", "bgp_session_flaps")[0] == "post_action"
