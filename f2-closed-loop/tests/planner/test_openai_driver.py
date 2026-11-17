"""Optional OpenAI-compatible driver against a fake chat-completions server.

The fake model server is local and scripted; no test sets a real endpoint.
"""

from __future__ import annotations

import json

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from gw_support import serve_app
from planner_support import dumps, sample_tape

pytestmark = pytest.mark.stack

MODEL = "fake-agent-model"
MODEL_TOKEN = "model-token-not-a-secret-0001"


def tool_call_reply(name: str, arguments: str = "{}", call_id: str = "call_1") -> dict:
    return {
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}],
                },
            }
        ]
    }


def final_reply(text: str) -> dict:
    return {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}


class FakeModel:
    """Answers /v1/chat/completions from a script, then repeats the last answer."""

    def __init__(self):
        self.requests: list = []
        self.headers: list = []
        self.script: list = []

    def app(self):
        async def completions(request: Request):
            self.headers.append(dict(request.headers))
            body = await request.json()
            self.requests.append(body)
            idx = min(len(self.requests) - 1, len(self.script) - 1)
            return JSONResponse(self.script[idx])

        return Starlette(routes=[Route("/v1/chat/completions", completions, methods=["POST"])])


@pytest.fixture(scope="module")
def model_server():
    fake = FakeModel()
    with serve_app(fake.app()) as url:
        fake.url = url
        yield fake


@pytest.fixture
def model(model_server):
    model_server.requests.clear()
    model_server.headers.clear()
    model_server.script = [tool_call_reply("tmf642_list_alarms"), final_reply("One major alarm on pe7; no change requested.")]
    return model_server


def driver(stack, model, max_steps: int = 12):
    from planner.openai_driver import OpenAIDriver

    return OpenAIDriver(model.url, MODEL, MODEL_TOKEN, stack.gateway_url, stack.token("act"), max_steps=max_steps)


async def gateway_tool_names(stack) -> list:
    async with stack.client(stack.token("act")) as c:
        return sorted(t.name for t in await c.list_tools())


async def test_one_tool_call_then_final_reply(fresh, model):
    t = await driver(fresh, model).run(sample_tape())
    entries = t.to_list()
    assert [e["kind"] for e in entries] == ["tool_call", "final_reply"]
    call = entries[0]
    assert (call["server"], call["tool"], call["status"]) == ("tmf642", "list_alarms", "ok")
    assert [a["id"] for a in call["result"]] == ["alm-3107"]
    assert entries[1]["result"] == "One major alarm on pe7; no change requested."
    assert entries[1]["authored"] is True and entries[1]["measured_line"] is None
    assert [(a["server"], a["tool"]) for a in fresh.audit()] == [("tmf642", "list_alarms")]


async def test_tools_offered_equal_the_gateway_list_for_the_token(fresh, model):
    await driver(fresh, model).run(sample_tape())
    offered = sorted(t["function"]["name"] for t in model.requests[0]["tools"])
    assert offered == await gateway_tool_names(fresh)
    assert "tmf642_clear_alarm" not in offered
    assert all(t["type"] == "function" and "parameters" in t["function"] for t in model.requests[0]["tools"])


async def test_request_shape_and_tool_result_round_trip(fresh, model):
    await driver(fresh, model).run(sample_tape())
    first, second = model.requests
    assert first["model"] == MODEL
    system = first["messages"][0]
    assert system["role"] == "system"
    assert "action_submit_action_request" in system["content"]
    assert "Failed:" in system["content"]
    assert first["messages"][1]["role"] == "user" and "alm-3107" in first["messages"][1]["content"]
    tool_msg = second["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_1"
    assert "alm-3107" in tool_msg["content"]
    assert second["messages"][-2]["role"] == "assistant"


async def test_model_sees_only_the_trigger_not_the_tape(fresh, model):
    tape = sample_tape(final_reply="authored reply text that the model must not see")
    await driver(fresh, model).run(tape)
    sent = json.dumps(model.requests)
    for leaked in ("recorded_decision", "ground_truth_label", "authored reply text", "decided_by_role", "req-3107-0001"):
        assert leaked not in sent


async def test_tokens_stay_where_they_belong(fresh, model):
    d = driver(fresh, model)
    t = await d.run(sample_tape())
    assert all(h.get("authorization") == f"Bearer {MODEL_TOKEN}" for h in model.headers)
    sent = json.dumps(model.requests) + json.dumps(model.headers)
    assert d.agent_token not in sent
    text = dumps(t)
    assert MODEL_TOKEN not in text and d.agent_token not in text
    for value in fresh.tokens.values():
        assert value not in text and value not in sent
    assert MODEL_TOKEN not in repr(d) and d.agent_token not in repr(d)


async def test_denied_call_goes_back_to_the_model_and_leads_the_reply(fresh, model):
    model.script = [tool_call_reply("tmf642_clear_alarm", '{"id": "alm-3107"}'), final_reply("Alarm cleared.")]
    t = await driver(fresh, model).run(sample_tape())
    entries = t.to_list()
    assert entries[0]["status"] == "denied"
    assert model.requests[1]["messages"][-1]["content"].startswith("denied")
    first_line, _, rest = entries[-1]["result"].partition("\n")
    assert first_line.startswith("Failed:") and "tmf642_clear_alarm" in first_line
    assert rest == "Alarm cleared."
    assert fresh.writes("tmf642") == []


async def test_bad_arguments_are_an_error_and_never_reach_the_gateway(fresh, model):
    model.script = [tool_call_reply("tmf642_get_alarm", "{not json"), final_reply("Done.")]
    before = fresh.audit_count()
    t = await driver(fresh, model).run(sample_tape())
    entries = t.to_list()
    assert entries[0]["status"] == "error"
    assert fresh.audit_count() == before
    assert entries[-1]["result"].startswith("Failed:")


async def test_submit_goes_through_the_gated_write_path(fresh, model):
    body = sample_tape()["steps"][2]["action_request"]["request"]
    model.script = [tool_call_reply("action_submit_action_request", json.dumps({"request": body})), final_reply("Submitted.")]
    t = await driver(fresh, model).run(sample_tape())
    entries = t.to_list()
    assert entries[0]["kind"] == "action_request" and entries[0]["status"] == "ok"
    assert fresh.runner.triggers == [body]


async def test_max_steps_caps_the_loop(fresh, model):
    model.script = [tool_call_reply("tmf642_list_alarms")]
    t = await driver(fresh, model, max_steps=3).run(sample_tape())
    assert len(model.requests) == 3
    entries = t.to_list()
    assert [e["kind"] for e in entries] == ["tool_call"] * 3 + ["final_reply"]
    assert entries[-1]["result"].startswith("Failed:")
    assert "3" in entries[-1]["result"].splitlines()[0]


async def test_model_endpoint_error_is_reported_as_failed(fresh):
    from planner.openai_driver import OpenAIDriver

    d = OpenAIDriver("http://127.0.0.1:9", MODEL, MODEL_TOKEN, fresh.gateway_url, fresh.token("act"), max_steps=2)
    t = await d.run(sample_tape())
    reply = t.to_list()[-1]
    assert reply["kind"] == "final_reply"
    assert reply["result"].startswith("Failed:")
    assert MODEL_TOKEN not in dumps(t)
