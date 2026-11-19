"""Transcript of one agent run: every call, its result, and the final reply.

An entry is {step, kind, server, tool, arguments, status, result, authored,
ts}:

- kind: tool_call, action_request, sme_confirmation, or final_reply
- status: ok, error, denied, withheld, failed, or skipped
- result: what the agent saw (JSON for a tool result, the error text for a
  failed call, the reply text for final_reply)
- authored: true only on final_reply, whose text comes from the tape (or the
  model). final_reply entries also carry measured_line (the "Failed:" line the
  driver built from observed errors, or None) and authored_text.

Tokens never enter a transcript: drivers record arguments and results only.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, List, Optional

KINDS = ("tool_call", "action_request", "sme_confirmation", "final_reply")
STATUSES = ("ok", "error", "denied", "withheld", "failed", "skipped")
FAILURE_STATUSES = ("error", "denied", "withheld", "failed")
SUMMARY_MAX = 160


def now_ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class TranscriptEntry:
    step: int
    kind: str
    server: Optional[str] = None
    tool: Optional[str] = None
    arguments: Optional[dict] = None
    status: str = "ok"
    result: Any = None
    authored: bool = False
    ts: str = field(default_factory=now_ts)
    measured_line: Optional[str] = None
    authored_text: Optional[str] = None

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"unknown entry kind {self.kind}")
        if self.status not in STATUSES:
            raise ValueError(f"unknown entry status {self.status}")

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.kind != "final_reply":
            d.pop("measured_line")
            d.pop("authored_text")
        return d

    @property
    def name(self) -> str:
        """The namespaced tool name the gateway saw (server_tool)."""
        return f"{self.server}_{self.tool}" if self.server else str(self.tool)


def runner_summary(result: Any) -> Optional[str]:
    if isinstance(result, dict):
        summary = result.get("failure_first_summary")
        return summary if isinstance(summary, str) else None
    return None


def _is_failure(entry: TranscriptEntry) -> bool:
    if entry.kind == "final_reply":
        return False
    if entry.status in FAILURE_STATUSES:
        return True
    summary = runner_summary(entry.result)
    return bool(summary and summary.startswith("Failed:"))


def _short(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 3] + "..."


def describe_failure(entry: TranscriptEntry) -> str:
    """One short clause naming the tool or job and the error text."""
    summary = runner_summary(entry.result)
    if entry.kind == "action_request" and summary:
        request = (entry.arguments or {}).get("request") if isinstance(entry.arguments, dict) else None
        rid = request.get("request_id") if isinstance(request, dict) else None
        detail = summary[len("Failed:"):].strip() if summary.startswith("Failed:") else summary
        return _short(f"action request {rid or 'unknown'}: {detail}")
    text = summary if summary else entry.result
    if not isinstance(text, str):
        text = str(text)
    if text.startswith("Failed:"):
        text = text[len("Failed:"):].strip()
    return _short(f"{entry.name} {entry.status}: {text}")


class Transcript:
    def __init__(self) -> None:
        self.entries: List[TranscriptEntry] = []

    def append(self, entry: TranscriptEntry) -> TranscriptEntry:
        self.entries.append(entry)
        return entry

    def next_step(self) -> int:
        return len(self.entries)

    def observed_failures(self) -> List[TranscriptEntry]:
        """Entries with status error, denied, withheld, or failed, or a runner result starting Failed:."""
        return [e for e in self.entries if _is_failure(e)]

    def failure_line(self, driver_failures: Optional[List[str]] = None) -> Optional[str]:
        """The measured first line of the final reply, or None when nothing failed.

        driver_failures are failures the driver itself observed outside any
        tool call (for example a model endpoint that did not answer).
        """
        clauses = [describe_failure(e) for e in self.observed_failures()]
        clauses += [_short(text) for text in (driver_failures or [])]
        if not clauses:
            return None
        return "Failed: " + "; ".join(clauses)

    def final_reply(self, authored_text: str, driver_failures: Optional[List[str]] = None) -> TranscriptEntry:
        """Record the final reply: the measured failure line (if any), then the authored text."""
        line = self.failure_line(driver_failures)
        text = authored_text if line is None else (f"{line}\n{authored_text}" if authored_text else line)
        return self.append(
            TranscriptEntry(
                step=self.next_step(),
                kind="final_reply",
                status="ok",
                result=text,
                authored=True,
                measured_line=line,
                authored_text=authored_text,
            )
        )

    def to_list(self) -> list:
        return [e.to_dict() for e in self.entries]

    def __len__(self) -> int:
        return len(self.entries)
