"""Where copies live: a folder on a mounted disk, or a folder on a computer reachable by SSH.

Targets are written as strings in jobs and on the command line:

* ``/run/media/me/Disk``                  a local folder
* ``ssh://me@nas.local:2222/srv/backup``  a folder over SSH (port optional)
* ``me@nas.local:/srv/backup``            the same, scp-style
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from distrohopper.core.runner import Result, Runner

_SCP = re.compile(r"^(?:(?P<user>[^@/\s]+)@)?(?P<host>[A-Za-z0-9._-]+|\[[0-9a-fA-F:]+\]):(?P<path>/.*)$")
_URL = re.compile(
    r"^ssh://(?:(?P<user>[^@/\s]+)@)?(?P<host>[A-Za-z0-9._-]+|\[[0-9a-fA-F:]+\])(?::(?P<port>\d+))?(?P<path>/.*)$"
)


@dataclass(frozen=True)
class Target:
    path: str
    host: str = ""
    user: str = ""
    port: int = 0

    @property
    def remote(self) -> bool:
        return bool(self.host)

    @classmethod
    def parse(cls, text: str) -> Target:
        text = text.strip()
        m = _URL.match(text)
        if m:
            return cls(m["path"], m["host"], m["user"] or "", int(m["port"] or 0))
        m = _SCP.match(text)
        if m and not text.startswith("/"):
            return cls(m["path"], m["host"], m["user"] or "", 0)
        if not text.startswith("/"):
            raise ValueError(f"not an absolute path or SSH address: {text!r}")
        return cls(str(Path(text)))

    def __str__(self) -> str:
        if not self.remote:
            return self.path
        user = f"{self.user}@" if self.user else ""
        port = f":{self.port}" if self.port else ""
        return f"ssh://{user}{self.host}{port}{self.path}"

    @property
    def display(self) -> str:
        if not self.remote:
            return self.path
        user = f"{self.user}@" if self.user else ""
        return f"{user}{self.host}:{self.path}"

    def join(self, name: str) -> Target:
        return Target(f"{self.path.rstrip('/')}/{name}", self.host, self.user, self.port)

    # ------------------------------------------------------------ SSH plumbing

    @property
    def ssh_host(self) -> str:
        return f"{self.user}@{self.host}" if self.user else self.host

    def ssh_args(self, batch: bool = True) -> list[str]:
        args = ["ssh"]
        if batch:
            args += ["-o", "BatchMode=yes"]
        args += ["-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30"]
        if self.port:
            args += ["-p", str(self.port)]
        return args

    def rsync_shell(self) -> str:
        """Value for ``rsync -e``."""
        return " ".join(self.ssh_args())

    def rsync_path(self, sub: str = "") -> str:
        """Path as rsync wants it: local path or host:path."""
        path = f"{self.path.rstrip('/')}/{sub}".rstrip("/") if sub else self.path
        return f"{self.ssh_host}:{path}" if self.remote else path

    def restic_url(self) -> str:
        if not self.remote:
            return self.path
        user = f"{self.user}@" if self.user else ""
        if self.port:
            return f"sftp://{user}{self.host}:{self.port}/{self.path}"
        return f"sftp:{user}{self.host}:{self.path}"

    def ssh(self, runner: Runner, command: list[str], input: str | None = None, timeout: float = 60) -> Result:
        """Run a command on the remote computer. Arguments are quoted for the remote shell."""
        import shlex

        remote = " ".join(shlex.quote(c) for c in command)
        return runner.query([*self.ssh_args(), self.ssh_host, remote], input=input, timeout=timeout)


def test_ssh(runner: Runner, target: Target) -> tuple[bool, str]:
    """Check that we can log in without typing a password and write in the folder.

    Returns (ok, reason): reason is one of "ok", "auth", "unreachable", "path", "no-ssh".
    """
    if not runner.which("ssh"):
        return False, "no-ssh"
    res = target.ssh(runner, ["sh", "-c", 'mkdir -p "$1" && test -w "$1" && echo ok', "sh", target.path], timeout=30)
    if res.ok and "ok" in res.out:
        return True, "ok"
    err = res.err.lower()
    if "permission denied" in err or "publickey" in err or "host key verification failed" in err:
        return False, "auth"
    if "could not resolve" in err or "connection refused" in err or "timed out" in err or "no route" in err:
        return False, "unreachable"
    return False, "path"
