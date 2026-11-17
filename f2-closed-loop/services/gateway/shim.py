"""Tool gateway shim: one /mcp endpoint in front of every MCP server.

This stands in for the Red Hat Connectivity Link (RHCL) MCP gateway in
offline runs. It is not RHCL: there is no AuthPolicy, no Authorino rule, no
per-backend token exchange, and no Envoy routing. It exercises the parts of
the gateway contract the closed loop depends on:

1. One streamable HTTP endpoint, /mcp. Each MCP server is mounted under its
   namespace with FastMCP mount(create_proxy(client), namespace=<server>),
   so tools appear as <server>_<tool> (tmf642_list_alarms, ...).
2. The server and tool are derived from the namespaced tool name. Client
   headers named x-mcp-servername or x-mcp-toolname are dropped before the
   request reaches FastMCP, and no inbound header (the agent token included)
   is forwarded to a backend.
3. The caller's bearer token is a dev-only HS256 JWT (gateway.tokens) with
   resource_access.<server>.roles = ["tool:<name>", ...].
4. Deny unless allowed: a call needs "tool:<tool>" in the roles for that
   exact server. tools/list hides every tool the token cannot call, and
   tools/call checks again.
5. Every tools/call is audited, including early rejections (gateway.audit).
6. The agent's only write path is action_submit_action_request; the role
   file never grants TMF write tools, and those tools are not even exposed.
7. Each successful response is screened (gateway.screen) before the agent
   sees it; a hit opens a SOC case and withholds the response.

Each backend proxy client uses an explicit timeout, F2_PROXY_TIMEOUT_S
(default 120 seconds, longer than a full workflow run). A timeout or a
transport failure is returned to the agent as an error, never as success.

The bearer token is read in middleware through the FastMCP request context
(fastmcp.server.dependencies.get_http_headers with include={"authorization"}).
"""

from __future__ import annotations

import hmac
import os
import re
from pathlib import Path
from typing import Mapping, Optional

import httpx2
from fastmcp import Client, FastMCP
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from fastmcp.server import create_proxy
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware
from starlette.middleware import Middleware as ASGIMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from common import settings
from common.endpoints import profile_url
from gateway.audit import AuditLog
from gateway.tokens import CATALOG, TokenError, load_roles, roles_for, verify

BACKENDS = tuple(CATALOG)  # tmf642, tmf621, tmf628, tmf639, device, classify, action
STRIPPED_HEADERS = (b"x-mcp-servername", b"x-mcp-toolname")
REQUEST_ID_RE = re.compile(r"^[a-z]+(-[0-9]{4})+$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
WRITE_PATH = ("action", "submit_action_request")
FAILED_ACTION = "Failed: action request not completed"
_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class StripRoutingHeaders:
    """ASGI middleware: drops client x-mcp-servername and x-mcp-toolname headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            scope = dict(scope)
            scope["headers"] = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in STRIPPED_HEADERS]
        await self.app(scope, receive, send)


def _backend_http_client(headers=None, auth=None, timeout=None, follow_redirects=True, **_ignored) -> httpx2.AsyncClient:
    """HTTP client for one backend connection that forwards no inbound header.

    FastMCP proxies forward the caller's headers (including Authorization) to
    the backend by default. The backends here hold their own tokens and must
    never see the agent's token or routing headers, so the merged header set is
    discarded; the MCP transport adds its own protocol headers per request.
    """
    kwargs = {"headers": {}, "follow_redirects": follow_redirects}
    if auth is not None:
        kwargs["auth"] = auth
    if timeout is not None:
        kwargs["timeout"] = timeout
    return httpx2.AsyncClient(**kwargs)


def split_name(name: str) -> tuple:
    """(server, tool) from a namespaced tool name; (None, name) when no backend matches."""
    for server in BACKENDS:
        prefix = server + "_"
        if name.startswith(prefix) and len(name) > len(prefix):
            return server, name[len(prefix):]
    return None, name


def _request_id(server: Optional[str], tool: str, arguments: Optional[dict]) -> Optional[str]:
    if (server, tool) != WRITE_PATH or not isinstance(arguments, dict):
        return None
    request = arguments.get("request")
    rid = request.get("request_id") if isinstance(request, dict) else None
    return rid if isinstance(rid, str) and REQUEST_ID_RE.match(rid) else None


def _session_id(context) -> Optional[str]:
    sid = get_http_headers(include_all=True).get("mcp-session-id")
    if not sid and context.fastmcp_context is not None:
        try:
            sid = context.fastmcp_context.session_id
        except Exception:  # no session in this context
            sid = None
    return sid if isinstance(sid, str) and SESSION_ID_RE.match(sid) else None


def _admin_denied(request: Request, admin_token: str) -> Optional[JSONResponse]:
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        return JSONResponse({"error": "A bearer token is required"}, status_code=401)
    if not hmac.compare_digest(presented.strip().encode(), admin_token.encode()):
        return JSONResponse({"error": "This endpoint needs the admin token"}, status_code=403)
    return None


class GatewayPolicy(Middleware):
    """Per-tool roles, audit of every call, and the response screen."""

    def __init__(self, key: str, audit: AuditLog, proxy_timeout_s: float, screen=None):
        self.key = key
        self.audit = audit
        self.proxy_timeout_s = proxy_timeout_s
        self.screen = screen

    def _claims(self) -> Optional[dict]:
        header = get_http_headers(include={"authorization"}).get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        try:
            return verify(token.strip(), self.key)
        except TokenError:
            return None

    @staticmethod
    def _allowed(claims: Optional[dict], name: str) -> bool:
        if claims is None:
            return False
        server, tool = split_name(name)
        return server is not None and f"tool:{tool}" in roles_for(claims, server)

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        claims = self._claims()
        return [t for t in tools if self._allowed(claims, t.name)]

    def _failed_text(self, name: str, server: Optional[str], tool: str, exc: BaseException) -> str:
        if (server, tool) == WRITE_PATH:
            return (
                f"{FAILED_ACTION} (gateway: no answer from the action server within {self.proxy_timeout_s:g} s, "
                "or the call failed; the outcome is unknown, check job_status)"
            )
        return f"Failed: {name} not completed (gateway: {type(exc).__name__})"

    async def on_call_tool(self, context, call_next):
        name = context.message.name
        arguments = context.message.arguments or {}
        server, tool = split_name(name)
        claims = self._claims()

        def audit(status: str) -> None:
            self.audit.record(
                user=claims.get("sub") if claims else None,
                server=server,
                tool=tool,
                status=status,
                request_id=_request_id(server, tool, arguments),
                session_id=_session_id(context),
            )

        if not self._allowed(claims, name):
            audit("denied")
            raise ToolError(f"denied: {name} is not allowed for this caller")

        try:
            result = await call_next(context)
        except ToolError as exc:
            audit("error")
            text = str(exc)
            if (server, tool) == WRITE_PATH and not (text.startswith("Failed:") or text.startswith("{")):
                text = self._failed_text(name, server, tool, exc)
            raise ToolError(text) from None
        except Exception as exc:  # timeouts and transport failures of the backend call
            audit("error")
            raise ToolError(self._failed_text(name, server, tool, exc)) from None

        if getattr(result, "is_error", False):
            audit("error")
            return result

        if self.screen is not None:
            hit = await self.screen.check(result, tool_name=name, session_id=_session_id(context))
            if hit is not None:
                audit("screened")
                raise ToolError(hit.message)

        audit("ok")
        return result


def default_backends() -> dict:
    return {server: profile_url(f"mcp_{server}_url") for server in BACKENDS}


def create_gateway(
    backends: Mapping[str, str],
    *,
    key: str,
    audit: AuditLog,
    proxy_timeout_s: float,
    screen=None,
) -> FastMCP:
    missing = [s for s in BACKENDS if s not in backends]
    if missing:
        raise settings.SettingsError(f"no backend URL for: {', '.join(missing)}")
    gw = FastMCP("f2-tool-gateway", instructions="Telecom NOC tools behind per-tool roles; one write path: action_submit_action_request.")
    for server in BACKENDS:
        transport = StreamableHttpTransport(backends[server], httpx_client_factory=_backend_http_client)
        client = Client(transport, timeout=proxy_timeout_s)
        gw.mount(create_proxy(client), namespace=server)
    gw.add_middleware(GatewayPolicy(key, audit, proxy_timeout_s, screen=screen))
    return gw


def create_app(
    backends: Optional[Mapping[str, str]] = None,
    *,
    soc_url: Optional[str] = None,
    roles_path: Optional[Path] = None,
    audit_path: Optional[Path] = None,
):
    """The gateway ASGI app: /mcp plus /healthz, GET /admin/audit, POST /admin/reset."""
    s = settings.load(required=("F2_GATEWAY_KEY", "F2_ADMIN_TOKEN", "F2_SOC_TOKEN"))
    load_roles(roles_path)  # refuse to start with a role file that breaks a rule
    proxy_timeout_s = settings.timeout_seconds("F2_PROXY_TIMEOUT_S")
    audit_path = audit_path or (os.environ.get("F2_GATEWAY_AUDIT_FILE", "").strip() or None)
    audit = AuditLog(path=audit_path)
    admin_token = s.token("F2_ADMIN_TOKEN")
    screen = _make_screen(soc_url, s.token("F2_SOC_TOKEN"))
    gw = create_gateway(
        backends or default_backends(),
        key=s.token("F2_GATEWAY_KEY"),
        audit=audit,
        proxy_timeout_s=proxy_timeout_s,
        screen=screen,
    )

    @gw.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request):
        return JSONResponse({"status": "ok", "service": "gateway"})

    @gw.custom_route("/admin/audit", methods=["GET"])
    async def admin_audit(request: Request):
        denied = _admin_denied(request, admin_token)
        if denied:
            return denied
        try:
            since = int(request.query_params.get("since", "0"))
        except ValueError:
            since = -1
        if since < 0:
            return JSONResponse({"error": "since must be a non-negative integer"}, status_code=400)
        return JSONResponse({"entries": audit.since(since), "count": len(audit)})

    @gw.custom_route("/admin/reset", methods=["POST"])
    async def admin_reset(request: Request):
        denied = _admin_denied(request, admin_token)
        if denied:
            return denied
        fixed_time = None
        raw = await request.body()
        if raw:
            try:
                body = await request.json()
            except ValueError:
                body = None
            fixed_time = body.get("fixed_time") if isinstance(body, dict) else None
            if fixed_time is not None and (not isinstance(fixed_time, str) or not _TIME_RE.match(fixed_time)):
                return JSONResponse({"error": "fixed_time must look like 2026-11-09T10:00:00Z"}, status_code=400)
        audit.reset(fixed_time)
        return JSONResponse({"status": "reset"})

    app = gw.http_app(path="/mcp", middleware=[ASGIMiddleware(StripRoutingHeaders)])
    app.state.gateway = gw
    app.state.audit = audit
    app.state.proxy_timeout_s = proxy_timeout_s
    return app


def _make_screen(soc_url: Optional[str], soc_token: str):
    """The response screen (None until the screen module is present)."""
    try:
        from gateway.screen import Screen
    except ImportError:
        return None
    return Screen.from_file(soc_url=soc_url or profile_url("soc_url"), soc_token=soc_token)
