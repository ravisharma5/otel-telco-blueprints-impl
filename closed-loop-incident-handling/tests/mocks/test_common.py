"""The shared mock layer: admin contract, token kinds, clock, write log, faults."""

from __future__ import annotations

import hashlib
import json

import pytest
from starlette.responses import JSONResponse
from starlette.routing import Route

from mocks.common import make_app, read_json, require, state_of

FIXED = "2026-11-09T10:00:00Z"


def toy_app():
    """A minimal mock built on the common layer: one read route, two write ops."""

    @require("read")
    async def list_items(request):
        return JSONResponse(state_of(request).data["items"])

    def _writer(op):
        @require("write")
        async def write(request):
            st = state_of(request)
            body = await read_json(request)
            status = st.write_fault(op)
            if status:
                return st.failed_write(request, op, body, target="toy-0001", status=status)
            st.data["items"].append(body)
            st.record_write(request, op, body, target="toy-0001", effect="applied", status=201)
            return JSONResponse({"at": st.clock.now()}, status_code=201)

        return write

    def loader(st, body):
        st.data["items"] = list(body.get("items", []))
        return {"loaded": len(st.data["items"])}

    routes = [
        Route("/items", list_items, methods=["GET"]),
        Route("/poke", _writer("poke"), methods=["POST"]),
        Route("/prod", _writer("prod"), methods=["POST"]),
    ]
    return make_app("toy", routes, lambda: {"items": []}, loader)


@pytest.fixture
def c(client_for):
    return client_for(toy_app())


def test_healthz_is_open(c):
    r = c.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "/admin/reset", None),
        ("post", "/admin/load", {"items": []}),
        ("post", "/admin/clock", {"fixed_time": FIXED}),
        ("get", "/admin/writes", None),
        ("get", "/admin/state", None),
    ],
)
def test_admin_needs_the_admin_token(c, bearer, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    assert getattr(c, method)(path, **kwargs).status_code == 401
    assert getattr(c, method)(path, headers=bearer("write"), **kwargs).status_code == 403
    assert getattr(c, method)(path, headers=bearer("read"), **kwargs).status_code == 403
    assert getattr(c, method)(path, headers=bearer("admin"), **kwargs).status_code == 200


def test_read_token_cannot_write_and_write_token_cannot_read(c, bearer):
    assert c.post("/poke", json={"a": 1}, headers=bearer("read")).status_code == 403
    assert c.post("/poke", json={"a": 1}, headers=bearer("admin")).status_code == 403
    assert c.get("/items", headers=bearer("write")).status_code == 403
    assert c.get("/items", headers=bearer("admin")).status_code == 403
    assert c.get("/items", headers=bearer("read")).status_code == 200
    assert c.post("/poke", json={"a": 1}, headers=bearer("write")).status_code == 201


def test_wrong_scheme_and_empty_bearer_are_rejected(c, tokens):
    assert c.get("/items", headers={"Authorization": tokens["CLOSED_LOOP_READ_TOKEN"]}).status_code == 401
    assert c.get("/items", headers={"Authorization": "Bearer "}).status_code in (401, 403)


def test_unset_token_fails_closed(c, bearer, monkeypatch):
    headers = bearer("read")
    monkeypatch.delenv("CLOSED_LOOP_READ_TOKEN")
    assert c.get("/items", headers=headers).status_code == 503
    assert c.get("/items", headers={"Authorization": "Bearer "}).status_code in (401, 503)


def test_reset_empties_state_faults_and_write_log(c, bearer):
    admin = bearer("admin")
    load = {"items": [{"a": 1}], "faults": {"writes": {"toy": {"poke": {"error": 500}}}}}
    assert c.post("/admin/load", json=load, headers=admin).json()["loaded"] == 1
    assert c.post("/prod", json={"b": 2}, headers=bearer("write")).status_code == 201
    assert len(c.get("/admin/writes", headers=admin).json()) == 1
    assert c.post("/admin/reset", headers=admin).status_code == 200
    assert c.get("/items", headers=bearer("read")).json() == []
    assert c.get("/admin/writes", headers=admin).json() == []
    assert c.post("/poke", json={"c": 3}, headers=bearer("write")).status_code == 201


def test_clock_fixes_timestamps(c, bearer):
    admin = bearer("admin")
    assert c.post("/admin/clock", json={"fixed_time": FIXED}, headers=admin).status_code == 200
    assert c.post("/poke", json={}, headers=bearer("write")).json()["at"] == FIXED
    assert c.get("/admin/writes", headers=admin).json()[0]["ts"] == FIXED


@pytest.mark.parametrize("bad", [{"fixed_time": "yesterday"}, {"fixed_time": 5}, {}, []])
def test_clock_rejects_bad_times(c, bearer, bad):
    assert c.post("/admin/clock", json=bad, headers=bearer("admin")).status_code == 400


def test_write_log_entry_shape_and_order(c, bearer):
    w = bearer("write")
    c.post("/poke", json={"z": 1, "a": 2}, headers=w)
    c.post("/prod", json={"b": 2}, headers=w)
    log = c.get("/admin/writes", headers=bearer("admin")).json()
    assert [e["op"] for e in log] == ["poke", "prod"]
    first = log[0]
    assert {"ts", "method", "path", "actor_token_kind", "body_digest", "effect", "op", "target", "status"} <= set(first)
    assert first["method"] == "POST" and first["path"] == "/poke"
    assert first["actor_token_kind"] == "write"
    canonical = json.dumps({"z": 1, "a": 2}, sort_keys=True, separators=(",", ":")).encode()
    assert first["body_digest"] == "sha256:" + hashlib.sha256(canonical).hexdigest()
    assert first["effect"] == "applied"


def test_write_fault_hits_only_that_op(c, bearer):
    admin, w = bearer("admin"), bearer("write")
    load = {"items": [], "faults": {"writes": {"toy": {"poke": {"error": 500}}}}}
    c.post("/admin/load", json=load, headers=admin)
    assert c.post("/poke", json={"x": 1}, headers=w).status_code == 500
    assert c.get("/items", headers=bearer("read")).json() == []
    assert c.post("/prod", json={"y": 1}, headers=w).status_code == 201
    log = c.get("/admin/writes", headers=admin).json()
    assert [(e["op"], e["effect"], e["status"]) for e in log] == [("poke", "failed", 500), ("prod", "applied", 201)]


def test_faults_for_other_mocks_are_ignored(c, bearer):
    load = {"faults": {"writes": {"other": {"poke": {"error": 500}}}, "tools": {"other": {"error": 503}}}}
    c.post("/admin/load", json=load, headers=bearer("admin"))
    assert c.post("/poke", json={}, headers=bearer("write")).status_code == 201
    assert c.get("/items", headers=bearer("read")).status_code == 200


def test_tool_fault_fails_reads(c, bearer):
    c.post("/admin/load", json={"faults": {"tools": {"toy": {"error": 503}}}}, headers=bearer("admin"))
    r = c.get("/items", headers=bearer("read"))
    assert r.status_code == 503
    assert r.json()["@type"] == "Error"


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"faults": {"tools": {"toy": {"error": 200}}}},
        {"faults": {"writes": {"toy": {"poke": {"error": "x"}}}}},
        {"faults": {"writes": {"toy": {"poke": 500}}}},
    ],
)
def test_bad_load_bodies_are_rejected(c, bearer, bad):
    assert c.post("/admin/load", json=bad, headers=bearer("admin")).status_code == 400


def test_admin_state_shows_data(c, bearer):
    c.post("/admin/load", json={"items": [{"a": 1}]}, headers=bearer("admin"))
    assert c.get("/admin/state", headers=bearer("admin")).json()["items"] == [{"a": 1}]
