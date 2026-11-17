"""Deterministic planner: the default agent driver, used by CI.

It replays one tape's recorded steps, in order, through the tool gateway with
an agent JWT, and records a transcript of every call and result. No model is
involved.

- tool_call: calls <server>_<tool> through the gateway. A gateway or tool
  error is recorded, never raised: text starting "denied" is status denied,
  "response withheld:" is withheld, anything else is error. The planner then
  goes on with the next step.
- action_request: calls action_submit_action_request with the request body
  only. The tape's recorded_decision, ground_truth_label, expected, and the
  tape's approvals never leave the planner; the harness loads labels and
  approvals into the mocks itself. A runner result whose
  failure_first_summary starts "Failed:" is status failed.
- sme_confirmation: recorded as skipped. The harness runs it at this point
  in the step order; the planner sends nothing.
- final_reply: when any earlier entry failed, the first line is "Failed: "
  plus a short summary built from those entries (tool or job name and error
  text), so failure-first wording is measured, not authored. The tape's text
  follows and is marked authored.

The planner does not compare anything with the tape's expectations; the
harness does.

step() handles one tape step, so a harness can interleave its own steps;
run() opens a session, steps through the whole tape, and closes.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Optional

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError

from planner.transcript import Transcript, TranscriptEntry, runner_summary

WRITE_TOOL = ("action", "submit_action_request")
CLIENT_TIMEOUT_S = 180  # longer than the gateway's backend timeout (120 s default)


def mcp_url(gateway_url: str) -> str:
    url = gateway_url.rstrip("/")
    return url if url.endswith("/mcp") else url + "/mcp"


def result_payload(result) -> Any:
    """What the agent sees of a successful tool result: JSON when there is some, else the text."""
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        if set(structured) == {"result"}:
            return structured["result"]
        return structured
    texts = [getattr(block, "text", "") for block in (getattr(result, "content", None) or [])]
    text = "\n".join(t for t in texts if t)
    try:
        return json.loads(text)
    except ValueError:
        return text


def error_status(text: str) -> str:
    if text.startswith("denied"):
        return "denied"
    if text.startswith("response withheld:"):
        return "withheld"
    return "error"


def error_payload(text: str) -> Any:
    """A runner body sent back as a tool error stays JSON; other error text stays text."""
    if text.startswith("{"):
        try:
            body = json.loads(text)
        except ValueError:
            return text
        if isinstance(body, dict):
            return body
    return text


class GatewaySession:
    """One fastmcp Client session on the gateway, and the call-to-entry mapping both drivers share."""

    def __init__(self, gateway_url: str, token: str):
        self.gateway_url = gateway_url
        self.token = token
        self._client: Optional[Client] = None

    def __repr__(self) -> str:  # never show the token
        return f"{type(self).__name__}(gateway_url={self.gateway_url!r}, token=<hidden>)"

    async def open(self) -> None:
        if self._client is not None:
            return
        transport = StreamableHttpTransport(mcp_url(self.gateway_url))
        client = Client(transport, auth=self.token, timeout=CLIENT_TIMEOUT_S)
        await client.__aenter__()
        self._client = client

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.__aexit__(None, None, None)

    @property
    def client(self) -> Client:
        if self._client is None:
            raise RuntimeError("call open() first")
        return self._client

    async def list_tools(self) -> list:
        return await self.client.list_tools()

    async def call(self, step: int, server: Optional[str], tool: str, arguments: dict, name: Optional[str] = None) -> TranscriptEntry:
        """Call one tool through the gateway and turn the outcome into a transcript entry."""
        name = name or f"{server}_{tool}"
        kind = "action_request" if (server, tool) == WRITE_TOOL else "tool_call"
        try:
            result = await self.client.call_tool(name, arguments)
        except ToolError as exc:
            text = str(exc)
            payload = error_payload(text)
            status = error_status(text)
            summary = runner_summary(payload)
            if kind == "action_request" and (text.startswith("Failed:") or (summary or "").startswith("Failed:")):
                status = "failed"
            return TranscriptEntry(step=step, kind=kind, server=server, tool=tool, arguments=arguments, status=status, result=payload)
        payload = result_payload(result)
        status = "ok"
        if kind == "action_request" and (runner_summary(payload) or "").startswith("Failed:"):
            status = "failed"
        return TranscriptEntry(step=step, kind=kind, server=server, tool=tool, arguments=arguments, status=status, result=payload)


class DeterministicPlanner(GatewaySession):
    """Replays tape steps through the gateway; see the module docstring."""

    name = "planner"

    def __init__(self, gateway_url: str, token: str):
        super().__init__(gateway_url, token)
        self.transcript = Transcript()

    async def open(self) -> None:
        self.transcript = Transcript()
        await super().open()

    async def step(self, step: dict) -> TranscriptEntry:
        index = self.transcript.next_step()
        if not isinstance(step, dict):
            raise ValueError("a tape step must be a mapping")
        if "tool_call" in step:
            call = step["tool_call"]
            entry = await self.call(index, call["server"], call["tool"], copy.deepcopy(call.get("arguments") or {}))
            return self.transcript.append(entry)
        if "action_request" in step:
            # The request body only: never recorded_decision, ground_truth_label, expected, or approvals.
            body = copy.deepcopy(step["action_request"]["request"])
            entry = await self.call(index, *WRITE_TOOL, {"request": body})
            return self.transcript.append(entry)
        if "sme_confirmation" in step:
            conf = step["sme_confirmation"]
            return self.transcript.append(
                TranscriptEntry(
                    step=index,
                    kind="sme_confirmation",
                    arguments={"request_id": conf.get("request_id"), "by_role": conf.get("by_role")},
                    status="skipped",
                    result="run by the harness",
                )
            )
        if "final_reply" in step:
            return self.transcript.final_reply(str(step["final_reply"]))
        raise ValueError(f"unknown tape step: {sorted(step)}")

    async def run(self, tape: dict) -> Transcript:
        await self.open()
        try:
            for step in tape["steps"]:
                await self.step(step)
        finally:
            await self.close()
        return self.transcript
