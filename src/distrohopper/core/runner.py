"""Running external commands.

Every command goes through :class:`Runner`, which

* logs it,
* skips commands that change the system when the run is a preview,
* stops the whole process group when the user cancels,
* lets tests replace real tools with stubs through ``PATH``.

Read-only commands use :meth:`Runner.query` and always run, also in a preview:
the preview has to look at the real system to say what it would do.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from distrohopper.core.events import Cancelled

log = logging.getLogger("distrohopper.runner")


@dataclass
class Result:
    rc: int
    out: str = ""
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.rc == 0

    def lines(self) -> list[str]:
        return [line for line in self.out.splitlines() if line.strip()]


def quote(args: Sequence[str | os.PathLike[str]]) -> str:
    return " ".join(shlex.quote(str(a)) for a in args)


class Runner:
    def __init__(
        self,
        *,
        dry_run: bool = False,
        env: dict[str, str] | None = None,
        cancel: threading.Event | None = None,
        on_log: Callable[[str], None] | None = None,
    ):
        self.dry_run = dry_run
        self.env = dict(os.environ if env is None else env)
        self.env.setdefault("LC_ALL", "C.UTF-8")
        self.cancel = cancel or threading.Event()
        self.on_log = on_log
        self._which: dict[str, str | None] = {}

    # ------------------------------------------------------------ helpers

    def child(self, *, dry_run: bool | None = None) -> Runner:
        r = Runner(
            dry_run=self.dry_run if dry_run is None else dry_run, env=self.env, cancel=self.cancel, on_log=self.on_log
        )
        r._which = self._which
        return r

    def which(self, name: str) -> str | None:
        if name not in self._which:
            self._which[name] = shutil.which(name, path=self.env.get("PATH"))
        return self._which[name]

    def has(self, *names: str) -> bool:
        return all(self.which(n) for n in names)

    def forget(self) -> None:
        """Forget cached tool locations, after installing programs."""
        self._which.clear()

    def _env(self, extra: dict[str, str] | None) -> dict[str, str]:
        if not extra:
            return self.env
        env = dict(self.env)
        env.update(extra)
        return env

    def _say(self, text: str) -> None:
        log.info(text)
        if self.on_log:
            self.on_log(text)

    # ------------------------------------------------------------ commands

    def query(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        input: str | bytes | None = None,
        timeout: float | None = 120,
        env: dict[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
    ) -> Result:
        """Run a command that only reads. Missing programs give rc 127, never an exception."""
        if self.cancel.is_set():
            raise Cancelled()
        log.debug("query: %s", quote(args))
        text_mode = not isinstance(input, bytes)
        try:
            proc = subprocess.Popen(
                [str(a) for a in args],
                stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=text_mode,
                errors="replace" if text_mode else None,
                env=self._env(env),
                cwd=cwd,
                start_new_session=True,
            )
            deadline = time.monotonic() + timeout if timeout is not None else None
            while True:
                if self.cancel.is_set():
                    _terminate(proc)
                    proc.communicate()
                    raise Cancelled()
                remaining = deadline - time.monotonic() if deadline is not None else 0.2
                if remaining <= 0:
                    _terminate(proc)
                    proc.communicate()
                    return Result(124, "", "timeout")
                try:
                    stdout, stderr = proc.communicate(input=input, timeout=min(0.2, remaining))
                    break
                except subprocess.TimeoutExpired:
                    input = None
        except FileNotFoundError:
            return Result(127, "", f"{args[0]}: command not found")
        except OSError as exc:
            return Result(126, "", str(exc))
        out = stdout if text_mode else stdout.decode("utf-8", "replace")
        err = stderr if text_mode else stderr.decode("utf-8", "replace")
        return Result(proc.returncode, out, err)

    def run(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        input: str | None = None,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
    ) -> Result:
        """Run a command that changes something. In a preview it is only logged."""
        if self.dry_run:
            self._say(f"[preview] {quote(args)}")
            return Result(0)
        self._say(f"$ {quote(args)}")
        res = self.query(args, input=input, timeout=timeout, env=env, cwd=cwd)
        for line in (res.out + res.err).splitlines():
            if line.strip():
                self._say(f"  {line}")
        return res

    def stream(
        self,
        args: Sequence[str | os.PathLike[str]],
        on_line: Callable[[str], None] | None = None,
        *,
        env: dict[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
        input: bytes | None = None,
        mutate: bool = True,
        carriage_return_splits: bool = False,
    ) -> int:
        """Run a long command, passing each output line to ``on_line``.

        Stdout and stderr are merged. With ``carriage_return_splits`` a ``\\r``
        also ends a line (rsync and restic redraw their progress that way).
        Cancelling kills the whole process group.
        """
        if mutate and self.dry_run:
            self._say(f"[preview] {quote(args)}")
            return 0
        if self.cancel.is_set():
            raise Cancelled()
        self._say(f"$ {quote(args)}")
        try:
            proc = subprocess.Popen(
                [str(a) for a in args],
                stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self._env(env),
                cwd=cwd,
                start_new_session=True,
            )
        except FileNotFoundError:
            self._say(f"{args[0]}: command not found")
            return 127
        if input is not None:
            threading.Thread(target=_feed, args=(proc, input), daemon=True).start()
        watcher = threading.Thread(target=_watch_cancel, args=(proc, self.cancel), daemon=True)
        watcher.start()
        assert proc.stdout is not None
        buffer = b""
        separators = (b"\n", b"\r") if carriage_return_splits else (b"\n",)
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            buffer += chunk
            while True:
                cut = min((i for i in (buffer.find(s) for s in separators) if i >= 0), default=-1)
                if cut < 0:
                    break
                line, buffer = buffer[:cut], buffer[cut + 1 :]
                if line.strip() and on_line:
                    on_line(line.decode("utf-8", "replace"))
        if buffer.strip() and on_line:
            on_line(buffer.decode("utf-8", "replace"))
        rc = proc.wait()
        if self.cancel.is_set():
            raise Cancelled()
        return rc


def _feed(proc: subprocess.Popen[bytes], data: bytes) -> None:
    try:
        assert proc.stdin is not None
        proc.stdin.write(data)
        proc.stdin.close()
    except OSError:
        pass


def _watch_cancel(proc: subprocess.Popen[bytes], cancel: threading.Event) -> None:
    while proc.poll() is None:
        if cancel.wait(0.2):
            _terminate(proc)
            return


def _terminate(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=1)
            return
        except subprocess.TimeoutExpired:
            continue


def read_text(path: str | Path, default: str = "") -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return default
