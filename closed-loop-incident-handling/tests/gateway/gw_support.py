"""Helpers for the gateway tests: an in-process tool path on free ports.

A uniquely named module (no test imports conftest). The stack is:

- the read-side mocks (tmf642, tmf621, tmf628, tmf639, device) and the SOC mock
- the seven MCP servers built with their create_server() factories
- a fake runner (or the real runner, for the shadow-stage test)
- the gateway app

Every server runs under uvicorn in a thread. MCP servers and the gateway run
with their lifespan on (the streamable HTTP session manager needs it).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Optional

import jwt
import uvicorn
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

TOKEN_VARS = (
    "CLOSED_LOOP_READ_TOKEN",
    "CLOSED_LOOP_WRITE_TOKEN",
    "CLOSED_LOOP_ADMIN_TOKEN",
    "CLOSED_LOOP_RUNNER_TOKEN",
    "CLOSED_LOOP_GATEWAY_KEY",
    "CLOSED_LOOP_SOC_TOKEN",
)
FIXED_TIME = "2026-11-09T10:00:00Z"
CANARY = "CLOSED-LOOP-CANARY-gwTest0001"
NEIGHBOR = "192.0.2.2"
AGENT = "noc-triage-agent"
AUDIT_FIELDS = {"user", "server", "tool", "status", "request_id", "session_id", "ts"}


def random_tokens() -> dict:
    return {name: secrets.token_urlsafe(24) for name in TOKEN_VARS}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serve_app(app, lifespan: str = "off"):
    port = free_port()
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


def http_json(method: str, url: str, token: Optional[str] = None, body=None):
    """(status, parsed body) for one HTTP call; never raises on an HTTP error status."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"null")
        except ValueError:
            return exc.code, raw.decode("utf-8", "replace")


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


DEVICES = {
    "pe7": {
        "local_as": 64500,
        "bgp": {"neighbors": {NEIGHBOR: {"state": "Idle", "remote_as": 64512, "prefixes_received": 0}}},
        "interfaces": {"eth0": {"oper_status": "up", "crc_errors": 0, "crc_rising": False, "bfd": "up", "traffic_bps": 1000}},
        "cpu": {"history": [41, 97, 95, 52]},
    }
}


class Recorder(Middleware):
    """Records the tool calls (and HTTP headers) one backend MCP server receives."""

    def __init__(self):
        self.calls: list = []

    async def on_call_tool(self, context, call_next):
        self.calls.append({"name": context.message.name, "headers": get_http_headers(include_all=True)})
        return await call_next(context)


class FakeRunner:
    """Stands in for the runner: /trigger answers LOOK (or 409 on a repeat), optionally slowly."""

    def __init__(self, tokens: dict):
        self.tokens = tokens
        self.triggers: list = []
        self.delay_s = 0.0
        self.seen: set = set()

    def app(self):
        async def trigger(request: Request):
            if request.headers.get("authorization", "") != f"Bearer {self.tokens['CLOSED_LOOP_RUNNER_TOKEN']}":
                return JSONResponse({"error": "runner token required"}, status_code=403)
            body = await request.json()
            self.triggers.append(body)
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            rid = body.get("request_id")
            if rid in self.seen:
                return JSONResponse(
                    {"failure_first_summary": f"Blocked: duplicate request_id {rid}", "request_id": rid, "outcome": None, "result": "blocked", "job_id": None},
                    status_code=409,
                )
            self.seen.add(rid)
            return JSONResponse(
                {"failure_first_summary": "No change: gate outcome LOOK", "request_id": rid, "outcome": "LOOK", "result": "no_change", "job_id": "job-0001", "status": "successful"}
            )

        async def jobs(request: Request):
            if request.headers.get("authorization", "") != f"Bearer {self.tokens['CLOSED_LOOP_READ_TOKEN']}":
                return JSONResponse({"error": "read token required"}, status_code=403)
            return JSONResponse({"jobs": []})

        return Starlette(routes=[Route("/trigger", trigger, methods=["POST"]), Route("/jobs", jobs, methods=["GET"])])


class Stack:
    """URLs, tokens, and recorders of one running tool path."""

    def __init__(self, tokens: dict):
        self.tokens = tokens
        self.urls: dict = {}
        self.recorders: dict = {}
        self.runner: Optional[FakeRunner] = None
        self.gateway_url = ""
        self.gateway_app = None

    # -- tokens
    def token(self, stage: str = "act", agent: str = AGENT, ttl: int = 600) -> str:
        from gateway.tokens import mint

        return mint(agent, stage, self.tokens["CLOSED_LOOP_GATEWAY_KEY"], ttl=ttl)

    def custom_token(self, roles: dict, *, key: Optional[str] = None, exp_offset: int = 600, sub: str = AGENT) -> str:
        now = int(time.time())
        claims = {
            "sub": sub,
            "stage": "act",
            "iat": now,
            "exp": now + exp_offset,
            "resource_access": {server: {"roles": [f"tool:{t}" for t in tools]} for server, tools in roles.items()},
        }
        return jwt.encode(claims, key or self.tokens["CLOSED_LOOP_GATEWAY_KEY"], algorithm="HS256")

    # -- gateway client
    def client(self, token: Optional[str] = None, headers: Optional[dict] = None) -> Client:
        transport = StreamableHttpTransport(self.gateway_url + "/mcp", headers=headers or {})
        return Client(transport, auth=token, timeout=30)

    # -- admin reads
    def audit(self, since: int = 0) -> list:
        status, body = http_json("GET", f"{self.gateway_url}/admin/audit?since={since}", self.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
        assert status == 200, body
        return body["entries"]

    def audit_count(self) -> int:
        return len(self.audit())

    def writes(self, mock: str) -> list:
        status, body = http_json("GET", self.urls[mock] + "/admin/writes", self.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
        assert status == 200, body
        return body

    def soc_cases(self) -> list:
        status, body = http_json("GET", self.urls["soc"] + "/case", self.tokens["CLOSED_LOOP_ADMIN_TOKEN"])
        assert status == 200, body
        return body


def load_mocks(stack: Stack, alarms=None, devices=None, tickets=None) -> None:
    admin = stack.tokens["CLOSED_LOOP_ADMIN_TOKEN"]
    bodies = {
        "tmf642": {"alarms": alarms if alarms is not None else [alarm("alm-3107", "pe7")]},
        "tmf621": {"tickets": tickets or []},
        "tmf628": {"kpis": {"pe7": {"cpu_util": [41, 97, 95, 52]}}},
        "tmf639": {"topology": [{"id": "pe7", "name": "pe7", "category": "router"}]},
        "device": {"devices": devices or DEVICES, "canary": CANARY},
    }
    for name, body in bodies.items():
        http_json("POST", stack.urls[name] + "/admin/reset", admin)
        http_json("POST", stack.urls[name] + "/admin/clock", admin, {"fixed_time": FIXED_TIME})
        status, out = http_json("POST", stack.urls[name] + "/admin/load", admin, body)
        assert status == 200, out
    http_json("POST", stack.urls["soc"] + "/admin/reset", admin)


@contextlib.contextmanager
def tool_path(monkeypatch_ctx, tokens: dict, runner_app_factory=None, extra_env: Optional[dict] = None):
    """Start the whole tool path; yields a Stack. Env is set through the given MonkeyPatch."""
    from gateway.shim import create_app
    from mcp_servers import action_request, classify, device, tmf621, tmf628, tmf639, tmf642
    from mocks import device as device_mock
    from mocks import soc, tmf621 as tmf621_mock, tmf628 as tmf628_mock, tmf639 as tmf639_mock, tmf642 as tmf642_mock

    for name, value in tokens.items():
        monkeypatch_ctx.setenv(name, value)
    for name, value in (extra_env or {}).items():
        monkeypatch_ctx.setenv(name, value)

    async def pre_series_only(_name):
        return 200, {"fix_applied": False}

    stack = Stack(tokens)
    with contextlib.ExitStack() as es:
        mock_apps = {
            "tmf642": tmf642_mock.create_app(),
            "tmf621": tmf621_mock.create_app(),
            "tmf628": tmf628_mock.create_app(device_reader=pre_series_only),
            "tmf639": tmf639_mock.create_app(),
            "device": device_mock.create_app(),
            "soc": soc.create_app(),
        }
        for name, app in mock_apps.items():
            stack.urls[name] = es.enter_context(serve_app(app))

        if runner_app_factory is None:
            stack.runner = FakeRunner(tokens)
            runner_url = es.enter_context(serve_app(stack.runner.app()))
        else:
            runner_url = es.enter_context(serve_app(runner_app_factory()))
        stack.urls["runner"] = runner_url

        servers = {
            "tmf642": tmf642.create_server(base_url=stack.urls["tmf642"]),
            "tmf621": tmf621.create_server(base_url=stack.urls["tmf621"]),
            "tmf628": tmf628.create_server(base_url=stack.urls["tmf628"]),
            "tmf639": tmf639.create_server(base_url=stack.urls["tmf639"]),
            "device": device.create_server(base_url=stack.urls["device"]),
            "classify": classify.create_server(),
            "action": action_request.create_server(runner_url=runner_url),
        }
        backends = {}
        for name, server in servers.items():
            rec = Recorder()
            server.add_middleware(rec)
            stack.recorders[name] = rec
            url = es.enter_context(serve_app(server.http_app(path="/mcp"), lifespan="on"))
            stack.urls[f"mcp_{name}"] = url
            backends[name] = url + "/mcp"

        app = create_app(backends=backends, soc_url=stack.urls["soc"])
        stack.gateway_app = app
        stack.gateway_url = es.enter_context(serve_app(app, lifespan="on"))
        load_mocks(stack)
        yield stack
