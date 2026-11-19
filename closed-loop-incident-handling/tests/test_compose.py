"""Static checks on the container build and the compose stack (no containers needed)."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys

import pytest
import yaml

from pathlib import Path

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[1]
IMPL_ROOT = CLOSED_LOOP_ROOT.parent

COMPOSE = CLOSED_LOOP_ROOT / "compose.yaml"
CONTAINERFILE = CLOSED_LOOP_ROOT / "Containerfile.services"
EE_FILE = CLOSED_LOOP_ROOT / "ee" / "execution-environment.yml"
EE_REQUIREMENTS = CLOSED_LOOP_ROOT / "ee" / "requirements.txt"
COMPOSE_PROFILE = CLOSED_LOOP_ROOT / "config" / "compose.yml"
GEN_SECRETS = CLOSED_LOOP_ROOT / "tools" / "gen_secrets.py"
FAKE_CANARY = "CLOSED-LOOP-CANARY-0123456789abcdef"  # the test fixtures' fixed value
DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}\b")
SECRET_VARS = ("CLOSED_LOOP_READ_TOKEN", "CLOSED_LOOP_WRITE_TOKEN", "CLOSED_LOOP_ADMIN_TOKEN", "CLOSED_LOOP_RUNNER_TOKEN",
               "CLOSED_LOOP_SOC_TOKEN", "CLOSED_LOOP_GATEWAY_KEY", "CLOSED_LOOP_CANARY")


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ee() -> dict:
    return yaml.safe_load(EE_FILE.read_text(encoding="utf-8"))


def test_every_long_running_service_has_a_healthcheck(compose):
    for name, svc in compose["services"].items():
        if name == "harness":
            continue
        hc = svc.get("healthcheck") or {}
        assert not hc.get("disable"), name
        assert hc.get("test"), f"{name} has no healthcheck test"


def test_depends_on_waits_for_healthy(compose):
    for name, svc in compose["services"].items():
        deps = svc.get("depends_on") or {}
        assert isinstance(deps, dict), f"{name}: depends_on must use conditions"
        for dep, cond in deps.items():
            assert dep in compose["services"], f"{name} depends on unknown {dep}"
            assert cond == {"condition": "service_healthy"}, f"{name} -> {dep}"


def test_harness_waits_for_gateway_and_runner(compose):
    harness = compose["services"]["harness"]
    assert harness.get("profiles") == ["replay"]
    assert set(harness["depends_on"]) >= {"gateway", "runner"}


def test_no_bind_mounts_and_a_named_results_volume(compose):
    named = set(compose.get("volumes") or {})
    for name, svc in compose["services"].items():
        for vol in svc.get("volumes") or []:
            source = vol.split(":", 1)[0] if isinstance(vol, str) else vol.get("source", "")
            assert not source.startswith(("/", ".", "~", "$")), f"{name} bind-mounts {source}"
            assert source in named, f"{name} uses an undeclared volume {source}"
    assert "results" in named


def test_no_published_ports(compose):
    for name, svc in compose["services"].items():
        assert not svc.get("ports"), f"{name} publishes ports"


def test_images_are_the_two_local_builds(compose):
    images = {svc["image"] for svc in compose["services"].values()}
    assert images == {"localhost/closed-loop-services:latest", "localhost/closed-loop-ee:latest"}
    assert compose["services"]["runner"]["image"] == "localhost/closed-loop-ee:latest"


def test_harness_sets_callback_host_commit_and_tapes(compose):
    env = compose["services"]["harness"]["environment"]
    assert env["CLOSED_LOOP_HARNESS_CALLBACK_HOST"] == "harness"
    assert env["CLOSED_LOOP_HARNESS_LISTEN_PORT"]
    assert "CLOSED_LOOP_COMMIT" in env and "${CLOSED_LOOP_COMMIT" in env["CLOSED_LOOP_COMMIT"]
    assert "${TAPES" in env["CLOSED_LOOP_TAPES"]
    command = " ".join(compose["services"]["harness"]["command"])
    assert "harness.replay --profile config/compose.yml --out /results" in command
    assert "--tapes" in command


def test_secrets_come_only_from_interpolation(compose):
    """Tokens reach services only as ${VAR} from the per-run env file, never as values."""
    for name, svc in compose["services"].items():
        for key, value in (svc.get("environment") or {}).items():
            if key in SECRET_VARS:
                assert value == "${%s:?run make closed-loop-replay}" % key, f"{name}.{key}"


def test_least_privilege_tokens(compose):
    env = {name: set(svc.get("environment") or {}) for name, svc in compose["services"].items()}
    assert "CLOSED_LOOP_GATEWAY_KEY" not in env["runner"]
    assert "CLOSED_LOOP_WRITE_TOKEN" not in env["gateway"]
    assert "CLOSED_LOOP_WRITE_TOKEN" not in env["harness"]
    assert "CLOSED_LOOP_RUNNER_TOKEN" not in env["harness"]
    for name in ("mcp-tmf642", "mcp-tmf621", "mcp-tmf628", "mcp-tmf639", "mcp-device"):
        assert env[name] & set(SECRET_VARS) == {"CLOSED_LOOP_READ_TOKEN"}, name


def test_compose_profile_uses_service_names():
    profile = yaml.safe_load(COMPOSE_PROFILE.read_text(encoding="utf-8"))
    urls = {**profile["services"], **profile["tool_path"]}
    for key in ("soc_url", "runner_url", "gateway_url", "mcp_classify_url", "mcp_action_url", "inbox_url"):
        assert key in urls, key
    for key, url in urls.items():
        assert "127.0.0.1" not in url and "localhost" not in url, key
    assert profile["label_source"] == "recorded"
    assert profile["agent_driver"] == "planner"


def test_compose_services_match_profile_hosts(compose):
    profile = yaml.safe_load(COMPOSE_PROFILE.read_text(encoding="utf-8"))
    hosts = {re.match(r"https?://([^:/]+)", u).group(1)
             for u in {**profile["services"], **profile["tool_path"]}.values()}
    assert hosts <= set(compose["services"]), hosts - set(compose["services"])


def test_containerfile_base_is_digest_pinned():
    text = CONTAINERFILE.read_text(encoding="utf-8")
    froms = [line for line in text.splitlines() if line.startswith("FROM ")]
    assert froms and all(DIGEST_RE.search(line) for line in froms), froms
    assert "ubi9/python-312-minimal" in froms[0]
    assert "uv sync --frozen --no-dev" in text
    assert "uv==0.9.28" in text
    assert re.search(r"^USER 1001$", text, flags=re.M)
    assert "chmod -R g=u" in text


def test_ee_definition_pins(ee):
    text = EE_FILE.read_text(encoding="utf-8")
    assert ee["version"] == 3
    assert DIGEST_RE.search(ee["images"]["base_image"]["name"])
    assert "ubi9/ubi:9.9" in ee["images"]["base_image"]["name"]
    deps = ee["dependencies"]
    assert deps["python_interpreter"] == {"package_system": "python3.12", "python_path": "/usr/bin/python3.12"}
    assert "ansible-core==2.18.20" in text
    assert deps["ansible_runner"]["package_pip"] == "ansible-runner==2.4.3"
    assert {"name": "ansible.utils", "version": "6.1.1"} in deps["galaxy"]["collections"]
    assert str(ee["options"]["user"]) == "1001"
    assert "ee-minimal-rhel9" in text  # names the subscription base for later


def test_ee_requirements_are_pinned():
    lines = [ln.strip() for ln in EE_REQUIREMENTS.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.startswith("#")]
    assert all(re.match(r"^[A-Za-z0-9_.-]+==[0-9][^ ]*$", ln) for ln in lines), lines
    names = {ln.split("==")[0].lower() for ln in lines}
    assert {"jsonschema", "starlette", "uvicorn", "pyyaml", "pyjwt"} <= names
    assert "jsonschema==4.26.0" in lines


def test_no_secret_values_in_tracked_files():
    files = subprocess.run(["git", "ls-files"], cwd=IMPL_ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    assert not [f for f in files if f.endswith(".env")], "an env file is tracked"
    value_re = re.compile(r"^(%s)=\S{16,}$" % "|".join(SECRET_VARS), flags=re.M)
    hits = []
    for f in files:
        path = IMPL_ROOT / f
        if not path.is_file() or path.suffix in (".json", ".lock"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        canaries = set(re.findall(r"CLOSED-LOOP-CANARY-[0-9a-f]{16}", text)) - {FAKE_CANARY}
        if value_re.search(text) or canaries:
            hits.append(f)
    assert not hits, hits


def test_gen_secrets_writes_0600_outside_the_repo(tmp_path):
    out = tmp_path / "run" / "closed-loop-secrets.env"
    res = subprocess.run([sys.executable, str(GEN_SECRETS), str(out)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    pairs = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())
    assert set(pairs) == set(SECRET_VARS)
    assert all(len(v) >= 16 for v in pairs.values())
    assert pairs["CLOSED_LOOP_CANARY"].startswith("CLOSED-LOOP-CANARY-")
    for value in pairs.values():
        assert value not in res.stdout + res.stderr


def test_gen_secrets_refuses_a_path_inside_the_repo():
    target = CLOSED_LOOP_ROOT / "results" / "closed-loop-secrets.env"
    res = subprocess.run([sys.executable, str(GEN_SECRETS), str(target)], capture_output=True, text=True)
    assert res.returncode != 0
    assert not target.exists()


def test_gen_secrets_defaults_to_runner_temp_in_ci(tmp_path):
    sys.path.insert(0, str(GEN_SECRETS.parent))
    try:
        import gen_secrets
    finally:
        sys.path.pop(0)
    assert gen_secrets.default_path({"RUNNER_TEMP": str(tmp_path), "TMPDIR": "/elsewhere"}) == tmp_path / "closed-loop-secrets.env"
    assert gen_secrets.default_path({"TMPDIR": str(tmp_path)}) == tmp_path / "closed-loop-secrets.env"
