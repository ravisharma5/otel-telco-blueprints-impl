"""Result and failure-first summary of one workflow run, for the caller.

Result values follow the audit record: executed, routed_to_human, blocked,
no_change, failed. When anything failed the summary starts with "Failed:" and
names the failed node first, so the agent and the operator see the failure
before anything else.

When the audit job ran and succeeded, its published audit {result,
failure_first_summary} is the answer: the audit job reads every node's result
(for example a skipped alarm clear), and the record, the ticket note, and the
reply to the agent then carry the same line. The node-status mapping below is
the fallback when audit failed or published nothing; the two use the same
summary forms.
"""

from __future__ import annotations

import re

from runner.graph import WorkflowResult

SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ROUTED = ("reject", "timeout")
RESULTS = ("executed", "routed_to_human", "blocked", "no_change", "failed")


def _device(action_request) -> str:
    """Device name from the request parameters, only if it is a plain name."""
    try:
        device = action_request["proposed_step"]["parameters"]["device"]
    except (KeyError, TypeError):
        return ""
    return device if isinstance(device, str) and SAFE_NAME.match(device) else ""


def _status(result: WorkflowResult, ident: str) -> str:
    node = result.node(ident)
    return node.status if node else "skipped"


def summarize(result: WorkflowResult, action_request) -> dict:
    """{outcome, result, failure_first_summary} for a finished workflow."""
    art = result.artifacts
    outcome = art.get("gate_outcome")
    device = _device(action_request)
    on = f" on {device}" if device else ""
    failed = result.failed_nodes()
    approval = art.get("approval") if isinstance(art.get("approval"), dict) else None

    audit = art.get("audit") if isinstance(art.get("audit"), dict) else None
    if (
        audit
        and _status(result, "audit") == "successful"
        and audit.get("result") in RESULTS
        and isinstance(audit.get("failure_first_summary"), str)
        and audit["failure_first_summary"].strip()
        and (audit["result"] == "failed") == audit["failure_first_summary"].startswith("Failed:")
        and not (failed and audit["result"] not in ("failed", "routed_to_human"))
    ):
        return {"outcome": outcome, "result": audit["result"], "failure_first_summary": audit["failure_first_summary"]}

    # An approver's reject or a timeout routes to a human; it is not a failure.
    if failed == ["approve"] and approval and approval.get("decision") in ROUTED:
        text = "approver rejected" if approval["decision"] == "reject" else "approval timed out"
        return {"outcome": outcome, "result": "routed_to_human", "failure_first_summary": f"Routed to human: {text}"}

    if failed or result.status == "failed":
        first = failed[0] if failed else "workflow"
        parts = [f"Failed: {first}{on}"]
        rollback = _status(result, "rollback")
        if rollback == "successful":
            parts.append("rolled back")
        elif rollback == "failed":
            parts.append("rollback failed")
        parts.extend(f"{other} failed" for other in failed[1:] if other != "rollback")
        return {"outcome": outcome, "result": "failed", "failure_first_summary": ", ".join(parts)}

    if outcome in ("ACT", "REVIEW") and _status(result, "run") == "successful" and _status(result, "verify") == "successful":
        playbook = action_request.get("playbook_id") if isinstance(action_request, dict) else None
        name = playbook if isinstance(playbook, str) and SAFE_NAME.match(playbook) else "the playbook"
        text = f"Executed: {name}{on}, verified"
        if _status(result, "clear_alarm") == "successful":
            text += ", alarm cleared"
        return {"outcome": outcome, "result": "executed", "failure_first_summary": text}

    if outcome == "NOTIFY":
        return {"outcome": outcome, "result": "no_change", "failure_first_summary": "No change: gate outcome NOTIFY, operations notified"}
    if outcome == "LOOK":
        return {"outcome": outcome, "result": "no_change", "failure_first_summary": "No change: gate outcome LOOK"}

    rejection = art.get("gate_rejection") if isinstance(art.get("gate_rejection"), dict) else None
    text = "Blocked: gate outcome STOP"
    if rejection and isinstance(rejection.get("reason"), str):
        text += f" ({rejection['reason']})"
    return {"outcome": outcome or "STOP", "result": "blocked", "failure_first_summary": text}
