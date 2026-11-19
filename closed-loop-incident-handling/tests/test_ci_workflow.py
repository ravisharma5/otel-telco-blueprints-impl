"""The GitHub Actions workflow mirrors the local run with a read-only token."""

from __future__ import annotations

import re

import pytest
import yaml

from pathlib import Path

IMPL_ROOT = Path(__file__).resolve().parents[2]

WORKFLOW = IMPL_ROOT / ".github" / "workflows" / "closed-loop.yml"


@pytest.fixture(scope="module")
def text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def wf(text) -> dict:
    return yaml.safe_load(text)


def _triggers(wf) -> dict:
    # PyYAML reads the bare key `on` as True.
    return wf.get("on", wf.get(True))


def _runs(job) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_runs_on_push_and_pull_request(wf):
    triggers = _triggers(wf)
    assert "pull_request" in triggers
    assert triggers["push"]["branches"] == ["main"]
    assert "pull_request_target" not in triggers


def test_token_is_read_only(wf):
    assert wf["permissions"] == {"contents": "read"}
    for name, job in wf["jobs"].items():
        assert job.get("permissions", {"contents": "read"}) == {"contents": "read"}, name


def test_every_action_is_pinned_to_a_sha(text):
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses
    for ref in uses:
        assert re.match(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", ref), ref


def test_checkout_never_persists_credentials(wf):
    for name, job in wf["jobs"].items():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") is False, name


def test_jobs_and_timeouts(wf):
    assert set(wf["jobs"]) == {"unit", "cores", "replay"}
    for name, job in wf["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), name
    assert wf["jobs"]["unit"]["timeout-minutes"] >= 10
    assert wf["jobs"]["cores"]["timeout-minutes"] >= 10
    assert wf["jobs"]["replay"]["timeout-minutes"] >= 20


def test_unit_job(wf):
    runs = _runs(wf["jobs"]["unit"])
    assert "uv sync --locked" in runs
    assert "make closed-loop-collections" in runs
    assert 'pytest -q -m "not slow and not stack"' in runs
    assert "ansible-lint" in runs
    assert "gen_tapes.py --check" in runs
    assert "harness.report --check" in runs
    assert "test_public_tree.py" in runs


def test_cores_job(wf):
    assert "make closed-loop-test-cores" in _runs(wf["jobs"]["cores"])


def test_replay_job(wf):
    job = wf["jobs"]["replay"]
    assert job["runs-on"] == "ubuntu-24.04"
    runs = _runs(job)
    assert "podman-compose==1.6.0" in runs
    assert "ansible-builder==3.2.0" in runs
    assert 'pytest -q -m "stack and not slow"' in runs
    assert "make closed-loop-images" in runs
    assert re.search(r"make closed-loop-replay OUT=\"?\$RUNNER_TEMP/closed-loop-results", runs)
    assert "harness.report --check --results" in runs
    assert re.search(r"\$RUNNER_TEMP\"?/closed-loop-results/", runs)
    steps = [s.get("run", "") for s in job["steps"]]
    build = next(i for i, r in enumerate(steps) if "make closed-loop-images" in r)
    stack = next(i for i, r in enumerate(steps) if "stack and not slow" in r)
    replay = next(i for i, r in enumerate(steps) if "make closed-loop-replay" in r)
    assert build < stack < replay
    uploads = [s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert uploads and "closed-loop-results" in uploads[0]["with"]["path"]


def test_no_model_endpoints_or_secrets(text):
    for name in ("CLOSED_LOOP_AGENT_ENDPOINT", "CLOSED_LOOP_DECISION_ENDPOINT", "secrets."):
        assert name not in text, name


def test_ci_never_commits_or_pushes(text):
    assert "git commit" not in text and "git push" not in text
