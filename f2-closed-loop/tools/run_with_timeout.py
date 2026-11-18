"""Run a command with a time limit (macOS has no `timeout`).

    python3 tools/run_with_timeout.py SECONDS COMMAND [ARGS...]

Exit status is the command's, or 124 when the limit is reached (the command is
terminated, then killed after 10 s). Standard library only.
"""

from __future__ import annotations

import subprocess
import sys


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        limit = float(args[0])
    except ValueError:
        print("SECONDS must be a number", file=sys.stderr)
        return 2
    proc = subprocess.Popen(args[1:])
    try:
        return proc.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        print(f"timed out after {limit:.0f} s: {' '.join(args[1:3])} ...", file=sys.stderr)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return 124


if __name__ == "__main__":
    sys.exit(main())
