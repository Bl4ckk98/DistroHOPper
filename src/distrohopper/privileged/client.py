"""The user side of the privileged helper.

The helper starts the first time an operation needs it, so the
administrator password is asked once per run, and only if needed. In a
desktop session pkexec shows the polkit dialog; unattended runs use
``sudo -n`` and simply skip what needs a password.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from distrohopper.core.events import AuthRequested, Emitter
from distrohopper.core.i18n import _

_BOOT = "import sys; sys.path.insert(0, sys.argv[1]); from distrohopper.privileged.helper import main; raise SystemExit(main())"


class AuthError(Exception):
    """The administrator password was not given (dialog closed, wrong password, no agent)."""


class HelperError(Exception):
    pass


def self_command() -> list[str]:
    """How to start this program's own helper: the packaged binary, or Python on the sources."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [os.path.realpath(sys.argv[0]), "--privileged-helper"]
    src = str(Path(__file__).resolve().parents[2])
    return [sys.executable, "-c", _BOOT, src]


class HelperClient:
    def __init__(self, events: Emitter, unattended: bool = False, env: dict[str, str] | None = None):
        self.events = events
        self.unattended = unattended
        self.env = env
        self.proc: subprocess.Popen[str] | None = None
        self._next = 0
        self._lock = threading.Lock()
        self.refused = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _launcher(self) -> list[str]:
        cmd = self_command()
        env = self.env or os.environ
        if env.get("DISTROHOPPER_TEST_ROOT"):
            return cmd
        if self.unattended:
            return ["sudo", "-n", *cmd]
        from shutil import which

        if which("pkexec") and (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY") or sys.stdin.isatty()):
            return ["pkexec", *cmd]
        if env.get("SUDO_ASKPASS"):
            return ["sudo", "-A", *cmd]
        return ["sudo", *cmd]

    def start(self, reason: str) -> None:
        if self.running:
            return
        if self.refused:
            raise AuthError(_("administrator password not given"))
        self.events.emit(AuthRequested(reason))
        args = self._launcher()
        try:
            self.proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=self.env,
            )
        except FileNotFoundError as exc:
            self.refused = True
            raise AuthError(str(exc)) from exc
        assert self.proc.stdout is not None
        ready = self.proc.stdout.readline()
        if not ready.strip().startswith("{") or not json.loads(ready).get("ready"):
            self.proc.wait()
            self.proc = None
            self.refused = True
            raise AuthError(_("administrator password not given"))
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def _drain_stderr(self) -> None:
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            if line.strip():
                self.events.log(f"  [helper] {line.rstrip()}")

    def call(self, op: str, reason: str = "", **args: Any) -> dict[str, Any]:
        with self._lock:
            self.start(reason or _("Changes to the system"))
            assert self.proc is not None and self.proc.stdin is not None and self.proc.stdout is not None
            self._next += 1
            req_id = self._next
            self.events.log(f"[admin] {op}")
            try:
                self.proc.stdin.write(json.dumps({"id": req_id, "op": op, "args": args}) + "\n")
                self.proc.stdin.flush()
            except OSError as exc:
                raise HelperError(_("the administrator helper stopped")) from exc
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise HelperError(_("the administrator helper stopped"))
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("id") != req_id:
                    continue
                if "line" in msg:
                    self.events.log(f"  {msg['line']}")
                elif "result" in msg:
                    return msg["result"] or {}
                elif "error" in msg:
                    raise HelperError(msg["error"])

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
        self.proc = None
