"""TMF639 Resource Inventory mock (field names from TMF639 v5.0.0): topology.

Endpoints (read token):

- GET /resource: filters category, name, and resourceRelationship.resource.id
  (resources related to the given id; comma means any of), plus offset and limit
- GET /resource/{id}: one resource with its resourceRelationship list

Load body: {topology: [Resource, ...]}. Each resource needs a unique id;
relationships use {relationshipType, resource: {id}}.
"""

from __future__ import annotations

import copy
import os
from collections import OrderedDict

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mocks.common import LoadError, MockState, error, make_app, require, serve, state_of

NAME = "tmf639"
BASE_HREF = os.environ.get("TMF639_BASE_HREF", "/tmf-api/resourceInventoryManagement/v5")
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _related(resource: dict) -> set:
    out = set()
    for rel in resource.get("resourceRelationship") or []:
        target = rel.get("resource") if isinstance(rel, dict) else None
        if isinstance(target, dict) and target.get("id"):
            out.add(target["id"])
    return out


@require("read")
async def list_resources(request: Request):
    params = request.query_params
    try:
        offset = max(int(params.get("offset", 0)), 0)
        limit = min(max(int(params.get("limit", DEFAULT_LIMIT)), 0), MAX_LIMIT)
    except ValueError:
        return error(400, "Invalid parameter", "offset and limit must be integers.")
    resources = list(state_of(request).data["resources"].values())
    for field in ("category", "name"):
        if params.get(field):
            wanted = {v.strip() for v in params[field].split(",") if v.strip()}
            resources = [r for r in resources if r.get(field) in wanted]
    if params.get("resourceRelationship.resource.id"):
        wanted = {v.strip() for v in params["resourceRelationship.resource.id"].split(",") if v.strip()}
        resources = [r for r in resources if _related(r) & wanted]
    page = resources[offset:offset + limit]
    return JSONResponse(page, headers={"X-Total-Count": str(len(resources)), "X-Result-Count": str(len(page))})


@require("read")
async def get_resource(request: Request):
    resource = state_of(request).data["resources"].get(request.path_params["id"])
    if resource is None:
        return error(404, "Not found", f"Resource {request.path_params['id']} does not exist.")
    return JSONResponse(resource)


def _load(st: MockState, body: dict) -> dict:
    fixtures = body.get("topology") or []
    if not isinstance(fixtures, list):
        raise LoadError("topology must be a list of resources")
    resources: OrderedDict = OrderedDict()
    for raw in fixtures:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"]:
            raise LoadError("each topology resource must be an object with an id")
        rid = raw["id"]
        if rid in resources:
            raise LoadError(f"duplicate resource id {rid}")
        resource = copy.deepcopy(raw)
        resource.setdefault("@type", "Resource")
        resource["href"] = f"{BASE_HREF}/resource/{rid}"
        rels = resource.get("resourceRelationship", [])
        if not isinstance(rels, list) or not all(isinstance(r, dict) for r in rels):
            raise LoadError(f"resource {rid}: resourceRelationship must be a list of objects")
        for rel in rels:
            rel.setdefault("@type", "ResourceRelationship")
        resources[rid] = resource
    st.data["resources"] = resources
    return {"loaded": len(resources)}


def _dump(st: MockState) -> dict:
    return {"resources": list(st.data["resources"].values())}


def create_app():
    routes = [
        Route("/resource", list_resources, methods=["GET"]),
        Route("/resource/{id}", get_resource, methods=["GET"]),
    ]
    return make_app(NAME, routes, lambda: {"resources": OrderedDict()}, _load, dump=_dump)


app = create_app()


def main() -> None:
    serve(app, NAME)


if __name__ == "__main__":
    main()
