"""Collect every log a tape run produced, through the admin and read APIs.

- gateway audit (since the per-tape reset, so cursor 0)
- every write-tracked mock's /admin/writes (tmf642, tmf621, device, audit)
  plus the inbox (the harness's own puts) and the SOC
- the audit store's records and operations messages
- SOC cases
- runner job records (with node launched flags) and the stage register
- end state of the alarm, ticket, and device mocks

The transcript, confirmations, and per-step write cursors live on the TapeRun.
"""

from __future__ import annotations

from harness.web import ok

# Mocks whose write logs are attributed to tape steps (inbox writes are the harness's own).
WRITE_MOCKS = ("tmf642", "tmf621", "device", "audit")
STATE_MOCKS = ("tmf642", "tmf621", "device")


def write_counts(stack) -> dict:
    """Current length of every write-tracked mock's write log."""
    admin = stack.admin_token
    return {m: len(ok("GET", stack.urls[m] + "/admin/writes", admin)) for m in WRITE_MOCKS}


def collect(stack) -> dict:
    admin, read = stack.admin_token, stack.read_token
    urls = stack.urls
    return {
        "gateway_audit": ok("GET", urls["gateway"] + "/admin/audit?since=0", admin)["entries"],
        "writes": {m: ok("GET", urls[m] + "/admin/writes", admin) for m in WRITE_MOCKS + ("inbox", "soc")},
        "audit_records": ok("GET", urls["audit"] + "/audit", admin),
        "ops_messages": ok("GET", urls["audit"] + "/ops-message", admin),
        "soc_cases": ok("GET", urls["soc"] + "/case", admin),
        "jobs": ok("GET", urls["runner"] + "/jobs", read)["jobs"],
        "stage_register": ok("GET", urls["runner"] + "/admin/stage-register", admin),
        "state": {m: ok("GET", urls[m] + "/admin/state", admin) for m in STATE_MOCKS},
    }
