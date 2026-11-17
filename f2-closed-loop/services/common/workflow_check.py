"""Reference checks for a workflow graph that JSON Schema cannot express.

schemas/workflow.schema.json checks each node's shape. check() adds the graph
rules: unique identifiers, every success/failure/always target exists, no node
links to itself, check nodes run check_outcome.yml, and at least one root node
(a node no other node links to; AAP starts root nodes first).
"""

from __future__ import annotations

from collections import Counter

LINK_KEYS = ("success", "failure", "always")
CHECK_JOB = "check_outcome.yml"


def check(graph: dict) -> list:
    """Return a list of error strings; an empty list means the graph is consistent."""
    errors: list = []
    nodes = graph.get("nodes") or []
    ids = [n.get("identifier") for n in nodes]
    for ident, count in sorted(Counter(ids).items(), key=lambda kv: str(kv[0])):
        if count > 1:
            errors.append(f"duplicate identifier: {ident}")
    known = set(ids)
    targets = set()
    for node in nodes:
        ident = node.get("identifier")
        for key in LINK_KEYS:
            for target in node.get(key) or []:
                targets.add(target)
                if target not in known:
                    errors.append(f"{ident}: {key} link to missing node {target}")
                elif target == ident:
                    errors.append(f"{ident}: {key} link to itself")
        if node.get("type") == "check" and node.get("job") != CHECK_JOB:
            errors.append(f"{ident}: check nodes must run {CHECK_JOB}")
    if nodes and not (known - targets):
        errors.append("no root node: every node is a link target")
    return errors
