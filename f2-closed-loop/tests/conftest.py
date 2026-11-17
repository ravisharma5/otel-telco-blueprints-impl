"""Shared fixtures: repository paths and per-test random tokens."""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest

F2_ROOT = Path(__file__).resolve().parents[1]
IMPL_ROOT = F2_ROOT.parent

TOKEN_VARS = (
    "F2_READ_TOKEN",
    "F2_WRITE_TOKEN",
    "F2_ADMIN_TOKEN",
    "F2_RUNNER_TOKEN",
    "F2_GATEWAY_KEY",
    "F2_SOC_TOKEN",
)


@pytest.fixture(scope="session")
def f2_root() -> Path:
    return F2_ROOT


@pytest.fixture(scope="session")
def impl_root() -> Path:
    return IMPL_ROOT


@pytest.fixture(scope="session")
def schemas_dir() -> Path:
    return F2_ROOT / "schemas"


@pytest.fixture(scope="session")
def vendored_schema_path() -> Path:
    return F2_ROOT / "vendor" / "decision-gate.schema.json"


@pytest.fixture(scope="session")
def policy_path() -> Path:
    return F2_ROOT / "ansible" / "policy" / "noc-gate-policy-1.yml"


@pytest.fixture(scope="session")
def stage_register_path() -> Path:
    return F2_ROOT / "ansible" / "policy" / "stage-register.yml"


@pytest.fixture
def tokens(monkeypatch) -> dict:
    """Set random F2_* tokens for one test and return them."""
    values = {name: secrets.token_urlsafe(24) for name in TOKEN_VARS}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("F2_PROFILE", "config/offline.yml")
    monkeypatch.setenv("F2_COMMIT", "0" * 40)
    return values
