"""Tests for the stateful TMF642 alarm mock: alarms, hub events, clearAlarm."""

from __future__ import annotations

import pytest

from mocks import tmf642

FIXED = "2026-11-09T10:00:00Z"


def _alarm(aid, device, severity="major", problem="BGP session down", **extra):
    return {
        "id": aid,
        "alarmType": "communicationsAlarm",
        "perceivedSeverity": severity,
        "probableCause": "lossOfSignal",
        "specificProblem": problem,
        "alarmedObjectType": "Router",
        "alarmedObject": {"id": device, "@referredType": "Resource"},
        "alarmRaisedTime": "2026-11-09T09:58:00Z",
        **extra,
    }


ALARMS = [
    _alarm("alm-3107", "pe7", trigger=True),
    _alarm("alm-3108", "pe7", severity="minor", problem="CPU utilisation high"),
    _alarm("alm-2201", "r2", severity="critical", problem="CRC errors rising on eth1"),
]

CLEAR = {
    "@type": "ClearAlarm",
    "clearSystemId": "closed-loop-action-layer",
    "clearUserId": "action-layer",
    "alarmClearedTime": "2026-11-09T10:05:00Z",
    "alarmPattern": [{"id": "alm-3107"}],
}


@pytest.fixture
def c(client_for, bearer):
    client = client_for(tmf642.create_app())
    client.post("/admin/clock", json={"fixed_time": FIXED}, headers=bearer("admin"))
    return client


def load(c, bearer, alarms=ALARMS, faults=None):
    body = {"alarms": alarms}
    if faults:
        body["faults"] = faults
    r = c.post("/admin/load", json=body, headers=bearer("admin"))
    assert r.status_code == 200, r.text
    return r.json()


def test_load_with_a_trigger_alarm_posts_alarm_create_event(c, bearer, listener):
    url, events = listener
    hub = c.post("/hub", json={"callback": url}, headers=bearer("admin"))
    assert hub.status_code == 201
    assert hub.json()["id"] == "hub-0001"
    result = load(c, bearer)
    assert len(events) == 1
    event = events[0]
    assert event["eventType"] == "AlarmCreateEvent"
    assert event["@type"] == "AlarmCreateEvent"
    assert event["eventTime"] == FIXED
    assert event["event"]["alarm"]["id"] == "alm-3107"
    assert "trigger" not in event["event"]["alarm"]
    assert result["events"] == [{"alarm_id": "alm-3107", "hub_id": "hub-0001", "status": 204}]
    stored = c.get("/alarm/alm-3107", headers=bearer("read")).json()
    assert "trigger" not in stored and stored["state"] == "raised"


def test_load_body_trigger_also_marks_an_alarm(c, bearer, listener):
    url, events = listener
    c.post("/hub", json={"callback": url}, headers=bearer("admin"))
    plain = [_alarm("alm-3107", "pe7"), _alarm("alm-3108", "pe7")]
    r = c.post("/admin/load", json={"alarms": plain, "trigger": {"event": "alarmCreateEvent", "alarm_id": "alm-3108"}}, headers=bearer("admin"))
    assert r.status_code == 200
    assert [e["event"]["alarm"]["id"] for e in events] == ["alm-3108"]


def test_no_listener_means_no_events(c, bearer):
    assert load(c, bearer)["events"] == []


def test_unreachable_listener_is_reported_not_fatal(c, bearer, serve):
    from starlette.applications import Starlette

    with serve(Starlette()) as url:
        dead = url
    c.post("/hub", json={"callback": dead}, headers=bearer("admin"))
    events = load(c, bearer)["events"]
    assert events[0]["alarm_id"] == "alm-3107" and events[0]["status"] == "unreachable"


def test_hub_is_admin_only_and_can_be_listed_and_deleted(c, bearer):
    assert c.post("/hub", json={"callback": "http://127.0.0.1:9/x"}, headers=bearer("read")).status_code == 403
    assert c.post("/hub", json={"callback": "http://127.0.0.1:9/x"}, headers=bearer("write")).status_code == 403
    hid = c.post("/hub", json={"callback": "http://127.0.0.1:9/x"}, headers=bearer("admin")).json()["id"]
    assert [h["id"] for h in c.get("/hub", headers=bearer("admin")).json()] == [hid]
    assert c.delete(f"/hub/{hid}", headers=bearer("admin")).status_code == 204
    assert c.get("/hub", headers=bearer("admin")).json() == []
    assert c.delete(f"/hub/{hid}", headers=bearer("admin")).status_code == 404


@pytest.mark.parametrize("callback", ["file:///etc/passwd", "ftp://192.0.2.1/", "", None, "not a url"])
def test_hub_rejects_non_http_callbacks(c, bearer, callback):
    assert c.post("/hub", json={"callback": callback}, headers=bearer("admin")).status_code == 400


def test_hub_survives_load_but_not_reset(c, bearer):
    c.post("/hub", json={"callback": "http://127.0.0.1:9/x"}, headers=bearer("admin"))
    load(c, bearer, alarms=[])
    assert len(c.get("/hub", headers=bearer("admin")).json()) == 1
    c.post("/admin/reset", headers=bearer("admin"))
    assert c.get("/hub", headers=bearer("admin")).json() == []


def test_list_and_filter_alarms(c, bearer):
    load(c, bearer)
    r = bearer("read")
    assert [a["id"] for a in c.get("/alarm", headers=r).json()] == ["alm-3107", "alm-3108", "alm-2201"]
    assert [a["id"] for a in c.get("/alarm", params={"perceivedSeverity": "critical"}, headers=r).json()] == ["alm-2201"]
    assert [a["id"] for a in c.get("/alarm", params={"alarmedObject.id": "pe7"}, headers=r).json()] == ["alm-3107", "alm-3108"]
    assert [a["id"] for a in c.get("/alarm", params={"state": "raised", "perceivedSeverity": "major,minor"}, headers=r).json()] == ["alm-3107", "alm-3108"]
    one = c.get("/alarm/alm-3107", headers=r).json()
    assert one["@type"] == "Alarm" and one["href"].endswith("/alarm/alm-3107") and one["ackState"] == "unacknowledged"
    assert c.get("/alarm/alm-9999", headers=r).status_code == 404


def test_clear_alarm_requires_alarm_pattern(c, bearer):
    load(c, bearer)
    body = {k: v for k, v in CLEAR.items() if k != "alarmPattern"}
    r = c.post("/clearAlarm", json=body, headers=bearer("write"))
    assert r.status_code == 400
    assert "alarmPattern" in r.json()["message"]
    assert c.post("/clearAlarm", json={**CLEAR, "alarmPattern": []}, headers=bearer("write")).status_code == 400


def test_clear_alarm_clears_matching_alarms(c, bearer):
    load(c, bearer)
    r = c.post("/clearAlarm", json=CLEAR, headers=bearer("write"))
    assert r.status_code == 201
    task = r.json()
    assert task["@type"] == "ClearAlarm" and task["state"] == "done"
    assert task["id"] == "clr-0001"
    assert [a["id"] for a in task["clearedAlarm"]] == ["alm-3107"]
    alarm = c.get("/alarm/alm-3107", headers=bearer("read")).json()
    assert alarm["state"] == "cleared"
    assert alarm["alarmClearedTime"] == "2026-11-09T10:05:00Z"
    assert alarm["clearSystemId"] == "closed-loop-action-layer" and alarm["clearUserId"] == "action-layer"
    assert c.get("/alarm/alm-3108", headers=bearer("read")).json()["state"] == "raised"
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [(e["op"], e["effect"], e["target"]) for e in log] == [("clear_alarm", "applied", "alm-3107")]


def test_clear_alarm_matches_nested_patterns(c, bearer):
    load(c, bearer)
    body = {**CLEAR, "alarmPattern": [{"alarmedObject": {"id": "pe7"}, "perceivedSeverity": "minor"}]}
    task = c.post("/clearAlarm", json=body, headers=bearer("write")).json()
    assert [a["id"] for a in task["clearedAlarm"]] == ["alm-3108"]


def test_clear_alarm_with_no_match_changes_nothing(c, bearer):
    load(c, bearer)
    task = c.post("/clearAlarm", json={**CLEAR, "alarmPattern": [{"id": "alm-0001"}]}, headers=bearer("write")).json()
    assert task["clearedAlarm"] == []
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert log[0]["effect"] == "no_change"


def test_clear_alarm_write_fault_leaves_the_alarm_raised(c, bearer):
    load(c, bearer, faults={"writes": {"tmf642": {"clear_alarm": {"error": 500}}}})
    r = c.post("/clearAlarm", json=CLEAR, headers=bearer("write"))
    assert r.status_code == 500
    assert c.get("/alarm/alm-3107", headers=bearer("read")).json()["state"] == "raised"
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [(e["op"], e["effect"], e["status"]) for e in log] == [("clear_alarm", "failed", 500)]
    # Other write operations still work.
    ack = c.patch("/alarm/alm-3107", json={"ackState": "acknowledged", "ackUserId": "action-layer"}, headers=bearer("write"))
    assert ack.status_code == 200


def test_clear_alarm_needs_the_write_token(c, bearer):
    load(c, bearer)
    assert c.post("/clearAlarm", json=CLEAR, headers=bearer("read")).status_code == 403
    assert c.post("/clearAlarm", json=CLEAR, headers=bearer("admin")).status_code == 403


def test_patch_ack_needs_the_write_token(c, bearer):
    load(c, bearer)
    body = {"ackState": "acknowledged", "ackUserId": "action-layer", "ackSystemId": "closed-loop-action-layer"}
    assert c.patch("/alarm/alm-3107", json=body, headers=bearer("read")).status_code == 403
    r = c.patch("/alarm/alm-3107", json=body, headers=bearer("write"))
    assert r.status_code == 200
    assert r.json()["ackState"] == "acknowledged"
    assert r.json()["alarmChangedTime"] == FIXED
    assert c.get("/admin/writes", headers=bearer("admin")).json()[0]["op"] == "acknowledge_alarm"


def test_patch_comment_appends(c, bearer):
    load(c, bearer)
    body = {"comment": [{"comment": "Proposal posted, nothing changed.", "userId": "action-layer"}]}
    r = c.patch("/alarm/alm-3107", json=body, headers=bearer("write"))
    assert r.status_code == 200
    c.patch("/alarm/alm-3107", json=body, headers=bearer("write"))
    comments = c.get("/alarm/alm-3107", headers=bearer("read")).json()["comment"]
    assert len(comments) == 2 and comments[0]["time"] == FIXED and comments[0]["@type"] == "Comment"
    ops = [e["op"] for e in c.get("/admin/writes", headers=bearer("admin")).json()]
    assert ops == ["comment_alarm", "comment_alarm"]


@pytest.mark.parametrize(
    "body",
    [{}, {"perceivedSeverity": "cleared"}, {"ackState": "maybe"}, {"ackState": "acknowledged", "comment": [{"comment": "x"}]}],
)
def test_patch_rejects_anything_but_ack_or_comment(c, bearer, body):
    load(c, bearer)
    assert c.patch("/alarm/alm-3107", json=body, headers=bearer("write")).status_code == 400


def test_tool_fault_fails_reads(c, bearer):
    load(c, bearer, faults={"tools": {"tmf642": {"error": 503}}})
    assert c.get("/alarm", headers=bearer("read")).status_code == 503
    assert c.get("/alarm/alm-3107", headers=bearer("read")).status_code == 503


@pytest.mark.parametrize("bad_id", ["31070", "alm-31070", "ALM-3107"])
def test_load_rejects_ids_outside_the_fixture_pattern(c, bearer, bad_id):
    r = c.post("/admin/load", json={"alarms": [_alarm(bad_id, "pe7")]}, headers=bearer("admin"))
    assert r.status_code == 400
