# telco_blueprints.closed_loop_gate

Filter plugins for the governed closed loop. The playbooks orchestrate; these
filters hold the gate math so it can be unit tested as plain Python.

- `plugins/filter/gate.py`: `label_readout`, `effective_ceiling`, `decide`,
  `build_gate_decision`, `gate_messages`, `reject_decision`
- `plugins/filter/stage.py`: `demote`, `apply_false_act`, `apply_stage_event`,
  `stage_digest`

The filters never make HTTP calls or touch files. Thresholds come from the
policy file (`ansible/policy/noc-gate-policy-1.yml`); its values configure a
run and are not recommendations.
