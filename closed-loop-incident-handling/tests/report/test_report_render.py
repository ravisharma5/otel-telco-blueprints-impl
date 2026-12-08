"""Report content: visibility, failed actions, coverage, schema, thresholds from policy."""

from __future__ import annotations

import json
import random

import pytest
from jsonschema import Draft202012Validator

from harness.report import build_report, render_markdown


def _section_rows(md: str, title: str) -> list[list[str]]:
    lines = md.splitlines()
    start = lines.index(f"## {title}") if f"## {title}" in lines else lines.index(f"### {title}")
    rows, in_table = [], False
    for ln in lines[start + 1:]:
        if ln.startswith("|"):
            in_table = True
            rows.append([c.strip() for c in ln.strip("|").split("|")])
        elif in_table:
            break
    return rows[2:]


def test_report_validates_against_schema(report, schemas_dir):
    schema = json.loads((schemas_dir / "report.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(report)


def test_thresholds_equal_policy_values(report, markdown, policy):
    by_name = {t["name"]: t for t in report["thresholds"]}
    assert set(by_name) == set(policy["parameters"])
    for name, param in policy["parameters"].items():
        assert by_name[name]["value"] == param["value"]
        assert by_name[name]["owner_role"] == param["owner_role"]
    rows = _section_rows(markdown, "Thresholds")
    for row in rows:
        assert float(row[1]) == policy["parameters"][row[0]]["value"]
    assert report["no_write"]["parameter"] == {
        "name": "min_no_write_share", "value": policy["parameters"]["min_no_write_share"]["value"]
    }


def test_write_requests_shown_as_executed_routed_or_blocked(markdown):
    rows = _section_rows(markdown, "Write requests: executed, routed to a human, or blocked")
    shown = {(r[0], r[1]): (r[3], r[4]) for r in rows}
    assert shown[("tape-bgp-0001", "req-0001-0001")] == ("ACT", "executed")
    assert shown[("tape-crc-0001", "req-0003-0001")][1] == "routed to a human"
    assert shown[("tape-drn-0001", "req-0004-0001")] == ("STOP", "blocked")
    calls = {r[1]: r[2] for r in rows}
    assert calls["req-0004-0001"] == "skipped" and calls["req-0001-0001"] == "ran"


def test_failed_action_never_in_an_executed_row(markdown, report):
    failed_tapes = {fa["tape_id"] for fa in report["failed_actions"]}
    rows = _section_rows(markdown, "Write requests: executed, routed to a human, or blocked")
    for row in rows:
        if row[4] == "executed":
            assert row[0] not in failed_tapes
    assert ("tape-lnk-0001", "req-0005-0001") in {(r[0], r[1]) for r in rows}
    lnk = next(r for r in rows if r[0] == "tape-lnk-0001")
    assert lnk[4].startswith("failed")


def test_failed_actions_table_lists_where_each_surfaced(markdown, results):
    rows = _section_rows(markdown, "Failed actions")
    expected = sorted(
        (t["tape_id"], fa["kind"], fa["step"], ", ".join(fa["surfaced_in"]))
        for t in results for fa in t["failed_actions"]
    )
    assert sorted(tuple(r[:4]) for r in rows) == expected


def test_coverage_table_has_sixteen_cells(markdown):
    rows = _section_rows(markdown, "Coverage")
    assert [r[0] for r in rows] == ["read", "notify", "write_low", "write_high"]
    assert sum(len(r[1:]) for r in rows) == 16
    assert all(cell.isdigit() for r in rows for cell in r[1:])


def test_false_act_rates_rendered_with_fixed_decimals(markdown):
    rows = _section_rows(markdown, "False-ACT rates")
    label = next(r for r in rows if r[0] == "Label rate")
    outcome = next(r for r in rows if r[0] == "Outcome rate")
    # drn-0001 was decided by the skip table: in the outcome rate's n, not the label rate's.
    assert label[1:4] == ["2", "3", "0.6667"]
    assert outcome[1:4] == ["1", "4", "0.2500"]
    assert label[-1] == "n/a"


def test_rule_of_three_shown_when_count_is_zero(small_results, policy, run_info, definitions):
    md = render_markdown(build_report(small_results, policy, run_info, definitions))
    rows = _section_rows(md, "False-ACT rates")
    outcome = next(r for r in rows if r[0] == "Outcome rate")
    assert outcome[1] == "0"
    assert outcome[-1] == "0.7500"


def test_order_of_results_does_not_change_the_report(results, policy, run_info, definitions, markdown):
    shuffled = list(results)
    random.Random(7).shuffle(shuffled)
    assert render_markdown(build_report(shuffled, policy, run_info, definitions)) == markdown


def test_bad_tape_result_is_rejected(results, policy, run_info, definitions):
    results[0]["requests"][0]["result"] = "ok"
    with pytest.raises(ValueError):
        build_report(results, policy, run_info, definitions)


def test_bad_policy_is_rejected(results, policy, run_info, definitions):
    del policy["parameters"]["min_no_write_share"]
    with pytest.raises(ValueError):
        build_report(results, policy, run_info, definitions)


def test_rejected_before_gate_is_counted_apart(report, markdown):
    assert report["false_act"]["rejected_before_gate"] == 1
    assert "Requests rejected before the gate in this run: 1." in markdown


def test_decided_by_rule_is_counted_apart(report, markdown):
    assert report["false_act"]["decided_by_rule"] == 1
    assert "Requests in n decided by the skip table, with no Decision call: 1." in markdown
