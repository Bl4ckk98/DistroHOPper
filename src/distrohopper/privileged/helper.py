"""The administrator side: started once per run through pkexec, then fed requests.

Protocol: one JSON object per line on stdin, ``{"id": 1, "op": "...", "args": {...}}``.
Replies on stdout, one JSON object per line:

* ``{"id": 1, "line": "..."}``  output of a command, for the log
* ``{"id": 1, "result": {...}}`` the operation succeeded
* ``{"id": 1, "error": "..."}``  it failed; the helper keeps running

The helper stops at end of input. It never runs anything that is not in
:data:`distrohopper.privileged.ops.OPERATIONS`.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from distrohopper.privileged.ops import OPERATIONS, Context, OpError


def _uid() -> int:
    for var in ("PKEXEC_UID", "SUDO_UID"):
        value = os.environ.get(var, "")
        if value.isdigit():
            return int(value)
    if os.geteuid() != 0:
        return os.getuid()
    raise SystemExit("run through pkexec or sudo")


def serve(stdin=sys.stdin, stdout=sys.stdout) -> int:
    test_root = os.environ.get("DISTROHOPPER_TEST_ROOT", "")
    test = bool(test_root) and os.geteuid() != 0
    uid = _uid()
    current = {"id": 0}

    def send(obj: dict) -> None:
        stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        stdout.flush()

    def say(line: str) -> None:
        send({"id": current["id"], "line": line})

    ctx = Context(uid, say, Path(test_root) if test else Path("/"), test=test)
    send({"id": 0, "ready": True})
    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
            current["id"] = int(req.get("id", 0))
            op = OPERATIONS.get(str(req.get("op")))
            if op is None:
                raise OpError(f"unknown operation {req.get('op')!r}")
            args = req.get("args") or {}
            if not isinstance(args, dict):
                raise OpError("bad arguments")
            send({"id": current["id"], "result": op(ctx, args)})
        except OpError as exc:
            send({"id": current["id"], "error": str(exc)})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            send({"id": current["id"], "error": f"{exc.__class__.__name__}: {exc}"})
        except Exception as exc:  # report, never die silently while the user waits
            traceback.print_exc(file=sys.stderr)
            send({"id": current["id"], "error": f"{exc.__class__.__name__}: {exc}"})
    return 0


def main() -> int:
    os.umask(0o022)
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
