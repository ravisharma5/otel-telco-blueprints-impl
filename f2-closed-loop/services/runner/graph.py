"""Offline interpreter for the AAP-shaped gate workflow.

Semantics follow AAP workflows:

- Root nodes (no other node links to them) start first.
- A node runs once every parent has finished or will never run, and at least
  one parent link of the matching type fired (success, failure, always).
  Otherwise it is marked do-not-run ("skipped").
- Artifacts: each job's set_stats data (per_host false) is read from the
  playbook_on_stats event (artifact_data). A node's ancestor artifacts are its
  parents' ancestor artifacts with each parent's own artifacts on top, so a
  parent's key overwrites a grandparent's. At a convergence the merge order is
  undefined in AAP, so keys should stay unique.
- Extra vars per job: the node's own extra_vars, then ancestor artifacts, then
  the workflow extra vars (highest, as in AAP).
- The workflow fails only when a failed node has no failure or always link.

Check nodes: node_mode "inline" evaluates checks.check_predicate in process
(no launch); "strict" launches check_outcome.yml like any other job.
Job and approval nodes run with ansible-runner in a fresh private data dir that
is removed afterwards. Tokens reach jobs only through envvars.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Optional

import ansible_runner
import yaml

from runner.checks import check_predicate

LINK_KEYS = ("success", "failure", "always")
NODE_MODES = ("inline", "strict")
CHECK_PLAYBOOK = "check_outcome.yml"


class GraphError(ValueError):
    """The workflow graph cannot be interpreted."""


@dataclass
class NodeResult:
    identifier: str
    type: str
    status: str  # successful | failed | skipped
    artifacts: dict = field(default_factory=dict)
    launched: bool = False
    playbook: Optional[str] = None
    rc: Optional[int] = None

    def as_dict(self) -> dict:
        return {
            "identifier": self.identifier,
            "type": self.type,
            "status": self.status,
            "launched": self.launched,
            "playbook": self.playbook,
            "artifacts": self.artifacts,
        }


@dataclass
class WorkflowResult:
    nodes: list
    artifacts: dict
    status: str  # successful | failed

    def node(self, identifier: str) -> Optional[NodeResult]:
        for n in self.nodes:
            if n.identifier == identifier and n.status != "skipped":
                return n
        return None

    def path(self) -> list:
        """Job and approval nodes that ran, in run order (check nodes left out)."""
        return [n.identifier for n in self.nodes if n.status != "skipped" and n.type != "check"]

    def launches(self) -> int:
        return sum(1 for n in self.nodes if n.launched)

    def failed_nodes(self) -> list:
        """Job and approval nodes that failed (a failed check is a branch not taken)."""
        return [n.identifier for n in self.nodes if n.status == "failed" and n.type != "check"]

    def as_dict(self) -> dict:
        return {"status": self.status, "artifacts": self.artifacts, "nodes": [n.as_dict() for n in self.nodes]}


Launcher = Callable[[str, dict], tuple]


def load_graph(path) -> dict:
    graph = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        raise GraphError("workflow file has no nodes")
    return graph


def ansible_runner_launcher(project_dir, private_root, envvars: Optional[Mapping[str, str]] = None) -> Launcher:
    """Launch one playbook per call; returns (rc, status, artifact_data)."""
    project_dir = str(project_dir)
    root = Path(private_root)
    root.mkdir(parents=True, exist_ok=True)
    env = dict(envvars or {})

    def _launch(playbook: str, extravars: dict) -> tuple:
        pdd = tempfile.mkdtemp(prefix="node-", dir=root)
        try:
            r = ansible_runner.run(
                private_data_dir=pdd,
                project_dir=project_dir,
                playbook=playbook,
                extravars=extravars,
                envvars=env,
                quiet=True,
            )
            artifacts: dict = {}
            for event in r.events:
                if event.get("event") == "playbook_on_stats":
                    artifacts = event.get("event_data", {}).get("artifact_data") or {}
            return r.rc, r.status, dict(artifacts)
        finally:
            shutil.rmtree(pdd, ignore_errors=True)

    return _launch


def _parents(nodes: list) -> dict:
    parents: dict = {n["identifier"]: [] for n in nodes}
    for n in nodes:
        for key in LINK_KEYS:
            for target in n.get(key) or []:
                if target not in parents:
                    raise GraphError(f"{n['identifier']}: {key} link to missing node {target}")
                parents[target].append((n["identifier"], key))
    return parents


def _fired(status: str, link: str) -> bool:
    if link == "always":
        return status in ("successful", "failed")
    if link == "success":
        return status == "successful"
    return status == "failed"


def run_workflow(
    graph: dict,
    extravars: dict,
    project_dir,
    private_root,
    node_mode: str = "inline",
    envvars: Optional[Mapping[str, str]] = None,
    launcher: Optional[Launcher] = None,
) -> WorkflowResult:
    if node_mode not in NODE_MODES:
        raise GraphError(f"node_mode must be one of {', '.join(NODE_MODES)}")
    nodes = graph.get("nodes") or []
    by_id = {n["identifier"]: n for n in nodes}
    if len(by_id) != len(nodes):
        raise GraphError("duplicate node identifiers")
    parents = _parents(nodes)
    launch = launcher or ansible_runner_launcher(project_dir, private_root, envvars)
    workflow_vars = dict(extravars)

    state: dict = {}  # identifier -> NodeResult
    ancestor: dict = {}  # identifier -> artifacts passed down from this node (its ancestors + its own)
    order: list = []

    pending = [n["identifier"] for n in nodes]
    while pending:
        progressed = False
        for ident in list(pending):
            ps = parents[ident]
            if any(p not in state for p, _ in ps):
                continue
            firing = [p for p, link in ps if _fired(state[p].status, link)]
            node = by_id[ident]
            pending.remove(ident)
            progressed = True
            if ps and not firing:
                result = NodeResult(ident, node.get("type", "job"), "skipped")
                state[ident] = result
                order.append(result)
                continue
            incoming: dict = {}
            for p in firing:  # convergence: merge order undefined in AAP; graph order here
                incoming.update(ancestor[p])
            result = _run_node(node, incoming, workflow_vars, node_mode, launch)
            state[ident] = result
            order.append(result)
            ancestor[ident] = {**incoming, **result.artifacts}
        if not progressed:
            raise GraphError("workflow graph has a cycle")

    merged: dict = {}
    for n in order:
        merged.update(n.artifacts)
    failed = any(
        n.status == "failed" and not (by_id[n.identifier].get("failure") or by_id[n.identifier].get("always"))
        for n in order
    )
    return WorkflowResult(nodes=order, artifacts=merged, status="failed" if failed else "successful")


def _run_node(node: dict, incoming: dict, workflow_vars: dict, node_mode: str, launch: Launcher) -> NodeResult:
    ident, kind = node["identifier"], node.get("type", "job")
    node_vars = dict(node.get("extra_vars") or {})
    if kind == "approval":
        node_vars.update({"approval_role": node.get("role"), "approval_timeout": node.get("timeout")})
    extravars = {**node_vars, **incoming, **workflow_vars}

    if kind == "check" and node_mode == "inline":
        ok = check_predicate(node_vars.get("expect"), node_vars.get("expect_any"), incoming.get("gate_outcome"))
        return NodeResult(ident, kind, "successful" if ok else "failed", launched=False, playbook=CHECK_PLAYBOOK)

    if kind == "approval":
        playbook = node.get("offline_job")
    else:
        playbook = node.get("job")
    if not playbook:
        raise GraphError(f"{ident}: no playbook")
    rc, status, artifacts = launch(playbook, extravars)
    ok = rc == 0 and status == "successful"
    return NodeResult(ident, kind, "successful" if ok else "failed", artifacts=artifacts, launched=True, playbook=playbook, rc=rc)
