"""Classification stub: classify_cause(alarm_id) returns the tape's recorded class.

This stands in for a classification model. The harness loads the tape's
fixtures.classification map (alarm id to cause class) through the server's
admin routes; the agent can only read it:

- POST /admin/load {classification: {<alarm id>: <class>}} (CLOSED_LOOP_ADMIN_TOKEN)
- POST /admin/reset (CLOSED_LOOP_ADMIN_TOKEN)
- GET /healthz (no auth)

Run with `python -m mcp_servers.classify` (port 9006).
"""

from __future__ import annotations

import hmac
import os
import re

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_servers.base import serve

NAME = "classify"
ALARM_ID_RE = re.compile(r"^[a-z]+(-[0-9]{4})+$")
CLASS_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _admin_denied(request: Request):
    expected = os.environ.get("CLOSED_LOOP_ADMIN_TOKEN", "").strip()
    if not expected:
        return JSONResponse({"error": "CLOSED_LOOP_ADMIN_TOKEN is not set"}, status_code=503)
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        return JSONResponse({"error": "A bearer token is required"}, status_code=401)
    if not hmac.compare_digest(presented.strip().encode(), expected.encode()):
        return JSONResponse({"error": "This endpoint needs the admin token"}, status_code=403)
    return None


def create_server() -> FastMCP:
    classes: dict = {}
    server = FastMCP(NAME, instructions="Recorded cause class per alarm (a stand-in for a classification model).")

    @server.tool
    def classify_cause(alarm_id: str) -> dict:
        """Return the recorded cause class for an alarm."""
        if alarm_id not in classes:
            raise ToolError(f"no recorded classification for alarm {alarm_id}"[:200])
        return {"alarm_id": alarm_id, "cause_class": classes[alarm_id], "source": "recorded"}

    @server.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request):
        return JSONResponse({"status": "ok", "server": NAME})

    @server.custom_route("/admin/load", methods=["POST"])
    async def admin_load(request: Request):
        denied = _admin_denied(request)
        if denied:
            return denied
        try:
            body = await request.json()
        except ValueError:
            body = None
        mapping = body.get("classification") if isinstance(body, dict) else None
        if not isinstance(mapping, dict):
            return JSONResponse({"error": "send {classification: {<alarm id>: <class>}}"}, status_code=400)
        for aid, cls in mapping.items():
            if not ALARM_ID_RE.match(aid) or not isinstance(cls, str) or not CLASS_RE.match(cls):
                return JSONResponse({"error": f"bad classification entry for {aid[:40]!r}"}, status_code=400)
        classes.clear()
        classes.update(mapping)
        return JSONResponse({"status": "loaded", "loaded": len(classes)})

    @server.custom_route("/admin/reset", methods=["POST"])
    async def admin_reset(request: Request):
        denied = _admin_denied(request)
        if denied:
            return denied
        classes.clear()
        return JSONResponse({"status": "reset"})

    return server


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_ADMIN_TOKEN",))


if __name__ == "__main__":
    main()
