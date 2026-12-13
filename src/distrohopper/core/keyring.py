"""Remembering repository passwords, so that scheduled copies can run unattended.

The password goes in the desktop keyring through the Secret Service API
(``secret-tool``, which talks to GNOME Keyring and KWallet alike). Without a
keyring the user can still choose a file readable only by them.
"""

from __future__ import annotations

import os
from pathlib import Path

from distrohopper import APP_ID
from distrohopper.core.files import write_atomic
from distrohopper.core.paths import AppPaths
from distrohopper.core.runner import Runner


def ssh_key(job_id: str) -> str:
    """Key of the SSH password of a job, next to its repository password (key: the job id)."""
    return f"{job_id}-ssh"


def host_key(host_id: str) -> str:
    """Key of the SSH password of a saved server."""
    return f"host-{host_id}"


class PasswordStore:
    def __init__(self, paths: AppPaths, runner: Runner):
        self.paths = paths
        self.runner = runner

    def _file(self, key: str) -> Path:
        return self.paths.config / "passwords" / f"{key}.txt"

    @property
    def keyring_available(self) -> bool:
        return bool(self.runner.which("secret-tool")) and bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))

    def get(self, key: str) -> str | None:
        if self.runner.which("secret-tool"):
            res = self.runner.query(["secret-tool", "lookup", "application", APP_ID, "key", key], timeout=20)
            if res.ok and res.out:
                return res.out.rstrip("\n")
        try:
            return self._file(key).read_text(encoding="utf-8").rstrip("\n")
        except OSError:
            return None

    def set(self, key: str, password: str, label: str, allow_file: bool = False) -> str:
        """Returns "keyring" or "file". Raises OSError if neither is possible."""
        if self.keyring_available:
            res = self.runner.query(
                ["secret-tool", "store", "--label", label, "application", APP_ID, "key", key],
                input=password,
                timeout=60,
            )
            if res.ok:
                self._file(key).unlink(missing_ok=True)
                return "keyring"
        if not allow_file:
            raise OSError("no keyring available")
        write_atomic(self._file(key), password + "\n", mode=0o600)
        os.chmod(self._file(key).parent, 0o700)
        return "file"

    def delete(self, key: str) -> None:
        if self.runner.which("secret-tool"):
            self.runner.query(["secret-tool", "clear", "application", APP_ID, "key", key], timeout=20)
        self._file(key).unlink(missing_ok=True)
