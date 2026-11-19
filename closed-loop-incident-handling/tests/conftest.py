"""Shared fixtures: repository paths and per-test random tokens."""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[1]
IMPL_ROOT = CLOSED_LOOP_ROOT.parent

TOKEN_VARS = (
    "CLOSED_LOOP_READ_TOKEN",
    "CLOSED_LOOP_WRITE_TOKEN",
    "CLOSED_LOOP_ADMIN_TOKEN",
    "CLOSED_LOOP_RUNNER_TOKEN",
    "CLOSED_LOOP_GATEWAY_KEY",
    "CLOSED_LOOP_SOC_TOKEN",
)


@pytest.fixture(scope="session")
def closed_loop_root() -> Path:
    return CLOSED_LOOP_ROOT


@pytest.fixture(scope="session")
def impl_root() -> Path:
    return IMPL_ROOT


@pytest.fixture(scope="session")
def schemas_dir() -> Path:
    return CLOSED_LOOP_ROOT / "schemas"


@pytest.fixture(scope="session")
def vendored_schema_path() -> Path:
    return CLOSED_LOOP_ROOT / "vendor" / "decision-gate.schema.json"


@pytest.fixture(scope="session")
def policy_path() -> Path:
    return CLOSED_LOOP_ROOT / "ansible" / "policy" / "noc-gate-policy-1.yml"


@pytest.fixture(scope="session")
def stage_register_path() -> Path:
    return CLOSED_LOOP_ROOT / "ansible" / "policy" / "stage-register.yml"


@pytest.fixture
def tokens(monkeypatch) -> dict:
    """Set random CLOSED_LOOP_* tokens for one test and return them."""
    values = {name: secrets.token_urlsafe(24) for name in TOKEN_VARS}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CLOSED_LOOP_PROFILE", "config/offline.yml")
    monkeypatch.setenv("CLOSED_LOOP_COMMIT", "0" * 40)
    return values
