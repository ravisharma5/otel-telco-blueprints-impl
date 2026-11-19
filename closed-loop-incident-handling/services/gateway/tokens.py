"""Dev-only agent tokens: HS256 JWTs with Keycloak-shaped tool roles.

mint(agent_id, stage, key, ttl) signs {sub, stage, iat, exp,
resource_access: {<server>: {roles: ["tool:<name>", ...]}}}, with the roles
taken from config/tool-roles.yml for that agent and stage. verify(token, key)
checks the HS256 signature, expiry, and the required claims, and returns the
claims. The key (CLOSED_LOOP_GATEWAY_KEY) is generated per run and never committed.

A real deployment issues these tokens from its identity provider; this module
only reproduces the claim shape the gateway checks.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

import jwt
import yaml

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
ROLES_FILE = CLOSED_LOOP_ROOT / "config" / "tool-roles.yml"

STAGES = ("shadow", "assist", "recommend", "act")
CATALOG = {
    "tmf642": ("list_alarms", "get_alarm"),
    "tmf621": ("list_tickets", "get_ticket"),
    "tmf628": ("list_measurement_jobs", "get_measurement_job", "list_tracking_records"),
    "tmf639": ("list_resources", "get_resource"),
    "device": ("device_show",),
    "classify": ("classify_cause",),
    "action": ("submit_action_request", "job_status"),
}
NEVER_GRANTED = ("acknowledge_alarm", "clear_alarm", "comment_alarm", "create_ticket", "update_ticket")
MIN_KEY_BYTES = 32
ALGORITHM = "HS256"


class TokenError(ValueError):
    """A token cannot be minted or does not verify."""


class RolesError(ValueError):
    """The tool-role file breaks a rule."""


def load_roles(path: Optional[Path] = None) -> dict:
    """Read and check the role file: {agent: {stage: {server: [tool, ...]}}}."""
    path = Path(path) if path else ROLES_FILE
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    agents = (doc or {}).get("agents") if isinstance(doc, dict) else None
    if not isinstance(agents, dict) or not agents:
        raise RolesError("the role file needs an agents map")
    out: dict = {}
    for agent, spec in agents.items():
        stages = (spec or {}).get("stages") if isinstance(spec, dict) else None
        if not isinstance(stages, dict):
            raise RolesError(f"agent {agent} needs a stages map")
        out[agent] = {}
        for stage, servers in stages.items():
            if stage not in STAGES:
                raise RolesError(f"agent {agent}: unknown stage {stage}")
            if not isinstance(servers, dict):
                raise RolesError(f"agent {agent} stage {stage}: needs a map of server to tools")
            checked = {}
            for server, tools in servers.items():
                if server not in CATALOG:
                    raise RolesError(f"agent {agent} stage {stage}: unknown server {server}")
                tools = tools or []
                for tool in tools:
                    if tool in NEVER_GRANTED:
                        raise RolesError(f"agent {agent} stage {stage}: {tool} is never granted to an agent")
                    if tool not in CATALOG[server]:
                        raise RolesError(f"agent {agent} stage {stage}: {server} has no tool {tool}")
                checked[server] = list(dict.fromkeys(tools))
            out[agent][stage] = checked
    return out


def resource_access(agent_id: str, stage: str, roles: Optional[dict] = None) -> dict:
    roles = roles if roles is not None else load_roles()
    if agent_id not in roles:
        raise TokenError(f"unknown agent {agent_id}")
    if stage not in roles[agent_id]:
        raise TokenError(f"agent {agent_id} has no roles for stage {stage}")
    return {server: {"roles": [f"tool:{t}" for t in tools]} for server, tools in roles[agent_id][stage].items()}


def _check_key(key: str) -> bytes:
    raw = (key or "").encode("utf-8")
    if len(raw) < MIN_KEY_BYTES:
        raise TokenError(f"the signing key must be at least {MIN_KEY_BYTES} bytes")
    return raw


def mint(agent_id: str, stage: str, key: str, ttl: int = 3600, roles: Optional[dict] = None, now: Optional[int] = None) -> str:
    raw = _check_key(key)
    issued = int(time.time()) if now is None else int(now)
    claims = {
        "sub": agent_id,
        "stage": stage,
        "iat": issued,
        "exp": issued + int(ttl),
        "resource_access": resource_access(agent_id, stage, roles),
    }
    return jwt.encode(claims, raw, algorithm=ALGORITHM)


def verify(token: str, key: str) -> dict:
    raw = _check_key(key)
    if not isinstance(token, str) or not token:
        raise TokenError("no token")
    try:
        claims = jwt.decode(token, raw, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise TokenError(f"token rejected: {type(exc).__name__}") from None
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise TokenError("token rejected: sub must be a string")
    if not isinstance(claims.get("resource_access", {}), dict):
        raise TokenError("token rejected: resource_access must be a map")
    return claims


def roles_for(claims: dict, server: str) -> set:
    """The tool roles a verified token holds for one server."""
    entry = (claims.get("resource_access") or {}).get(server)
    roles = entry.get("roles") if isinstance(entry, dict) else None
    return {r for r in roles if isinstance(r, str)} if isinstance(roles, list) else set()
