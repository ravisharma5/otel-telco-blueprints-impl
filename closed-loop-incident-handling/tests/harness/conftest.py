"""Fixtures for the harness tests.

This folder has no __init__.py on purpose (see harness_support.py).

`stack` is module scoped: the whole in-process stack (mocks, MCP servers,
gateway, runner with the real playbooks) on free ports, with random tokens and
a canary for the module. start_stack restores the environment when it exits.
"""

from __future__ import annotations

import pytest

from harness_support import CLOSED_LOOP_ROOT


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    from harness.local_stack import start_stack

    with start_stack(CLOSED_LOOP_ROOT / "config" / "offline.yml", tmp_path_factory.mktemp("stack")) as s:
        yield s
