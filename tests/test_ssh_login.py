"""Logging in to an SSH server with a password, through SSH_ASKPASS."""

from __future__ import annotations

import os
import stat
import subprocess

from distrohopper.storage import target as target_mod
from distrohopper.storage.restic import Restic
from distrohopper.storage.target import Target, with_password


def _fake_ssh(folder, monkeypatch):
    """An "ssh" that asks its password the way OpenSSH does, and prints what it got and how."""
    fake = folder / "real-ssh"
    fake.write_text(
        "#!/bin/sh\n"
        '[ "$SSH_ASKPASS_REQUIRE" = force ] || exit 9\n'
        'pw=$("$SSH_ASKPASS" "ada@nas\'s password: ")\n'
        'no=$("$SSH_ASKPASS" "Enter passphrase for key \'/home/ada/.ssh/id_rsa\': ") && exit 8\n'
        'q=$("$SSH_ASKPASS" "Are you sure you want to continue connecting (yes/no)? ") && exit 7\n'
        'printf "%s|%s\\n" "$pw" "$*"\n'
    )
    fake.chmod(0o755)
    monkeypatch.setattr(target_mod.shutil, "which", lambda name, *a, **k: str(fake) if name == "ssh" else None)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(folder))
    target_mod._LOGINS.clear()


def test_password_reaches_ssh_and_only_for_the_password_question(tmp_path, monkeypatch):
    _fake_ssh(tmp_path, monkeypatch)
    secret = "pa$$ 'wörd\""
    t = with_password(Target.parse("ssh://ada@nas:2222/srv/copie"), secret)
    args = t.ssh_args()
    assert "BatchMode=yes" not in args and args[-2:] == ["-p", "2222"]
    out = subprocess.run([*args, t.ssh_host, "true"], capture_output=True, text=True)
    assert out.returncode == 0, out
    password, options = out.stdout.rstrip("\n").split("|", 1)
    assert password == secret
    assert "StrictHostKeyChecking=accept-new" in options and "NumberOfPasswordPrompts=1" in options


def test_the_password_stays_private_and_out_of_the_address(tmp_path, monkeypatch):
    _fake_ssh(tmp_path, monkeypatch)
    plain = Target.parse("ada@nas:/srv/copie")
    t = with_password(plain, "segreta")
    folder = os.path.dirname(t.ssh_program)
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(os.path.join(folder, "password")).st_mode) == 0o600
    assert "segreta" not in str(t) + t.display + repr(t) + t.rsync_shell()
    assert t == plain and str(t) == "ssh://ada@nas/srv/copie"
    assert t.join("distrohopper-pc").ssh_program == t.ssh_program
    assert with_password(plain, "segreta").ssh_program == t.ssh_program  # reused, not one folder per call
    assert with_password(t, "").ssh_program == ""


def test_restic_finds_the_ssh_that_knows_the_password(tmp_path, monkeypatch):
    from distrohopper.core.runner import Runner

    _fake_ssh(tmp_path, monkeypatch)
    t = with_password(Target.parse("ssh://ada@nas:2222/srv/copie"), "segreta")
    env = Restic("restic", t.restic_url(), Runner(), "", t.ssh_program).env()
    assert env["PATH"].split(":")[0] == os.path.dirname(t.ssh_program)
    assert "PATH" not in Restic("restic", "/copie", Runner()).env()


def test_ssh_problems_name_the_way_to_log_in():
    from distrohopper.engine.runs import ssh_problem

    key = Target.parse("ssh://ada@nas:2222/srv")
    assert "ssh-copy-id -p 2222 ada@nas" in ssh_problem("auth", key)
    assert "ssh-keygen -R '[nas]:2222'" in ssh_problem("hostkey", key)
