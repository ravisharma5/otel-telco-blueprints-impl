"""Schema test helpers: load schemas and samples, collect validation errors."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = CLOSED_LOOP_ROOT / "schemas"
VENDOR = CLOSED_LOOP_ROOT / "vendor"
SAMPLES = Path(__file__).resolve().parent / "samples"


def load_schema(name: str) -> dict:
    base = VENDOR if name == "decision-gate" else SCHEMAS
    return json.loads((base / f"{name}.schema.json").read_text(encoding="utf-8"))


def load_sample(name: str):
    path = SAMPLES / name
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)


def validator(name: str) -> Draft202012Validator:
    schema = load_schema(name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def errors(name: str, doc) -> list:
    return [e.message for e in validator(name).iter_errors(doc)]


def clone(doc):
    return copy.deepcopy(doc)
