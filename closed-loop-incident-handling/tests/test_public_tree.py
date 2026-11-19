"""Backstop: nothing internal is tracked in this public repository.

Runs over `git ls-files` at the repository root (one level above
closed-loop-incident-handling). The generic patterns come from tools/guards/patterns.py, which
the git hooks share, so the rules cannot drift. Private terms are never stored
here; they load at run time from the file named by GUARDS_EXTRA_TERMS or the
`guards.extraTerms` git config key, and the term check is skipped without one.

Internal names are built from string fragments; the content scans skip this
file by path (SELF_EXCLUDED).
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path

import pytest

IMPL_ROOT = Path(__file__).resolve().parents[2]


def _load_patterns():
    # Loaded by file path: closed-loop-incident-handling/tools/ must never shadow the guards.
    path = IMPL_ROOT / "tools" / "guards" / "patterns.py"
    spec = importlib.util.spec_from_file_location("impl_guard_patterns", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


patterns = _load_patterns()
FORBIDDEN_PATH_RE = patterns.FORBIDDEN_PATH_RE
MENTIONS_RE = patterns.MENTIONS_RE
PLANNING_ID_RE = patterns.PLANNING_ID_RE
SELF_EXCLUDED = patterns.SELF_EXCLUDED

PHASE_RE = re.compile(r"[Pp]" + r"hase [0-9]")
IGNORE_FILE = "." + "gitignore"
REQUIRED_FILES = ("LICENSE", "LICENSE-docs", "NOTICE")


def _tracked() -> list:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=IMPL_ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [p for p in out.split("\0") if p]


def _texts():
    for path in _tracked():
        if path in SELF_EXCLUDED:
            continue
        if Path(path).suffix.lower() in patterns.BINARY_SUFFIXES:
            continue
        full = IMPL_ROOT / path
        if not full.is_file():
            continue
        data = full.read_bytes()
        yield path, data, data.decode("utf-8", errors="ignore")


def test_no_ignore_file_tracked():
    bad = [p for p in _tracked() if p == IGNORE_FILE or p.endswith("/" + IGNORE_FILE)]
    assert not bad, f"tracked ignore files (use .git/info/exclude): {bad}"


def test_no_internal_paths_tracked():
    bad = [p for p in _tracked() if FORBIDDEN_PATH_RE.search(p)]
    assert not bad, f"internal paths tracked: {bad}"


def test_no_personal_notes_tracked():
    bad = [
        p
        for p in _tracked()
        if Path(p).name == "NOTES" + ".md" or re.search(r"(^|/)docs/" + r"blog-[^/]*\.md$", p)
    ]
    assert not bad, f"personal notes or drafts tracked: {bad}"


def test_licence_files_present():
    tracked = set(_tracked())
    missing = [name for name in REQUIRED_FILES if name not in tracked]
    assert not missing, f"licence files missing from the tracked tree: {missing}"


def test_no_internal_mentions_or_planning_ids():
    hits = []
    for path, data, text in _texts():
        if patterns.is_vendored(path, data):
            continue
        # Raw lines, as in the hooks: fragment joining applies to private terms only.
        for lineno, line in enumerate(text.splitlines(), 1):
            for rx, kind in ((MENTIONS_RE, "mention"), (PLANNING_ID_RE, "planning id"), (PHASE_RE, "phase number")):
                m = rx.search(line)
                if m:
                    hits.append(f"{path}:{lineno}: {kind} {m.group(0)!r}")
    assert not hits, "internal references in tracked files:\n" + "\n".join(hits)


# Built from fragments: this file is skipped by the content scans, but keeps the
# same convention as the rest of the guards.
_LABEL = "F" + "2"
FLAGSHIP_SHOULD_MATCH = (
    _LABEL,
    _LABEL.lower() + "-closed-loop",
    _LABEL + "_COMMIT",
    "telco_blueprints." + _LABEL.lower() + "_gate",
    _LABEL.lower() + "/notify",
    "F" + "1 score",
    "see " + "F" + "4.",
)
FLAGSHIP_SHOULD_NOT_MATCH = ("if2_crc", "font.woff2", "#f2f2f2", "sha256:00f2ab", "F5", "F21", "MI350P")


@pytest.mark.parametrize("text", FLAGSHIP_SHOULD_MATCH)
def test_flagship_pattern_catches_labels(text):
    assert patterns.FLAGSHIP_RE.search(text)


@pytest.mark.parametrize("text", FLAGSHIP_SHOULD_NOT_MATCH)
def test_flagship_pattern_ignores_ordinary_text(text):
    assert not patterns.FLAGSHIP_RE.search(text)


def test_no_flagship_labels():
    """The internal flagship shorthand never appears in tracked paths or content."""
    hits = [f"{p}: path" for p in _tracked() if patterns.flagship_path(p)]
    for path, data, text in _texts():
        if patterns.is_vendored(path, data) or patterns.flagship_exempt(path):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            m = patterns.FLAGSHIP_RE.search(line)
            if m:
                hits.append(f"{path}:{lineno}: {m.group(0)!r}")
    assert not hits, "flagship labels in tracked files (name the use case instead):\n" + "\n".join(hits)


def test_no_private_terms():
    path = patterns.resolve_extra_terms_path(IMPL_ROOT)
    if path is None:
        pytest.skip("no private terms file configured (GUARDS_EXTRA_TERMS or guards.extraTerms)")
    extra = patterns.load_extra_terms(path)
    hits = []
    for name in _tracked():
        n = patterns.term_number(name, extra)
        if n is not None:
            hits.append(f"<path with private term #{n}>")
    for name, data, text in _texts():
        if patterns.term_number(name, extra) is not None:
            continue
        for lineno, kind, match in patterns.scan_text(text, extra, joined=True, vendored=True):
            hits.append(f"{name}:{lineno}: {match}")
    assert not hits, "private terms in tracked files:\n" + "\n".join(hits)
