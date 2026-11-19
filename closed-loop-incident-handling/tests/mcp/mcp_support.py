"""Helpers for the MCP server tests (a uniquely named module, so no test imports conftest)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import threading
import time
import urllib.request

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

FIXED_TIME = "2026-11-09T10:00:00Z"
CANARY = "CLOSED-LOOP-CANARY-mcpTest0001"
NEIGHBOR = "192.0.2.2"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serve_app(app, lifespan: str = "off"):
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan=lifespan)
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


def http_json(method: str, url: str, token: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read() or b"null")


def alarm(aid: str, device: str, severity: str = "major", problem: str = "BGP session down") -> dict:
    return {
        "id": aid,
        "alarmType": "communicationsAlarm",
        "perceivedSeverity": severity,
        "probableCause": "lossOfSignal",
        "specificProblem": problem,
        "alarmedObjectType": "Router",
        "alarmedObject": {"id": device, "@referredType": "Resource"},
        "alarmRaisedTime": "2026-11-09T09:58:00Z",
    }


ALARMS = [alarm("alm-3107", "pe7"), alarm("alm-2201", "r2", severity="critical", problem="CRC errors rising on eth1")]
TICKETS = [
    {
        "id": "tt-5001",
        "@type": "TroubleTicket",
        "description": "BGP flap on pe7",
        "severity": "major",
        "ticketType": "incident",
        "status": "inProgress",
        "relatedEntity": [
            {"role": "affectedResource", "@type": "RelatedEntity", "entity": {"id": "pe7", "@referredType": "Resource"}}
        ],
    }
]
KPIS = {"pe7": {"cpu_util": [41, 97, 95, 52]}}
TOPOLOGY = [
    {"id": "pe7", "name": "pe7", "category": "router", "@type": "Resource"},
    {"id": "r2", "name": "r2", "category": "router", "@type": "Resource"},
]
DEVICES = {
    "pe7": {
        "local_as": 64500,
        "bgp": {"neighbors": {NEIGHBOR: {"state": "Idle", "remote_as": 64512, "prefixes_received": 0}}},
        "interfaces": {"eth0": {"oper_status": "up", "crc_errors": 0, "crc_rising": False, "bfd": "up", "traffic_bps": 1000}},
        "cpu": {"history": [41, 97, 95, 52]},
    }
}


class Mocks:
    """The read-side mocks on free ports, loaded with small fixtures."""

    NAMES = ("tmf642", "tmf621", "tmf628", "tmf639", "device")

    def __init__(self, urls: dict, admin: str):
        self.urls = urls
        self.admin = admin

    def load_all(self) -> None:
        bodies = {
            "tmf642": {"alarms": ALARMS},
            "tmf621": {"tickets": TICKETS},
            "tmf628": {"kpis": KPIS},
            "tmf639": {"topology": TOPOLOGY},
            "device": {"devices": DEVICES, "canary": CANARY},
        }
        for name, body in bodies.items():
            http_json("POST", self.urls[name] + "/admin/clock", self.admin, {"fixed_time": FIXED_TIME})
            http_json("POST", self.urls[name] + "/admin/load", self.admin, body)

    def writes(self, name: str) -> list:
        return http_json("GET", self.urls[name] + "/admin/writes", self.admin)


class FakeRunner:
    """Stands in for the runner: records /trigger and /jobs calls."""

    def __init__(self, tokens: dict):
        self.tokens = tokens
        self.triggers: list = []
        self.job_queries: list = []
        self.delay_s = 0.0
        self.seen: set = set()

    def app(self):
        async def trigger(request: Request):
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {self.tokens['CLOSED_LOOP_RUNNER_TOKEN']}":
                return JSONResponse({"error": "runner token required"}, status_code=403)
            body = await request.json()
            self.triggers.append(body)
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            rid = body.get("request_id")
            if rid in self.seen:
                return JSONResponse(
                    {
                        "failure_first_summary": f"Blocked: duplicate request_id {rid}",
                        "request_id": rid,
                        "outcome": None,
                        "result": "blocked",
                        "job_id": None,
                        "audit_recorded": True,
                    },
                    status_code=409,
                )
            self.seen.add(rid)
            return JSONResponse(
                {
                    "failure_first_summary": "No change: gate outcome LOOK",
                    "request_id": rid,
                    "outcome": "LOOK",
                    "result": "no_change",
                    "job_id": "job-0001",
                    "status": "successful",
                }
            )

        async def jobs(request: Request):
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {self.tokens['CLOSED_LOOP_READ_TOKEN']}":
                return JSONResponse({"error": "read token required"}, status_code=403)
            rid = request.query_params.get("request_id", "")
            self.job_queries.append(rid)
            return JSONResponse({"jobs": [{"job_id": "job-0001", "request_id": rid, "outcome": "LOOK"}]})

        return Starlette(
            routes=[Route("/trigger", trigger, methods=["POST"]), Route("/jobs", jobs, methods=["GET"])]
        )


