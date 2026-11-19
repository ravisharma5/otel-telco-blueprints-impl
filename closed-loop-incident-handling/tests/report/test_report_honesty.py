"""Honesty rules on the rendered report: fixed sentences, sign-off status, no claims."""

from __future__ import annotations

import re


STATEMENT = (
    "Offline replay: planner-driven, recorded Decision labels, no model. This run exercises the gate "
    "logic, the tool gateway, the mocks, the action jobs and the trajectory checks. It does not measure "
    "model quality."
)
DISCLAIMER = "These values configure this run; they are not recommendations."
PROVENANCE = (
    "Labels and ground truth drafted by the project team, pending operator SME sign-off; "
    "scenarios are fictitious."
)
BANNED = re.compile(
    r"validated|unverified|\bproven\b|production-ready|\bGA\b|budget met|recommended value", re.IGNORECASE
)


def _section(md: str, title: str) -> list[str]:
    lines = md.splitlines()
    start = lines.index(f"## {title}")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start + 1:end]


def _table_rows(lines: list[str]) -> list[list[str]]:
    table = [ln for ln in lines if ln.startswith("|")]
    return [[c.strip() for c in ln.strip("|").split("|")] for ln in table[2:]]


def test_opening_statement_comes_first(markdown):
    lines = markdown.splitlines()
    assert lines[0].startswith("# ")
    assert lines[1] == ""
    assert lines[2] == "Run date: 2026-11-17"
    assert lines[3] == ""
    assert lines[4] == STATEMENT


def test_json_carries_the_same_statement(report):
    assert report["statement"] == STATEMENT
    assert report["provenance"] == PROVENANCE


def test_every_threshold_row_is_pending_sign_off(markdown, policy):
    rows = _table_rows(_section(markdown, "Thresholds"))
    assert len(rows) == len(policy["parameters"])
    for row in rows:
        assert row[-1] == "pending operator SME sign-off"


def test_disclaimer_appears_once(markdown):
    assert markdown.count(DISCLAIMER) == 1


def test_provenance_and_no_write_definition(markdown, definitions):
    assert PROVENANCE in markdown
    assert definitions["no_write"] in markdown


def test_model_revision_is_recorded_labels(report, markdown):
    assert report["run"]["model_revision"].startswith("recorded-labels@")
    assert report["run"]["model_revision"] in markdown


def test_no_claim_words(markdown):
    hits = [ln for ln in markdown.splitlines() if BANNED.search(ln)]
    assert hits == []


def test_glossary_definitions_are_verbatim(markdown, closed_loop_root):
    glossary = (closed_loop_root / "docs" / "metrics-glossary.md").read_text(encoding="utf-8")
    wanted = {"False-ACT denominator (n)", "False-ACT label rate", "False-ACT outcome rate"}
    found = {}
    for line in glossary.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 3 and cells[0] in wanted:
            found[cells[0]] = cells[2]
    assert set(found) == wanted
    for text in found.values():
        assert text in markdown
