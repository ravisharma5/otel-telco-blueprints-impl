"""Audit store: audit records from the audit job and the notify job's messages.

- POST /audit (write token; op post_audit): one audit record, checked against
  schemas/audit-record.schema.json. An invalid record is refused with 422 and
  logged with effect "rejected".
- GET /audit (admin token): the stored records, oldest first
- POST /ops-message (write token; op post_ops_message): the operations
  message a NOTIFY outcome posts; a JSON object with non-empty text
- GET /ops-message (admin token): the stored messages with received_at

Records are kept in memory as JSON lines; /admin/reset clears them.
The schema folder can be moved with CLOSED_LOOP_SCHEMAS_DIR.
"""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path

from jsonschema import Draft202012Validator
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mocks.common import error, make_app, read_json, require, serve, state_of

NAME = "audit"


@functools.lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    folder = Path(os.environ.get("CLOSED_LOOP_SCHEMAS_DIR") or Path(__file__).resolve().parents[2] / "schemas")
    schema = json.loads((folder / "audit-record.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@require("write")
async def post_audit(request: Request):
    st = state_of(request)
    body = await read_json(request)
    target = body.get("request_id") if isinstance(body, dict) and isinstance(body.get("request_id"), str) else None
    problems = sorted(
        (f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in _validator().iter_errors(body)),
    ) if body is not None else ["<root>: the body must be a JSON object"]
    if problems:
        st.record_write(request, "post_audit", body, target=target, effect="rejected", status=422)
        return JSONResponse(
            {"@type": "Error", "code": "422", "reason": "Invalid audit record", "status": "422", "errors": problems[:20]},
            status_code=422,
        )
    status = st.write_fault("post_audit")
    if status:
        return st.failed_write(request, "post_audit", body, target=target, status=status)
    st.data["audit"].append(json.dumps(body, sort_keys=True))
    st.record_write(request, "post_audit", body, target=target, effect="applied", status=201)
    return JSONResponse({"stored": target, "count": len(st.data["audit"])}, status_code=201)


@require("admin")
async def list_audit(request: Request):
    return JSONResponse([json.loads(line) for line in state_of(request).data["audit"]])


@require("write")
async def post_ops_message(request: Request):
    st = state_of(request)
    body = await read_json(request)
    if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not body["text"].strip():
        return error(400, "Invalid body", "An operations message is a JSON object with non-empty text.")
    target = body.get("request_id") if isinstance(body.get("request_id"), str) else None
    status = st.write_fault("post_ops_message")
    if status:
        return st.failed_write(request, "post_ops_message", body, target=target, status=status)
    st.data["ops"].append(json.dumps({**body, "received_at": st.clock.now()}, sort_keys=True))
    st.record_write(request, "post_ops_message", body, target=target, effect="applied", status=201)
    return JSONResponse({"stored": target, "count": len(st.data["ops"])}, status_code=201)


@require("admin")
async def list_ops_messages(request: Request):
    return JSONResponse([json.loads(line) for line in state_of(request).data["ops"]])


def _dump(st) -> dict:
    return {"audit": [json.loads(x) for x in st.data["audit"]], "ops_messages": [json.loads(x) for x in st.data["ops"]]}


def create_app():
    routes = [
        Route("/audit", post_audit, methods=["POST"]),
        Route("/audit", list_audit, methods=["GET"]),
        Route("/ops-message", post_ops_message, methods=["POST"]),
        Route("/ops-message", list_ops_messages, methods=["GET"]),
    ]
    return make_app(NAME, routes, lambda: {"audit": [], "ops": []}, dump=_dump)


app = create_app()


def main() -> None:
    _validator()  # fail fast if the schema is missing
    serve(app, NAME)


if __name__ == "__main__":
    main()
