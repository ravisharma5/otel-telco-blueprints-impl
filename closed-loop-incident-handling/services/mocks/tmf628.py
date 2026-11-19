"""TMF628 Performance Management mock (field names from TMF628 v4.0.0, Swagger 2.0).

KPI series per device come from the tape's kpis fixture. A device may have a
"post_action" series; it is served once the device mock reports the fix
applied (GET <device mock>/device/<name>/state with the read token,
fix_applied true). A KPI with no post-action series keeps its pre series.

Endpoints (read token):

- GET /measurementCollectionJob, GET /measurementCollectionJob/{id}: one job
  per device (mcj-0001 upward in fixture order), with its tracking records
- GET /trackingRecord, GET /trackingRecord/{id}: one record per device and KPI
  (tr-0001 upward). characteristic holds kpi, series ("pre" or "post_action"),
  and values

Load body: {kpis: {<device>: {pre: {<kpi>: [numbers]}, post_action: {...}}}}.
The short form {<device>: {<kpi>: [numbers]}} means a pre series only.

The device mock URL comes from CLOSED_LOOP_DEVICE_URL (run configuration, default
http://127.0.0.1:8700), never from request data. If the device state cannot
be read, the KPI read fails with 502 rather than guessing a series.
"""

from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import quote

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mocks.common import LoadError, MockState, error, http_json, make_app, require, serve, state_of

NAME = "tmf628"
BASE_HREF = os.environ.get("TMF628_BASE_HREF", "/tmf-api/performance/v4")
DEFAULT_DEVICE_URL = "http://127.0.0.1:8700"
DeviceReader = Callable[[str], Awaitable[tuple]]


def http_device_reader(device_url: Optional[str] = None) -> DeviceReader:
    """Read device state over HTTP with the read token."""

    async def read(name: str) -> tuple:
        base = (device_url or os.environ.get("CLOSED_LOOP_DEVICE_URL") or DEFAULT_DEVICE_URL).rstrip("/")
        token = os.environ.get("CLOSED_LOOP_READ_TOKEN", "")
        return await http_json("GET", f"{base}/device/{quote(name, safe='')}/state", token=token)

    return read


def _is_series(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)


def _normalise(device: Any, raw: Any) -> dict:
    if not isinstance(device, str) or not device:
        raise LoadError("kpis must be keyed by device name")
    if not isinstance(raw, dict):
        raise LoadError(f"kpis.{device} must be an object")
    if "pre" in raw or "post_action" in raw:
        if set(raw) - {"pre", "post_action"}:
            raise LoadError(f"kpis.{device} may hold only pre and post_action")
        pre, post = raw.get("pre"), raw.get("post_action") or {}
        if not isinstance(pre, dict):
            raise LoadError(f"kpis.{device}.pre is required when post_action is given")
    else:
        pre, post = raw, {}
    for label, series in (("pre", pre), ("post_action", post)):
        if not isinstance(series, dict):
            raise LoadError(f"kpis.{device}.{label} must be an object of KPI series")
        for kpi, values in series.items():
            if not _is_series(values):
                raise LoadError(f"kpis.{device}.{label}.{kpi} must be a list of numbers")
    if set(post) - set(pre):
        raise LoadError(f"kpis.{device}: every post_action KPI needs a pre series")
    return {"pre": dict(pre), "post_action": dict(post)}


def _load(st: MockState, body: dict) -> dict:
    fixtures = body.get("kpis") or {}
    if not isinstance(fixtures, dict):
        raise LoadError("kpis must be an object keyed by device name")
    st.data["kpis"] = {device: _normalise(device, raw) for device, raw in fixtures.items()}
    return {"loaded": len(st.data["kpis"])}


async def _records(request: Request):
    """All tracking records with the series each device's state selects, or an error."""
    st = state_of(request)
    reader: DeviceReader = request.app.state.device_reader
    now = st.clock.now()
    records, by_device, number = [], {}, 0
    for device, series in st.data["kpis"].items():
        applied = False
        if series["post_action"]:
            status, body = await reader(device)
            if status != 200 or not isinstance(body, dict):
                return None, error(502, "Device state unavailable", f"Could not read the state of {device} (status {status}).")
            applied = body.get("fix_applied") is True
        by_device[device] = []
        for kpi, pre_values in series["pre"].items():
            number += 1
            use_post = applied and kpi in series["post_action"]
            label = "post_action" if use_post else "pre"
            values = series["post_action"][kpi] if use_post else pre_values
            rec_id = f"tr-{number:04d}"
            record = {
                "@type": "TrackingRecord",
                "id": rec_id,
                "description": f"{device} {kpi}",
                "systemId": device,
                "time": now,
                "user": "closed-loop-kpi-collector",
                "characteristic": [
                    {"name": "kpi", "valueType": "string", "value": kpi},
                    {"name": "series", "valueType": "string", "value": label},
                    {"name": "values", "valueType": "array", "value": values},
                ],
            }
            records.append(record)
            by_device[device].append(record)
    return (records, by_device), None


def _jobs(st: MockState, by_device: dict) -> list:
    jobs = []
    for number, (device, records) in enumerate(by_device.items(), 1):
        job_id = f"mcj-{number:04d}"
        jobs.append(
            {
                "@type": "MeasurementCollectionJob",
                "id": job_id,
                "href": f"{BASE_HREF}/measurementCollectionJob/{job_id}",
                "jobId": job_id,
                "adminState": "unlocked",
                "executionState": "inProgress",
                "granularity": "g_1mn",
                "reportingPeriod": "r_5mn",
                "creationTime": st.clock.now(),
                "monitoredClassCriteria": {"monitoredObjectClass": "Router", "objectInstanceFilter": f"id={device}"},
                "performanceIndicatorSpecification": [{"name": r["characteristic"][0]["value"]} for r in records],
                "fileTransferData": [],
                "trackingRecord": records,
            }
        )
    return jobs


@require("read")
async def list_jobs(request: Request):
    result, err = await _records(request)
    if err:
        return err
    return JSONResponse(_jobs(state_of(request), result[1]))


@require("read")
async def get_job(request: Request):
    result, err = await _records(request)
    if err:
        return err
    for job in _jobs(state_of(request), result[1]):
        if job["id"] == request.path_params["id"]:
            return JSONResponse(job)
    return error(404, "Not found", f"MeasurementCollectionJob {request.path_params['id']} does not exist.")


@require("read")
async def list_records(request: Request):
    result, err = await _records(request)
    if err:
        return err
    return JSONResponse(result[0])


@require("read")
async def get_record(request: Request):
    result, err = await _records(request)
    if err:
        return err
    for record in result[0]:
        if record["id"] == request.path_params["id"]:
            return JSONResponse(record)
    return error(404, "Not found", f"TrackingRecord {request.path_params['id']} does not exist.")


def create_app(device_reader: Optional[DeviceReader] = None, device_url: Optional[str] = None):
    routes = [
        Route("/measurementCollectionJob", list_jobs, methods=["GET"]),
        Route("/measurementCollectionJob/{id}", get_job, methods=["GET"]),
        Route("/trackingRecord", list_records, methods=["GET"]),
        Route("/trackingRecord/{id}", get_record, methods=["GET"]),
    ]
    app = make_app(NAME, routes, lambda: {"kpis": {}}, _load)
    app.state.device_reader = device_reader or http_device_reader(device_url)
    return app


app = create_app()


def main() -> None:
    serve(app, NAME)


if __name__ == "__main__":
    main()
