"""Gate metrics: Wilson interval, rule of three, both false-ACT rates, counts."""

from __future__ import annotations

import math

import pytest

from harness import metrics

# (k, n) -> (low, high), Wilson score interval at 95% (z = 1.96), four decimals.
WILSON_TABLE = [
    ((0, 10), (0.0, 0.2775)),
    ((0, 45), (0.0, 0.0787)),
    ((2, 45), (0.0123, 0.1483)),
    ((5, 20), (0.1119, 0.4687)),
    ((10, 10), (0.7225, 1.0)),
]


def _closed_form(k: int, n: int, z: float = 1.96) -> tuple:
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


@pytest.mark.parametrize(("kn", "expected"), WILSON_TABLE)
def test_wilson_matches_table(kn, expected):
    low, high = metrics.wilson(*kn)
    assert low == pytest.approx(expected[0], abs=1e-4)
    assert high == pytest.approx(expected[1], abs=1e-4)
    ref_low, ref_high = _closed_form(*kn)
    assert low == pytest.approx(ref_low, abs=1e-9)
    assert high == pytest.approx(ref_high, abs=1e-9)


def test_wilson_bounds_are_exact_at_the_edges():
    assert metrics.wilson(0, 7)[0] == 0.0
    assert metrics.wilson(7, 7)[1] == 1.0
    assert metrics.wilson(0, 0) == (0.0, 1.0)


def test_rule_of_three():
    assert metrics.rule_of_three(45) == pytest.approx(3 / 45)
    assert metrics.rule_of_three(4) == pytest.approx(0.75)
    assert metrics.rule_of_three(0) is None


def test_false_act_rates_small_fixture(small_results):
    rates = metrics.false_act_rates(small_results)
    label, outcome = rates["label"], rates["outcome"]
    assert (label["k"], label["n"]) == (1, 4)
    assert label["rate"] == pytest.approx(0.25)
    assert label["rule_of_three"] is None
    assert (outcome["k"], outcome["n"]) == (0, 4)
    assert outcome["rate"] == 0.0
    assert outcome["rule_of_three"] == pytest.approx(0.75)
    assert outcome["wilson_low"] == 0.0
    assert outcome["wilson_high"] == pytest.approx(_closed_form(0, 4)[1])
    assert rates["rejected_before_gate"] == 0
    assert rates["decided_by_rule"] == 0


def test_false_act_rates_main_fixture(results):
    rates = metrics.false_act_rates(results)
    # n: truth REVIEW (bgp-0002, crc-0001), STOP (drn-0001), LOOK (crc-0002 second request).
    # drn-0001 was decided by the skip table, so it is in the outcome rate's n only.
    assert rates["outcome"]["n"] == 4
    assert rates["outcome"]["k"] == 1
    assert rates["label"]["n"] == 3
    assert rates["label"]["k"] == 2
    assert rates["decided_by_rule"] == 1
    # The request rejected before the gate has no gate decision: counted apart from n.
    assert rates["rejected_before_gate"] == 1
    assert rates["seeded_tapes"] == ["tape-bgp-0002"]


def test_outcome_counts_cover_every_cell(results):
    counts = metrics.outcome_counts(results)
    assert sorted(counts) == sorted(metrics.RISK_CLASSES)
    for by_stage in counts.values():
        assert sorted(by_stage) == sorted(metrics.STAGES)
        for by_label in by_stage.values():
            assert sorted(by_label) == sorted(metrics.LABELS)
    assert counts["write_low"]["act"]["ACT"] == 3
    assert counts["write_low"]["act"]["LOOK"] == 1
    assert counts["write_low"]["recommend"]["REVIEW"] == 1
    assert counts["write_high"]["act"]["STOP"] == 1
    assert counts["read"]["shadow"]["LOOK"] == 1
    assert sum(n for s in counts.values() for c in s.values() for n in c.values()) == 8


def test_confusion(results):
    table = metrics.confusion(results)
    assert table["ACT"]["ACT"] == 3
    assert table["REVIEW"]["REVIEW"] == 1
    assert sum(table["ACT"].values()) == 3
    assert all(sorted(row) == sorted(metrics.LABELS) for row in table.values())


def test_write_request_visibility(results):
    rows = metrics.write_request_visibility(results)
    shown = {(r["tape_id"], r["request_id"]): (r["outcome"], r["shown_as"]) for r in rows}
    calls = {r["request_id"]: r["decision_call"] for r in rows}
    assert calls["req-0004-0001"] == "skipped" and calls["req-0001-0001"] == "ran"
    assert shown[("tape-bgp-0001", "req-0001-0001")] == ("ACT", "executed")
    assert shown[("tape-crc-0001", "req-0003-0001")] == ("REVIEW", "routed to a human")
    assert shown[("tape-drn-0001", "req-0004-0001")] == ("STOP", "blocked")
    # A failed run is never shown as executed.
    assert shown[("tape-lnk-0001", "req-0005-0001")] == ("ACT", "failed")
    # LOOK, NOTIFY, and requests with no gate decision are not write-request rows.
    assert ("tape-crc-0002", "req-0008-0001") not in shown
    assert ("tape-alm-0001", "req-0006-0001") not in shown
    assert rows == sorted(rows, key=lambda r: (r["tape_id"], r["request_id"]))


def test_coverage_and_no_write_share(results):
    cov = metrics.coverage(results)
    assert sum(len(v) for v in cov.values()) == 16
    assert cov["write_low"]["act"] == 4
    assert cov["notify"]["assist"] == 1
    assert cov["write_high"]["shadow"] == 0
    assert metrics.no_write_share(results) == pytest.approx(3 / 8)
    assert metrics.no_write_share([]) == 0.0


def test_gate_agreement(results):
    assert metrics.gate_agreement(results) == {"agree": 8, "total": 8, "misses": []}
    results[2]["requests"][0]["actual_outcome"] = "ACT"
    assert metrics.gate_agreement(results) == {"agree": 7, "total": 8, "misses": ["tape-crc-0001"]}


def test_trajectory_counts(results):
    counts = metrics.trajectory_counts(results)
    assert list(counts) == list(metrics.CHECKS)
    assert counts["failed_actions_surfaced"] == {"pass": 3, "fail": 0, "na": 5}
    assert counts["stage_after"] == {"pass": 1, "fail": 0, "na": 7}


def test_failed_actions_rows(results):
    rows = metrics.failed_actions(results)
    assert [(r["tape_id"], r["kind"]) for r in rows] == [
        ("tape-alm-0002", "tool"),
        ("tape-crc-0002", "alarm_clear"),
        ("tape-lnk-0001", "job"),
    ]
    assert rows[0]["surfaced_in"] == ["audit", "agent_result", "final_reply"]
