"""Compose mode: the harness reads the canary and the runner's ansible-core from the stack."""

from __future__ import annotations

from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import yaml

from harness import replay
from harness.listener import serve_app
from harness.loop import stack_from_profile
from harness_support import F2_ROOT

ENV = {"F2_ADMIN_TOKEN": "a" * 32, "F2_READ_TOKEN": "r" * 32, "F2_GATEWAY_KEY": "k" * 32}
PROFILE = yaml.safe_load((F2_ROOT / "config" / "compose.yml").read_text(encoding="utf-8"))


def test_stack_from_profile_reads_the_run_canary():
    stack = stack_from_profile(PROFILE, environ={**ENV, "F2_CANARY": "F2-CANARY-00112233aabbccdd"})
    assert stack.canary == "F2-CANARY-00112233aabbccdd"


def test_stack_from_profile_without_canary_lets_the_device_mock_choose():
    assert stack_from_profile(PROFILE, environ=ENV).canary is None


def test_runner_healthz_reports_its_ansible_core():
    from runner.app import create_app

    body = TestClient(create_app()).get("/healthz").json()
    assert body["status"] == "ok"
    assert body["ansible_core"].count(".") >= 2


def test_run_info_takes_ansible_core_from_the_runner_in_compose_mode(monkeypatch):
    app = Starlette(routes=[Route("/healthz", lambda r: JSONResponse({"status": "ok", "ansible_core": "2.18.20"}))])
    with serve_app(app) as url:
        stack = SimpleNamespace(label_source="recorded", node_mode="inline", local=False, urls={"runner": url})
        monkeypatch.setattr(replay.metadata, "version", lambda name: "9.9.9")
        info = replay.run_info({}, stack)
    assert info["ansible_core"] == "2.18.20"


def test_run_info_uses_the_local_ansible_core_for_the_local_stack(monkeypatch):
    stack = SimpleNamespace(label_source="recorded", node_mode="inline", local=True, urls={})
    monkeypatch.setattr(replay.metadata, "version", lambda name: "2.18.20")
    assert replay.run_info({}, stack)["ansible_core"] == "2.18.20"
