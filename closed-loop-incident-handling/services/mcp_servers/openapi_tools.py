"""Read-only MCP tools generated from the vendored TMF specs, with a route allowlist.

build_openapi_server() cuts the vendored spec down to the allowlisted GET
operations before FastMCP sees it, names each operation after the tool
catalog, and then also passes FastMCP route maps that allow those routes and
exclude everything else. So a write route (POST, PATCH, DELETE, the hub, the
listeners) is never turned into a tool, even by mistake.

Notes:

- The TMF628 spec is Swagger 2.0, which FastMCP does not read. Its allowlisted
  GET operations are converted to OpenAPI 3 (query and path parameters only;
  no request bodies exist on GET).
- extra_query adds the query filters the mocks support beyond the TMF spec's
  generic parameters (for example alarmedObject.id on GET /alarm). Comma
  means any of.
- Output validation is off: the mocks return TMF-shaped JSON, and the "@"
  keys are renamed to "at_" after the call (base.AtAliasMiddleware).
- The HTTP client holds only the read token.
"""

from __future__ import annotations

import copy
import json
from typing import Mapping, Optional, Sequence

import httpx2
import yaml
from fastmcp import FastMCP
from fastmcp.server.providers.openapi import MCPType, RouteMap

from mcp_servers.base import CLOSED_LOOP_ROOT, READ_TIMEOUT_S, AtAliasMiddleware, bearer

SPEC_DIR = CLOSED_LOOP_ROOT / "vendor" / "tmf"


def load_spec(filename: str) -> dict:
    path = SPEC_DIR / filename
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)


def _swagger_param(p: dict) -> Optional[dict]:
    if p.get("in") not in ("query", "path"):
        return None
    out = {"name": p["name"], "in": p["in"], "required": bool(p.get("required", p["in"] == "path"))}
    if p.get("description"):
        out["description"] = p["description"]
    out["schema"] = {"type": p.get("type", "string")}
    return out


def reduced_spec(
    spec: dict,
    allow: Mapping[str, str],
    extra_query: Optional[Mapping[str, Sequence[str]]] = None,
) -> dict:
    """An OpenAPI 3 spec holding only GET operations on the allowlisted paths.

    allow maps a path (for example "/alarm/{id}") to the tool name.
    """
    extra_query = extra_query or {}
    swagger = str(spec.get("swagger", "")).startswith("2")
    out = {
        "openapi": "3.0.1" if swagger else spec.get("openapi", "3.0.1"),
        "info": {"title": spec.get("info", {}).get("title", "TMF API"), "version": spec.get("info", {}).get("version", "0")},
        "servers": [{"url": "/"}],
        "paths": {},
    }
    if not swagger and "components" in spec:
        out["components"] = copy.deepcopy(spec["components"])
    for path, tool in allow.items():
        item = spec.get("paths", {}).get(path) or {}
        op = item.get("get")
        if op is None:
            raise ValueError(f"the spec has no GET {path}")
        op = copy.deepcopy(op)
        op["operationId"] = tool
        if swagger:
            op["parameters"] = [q for q in (_swagger_param(p) for p in op.get("parameters", [])) if q]
            op["responses"] = {"200": {"description": "Success"}}
            for key in ("consumes", "produces"):
                op.pop(key, None)
        params = op.setdefault("parameters", [])
        for name in extra_query.get(path, ()):
            params.append(
                {"name": name, "in": "query", "required": False, "description": "Filter (comma means any of)", "schema": {"type": "string"}}
            )
        out["paths"][path] = {"get": op}
    return out


def _route_pattern(path: str) -> str:
    return "^" + path.replace("{", r"\{").replace("}", r"\}") + "$"


def build_openapi_server(
    name: str,
    spec_file: str,
    allow: Mapping[str, str],
    base_url: str,
    extra_query: Optional[Mapping[str, Sequence[str]]] = None,
    instructions: Optional[str] = None,
) -> FastMCP:
    spec = reduced_spec(load_spec(spec_file), allow, extra_query)
    client = httpx2.AsyncClient(base_url=base_url, headers=bearer("CLOSED_LOOP_READ_TOKEN"), timeout=READ_TIMEOUT_S)
    route_maps = [RouteMap(methods=["GET"], pattern=_route_pattern(p), mcp_type=MCPType.TOOL) for p in allow]
    route_maps.append(RouteMap(mcp_type=MCPType.EXCLUDE))
    server = FastMCP.from_openapi(
        spec,
        client=client,
        name=name,
        route_maps=route_maps,
        validate_output=False,
        instructions=instructions,
    )
    server.add_middleware(AtAliasMiddleware())
    return server
