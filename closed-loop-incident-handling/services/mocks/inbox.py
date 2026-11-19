"""Inbox: recorded approver decisions, recorded Decision labels, SME confirmations.

The harness loads these from the tape; the agent never can. The recorded
approver decision reaches the workflow only through this inbox, never through
the action request.

- PUT /approvals/{request_id}, PUT /labels/{request_id},
  PUT /confirmations/{request_id} (admin token only): store a JSON object.
  The bytes are kept exactly as sent; a label holds the chat-completions
  response body with logprobs.
- GET /approvals/{request_id}, GET /labels/{request_id},
  GET /confirmations/{request_id} (read token; the playbooks read them):
  the stored bytes, byte for byte; 404 when absent (an approval node treats a
  missing approval as a timeout).

Load body: {approvals: {<request_id>: {...}}, labels: {...}, confirmations: {...}}.
"""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from mocks.common import FIXTURE_ID_RE, LoadError, MockState, error, make_app, require, serve, state_of

NAME = "inbox"
KINDS = {"approvals": "put_approval", "labels": "put_label", "confirmations": "put_confirmation"}


def _kind(request: Request) -> str:
    return request.url.path.strip("/").split("/", 1)[0]


def _check_id(request_id: str):
    if not FIXTURE_ID_RE.match(request_id):
        return error(400, "Invalid request_id", "request_id must be a lowercase prefix plus 4-digit groups, for example req-3107-0001.")
    return None


@require("admin")
async def put_entry(request: Request):
    st = state_of(request)
    kind, request_id = _kind(request), request.path_params["request_id"]
    bad = _check_id(request_id)
    if bad:
        return bad
    raw = await request.body()
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        return error(400, "Invalid body", "The body must be a JSON object.")
    st.data[kind][request_id] = bytes(raw)
    st.record_write(request, KINDS[kind], parsed, target=request_id, effect="applied", status=200)
    return JSONResponse({"stored": request_id, "kind": kind})


@require("read")
async def get_entry(request: Request):
    kind, request_id = _kind(request), request.path_params["request_id"]
    bad = _check_id(request_id)
    if bad:
        return bad
    raw = state_of(request).data[kind].get(request_id)
    if raw is None:
        return error(404, "Not found", f"No {kind[:-1]} for {request_id}.")
    return Response(content=raw, media_type="application/json")


def _state() -> dict:
    return {kind: {} for kind in KINDS}


def _load(st: MockState, body: dict) -> dict:
    counts = {}
    for kind in KINDS:
        entries: Any = body.get(kind) or {}
        if not isinstance(entries, dict):
            raise LoadError(f"{kind} must be an object keyed by request_id")
        stored = {}
        for request_id, value in entries.items():
            if not isinstance(request_id, str) or not FIXTURE_ID_RE.match(request_id):
                raise LoadError(f"{kind}: bad request_id {request_id!r}")
            if not isinstance(value, dict):
                raise LoadError(f"{kind}.{request_id} must be an object")
            stored[request_id] = json.dumps(value).encode("utf-8")
        st.data[kind] = stored
        counts[kind] = len(stored)
    return {"loaded": counts}


def _dump(st: MockState) -> dict:
    return {kind: {rid: json.loads(raw) for rid, raw in st.data[kind].items()} for kind in KINDS}


def create_app():
    routes = []
    for kind in KINDS:
        routes.append(Route(f"/{kind}/{{request_id}}", put_entry, methods=["PUT"]))
        routes.append(Route(f"/{kind}/{{request_id}}", get_entry, methods=["GET"]))
    return make_app(NAME, routes, _state, _load, dump=_dump)


app = create_app()


def main() -> None:
    serve(app, NAME, required=("CLOSED_LOOP_READ_TOKEN", "CLOSED_LOOP_ADMIN_TOKEN"))


if __name__ == "__main__":
    main()
