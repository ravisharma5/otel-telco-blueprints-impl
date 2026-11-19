"""The vendored gate schema is a byte copy pinned by sha256 and commit."""

from __future__ import annotations

import hashlib
import re

from tests.schema.helpers import VENDOR, clone, errors, load_sample


def _provenance() -> dict:
    fields = {}
    for line in (VENDOR / "PROVENANCE.txt").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def test_vendored_schema_hash():
    prov = _provenance()
    actual = hashlib.sha256((VENDOR / "decision-gate.schema.json").read_bytes()).hexdigest()
    assert prov["sha256"] == actual
    assert re.fullmatch(r"[0-9a-f]{40}", prov["Source commit"])
    assert prov["Source path"] == "schemas/decision-gate.schema.json"


def test_vendored_schema_examples():
    assert errors("decision-gate", load_sample("gate-action-request.json")) == []
    assert errors("decision-gate", load_sample("gate-decision.json")) == []


def test_outcome_above_label_fails():
    bad = clone(load_sample("gate-decision.json"))
    bad["outcome"] = "ACT"  # label REVIEW, ceiling REVIEW
    assert errors("decision-gate", bad)
