# SPDX-License-Identifier: Apache-2.0
"""Stateful TMF621 Trouble Ticket mock (field names from TMF621 v5.0.1).

A static mock serves the spec's example for every call, so every create
returns the same ticket and updates never show up in a later read. This mock
keeps tickets in memory: create assigns a new id (tt-5001 upward, or after the
highest seeded id), and retrieve and list reflect creates and patches.

Adapted from an earlier mock by the same author, relicensed under Apache-2.0:
seeds now come from tape fixtures through /admin/load, and the mock adds token
checks, a write log, relatedEntity filters, note append, and write faults.

Endpoints:

- GET /troubleTicket (read): newest first; filters status and relatedEntity.id
  (comma means any of; a repeated parameter means all of), plus fields, offset, limit
- GET /troubleTicket/{id} (read)
- POST /troubleTicket (write, op create_ticket)
- PATCH /troubleTicket/{id} (write, op update_ticket): JSON merge patch;
  a "note" list is appended to the existing notes instead of replacing them

Load body: {tickets: [TroubleTicket, ...], faults: {...}}.
State lives in this process, so run exactly one replica with one worker.
"""

from __future__ import annotations

import copy
import os
import re
from collections import OrderedDict

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mocks.common import LoadError, MockState, check_fixture_id, error, make_app, read_json, require, serve, state_of

NAME = "tmf621"
BASE_HREF = os.environ.get("TMF621_BASE_HREF", "/tmf-api/troubleTicketManagement/v5")
MAX_TICKETS = int(os.environ.get("TMF621_MAX_TICKETS", "500"))
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
FIRST_ID = 5001
REQUIRED_ON_CREATE = ("@type", "description", "severity", "ticketType")
READ_ONLY = ("id", "href", "creationDate", "lastUpdate")
_ID_NUM = re.compile(r"-([0-9]{4})$")


def _project(ticket: dict, fields: str | None) -> dict:
    """Apply the TMF `fields` query parameter (id, href, @type always kept)."""
    if not fields:
        return ticket
    wanted = {f.strip() for f in fields.split(",") if f.strip()} | {"id", "href", "@type"}
    return {k: v for k, v in ticket.items() if k in wanted}


def _related_ids(ticket: dict) -> set:
    ids = set()
    for rel in ticket.get("relatedEntity") or []:
        entity = rel.get("entity") if isinstance(rel, dict) else None
        if isinstance(entity, dict) and entity.get("id"):
            ids.add(entity["id"])
    return ids


class TicketStore:
    """In-memory tickets, newest last; evicts the oldest non-seed past MAX_TICKETS."""

    def __init__(self) -> None:
        self.tickets: OrderedDict[str, dict] = OrderedDict()
        self.seed_ids: set[str] = set()
        self.next_id = FIRST_ID

    def seed(self, tickets: list, now: str) -> None:
        self.tickets.clear()
        highest = FIRST_ID - 1
        for raw in tickets:
            if not isinstance(raw, dict):
                raise LoadError("each ticket fixture must be an object")
            tid = check_fixture_id(raw.get("id"), "ticket")
            ticket = copy.deepcopy(raw)
            ticket.setdefault("@type", "TroubleTicket")
            ticket.setdefault("status", "acknowledged")
            ticket["href"] = f"{BASE_HREF}/troubleTicket/{tid}"
            for key in ("creationDate", "lastUpdate", "statusChangeDate"):
                ticket.setdefault(key, now)
            self.tickets[tid] = ticket
            highest = max(highest, int(_ID_NUM.search(tid).group(1)))
        self.seed_ids = set(self.tickets)
        self.next_id = highest + 1

    def create(self, body: dict, now: str) -> dict:
        ticket_id = f"tt-{self.next_id}"
        self.next_id += 1
        ticket = {k: v for k, v in body.items() if k not in READ_ONLY}
        ticket.setdefault("status", "acknowledged")
        notes = ticket.pop("note", None) or []
        if notes:
            ticket["note"] = [self._note(n, i, now) for i, n in enumerate(notes, 1)]
        ticket.update(id=ticket_id, href=f"{BASE_HREF}/troubleTicket/{ticket_id}",
                      creationDate=now, lastUpdate=now, statusChangeDate=now)
        self.tickets[ticket_id] = ticket
        self._evict()
        return ticket

    @staticmethod
    def _note(note: dict, number: int, now: str) -> dict:
        out = dict(note)
        out.setdefault("id", str(number))
        out.setdefault("date", now)
        out.setdefault("@type", "Note")
        return out

    def patch(self, ticket_id: str, body: dict, now: str) -> dict:
        """JSON merge patch (RFC 7386): keys replace, null removes; notes append."""
        ticket = self.tickets[ticket_id]
        for key, value in body.items():
            if key in READ_ONLY:
                continue
            if key == "note" and isinstance(value, list):
                notes = list(ticket.get("note") or [])
                for note in value:
                    notes.append(self._note(note, len(notes) + 1, now))
                ticket["note"] = notes
            elif value is None:
                ticket.pop(key, None)
            else:
                if key == "status" and value != ticket.get("status"):
                    ticket["statusChangeDate"] = now
                ticket[key] = value
        ticket["lastUpdate"] = now
        return ticket

    def _evict(self) -> None:
        for ticket_id in list(self.tickets):
            if len(self.tickets) <= MAX_TICKETS:
                break
            if ticket_id not in self.seed_ids:
                del self.tickets[ticket_id]


def _store(request: Request) -> TicketStore:
    return state_of(request).data["store"]


def _valid_patch_notes(body: dict) -> bool:
    notes = body.get("note")
    return notes is None or (isinstance(notes, list) and all(isinstance(n, dict) for n in notes))


@require("write")
async def create_ticket(request: Request):
    st = state_of(request)
    body = await read_json(request)
    if not isinstance(body, dict):
        return error(400, "Invalid body", "Request body must be a JSON object.")
    missing = [f for f in REQUIRED_ON_CREATE if not body.get(f)]
    if missing:
        return error(400, "Missing mandatory attributes", f"Missing mandatory attribute(s): {', '.join(missing)}")
    if not _valid_patch_notes(body):
        return error(400, "Invalid body", "note must be a list of objects.")
    status = st.write_fault("create_ticket")
    if status:
        return st.failed_write(request, "create_ticket", body, target=None, status=status)
    ticket = _store(request).create(body, st.clock.now())
    st.record_write(request, "create_ticket", body, target=ticket["id"], effect="applied", status=201)
    return JSONResponse(ticket, status_code=201)


@require("read")
async def list_tickets(request: Request):
    params = request.query_params
    try:
        offset = max(int(params.get("offset", 0)), 0)
        limit = min(max(int(params.get("limit", DEFAULT_LIMIT)), 0), MAX_LIMIT)
    except ValueError:
        return error(400, "Invalid parameter", "offset and limit must be integers.")
    tickets = list(reversed(_store(request).tickets.values()))
    statuses = params.get("status")
    if statuses:
        wanted = {s.strip() for s in statuses.split(",") if s.strip()}
        tickets = [t for t in tickets if t.get("status") in wanted]
    for value in params.getlist("relatedEntity.id") + params.getlist("relatedEntity.entity.id"):
        any_of = {v.strip() for v in value.split(",") if v.strip()}
        tickets = [t for t in tickets if _related_ids(t) & any_of]
    page = tickets[offset:offset + limit]
    return JSONResponse(
        [_project(t, params.get("fields")) for t in page],
        headers={"X-Total-Count": str(len(tickets)), "X-Result-Count": str(len(page))},
    )


@require("read")
async def retrieve_ticket(request: Request):
    ticket = _store(request).tickets.get(request.path_params["id"])
    if ticket is None:
        return error(404, "Not found", f"TroubleTicket {request.path_params['id']} does not exist.")
    return JSONResponse(_project(ticket, request.query_params.get("fields")))


@require("write")
async def patch_ticket(request: Request):
    st = state_of(request)
    ticket_id = request.path_params["id"]
    body = await read_json(request)
    if ticket_id not in _store(request).tickets:
        return error(404, "Not found", f"TroubleTicket {ticket_id} does not exist.")
    if not isinstance(body, dict) or not _valid_patch_notes(body):
        return error(400, "Invalid body", "Only JSON merge patch (a JSON object) is supported; note must be a list of objects.")
    status = st.write_fault("update_ticket")
    if status:
        return st.failed_write(request, "update_ticket", body, target=ticket_id, status=status)
    ticket = _store(request).patch(ticket_id, body, st.clock.now())
    st.record_write(request, "update_ticket", body, target=ticket_id, effect="applied", status=200)
    return JSONResponse(ticket)


def _state() -> dict:
    return {"store": TicketStore()}


def _load(st: MockState, body: dict) -> dict:
    tickets = body.get("tickets") or []
    if not isinstance(tickets, list):
        raise LoadError("tickets must be a list")
    st.data["store"].seed(tickets, st.clock.now())
    return {"loaded": len(tickets)}


def _dump(st: MockState) -> dict:
    store = st.data["store"]
    return {"tickets": list(store.tickets.values()), "next_id": f"tt-{store.next_id}"}


def create_app():
    routes = [
        Route("/troubleTicket", create_ticket, methods=["POST"]),
        Route("/troubleTicket", list_tickets, methods=["GET"]),
        Route("/troubleTicket/{id}", retrieve_ticket, methods=["GET"]),
        Route("/troubleTicket/{id}", patch_ticket, methods=["PATCH"]),
    ]
    return make_app(NAME, routes, _state, _load, dump=_dump)


app = create_app()


def main() -> None:
    serve(app, NAME)


if __name__ == "__main__":
    main()
