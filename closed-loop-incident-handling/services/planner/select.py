"""Driver selection from the run profile and the environment.

driver_from_env(profile, agent_token) returns the deterministic planner
unless the profile says agent_driver: openai-compatible and CLOSED_LOOP_AGENT_ENDPOINT
is set. In that case it returns the OpenAI-compatible driver, with the model
name from CLOSED_LOOP_AGENT_MODEL (required) and the endpoint token from
CLOSED_LOOP_AGENT_TOKEN (optional). The gateway URL comes from the profile's
tool_path.gateway_url. CI never sets CLOSED_LOOP_AGENT_ENDPOINT, so CI always runs the
planner.

`profile` is a profile path (absolute, or relative to closed-loop-incident-handling/) or an
already loaded profile mapping.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional, Union

import yaml

from planner.deterministic import DeterministicPlanner
from planner.openai_driver import DEFAULT_MAX_STEPS, OpenAIDriver

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
DRIVERS = ("planner", "openai-compatible")
DEFAULT_GATEWAY_URL = "http://127.0.0.1:8080"


class DriverError(ValueError):
    """The profile or environment cannot select a driver."""


def _load(profile: Union[str, Path, Mapping]) -> Mapping:
    if isinstance(profile, Mapping):
        return profile
    path = Path(profile)
    if not path.is_absolute():
        path = CLOSED_LOOP_ROOT / path
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise DriverError("profile must be a mapping")
    return data


def driver_from_env(
    profile: Union[str, Path, Mapping],
    agent_token: str,
    environ: Optional[Mapping[str, str]] = None,
    gateway_url: Optional[str] = None,
    max_steps: int = DEFAULT_MAX_STEPS,
):
    env = os.environ if environ is None else environ
    data = _load(profile)
    driver = str(data.get("agent_driver", "planner"))
    if driver not in DRIVERS:
        raise DriverError(f"agent_driver must be one of {', '.join(DRIVERS)}")
    url = gateway_url or (data.get("tool_path") or {}).get("gateway_url") or DEFAULT_GATEWAY_URL
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise DriverError("tool_path.gateway_url must be http(s)")

    endpoint = env.get("CLOSED_LOOP_AGENT_ENDPOINT", "").strip()
    if driver != "openai-compatible" or not endpoint:
        return DeterministicPlanner(url, agent_token)

    if not endpoint.startswith(("http://", "https://")):
        raise DriverError("CLOSED_LOOP_AGENT_ENDPOINT must be http(s)")
    model = env.get("CLOSED_LOOP_AGENT_MODEL", "").strip()
    if not model:
        raise DriverError("the model driver needs CLOSED_LOOP_AGENT_MODEL (a pinned model revision)")
    token = env.get("CLOSED_LOOP_AGENT_TOKEN", "").strip()
    return OpenAIDriver(endpoint, model, token, url, agent_token, max_steps=max_steps)
