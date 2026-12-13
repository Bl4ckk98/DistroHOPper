"""Saved SSH servers: checked before saving, then offered when making or restoring a copy."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from distrohopper.core.hosts import Host, HostStore
from distrohopper.core.paths import AppPaths
from distrohopper.core.runner import Runner
from distrohopper.storage.target import Target, check_server


def _server(tmp_path: Path, monkeypatch, rsync: bool = True, sftp: bool = True) -> Path:
    """Fake ssh and sftp that run the "remote" side here, with a PATH that has rsync only when asked."""
    remote = tmp_path / "remote-bin"
    remote.mkdir(parents=True)
    for tool in ("sh", "mkdir"):
        os.symlink(shutil.which(tool), remote / tool)
    if rsync:
        (remote / "rsync").write_text("#!/bin/sh\n")
        (remote / "rsync").chmod(0o755)
    local = tmp_path / "bin"
    local.mkdir()
    (local / "ssh").write_text(
        "#!/bin/sh\n"
        "while [ $# -gt 2 ]; do shift; done\n"  # options, then the server and the remote command
        f'PATH={remote} exec /bin/sh -c "$2"\n'
    )
    (local / "sftp").write_text(
        "#!/bin/sh\n"
        + ("exit 1\n" if not sftp else "")
        + 'read -r cmd path; path=${path#\\"}; path=${path%\\"}; [ "$cmd" = cd ] && [ -d "$path" ]\n'
    )
    for f in ("ssh", "sftp"):
        (local / f).chmod(0o755)
    monkeypatch.setenv("PATH", f"{local}:{os.environ['PATH']}")
    return tmp_path / "copie"


def test_a_server_with_everything_passes(tmp_path, monkeypatch):
    folder = _server(tmp_path, monkeypatch)
    check = check_server(Runner(), Target(str(folder), "nas", "ada"))
    assert (check.login, check.rsync, check.sftp, check.ok) == ("ok", True, True, True)
    assert folder.is_dir()


def test_a_server_without_rsync_or_sftp_does_not(tmp_path, monkeypatch):
    folder = _server(tmp_path / "a", monkeypatch, rsync=False)
    check = check_server(Runner(), Target(str(folder), "nas", "ada"))
    assert check.login == "ok" and not check.rsync and check.sftp and not check.ok
    folder = _server(tmp_path / "b", monkeypatch, sftp=False)
    check = check_server(Runner(), Target(str(folder), "nas", "ada"))
    assert check.rsync and not check.sftp and not check.ok


def test_saved_servers_keep_the_address_not_the_password(tmp_path):
    store = HostStore(AppPaths.from_env({}, home=tmp_path))
    host = Host(Host.new_id("Il mio NAS"), "Il mio NAS", "ssh://ada@nas:2222/srv", password=True, rsync=True)
    store.save(host)
    store.save(Host(Host.new_id("Altro"), "Altro", "ssh://ada@altro/srv"))
    assert [h.name for h in store.all()] == ["Altro", "Il mio NAS"]
    assert store.get(host.id) == host and host.id.startswith("il-mio-nas-")
    assert oct(store.file.stat().st_mode & 0o777) == "0o600"
    store.delete(host.id)
    assert [h.name for h in store.all()] == ["Altro"]
