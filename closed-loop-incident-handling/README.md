# Governed closed-loop incident handling

This folder is the offline reference implementation of the
[governed closed-loop incident handling recipe](https://ravisharma5.github.io/otel-telco-blueprints/recipes/agentic-operations/closed-loop-incident-handling/).
An agent investigates through read-only tools and proposes action requests. A
decision gate turns the Decision label into an outcome (LOOK, NOTIFY, REVIEW,
ACT, or STOP) under the policy and the stage register. Ansible jobs then carry
out only what the outcome allows.

Offline replay: planner-driven, recorded Decision labels, no model.

## Quickstart

You need Podman (with a running Podman machine on macOS), [uv](https://docs.astral.sh/uv/),
and make. From the repository root:

```sh
uv tool install podman-compose==1.6.0
uv tool install ansible-builder==3.2.0
make doctor        # checks Podman, podman-compose, and uv
make closed-loop-replay     # builds both images if missing, then replays all 72 tapes
```

On a 4-core laptop, `make closed-loop-replay` takes about 5 minutes, plus about 2 minutes
for the first image build. It writes the dated report to `results/<date>/` and
fails when any check fails.

| Option | Effect |
|---|---|
| `TAPES=<paths>` | Replays only these tapes (comma-separated, relative to this folder), for example `TAPES="$(paste -sd, closed-loop-incident-handling/tests/harness/smoke_tapes.txt)"` for the six-tape smoke set (about 1 minute) |
| `OUT=<dir>` | Writes the results to another folder instead of `results/` |
| `CLOSED_LOOP_NODE_MODE=strict` | Launches every workflow node, check nodes included, as its own job |

To run without containers, use the in-process stack:
`uv run python -m harness.replay --profile config/offline.yml --local --out /tmp/closed-loop-results`
from this folder.

## What the run shows and what it doesn't

| The replay exercises | The replay does not exercise |
|---|---|
| Gate logic: label readout, policy and stage ceilings, fail-closed STOP | Model quality: labels are recorded and a scripted planner makes the tool calls |
| The tool gateway: per-tool roles from signed tokens, audit of every call, response screening | Authorino rules, token exchange, and Envoy routing of the RHCL MCP gateway |
| Stateful mocks of the systems of record, reset before every tape | Real network devices or vendor APIs |
| Action jobs: notify, approval, run, verify, rollback, clear alarm, audit | Judge-based trajectory checks; the report lists them as not run offline |
| Eight rule-based trajectory checks and gate agreement on every tape | Throughput or latency at production scale |

Three more limits apply:

- **Check nodes.** Offline, the runner evaluates check nodes inline with the same rule as `check_outcome.yml`. `CLOSED_LOOP_NODE_MODE=strict` launches them as jobs.
- **Workflow graph.** `workflow/closed-loop-gate-workflow.yml` has the shape of an Ansible Automation Platform workflow. A live import may expand its `run` node into one node per playbook.
- **Shadow stage.** In shadow, a submitted action request ends as LOOK and no device is written.

Thresholds and labels are pending operator SME sign-off; scenarios are fictitious.

## How the pieces map to roles

| Role | Offline stand-in | What it stands in for |
|---|---|---|
| Tool gateway | `services/gateway`: a shim with signed-token roles, audit, and screening. It is not RHCL AuthPolicy, Authorino, or Envoy | MCP gateway on Red Hat Connectivity Link (RHCL) |
| Action orchestration | Ansible playbooks in `ansible/` and the workflow graph, run by `services/runner` with ansible-runner | Job templates and workflows in Ansible Automation Platform, or Automation Orchestrator |
| Execution environment | The `closed-loop-ee` image, built with ansible-builder on UBI 9 | An Ansible Automation Platform execution environment |
| Systems of record | Mocks of TM Forum alarm, trouble ticket, performance, and resource inventory APIs, plus device, SOC, inbox, and audit stores | Your OSS/BSS, ITSM, and device APIs |
| Decision slot | Recorded labels in the tapes | The OTel Decision model served on Red Hat AI Inference |
| Agent | The deterministic tape planner | An agent model calling the same gateway |

Red Hat products show how the solution works. Any component can be replaced.

## Latest report

See [results/](results/README.md). Each dated report states its label source,
the false-ACT label and outcome rates with 95% intervals, the trajectory check
counts, and the failed actions.

## Going live later

The live run is a profile change: copy [config/live.example.yml](config/live.example.yml)
and set endpoints and tokens as environment variables only. `CLOSED_LOOP_AGENT_ENDPOINT`
lets a model choose the tool calls. `CLOSED_LOOP_DECISION_ENDPOINT` and
`CLOSED_LOOP_DECISION_MODEL` make the gate read labels from the Decision endpoint. No
code changes.

## Layout

| Path | What it holds |
|---|---|
| `ansible/` | Gate and action playbooks, roles, the in-tree gate collection, the policy, and the stage register |
| `workflow/` | The workflow graph |
| `services/` | Mocks, MCP servers, the gateway, the runner, the planner, and the replay harness |
| `tapes/` | The 72 replay tapes ([README](tapes/README.md)) |
| `config/` | Run profiles (`offline.yml`, `compose.yml`, `live.example.yml`), tool roles, and screen patterns |
| `Containerfile.services`, `ee/`, `compose.yaml` | The two images and the offline stack |
| `results/` | Dated reports |

## Licences

Code is Apache License 2.0 and documentation is CC BY 4.0. See the
[repository README](../README.md#licences).
