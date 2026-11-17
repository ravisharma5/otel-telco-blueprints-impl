# F2: Governed closed loop

This folder implements the governed closed loop from the
[closed-loop incident handling blueprint](https://ravisharma5.github.io/otel-telco-blueprints/catalog/agentic-operations/closed-loop-incident-handling/).
An agent investigates through read-only tools and proposes action requests. A
decision gate turns the Decision label into an outcome (LOOK, NOTIFY, REVIEW,
ACT, or STOP) under the policy and the stage register, and Ansible jobs carry
out only what the outcome allows. An offline replay drives the loop with a
scripted planner, recorded labels, and stateful mocks, and writes a report. It
uses no model.

The quickstart follows once the services and the replay are in place.
