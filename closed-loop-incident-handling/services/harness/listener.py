"""TMF642 hub listener for the harness, and the URL other services reach it at.

The harness registers this listener on the TMF642 mock's /hub before it loads
a tape's alarms. The mock posts an AlarmCreateEvent to
<callback>/listener/alarmCreateEvent; the harness starts the planner when the
event for the tape's trigger alarm arrives.

callback_base(port) picks the host other services can reach:

1. CLOSED_LOOP_HARNESS_CALLBACK_HOST, if set and it resolves (compose sets it to the
   harness service name); an unresolvable value falls through
2. this host's own IP (socket.gethostname() resolved), when not running the
   local stack and the IP is not loopback
3. 127.0.0.1 (the local in-process stack)

The listen port is CLOSED_LOOP_HARNESS_LISTEN_PORT, else a free port.
"""

from __future__ import annotations

import contextlib
import os
import socket
import threading
import time
from typing import Callable, Mapping, Optional

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

EVENT_PATH = "/listener/alarmCreateEvent"


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serve_app(app, *, host: str = "127.0.0.1", port: Optional[int] = None, lifespan: str = "off", start_timeout_s: float = 15.0):
    """Run an ASGI app under uvicorn in a daemon thread; yields its base URL."""
    port = port or free_port(host if host != "0.0.0.0" else "127.0.0.1")
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", lifespan=lifespan, access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name=f"uvicorn-{port}")
    thread.start()
    deadline = time.monotonic() + start_timeout_s
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            server.should_exit = True
            raise RuntimeError(f"server on port {port} did not start")
        time.sleep(0.02)
    try:
        yield f"http://{'127.0.0.1' if host in ('0.0.0.0', '127.0.0.1') else host}:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


def _resolves(host: str, resolve: Callable[[str], str]) -> Optional[str]:
    try:
        return resolve(host)
    except (OSError, UnicodeError):
        return None


def callback_base(port: int, *, local: bool, environ: Optional[Mapping[str, str]] = None,
                  resolve: Optional[Callable[[str], str]] = None) -> str:
    """The base URL other services use to reach this listener (see the module docstring)."""
    env = os.environ if environ is None else environ
    resolve = resolve or socket.gethostbyname
    host = (env.get("CLOSED_LOOP_HARNESS_CALLBACK_HOST") or "").strip()
    if host and _resolves(host, resolve):
        return f"http://{host}:{port}"
    if not local:
        ip = _resolves(socket.gethostname(), resolve)
        if ip and not ip.startswith("127."):
            return f"http://{ip}:{port}"
    return f"http://127.0.0.1:{port}"


class Listener:
    """POST /listener/alarmCreateEvent sink; use as a context manager."""

    def __init__(self, *, local: bool, port: Optional[int] = None, environ: Optional[Mapping[str, str]] = None):
        env = os.environ if environ is None else environ
        self.local = local
        configured = (env.get("CLOSED_LOOP_HARNESS_LISTEN_PORT") or "").strip()
        self.port = port or (int(configured) if configured else None)
        self.bind = "127.0.0.1" if local else "0.0.0.0"
        self._environ = env
        self._cond = threading.Condition()
        self.events: list = []
        self._cm = None
        self.local_url = ""
        self.callback = ""

    def app(self) -> Starlette:
        async def receive(request: Request):
            try:
                body = await request.json()
            except ValueError:
                return JSONResponse({"error": "JSON body required"}, status_code=400)
            if not isinstance(body, dict):
                return JSONResponse({"error": "JSON object required"}, status_code=400)
            with self._cond:
                self.events.append(body)
                self._cond.notify_all()
            return JSONResponse({"received": True}, status_code=201)

        async def healthz(request: Request):
            return JSONResponse({"status": "ok", "service": "harness"})

        return Starlette(routes=[Route(EVENT_PATH, receive, methods=["POST"]), Route("/healthz", healthz)])

    def __enter__(self) -> "Listener":
        self.port = self.port or free_port()
        self._cm = serve_app(self.app(), host=self.bind, port=self.port)
        self.local_url = self._cm.__enter__()
        self.callback = callback_base(self.port, local=self.local, environ=self._environ)
        return self

    def __exit__(self, *exc) -> None:
        if self._cm is not None:
            self._cm.__exit__(*exc)
            self._cm = None

    def clear(self) -> None:
        with self._cond:
            self.events.clear()

    def wait_for(self, alarm_id: str, timeout_s: float) -> Optional[dict]:
        """The first AlarmCreateEvent for this alarm, or None after the timeout."""

        def _match():
            for ev in self.events:
                alarm = ((ev.get("event") or {}).get("alarm") or {}) if isinstance(ev.get("event"), dict) else {}
                if ev.get("correlationId") == alarm_id or alarm.get("id") == alarm_id:
                    return ev
            return None

        deadline = time.monotonic() + timeout_s
        with self._cond:
            while True:
                found = _match()
                if found is not None:
                    return found
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)
