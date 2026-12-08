"""The agent's only write path: submit_action_request, plus job_status.

- submit_action_request(request) POSTs the action request to the runner's
  /trigger with CLOSED_LOOP_RUNNER_TOKEN and returns the runner's result body as is
  (failure_first_summary first). The runner, not this server, checks the
  request, applies the skip table, reads the label where the Decision call
  runs, applies the stage and class ceilings, and runs
  the workflow.
- A runner reply that is not 200 is raised as a tool error. When the body
  carries a failure_first_summary (for example the 409 for a repeated
  request_id), the error text is that body as JSON, unchanged.
- A timeout or a connection failure is raised as a tool error that starts
  "Failed: action request not completed". It is never reported as success.
  The runner client's timeout is CLOSED_LOOP_RUNNER_TIMEOUT_S (default 120 seconds,
  longer than a full workflow run).
- job_status(request_id) GETs the runner's /jobs?request_id= with
  CLOSED_LOOP_READ_TOKEN (the runner serves job records to the read token only).

Run with `python -m mcp_servers.action_request` (port 9007).
"""

from __future__ import annotations

import json
import re
from typing import Optional

import httpx2
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from common.settings import timeout_seconds
from mcp_servers.base import READ_TIMEOUT_S, bearer, profile_url, serve

NAME = "action"
REQUEST_ID_RE = re.compile(r"^[a-z]+(-[0-9]{4})+$")
FAILED = "Failed: action request not completed"


def create_server(runner_url: Optional[str] = None) -> FastMCP:
    url = runner_url or profile_url("runner_url")
    timeout_s = timeout_seconds("CLOSED_LOOP_RUNNER_TIMEOUT_S")
    trigger_headers = bearer("CLOSED_LOOP_RUNNER_TOKEN")
    read_headers = bearer("CLOSED_LOOP_READ_TOKEN")
    server = FastMCP(NAME, instructions="Submit action requests to the gated workflow and read job status.")
    server.closed_loop_runner_timeout_s = timeout_s

    @server.tool
    async def submit_action_request(request: dict) -> dict:
        """Submit one action request to the gated workflow and return its result.

        The workflow decides the outcome (LOOK, NOTIFY, REVIEW, ACT, or STOP);
        the result leads with a failure-first summary.
        """
        if not isinstance(request, dict):
            raise ToolError("request must be a JSON object (an action request)")
        try:
            async with httpx2.AsyncClient(base_url=url, headers=trigger_headers, timeout=timeout_s) as client:
                resp = await client.post("/trigger", json=request)
        except httpx2.TimeoutException:
            raise ToolError(
                f"{FAILED} (no answer from the workflow within {timeout_s:g} s; the outcome is unknown, check job_status)"
            ) from None
        except httpx2.HTTPError as exc:
            raise ToolError(f"{FAILED} (workflow unreachable: {type(exc).__name__})") from None
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code == 200 and isinstance(body, dict):
            return body
        if isinstance(body, dict) and "failure_first_summary" in body:
            raise ToolError(json.dumps(body))
        detail = body.get("error") if isinstance(body, dict) else None
        raise ToolError(f"{FAILED} (workflow returned HTTP {resp.status_code}{': ' + str(detail)[:200] if detail else ''})")

    @server.tool
    async def job_status(request_id: str) -> dict:
        """Return the workflow job records for one request_id."""
        if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id):
            raise ToolError("request_id must look like req-3107-0001")
        try:
            async with httpx2.AsyncClient(base_url=url, headers=read_headers, timeout=READ_TIMEOUT_S) as client:
                resp = await client.get("/jobs", params={"request_id": request_id})
        except httpx2.HTTPError as exc:
            raise ToolError(f"job status unavailable: {type(exc).__name__}") from None
        if resp.status_code != 200:
            raise ToolError(f"job status unavailable: HTTP {resp.status_code}")
        return resp.json()

    return server


def main() -> None:
    serve(create_server(), NAME, required=("CLOSED_LOOP_RUNNER_TOKEN", "CLOSED_LOOP_READ_TOKEN"))


if __name__ == "__main__":
    main()
