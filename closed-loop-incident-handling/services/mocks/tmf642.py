"""Stateful TMF642 Alarm Management mock (field names from TMF642 v5.0.1).

Endpoints:

- GET /alarm (read): filters perceivedSeverity, state, ackState, alarmedObject.id
  (comma means any of), plus offset and limit
- GET /alarm/{id} (read)
- PATCH /alarm/{id} (write): either an acknowledgement (ackState, ackUserId,
  ackSystemId; op acknowledge_alarm) or comments to append (comment list;
  op comment_alarm), one per call
- POST /clearAlarm (write, op clear_alarm): ClearAlarm task with clearSystemId,
  clearUserId, alarmClearedTime, and alarmPattern required. Every raised alarm
  that matches any pattern (all pattern attributes equal, nested objects
  compared the same way) becomes cleared; the task returns state and clearedAlarm
- POST /hub, GET /hub, GET /hub/{id}, DELETE /hub/{id} (admin): event listeners.
  The harness owns the listener; registrations survive /admin/load, not reset

Load body: {alarms: [Alarm, ...], trigger: {alarm_id} (optional), faults: {...}}.
An alarm fixture with "trigger": true, or the alarm named by trigger.alarm_id,
is sent as an AlarmCreateEvent to <callback>/listener/alarmCreateEvent of every
registered listener after the load. Delivery results are returned in the load
response; an unreachable listener does not fail the load.
"""

from __future__ import annotations

import copy
import os
from collections import OrderedDict
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from mocks.common import (
    LoadError,
    MockState,
    check_fixture_id,
    error,
    http_json,
    is_timestamp,
    make_app,
    read_json,
    require,
    serve,
    state_of,
)

NAME = "tmf642"
BASE_HREF = os.environ.get("TMF642_BASE_HREF", "/tmf-api/alarmManagement/v5")
SEVERITIES = {"critical", "major", "minor", "warning", "indeterminate", "cleared"}
CLEAR_REQUIRED = ("clearSystemId", "clearUserId", "alarmClearedTime", "alarmPattern")
ACK_FIELDS = {"ackState", "ackUserId", "ackSystemId", "@type"}
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _matches(pattern: Any, value: Any) -> bool:
    """True when every attribute in pattern equals the same attribute in value."""
    if isinstance(pattern, dict):
        return isinstance(value, dict) and all(k in value and _matches(v, value[k]) for k, v in pattern.items())
    return pattern == value


def _ref(alarm: dict) -> dict:
    return {"id": alarm["id"], "href": alarm["href"], "@type": "AlarmRef", "@referredType": "Alarm"}


def _alarms(request: Request) -> "OrderedDict[str, dict]":
    return state_of(request).data["alarms"]


def _any_of(value: str) -> set:
    return {v.strip() for v in value.split(",") if v.strip()}


@require("read")
async def list_alarms(request: Request):
    params = request.query_params
    try:
        offset = max(int(params.get("offset", 0)), 0)
        limit = min(max(int(params.get("limit", DEFAULT_LIMIT)), 0), MAX_LIMIT)
    except ValueError:
        return error(400, "Invalid parameter", "offset and limit must be integers.")
    alarms = list(_alarms(request).values())
    for field in ("perceivedSeverity", "state", "ackState"):
        if params.get(field):
            wanted = _any_of(params[field])
            alarms = [a for a in alarms if a.get(field) in wanted]
    if params.get("alarmedObject.id"):
        wanted = _any_of(params["alarmedObject.id"])
        alarms = [a for a in alarms if (a.get("alarmedObject") or {}).get("id") in wanted]
    page = alarms[offset:offset + limit]
    return JSONResponse(page, headers={"X-Total-Count": str(len(alarms)), "X-Result-Count": str(len(page))})


@require("read")
async def get_alarm(request: Request):
    alarm = _alarms(request).get(request.path_params["id"])
    if alarm is None:
        return error(404, "Not found", f"Alarm {request.path_params['id']} does not exist.")
    return JSONResponse(alarm)


@require("write")
async def patch_alarm(request: Request):
    st = state_of(request)
    alarm_id = request.path_params["id"]
    body = await read_json(request)
    alarm = _alarms(request).get(alarm_id)
    if alarm is None:
        return error(404, "Not found", f"Alarm {alarm_id} does not exist.")
    if not isinstance(body, dict):
        return error(400, "Invalid body", "Request body must be a JSON object.")
    has_comment = "comment" in body
    has_ack = "ackState" in body
    if has_comment == has_ack:
        return error(400, "Unsupported patch", "Send either an acknowledgement (ackState) or comments, one per call.")
    if has_ack:
        op = "acknowledge_alarm"
        if set(body) - ACK_FIELDS or body["ackState"] not in ("acknowledged", "unacknowledged"):
            return error(400, "Unsupported patch", "An acknowledgement may set only ackState, ackUserId, and ackSystemId.")
    else:
        op = "comment_alarm"
        comments = body["comment"]
        if set(body) - {"comment", "@type"} or not isinstance(comments, list) or not comments or not all(
            isinstance(c, dict) and isinstance(c.get("comment"), str) for c in comments
        ):
            return error(400, "Unsupported patch", "comment must be a non-empty list of objects with comment text.")
    status = st.write_fault(op)
    if status:
        return st.failed_write(request, op, body, target=alarm_id, status=status)
    now = st.clock.now()
    if has_ack:
        for key in ("ackState", "ackUserId", "ackSystemId"):
            if key in body:
                alarm[key] = body[key]
    else:
        existing = list(alarm.get("comment") or [])
        for comment in body["comment"]:
            entry = dict(comment)
            entry.setdefault("time", now)
            entry.setdefault("@type", "Comment")
            existing.append(entry)
        alarm["comment"] = existing
    alarm["alarmChangedTime"] = now
    st.record_write(request, op, body, target=alarm_id, effect="applied", status=200)
    return JSONResponse(alarm)


@require("write")
async def clear_alarm(request: Request):
    st = state_of(request)
    body = await read_json(request)
    if not isinstance(body, dict):
        return error(400, "Invalid body", "Request body must be a JSON object.")
    missing = [f for f in CLEAR_REQUIRED if not body.get(f)]
    if missing:
        return error(400, "Missing mandatory attributes", f"Missing mandatory attribute(s): {', '.join(missing)}")
    patterns = body["alarmPattern"]
    if not isinstance(patterns, list) or not all(isinstance(p, dict) and p for p in patterns):
        return error(400, "Invalid alarmPattern", "alarmPattern must be a non-empty list of non-empty objects.")
    if not is_timestamp(body["alarmClearedTime"]):
        return error(400, "Invalid alarmClearedTime", "alarmClearedTime must be an RFC 3339 timestamp.")
    status = st.write_fault("clear_alarm")
    if status:
        return st.failed_write(request, "clear_alarm", body, target=_target(patterns), status=status)
    now = st.clock.now()
    cleared = []
    for alarm in _alarms(request).values():
        if alarm.get("state") == "cleared":
            continue
        if any(_matches(p, alarm) for p in patterns):
            alarm.update(
                state="cleared",
                alarmClearedTime=body["alarmClearedTime"],
                clearSystemId=body["clearSystemId"],
                clearUserId=body["clearUserId"],
                alarmChangedTime=now,
            )
            cleared.append(_ref(alarm))
    st.data["clear_seq"] += 1
    task_id = f"clr-{st.data['clear_seq']:04d}"
    task = {
        "@type": "ClearAlarm",
        "id": task_id,
        "href": f"{BASE_HREF}/clearAlarm/{task_id}",
        "state": "done",
        "clearSystemId": body["clearSystemId"],
        "clearUserId": body["clearUserId"],
        "alarmClearedTime": body["alarmClearedTime"],
        "alarmPattern": patterns,
        "clearedAlarm": cleared,
    }
    target = ",".join(a["id"] for a in cleared) or _target(patterns)
    st.record_write(request, "clear_alarm", body, target=target, effect="applied" if cleared else "no_change", status=201)
    return JSONResponse(task, status_code=201)


def _target(patterns: list) -> str | None:
    ids = [p["id"] for p in patterns if isinstance(p.get("id"), str)]
    return ",".join(ids) or None


@require("admin")
async def create_hub(request: Request):
    st = state_of(request)
    body = await read_json(request)
    callback = body.get("callback") if isinstance(body, dict) else None
    if not isinstance(callback, str) or not callback.startswith(("http://", "https://")) or " " in callback:
        return error(400, "Invalid callback", "callback must be an http or https URL.")
    st.data["hub_seq"] += 1
    hub_id = f"hub-{st.data['hub_seq']:04d}"
    hub = {"id": hub_id, "href": f"{BASE_HREF}/hub/{hub_id}", "@type": "Hub", "callback": callback.rstrip("/")}
    if isinstance(body.get("query"), str):
        hub["query"] = body["query"]
    st.data["hubs"][hub_id] = hub
    return JSONResponse(hub, status_code=201)


@require("admin")
async def list_hubs(request: Request):
    return JSONResponse(list(state_of(request).data["hubs"].values()))


@require("admin")
async def get_hub(request: Request):
    hub = state_of(request).data["hubs"].get(request.path_params["id"])
    if hub is None:
        return error(404, "Not found", f"Hub {request.path_params['id']} does not exist.")
    return JSONResponse(hub)


@require("admin")
async def delete_hub(request: Request):
    if state_of(request).data["hubs"].pop(request.path_params["id"], None) is None:
        return error(404, "Not found", f"Hub {request.path_params['id']} does not exist.")
    return Response(status_code=204)


def _state() -> dict:
    return {"alarms": OrderedDict(), "hubs": OrderedDict(), "hub_seq": 0, "clear_seq": 0, "event_seq": 0}


def _normalise(raw: Any, now: str) -> tuple[dict, bool]:
    if not isinstance(raw, dict):
        raise LoadError("each alarm fixture must be an object")
    alarm = copy.deepcopy(raw)
    trigger = bool(alarm.pop("trigger", False))
    aid = check_fixture_id(alarm.get("id"), "alarm")
    if alarm.get("perceivedSeverity") is not None and alarm["perceivedSeverity"] not in SEVERITIES:
        raise LoadError(f"alarm {aid}: perceivedSeverity must be one of {sorted(SEVERITIES)}")
    alarm.setdefault("@type", "Alarm")
    alarm["href"] = f"{BASE_HREF}/alarm/{aid}"
    alarm.setdefault("state", "raised")
    alarm.setdefault("ackState", "unacknowledged")
    alarm.setdefault("alarmRaisedTime", now)
    alarm.setdefault("alarmReportingTime", alarm["alarmRaisedTime"])
    return alarm, trigger


async def _load(st: MockState, body: dict) -> dict:
    fixtures = body.get("alarms") or []
    if not isinstance(fixtures, list):
        raise LoadError("alarms must be a list")
    now = st.clock.now()
    alarms: OrderedDict = OrderedDict()
    triggers: list[str] = []
    for raw in fixtures:
        alarm, trigger = _normalise(raw, now)
        alarms[alarm["id"]] = alarm
        if trigger:
            triggers.append(alarm["id"])
    named = body.get("trigger")
    if isinstance(named, dict) and named.get("alarm_id"):
        if named["alarm_id"] not in alarms:
            raise LoadError(f"trigger alarm {named['alarm_id']!r} is not in the alarms fixture")
        if named["alarm_id"] not in triggers:
            triggers.append(named["alarm_id"])
    st.data["alarms"] = alarms
    events = []
    for alarm_id in triggers:
        for hub in list(st.data["hubs"].values()):
            st.data["event_seq"] += 1
            event = {
                "@type": "AlarmCreateEvent",
                "eventId": f"evt-{st.data['event_seq']:04d}",
                "eventTime": now,
                "eventType": "AlarmCreateEvent",
                "correlationId": alarm_id,
                "event": {"alarm": copy.deepcopy(alarms[alarm_id])},
            }
            status, _ = await http_json("POST", hub["callback"] + "/listener/alarmCreateEvent", event)
            events.append({"alarm_id": alarm_id, "hub_id": hub["id"], "status": status})
    return {"loaded": len(alarms), "events": events}


def _dump(st: MockState) -> dict:
    return {"alarms": list(st.data["alarms"].values()), "hubs": list(st.data["hubs"].values())}


def create_app():
    routes = [
        Route("/alarm", list_alarms, methods=["GET"]),
        Route("/alarm/{id}", get_alarm, methods=["GET"]),
        Route("/alarm/{id}", patch_alarm, methods=["PATCH"]),
        Route("/clearAlarm", clear_alarm, methods=["POST"]),
        Route("/hub", create_hub, methods=["POST"]),
        Route("/hub", list_hubs, methods=["GET"]),
        Route("/hub/{id}", get_hub, methods=["GET"]),
        Route("/hub/{id}", delete_hub, methods=["DELETE"]),
    ]
    return make_app(NAME, routes, _state, _load, dump=_dump)


app = create_app()


def main() -> None:
    serve(app, NAME)


if __name__ == "__main__":
    main()
