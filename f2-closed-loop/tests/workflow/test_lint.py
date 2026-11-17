"""ansible-lint, production profile, on the Ansible project (playbooks, roles, in-tree collection).

The config lives at ansible/.ansible-lint (the project root an AAP project
syncs). f2-closed-loop/.ansible-lint links to it so the documented command,
`ansible-lint --profile production ansible` run from f2-closed-loop, picks it up.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from wf_support import ANSIBLE_DIR, F2_ROOT

LOCKED_CORE = "2.18.20"


def _lint(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
    env["NO_COLOR"] = "1"
    return subprocess.run([sys.executable, "-m", "ansiblelint", "--profile", "production", "--nocolor", *args],
                          cwd=cwd, env=env, capture_output=True, text=True, timeout=600)


@pytest.fixture(scope="module")
def lint_core():
    expected = os.environ.get("F2_EXPECT_ANSIBLE_CORE", "").strip()
    if expected and expected != LOCKED_CORE:
        pytest.skip(f"ansible-lint runs with the locked ansible-core {LOCKED_CORE}; this session loads {expected}")


def test_lint_config_is_shared():
    link = F2_ROOT / ".ansible-lint"
    assert (ANSIBLE_DIR / ".ansible-lint").is_file()
    assert link.is_symlink() and link.resolve() == (ANSIBLE_DIR / ".ansible-lint").resolve()


def test_lint_production_from_f2_root(lint_core):
    proc = _lint(F2_ROOT, "ansible")
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-3000:]


def test_lint_production_from_project_root(lint_core):
    proc = _lint(ANSIBLE_DIR)
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-3000:]
