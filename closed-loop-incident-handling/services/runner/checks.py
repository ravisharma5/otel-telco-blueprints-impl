"""The branch condition of check_outcome.yml, stated once in Python.

In inline mode the runner evaluates check nodes with check_predicate instead of
launching check_outcome.yml. tests/workflow/test_check_and_approval.py proves
the two agree on every gate outcome and every check node in the graph.
"""

from __future__ import annotations

from typing import Optional, Sequence


def check_predicate(expect: Optional[str], expect_any: Optional[Sequence[str]], gate_outcome) -> bool:
    """True when gate_outcome is one of expect_any or equals expect."""
    if not isinstance(gate_outcome, str):
        return False
    allowed = list(expect_any or [])
    if expect:
        allowed.append(expect)
    return gate_outcome in allowed
