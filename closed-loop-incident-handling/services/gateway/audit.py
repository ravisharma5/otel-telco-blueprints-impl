"""Audit log of every tools/call at the gateway, including early rejections.

Each entry is one JSON line with exactly: user, server, tool, status,
request_id, session_id, ts. Status is ok, error, denied, or screened. No
arguments, results, or tokens are recorded; request_id is copied only from
submit_action_request arguments, and only when it looks like a request id.

Entries are kept in memory (served at GET /admin/audit) and, when a path is
given (CLOSED_LOOP_GATEWAY_AUDIT_FILE), appended to a JSONL file.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

STATUSES = ("ok", "error", "denied", "screened")


class AuditLog:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else None
        self.fixed_time: Optional[str] = None
        self._lines: list = []
        self._lock = threading.Lock()

    def now(self) -> str:
        return self.fixed_time or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def record(self, *, user, server, tool, status, request_id, session_id) -> dict:
        if status not in STATUSES:
            raise ValueError(f"audit status must be one of {', '.join(STATUSES)}")
        entry = {
            "user": user,
            "server": server,
            "tool": tool,
            "status": status,
            "request_id": request_id,
            "session_id": session_id,
            "ts": self.now(),
        }
        line = json.dumps(entry, sort_keys=True)
        with self._lock:
            self._lines.append(line)
            if self.path is not None:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        return entry

    def since(self, n: int) -> list:
        with self._lock:
            return [json.loads(line) for line in self._lines[n:]]

    def __len__(self) -> int:
        return len(self._lines)

    def reset(self, fixed_time: Optional[str] = None) -> None:
        with self._lock:
            self._lines.clear()
            self.fixed_time = fixed_time
