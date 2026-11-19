"""The vendored TMF specs are byte copies pinned in PROVENANCE.txt and VENDORED."""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
IMPL_ROOT = CLOSED_LOOP_ROOT.parent
TMF = CLOSED_LOOP_ROOT / "vendor" / "tmf"

sys.path.insert(0, str(IMPL_ROOT))
from tools.guards import patterns  # noqa: E402

EXPECTED_FILES = {
    "TMF642_Alarm_v5.0.1.oas.yaml",
    "TMF621-Trouble_Ticket-v5.0.1.oas.yaml",
    "TMF628-Performance-v4.0.0.swagger.json",
    "TMF639-Resource_Inventory_Management-v5.0.0.oas.yaml",
}


def _provenance() -> dict:
    """File name -> its PROVENANCE.txt fields."""
    entries: dict = {}
    current = None
    for line in (TMF / "PROVENANCE.txt").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "File":
            current = entries.setdefault(value, {})
        elif current is not None:
            current[key] = value
    return entries


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_every_spec_is_listed():
    on_disk = {p.name for p in TMF.iterdir() if p.name != "PROVENANCE.txt"}
    assert on_disk == EXPECTED_FILES
    assert set(_provenance()) == EXPECTED_FILES


def test_provenance_hashes_commits_and_licence():
    for name, fields in _provenance().items():
        assert fields["sha256"] == _sha(TMF / name), name
        assert re.fullmatch(r"[0-9a-f]{40}", fields["Source commit"]), name
        assert fields["Source repository"].startswith("https://github.com/tmforum-apis/"), name
        assert fields["Source path"] == name
        assert fields["Licence"] == "Apache-2.0"


def test_tmf639_is_pinned_at_the_resolved_commit():
    assert _provenance()["TMF639-Resource_Inventory_Management-v5.0.0.oas.yaml"]["Source commit"].startswith("2693a854")


def test_guard_vendored_map_matches_provenance():
    tmf_entries = {k: v for k, v in patterns.VENDORED.items() if k.startswith("closed-loop-incident-handling/vendor/tmf/")}
    assert tmf_entries == {f"closed-loop-incident-handling/vendor/tmf/{name}": fields["sha256"] for name, fields in _provenance().items()}


def test_vendored_exemption_needs_the_exact_bytes():
    for name in EXPECTED_FILES:
        data = (TMF / name).read_bytes()
        key = f"closed-loop-incident-handling/vendor/tmf/{name}"
        assert patterns.is_vendored(key, data)
        assert not patterns.is_vendored(key, data + b"\n# edited\n")
