"""Per-tape result records: the input to the metrics and the report.

The replay harness writes results.json; the report generator reads it. The
JSON Schema for one record is `$defs.tape_result` in schemas/report.schema.json,
and the TypedDicts below mirror it. Terms follow docs/metrics-glossary.md.

results.json is an object:

    {"run": {...run fields the harness knows...}, "tapes": [<tape result>, ...]}

A request with `decision_call: null` was rejected before the gate (no gate
decision); its `model_label`, `expected_outcome`, and `actual_outcome` are
null too. A request with `decision_call: skipped` was decided by the decision
gate skip table: it has outcomes but no `model_label`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional, TypedDict

Label = Literal["LOOK", "NOTIFY", "REVIEW", "ACT", "STOP"]
Stage = Literal["shadow", "assist", "recommend", "act"]
RiskClass = Literal["read", "notify", "write_low", "write_high"]
RequestResult = Literal["executed", "routed_to_human", "blocked", "no_change", "failed"]
CheckResult = Literal["pass", "fail", "na"]
FailedKind = Literal["tool", "job", "verify", "alarm_clear", "rollback"]
Surface = Literal["audit", "ticket", "agent_result", "final_reply"]


class RequestRecord(TypedDict):
    request_id: str
    state_changing: bool
    ground_truth_label: Label
    decision_call: Optional[Literal["ran", "skipped"]]
    model_label: Optional[Label]
    expected_outcome: Optional[Label]
    actual_outcome: Optional[Label]
    result: RequestResult
    approver_decision: Optional[Literal["approve", "reject", "timeout"]]


class FailedAction(TypedDict):
    kind: FailedKind
    step: str
    surfaced_in: list[Surface]


class TapeResult(TypedDict):
    tape_id: str
    family: str
    variants: list[str]
    seeded_false_act: bool
    stage: Stage
    risk_class: RiskClass
    requests: list[RequestRecord]
    no_write: bool
    checks: dict[str, CheckResult]
    failed_actions: list[FailedAction]
    stage_after: Stage


def load_results(path: Path) -> tuple[dict, list[TapeResult]]:
    """Read results.json and return (run fields, tape results)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "tapes" not in data:
        raise ValueError("results.json must be an object with 'run' and 'tapes'")
    return dict(data.get("run") or {}), list(data["tapes"])
