"""Password encryption of single files with gpg (AES-256), for the mirror backend.

gpg runs with a throw-away home folder, so the user's keyring is never
touched, and the password goes through a pipe, never on the command line.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


class CryptoError(Exception):
    pass


def _gpg(args: list[str], password: str, gpg: str = "gpg") -> subprocess.CompletedProcess[bytes]:
    home = tempfile.mkdtemp(prefix="distrohopper-gnupg-")
    os.chmod(home, 0o700)
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, password.encode("utf-8") + b"\n")
        os.close(write_fd)
        write_fd = -1
        cmd = [
            gpg,
            "--homedir",
            home,
            "--batch",
            "--yes",
            "--quiet",
            "--no-symkey-cache",
            "--pinentry-mode",
            "loopback",
            "--passphrase-fd",
            str(read_fd),
            *args,
        ]
        return subprocess.run(cmd, capture_output=True, pass_fds=(read_fd,), timeout=None)
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)
        subprocess.run(["gpgconf", "--homedir", home, "--kill", "all"], capture_output=True)
        shutil.rmtree(home, ignore_errors=True)


def encrypt_file(src: Path, dest: Path, password: str) -> None:
    tmp = dest.with_name(dest.name + ".partial")
    res = _gpg(
        ["--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none", "-o", str(tmp), str(src)], password
    )
    if res.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise CryptoError(res.stderr.decode("utf-8", "replace").strip() or "gpg failed")
    os.replace(tmp, dest)


def decrypt_file(src: Path, dest: Path, password: str) -> None:
    res = _gpg(["-o", str(dest), "--decrypt", str(src)], password)
    if res.returncode != 0:
        dest.unlink(missing_ok=True)
        raise CryptoError(res.stderr.decode("utf-8", "replace").strip() or "wrong password")
    os.chmod(dest, 0o600)


def check_password(src: Path, password: str) -> bool:
    """True if ``password`` opens ``src`` (decrypts to nowhere)."""
    res = _gpg(["-o", "/dev/null", "--decrypt", str(src)], password)
    return res.returncode == 0
