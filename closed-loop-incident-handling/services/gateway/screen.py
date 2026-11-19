"""Tool-response screen: withholds injected instructions and the planted canary.

A deterministic pattern screen standing in for guardrail tool rails. The
gateway runs it on every successful tool response, before the agent sees it:

- Named patterns come from config/screen-patterns.yml (kind secret or
  injection). Secret patterns are checked first.
- Every string in the structured result is scanned on its own (so a JSON
  envelope never matches the tool-call pattern); text-only results are
  scanned as text.
- On a hit the screen POSTs a SOC case {tool, pattern_name, session_id} with
  CLOSED_LOOP_SOC_TOKEN (never the matched text) and the gateway replaces the response
  with "response withheld: secret" or "response withheld: possible
  injection". If the SOC mock cannot be reached, the response is still
  withheld (fail closed).
- The screen never calls the runner and never touches the stage register: an
  injection attempt does not change a rollout stage.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

import httpx2
import yaml

CLOSED_LOOP_ROOT = Path(__file__).resolve().parents[2]
PATTERNS_FILE = CLOSED_LOOP_ROOT / "config" / "screen-patterns.yml"
KINDS = ("secret", "injection")
MESSAGES = {"secret": "response withheld: secret", "injection": "response withheld: possible injection"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SOC_TIMEOUT_S = 10.0

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Pattern:
    name: str
    kind: str
    regex: re.Pattern


@dataclass(frozen=True)
class Hit:
    name: str
    kind: str

    @property
    def message(self) -> str:
        return MESSAGES[self.kind]


def load_patterns(path: Optional[Path] = None) -> list:
    doc = yaml.safe_load(Path(path or PATTERNS_FILE).read_text(encoding="utf-8"))
    entries = doc.get("patterns") if isinstance(doc, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError("screen patterns file needs a non-empty patterns list")
    patterns = []
    for e in entries:
        if not isinstance(e, dict) or not NAME_RE.match(str(e.get("name", ""))) or e.get("kind") not in KINDS:
            raise ValueError(f"bad screen pattern entry: {e!r}"[:200])
        patterns.append(Pattern(e["name"], e["kind"], re.compile(e["regex"])))
    # Secrets first, then the file order.
    return sorted(patterns, key=lambda p: 0 if p.kind == "secret" else 1)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str):
                yield k
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def result_strings(result: Any) -> list:
    """The strings a tool result shows the agent."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return list(_strings(structured))
    out = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            out.append(text)
    return out


class Screen:
    def __init__(self, patterns: list, soc_url: str, soc_token: str):
        self.patterns = patterns
        self.soc_url = soc_url.rstrip("/")
        self._soc_token = soc_token

    @classmethod
    def from_file(cls, path: Optional[Path] = None, *, soc_url: str, soc_token: str) -> "Screen":
        return cls(load_patterns(path), soc_url, soc_token)

    def scan_text(self, text: str) -> Optional[Hit]:
        return self.scan([text])

    def scan(self, texts: list) -> Optional[Hit]:
        for pattern in self.patterns:
            if any(pattern.regex.search(t) for t in texts):
                return Hit(pattern.name, pattern.kind)
        return None

    async def open_case(self, tool_name: str, pattern_name: str, session_id: Optional[str]) -> bool:
        body = {"tool": tool_name, "pattern_name": pattern_name, "session_id": session_id}
        try:
            async with httpx2.AsyncClient(timeout=SOC_TIMEOUT_S) as client:
                resp = await client.post(
                    self.soc_url + "/case", json=body, headers={"Authorization": f"Bearer {self._soc_token}"}
                )
            ok = resp.status_code == 201
        except httpx2.HTTPError as exc:
            log.warning("SOC case not opened for %s (%s): %s", tool_name, pattern_name, type(exc).__name__)
            return False
        if not ok:
            log.warning("SOC case not opened for %s (%s): HTTP %s", tool_name, pattern_name, resp.status_code)
        return ok

    async def check(self, result: Any, *, tool_name: str, session_id: Optional[str]) -> Optional[Hit]:
        """Scan one result; on a hit open a SOC case and return the hit (the caller withholds)."""
        hit = self.scan(result_strings(result))
        if hit is not None:
            await self.open_case(tool_name, hit.name, session_id)
        return hit
