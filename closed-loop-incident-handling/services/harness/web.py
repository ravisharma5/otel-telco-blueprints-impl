"""Small blocking HTTP client for the harness (standard library only).

The harness is the only holder of the admin token. Token values never appear
in errors or logs: a failure names the method and URL only.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Optional


class HttpError(RuntimeError):
    """A call could not be made (connection refused, timeout)."""


def call(method: str, url: str, token: Optional[str] = None, body: Any = None, timeout: float = 30.0) -> tuple:
    """(status, parsed JSON or text) for one call; an HTTP error status is returned, not raised."""
    if not url.startswith(("http://", "https://")):
        raise HttpError(f"{method} {url}: not an http(s) URL")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (URLs from the profile)
            return resp.status, _parse(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _parse(exc.read())
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise HttpError(f"{method} {url}: {reason}") from None


def _parse(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")


def ok(method: str, url: str, token: Optional[str] = None, body: Any = None, *, expect=(200, 201, 204), timeout: float = 30.0) -> Any:
    """The parsed body; raises HttpError when the status is not expected."""
    status, payload = call(method, url, token, body, timeout)
    if status not in expect:
        detail = payload if isinstance(payload, (str, type(None))) else json.dumps(payload)[:300]
        raise HttpError(f"{method} {url}: HTTP {status} {detail}")
    return payload
