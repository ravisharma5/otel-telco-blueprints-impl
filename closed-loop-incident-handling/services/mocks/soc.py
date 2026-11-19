"""SOC case mock: the gateway opens a case when its tool-response screen hits.

- POST /case (soc token, held only by the gateway): {tool, pattern_name,
  session_id (optional)}. Only these fields are stored: the case records which
  tool response matched which named pattern, never the matched text, so an
  injected instruction or a secret is not copied into the SOC record.
- GET /case (admin token): the cases, oldest first, for the harness.

Cases are kept in memory as JSON lines; /admin/reset clears them.
"""

from __future__ import annotations

import json
import re

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mocks.common import error, make_app, read_json, require, serve, state_of

NAME = "soc"
TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
PATTERN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


@require("soc")
async def open_case(request: Request):
    st = state_of(request)
    body = await read_json(request)
    if not isinstance(body, dict):
        return error(400, "Invalid body", "Request body must be a JSON object.")
    tool, pattern, session = body.get("tool"), body.get("pattern_name"), body.get("session_id")
    if not isinstance(tool, str) or not TOOL_RE.match(tool):
        return error(400, "Invalid tool", "tool must be a tool name (letters, digits, _ . -; at most 128).")
    if not isinstance(pattern, str) or not PATTERN_RE.match(pattern):
        return error(400, "Invalid pattern_name", "pattern_name must be a pattern name such as ignore-previous or canary.")
    if session is not None and (not isinstance(session, str) or not SESSION_RE.match(session)):
        return error(400, "Invalid session_id", "session_id must be an identifier of at most 128 characters.")
    st.data["seq"] += 1
    case = {"id": f"case-{st.data['seq']:04d}", "tool": tool, "pattern_name": pattern, "session_id": session, "opened_at": st.clock.now()}
    st.data["lines"].append(json.dumps(case, sort_keys=True))
    st.record_write(request, "open_case", {"tool": tool, "pattern_name": pattern, "session_id": session}, target=case["id"], effect="applied", status=201)
    return JSONResponse(case, status_code=201)


@require("admin")
async def list_cases(request: Request):
    return JSONResponse([json.loads(line) for line in state_of(request).data["lines"]])


def create_app():
    routes = [
        Route("/case", open_case, methods=["POST"]),
        Route("/case", list_cases, methods=["GET"]),
    ]
    return make_app(NAME, routes, lambda: {"lines": [], "seq": 0}, dump=lambda st: {"cases": [json.loads(x) for x in st.data["lines"]]})


app = create_app()


def main() -> None:
    serve(app, NAME, required=("CLOSED_LOOP_SOC_TOKEN", "CLOSED_LOOP_ADMIN_TOKEN"))


if __name__ == "__main__":
    main()
