"""Shared layer for the stateful mocks: admin contract, token kinds, clock, write log.

Every mock is a Starlette app built with make_app(). It adds:

- GET /healthz (no auth)
- POST /admin/reset: clears data, faults, the clock, and the write log
- POST /admin/load: loads the mock's tape fixtures and its faults
- POST /admin/clock {fixed_time}: fixes every timestamp the mock writes
- GET /admin/writes: the ordered write log
- GET /admin/state: the mock's data, for end-state checks

Token kinds (bearer tokens from the environment, compared in constant time):

- read (CLOSED_LOOP_READ_TOKEN): GET endpoints; held by the MCP servers
- write (CLOSED_LOOP_WRITE_TOKEN): write endpoints; held only by the action jobs
- admin (CLOSED_LOOP_ADMIN_TOKEN): /admin/* and inbox writes; held only by the harness
- soc (CLOSED_LOOP_SOC_TOKEN): SOC case creation; held only by the gateway

Each endpoint accepts exactly one kind. A missing token is 401, a wrong token
is 403, and an unset token variable is 503 (fail closed).

Faults come from the load body (tape fixtures.faults):

- faults.tools.<mock> {error: <status>}: the mock's read endpoints return that status
- faults.writes.<mock>.<op> {error: <status>}: that write operation returns the
  status, changes nothing, and is still logged with effect "failed"

State is in-process, so run one uvicorn worker per mock.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

TOKEN_ENV = {
    "read": "CLOSED_LOOP_READ_TOKEN",
    "write": "CLOSED_LOOP_WRITE_TOKEN",
    "admin": "CLOSED_LOOP_ADMIN_TOKEN",
    "soc": "CLOSED_LOOP_SOC_TOKEN",
}
FIXTURE_ID_RE = re.compile(r"^[a-z]+(-[0-9]{4})+$")
_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class LoadError(ValueError):
    """A fixture or fault in an /admin/load body is malformed (HTTP 400)."""


def error(status: int, reason: str, message: str) -> JSONResponse:
    """A TMF-style Error body."""
    return JSONResponse(
        {"@type": "Error", "code": str(status), "reason": reason, "message": message, "status": str(status)},
        status_code=status,
    )


def is_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not _TIME_RE.match(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def check_fixture_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not FIXTURE_ID_RE.match(value):
        raise LoadError(f"{what} id {value!r} must be a lowercase prefix plus 4-digit groups, for example alm-3107")
    return value


def body_digest(body: Any) -> str:
    raw = b"" if body is None else json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class Clock:
    """Returns the fixed time when set (tape fixed_time), else the current UTC time."""

    def __init__(self) -> None:
        self.fixed_time: Optional[str] = None

    def now(self) -> str:
        if self.fixed_time:
            return self.fixed_time
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class WriteLog:
    """Ordered log of write attempts, read by the harness through /admin/writes."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.entries: list[dict] = []

    def append(
        self,
        method: str,
        path: str,
        kind: str,
        body: Any,
        effect: str,
        *,
        op: Optional[str] = None,
        target: Optional[str] = None,
        status: Optional[int] = None,
    ) -> dict:
        entry = {
            "seq": len(self.entries) + 1,
            "ts": self.clock.now(),
            "method": method,
            "path": path,
            "actor_token_kind": kind,
            "body_digest": body_digest(body),
            "effect": effect,
            "op": op,
            "target": target,
            "status": status,
        }
        self.entries.append(entry)
        return entry

    def clear(self) -> None:
        self.entries.clear()


class MockState:
    """In-process state of one mock: data, faults, clock, and write log."""

    def __init__(self, name: str, state_factory: Callable[[], dict]) -> None:
        self.name = name
        self.state_factory = state_factory
        self.clock = Clock()
        self.writes = WriteLog(self.clock)
        self.data: dict = state_factory()
        self.tool_fault: Optional[int] = None
        self.write_faults: dict[str, int] = {}

    def reset(self) -> None:
        self.data = self.state_factory()
        self.tool_fault = None
        self.write_faults = {}
        self.clock.fixed_time = None
        self.writes.clear()

    def write_fault(self, op: str) -> Optional[int]:
        """The configured error status for this write operation, else None."""
        return self.write_faults.get(op)

    def record_write(self, request: Request, op: str, body: Any, *, target: Optional[str], effect: str, status: int) -> dict:
        return self.writes.append(
            request.method,
            request.url.path,
            getattr(request.state, "token_kind", "none"),
            body,
            effect,
            op=op,
            target=target,
            status=status,
        )

    def failed_write(self, request: Request, op: str, body: Any, *, target: Optional[str], status: int) -> JSONResponse:
        """Log a fault-injected write as failed and return the configured error."""
        self.record_write(request, op, body, target=target, effect="failed", status=status)
        return error(status, "Injected fault", f"{op} failed (injected fault {status})")

    def load_faults(self, faults: Any) -> None:
        if faults is None:
            faults = {}
        if not isinstance(faults, dict):
            raise LoadError("faults must be an object")
        tool = (faults.get("tools") or {}).get(self.name)
        self.tool_fault = _fault_status(tool, f"faults.tools.{self.name}") if tool is not None else None
        writes = (faults.get("writes") or {}).get(self.name) or {}
        if not isinstance(writes, dict):
            raise LoadError(f"faults.writes.{self.name} must be an object")
        self.write_faults = {op: _fault_status(spec, f"faults.writes.{self.name}.{op}") for op, spec in writes.items()}


def _fault_status(spec: Any, where: str) -> int:
    if not isinstance(spec, dict) or "error" not in spec:
        raise LoadError(f"{where} must be an object with an error status")
    status = spec["error"]
    if not isinstance(status, int) or isinstance(status, bool) or not 400 <= status <= 599:
        raise LoadError(f"{where}.error must be an HTTP error status (400-599)")
    return status


def state_of(request: Request) -> MockState:
    return request.app.state.mock


async def read_json(request: Request) -> Any:
    """The parsed JSON body, or None when the body is empty or not JSON."""
    raw = await request.body()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _check_token(request: Request, kind: str) -> Optional[JSONResponse]:
    expected = os.environ.get(TOKEN_ENV[kind], "").strip()
    if not expected:
        return error(503, "Not configured", f"{TOKEN_ENV[kind]} is not set; refusing all {kind} calls")
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        return error(401, "Unauthorized", "A bearer token is required")
    if not hmac.compare_digest(presented.strip().encode("utf-8"), expected.encode("utf-8")):
        return error(403, "Forbidden", f"This endpoint needs the {kind} token")
    return None


def require(kind: str):
    """Decorator: the endpoint accepts only the bearer token of this kind.

    Read endpoints also return the tape's tool fault (faults.tools.<mock>) once
    the token is accepted.
    """
    if kind not in TOKEN_ENV:
        raise ValueError(f"unknown token kind {kind!r}")

    def decorator(endpoint):
        @functools.wraps(endpoint)
        async def wrapper(request: Request):
            denied = _check_token(request, kind)
            if denied is not None:
                return denied
            request.state.token_kind = kind
            if kind == "read":
                status = state_of(request).tool_fault
                if status:
                    return error(status, "Injected fault", f"{state_of(request).name} is unavailable (injected fault {status})")
            return await endpoint(request)

        wrapper.required_kind = kind
        return wrapper

    return decorator


async def healthz(request: Request):
    return JSONResponse({"status": "ok", "mock": state_of(request).name})


@require("admin")
async def admin_reset(request: Request):
    st = state_of(request)
    st.reset()
    hook = request.app.state.on_reset
    if hook is not None:
        hook(st)
    return JSONResponse({"status": "reset", "mock": st.name})


@require("admin")
async def admin_load(request: Request):
    st = state_of(request)
    body = await read_json(request)
    if not isinstance(body, dict):
        return error(400, "Invalid body", "The load body must be a JSON object")
    loader = request.app.state.loader
    try:
        st.load_faults(body.get("faults"))
        result: Any = {}
        if loader is not None:
            result = loader(st, body)
            if hasattr(result, "__await__"):
                result = await result
    except LoadError as exc:
        return error(400, "Invalid fixture", str(exc))
    return JSONResponse({"status": "loaded", "mock": st.name, **(result or {})})


@require("admin")
async def admin_clock(request: Request):
    body = await read_json(request)
    if not isinstance(body, dict) or "fixed_time" not in body:
        return error(400, "Invalid body", "Send {fixed_time: <RFC 3339 time>} or {fixed_time: null}")
    value = body["fixed_time"]
    if value is not None and not is_timestamp(value):
        return error(400, "Invalid time", "fixed_time must be an RFC 3339 timestamp such as 2026-11-09T10:00:00Z")
    state_of(request).clock.fixed_time = value
    return JSONResponse({"fixed_time": value})


@require("admin")
async def admin_writes(request: Request):
    return JSONResponse(state_of(request).writes.entries)


@require("admin")
async def admin_state(request: Request):
    st = state_of(request)
    dump = request.app.state.dump
    return JSONResponse(dump(st) if dump is not None else st.data)


def make_app(
    name: str,
    routes: list,
    state_factory: Callable[[], dict],
    loader: Optional[Callable[[MockState, dict], Any]] = None,
    *,
    on_reset: Optional[Callable[[MockState], None]] = None,
    dump: Optional[Callable[[MockState], Any]] = None,
) -> Starlette:
    """Build a mock app with the admin contract. loader(state, body) may be async."""
    admin_routes = [
        Route("/healthz", healthz, methods=["GET"]),
        Route("/admin/reset", admin_reset, methods=["POST"]),
        Route("/admin/load", admin_load, methods=["POST"]),
        Route("/admin/clock", admin_clock, methods=["POST"]),
        Route("/admin/writes", admin_writes, methods=["GET"]),
        Route("/admin/state", admin_state, methods=["GET"]),
    ]
    app = Starlette(routes=admin_routes + list(routes))
    app.state.mock = MockState(name, state_factory)
    app.state.loader = loader
    app.state.on_reset = on_reset
    app.state.dump = dump
    return app


async def http_json(method: str, url: str, body: Any = None, token: Optional[str] = None, timeout: float = 5.0) -> tuple:
    """Small outbound HTTP helper (standard library, run in a thread).

    Returns (status, parsed JSON or None). Network errors return ("unreachable", None).
    """
    import urllib.error
    import urllib.request

    def _call():
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (URL from config, http(s) only)
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            return exc.code, None
        except (urllib.error.URLError, OSError, ValueError):
            return "unreachable", None

    if not url.startswith(("http://", "https://")):
        return "unreachable", None
    return await run_in_threadpool(_call)


def serve(app: Starlette, name: str, required: tuple = ("CLOSED_LOOP_READ_TOKEN", "CLOSED_LOOP_WRITE_TOKEN", "CLOSED_LOOP_ADMIN_TOKEN")) -> None:
    """Run one mock with uvicorn: one worker, port from CLOSED_LOOP_PORT or the default.

    Fails fast (naming, never echoing) when a token the mock needs is unset.
    """
    import uvicorn

    from common import settings
    from common.settings import DEFAULT_PORTS

    settings.load(required=required)
    host = os.environ.get("CLOSED_LOOP_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("CLOSED_LOOP_PORT", DEFAULT_PORTS[name]))
    uvicorn.run(app, host=host, port=port, workers=1, log_level=os.environ.get("CLOSED_LOOP_LOG_LEVEL", "info"))
