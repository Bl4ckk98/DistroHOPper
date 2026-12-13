"""Where copies live: a folder on a mounted disk, or a folder on a computer reachable by SSH.

Targets are written as strings in jobs and on the command line:

* ``/run/media/me/Disk``                  a local folder
* ``ssh://me@nas.local:2222/srv/backup``  a folder over SSH (port optional)
* ``me@nas.local:/srv/backup``            the same, scp-style

The SSH password is never part of the address: see ``with_password``.
"""

from __future__ import annotations

import atexit
import os
import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass, field, replace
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
    # An "ssh" that logs in with a password (see with_password). Not part of the address.
    ssh_program: str = field(default="", compare=False, repr=False)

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
        return replace(self, path=f"{self.path.rstrip('/')}/{name}")

    # ------------------------------------------------------------ SSH plumbing

    @property
    def ssh_host(self) -> str:
        return f"{self.user}@{self.host}" if self.user else self.host

    @property
    def ssh_copy_id(self) -> str:
        """Arguments of ssh-copy-id (and ssh) for this server."""
        return f"-p {self.port} {self.ssh_host}" if self.port else self.ssh_host

    def ssh_args(self, batch: bool = True) -> list[str]:
        args = [self.ssh_program or "ssh"]
        if batch and not self.ssh_program:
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


_LOGINS: dict[tuple[str, str, int, str], str] = {}


def with_password(target: Target, password: str) -> Target:
    """The same target, logging in with ``password`` when no SSH key does.

    The password reaches ssh through SSH_ASKPASS. A private folder holds it with a
    small "ssh" program that every user of the target runs: our commands, rsync -e
    and restic, which finds it first in its PATH. So it never shows on a command
    line, and the folder goes away when the program ends.
    """
    if not target.remote or not password:
        return replace(target, ssh_program="")
    key = (target.user, target.host, target.port, password)
    program = _LOGINS.get(key)
    if program is None or not os.path.exists(program):
        program = _LOGINS[key] = _write_login(password)
    return replace(target, ssh_program=program)


def _write_login(password: str) -> str:
    real = shutil.which("ssh") or "ssh"
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    folder = Path(tempfile.mkdtemp(prefix="distrohopper-ssh-", dir=runtime if os.path.isdir(runtime) else None))
    atexit.register(shutil.rmtree, folder, True)
    secret = folder / "password"
    with os.fdopen(os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
        fh.write(password)
    askpass = folder / "askpass"
    askpass.write_text(
        "#!/bin/sh\n"
        "# Answers only the password question: a key passphrase or a yes/no question is refused.\n"
        'case "$1" in\n'
        "  *assphrase*) exit 1 ;;\n"
        f"  *assword*) exec cat {shlex.quote(str(secret))} ;;\n"
        "esac\n"
        "exit 1\n",
        encoding="utf-8",
    )
    program = folder / "ssh"
    program.write_text(
        "#!/bin/sh\n"
        f"SSH_ASKPASS={shlex.quote(str(askpass))}\n"
        "SSH_ASKPASS_REQUIRE=force\n"
        "export SSH_ASKPASS SSH_ASKPASS_REQUIRE\n"
        # ssh keeps the first value of an option: these win over the BatchMode=yes that sftp -b adds.
        f"exec {shlex.quote(real)} -o BatchMode=no -o NumberOfPasswordPrompts=1 -o StrictHostKeyChecking=accept-new "
        + '"$@"\n',
        encoding="utf-8",
    )
    for f in (askpass, program):
        os.chmod(f, 0o700)
    return str(program)


def test_ssh(runner: Runner, target: Target) -> tuple[bool, str]:
    """Check that we can log in (with a key, or with the password of ``with_password``) and write in the folder.

    Returns (ok, reason): reason is one of "ok", "auth", "hostkey", "unreachable", "path", "no-ssh".
    """
    if not runner.which("ssh"):
        return False, "no-ssh"
    res = target.ssh(runner, ["sh", "-c", 'mkdir -p "$1" && test -w "$1" && echo ok', "sh", target.path], timeout=30)
    if res.ok and "ok" in res.out:
        return True, "ok"
    err = res.err.lower()
    if "identification has changed" in err:
        return False, "hostkey"
    if "permission denied" in err or "publickey" in err or "host key verification failed" in err:
        return False, "auth"
    if "could not resolve" in err or "connection refused" in err or "timed out" in err or "no route" in err:
        return False, "unreachable"
    return False, "path"


@dataclass
class ServerCheck:
    """What a server offers for copies. ``login`` is a reason of ``test_ssh``."""

    login: str
    rsync: bool = False  # the mirror copy needs rsync on the server
    sftp: bool = False  # restic runs on this computer and reaches the server through SFTP

    @property
    def ok(self) -> bool:
        return self.login == "ok" and self.rsync and self.sftp


def check_server(runner: Runner, target: Target) -> ServerCheck:
    """Log in, write in the folder, and look for what both kinds of copy need on the server."""
    ok, reason = test_ssh(runner, target)
    if not ok:
        return ServerCheck(reason)
    rsync = target.ssh(runner, ["sh", "-c", "command -v rsync"], timeout=30).ok
    return ServerCheck("ok", rsync, _sftp_works(runner, target))


def _sftp_works(runner: Runner, target: Target) -> bool:
    if not runner.which("sftp"):
        return False
    args = ["sftp", "-S", target.ssh_program or "ssh", "-o", "ConnectTimeout=15"]
    if target.port:
        args += ["-P", str(target.port)]
    path = target.path.replace("\\", "\\\\").replace('"', '\\"')
    res = runner.query([*args, "-b", "-", target.ssh_host], input=f'cd "{path}"\npwd\n', timeout=60)
    return res.ok
