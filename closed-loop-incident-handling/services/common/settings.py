"""Run settings from the environment.

Every service reads its secrets and run identity from CLOSED_LOOP_* environment
variables. Values are generated per run (tools/gen_secrets.py, test fixtures)
and are never committed. Token values are never logged or shown in repr().

Variables:

- CLOSED_LOOP_READ_TOKEN: MCP servers to mocks, GET only
- CLOSED_LOOP_WRITE_TOKEN: action jobs (playbooks) to mock write endpoints
- CLOSED_LOOP_ADMIN_TOKEN: harness to every /admin/* endpoint and to the inbox writes
- CLOSED_LOOP_RUNNER_TOKEN: action-request MCP server to runner POST /trigger
- CLOSED_LOOP_GATEWAY_KEY: HS256 key that signs agent JWTs
- CLOSED_LOOP_SOC_TOKEN: gateway to the SOC case mock
- CLOSED_LOOP_PROFILE: path to the run profile YAML (default config/offline.yml)
- CLOSED_LOOP_COMMIT: commit SHA of the run, reported as run.commit (default "unknown")

Timeouts (seconds, default 120, longer than a full workflow run):

- CLOSED_LOOP_RUNNER_TIMEOUT_S: action-request MCP server to runner POST /trigger
- CLOSED_LOOP_PROXY_TIMEOUT_S: gateway to each MCP server backend
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional

TOKEN_VARS = (
    "CLOSED_LOOP_READ_TOKEN",
    "CLOSED_LOOP_WRITE_TOKEN",
    "CLOSED_LOOP_ADMIN_TOKEN",
    "CLOSED_LOOP_RUNNER_TOKEN",
    "CLOSED_LOOP_GATEWAY_KEY",
    "CLOSED_LOOP_SOC_TOKEN",
)
DEFAULT_PROFILE = "config/offline.yml"

DEFAULT_PORTS = {
    "tmf642": 8642,
    "tmf621": 8621,
    "tmf628": 8628,
    "tmf639": 8639,
    "device": 8700,
    "soc": 8710,
    "inbox": 8720,
    "audit": 8730,
    "gateway": 8080,
    "runner": 8800,
}
MCP_PORT_BASE = 9001  # MCP servers listen on 9001..9007
DEFAULT_TIMEOUT_S = 120.0
TIMEOUT_VARS = ("CLOSED_LOOP_RUNNER_TIMEOUT_S", "CLOSED_LOOP_PROXY_TIMEOUT_S")


class SettingsError(RuntimeError):
    """A required setting is missing or empty."""


@dataclass(frozen=True)
class Settings:
    tokens: Mapping[str, str] = field(repr=False)
    profile: str = DEFAULT_PROFILE
    commit: str = "unknown"

    def token(self, name: str) -> str:
        """Return one token by variable name (for example "CLOSED_LOOP_READ_TOKEN")."""
        try:
            return self.tokens[name]
        except KeyError:
            raise SettingsError(f"{name} was not requested when settings were loaded") from None

    def __repr__(self) -> str:  # never show token values
        return f"Settings(tokens=<{len(self.tokens)} hidden>, profile={self.profile!r}, commit={self.commit!r})"


def load(
    required: Iterable[str] = TOKEN_VARS,
    environ: Optional[Mapping[str, str]] = None,
) -> Settings:
    """Read the CLOSED_LOOP_* settings; fail fast naming (never echoing) missing tokens.

    `required` lists the token variables this service needs, so a mock does not
    need the gateway key and so on.
    """
    env = os.environ if environ is None else environ
    names = tuple(required)
    unknown = [n for n in names if n not in TOKEN_VARS]
    if unknown:
        raise SettingsError(f"unknown token variable(s): {', '.join(unknown)}")
    missing = [n for n in names if not env.get(n, "").strip()]
    if missing:
        raise SettingsError(
            "missing required setting(s): "
            + ", ".join(missing)
            + ". Generate per-run values with tools/gen_secrets.py; never commit them."
        )
    tokens = {n: env[n].strip() for n in names}
    profile = env.get("CLOSED_LOOP_PROFILE", "").strip() or DEFAULT_PROFILE
    commit = env.get("CLOSED_LOOP_COMMIT", "").strip() or "unknown"
    return Settings(tokens=tokens, profile=profile, commit=commit)


def timeout_seconds(name: str, environ: Optional[Mapping[str, str]] = None) -> float:
    """One named timeout in seconds (default 120); a bad value fails fast."""
    if name not in TIMEOUT_VARS:
        raise SettingsError(f"unknown timeout variable: {name}")
    env = os.environ if environ is None else environ
    raw = env.get(name, "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a number of seconds") from None
    if not 0 < value <= 3600:
        raise SettingsError(f"{name} must be between 0 and 3600 seconds")
    return value
