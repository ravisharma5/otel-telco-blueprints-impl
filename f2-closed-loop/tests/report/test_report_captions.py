"""Captions and fixed notes: sign-off caption, seeded tapes, judge-based checks."""

from __future__ import annotations

CAPTION = "Labels, ground truth, and thresholds: pending operator SME sign-off."
SEEDED = "These tapes are seeded with a confirmed false ACT to show the stage demotion; the gate followed its inputs."
AUTHORED = (
    "Final replies are authored in the tapes, except the failure-first line, "
    "which the planner builds from the errors it observed."
)
JUDGE_BASED = [
    "stop when evidence runs out",
    "fact versus theory",
    "recent change checked (where the tape does not declare it)",
    "diagnostic sequence quality",
]
# A table holds labels, ground truth, or thresholds when its header has one of these.
LABEL_HEADERS = ("LOOK", "Owner role", "Gate outcome", "Wilson", "Parameter")


def _tables(md: str):
    """Yield (header line, index of the line after the table) for each table."""
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].startswith("|"):
            start = i
            while i < len(lines) and lines[i].startswith("|"):
                i += 1
            yield lines[start], i
        else:
            i += 1


def _next_text(lines: list[str], i: int) -> str:
    while i < len(lines) and not lines[i].strip():
        i += 1
    return lines[i] if i < len(lines) else ""


def test_label_and_threshold_tables_carry_the_caption(markdown):
    lines = markdown.splitlines()
    captioned = 0
    for header, after in _tables(markdown):
        if any(h in header for h in LABEL_HEADERS):
            assert _next_text(lines, after) == CAPTION, header
            captioned += 1
    assert captioned >= 6
    assert markdown.count(CAPTION) == captioned


def _section(md: str, title: str) -> str:
    start = md.index(f"## {title}")
    end = md.find("\n## ", start + 1)
    return md[start:] if end == -1 else md[start:end]


def test_seeded_tapes_listed_in_false_act_section(markdown, report):
    section = _section(markdown, "False-ACT rates")
    assert report["false_act"]["outcome"]["seeded_tapes"] == ["tape-bgp-0002"]
    assert "tape-bgp-0002" in section
    assert SEEDED in section


def test_judge_based_checks_listed_as_not_run_offline(markdown, report):
    assert report["not_run_offline"] == JUDGE_BASED
    section = _section(markdown, "Trajectory checks")
    for item in JUDGE_BASED:
        assert f"- {item}: judge-based, out of scope offline." in section


def test_authored_final_reply_note(markdown):
    assert AUTHORED in _section(markdown, "Trajectory checks")


def test_gateway_shim_sentence(markdown):
    shim = [ln for ln in markdown.splitlines() if "RHCL MCP gateway" in ln]
    assert len(shim) == 1
    assert "stands in for" in shim[0]
