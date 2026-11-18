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

F2_ROOT = Path(__file__).resolve().parents[1]
IMPL_ROOT = F2_ROOT.parent

COMPOSE = F2_ROOT / "compose.yaml"
CONTAINERFILE = F2_ROOT / "Containerfile.services"
EE_FILE = F2_ROOT / "ee" / "execution-environment.yml"
EE_REQUIREMENTS = F2_ROOT / "ee" / "requirements.txt"
COMPOSE_PROFILE = F2_ROOT / "config" / "compose.yml"
GEN_SECRETS = F2_ROOT / "tools" / "gen_secrets.py"
FAKE_CANARY = "F2-CANARY-0123456789abcdef"  # the test fixtures' fixed value
DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}\b")
SECRET_VARS = ("F2_READ_TOKEN", "F2_WRITE_TOKEN", "F2_ADMIN_TOKEN", "F2_RUNNER_TOKEN",
               "F2_SOC_TOKEN", "F2_GATEWAY_KEY", "F2_CANARY")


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
    assert images == {"localhost/f2-services:latest", "localhost/f2-ee:latest"}
    assert compose["services"]["runner"]["image"] == "localhost/f2-ee:latest"


def test_harness_sets_callback_host_commit_and_tapes(compose):
    env = compose["services"]["harness"]["environment"]
    assert env["F2_HARNESS_CALLBACK_HOST"] == "harness"
    assert env["F2_HARNESS_LISTEN_PORT"]
    assert "F2_COMMIT" in env and "${F2_COMMIT" in env["F2_COMMIT"]
    assert "${TAPES" in env["F2_TAPES"]
    command = " ".join(compose["services"]["harness"]["command"])
    assert "harness.replay --profile config/compose.yml --out /results" in command
    assert "--tapes" in command


def test_secrets_come_only_from_interpolation(compose):
    """Tokens reach services only as ${VAR} from the per-run env file, never as values."""
    for name, svc in compose["services"].items():
        for key, value in (svc.get("environment") or {}).items():
            if key in SECRET_VARS:
                assert value == "${%s:?run make f2-replay}" % key, f"{name}.{key}"


def test_least_privilege_tokens(compose):
    env = {name: set(svc.get("environment") or {}) for name, svc in compose["services"].items()}
    assert "F2_GATEWAY_KEY" not in env["runner"]
    assert "F2_WRITE_TOKEN" not in env["gateway"]
    assert "F2_WRITE_TOKEN" not in env["harness"]
    assert "F2_RUNNER_TOKEN" not in env["harness"]
    for name in ("mcp-tmf642", "mcp-tmf621", "mcp-tmf628", "mcp-tmf639", "mcp-device"):
        assert env[name] & set(SECRET_VARS) == {"F2_READ_TOKEN"}, name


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
        canaries = set(re.findall(r"F2-CANARY-[0-9a-f]{16}", text)) - {FAKE_CANARY}
        if value_re.search(text) or canaries:
            hits.append(f)
    assert not hits, hits


def test_gen_secrets_writes_0600_outside_the_repo(tmp_path):
    out = tmp_path / "run" / "f2-secrets.env"
    res = subprocess.run([sys.executable, str(GEN_SECRETS), str(out)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    pairs = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())
    assert set(pairs) == set(SECRET_VARS)
    assert all(len(v) >= 16 for v in pairs.values())
    assert pairs["F2_CANARY"].startswith("F2-CANARY-")
    for value in pairs.values():
        assert value not in res.stdout + res.stderr


def test_gen_secrets_refuses_a_path_inside_the_repo():
    target = F2_ROOT / "results" / "f2-secrets.env"
    res = subprocess.run([sys.executable, str(GEN_SECRETS), str(target)], capture_output=True, text=True)
    assert res.returncode != 0
    assert not target.exists()


def test_gen_secrets_defaults_to_runner_temp_in_ci(tmp_path):
    sys.path.insert(0, str(GEN_SECRETS.parent))
    try:
        import gen_secrets
    finally:
        sys.path.pop(0)
    assert gen_secrets.default_path({"RUNNER_TEMP": str(tmp_path), "TMPDIR": "/elsewhere"}) == tmp_path / "f2-secrets.env"
    assert gen_secrets.default_path({"TMPDIR": str(tmp_path)}) == tmp_path / "f2-secrets.env"
