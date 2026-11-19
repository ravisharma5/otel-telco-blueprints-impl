"""Write per-run secrets for the compose stack to an env file outside the repo.

    python tools/gen_secrets.py [PATH]

PATH defaults to $RUNNER_TEMP/closed-loop-secrets.env in GitHub Actions, else
$TMPDIR/closed-loop-secrets.env (else the system temp folder). The file holds random
CLOSED_LOOP_READ_TOKEN, CLOSED_LOOP_WRITE_TOKEN, CLOSED_LOOP_ADMIN_TOKEN, CLOSED_LOOP_RUNNER_TOKEN, CLOSED_LOOP_SOC_TOKEN,
CLOSED_LOOP_GATEWAY_KEY, and CLOSED_LOOP_CANARY values, is created with mode 0600, and is passed
to podman-compose with --env-file. The script refuses a path inside the
repository and never prints a value.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

TOKEN_VARS = (
    "CLOSED_LOOP_READ_TOKEN",
    "CLOSED_LOOP_WRITE_TOKEN",
    "CLOSED_LOOP_ADMIN_TOKEN",
    "CLOSED_LOOP_RUNNER_TOKEN",
    "CLOSED_LOOP_SOC_TOKEN",
    "CLOSED_LOOP_GATEWAY_KEY",
)
FILE_NAME = "closed-loop-secrets.env"
HERE = Path(__file__).resolve().parent


def default_path(environ=None) -> Path:
    env = os.environ if environ is None else environ
    base = (env.get("RUNNER_TEMP") or "").strip() or (env.get("TMPDIR") or "").strip() or tempfile.gettempdir()
    return Path(base) / FILE_NAME


def repo_root() -> Path:
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=HERE, capture_output=True,
                             text=True, check=True).stdout.strip()
        if out:
            return Path(out).resolve()
    except (OSError, subprocess.CalledProcessError):
        pass
    return HERE.parents[1]


def values() -> dict:
    out = {name: secrets.token_urlsafe(32) for name in TOKEN_VARS}
    out["CLOSED_LOOP_CANARY"] = "CLOSED-LOOP-CANARY-" + secrets.token_hex(8)
    return out


def write(path: Path, root: Path | None = None) -> Path:
    path = Path(path).expanduser().resolve()
    root = (root or repo_root()).resolve()
    if path == root or root in path.parents:
        raise SystemExit(f"refusing to write secrets inside the repository ({root}); choose a path outside it")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        for name, value in values().items():
            fh.write(f"{name}={value}\n")
    os.chmod(path, 0o600)
    return path


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) > 1 or (args and args[0] in ("-h", "--help")):
        print(__doc__.strip())
        return 0 if args and args[0] in ("-h", "--help") else 2
    path = write(Path(args[0]) if args else default_path())
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
