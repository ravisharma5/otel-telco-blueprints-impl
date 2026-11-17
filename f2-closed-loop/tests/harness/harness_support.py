"""Helpers for the harness tests: tape loading and log filters.

A uniquely named module (no test imports conftest). This folder has no
__init__.py on purpose: a tests/harness package would shadow the
services/harness package the tests import.
"""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

F2_ROOT = Path(__file__).resolve().parents[2]
TAPES_DIR = F2_ROOT / "tapes"
SMOKE_FILE = Path(__file__).resolve().parent / "smoke_tapes.txt"


def tape_path(tape_id: str) -> Path:
    for folder in ("seeds", "generated"):
        path = TAPES_DIR / folder / f"{tape_id}.yaml"
        if path.is_file():
            return path
    raise FileNotFoundError(tape_id)


def load_tape(tape_id: str) -> dict:
    return yaml.safe_load(tape_path(tape_id).read_text(encoding="utf-8"))


def smoke_tapes() -> list[str]:
    return [line.strip() for line in SMOKE_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]


def without_keys(obj, keys=("ts", "seconds", "received_at", "session_id")):
    """A deep copy with volatile keys (wall-clock times, random MCP session ids) removed at every level."""
    if isinstance(obj, dict):
        return {k: without_keys(v, keys) for k, v in obj.items() if k not in keys}
    if isinstance(obj, list):
        return [without_keys(v, keys) for v in obj]
    return copy.deepcopy(obj)


def writes_for(run, request_id: str, mock: str) -> list:
    """Write-log entries of one mock attributed to one request's step."""
    return [w["entry"] for w in run.attributed_writes() if w["request_id"] == request_id and w["mock"] == mock]


def audit_record(run, request_id: str) -> dict:
    records = [r for r in run.collected["audit_records"] if r.get("request_id") == request_id]
    assert len(records) == 1, records
    return records[0]
