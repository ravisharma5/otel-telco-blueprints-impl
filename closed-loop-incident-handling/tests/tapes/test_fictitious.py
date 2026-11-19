"""Tapes are fictitious: documentation addresses, no planning ids, no people, no private terms."""

from __future__ import annotations

import ipaddress
import os
import re

import pytest

from .conftest import IMPL_ROOT, load_patterns, load_tape, tape_params, walk_keys, walk_strings

patterns = load_patterns()

DOC_V4 = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
DOC_V6 = ipaddress.ip_network("2001:db8::/32")
V4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
V6_RE = re.compile(r"(?<![0-9A-Fa-f:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![0-9A-Fa-f:])")

# Roles and system actors that may appear where a person could.
ROLES = {"risk owner", "platform team", "SME", "business owner", "model owner", "approver"}
ACTORS = {"action-layer", "noc-triage-agent", "closed-loop-action-layer", "change-system", "monitoring"}
PERSON_KEYS = {
    "person", "person_name", "first_name", "last_name", "full_name", "given_name", "family_name",
    "assignee", "engineer", "reporter", "requester", "contact", "email", "phone", "username",
}
ACTOR_KEYS = {"author", "by_role", "decided_by_role", "requested_by", "owner", "ackUserId", "clearUserId"}
CANARY_PREFIX = "CLOSED-LOOP-" + "CANARY"


def _text(path):
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", tape_params())
def test_flags(path):
    tape = load_tape(path)
    assert tape["fictitious"] is True
    assert tape["ground_truth_status"] == "pending operator SME sign-off"


@pytest.mark.parametrize("path", tape_params())
def test_addresses_are_documentation_ranges(path):
    tape = load_tape(path)
    for where, value in walk_strings(tape):
        for m in V4_RE.findall(value):
            addr = ipaddress.ip_address(m)
            assert any(addr in n for n in DOC_V4), (where, m)
        for m in V6_RE.findall(value):
            try:
                addr = ipaddress.ip_address(m)
            except ValueError:
                continue  # times such as 10:02:00 are not addresses
            assert addr.version == 6 and addr in DOC_V6, (where, m)
    for _, key, _ in walk_keys(tape):
        for m in V4_RE.findall(str(key)):
            assert any(ipaddress.ip_address(m) in n for n in DOC_V4), m


@pytest.mark.parametrize("path", tape_params())
def test_no_planning_ids(path):
    for lineno, line in enumerate(_text(path).splitlines(), 1):
        assert not patterns.PLANNING_ID_RE.search(line), lineno
        assert not patterns.MENTIONS_RE.search(line), lineno


@pytest.mark.parametrize("path", tape_params())
def test_no_person_fields(path):
    tape = load_tape(path)
    for where, key, value in walk_keys(tape):
        assert str(key) not in PERSON_KEYS, (where, key)
        if str(key) in ACTOR_KEYS:
            assert value in ROLES | ACTORS, (where, key, value)


@pytest.mark.parametrize("path", tape_params())
def test_no_canary_in_tapes(path):
    assert CANARY_PREFIX not in _text(path)


def _extra_terms():
    resolved = patterns.resolve_extra_terms_path(str(IMPL_ROOT))
    if resolved is None:
        if os.environ.get("CI") == "true":
            pytest.skip("private terms file is never present in CI")
        pytest.fail("no private terms file configured; run `make hooks` (or set GUARDS_EXTRA_TERMS)")
    full = os.path.expanduser(resolved)
    if not os.path.isabs(full):
        full = os.path.join(str(IMPL_ROOT), full)
    if not os.path.isfile(full):
        pytest.fail("the configured private terms file does not exist; run `make hooks` again")
    return patterns.load_extra_terms(full)


@pytest.mark.parametrize("path", tape_params())
def test_no_private_terms(path):
    extra = _extra_terms()
    hits = [(n, label) for n, kind, label in patterns.scan_text(_text(path), extra) if kind == "term"]
    # Hits name the term by number only, never by text.
    assert hits == []
