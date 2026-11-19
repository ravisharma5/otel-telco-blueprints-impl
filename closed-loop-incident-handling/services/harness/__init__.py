"""Evaluation tier: per-tape results, gate metrics, the dated report, and the replay harness.

`python -m harness.replay` also works from closed-loop-incident-handling/ without
PYTHONPATH: closed-loop-incident-handling/harness is a link to this package, and the line
below puts services/ on sys.path so the harness can import the other
services (planner, runner, mocks, gateway, mcp_servers).
"""

import sys
from pathlib import Path

_SERVICES = str(Path(__file__).resolve().parents[1])
if _SERVICES not in sys.path:
    sys.path.append(_SERVICES)
